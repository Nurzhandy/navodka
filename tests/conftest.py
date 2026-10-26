import pytest
import requests


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Ни один тест не ходит в настоящую сеть."""

    def blocked(*args, **kwargs):
        raise RuntimeError("тесты не ходят в сеть")

    monkeypatch.setattr(requests.sessions.Session, "request", blocked)
