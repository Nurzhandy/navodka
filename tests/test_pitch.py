"""Продажа лиду: рынок ниши, первое сообщение, личный разбор и сигналы «открыл» / «хочет обсудить»."""

from types import SimpleNamespace

from leadgen import outreach, pitch
from leadgen.config import load_rules
from tests.factories import lead
from tests.test_web import make_client, register, search
from web import report
from web.pipeline import ROOT

RULES = load_rules(ROOT / "rules.yaml")
BROWSER = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1"}


# --- рынок и сравнение ---

def test_market_stats_counts_sites_instagram_and_leaders():
    places = [
        lead(place_id="1", name="А", urls=["https://a-dent.kz"], rating=4.8, reviews=300),
        lead(place_id="2", name="Б", urls=["https://instagram.com/b"], instagram="https://instagram.com/b",
             rating=4.0, reviews=20),
        lead(place_id="3", name="В", urls=["https://zapis.kz/v"], rating=4.5, reviews=5),
        lead(place_id="ig:x", name="Фрилансер"),  # профили Instagram в рынок 2ГИС не входят
    ]
    m = pitch.market_stats(places, RULES)
    assert m["places"] == 3
    assert m["with_site"] == 1 and m["with_instagram"] == 1 and m["with_booking"] == 1
    assert m["avg_rating"] == 4.43 and m["median_reviews"] == 20
    assert [x["name"] for x in m["leaders"]] == ["А", "Б", "В"]
    assert m["leaders"][0]["site"] is True


def test_market_stats_empty():
    assert pitch.market_stats([], RULES) == {}


def test_comparisons_for_site_service():
    market = {"places": 12, "with_site": 7, "with_instagram": 9, "with_booking": 2, "with_video": 1,
              "with_whatsapp": 8, "avg_rating": 4.6, "median_reviews": 80, "leaders": []}
    rows = pitch.comparisons({"service": "site", "rating": 4.1, "reviews": 30, "reason": "Нет сайта"}, market)
    labels = {r["label"]: r for r in rows}
    assert labels["Свой сайт"]["market"] == "есть у 7 из 12" and labels["Свой сайт"]["you"] == "нет"
    assert labels["Рейтинг в 2ГИС"]["bad"] == "true"
    assert labels["Отзывов"]["bad"] == "true"
    assert pitch.comparisons({"service": "site"}, {}) == []


# --- сообщение ---

LEAD = {
    "name": "Дент-Люкс", "service": "chatbot", "reason": "Клиенты пишут: не дозвониться (2)", "city": "Алматы",
    "niche": "стоматология", "pain": "не дозвониться (2)", "rating": 4.2, "reviews": 120,
    "pain_quotes": [{"quote": "Невозможно дозвониться, трубку не берут", "url": "https://2gis.kz/r/1"}],
    "whatsapp": "https://wa.me/77011234567", "phone": "",
}


def test_template_uses_quote_offer_and_report_link():
    text = pitch.template_message(LEAD, "Агентство А", "https://x.kz/r/abc", {})
    assert "Агентство А" in text and "«Невозможно дозвониться, трубку не берут»" in text
    assert text.startswith(outreach.first_message(LEAD, "Агентство А"))  # тот же черновик + разбор
    assert text.endswith("Собрали для вас короткий разбор: https://x.kz/r/abc")


def test_template_without_quote_uses_reason_and_market():
    lead_ = {"name": "Кофе", "service": "site", "reason": "Вместо сайта Instagram", "city": "Астана",
             "niche": "кофейня", "pain_quotes": []}
    market = {"places": 10, "with_site": 6, "with_instagram": 0, "with_booking": 0, "with_video": 0,
              "with_whatsapp": 0, "avg_rating": None, "median_reviews": 0, "leaders": []}
    text = pitch.template_message(lead_, "А", "https://x/r/t", market)
    assert "вместо сайта Instagram" in text
    assert "свой сайт есть у 6 из 10 мест (кофейня в городе Астана)" in text


def test_wa_number_from_link_api_and_phone():
    assert pitch.wa_number({"whatsapp": "https://wa.me/77011234567"}) == "77011234567"
    assert pitch.wa_number({"whatsapp": "https://api.whatsapp.com/send?phone=77015554433"}) == "77015554433"
    assert pitch.wa_number({"whatsapp": "", "phone": "8 701 222 33 44"}) == "77012223344"
    assert pitch.wa_number({"whatsapp": "", "phone": "+7 727 222 33 44"}) is None
    assert pitch.wa_link(None, "Привет & пока").startswith("https://wa.me/?text=%D0%9F")


class FakeClaude:
    def __init__(self, text="Здравствуйте! Пишем из агентства.", stop="end_turn", error=None):
        self.text, self.stop, self.error, self.calls = text, stop, error, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=self.text)])


def test_ai_message_appends_missing_link_and_asks_kazakh():
    fake = FakeClaude()
    text = pitch.ai_message(LEAD, "А", "https://x/r/t", {}, lang="kk", client=fake)
    assert text.endswith("https://x/r/t")
    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5" and "казахском" in call["messages"][0]["content"]


def test_ai_message_falls_back_on_error_or_refusal():
    assert pitch.ai_message(LEAD, "А", "u", {}, client=FakeClaude(error=RuntimeError("сеть"))) is None
    assert pitch.ai_message(LEAD, "А", "u", {}, client=FakeClaude(stop="refusal")) is None
    assert pitch.ai_message(LEAD, "А", "u", {}, client=FakeClaude(text="  ")) is None
    assert pitch.ai_message(LEAD, "А", "u", {}, client=FakeClaude(stop="max_tokens")) is None  # оборвался


def test_template_and_report_speak_politely_to_owner():
    from web import report

    bad = {**LEAD, "service": "site", "reason": "Плохой сайт: сайт не открывается", "pain_quotes": []}
    text = pitch.template_message(bad, "Альфа", "https://x/r/t", {})
    assert "Плохой сайт" not in text and "плохой сайт" not in text and "по вашему сайту: сайт не открывается" in text
    market = {"places": 3, "with_site": 2, "with_instagram": 0, "with_booking": 0, "with_video": 0,
              "with_whatsapp": 0, "leaders": [{"name": "Лидер", "rating": 4.9, "reviews": 963}]}
    html = report.render(bad, "Альфа", market, "tok")
    assert "Плохой сайт" not in html and "963 отзыва" in html


# --- кабинет: сообщение, разбор, сигналы ---

def _client_with_lead(tmp_path, **kw):
    c = make_client(tmp_path, **kw)
    assert register(c).status_code == 201
    assert search(c).status_code == 202
    leads = c.get("/api/leads").json()["leads"]
    assert leads
    return c, leads[0]


def test_pitch_creates_report_and_whatsapp_link(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    r = c.post(f"/api/leads/{lead_['id']}/pitch", json={})
    assert r.status_code == 200
    body = r.json()
    token = body["lead"]["report_token"]
    assert body["report_url"].endswith(f"/r/{token}") and body["report_url"] in body["text"]
    assert body["ai"] is False and body["wa_url"].startswith("https://wa.me/")
    # повторно — та же ссылка, отчёт не плодится
    again = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()
    assert again["lead"]["report_token"] == token


def test_search_saves_market_for_comparison(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    token = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()["lead"]["report_token"]
    page = c.get(f"/r/{token}", headers=BROWSER)
    assert page.status_code == 200 and "Сравнили с" in page.text


def test_pitch_with_ai_client(tmp_path):
    fake = FakeClaude(text="Салем! Мы — агентство.")
    c, lead_ = _client_with_lead(tmp_path, ai_client=fake)
    assert c.get("/api/me").json()["ai"] is True
    body = c.post(f"/api/leads/{lead_['id']}/pitch", json={"ai": True, "lang": "kk"}).json()
    assert body["ai"] is True and body["text"].startswith("Салем!") and body["report_url"] in body["text"]


def test_report_views_count_people_not_bots_or_own_agency(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    token = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()["lead"]["report_token"]

    assert c.get(f"/r/{token}", headers=BROWSER).status_code == 200  # сам агент со своей сессией
    from fastapi.testclient import TestClient
    stranger = TestClient(c.app)
    stranger.get(f"/r/{token}", headers={"user-agent": "WhatsApp/2.23.20 A"})  # превью ссылки
    stranger.get(f"/r/{token}", headers={"user-agent": "TelegramBot (like TwitterBot)"})
    assert _lead(c, lead_["id"])["report_views"] == 0

    stranger.get(f"/r/{token}", headers=BROWSER)
    stranger.get(f"/r/{token}", headers=BROWSER)
    got = _lead(c, lead_["id"])
    assert got["report_views"] == 2 and got["report_seen_at"]


def test_interest_marks_lead_replied_once(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    token = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()["lead"]["report_token"]
    from fastapi.testclient import TestClient
    owner = TestClient(c.app)
    assert owner.post(f"/r/{token}/interest").status_code == 204
    first = _lead(c, lead_["id"])
    assert first["status"] == "replied" and first["interest_at"]
    owner.post(f"/r/{token}/interest")
    assert _lead(c, lead_["id"])["interest_at"] == first["interest_at"]
    page = owner.get(f"/r/{token}", headers=BROWSER).text
    assert 'id="r-interest"' in page and "hidden>Хочу обсудить" in page


def test_interest_does_not_downgrade_later_stage(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    token = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()["lead"]["report_token"]
    c.patch(f"/api/leads/{lead_['id']}", json={"status": "won"})
    from fastapi.testclient import TestClient
    TestClient(c.app).post(f"/r/{token}/interest")
    assert _lead(c, lead_["id"])["status"] == "won"


def test_other_agency_cannot_pitch_foreign_lead(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    from fastapi.testclient import TestClient
    other = TestClient(c.app)
    assert register(other, email="b@agency.kz", agency="Агентство Б").status_code == 201
    assert other.post(f"/api/leads/{lead_['id']}/pitch", json={}).status_code == 404


def test_unknown_or_bad_token(tmp_path):
    c, _ = _client_with_lead(tmp_path)
    assert c.get("/r/nope-nope-nope").status_code == 404
    assert c.get("/r/<script>").status_code == 404
    assert c.post("/r/nope-nope-nope/interest").status_code == 404


def test_report_escapes_text_from_2gis():
    hostile = {"name": "<script>alert(1)</script>", "reason": "x", "service": "site",
               "pain_quotes": [{"quote": "<img src=x onerror=alert(1)>", "url": "javascript:alert(1)"}]}
    html = report.render(hostile, "<b>Аг</b>", {}, "tok12345")
    assert "<script>alert" not in html and "<img src=x" not in html and "javascript:" not in html
    assert "&lt;script&gt;" in html


def test_bot_detection():
    assert report.is_bot("WhatsApp/2.2 A") and report.is_bot("facebookexternalhit/1.1") and report.is_bot(None)
    assert not report.is_bot(BROWSER["user-agent"])


def _lead(client, lead_id):
    return next(x for x in client.get("/api/leads").json()["leads"] if x["id"] == lead_id)


def test_draft_carries_report_link_once_report_exists(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    before = c.get(f"/api/leads/{lead_['id']}/draft").json()
    assert before["report_url"] is None and "/r/" not in before["first"]
    made = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()
    after = c.get(f"/api/leads/{lead_['id']}/draft").json()
    assert after["report_url"] == made["report_url"] and after["first"].endswith(made["report_url"])
    assert after["wa_number"] == made["wa_number"]


def test_funnel_counts_each_step(tmp_path):
    c, lead_ = _client_with_lead(tmp_path)
    leads = c.get("/api/leads").json()["leads"]
    assert c.get("/api/leads").json()["funnel"] == {
        "found": len(leads), "contacted": 0, "opened": 0, "replied": 0, "won": 0}

    token = c.post(f"/api/leads/{lead_['id']}/pitch", json={}).json()["lead"]["report_token"]
    c.patch(f"/api/leads/{lead_['id']}", json={"status": "contacted"})
    from fastapi.testclient import TestClient
    owner = TestClient(c.app)
    owner.get(f"/r/{token}", headers=BROWSER)
    owner.post(f"/r/{token}/interest")
    c.patch(f"/api/leads/{leads[1]['id']}", json={"status": "won"})  # сделка без разбора — тоже считается

    f = c.get("/api/leads").json()["funnel"]
    assert (f["contacted"], f["opened"], f["replied"], f["won"]) == (2, 1, 2, 1)
