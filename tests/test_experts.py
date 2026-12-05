"""Эксперты из Instagram: сфера, поиск профилей, отбор под услугу, черновики и проверки API."""

import json
from types import SimpleNamespace

import pytest

from leadgen import outreach, segments
from leadgen.config import load_rules
from leadgen.models import normalize
from leadgen.services import evaluate
from leadgen.sources import instagram
from tests.test_web import FakePlaces, make_client, names, register, search

RULES = load_rules()


def profile(username, bio="", followers=4000, full="", external="", **kw):
    return {"username": username, "fullName": full, "biography": bio, "followersCount": str(followers),
            "externalUrl": external, "url": f"https://www.instagram.com/{username}", "private": "False", **kw}


def lead_of(p, city="Алматы"):
    return normalize(instagram.to_place(p, city))


@pytest.mark.parametrize("niche, key", [
    ("эксперты: фитнес", "fitness"), ("Эксперты — гитара", "guitar"), ("эксперты скрипка", "violin"),
    ("эксперты: диета", "diet"), ("эксперты: спорт", "sport"), ("эксперты", None), ("эксперты: вязание", None),
    ("стоматология", None),
])
def test_sphere_from_niche(niche, key):
    sphere = segments.expert_sphere(niche)
    assert (sphere.key if sphere else None) == key
    assert segments.uses_instagram(niche) is (key is not None)


def test_expert_filter_by_sphere():
    guitar = segments.SPHERES["guitar"]
    assert segments.expert_ok(guitar, instagram.to_place(profile("aru", "Уроки гитары для взрослых"), "Алматы"))
    assert segments.expert_ok(guitar, instagram.to_place(profile("guitar_almaty", "Музыка"), "Алматы"))  # по нику
    assert not segments.expert_ok(guitar, instagram.to_place(profile("perfume", "Парфюм на разлив"), "Алматы"))


def test_apify_instagram_queries_per_sphere():
    from web.pipeline import ApifyInstagram

    started = []

    class Actor:
        def start(self, **kw):
            started.append(kw["run_input"])
            return SimpleNamespace(id=f"r{len(started)}")

    ig = ApifyInstagram(SimpleNamespace(actor=lambda _id: Actor()))
    assert json.loads(ig.start("Алматы", "эксперты: скрипка", 60)) == ["r1", "r2", "r3"]
    assert started[0] == {"search": "уроки скрипки Алматы", "searchType": "user", "searchLimit": 20}
    started.clear()
    ig.start("Дубай", "эксперты: диета", 30)
    assert started[0]["search"] == "nutritionist Dubai"


def test_site_service_for_experts():
    no_link = evaluate("site", lead_of(profile("a", "Нутрициолог. Консультации онлайн")), None, RULES)
    assert no_link.reason.startswith("Нет сайта: в шапке Instagram нет ссылки")
    assert "продаёт занятия или курсы" in no_link.reason
    taplink = evaluate("site", lead_of(profile("b", "Тренер", external="https://taplink.cc/b")), None, RULES)
    assert taplink and "Taplink" in taplink.reason
    assert evaluate("site", lead_of(profile("c", "Тренер", external="https://coach-c.kz")), None, RULES) is None


def test_other_services_for_experts():
    dm = lead_of(profile("a", "Уроки гитары. Запись на пробный урок — пишите в директ"))
    assert "директ" in evaluate("chatbot", dm, None, RULES).reason
    assert "вручную" in evaluate("booking", dm, None, RULES).reason
    assert evaluate("smm", dm, None, RULES).reason.startswith("Эксперт в Instagram, но аудитория небольшая")
    assert evaluate("aivideo", dm, None, RULES)
    assert evaluate("reputation", dm, None, RULES) is None and evaluate("aiads", dm, None, RULES) is None
    quiet = lead_of(profile("b", "Скрипачка", followers=50000))
    assert evaluate("chatbot", quiet, None, RULES) is None and evaluate("booking", quiet, None, RULES) is None
    assert evaluate("smm", quiet, None, RULES) is None  # большая аудитория — ведение не продать
    booked = lead_of(profile("c", "Запись на тренировку", external="https://dikidi.net/c"))
    assert evaluate("booking", booked, None, RULES) is None


def expert_dict(service, reason):
    return {"place_id": "ig:aru", "name": "Ару | фитнес", "service": service, "reason": reason, "pain_quotes": [],
            "city": "Алматы", "twogis_url": "https://www.instagram.com/aru", "status": "new"}


def test_expert_drafts_talk_about_instagram_not_2gis():
    site = outreach.first_message(expert_dict("site", "Нет сайта: в шапке Instagram нет ссылки; 4000 подписчиков"),
                                  "Альфа")
    assert site.startswith("Здравствуйте, Ару | фитнес! Это Альфа.")
    assert "нет ссылки на сайт" in site and "2ГИС" not in site
    for svc in segments.EXPERT_SERVICES:
        text = outreach.first_message(expert_dict(svc, "Что-то; 4000 подписчиков"), "Альфа")
        assert "2ГИС" not in text and "карточк" not in text
        assert outreach.first_message({**expert_dict(svc, "x"), "city": "Dubai"}, "Alpha", "en").startswith("Hello")
    assert outreach.owner_reason(expert_dict("site", "Нет сайта: в шапке Instagram нет ссылки; 4000 подписчиков")) \
        == "Нет сайта: в шапке Instagram нет ссылки"


def test_expert_search_end_to_end(tmp_path):
    places = [instagram.to_place(profile("aru", "Фитнес тренер. Онлайн тренировки, пишите в WhatsApp",
                                         external="https://wa.me/77011234567"), "Алматы"),
              instagram.to_place(profile("perfume", "Парфюм на разлив"), "Алматы")]
    ig = FakePlaces(items=places)
    c = make_client(tmp_path, instagram=ig)
    register(c)
    r = search(c, niche="эксперты", service="site", limit=50)
    assert r.status_code == 400 and "сферу" in r.json()["detail"]
    assert search(c, niche="эксперты: фитнес", service="leadparser", limit=50).status_code == 400
    assert search(c, niche="эксперты: фитнес", service="site", limit=200).status_code == 400
    run = search(c, niche="эксперты: фитнес", service="chatbot", limit=50).json()
    assert run["status"] == "done" and ig.calls == [("Алматы", "эксперты: фитнес", 50)] and c.calls == []
    leads = names(c)
    assert set(leads) == {"@aru"}  # парфюм отсеян — не эксперт по фитнесу
    lead = leads["@aru"]
    assert lead["service"] == "chatbot" and lead["whatsapp"].startswith("https://wa.me/77011234567")
    draft = c.get(f"/api/leads/{lead['id']}/draft").json()
    assert "чат-бота" in draft["first"] and "2ГИС" not in draft["first"]
    site = search(c, niche="эксперты: фитнес", service="site", limit=50).json()
    assert site["status"] == "done" and site["leads"] == 1  # сайт для эксперта — без проверки карточки 2ГИС
    reasons = {x["service"]: x["reason"] for x in c.get("/api/leads").json()["leads"]}
    assert reasons["site"].startswith("Вместо сайта WhatsApp")


def test_experts_unavailable_without_instagram(tmp_path):
    c = make_client(tmp_path)
    register(c)
    r = search(c, niche="эксперты: гитара", service="site", limit=50)
    assert r.status_code == 400 and "демо" in r.json()["detail"]
