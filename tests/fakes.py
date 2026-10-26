"""Фейки внешних сервисов для тестов. Повторяют контракты apify-client 3.x и gspread 6.x."""

import re
from types import SimpleNamespace


def make_run(status="SUCCEEDED", dataset_id="d"):
    """apify-client 3.x: Actor.call() возвращает объект Run (pydantic), а не dict."""
    return SimpleNamespace(status=status, default_dataset_id=dataset_id)


OK_RUN = make_run()


class _Actor:
    def __init__(self, client):
        self.client = client

    def call(self, *, run_input=None, max_items=None, **kwargs):
        self.client.run_input = run_input
        self.client.call_kwargs = {"max_items": max_items, **kwargs}
        if self.client.call_error:
            raise self.client.call_error
        return self.client.run


class _Dataset:
    def __init__(self, items):
        self.items = items

    def iterate_items(self):
        yield from self.items


class FakeClient:
    """Повторяет нужную часть API ApifyClient 3.x."""

    def __init__(self, run, items, call_error=None):
        self.run = run
        self.items = items
        self.call_error = call_error
        self.run_input = None
        self.call_kwargs = None
        self.actor_id = None

    def actor(self, actor_id):
        self.actor_id = actor_id
        return _Actor(self)

    def dataset(self, dataset_id):
        assert dataset_id == self.run.default_dataset_id
        return _Dataset(self.items)


def _sheets_user_entered(value):
    """Как Google Таблицы разбирают значение при USER_ENTERED (упрощённо, для тестов)."""
    if not isinstance(value, str):
        return str(value)
    if value.startswith("'"):
        return value[1:]
    if value[:1] in ("=", "+"):
        return "#ERROR!"
    if re.fullmatch(r"\d{16,}", value):
        return f"{float(value):.14E}"   # 15 значащих цифр — длинные id ломаются
    return value


class FakeWorksheet:
    """Повторяет нужную часть gspread.Worksheet; других методов записи нет намеренно."""

    def __init__(self, values, fail_on_append=False):
        self.values = [[str(c) for c in r] for r in values]
        self.append_calls = 0
        self.append_kwargs = None
        self.fail_on_append = fail_on_append

    def get_all_values(self):
        # gspread на пустом листе возвращает [[]], а не []
        return [list(r) for r in self.values] or [[]]

    def append_rows(self, rows, value_input_option="RAW", insert_data_option=None):
        if self.fail_on_append:
            raise RuntimeError("Google API недоступен")
        self.append_calls += 1
        self.append_kwargs = {"value_input_option": value_input_option, "insert_data_option": insert_data_option}
        convert = _sheets_user_entered if value_input_option == "USER_ENTERED" else str
        self.values.extend([[convert(c) for c in r] for r in rows])


GOOD_HTML = ('<html><head><meta name="viewport" content="width=device-width"></head>'
             '<body>© 2025</body></html>')


def fake_fetch(pages):
    """Fetch для аудита сайтов: {url: Page | Exception}; неизвестный URL — не открывается."""
    from leadgen.site_audit import Unreachable

    def fetch(url):
        page = pages.get(url, Unreachable(url))
        if isinstance(page, BaseException):
            raise page
        return page

    return fetch
