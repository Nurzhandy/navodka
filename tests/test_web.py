"""Веб-кабинет: вход, изоляция агентств, поиск → CRM, этапы, заметки, экспорт."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from leadgen.config import Settings
from leadgen.sources.twogis_apify import SourceError
from web import auth
from web.app import create_app
from web.pipeline import demo_items

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE = json.loads((FIXTURES / "twogis_sample.json").read_text(encoding="utf-8"))


def settings(**kw) -> Settings:
    base = dict(apify_token="x", actor_id="a", service_account_file="", sheet_id="", default_limit=200,
                max_places_per_run=2000, price_per_1000=0.5)
    base.update(kw)
    return Settings(**base)


class FakePlaces:
    """Как актор мест: start → токен, result → None, пока «идёт», потом карточки."""

    def __init__(self, items=None, pending=0, error=None):
        self.items = SAMPLE if items is None else items
        self.pending, self.error, self.calls = pending, error, []

    def start(self, city, niche, limit):
        self.calls.append((city, niche, limit))
        return "places-run"

    def result(self, token, city, limit):
        if self.error:
            raise self.error
        if self.pending:
            self.pending -= 1
            return None
        return self.items[:limit]


class FakeReviews:
    def __init__(self, items=None, pending=0, error=None):
        self.items, self.pending, self.error, self.started = items or [], pending, error, []

    def start(self, urls, per_place):
        self.started.append((urls, per_place))
        return "reviews-run"

    def result(self, token):
        if self.error:
            raise self.error
        if self.pending:
            self.pending -= 1
            return None
        return self.items


def make_client(tmp_path, places=None, reviews=False, **kw) -> TestClient:
    places = places or FakePlaces()
    kw.setdefault("paywall", False)  # подписка проверяется в tests/test_billing.py
    app = create_app(tmp_path / "t.db", settings=kw.pop("settings", settings()), places=places,
                     reviews=reviews, audit=None, **kw)
    client = TestClient(app)
    client.places = places
    client.calls = places.calls
    return client


def register(client, email="a@agency.kz", agency="Агентство А", password="secret123"):
    return client.post("/api/auth/register", json={"agency": agency, "email": email, "password": password})


@pytest.fixture
def client(tmp_path):
    c = make_client(tmp_path)
    assert register(c).status_code == 201
    return c


def search(client, **kw):
    body = {"niche": "стоматология", "city": "Алматы", "limit": 50, **kw}
    return client.post("/api/searches", json=body)


# --- вход ---

def test_password_hash_roundtrip():
    h = auth.hash_password("secret123")
    assert auth.verify_password("secret123", h)
    assert not auth.verify_password("secret124", h)
    assert not auth.verify_password("x", "garbage")


def test_pages_need_login(tmp_path):
    c = make_client(tmp_path)
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/leads").status_code == 401
    assert search(c).status_code == 401
    assert c.get("/").status_code == 200


def test_register_login_logout(tmp_path):
    c = make_client(tmp_path)
    r = register(c, email="  Boss@Agency.KZ ")
    assert r.status_code == 201
    assert r.json()["agency"] == "Агентство А"
    assert c.get("/api/me").json()["email"] == "boss@agency.kz"

    assert register(c, email="boss@agency.kz").status_code == 409
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/me").status_code == 401

    assert c.post("/api/auth/login", json={"email": "boss@agency.kz", "password": "wrong-pass"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "BOSS@agency.kz", "password": "secret123"}).status_code == 200
    assert c.get("/api/me").status_code == 200


def test_register_validation(tmp_path):
    c = make_client(tmp_path)
    assert register(c, password="short").status_code == 422
    assert register(c, email="not-an-email").status_code == 422
    assert register(c, agency=" ").status_code == 422


def test_login_throttled_after_many_failures(tmp_path):
    c = make_client(tmp_path)
    register(c)
    for _ in range(8):
        c.post("/api/auth/login", json={"email": "a@agency.kz", "password": "nope-nope"})
    r = c.post("/api/auth/login", json={"email": "a@agency.kz", "password": "secret123"})
    assert r.status_code == 429


def test_connection_usable_from_another_thread(tmp_path):
    """FastAPI открывает зависимость в одном потоке пула, а обработчик зовёт в другом."""
    import threading

    from web.db import Database

    database = Database(tmp_path / "x.db")
    database.init()
    conn = database.connect()
    result = []
    t = threading.Thread(target=lambda: result.append(conn.execute("SELECT lower('ПРИВЕТ') AS v").fetchone()["v"]))
    t.start()
    t.join()
    assert result == ["привет"]


def test_cross_site_post_rejected(client):
    r = client.post("/api/searches", json={"niche": "кафе", "city": "Алматы", "limit": 50},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_session_cookie_is_httponly(tmp_path):
    c = make_client(tmp_path)
    r = register(c)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


# --- поиск → CRM ---

def test_search_fills_crm(client):
    r = search(client)
    assert r.status_code == 202
    runs = client.get("/api/searches").json()
    assert runs[0]["status"] == "done"
    assert runs[0]["found"] == len(SAMPLE)
    assert client.calls == [("Алматы", "стоматология", 50)]

    data = client.get("/api/leads").json()
    assert data["total"] == runs[0]["added"] > 0
    assert data["counts"]["new"] == data["total"]
    scores = [lead["score"] for lead in data["leads"]]
    assert scores == sorted(scores, reverse=True)
    first = data["leads"][0]
    assert first["status"] == "new" and first["reason"] and first["name"]


def test_repeat_search_adds_no_duplicates_and_keeps_status(client):
    search(client)
    lead = client.get("/api/leads").json()["leads"][0]
    client.patch(f"/api/leads/{lead['id']}", json={"status": "contacted", "note": "написал в WA"})

    search(client)
    run = client.get("/api/searches").json()[0]
    assert run["added"] == 0 and run["duplicates"] == run["leads"]
    again = next(x for x in client.get("/api/leads").json()["leads"] if x["id"] == lead["id"])
    assert again["status"] == "contacted" and again["note"] == "написал в WA"


def test_source_error_shown_to_user(tmp_path):
    c = make_client(tmp_path, places=FakePlaces(error=SourceError("2ГИС: город «Атлантида» не найден")))
    register(c)
    search(c, city="Атлантида")
    run = c.get("/api/searches").json()[0]
    assert run["status"] == "error" and "Атлантида" in run["error"]


def test_unexpected_error_hides_details(tmp_path):
    c = make_client(tmp_path, places=FakePlaces(error=RuntimeError("token=SECRET")))
    register(c)
    search(c)
    run = c.get("/api/searches").json()[0]
    assert run["status"] == "error" and "SECRET" not in run["error"]


def test_search_validation_and_limits(tmp_path):
    c = make_client(tmp_path, settings=settings(max_places_per_run=100), monthly_places=120)
    register(c)
    assert search(c, niche="a").status_code == 422
    assert search(c, limit=5).status_code == 422
    assert search(c, limit=200).status_code == 400  # больше MAX_PLACES_PER_RUN
    assert search(c, limit=100).status_code == 202
    r = search(c, limit=50)  # 100 + 50 > 120 за месяц
    assert r.status_code == 400 and "осталось 20" in r.json()["detail"]


def test_one_search_at_a_time(client, tmp_path):
    client.places.pending = 5  # поиск «идёт» в Apify
    assert search(client).status_code == 202
    assert search(client).status_code == 409


# --- CRM ---

def test_agencies_see_only_their_leads(tmp_path):
    a = make_client(tmp_path)
    register(a, email="a@x.kz")
    search(a)
    lead_id = a.get("/api/leads").json()["leads"][0]["id"]

    b = make_client(tmp_path)
    register(b, email="b@x.kz", agency="Агентство Б")
    assert b.get("/api/leads").json()["total"] == 0
    assert b.get("/api/searches").json() == []
    assert b.patch(f"/api/leads/{lead_id}", json={"status": "won"}).status_code == 404

    # то же место у другого агентства — отдельный лид
    search(b)
    assert b.get("/api/leads").json()["total"] == a.get("/api/leads").json()["total"]


def test_status_and_filters(client):
    search(client)
    leads = client.get("/api/leads").json()["leads"]
    assert client.patch(f"/api/leads/{leads[0]['id']}", json={"status": "bogus"}).status_code == 422
    assert client.patch(f"/api/leads/{leads[0]['id']}", json={}).status_code == 400
    r = client.patch(f"/api/leads/{leads[0]['id']}", json={"status": "won"})
    assert r.status_code == 200 and r.json()["status"] == "won"

    won = client.get("/api/leads", params={"status": "won"}).json()
    assert [x["id"] for x in won["leads"]] == [leads[0]["id"]]
    assert won["counts"]["won"] == 1
    assert client.get("/api/leads", params={"status": "nope"}).status_code == 400

    name_part = leads[1]["name"][:6]
    found = client.get("/api/leads", params={"q": name_part.upper()}).json()["leads"]
    assert any(x["id"] == leads[1]["id"] for x in found)
    assert client.get("/api/leads", params={"q": "%"}).json()["leads"] == []


def test_csv_export_escapes_formulas(client):
    search(client)
    lead = client.get("/api/leads").json()["leads"][0]
    client.patch(f"/api/leads/{lead['id']}", json={"note": "=HYPERLINK(\"http://x\")"})
    r = client.get("/api/leads.csv")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Услуга,Балл,Название")
    assert "'=HYPERLINK" in text and lead["name"] in text


def test_security_headers(client):
    r = client.get("/api/me")
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]


# --- демо ---

def test_demo_items_from_fixture_and_old_exports(tmp_path):
    (tmp_path / "tests" / "fixtures").mkdir(parents=True)
    (tmp_path / "tests" / "fixtures" / "twogis_real_almaty.json").write_text(json.dumps(SAMPLE[:2]))
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "leads_1.csv").write_text(
        "﻿placeId,Название,Рубрика,Город,Адрес,Телефон,Instagram,Что вместо сайта,Рейтинг,Отзывы,Ссылка 2ГИС\n"
        f"{SAMPLE[0]['placeId']},Дубль,,,,,,,,,\n"
        "999,Клиника,Стоматологии,Алматы,ул. 1,+77010000000,https://instagram.com/k,,4.5,12,https://2gis.kz/1\n",
        encoding="utf-8",
    )
    items = demo_items(tmp_path)
    assert [i["placeId"] for i in items] == [SAMPLE[0]["placeId"], SAMPLE[1]["placeId"], "999"]
    assert items[2]["socialProfiles"] == [{"type": "instagram", "url": "https://instagram.com/k"}]


def test_demo_mode_without_token(tmp_path, monkeypatch):
    monkeypatch.delenv("NAVODKA_DEMO", raising=False)
    app = create_app(tmp_path / "d.db", settings=settings(apify_token=""), audit=None)
    c = TestClient(app)
    register(c)
    assert c.get("/api/me").json()["demo"] is True
    assert search(c, limit=10).status_code == 202
    run = c.get("/api/searches").json()[0]
    assert run["status"] == "done" and run["demo"] == 1 and run["found"] == 10


# --- поиск по шагам и отзывы ---

def review(place, text, rating=2, answer=None):
    return {"placeId": place, "text": text, "rating": rating, "officialAnswerText": answer,
            "dateCreated": "2026-11-20T10:00:00+05:00", "reviewUrl": f"https://2gis.kz/almaty/firm/{place}/tab/reviews"}


def test_search_advances_on_polling(tmp_path):
    c = make_client(tmp_path, places=FakePlaces(pending=2))
    register(c)
    assert search(c).json()["status"] == "places"
    assert c.get("/api/searches").json()[0]["status"] == "places"
    run = c.get("/api/searches").json()[0]
    assert run["status"] == "done" and run["added"] > 0
    assert c.get("/api/leads").json()["total"] == run["added"]


def _leads_without_reviews(tmp_path):
    c = make_client(tmp_path / "plain")
    register(c)
    search(c)
    return {x["name"]: x for x in c.get("/api/leads").json()["leads"]}


def test_reviews_add_pain_and_rescore(tmp_path):
    plain = _leads_without_reviews(tmp_path)
    ids = [p["placeId"] for p in SAMPLE if p.get("placeId")]
    hurt = ids[0]
    reviews = FakeReviews(items=[
        review(hurt, "Невозможно дозвониться, трубку никто не берёт", rating=1),
        review(hurt, "Написала в WhatsApp — ответа нет уже неделю", rating=2),
        review(hurt, "Врач хороший", rating=5),
        {"_diagnostic": True, "errorCode": "NO_RESULTS"},
    ], pending=1)
    c = make_client(tmp_path, reviews=reviews)
    register(c)
    assert search(c).json()["status"] == "reviews"
    urls, per_place = reviews.started[0]
    assert per_place == 25 and all(u.startswith("https://2gis") for u in urls)

    run = c.get("/api/searches").json()[0]
    assert run["status"] == "done" and run["reviews_checked"] == len(urls)

    data = c.get("/api/leads").json()
    leads = {x["name"]: x for x in data["leads"]}
    sample = {p["placeId"]: p["name"] for p in SAMPLE if p.get("placeId")}
    pained = leads[sample[hurt]]
    assert pained["pain"].startswith("не дозвониться")
    assert "негативных отзыва без ответа" in pained["pain"]
    assert pained["pain_quotes"][0]["quote"].startswith("Невозможно дозвониться")
    assert pained["score"] == min(100, round(plain[pained["name"]]["score"] * 0.75) + 25)
    assert data["with_pain"] == 1

    calm = next(x for x in data["leads"] if x["name"] != pained["name"])
    assert calm["pain"] == "" and calm["reviews_checked"] == 0
    assert calm["score"] == round(plain[calm["name"]]["score"] * 0.75)

    only_pain = c.get("/api/leads", params={"pain": "true"}).json()["leads"]
    assert [x["name"] for x in only_pain] == [pained["name"]]
    assert "Невозможно дозвониться" in c.get("/api/leads.csv").content.decode("utf-8-sig")


def test_reviews_failure_keeps_leads(tmp_path):
    plain = _leads_without_reviews(tmp_path)
    c = make_client(tmp_path, reviews=FakeReviews(error=SourceError("Apify: нет кредита")))
    register(c)
    run = search(c).json()
    assert run["status"] == "done" and run["reviews_failed"] == 1
    leads = c.get("/api/leads").json()["leads"]
    assert {x["name"]: x["score"] for x in leads} == {k: v["score"] for k, v in plain.items()}
    assert all(x["reviews_checked"] is None for x in leads)


def test_stale_search_is_stopped(client, tmp_path):
    client.places.pending = 100
    search(client)
    from web.db import Database
    with Database(tmp_path / "t.db").session() as conn, conn.tx():
        conn.execute("UPDATE searches SET created_at = '2020-01-01T00:00:00+00:00'")
    run = client.get("/api/searches").json()[0]
    assert run["status"] == "error" and "45 минут" in run["error"]
    assert search(client).status_code == 202  # можно запускать новый


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3

    from web.db import Database
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript("CREATE TABLE leads (id INTEGER PRIMARY KEY, agency_id INTEGER, place_id TEXT, name TEXT, "
                      "status TEXT, found_at TEXT, updated_at TEXT, UNIQUE (agency_id, place_id));")
    raw.close()
    Database(path).init()
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(leads)")}
    assert {"pain", "pain_quotes", "reviews_checked", "base_score"} <= cols


def test_postgres_schema_uses_identity_keys():
    from web.db import _pg_schema
    schema = _pg_schema()
    assert "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" in schema
    assert "INTEGER" not in schema and "DOUBLE PRECISION" in schema


def test_site_wide_monthly_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("NAVODKA_SITE_MONTHLY_PLACES", "120")
    a = make_client(tmp_path)
    register(a, email="a@x.kz")
    assert search(a, limit=100).status_code == 202
    b = make_client(tmp_path)
    register(b, email="b@x.kz")
    r = search(b, limit=50)
    assert r.status_code == 429 and "лимит сервиса" in r.json()["detail"]


# --- услуги агентства ---

CLINIC_WITH_SITE = "70000001000002"  # у «Клиника Пример» нормальный сайт: для услуги «сайт» это не лид


def names(client, **params):
    return {x["name"]: x for x in client.get("/api/leads", params=params).json()["leads"]}


def test_chatbot_finds_business_with_good_site(tmp_path):
    reviews = FakeReviews(items=[
        review(CLINIC_WITH_SITE, "Невозможно дозвониться до регистратуры", rating=1),
        review(CLINIC_WITH_SITE, "В ватсапе не отвечают", rating=2),
        review("70000001000005", "Отличный врач", rating=5),
    ])
    c = make_client(tmp_path, reviews=reviews)
    register(c)
    assert "Клиника Пример" not in names(c) and search(c).json()["status"] == "done"
    assert "Клиника Пример" not in names(c)  # как «сайт» не подходит

    run = search(c, service="chatbot").json()
    assert run["status"] == "done" and run["service"] == "chatbot"
    urls, _ = reviews.started[-1]
    assert len(urls) == 4  # отзывы читаем у всех мест с отзывами, есть ли сайт — не важно
    leads = names(c, service="chatbot")
    assert list(leads) == ["Клиника Пример"]
    lead = leads["Клиника Пример"]
    assert lead["reason"] == "Клиенты пишут: не дозвониться, не отвечают в WhatsApp и соцсетях"
    assert lead["service"] == "chatbot" and lead["pain_quotes"][0]["kind"] == "unreachable"


def test_smm_needs_no_reviews(tmp_path):
    reviews = FakeReviews()
    c = make_client(tmp_path, reviews=reviews)
    register(c)
    run = search(c, service="smm").json()
    assert run["status"] == "done" and reviews.started == []
    assert set(names(c)) == {"Клиника Пример", "Дантист без сайта", "Дантист без сайта, филиал 2"}
    assert names(c)["Дантист без сайта"]["reason"] == "Нет Instagram в карточке 2ГИС"


def test_aivideo_needs_no_reviews(tmp_path):
    reviews = FakeReviews()
    c = make_client(tmp_path, reviews=reviews)
    register(c)
    run = search(c, service="aivideo").json()
    assert run["status"] == "done" and reviews.started == []
    leads = names(c)
    assert leads and all(x["service"] == "aivideo" for x in leads.values())


def test_aiads_takes_only_advertised(tmp_path):
    items = [{**SAMPLE[0], "placeId": "a1", "name": "Платит", "isAdvertised": True, "promoText": "Скидка 20%"},
             {**SAMPLE[0], "placeId": "a2", "name": "Не платит"}]
    c = make_client(tmp_path, places=FakePlaces(items=items))
    register(c)
    assert search(c, service="aiads").json()["status"] == "done"
    leads = names(c)
    assert set(leads) == {"Платит"} and "«Скидка 20%»" in leads["Платит"]["reason"]


def test_segment_drops_places_outside_it(tmp_path):
    items = [{**SAMPLE[0], "placeId": "s1", "name": "КГУ «Школа-гимназия № 12»", "categoryPrimary": "Школы"},
             {**SAMPLE[0], "placeId": "s2", "name": "Coding Kids", "categoryPrimary": "Школы программирования"}]
    c = make_client(tmp_path, places=FakePlaces(items=items))
    register(c)
    run = search(c, niche="современные школы", service="aivideo").json()
    assert run["status"] == "done"
    assert set(names(c)) == {"Coding Kids"}


def test_same_place_is_a_lead_for_each_service(client):
    search(client)
    search(client, service="smm")
    data = client.get("/api/leads").json()
    assert data["by_service"]["site"] > 0 and data["by_service"]["smm"] == 3
    both = [x for x in data["leads"] if x["name"] == "Дантист без сайта"]
    assert sorted(x["service"] for x in both) == ["site", "smm"]
    assert {x["service"] for x in client.get("/api/leads", params={"service": "smm"}).json()["leads"]} == {"smm"}
    assert client.get("/api/leads", params={"service": "nope"}).status_code == 400
    assert client.get("/api/leads.csv", params={"service": "smm"}).content.decode("utf-8-sig").count("Instagram,") >= 3


def test_unknown_service_rejected(client):
    assert search(client, service="crypto").status_code == 422


def test_review_services_unavailable_without_reviews(client):
    me = client.get("/api/me").json()
    available = {s["key"]: s["available"] for s in me["services"]}
    assert available == {"site": True, "chatbot": False, "booking": False, "reputation": False,
                         "smm": True, "aivideo": True, "aiads": True, "leadparser": True,
                         "launch": True}
    r = search(client, service="booking")
    assert r.status_code == 400 and "отзывам" in r.json()["detail"]


def test_old_sqlite_unique_rebuilt_and_data_kept(tmp_path):
    import sqlite3

    from web.db import SCHEMA, Database
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    # таблица лидов, как в базах до услуг: без колонки service и с уникальностью «агентство + место»
    old = SCHEMA.replace("    service TEXT NOT NULL DEFAULT 'site'\n", "    UNIQUE (agency_id, place_id)\n")
    raw.executescript(old)
    raw.execute("INSERT INTO agencies (name, email, pw_hash, created_at) VALUES ('A', 'a@x', 'h', 't')")
    raw.execute("INSERT INTO leads (agency_id, place_id, name, found_at, updated_at, note) "
                "VALUES (1, 'p1', 'Клиника', 't', 't', 'заметка')")
    raw.commit()
    raw.close()
    Database(path).init()
    conn = sqlite3.connect(path)
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'leads'").fetchone()[0]
    assert "UNIQUE (agency_id, place_id)" not in ddl
    assert conn.execute("SELECT name, note, service FROM leads").fetchall() == [("Клиника", "заметка", "site")]
    conn.execute("INSERT INTO leads (agency_id, place_id, name, found_at, updated_at, service) "
                 "VALUES (1, 'p1', 'Клиника', 't', 't', 'smm')")  # другая услуга — можно
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO leads (agency_id, place_id, name, found_at, updated_at, service) "
                     "VALUES (1, 'p1', 'Клиника', 't', 't', 'smm')")
