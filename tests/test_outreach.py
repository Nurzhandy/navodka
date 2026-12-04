import sqlite3

from leadgen import outreach
from tests.test_web import make_client, register, search


def lead(**kw):
    base = {"name": "Astra Dent, стоматологическая клиника", "service": "site", "reason": "Вместо сайта Instagram",
            "pain_quotes": [], "status": "new", "followups": 0}
    return {**base, **kw}


def test_first_message_uses_business_name_and_reason():
    text = outreach.first_message(lead(), "Студия Альфа")
    assert text.startswith("Здравствуйте, Astra Dent! Это Студия Альфа.")
    assert "Заметили, что вместо сайта Instagram у вас." in text and "Показать пару примеров?" in text


def test_site_reasons_sound_polite():
    bad = outreach.first_message(lead(reason="Плохой сайт: сайт не открывается, нет HTTPS"), "А")
    assert "Плохой сайт" not in bad and "Заметили по вашему сайту: сайт не открывается, нет HTTPS." in bad
    assert "пока нет сайта" in outreach.first_message(lead(reason="Нет сайта"), "А")


def test_chatbot_quotes_the_shortest_review():
    quotes = [{"quote": "Очень долго не могли дозвониться до регистратуры, звонили весь день"},
              {"quote": "Невозможно дозвониться"}]
    text = outreach.first_message(lead(service="chatbot", pain_quotes=quotes), "")
    assert "«Невозможно дозвониться»" in text and "чат-бота" in text
    assert "Это " not in text.split("\n")[0]  # без названия агентства — без подписи


def test_aiads_mentions_their_ad_text():
    text = outreach.first_message(lead(service="aiads", reason="Платят за рекламу в 2ГИС: «Скидка 20%»"), "А")
    assert "«Скидка 20%»" in text and "видео-креативы" in text


def test_every_service_has_a_draft():
    from leadgen.services import SERVICES

    for key in SERVICES:
        text = outreach.first_message(lead(service=key), "Агентство")
        assert text.startswith("Здравствуйте") and len(text) < 600


def test_followups_get_firmer():
    assert "пару дней назад" in outreach.followup_message(lead(followups=0), "А")
    assert "«нет»" in outreach.followup_message(lead(followups=1), "А")


def first_lead(c):
    search(c)
    return c.get("/api/leads").json()["leads"][0]


def test_contacted_lead_gets_reminder_and_draft(tmp_path):
    c = make_client(tmp_path)
    register(c)
    ld = first_lead(c)
    draft = c.get(f"/api/leads/{ld['id']}/draft").json()
    assert draft["suggest"] == "first" and draft["first"].startswith("Здравствуйте")

    updated = c.patch(f"/api/leads/{ld['id']}", json={"status": "contacted"}).json()
    assert updated["contacted_at"] and updated["remind_at"] > updated["contacted_at"] and updated["due"] is False
    assert c.get(f"/api/leads/{ld['id']}/draft").json()["suggest"] == "followup"
    assert c.get("/api/leads").json()["due"] == 0


def make_due(tmp_path, lead_id):
    db = sqlite3.connect(tmp_path / "t.db")
    db.execute("UPDATE leads SET remind_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (lead_id,))
    db.commit()
    db.close()


def test_due_leads_show_up_and_followups_stop_after_two(tmp_path):
    c = make_client(tmp_path)
    register(c)
    ld = first_lead(c)
    c.patch(f"/api/leads/{ld['id']}", json={"status": "contacted"})
    make_due(tmp_path, ld["id"])
    data = c.get("/api/leads").json()
    assert data["due"] == 1
    due = c.get("/api/leads", params={"due": "true"}).json()["leads"]
    assert [x["id"] for x in due] == [ld["id"]] and due[0]["due"] is True

    first = c.patch(f"/api/leads/{ld['id']}", json={"followup": "sent"}).json()
    assert first["followups"] == 1 and first["remind_at"] and first["due"] is False
    make_due(tmp_path, ld["id"])
    second = c.patch(f"/api/leads/{ld['id']}", json={"followup": "sent"}).json()
    assert second["followups"] == 2 and second["remind_at"] is None  # больше не напоминаем
    assert c.get("/api/leads").json()["due"] == 0


def test_snooze_and_reply_clear_the_reminder(tmp_path):
    c = make_client(tmp_path)
    register(c)
    ld = first_lead(c)
    c.patch(f"/api/leads/{ld['id']}", json={"status": "contacted"})
    make_due(tmp_path, ld["id"])
    snoozed = c.patch(f"/api/leads/{ld['id']}", json={"followup": "snooze"}).json()
    assert snoozed["due"] is False and snoozed["followups"] == 0
    replied = c.patch(f"/api/leads/{ld['id']}", json={"status": "replied"}).json()
    assert replied["remind_at"] is None
    r = c.patch(f"/api/leads/{ld['id']}", json={"followup": "sent"})
    assert r.status_code == 400  # у ответившего лида напоминаний нет


def test_draft_is_private_to_agency(tmp_path):
    c = make_client(tmp_path)
    register(c)
    ld = first_lead(c)
    c.post("/api/auth/logout")
    register(c, email="b@agency.kz", agency="Другое агентство")
    assert c.get(f"/api/leads/{ld['id']}/draft").status_code == 404
    assert c.patch(f"/api/leads/{ld['id']}", json={"followup": "snooze"}).status_code == 404
    assert c.patch(f"/api/leads/{ld['id']}", json={"followup": "later"}).status_code == 422


def test_owner_reason_is_polite():
    assert outreach.owner_reason(lead(reason="Плохой сайт: нет HTTPS")) == "На сайте есть проблемы: нет HTTPS"
    assert outreach.owner_reason(lead(reason="Нет сайта")) == "Своего сайта пока нет"
    freelancer = "Фрилансер в Instagram: 713 подписчиков — клиентов ищет сам"
    assert outreach.owner_reason(lead(place_id="ig:aru", reason=freelancer)) == "Нашли ваш профиль в Instagram"
    ad = "Платят за рекламу в 2ГИС: «Скидка». Видео-каналов нет — креативов, скорее всего, тоже"
    ads = outreach.owner_reason(lead(reason=ad))
    assert ads == "Вы даёте рекламу в 2ГИС: «Скидка»"


def test_followup_mentions_opened_report():
    text = outreach.followup_message(lead(report_views=2), "Альфа")
    assert "открыли наш разбор" in text
    assert "открыли наш разбор" not in outreach.followup_message(lead(report_views=2, interest_at="x"), "Альфа")
