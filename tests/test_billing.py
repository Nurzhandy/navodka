from datetime import UTC, datetime, timedelta

import pytest

from tests.test_web import make_client, register, search
from web import billing

OWNER = "boss@example.com"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("NAVODKA_OWNER_EMAILS", f" {OWNER.upper()} , other@example.com")
    monkeypatch.setenv("NAVODKA_KASPI_DETAILS", "Kaspi Gold +7 700 000 00 00, Тест Т.")
    monkeypatch.setenv("NAVODKA_KASPI_URL", "https://pay.kaspi.kz/pay/test")


def two_accounts(tmp_path):
    """Агентство и владелец — два клиента на одном сайте."""
    agency = make_client(tmp_path, paywall=True)
    register(agency)
    owner = make_client(tmp_path, paywall=True)
    owner.post("/api/auth/register", json={"agency": "Наводка", "email": OWNER, "password": "очень-надёжный"})
    return agency, owner


def approve_last(owner, approve=True):
    pending = [p for p in owner.get("/api/admin/payments").json() if p["status"] == "pending"]
    return owner.post(f"/api/admin/payments/{pending[0]['id']}", json={"approve": approve})


def test_trial_gives_three_searches(tmp_path, env):
    c = make_client(tmp_path, paywall=True)
    register(c)
    b = c.get("/api/me").json()["billing"]
    assert b["kind"] == "trial" and b["trial_left"] == 3 and b["kaspi"]["details"].startswith("Kaspi Gold")
    assert search(c, limit=100).status_code == 400  # в пробном — до 50 мест
    for _ in range(3):
        assert search(c, limit=50).status_code == 202
    r = search(c, limit=50)
    assert r.status_code == 402 and "подписку" in r.json()["detail"]


def test_failed_search_does_not_spend_trial(tmp_path, env):
    from tests.test_web import FakePlaces

    c = make_client(tmp_path, paywall=True, places=FakePlaces(error=RuntimeError("Apify упал")))
    register(c)
    search(c, limit=50)
    assert c.get("/api/me").json()["billing"]["trial_left"] == 3


def test_owner_searches_without_subscription(tmp_path, env):
    _, owner = two_accounts(tmp_path)
    b = owner.get("/api/me").json()["billing"]
    assert b["kind"] == "owner" and b["admin"] is True
    for _ in range(5):
        assert search(owner, limit=200).status_code == 202


def test_kaspi_request_then_owner_approves(tmp_path, env):
    agency, owner = two_accounts(tmp_path)
    r = agency.post("/api/billing/request", json={"plan": "agency", "payer": "  Айгерим   С. "})
    assert r.status_code == 201
    pending = r.json()["billing"]["pending"]
    assert pending["plan"] == "agency" and pending["amount"] == 20000
    assert agency.post("/api/billing/request", json={"plan": "studio", "payer": "Айгерим"}).status_code == 409

    rows = owner.get("/api/admin/payments").json()
    assert rows[0]["payer"] == "Айгерим С." and rows[0]["email"] == "a@agency.kz" and rows[0]["status"] == "pending"
    assert approve_last(owner).json() == {"status": "approved"}
    assert owner.post(f"/api/admin/payments/{rows[0]['id']}", json={"approve": True}).status_code == 409

    b = agency.get("/api/me").json()["billing"]
    assert b["kind"] == "paid" and b["plan_name"] == "Агентство" and b["pending"] is None
    assert 29 <= b["days_left"] <= 30 and b["renew_soon"] is False
    for _ in range(5):
        assert search(agency, limit=200).status_code == 202


def test_renewal_extends_from_current_end(tmp_path, env):
    agency, owner = two_accounts(tmp_path)
    agency.post("/api/billing/request", json={"plan": "agency", "payer": "Айгерим"})
    approve_last(owner)
    first = agency.get("/api/me").json()["billing"]["until"]
    agency.post("/api/billing/request", json={"plan": "agency", "payer": "Айгерим"})
    approve_last(owner)
    second = agency.get("/api/me").json()["billing"]["until"]
    gap = datetime.fromisoformat(second) - datetime.fromisoformat(first)
    assert gap == timedelta(days=30)


def test_rejected_request_changes_nothing(tmp_path, env):
    agency, owner = two_accounts(tmp_path)
    agency.post("/api/billing/request", json={"plan": "studio", "payer": "Кто-то"})
    assert approve_last(owner, approve=False).json() == {"status": "rejected"}
    b = agency.get("/api/me").json()["billing"]
    assert b["kind"] == "trial" and b["pending"] is None


def test_only_owner_sees_admin(tmp_path, env):
    agency, _ = two_accounts(tmp_path)
    assert agency.get("/api/admin/payments").status_code == 403
    assert agency.post("/api/admin/payments/1", json={"approve": True}).status_code == 403
    assert agency.get("/api/me").json()["billing"]["admin"] is False


def test_bad_requests(tmp_path, env):
    agency, owner = two_accounts(tmp_path)
    assert agency.post("/api/billing/request", json={"plan": "gold", "payer": "Айгерим"}).status_code == 422
    assert agency.post("/api/billing/request", json={"plan": "agency", "payer": " "}).status_code == 422
    assert owner.post("/api/billing/request", json={"plan": "agency", "payer": "Я"}).status_code in (400, 422)
    assert owner.post("/api/admin/payments/999", json={"approve": True}).status_code == 409


def test_expired_plan_falls_back_to_trial():
    now = datetime.now(UTC)
    agency = {"email": "a@b.kz", "plan": "agency", "current_period_end": int((now - timedelta(days=1)).timestamp())}
    acc = billing.access(agency, searches_used=3, owners=set())
    assert acc.kind == "trial" and acc.trial_left == 0
    soon = {**agency, "current_period_end": int((now + timedelta(days=2)).timestamp())}
    payload = billing.access(soon, 0, set()).payload()
    assert payload["kind"] == "paid" and payload["renew_soon"] is True


def test_start_plan_has_no_review_services(tmp_path, env):
    from tests.test_web import FakeReviews

    agency = make_client(tmp_path, paywall=True, reviews=FakeReviews())
    register(agency)
    owner = make_client(tmp_path, paywall=True)
    owner.post("/api/auth/register", json={"agency": "Наводка", "email": OWNER, "password": "очень-надёжный"})
    agency.post("/api/billing/request", json={"plan": "start", "payer": "Айгерим"})
    approve_last(owner)
    r = search(agency, service="chatbot", limit=50)
    assert r.status_code == 402 and "«Старт»" in r.json()["detail"]
    for _ in range(5):
        assert search(agency, limit=200).status_code == 202
    r = search(agency, limit=200)
    assert r.status_code == 400 and "1000" in r.json()["detail"]


def test_paywall_off_by_default_in_tests(tmp_path):
    client = make_client(tmp_path)
    register(client)
    for _ in range(5):
        assert search(client, limit=50).status_code == 202
