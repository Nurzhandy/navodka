# 2GIS Lead Parser v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CLI-скрипт, который берёт бизнесы города и ниши из 2ГИС (через Apify), оставляет тех, у кого нет нормального сайта, ставит балл 0–100 и дописывает их в Google Таблицу без дублей.

**Architecture:** Пайплайн из независимых модулей в пакете `leadgen/`: источник → нормализация в `Lead` → фильтр → балл → выгрузка. Внешние сервисы (Apify, gspread) передаются в функции параметрами, поэтому вся логика тестируется фейками без сети. `run.py` только собирает пайплайн и печатает сводку.

**Tech Stack:** Python 3.11, apify-client, gspread, google-auth, pyyaml, python-dotenv, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-10-26-2gis-lead-parser-design.md`

## Global Constraints

- Python 3.11; все тексты для пользователя (причины, заголовки, сводка, ошибки) — на русском.
- Ключи только в `.env` и `credentials.json`; оба и `out/` в `.gitignore`. Код никогда не печатает значения ключей.
- Значения по умолчанию: `APIFY_ACTOR_ID=dami_studio/2gis-places-scraper`, `DEFAULT_LIMIT=200`, `MAX_PLACES_PER_RUN=2000`, `PRICE_PER_1000=0.5`, `max_branches=3`, лист таблицы `Лиды`.
- Тесты не ходят в сеть: Apify и Google подменяются фейками.
- Таблица только дописывается (`append_rows`); существующие строки не изменяются никогда.
- Колонки таблицы ровно в порядке спеки, раздел 7.

## Review Focus

1. Форматы телефонов КЗ: `8 701 123 45 67`, `+7 (701) 123-45-67`, `87011234567`, `+77011234567` → `https://wa.me/77011234567`; городские `+7 727 …`, `8 7172 …` → нет ссылки. Тест в Task 3.
2. URL без схемы, с `www.`, `m.`, верхним регистром и путём (`Instagram.com/foo`, `taplink.cc/x`, `https://M.INSTAGRAM.COM/bar/`) классифицируются правильно; мусор вроде `http://` или `не указан` считается отсутствующим. Тест в Task 4.
3. Один и тот же `placeId` дважды в одной пачке (пересечение ниш в batch) → в таблицу одна строка. Тест в Task 6.
4. Пользователь переставил или добавил колонки → дедупликация ищет колонку `placeId` по заголовку, а не по индексу. Тест в Task 6.
5. Рейтинг строкой (`"4.7"`), `None`, отсутствующий `reviewCount` → нормализуются в `float | None` и `0`, балл считается без падения. Тест в Task 3.

---

## File Structure

```
requirements.txt
.env.example                  # перезаписать под новый проект
rules.yaml                    # домены, веса, max_branches
batch.example.yaml
run.py                        # CLI
leadgen/__init__.py
leadgen/config.py             # Settings, Rules, загрузка
leadgen/sources/__init__.py
leadgen/sources/twogis_apify.py
leadgen/models.py             # Lead, normalize, mobile_whatsapp
leadgen/qualify.py            # classify_url, branch_counts, qualify
leadgen/score.py              # score
leadgen/sheets.py             # COLUMNS, to_row, append_leads, CSV, open_worksheet
tests/fixtures/twogis_sample.json
tests/test_config.py, test_source.py, test_models.py, test_qualify.py, test_score.py, test_sheets.py, test_run.py
.github/workflows/ci.yml      # перезаписать
README.md                     # настройка по шагам
```

---

### Task 1: Каркас проекта и конфигурация

**Files:**
- Create: `requirements.txt`, `.env.example`, `rules.yaml`, `leadgen/__init__.py`, `leadgen/config.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class ConfigError(Exception)`
  - `@dataclass Settings(apify_token: str, actor_id: str, service_account_file: str, sheet_id: str, default_limit: int, max_places_per_run: int, price_per_1000: float)` с методом `require(*fields: str) -> None` — бросает `ConfigError("Не заданы в .env: APIFY_TOKEN, ...")` для пустых полей (имена в сообщении — имена переменных окружения).
  - `load_settings(env: Mapping[str, str] | None = None) -> Settings` — при `None` вызывает `load_dotenv()` и читает `os.environ`; дефолты из Global Constraints.
  - `@dataclass Rules(domains: dict[str, dict[str, str]], reviews_points: list[tuple[int, int]], rating_points: list[tuple[float, int]], readiness_points: dict[str, int], contact_points: dict[str, int], max_branches: int)`
    - `domains`: site_type → {домен: отображаемое имя}, site_type ∈ `social, messenger, linkpage, aggregator`.
    - `reviews_points`: пары (минимум отзывов, баллы) по убыванию: `[(200,50),(50,40),(10,25),(1,10)]`.
    - `rating_points`: `[(4.5,15),(4.0,10),(3.5,5)]`.
    - `readiness_points`: `{linkpage: 20, social: 15, messenger: 15, socials_in_card: 10}`.
    - `contact_points`: `{whatsapp: 15, phone: 8}`.
  - `load_rules(path: str | Path = "rules.yaml") -> Rules`

- [ ] **Step 1: Создать `requirements.txt`** — `apify-client`, `gspread`, `google-auth`, `pyyaml`, `python-dotenv`, `pytest`, `ruff` (без пинов мажорных версий ниже текущих). Создать venv и установить: `python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

- [ ] **Step 2: Перезаписать `.env.example`** ровно блоком `.env` из спеки, раздел 8 (с пустыми значениями ключей).

- [ ] **Step 3: Создать `rules.yaml`** — домены из таблицы спеки, раздел 5, с отображаемыми именами (`instagram.com: Instagram`, `wa.me: WhatsApp`, `t.me: Telegram`, `taplink.cc: Taplink`, `linktr.ee: Linktree`, `hipolink.me: Hipolink`, `2gis.kz: 2ГИС`, `kaspi.kz: Kaspi`, …), веса из раздела 6 и `max_branches: 3`.

- [ ] **Step 4: Написать падающие тесты** `tests/test_config.py`:

```python
def test_load_rules_reads_repo_file():
    r = load_rules("rules.yaml")
    assert r.domains["linkpage"]["taplink.cc"] == "Taplink"
    assert r.domains["messenger"]["wa.me"] == "WhatsApp"
    assert r.reviews_points[0] == (200, 50)
    assert r.max_branches == 3

def test_settings_defaults():
    s = load_settings({"APIFY_TOKEN": "t"})
    assert s.actor_id == "dami_studio/2gis-places-scraper"
    assert (s.default_limit, s.max_places_per_run, s.price_per_1000) == (200, 2000, 0.5)

def test_require_lists_missing_env_names():
    s = load_settings({})
    with pytest.raises(ConfigError, match="APIFY_TOKEN.*GOOGLE_SHEET_ID"):
        s.require("apify_token", "sheet_id")
```

- [ ] **Step 5:** `.venv/bin/pytest tests/test_config.py -v` → FAIL (ImportError).
- [ ] **Step 6: Реализовать `leadgen/config.py`** по Interfaces.
- [ ] **Step 7:** `.venv/bin/pytest tests/test_config.py -v` → 3 passed.
- [ ] **Step 8: Commit** — `git add requirements.txt .env.example rules.yaml leadgen tests && git commit -m "feat: project skeleton, settings and rules"`

---

### Task 2: Источник 2ГИС через Apify + реальная фикстура

**Files:**
- Create: `leadgen/sources/__init__.py`, `leadgen/sources/twogis_apify.py`, `tests/test_source.py`, `tests/fixtures/twogis_sample.json`

**Interfaces:**
- Consumes: `Settings` (Task 1).
- Produces:
  - `class SourceError(Exception)`
  - `fetch_places(client, actor_id: str, city: str, niche: str, limit: int) -> list[dict]` — `client` — объект с API `ApifyClient`: `client.actor(actor_id).call(run_input=...) -> dict | None`, `client.dataset(id).iterate_items()`. `run_input = {"searchQueries": [niche], "city": city, "maxItems": limit, "locale": "ru_RU"}`. Бросает `SourceError` если `call` вернул `None` или `status != "SUCCEEDED"` (сообщение: «Apify: запуск завершился со статусом X»), или если в датасете есть строка-ошибка города (сообщение: «2ГИС: город «{city}» не найден»). Остальные строки возвращает как есть.

- [ ] **Step 1: Пробный запуск (нужен пользователь).** Попросить пользователя вписать `APIFY_TOKEN` в `.env`. Выполнить одноразовый скрипт из scratchpad: актор с `{"searchQueries": ["стоматология"], "city": "Алматы", "maxItems": 15, "locale": "ru_RU"}`, сохранить все элементы датасета в `tests/fixtures/twogis_sample.json`. Затем второй запуск с `city: "Несуществующийгород"` и `maxItems: 1` — записать в комментарий в `twogis_apify.py`, как выглядит строка-ошибка (ключ и значение, по спеке ожидается `CITY_NOT_FOUND`).
  Проверить и сообщить пользователю: (а) город принят, (б) есть ли `instagram` в `socialProfiles[].type`, (в) имена полей совпадают со спекой, раздел 3. Если город не принят — повторить с `"Almaty"` и закрепить рабочее написание в README; если поля сильно расходятся — остановиться и согласовать с пользователем замену актора.
  Проверить фикстуру на отсутствие персональных данных физлиц сверх карточек организаций; телефоны организаций оставить (это публичные бизнес-контакты).

- [ ] **Step 2: Написать падающие тесты** `tests/test_source.py` с фейковым клиентом (`FakeClient(run, items)` записывает `run_input`):

```python
def test_fetch_places_builds_run_input_and_returns_items():
    c = FakeClient({"status": "SUCCEEDED", "defaultDatasetId": "d"}, [{"placeId": "1"}])
    assert fetch_places(c, "a/b", "Алматы", "кафе", 50) == [{"placeId": "1"}]
    assert c.run_input == {"searchQueries": ["кафе"], "city": "Алматы", "maxItems": 50, "locale": "ru_RU"}

def test_failed_run_raises():
    c = FakeClient({"status": "FAILED", "defaultDatasetId": "d"}, [])
    with pytest.raises(SourceError, match="FAILED"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)

def test_none_run_raises(): ...  # call() -> None → SourceError

def test_city_not_found_raises():
    # строка-ошибка в форме, записанной в Step 1
    with pytest.raises(SourceError, match="не найден"):
        ...
```

- [ ] **Step 3:** `.venv/bin/pytest tests/test_source.py -v` → FAIL.
- [ ] **Step 4: Реализовать `fetch_places`** в `leadgen/sources/twogis_apify.py`.
- [ ] **Step 5:** `.venv/bin/pytest tests/test_source.py -v` → 4 passed.
- [ ] **Step 6: Commit** — `git commit -m "feat: 2GIS source via Apify with real fixture"`

---

### Task 3: Модель Lead и нормализация

**Files:**
- Create: `leadgen/models.py`, `tests/test_models.py`

**Interfaces:**
- Consumes: фикстура из Task 2.
- Produces:
  - `@dataclass Lead(place_id: str, org_id: str | None, name: str, category: str, city: str, address: str, phones: list[str], urls: list[str], socials: dict[str, str], whatsapp: str | None, instagram: str | None, rating: float | None, reviews: int, twogis_url: str)`
  - `normalize(raw: dict) -> Lead | None` — `None` (и `logging.warning`) если нет `placeId` или `name`. `urls` = `website` + `websites` без дублей и пустых строк, порядок сохранён. `category` = `categoryPrimary`, иначе первый из `categories`, иначе `""`. `socials` = `{type.lower(): url}` из `socialProfiles`. `instagram` — из `socials["instagram"]` или первого URL с хостом `instagram.com` (включая поддомены). `whatsapp` — из `socials["whatsapp"]`, иначе первого URL с хостом `wa.me`/`api.whatsapp.com`, иначе `mobile_whatsapp` по первому подходящему телефону. `rating` → `float` или `None`; `reviews` → `int(reviewCount or 0)`.
  - `mobile_whatsapp(phone: str) -> str | None` — оставить цифры; `8XXXXXXXXXX` → `7XXXXXXXXXX`; результат должен быть 11 цифр, начинаться на `77` → `https://wa.me/<цифры>`; иначе `None`.

- [ ] **Step 1: Написать падающие тесты** `tests/test_models.py`:

```python
@pytest.mark.parametrize("raw,expected", [
    ("8 701 123 45 67", "https://wa.me/77011234567"),
    ("+7 (701) 123-45-67", "https://wa.me/77011234567"),
    ("87011234567", "https://wa.me/77011234567"),
    ("+77011234567", "https://wa.me/77011234567"),
    ("+7 727 123 45 67", None),
    ("8 7172 12 34 56", None),
    ("", None),
])
def test_mobile_whatsapp(raw, expected): ...

def test_normalize_fixture_all_items_parse():
    items = json.loads(Path("tests/fixtures/twogis_sample.json").read_text())
    leads = [normalize(i) for i in items]
    real = [l for l in leads if l]
    assert real and all(l.place_id and l.name for l in real)

def test_normalize_missing_place_id_returns_none(): ...

def test_normalize_coerces_rating_and_reviews():
    l = normalize({"placeId": "1", "name": "X", "rating": "4.7"})
    assert l.rating == 4.7 and l.reviews == 0
    assert normalize({"placeId": "1", "name": "X", "rating": None}).rating is None

def test_normalize_merges_urls_and_detects_instagram_and_whatsapp():
    l = normalize({"placeId": "1", "name": "X",
                   "website": "https://instagram.com/x",
                   "websites": ["https://instagram.com/x", "https://wa.me/77011234567"]})
    assert l.urls == ["https://instagram.com/x", "https://wa.me/77011234567"]
    assert l.instagram == "https://instagram.com/x"
    assert l.whatsapp == "https://wa.me/77011234567"

def test_normalize_generates_whatsapp_from_mobile_only():
    l = normalize({"placeId": "1", "name": "X", "phones": ["+7 727 111 22 33", "8 701 123 45 67"]})
    assert l.whatsapp == "https://wa.me/77011234567"
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_models.py -v` → FAIL.
- [ ] **Step 3: Реализовать `leadgen/models.py`.** Хост из URL берётся общей функцией `host_of(url: str) -> str | None` (добавить схему `https://`, если её нет; `urlparse`; lower; убрать `www.` и `m.`; `None`, если хоста нет или в нём нет точки) — её же использует Task 4.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_models.py -v` → all passed.
- [ ] **Step 5: Commit** — `git commit -m "feat: Lead model and normalization"`

---

### Task 4: Фильтр «нужен сайт»

**Files:**
- Create: `leadgen/qualify.py`, `tests/test_qualify.py`

**Interfaces:**
- Consumes: `Lead`, `host_of` (Task 3); `Rules` (Task 1).
- Produces:
  - `@dataclass Qualification(is_lead: bool, site_type: str, reason: str)` — `site_type ∈ {none, social, messenger, linkpage, aggregator, real, chain}`.
  - `classify_url(url: str, rules: Rules) -> tuple[str, str] | None` — `(site_type, отображаемое имя)`; домен совпадает, если `host == d` или `host.endswith("." + d)`; нераспознанный хост → `("real", host)`; `host_of(url) is None` → `None`.
  - `branch_counts(leads: list[Lead]) -> Counter[str]` — по `org_id` (без `None`).
  - `qualify(lead: Lead, branches: Counter[str], rules: Rules) -> Qualification`

Причины (точный текст):
- `none` → `«Нет сайта»`; `social`/`messenger`/`linkpage` → `«Вместо сайта {имя}»`; `aggregator` → `«Только карточка на агрегаторе»`; не лид: `real` → `«Сайт есть»`, `chain` → `«Сеть»`.
- Порядок проверок: сеть (`branches[org_id] > rules.max_branches`) → есть `real` → лучший тип по приоритету `linkpage > social > messenger > aggregator`, иначе `none`.

- [ ] **Step 1: Написать падающие тесты** `tests/test_qualify.py` (фабрика `lead(**kw)` с дефолтами, `rules = load_rules()`):

```python
@pytest.mark.parametrize("url,expected", [
    ("https://instagram.com/foo", ("social", "Instagram")),
    ("Instagram.com/foo", ("social", "Instagram")),
    ("https://M.INSTAGRAM.COM/bar/", ("social", "Instagram")),
    ("www.taplink.cc/x", ("linkpage", "Taplink")),
    ("https://wa.me/77011234567", ("messenger", "WhatsApp")),
    ("https://2gis.kz/almaty/firm/1", ("aggregator", "2ГИС")),
    ("https://stom-dent.kz", ("real", "stom-dent.kz")),
    ("http://", None),
    ("не указан", None),
])
def test_classify_url(url, expected): ...

def test_no_urls_is_lead():           # → Qualification(True, "none", "Нет сайта")
def test_taplink_is_lead():           # → (True, "linkpage", "Вместо сайта Taplink")
def test_real_site_among_socials_not_lead():
    q = qualify(lead(urls=["https://instagram.com/x", "https://dent.kz"]), Counter(), rules)
    assert (q.is_lead, q.site_type, q.reason) == (False, "real", "Сайт есть")
def test_linkpage_beats_social():     # instagram + taplink → linkpage
def test_aggregator_only():           # → "Только карточка на агрегаторе"
def test_chain_over_max_branches_not_lead():
    q = qualify(lead(org_id="o"), Counter({"o": 4}), rules)
    assert (q.is_lead, q.reason) == (False, "Сеть")
def test_exactly_max_branches_still_lead():   # Counter({"o": 3}) → is_lead
def test_branch_counts_ignores_none_org()
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_qualify.py -v` → FAIL.
- [ ] **Step 3: Реализовать `leadgen/qualify.py`.**
- [ ] **Step 4:** `.venv/bin/pytest tests/test_qualify.py -v` → all passed.
- [ ] **Step 5: Commit** — `git commit -m "feat: qualify leads by site type"`

---

### Task 5: Балл

**Files:**
- Create: `leadgen/score.py`, `tests/test_score.py`

**Interfaces:**
- Consumes: `Lead`, `Qualification`, `Rules`.
- Produces: `score(lead: Lead, q: Qualification, rules: Rules) -> int` — сумма четырёх компонентов из спеки, раздел 6, ограниченная 0–100. «Соцсети в карточке» для компонента готовности = `lead.socials` не пуст или `lead.instagram`. Связь: `whatsapp` → 15, иначе есть `phones` → 8, иначе 0.

- [ ] **Step 1: Написать падающие тесты** `tests/test_score.py`:

```python
def test_spec_example_is_90():
    l = lead(reviews=120, rating=4.7, whatsapp="https://wa.me/77011234567")
    assert score(l, Qualification(True, "linkpage", "x"), rules) == 90

@pytest.mark.parametrize("reviews,pts", [(0,0),(1,10),(9,10),(10,25),(49,25),(50,40),(199,40),(200,50)])
def test_review_thresholds(reviews, pts):  # остальные компоненты = 0: rating None, site_type "none", нет контактов
    assert score(lead(reviews=reviews), Qualification(True, "none", ""), rules) == pts

@pytest.mark.parametrize("rating,pts", [(None,0),(3.4,0),(3.5,5),(4.0,10),(4.49,10),(4.5,15)])
def test_rating_thresholds(rating, pts): ...

def test_readiness_none_with_socials_in_card_gives_10(): ...
def test_contact_phone_only_gives_8(): ...
def test_no_contacts_minimal(): ...    # reviews 0, rating None, none, нет контактов → 0
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_score.py -v` → FAIL.
- [ ] **Step 3: Реализовать `leadgen/score.py`.**
- [ ] **Step 4:** `.venv/bin/pytest tests/test_score.py -v` → all passed.
- [ ] **Step 5: Commit** — `git commit -m "feat: lead scoring"`

---

### Task 6: Google Таблица и CSV-запас

**Files:**
- Create: `leadgen/sheets.py`, `tests/test_sheets.py`

**Interfaces:**
- Consumes: `Lead`, `Qualification`, `Settings`.
- Produces:
  - `COLUMNS: list[str]` — ровно: `Балл, Название, Рубрика, Город, Адрес, Телефон, WhatsApp, Instagram, Что вместо сайта, Причина, Рейтинг, Отзывы, Ссылка 2ГИС, Найдено, Ниша, placeId, Статус, Комментарий`.
  - `to_row(lead: Lead, q: Qualification, score: int, niche: str, found: date) -> list[str | int | float]` — `Телефон` = первый телефон или `""`; `Что вместо сайта` = первый URL или `""`; `Найдено` = `found.isoformat()`; `Статус` = `"новый"`; `Комментарий` = `""`; `None` → `""`.
  - `@dataclass AppendResult(added: int, duplicates: int)`
  - `append_leads(ws, rows: list[list]) -> AppendResult` — `ws` — объект с API gspread `Worksheet`: `get_all_values()`, `append_rows(rows, value_input_option="USER_ENTERED")`. Если лист пуст — сначала одним вызовом `append_rows` пишется заголовок `COLUMNS`. Индекс колонки `placeId` ищется в первой строке листа по имени. Отбрасываются строки, чей `placeId` уже в листе или уже встречался в этой пачке. Остальные сортируются по `Балл` по убыванию и пишутся одним `append_rows`. Никаких других методов записи.
  - `save_csv(rows: list[list], out_dir: Path, now: datetime) -> Path` — `out_dir/leads_YYYY-MM-DD_HHMM.csv`, UTF-8 с BOM (чтобы Excel открыл кириллицу), первая строка `COLUMNS`.
  - `read_csv(path: Path) -> list[list[str]]` — без заголовка.
  - `open_worksheet(settings: Settings, title: str = "Лиды")` — `gspread.service_account(filename=...)`, `open_by_key(sheet_id)`, лист `title` или создаёт его. В тестах не покрывается (тонкая обёртка), проверяется в Task 8.

- [ ] **Step 1: Написать падающие тесты** `tests/test_sheets.py` с `FakeWorksheet(values)`, у которой `append_rows` дописывает в `values` и считает вызовы, а любые другие методы записи отсутствуют:

```python
def test_empty_sheet_gets_header_then_rows():
    ws = FakeWorksheet([])
    r = append_leads(ws, [row("1", 50), row("2", 90)])
    assert ws.values[0] == COLUMNS
    assert [x[COLUMNS.index("placeId")] for x in ws.values[1:]] == ["2", "1"]  # по баллу
    assert r == AppendResult(added=2, duplicates=0)

def test_existing_place_ids_skipped_and_old_rows_untouched():
    old = row("1", 50); old[COLUMNS.index("Статус")] = "написал"
    ws = FakeWorksheet([COLUMNS, old])
    r = append_leads(ws, [row("1", 99), row("3", 10)])
    assert ws.values[1][COLUMNS.index("Статус")] == "написал"
    assert r == AppendResult(added=1, duplicates=1)

def test_duplicate_within_batch_written_once():
    ws = FakeWorksheet([COLUMNS])
    assert append_leads(ws, [row("7", 10), row("7", 20)]) == AppendResult(1, 1)

def test_place_id_column_found_by_header_name():
    header = ["Мои заметки"] + COLUMNS            # пользователь вставил колонку слева
    existing = [""] + row("5", 10)
    ws = FakeWorksheet([header, existing])
    assert append_leads(ws, [row("5", 10)]) == AppendResult(0, 1)

def test_to_row_fields(): ...   # Статус "новый", Найдено ISO-дата, None → ""

def test_csv_roundtrip(tmp_path):
    p = save_csv([row("1", 5)], tmp_path, datetime(2026, 10, 26, 14, 5))
    assert p.name == "leads_2026-10-26_1405.csv"
    assert read_csv(p)[0][COLUMNS.index("placeId")] == "1"
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_sheets.py -v` → FAIL.
- [ ] **Step 3: Реализовать `leadgen/sheets.py`.** При `read_csv` значения строковые; сортировка по `Балл` приводит к `int`.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_sheets.py -v` → all passed.
- [ ] **Step 5: Commit** — `git commit -m "feat: Google Sheets append with dedupe and CSV fallback"`

---

### Task 7: CLI `run.py`

**Files:**
- Create: `run.py`, `batch.example.yaml`, `tests/test_run.py`

**Interfaces:**
- Consumes: всё из Tasks 1–6.
- Produces:
  - `@dataclass Job(city: str, niche: str, limit: int)`
  - `parse_args(argv: list[str]) -> argparse.Namespace` — взаимоисключающая группа (обязательная): `--city`+`--niche` (вместе), `--batch PATH`, `--upload PATH`; `--limit INT` (по умолчанию `settings.default_limit`).
  - `load_jobs(args, settings) -> list[Job]` — из `--city/--niche` или batch-YAML формата `[{city, niches: [..], limit?: int}]` (по одному `Job` на пару город × ниша).
  - `check_budget(jobs, settings) -> str` — возвращает строку `«Запрос до N мест ≈ $X.XX»`; если `N > max_places_per_run` → `ConfigError(«Лимит N мест больше MAX_PLACES_PER_RUN=M»)`.
  - `@dataclass Summary(found: int = 0, leads: int = 0, real_site: int = 0, chains: int = 0, broken: int = 0, added: int = 0, duplicates: int = 0)` с `format() -> str`: `«Найдено {found} → лидов {leads} (отсеяно: сайт есть {real_site}, сети {chains}, битые {broken}) → новых в таблице {added}, дублей {duplicates}»`.
  - `process(raw_items: list[dict], niche: str, rules: Rules, today: date, summary: Summary) -> list[list]` — normalize → branch_counts по всем лидам этого запроса → qualify → score → to_row; обновляет счётчики.
  - `main(argv: list[str] | None = None, *, client=None, worksheet=None, today: date | None = None, now: datetime | None = None) -> int` — зависимости по умолчанию создаются из `Settings` (`ApifyClient(settings.apify_token)`, `open_worksheet(settings)`); в тестах передаются фейки. Ход: настройки и `require` нужных полей → jobs → `check_budget` (печать) → `fetch_places` по каждому job → `process` → все строки одной пачкой в `append_leads`. При исключении в `open_worksheet`/`append_leads` → `save_csv(rows, Path("out"), now)`, печать «Таблица недоступна: {ошибка}. Лиды сохранены в {путь}. Догрузить: python run.py --upload {путь}» → код 1. `--upload` читает CSV и вызывает `append_leads` (Apify не нужен, `APIFY_TOKEN` не требуется). `ConfigError`/`SourceError` → печать сообщения, код 1, таблица не трогается. Ноль результатов → сводка, код 0.

- [ ] **Step 1: Создать `batch.example.yaml`** — Алматы и Астана, по 3 ниши (стоматология, салон красоты, автосервис), `limit: 100`.

- [ ] **Step 2: Написать падающие тесты** `tests/test_run.py` (фейки из test_source/test_sheets вынести в `tests/fakes.py`; env передавать через `monkeypatch.setenv`):

```python
def test_end_to_end_with_fixture(monkeypatch, capsys):
    items = json.loads(Path("tests/fixtures/twogis_sample.json").read_text())
    ws = FakeWorksheet([])
    code = main(["--city", "Алматы", "--niche", "стоматология", "--limit", "15"],
                client=FakeClient(OK_RUN, items), worksheet=ws, today=date(2026, 10, 26))
    assert code == 0
    assert ws.values[0] == COLUMNS
    out = capsys.readouterr().out
    assert "Найдено" in out and "≈ $" in out

def test_budget_over_cap_aborts_before_apify():
    # MAX_PLACES_PER_RUN=100, --limit 200 → код 1, client.run_input is None, ws не тронут

def test_sheet_failure_saves_csv(tmp_path, monkeypatch):
    # worksheet.append_rows бросает Exception → код 1, в out/ один CSV с теми же строками

def test_upload_reads_csv_and_dedupes(tmp_path): ...   # не требует APIFY_TOKEN

def test_zero_results_is_not_error(): ...   # items=[] → код 0, "Найдено 0"

def test_source_error_exit_1_sheet_untouched(): ...

def test_batch_builds_city_x_niche_jobs(tmp_path): ...   # 2 города × 2 ниши → 4 Job, limit из файла
```

(для `test_sheet_failure_saves_csv` — `monkeypatch.chdir(tmp_path)` и копия `rules.yaml` туда, либо параметр `rules_path` в `main`; выбрать `monkeypatch.chdir` + копию.)

- [ ] **Step 3:** `.venv/bin/pytest tests/test_run.py -v` → FAIL.
- [ ] **Step 4: Реализовать `run.py`.** `logging.basicConfig(level=INFO, format="%(levelname)s %(message)s")`; в `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 5:** `.venv/bin/pytest -v` → весь набор зелёный.
- [ ] **Step 6: Commit** — `git commit -m "feat: CLI with single, batch and upload modes"`

---

### Task 8: CI, README и боевой прогон

**Files:**
- Modify: `.github/workflows/ci.yml` (перезаписать)
- Create: `README.md`

- [ ] **Step 1: Перезаписать CI**: Python 3.11, `pip install -r requirements.txt`, `ruff check .`, `pytest -q`. Локально: `.venv/bin/ruff check . && .venv/bin/pytest -q` → без ошибок.
- [ ] **Step 2: Написать `README.md`** на русском: что делает; установка venv; Apify (регистрация, токен → `.env`); Google (проект, включить Google Sheets API, сервисный аккаунт, JSON-ключ → `credentials.json`, расшарить таблицу на e-mail аккаунта, ID таблицы → `.env`); команды запуска (`--city/--niche`, `--batch`, `--upload`); описание колонок и что «Статус»/«Комментарий» — для пользователя; рабочее написание города из Task 2.
- [ ] **Step 3: Боевой прогон (нужен пользователь).** Пользователь проходит настройку Google по README. Запуск `.venv/bin/python run.py --city Алматы --niche "стоматология" --limit 30`. Ожидаемо: строка стоимости, сводка, строки в таблице с заголовком. Повторный запуск той же команды → `новых в таблице 0`. Пользователь ставит «написал» в одной строке → третий запуск другой ниши не меняет эту строку.
- [ ] **Step 4: Commit** — `git add .github README.md && git commit -m "chore: CI and setup README"`
