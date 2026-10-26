from datetime import date, datetime

from leadgen.qualify import Qualification
from leadgen.sheets import COLUMNS, AppendResult, append_leads, read_csv, save_csv, to_row
from tests.factories import lead
from tests.fakes import FakeWorksheet

PID = COLUMNS.index("placeId")


def row(place_id: str, points: int) -> list:
    return to_row(lead(place_id=place_id), Qualification(True, "none", "Нет сайта"), points, "кафе", date(2026, 10, 26))


def test_columns_exact_order():
    assert COLUMNS == ["Балл", "Название", "Рубрика", "Город", "Адрес", "Телефон", "WhatsApp", "Instagram",
                       "Что вместо сайта", "Причина", "Рейтинг", "Отзывы", "Ссылка 2ГИС", "Найдено", "Ниша",
                       "placeId", "Статус", "Комментарий"]


def test_to_row_fields():
    r = to_row(lead(place_id="9", phones=["8 701", "8 702"], urls=["https://taplink.cc/x"], rating=None),
               Qualification(True, "linkpage", "Вместо сайта Taplink"), 77, "кафе", date(2026, 10, 26))
    d = dict(zip(COLUMNS, r))
    assert d["Балл"] == 77 and d["Телефон"] == "8 701" and d["Что вместо сайта"] == "https://taplink.cc/x"
    assert d["Причина"] == "Вместо сайта Taplink" and d["Рейтинг"] == "" and d["WhatsApp"] == ""
    assert d["Найдено"] == "2026-10-26" and d["Ниша"] == "кафе" and d["placeId"] == "9"
    assert d["Статус"] == "новый" and d["Комментарий"] == ""
    assert len(r) == len(COLUMNS)


def test_empty_sheet_gets_header_then_rows_sorted_by_score():
    ws = FakeWorksheet([])
    r = append_leads(ws, [row("1", 50), row("2", 90)])
    assert ws.values[0] == COLUMNS
    assert [x[PID] for x in ws.values[1:]] == ["2", "1"]
    assert r == AppendResult(added=2, duplicates=0)


def test_existing_place_ids_skipped_and_old_rows_untouched():
    old = [str(v) for v in row("1", 50)]
    old[COLUMNS.index("Статус")] = "написал"
    ws = FakeWorksheet([COLUMNS, old])
    r = append_leads(ws, [row("1", 99), row("3", 10)])
    assert ws.values[1] == old
    assert [x[PID] for x in ws.values[2:]] == ["3"]
    assert r == AppendResult(added=1, duplicates=1)


def test_duplicate_within_batch_written_once():
    ws = FakeWorksheet([COLUMNS])
    assert append_leads(ws, [row("7", 10), row("7", 20)]) == AppendResult(1, 1)
    assert len(ws.values) == 2


def test_place_id_column_found_by_header_name():
    header = ["Мои заметки", *COLUMNS]
    ws = FakeWorksheet([header, ["", *row("5", 10)]])
    assert append_leads(ws, [row("5", 10)]) == AppendResult(0, 1)
    assert ws.append_calls == 0


def test_nothing_new_makes_no_write():
    ws = FakeWorksheet([COLUMNS])
    assert append_leads(ws, []) == AppendResult(0, 0)
    assert ws.append_calls == 0


def test_csv_rows_sort_numerically():
    ws = FakeWorksheet([COLUMNS])
    rows = [[str(v) for v in row("1", 9)], [str(v) for v in row("2", 10)]]
    append_leads(ws, rows)
    assert [x[PID] for x in ws.values[1:]] == ["2", "1"]


def test_csv_roundtrip(tmp_path):
    p = save_csv([row("1", 5)], tmp_path, datetime(2026, 10, 26, 14, 5))
    assert p.name == "leads_2026-10-26_1405.csv"
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
    back = read_csv(p)
    assert len(back) == 1 and back[0][PID] == "1" and back[0][COLUMNS.index("Название")] == "Тест"


def test_rows_written_in_sheet_header_order():
    header = ["Мои заметки", *COLUMNS[::-1]]
    ws = FakeWorksheet([header])
    append_leads(ws, [row("8", 33)])
    written = dict(zip(header, ws.values[1]))
    assert written["Мои заметки"] == "" and written["placeId"] == "8" and written["Балл"] == 33
