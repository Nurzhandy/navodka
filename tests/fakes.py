"""Фейки внешних сервисов для тестов."""


class _Actor:
    def __init__(self, client):
        self.client = client

    def call(self, run_input):
        self.client.run_input = run_input
        return self.client.run


class _Dataset:
    def __init__(self, items):
        self.items = items

    def iterate_items(self):
        yield from self.items


class FakeClient:
    """Повторяет нужную часть API ApifyClient."""

    def __init__(self, run, items):
        self.run = run
        self.items = items
        self.run_input = None
        self.actor_id = None

    def actor(self, actor_id):
        self.actor_id = actor_id
        return _Actor(self)

    def dataset(self, dataset_id):
        assert dataset_id == self.run["defaultDatasetId"]
        return _Dataset(self.items)


OK_RUN = {"status": "SUCCEEDED", "defaultDatasetId": "d"}
