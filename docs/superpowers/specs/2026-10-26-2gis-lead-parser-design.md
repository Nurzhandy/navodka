# Парсер лидов из 2ГИС — дизайн v1

Дата: 2026-10-26

## 1. Цель

Находить в Казахстане бизнесы, у которых нет нормального сайта, и складывать их в Google Таблицу с контактами, причиной и баллом «насколько горячий лид». Пользователь (веб-разработчик) потом пишет им вручную и ведёт статусы прямо в таблице.

**Успех v1:** одной командой по городу и нише получить в таблице список новых лидов без дублей, отсортированный по баллу, где у большинства есть кликабельный WhatsApp.

**Вне v1:** проверка качества существующих сайтов, Instagram/личные бренды, автоматические рассылки, Telegram-бот, веб-панель. Ядро проектируется так, чтобы их можно было добавить без переписывания.

## 2. Архитектура

```
run.py (CLI)
  → sources/twogis_apify.py   сырые карточки 2ГИС через Apify
  → models.py                 нормализация в Lead
  → qualify.py                лид или нет + причина
  → score.py                  балл 0–100
  → sheets.py                 дозапись в Google Таблицу (fallback: CSV)
config.py                     настройки из .env + rules.yaml
```

Каждый модуль — одна задача и понятный интерфейс:

| Модуль | Вход | Выход |
|---|---|---|
| `sources/twogis_apify.py` | город, ниша, лимит | `list[dict]` сырых карточек |
| `models.py` | сырая карточка | `Lead` (dataclass) или `None` при битых данных |
| `qualify.py` | `Lead`, список всех лидов прогона (для подсчёта филиалов) | `Qualification(is_lead: bool, site_type: str, reason: str)` |
| `score.py` | `Lead`, `Qualification`, веса | `int` 0–100 |
| `sheets.py` | список отобранных лидов | число добавленных строк |

Новый источник (Instagram) = новый файл в `sources/` + свой тип в `qualify.py`; `score.py` и `sheets.py` не меняются.

**Стек:** Python 3.11, `apify-client`, `gspread` + `google-auth`, `pyyaml`, `python-dotenv`, `pytest`.

## 3. Источник данных

Apify-актор `dami_studio/2gis-places-scraper` (~$0.5 за 1000 мест; $5 бесплатного кредита в месяц ≈ 10 000 мест).

Вход актора: `searchQueries=[ниша]`, `city=город`, `maxItems=limit` (+ `max_items` платформы как потолок оплаты). `locale` не передаётся: с `ru_RU` актор не находит места в КЗ (пробный запуск 2026-10-26).

Используемые поля выхода: `placeId`, `organizationId`, `name`, `address`, `city`, `categoryPrimary`, `categories`, `phone`, `phones`, `website`, `websites`, `socialProfiles[{type,url}]`, `rating`, `reviewCount`, `url` (ссылка на карточку 2ГИС), `chainBranchCount` (число филиалов).

Служебные строки актора: `{"_diagnostic": true, "errorCode": "CITY_NOT_FOUND" | "NO_RESULTS"}` — отбрасываются; `CITY_NOT_FOUND` → ошибка «город не найден». Реальная выборка: `tests/fixtures/twogis_real_almaty.json`.

**Проверить на пробном запуске (первая задача реализации):** работает ли город «Алматы»/«Almaty»; приходит ли Instagram в `socialProfiles`; точные имена полей. Ответ сохранить как фикстуру `tests/fixtures/twogis_sample.json`. Если актор не подходит — заменить на другой 2ГИС-актор, не меняя интерфейс модуля.

## 4. Модель Lead

```
place_id, org_id, name, category, city, address,
phones: list[str], urls: list[str],          # website + websites, без дублей
socials: dict[type → url],                   # из socialProfiles
whatsapp: str | None,                        # wa.me ссылка
instagram: str | None,
rating: float | None, reviews: int,
twogis_url: str
```

**WhatsApp:** берётся из `socialProfiles` (type whatsapp) или из URL вида wa.me / api.whatsapp.com. Если нет — и есть мобильный номер `+7 7xx…` — генерируется `https://wa.me/77xxxxxxxxx`. Городские номера (+7 727…, +7 717… и т.п.) не используются.

**Instagram:** из `socialProfiles` или из URL с доменом instagram.com.

Карточка без `placeId` или `name` → `None` + предупреждение в лог.

## 5. Фильтр (qualify.py)

Каждый URL классифицируется по домену (списки — в `rules.yaml`):

| site_type | Домены (стартовый список) | Причина в таблице |
|---|---|---|
| `none` | URL нет | Нет сайта |
| `social` | instagram.com, facebook.com, vk.com, tiktok.com, ok.ru | Вместо сайта {Instagram/…} |
| `messenger` | wa.me, api.whatsapp.com, whatsapp.com, t.me | Вместо сайта {WhatsApp/Telegram} |
| `linkpage` | taplink.cc, taplink.ws, taplink.at, linktr.ee, hipolink.me, hipolink.net, msha.ke, mssg.me, 2gis.biz (бесплатная визитка 2ГИС) | Вместо сайта {Taplink/…} |
| `aggregator` | 2gis.kz, 2gis.ru, yandex.kz, yandex.ru, olx.kz, kaspi.kz, satu.kz, google.com, zapis.kz | Только карточка на агрегаторе |
| `real` | всё остальное | — |

Правила:
1. Хотя бы один URL типа `real` → **не лид**.
2. Иначе → лид. `site_type` — «лучший» из найденных по приоритету `linkpage > social > messenger > aggregator > none`.
3. Сеть: если `max(chainBranchCount, число филиалов organizationId в выдаче) > max_branches` (по умолчанию 10) → **не лид** («Сеть»).
4. Сравнение доменов — по хосту без `www.` и с учётом поддоменов (`m.instagram.com` → instagram.com). Битый URL считается отсутствующим.

## 6. Балл (score.py)

Веса и пороги — в `rules.yaml`. Значения по умолчанию:

| Компонент | Правило | Макс |
|---|---|---|
| Активность | отзывы: 0 → 0; 1–9 → 10; 10–49 → 25; 50–199 → 40; 200+ → 50 | 50 |
| Качество | рейтинг ≥4.5 → 15; ≥4.0 → 10; ≥3.5 → 5; иначе/нет → 0 | 15 |
| Готовность к онлайну | `linkpage` → 20; `social`/`messenger` → 15; `none`/`aggregator`, но есть соцсети в карточке → 10; иначе → 0 | 20 |
| Связь | есть WhatsApp → 15; только телефон → 8; ничего → 0 | 15 |

Итог — сумма, ограниченная 0–100. Пример: 120 отзывов, 4.7, Taplink, WhatsApp → 40+15+20+15 = 90.

## 7. Google Таблица (sheets.py)

Лист «Лиды». Колонки (в этом порядке):

Балл · Название · Рубрика · Город · Адрес · Телефон · WhatsApp · Instagram · Что вместо сайта · Причина · Рейтинг · Отзывы · Ссылка 2ГИС · Найдено · Ниша · placeId · **Статус** · **Комментарий**

- Если лист пустой — скрипт пишет заголовок.
- Перед записью читается колонка `placeId`; лиды с уже существующим `placeId` пропускаются.
- Новые строки только **дописываются** в конец (`append_rows`), существующие строки никогда не изменяются — так «Статус»/«Комментарий» пользователя в безопасности.
- Новые строки в пачке отсортированы по баллу по убыванию; поле «Статус» = «новый».
- Ссылки (WhatsApp, Instagram, 2ГИС) пишутся как обычные URL — Google Таблицы делают их кликабельными.

**Fallback:** любая ошибка Google API → лиды прогона сохраняются в `out/leads_YYYY-MM-DD_HHMMSS.csv` (существующий файл никогда не перезаписывается) с теми же колонками; команда `python run.py --upload out/<файл>.csv` догружает их (с той же дедупликацией).

## 8. CLI и конфигурация

```
python run.py --city Алматы --niche "стоматология" [--limit 200]
python run.py --batch batch.yaml            # список {city, niches[]}
python run.py --upload out/leads_....csv
```

`.env`:
```
APIFY_TOKEN=
APIFY_ACTOR_ID=dami_studio/2gis-places-scraper
GOOGLE_SERVICE_ACCOUNT_FILE=credentials.json
GOOGLE_SHEET_ID=
DEFAULT_LIMIT=200
MAX_PLACES_PER_RUN=2000        # жёсткий потолок на прогон (и на весь batch)
PRICE_PER_1000=0.5             # для оценки стоимости
```

`rules.yaml` — списки доменов, веса балла, `max_branches`.

**Перед запуском** выводится оценка: `Запрос до N мест ≈ $X`. Если суммарный лимит превышает `MAX_PLACES_PER_RUN` — отказ с сообщением.

**После прогона** — сводка: найдено N → после фильтра M (отсеяно: сайт есть K, сети S, битые B) → новых в таблице P, дублей D.

## 9. Ошибки

| Ситуация | Поведение |
|---|---|
| Нет/неверный APIFY_TOKEN | сообщение, выход с кодом 1 до запуска актора |
| Актор завершился с ошибкой / город не найден | понятное сообщение, таблица не трогается |
| Ошибка Google API | сохранение в CSV (раздел 7), выход с кодом 1 |
| Битая карточка | пропуск + предупреждение в лог, прогон продолжается |
| 0 результатов | сводка «ничего не найдено», не ошибка |

## 10. Тесты

- `test_qualify.py`: каждый `site_type`; несколько URL с одним `real`; поддомены и `www`; битый URL; отсев сети.
- `test_score.py`: каждая граница порогов; пример из раздела 6 = 90; лид без контактов.
- `test_models.py`: нормализация фикстуры реального ответа Apify; генерация wa.me из мобильного и игнор городского номера.
- `test_sheets.py`: с фейковым worksheet — заголовок на пустом листе, пропуск дублей, только append, сортировка по баллу; fallback в CSV при исключении.
- Внешние сервисы в тестах не вызываются.

## 11. Безопасность и правила

- Ключи только в `.env` и `credentials.json`, оба в `.gitignore`; `out/` тоже в `.gitignore`.
- Собираются только публичные бизнес-контакты из карточек организаций.
- Рассылка не автоматизируется: скрипт только готовит список.
