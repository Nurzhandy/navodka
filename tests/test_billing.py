import hashlib
import hmac
import json
import time

from tests.test_web import make_client, register, search
from web import billing

SECRET = "whsec_test_secret"


class FakeStripe(billing.StripeBilling):
    """Настоящая проверка подписи вебхука, но без обращений к Stripe."""

    def __init__(self):
        super().__init__("sk_test_fake", SECRET)
        self.checkouts = []

    def checkout_url(self, agency, plan, base_url):
        self.checkouts.append((agency["email"], plan.key, base_url))
        return "https://checkout.stripe.com/c/pay/test"

    sessions = {}

    def session(self, session_id):
        if session_id not in self.sessions:
            raise billing.BillingError("No such checkout.session")
        return self.sessions[session_id]

    def portal_url(self, customer_id, base_url):
        return f"https://billing.stripe.com/p/session/{customer_id}"


def signed(payload: dict) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    t = int(time.time())
    sig = hmac.new(SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, f"t={t},v1={sig}"


def webhook(client, payload):
    body, sig = signed(payload)
    return client.post("/api/stripe/webhook", content=body,
                       headers={"stripe-signature": sig, "content-type": "application/json"})


def paid_client(tmp_path, plan="agency", **kw):
    fake = FakeStripe()
    c = make_client(tmp_path, paywall=True, stripe=fake, **kw)
    register(c)
    agency_id = 1
    r = webhook(c, {"type": "checkout.session.completed", "data": {"object": {
        "mode": "subscription", "client_reference_id": str(agency_id), "customer": "cus_1",
        "subscription": "sub_1", "metadata": {"plan": plan}}}})
    assert r.status_code == 200, r.text
    return c, fake


def test_trial_gives_three_searches(tmp_path):
    c = make_client(tmp_path, paywall=True)
    register(c)
    me = c.get("/api/me").json()["billing"]
    assert me["kind"] == "trial" and me["trial_left"] == 3 and me["paywall"] is True
    assert search(c, limit=100).status_code == 400  # в пробном — до 50 мест
    for _ in range(3):
        assert search(c, limit=50).status_code == 202
    assert c.get("/api/me").json()["billing"]["trial_left"] == 0
    r = search(c, limit=50)
    assert r.status_code == 402 and "подписку" in r.json()["detail"]


def test_failed_search_does_not_spend_trial(tmp_path):
    from tests.test_web import FakePlaces

    c = make_client(tmp_path, paywall=True, places=FakePlaces(error=RuntimeError("Apify упал")))
    register(c)
    search(c, limit=50)
    assert c.get("/api/me").json()["billing"]["trial_left"] == 3


def test_owner_searches_without_subscription(tmp_path, monkeypatch):
    monkeypatch.setenv("NAVODKA_OWNER_EMAILS", "Boss@Example.com, other@example.com")
    c = make_client(tmp_path, paywall=True)
    c.post("/api/auth/register", json={"agency": "Своё", "email": "boss@example.com", "password": "очень-надёжный"})
    assert c.get("/api/me").json()["billing"]["kind"] == "owner"
    for _ in range(5):
        assert search(c, limit=200).status_code == 202


def test_checkout_and_webhook_turn_on_plan(tmp_path):
    c, fake = paid_client(tmp_path, plan="agency")
    me = c.get("/api/me").json()["billing"]
    assert me["kind"] == "paid" and me["plan"] == "agency" and me["plan_name"] == "Агентство"
    for _ in range(5):  # без пробного лимита
        assert search(c, limit=200).status_code == 202
    assert c.post("/api/billing/checkout", json={"plan": "studio"}).status_code == 409  # вторая подписка — нет
    assert c.post("/api/billing/checkout", json={"plan": "gold"}).status_code == 422
    assert c.post("/api/billing/portal").json()["url"].endswith("cus_1")


def test_trial_agency_opens_checkout(tmp_path):
    fake = FakeStripe()
    c = make_client(tmp_path, paywall=True, stripe=fake)
    register(c)
    assert c.post("/api/billing/checkout", json={"plan": "studio"}).json()["url"].startswith("https://checkout")
    assert fake.checkouts[-1][:2] == ("a@agency.kz", "studio")


def test_start_plan_has_no_review_services(tmp_path):
    c, _ = paid_client(tmp_path, plan="start", reviews=None)
    r = search(c, service="chatbot", limit=50)
    assert r.status_code in (400, 402)  # без источника отзывов — 400 раньше тарифа; с ним — 402
    r = search(c, niche="фрилансеры в Instagram", service="leadparser", limit=50)
    assert r.status_code == 400  # Instagram в тестах не подключён
    assert search(c, service="site", limit=200).status_code == 202


def test_start_plan_blocks_reviews_when_source_exists(tmp_path):
    from tests.test_web import FakeReviews

    c, _ = paid_client(tmp_path, plan="start", reviews=FakeReviews())
    r = search(c, service="chatbot", limit=50)
    assert r.status_code == 402 and "«Старт»" in r.json()["detail"]


def test_plan_monthly_places(tmp_path):
    c, _ = paid_client(tmp_path, plan="start")
    for _ in range(5):
        assert search(c, limit=200).status_code == 202
    r = search(c, limit=200)
    assert r.status_code == 400 and "1000" in r.json()["detail"]


def test_canceled_subscription_falls_back_to_trial(tmp_path):
    c, _ = paid_client(tmp_path)
    for _ in range(3):
        search(c, limit=50)
    webhook(c, {"type": "customer.subscription.deleted", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "canceled", "metadata": {"agency_id": "1", "plan": "agency"}}}})
    me = c.get("/api/me").json()["billing"]
    assert me["kind"] == "trial" and me["trial_left"] == 0
    assert search(c, limit=50).status_code == 402


def test_subscription_update_tracks_status_and_period(tmp_path):
    c, _ = paid_client(tmp_path)
    webhook(c, {"type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "past_due", "metadata": {},
        "items": {"data": [{"current_period_end": 1800000000}]}}}})
    assert c.get("/api/me").json()["billing"]["status"] == "past_due"
    assert search(c, limit=50).status_code == 202  # пробные ещё есть
    webhook(c, {"type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "active", "metadata": {}}}})
    assert c.get("/api/me").json()["billing"]["kind"] == "paid"


def test_webhook_rejects_bad_signature(tmp_path):
    c = make_client(tmp_path, paywall=True, stripe=FakeStripe())
    body = json.dumps({"type": "checkout.session.completed"}).encode()
    r = c.post("/api/stripe/webhook", content=body, headers={"stripe-signature": "t=1,v1=deadbeef"})
    assert r.status_code == 400


def test_no_stripe_configured(tmp_path):
    c = make_client(tmp_path, paywall=True, stripe=None)
    register(c)
    assert c.post("/api/billing/checkout", json={"plan": "agency"}).status_code == 503
    assert c.get("/api/me").json()["billing"]["payments"] is False


def test_paywall_off_by_default_in_tests(tmp_path):
    client = make_client(tmp_path)
    register(client)
    for _ in range(5):
        assert search(client, limit=50).status_code == 202


def test_return_from_checkout_turns_on_plan_without_webhook(tmp_path):
    fake = FakeStripe()
    fake.sessions = {
        "cs_test_ok": {"id": "cs_test_ok", "client_reference_id": "1", "mode": "subscription", "status": "complete",
                       "customer": "cus_9", "metadata": {"plan": "studio"},
                       "subscription": {"id": "sub_9", "status": "active",
                                        "items": {"data": [{"current_period_end": 1800000000}]}}},
        "cs_test_open": {"id": "cs_test_open", "client_reference_id": "1", "mode": "subscription", "status": "open",
                         "metadata": {"plan": "studio"}},
        "cs_test_other": {"id": "cs_test_other", "client_reference_id": "2", "mode": "subscription",
                          "status": "complete", "metadata": {"plan": "studio"}},
    }
    c = make_client(tmp_path, paywall=True, stripe=fake)
    register(c)
    assert c.post("/api/billing/confirm", json={"session_id": "cs_test_open"}).status_code == 400
    r = c.post("/api/billing/confirm", json={"session_id": "cs_test_other"})
    assert r.status_code == 400 and "не от вашего" in r.json()["detail"]
    assert c.post("/api/billing/confirm", json={"session_id": "cs_test_missing"}).status_code == 400
    assert c.post("/api/billing/confirm", json={"session_id": "not-a-session"}).status_code == 422
    me = c.post("/api/billing/confirm", json={"session_id": "cs_test_ok"}).json()["billing"]
    assert me["kind"] == "paid" and me["plan"] == "studio"
    assert c.post("/api/billing/portal").json()["url"].endswith("cus_9")
