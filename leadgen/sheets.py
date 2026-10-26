"""Выгрузка лидов в Google Таблицу (только дозапись) и запасной CSV."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from leadgen.config import Settings
from leadgen.models import Lead
from leadgen.qualify import Qualification

COLUMNS = [
    "Балл", "Название", "Рубрика", "Город", "Адрес", "Телефон", "WhatsApp", "Instagram",
    "Что вместо сайта", "Причина", "Рейтинг", "Отзывы", "Ссылка 2ГИС", "Найдено", "Ниша",
    "placeId", "Статус", "Комментарий",
]
_SCORE = COLUMNS.index("Балл")
_PID = COLUMNS.index("placeId")


@dataclass
class AppendResult:
    added: int
    duplicates: int


def to_row(lead: Lead, q: Qualification, score: int, niche: str, found: date) -> list[Any]:
    values = {
        "Балл": score,
        "Название": lead.name,
        "Рубрика": lead.category,
        "Город": lead.city,
        "Адрес": lead.address,
        "Телефон": lead.phones[0] if lead.phones else "",
        "WhatsApp": lead.whatsapp,
        "Instagram": lead.instagram,
        "Что вместо сайта": q.site or (lead.urls[0] if lead.urls else ""),
        "Причина": q.reason,
        "Рейтинг": lead.rating,
        "Отзывы": lead.reviews,
        "Ссылка 2ГИС": lead.twogis_url,
        "Найдено": found.isoformat(),
        "Ниша": niche,
        "placeId": lead.place_id,
        "Статус": "новый",
        "Комментарий": "",
    }
    return ["" if values[c] is None else values[c] for c in COLUMNS]


def _score_of(row: list[Any]) -> int:
    try:
        return int(row[_SCORE])
    except (TypeError, ValueError):
        return 0


_NUMERIC = {COLUMNS.index(c) for c in ("Балл", "Рейтинг", "Отзывы")}
_AS_TEXT = {COLUMNS.index(c) for c in ("placeId", "Телефон")}


def _number(value: str) -> Any:
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    return value


def _cell(i: int, value: Any) -> Any:
    """Готовит значение к USER_ENTERED: ссылки остаются кликабельными, а длинные id,
    телефоны с «+» и строки вида «=…» не превращаются в числа/формулы."""
    if not isinstance(value, str) or value == "":
        return value
    if i in _NUMERIC:
        return _number(value)
    if i in _AS_TEXT or value[0] in "=+-@":
        return "'" + value
    return value


def append_leads(ws: Any, rows: list[list[Any]]) -> AppendResult:
    existing = ws.get_all_values()
    header = COLUMNS
    if not existing or not any(str(c).strip() for c in existing[0]):  # gspread: пустой лист → [[]]
        ws.append_rows([COLUMNS], value_input_option="USER_ENTERED")
        seen: set[str] = set()
    else:
        header = existing[0]
        if "placeId" not in header:
            raise ValueError("В первой строке листа нет колонки «placeId» — не могу проверить дубли")
        idx = header.index("placeId")
        seen = {r[idx] for r in existing[1:] if len(r) > idx and r[idx]}

    new: list[list[Any]] = []
    for r in rows:
        pid = str(r[_PID])
        if pid in seen:
            continue
        seen.add(pid)
        new.append(r)

    if new:
        new.sort(key=_score_of, reverse=True)
        cells = [[_cell(i, v) for i, v in enumerate(r)] for r in new]
        # пользователь мог переставить или добавить колонки — раскладываем по заголовкам листа
        if header != COLUMNS:
            cells = [[dict(zip(COLUMNS, r)).get(h, "") for h in header] for r in cells]
        # INSERT_ROWS: вставлять новые строки, а не писать поверх того, что ниже таблицы
        ws.append_rows(cells, value_input_option="USER_ENTERED", insert_data_option="INSERT_ROWS")
    return AppendResult(added=len(new), duplicates=len(rows) - len(new))


def save_csv(rows: list[list[Any]], out_dir: Path, now: datetime) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"leads_{now:%Y-%m-%d_%H%M%S}"
    for n in range(1, 1000):
        path = out_dir / (f"{stem}.csv" if n == 1 else f"{stem}_{n}.csv")
        try:
            f = path.open("x", newline="", encoding="utf-8-sig")  # "x": никогда не затираем несданные лиды
        except FileExistsError:
            continue
        with f:
            writer = csv.writer(f)
            writer.writerow(COLUMNS)
            writer.writerows(rows)
        return path
    raise FileExistsError(f"Не удалось подобрать свободное имя для {stem}.csv")


def read_csv(path: Path) -> list[list[str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        return list(csv.reader(f))[1:]


def open_worksheet(settings: Settings, title: str = "Лиды") -> Any:
    import gspread

    book = gspread.service_account(filename=settings.service_account_file).open_by_key(settings.sheet_id)
    try:
        return book.worksheet(title)
    except gspread.WorksheetNotFound:
        return book.add_worksheet(title=title, rows=1000, cols=len(COLUMNS))
