# Аудит сайтов v1.1 — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** бизнесы с настоящим, но плохим сайтом (не открывается / нет HTTPS / нет viewport / старый ©) становятся лидами `bad_site`.

**Architecture:** новый модуль `leadgen/site_audit.py` (чистая `check_site` + сетевой `http_fetch` + параллельный `audit_sites`); `qualify.apply_audit` переводит `real` → `bad_site`/`unchecked`; `run.process` вызывает аудит между qualify и score. Колонки таблицы не меняются.

**Tech Stack:** Python 3.11, `requests` (уже стоит транзитивно, делаем явной), `concurrent.futures.ThreadPoolExecutor`, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-10-26-site-audit-design.md`

## Global Constraints

- Тексты причин: «сайт не открывается», «нет HTTPS», «нет мобильной версии», «© {год}»; префикс причины «Плохой сайт: », разделитель «, »; «Сайт не проверен».
- Сигналы: `dead`, `no_https`, `no_mobile`, `old_copyright`. Новые site_type: `bad_site`, `unchecked`.
- `unknown`-статусы: 401, 403, 429, 503 и прочие 4xx кроме 404/410. `dead`-статусы: 404, 410, 5xx кроме 503.
- Значения по умолчанию: `timeout: 10`, `workers: 16`, `old_copyright_years: 3`, `points: {dead: 20, no_mobile: 20, no_https: 10, old_copyright: 5}`.
- Тело ответа читается не больше 1 МБ; один повтор только при таймауте.
- Тесты никогда не ходят в сеть: `tests/conftest.py` блокирует `requests`.
- Команды: `.venv/bin/pytest -q`, `.venv/bin/ruff check .` (в worktree `.venv` нет — создать: `python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt`).
- Не читать и не коммитить `.env`, `.env.example`, `credentials.json`.

## Review Focus

1. Viewport с атрибутами в другом порядке (`<meta content="width=device-width" name="viewport">`) или в одинарных кавычках — **есть** мобильная версия; ложное «нет мобильной версии» позорит в переписке с клиентом. → Task 2.
2. URL из 2ГИС вида `http://rstom.kz/` при рабочем https — сигнала `no_https` нет; путь `http://site.kz/ru/` сохраняется при замене схемы. → Task 2.
3. `© 2009–2026`, `©2019` без пробела, `Copyright © 2019` — берётся максимальный год, будущие годы игнорируются. → Task 2.
4. Пропал интернет / VPN: все проверенные сайты (≥ 5) оказались `dead` → это не лиды; все результаты переводятся в `unknown` с предупреждением «похоже, нет доступа в интернет». → Task 3 (дополнение к разделу 5 спеки).
5. Сайт плюс соцсеть в одной карточке (`drbabur.kz` + tiktok) — аудитируется только настоящий домен; несколько филиалов с одним сайтом проверяются один раз. → Task 3, Task 4.

---

### Task 1: Настройки аудита и защита тестов от сети

**Files:**
- Modify: `leadgen/config.py` (dataclass `Rules`, `load_rules`)
- Modify: `rules.yaml` (секция `audit` в конце, с комментариями как в спеке, раздел 4)
- Modify: `requirements.txt` (`requests>=2.31,<3`)
- Create: `tests/conftest.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `AuditRules(timeout: float, workers: int, old_copyright_years: int, points: dict[str, int])` в `leadgen/config.py`; `Rules.audit: AuditRules` (последнее поле, с `field(default_factory=AuditRules)`); у `AuditRules` все поля со значениями по умолчанию из Global Constraints.

- [ ] **Step 1: Тесты**

```python
def test_load_rules_reads_audit_section():
    a = load_rules("rules.yaml").audit
    assert (a.timeout, a.workers, a.old_copyright_years) == (10, 16, 3)
    assert a.points == {"dead": 20, "no_mobile": 20, "no_https": 10, "old_copyright": 5}

def test_rules_without_audit_section_use_defaults(tmp_path):
    text = Path("rules.yaml").read_text(encoding="utf-8").split("\naudit:")[0]
    (tmp_path / "r.yaml").write_text(text, encoding="utf-8")
    assert load_rules(tmp_path / "r.yaml").audit == AuditRules()

def test_network_is_blocked_in_tests():
    import requests
    with pytest.raises(RuntimeError, match="сеть"):
        requests.get("https://example.com")
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_config.py -q` → FAIL (`AuditRules` не существует).
- [ ] **Step 3:** реализовать `AuditRules`, чтение `data.get("audit") or {}` с подстановкой значений по умолчанию для отсутствующих ключей; `tests/conftest.py` — autouse-фикстура, которая `monkeypatch.setattr(requests.sessions.Session, "request", ...)` бросает `RuntimeError("тесты не ходят в сеть")`.
- [ ] **Step 4:** `.venv/bin/pytest -q` → всё зелёное.
- [ ] **Step 5:** `git commit -m "feat: audit settings in rules.yaml, block network in tests"`

---

### Task 2: `check_site` — логика сигналов

**Files:**
- Create: `leadgen/site_audit.py`
- Test: `tests/test_site_audit.py`

**Interfaces:**
- Consumes: `AuditRules` (Task 1).
- Produces:
  - `Page(status: int, final_url: str, html: str)` — dataclass; `html = ""` для не-HTML ответа.
  - `class Unreachable(Exception)`, `class BadCert(Exception)`.
  - `Fetch = Callable[[str], Page]`.
  - `Audit(url: str, verdict: str, signals: tuple[str, ...] = (), labels: tuple[str, ...] = ())`, verdict ∈ `good | bad | unknown`.
  - `check_site(url: str, fetch: Fetch, year: int, rules: AuditRules) -> Audit`.

Алгоритм — раздел 3 спеки. Замена схемы: `https://` + всё после `://` (или вся строка, если схемы нет); то же для `http://`. Порядок сигналов и labels: `no_https`, `no_mobile`, `old_copyright`. `dead` → `Audit(url, "bad", ("dead",), ("сайт не открывается",))`.

Viewport: `<meta` … `name\s*=\s*["']?viewport` в пределах одного тега, без учёта регистра, атрибуты в любом порядке. Копирайт: маркер `©|&copy;|&#169;|copyright` (без учёта регистра), годы `(19|20)\d\d` в следующих 60 символах, берутся `1990 <= y <= year`, максимум; сигнал, если `max <= year - old_copyright_years`, label `f"© {max}"`.

- [ ] **Step 1: Тесты.** В `tests/fakes.py` (их переиспользует Task 6): фейк `fake_fetch(pages: dict[str, Page | Exception]) -> Fetch` (исключение бросается, отсутствующий URL → `Unreachable`). `GOOD_HTML = '<html><head><meta name="viewport" content="width=device-width"></head><body>© 2025</body></html>'`, `year=2026`, `R = AuditRules()`.

```python
def test_good_site():
    a = check_site("http://rstom.kz/", fake_fetch({"https://rstom.kz/": Page(200, "https://rstom.kz/", GOOD_HTML)}), 2026, R)
    assert a == Audit("http://rstom.kz/", "good")

@pytest.mark.parametrize("exc", [Unreachable("dns"), Unreachable("timeout")])
def test_dead_when_both_schemes_unreachable(exc):
    assert check_site("x.kz", fake_fetch({"https://x.kz": exc, "http://x.kz": exc}), 2026, R).signals == ("dead",)

@pytest.mark.parametrize("status", [404, 410, 500, 502])
def test_dead_status(status): ...            # verdict "bad", signals ("dead",), labels ("сайт не открывается",)

@pytest.mark.parametrize("status", [401, 403, 429, 503, 400])
def test_unknown_status(status): ...         # verdict "unknown", signals ()

def test_bad_cert_falls_back_to_http():      # https → BadCert, http → GOOD_HTML  ⇒ ("no_https",), ("нет HTTPS",)
def test_https_unreachable_http_works():     # https → Unreachable, http → GOOD_HTML ⇒ ("no_https",)
def test_https_redirects_to_http():          # final_url "http://x.kz/" ⇒ ("no_https",)
def test_path_kept_when_switching_scheme():  # "http://site.kz/ru/" запрашивает "https://site.kz/ru/"
def test_no_viewport():                      # ⇒ ("no_mobile",), ("нет мобильной версии",)

@pytest.mark.parametrize("meta", [
    '<meta content="width=device-width" name="viewport">',
    "<META NAME='viewport' content='width=device-width'>",
    '<meta name=viewport content="width=device-width">',
])
def test_viewport_variants_count_as_mobile(meta): ...   # signals ()

@pytest.mark.parametrize("footer,label", [
    ("© 2017 Клиника", "© 2017"), ("©2019", "© 2019"), ("Copyright © 2019 All rights", "© 2019"),
    ("&copy; 2015-2018", "© 2018"), ("&#169; 2020", "© 2020"),
])
def test_old_copyright(footer, label): ...              # signals ("old_copyright",), labels (label,)

@pytest.mark.parametrize("footer", ["© 2009–2026", "© 2023", "© 2030", "Основано в 2010", ""])
def test_fresh_or_missing_copyright_no_signal(footer): ...

def test_non_html_skips_content_checks():   # Page(200, url, "") ⇒ verdict "good"
def test_all_signals_order():               # http-only, без viewport, © 2015 ⇒ ("no_https", "no_mobile", "old_copyright")
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_site_audit.py -q` → FAIL (модуля нет).
- [ ] **Step 3:** реализовать `Page`, исключения, `Audit`, `check_site` в `leadgen/site_audit.py`.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_site_audit.py -q` → PASS.
- [ ] **Step 5:** `git commit -m "feat: site audit signals"`

---

### Task 3: `http_fetch` и параллельный `audit_sites`

**Files:**
- Modify: `leadgen/site_audit.py`
- Test: `tests/test_site_audit.py`

**Interfaces:**
- Consumes: `check_site`, `Page`, `Unreachable`, `BadCert`, `Audit`, `Fetch` (Task 2); `AuditRules` (Task 1).
- Produces:
  - `http_fetch(url: str, timeout: float) -> Page`.
  - `AuditRun(results: dict[str, Audit], interrupted: bool = False)`.
  - `audit_sites(urls: list[str], rules: AuditRules, year: int, fetch: Fetch | None = None) -> AuditRun`; `fetch=None` → `functools.partial(http_fetch, timeout=rules.timeout)`.

`http_fetch`: `requests.get(url, timeout=timeout, stream=True, allow_redirects=True, headers={"User-Agent": <обычный Chrome UA>})`; тело — до 1 МБ через `iter_content`; декодирование по `resp.encoding` из заголовка, иначе utf-8, `errors="replace"`; `html = ""`, если в `Content-Type` нет `html`. `requests.exceptions.SSLError` → `BadCert`; `Timeout` → один повтор, потом `Unreachable`; прочие `RequestException` → `Unreachable`.

`audit_sites`: уникальные URL в порядке появления; `ThreadPoolExecutor(max_workers=rules.workers)`; исключение в одной проверке → `log.warning` + `Audit(url, "unknown")`. `KeyboardInterrupt` → `executor.shutdown(wait=False, cancel_futures=True)`, вернуть готовое с `interrupted=True`. После сбора: если результатов ≥ 5 и у всех `signals == ("dead",)` → все переводятся в `Audit(url, "unknown")`, `log.warning("Все сайты не открылись — похоже, нет доступа в интернет; сайты не проверены")`.

- [ ] **Step 1: Тесты**

```python
def test_http_fetch_maps_ssl_error(monkeypatch):        # requests.get бросает SSLError ⇒ BadCert
def test_http_fetch_retries_timeout_once(monkeypatch):  # 2 вызова Timeout ⇒ Unreachable, calls == 2
def test_http_fetch_connection_error(monkeypatch):      # ConnectionError ⇒ Unreachable, calls == 1
def test_http_fetch_page(monkeypatch):                  # фейковый ответ: status 200, url, headers text/html, iter_content
                                                         # ⇒ Page(200, final_url, html); не-HTML ⇒ html == ""

def test_audit_sites_checks_each_url_once():
    calls = []
    def fetch(u): calls.append(u); return Page(200, u, GOOD_HTML)
    run_ = audit_sites(["a.kz", "b.kz", "a.kz"], AuditRules(workers=4), 2026, fetch)
    assert set(run_.results) == {"a.kz", "b.kz"} and sorted(calls) == ["https://a.kz", "https://b.kz"]
    assert run_.interrupted is False

def test_audit_sites_exception_is_unknown():   # fetch бросает ValueError ⇒ results[u].verdict == "unknown"
def test_all_dead_means_no_internet():         # 5 URL, все Unreachable ⇒ все verdict "unknown"
def test_few_dead_are_still_dead():            # 4 URL, все Unreachable ⇒ все signals ("dead",)
def test_interrupt_returns_partial():          # fetch бросает KeyboardInterrupt для одного URL при workers=1
                                               # ⇒ interrupted True, исключение наружу не летит
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_site_audit.py -q` → новые тесты FAIL.
- [ ] **Step 3:** реализовать `http_fetch`, `AuditRun`, `audit_sites`. `KeyboardInterrupt` внутри рабочего потока ловится на `future.result()` в основном потоке — обрабатывать так же, как Ctrl-C.
- [ ] **Step 4:** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5:** `git commit -m "feat: parallel site audit over HTTP"`

---

### Task 4: `apply_audit` в qualify

**Files:**
- Modify: `leadgen/qualify.py`
- Test: `tests/test_qualify.py`

**Interfaces:**
- Consumes: `Audit` (Task 2).
- Produces:
  - `Qualification` получает поля `site: str = ""`, `signals: tuple[str, ...] = ()`; комментарий site_type дополнить `bad_site | unchecked`.
  - `real_urls(lead: Lead, rules: Rules) -> list[str]` — URL, у которых `classify_url(...)[0] == "real"`.
  - `apply_audit(q: Qualification, lead: Lead, audits: dict[str, Audit], rules: Rules) -> Qualification` — правила в спеке, раздел 4; URL, которого нет в `audits`, считается `unknown`.

- [ ] **Step 1: Тесты**

```python
REAL = Qualification(False, "real", "Сайт есть")
BAD = Audit("http://x.kz", "bad", ("no_mobile", "old_copyright"), ("нет мобильной версии", "© 2017"))

def test_real_urls_skip_socials():
    assert real_urls(lead(urls=["http://drbabur.kz", "http://www.tiktok.com/@dr.babur"]), rules) == ["http://drbabur.kz"]

def test_bad_site_becomes_lead():
    q = apply_audit(REAL, lead(urls=["http://x.kz"]), {"http://x.kz": BAD}, rules)
    assert q == Qualification(True, "bad_site", "Плохой сайт: нет мобильной версии, © 2017",
                              site="http://x.kz", signals=("no_mobile", "old_copyright"))

def test_one_good_site_is_not_lead():          # два URL: BAD и good ⇒ REAL
def test_unknown_is_unchecked():               # good отсутствует, есть unknown ⇒ Qualification(False, "unchecked", "Сайт не проверен")
def test_missing_audit_is_unchecked():         # audits == {} ⇒ unchecked
def test_non_real_untouched():                 # Qualification(True, "social", "...") возвращается как есть
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_qualify.py -q` → FAIL.
- [ ] **Step 3:** реализовать.
- [ ] **Step 4:** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5:** `git commit -m "feat: requalify real sites by audit result"`

---

### Task 5: Балл и строка таблицы для `bad_site`

**Files:**
- Modify: `leadgen/score.py`, `leadgen/sheets.py` (`to_row`)
- Test: `tests/test_score.py`, `tests/test_sheets.py`

**Interfaces:**
- Consumes: `Qualification.signals`, `Qualification.site` (Task 4); `Rules.audit.points` (Task 1).
- Produces: `score()` и `to_row()` с прежними сигнатурами.

- [ ] **Step 1: Тесты**

```python
def test_bad_site_readiness_is_max_of_signals():
    q = Qualification(True, "bad_site", "x", site="http://x.kz", signals=("no_https", "old_copyright"))
    assert score(lead(), q, rules) == 10

def test_bad_site_example_is_100():
    q = Qualification(True, "bad_site", "x", site="http://x.kz", signals=("no_mobile",))
    l_ = lead(reviews=954, rating=4.8, whatsapp="https://wa.me/77011234567")
    assert score(l_, q, rules) == 100

def test_to_row_uses_audited_site():   # lead(urls=["http://www.tiktok.com/@x", "http://x.kz"]), q.site="http://x.kz"
                                       # ⇒ d["Что вместо сайта"] == "http://x.kz", d["Причина"] == q.reason
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_score.py tests/test_sheets.py -q` → FAIL.
- [ ] **Step 3:** в `score` для `bad_site` готовность = `max((rules.audit.points.get(s, 0) for s in q.signals), default=0)`, ветка «соцсети в карточке» к `bad_site` не применяется; в `to_row` — `q.site or (lead.urls[0] if lead.urls else "")`.
- [ ] **Step 4:** `.venv/bin/pytest -q` → PASS.
- [ ] **Step 5:** `git commit -m "feat: score and sheet row for bad sites"`

---

### Task 6: Встраивание в CLI

**Files:**
- Modify: `run.py` (`Summary`, `parse_args`, `process`, `main`, docstring)
- Test: `tests/test_run.py`

**Interfaces:**
- Consumes: `audit_sites`, `AuditRun`, `Fetch`, `http_fetch` (Task 3); `real_urls`, `apply_audit` (Task 4).
- Produces:
  - `Summary`: новые поля `bad_site: int = 0`, `unchecked: int = 0`, `interrupted: bool = False`; `format()` →
    `Найдено {found} → лидов {leads}, из них с плохим сайтом {bad_site} (отсеяно: сайт есть {real_site}, не проверен {unchecked}, сети {chains}, битые {broken}) → новых в таблице {added}, дублей {duplicates}`.
  - `parse_args`: `--no-audit` (`store_true`, help «не проверять существующие сайты (как в v1)»).
  - `process(raw_items, niche, rules, today, summary, fetch: Fetch | None = None)` — `fetch is None` ⇒ без аудита; иначе собрать `real_urls` всех `real`, напечатать `Проверяю сайты: {n}…`, `audit_sites(urls, rules.audit, today.year, fetch)`, при `interrupted` — `summary.interrupted = True`; затем `apply_audit` для каждого и подсчёт: `bad_site` идёт в `leads` и в `bad_site`, `unchecked` — в `unchecked`.
  - `main(..., fetch: Fetch | None = None)`: `--no-audit` ⇒ передавать `None`; иначе `fetch or partial(http_fetch, timeout=rules.audit.timeout)`. После задания с `summary.interrupted` печатать «Прервано — сохраняю то, что уже собрано» и не запускать остальные задания; итоговый код 1.

- [ ] **Step 1: Тесты.** В `call()` добавить параметр `fetch=None` → по умолчанию фейк, отдающий хороший сайт для любого URL (`Page(200, u, GOOD_HTML)` из `tests/fakes.py`), и передавать `run.main(..., fetch=fetch)`. Существующие ожидания end-to-end («лидов 4», «сайт есть 1») сохраняются.

```python
def test_bad_site_becomes_lead_end_to_end(capsys):
    code, ws, _ = call([...стоматология...], fetch=lambda u: Page(200, u, "<html>© 2015</html>"))
    rows = {r[PID]: dict(zip(COLUMNS, r)) for r in ws.values[1:]}
    assert rows["70000001000002"]["Причина"] == "Плохой сайт: нет мобильной версии, © 2015"
    assert rows["70000001000002"]["Что вместо сайта"] == "https://example-clinic.kz"
    assert "лидов 5, из них с плохим сайтом 1" in capsys.readouterr().out

def test_no_audit_never_fetches(capsys):       # fetch бросает AssertionError; ["--no-audit", ...] ⇒ code 0, «сайт есть 1»
def test_blocked_site_counted_unchecked(capsys):  # fetch → Page(403, …) ⇒ «не проверен 1», 70000001000002 не в таблице
def test_interrupt_during_audit_keeps_leads(isolated, capsys):
    # batch из 2 ниш; fetch бросает KeyboardInterrupt ⇒ code 1, лиды первой ниши в таблице,
    # второе задание не запускалось (client.calls == 1 через счётчик как в _FlakyClient), «Прервано» в выводе
def test_upload_does_not_audit(isolated, monkeypatch):  # --upload с fetch, бросающим AssertionError ⇒ code 0
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_run.py -q` → новые тесты FAIL.
- [ ] **Step 3:** реализовать.
- [ ] **Step 4:** `.venv/bin/pytest -q && .venv/bin/ruff check .` → всё зелёное.
- [ ] **Step 5:** `git commit -m "feat: audit real sites in CLI, --no-audit flag"`

---

### Task 7: README и финальная проверка

**Files:**
- Modify: `README.md`

- [ ] **Step 1:** README: в описании — «или сайт есть, но плохой (не открывается, нет HTTPS, нет мобильной версии, старый ©)»; в «Запуск» — `--no-audit`; пример сводки — новый формат из Task 6; в «Настройка правил» — секция `audit` (таймаут, параллельность, порог лет, баллы); в таблице колонок — «Что вместо сайта / Причина» для плохого сайта содержит адрес сайта и его проблемы; заметка: сайты за бот-защитой (403/503) не проверяются и идут в «не проверен».
- [ ] **Step 2:** `.venv/bin/pytest -q && .venv/bin/ruff check .` → зелёное; `git status` без `.env`/`credentials.json`.
- [ ] **Step 3:** `git commit -m "docs: README for site audit"`
