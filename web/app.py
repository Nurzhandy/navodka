"""HTTP: вход агентств, запуск поиска, CRM лидов. Запуск: .venv/bin/python -m web"""

# без `from __future__ import annotations`: FastAPI должен видеть типы зависимостей, объявленных внутри create_app
import csv
import io
import json
import logging
import os
import re
import secrets
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from leadgen import outreach, pitch, region, segments
from leadgen.config import Settings, load_rules, load_settings
from leadgen.services import DEFAULT as DEFAULT_SERVICE
from leadgen.services import INSTAGRAM_ONLY, SERVICES
from leadgen.site_audit import Fetch, http_fetch
from leadgen.sources import instagram as instagram_src
from web import auth, billing, report
from web.db import STATUSES, Conn, Database, now
from web.pipeline import ACTIVE, ROOT, Context, DemoPlaces, PlacesSource, ReviewsSource, advance, apify_sources

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "navodka_sid"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

LEAD_FIELDS = (
    "id", "score", "base_score", "name", "category", "city", "address", "phone", "whatsapp", "instagram", "site",
    "reason", "rating", "reviews", "twogis_url", "niche", "status", "note", "found_at", "search_id", "pain",
    "reviews_checked", "unanswered_negative", "service", "contacted_at", "remind_at", "followups",
    "report_token", "report_views", "report_seen_at", "interest_at",
)
SEARCH_FIELDS = (
    "id", "city", "niche", "place_limit", "status", "demo", "found", "leads", "added", "duplicates", "error",
    "created_at", "finished_at", "reviews_checked", "reviews_failed", "service",
)
REMIND_DAYS = 3  # через сколько дней после сообщения без ответа напомнить дожать


def in_days(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")


STATUS_LABELS = {
    "new": "Новый", "contacted": "Написали", "replied": "Ответил", "call": "Созвон", "won": "Сделка", "lost": "Отказ",
}


class Register(BaseModel):
    agency: str = Field(min_length=2, max_length=80)
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v):
            raise ValueError("Проверьте e-mail")
        return v

    @field_validator("agency")
    @classmethod
    def _agency(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("Слишком коротко")
        return v


log = logging.getLogger("navodka.web")


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=128)


class PaymentRequest(BaseModel):
    plan: str
    payer: str = Field(min_length=2, max_length=80)

    @field_validator("plan")
    @classmethod
    def known_plan(cls, v: str) -> str:
        if v not in billing.PLANS:
            raise ValueError("Неизвестный тариф")
        return v

    @field_validator("payer")
    @classmethod
    def clean_payer(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Укажите, как вы подписаны в Kaspi")
        return v


class Decision(BaseModel):
    approve: bool


class NewSearch(BaseModel):
    city: str = Field(min_length=2, max_length=60)
    niche: str = Field(min_length=2, max_length=80)
    limit: int = Field(ge=10, le=500)
    service: str = DEFAULT_SERVICE

    @field_validator("service")
    @classmethod
    def _service(cls, v: str) -> str:
        if v not in SERVICES:
            raise ValueError("Неизвестная услуга")
        return v

    @field_validator("city", "niche")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Слишком коротко")
        return v


class LeadPatch(BaseModel):
    status: str | None = None
    note: str | None = Field(default=None, max_length=4000)
    followup: str | None = Field(default=None, pattern="^(sent|snooze)$")  # отправил повторное / напомнить позже

    @field_validator("status")
    @classmethod
    def _status(cls, v: str | None) -> str | None:
        if v is not None and v not in STATUSES:
            raise ValueError("Неизвестный статус")
        return v


class PitchRequest(BaseModel):
    lang: Literal["ru", "kk", "en", "ar"] | None = None  # не задан — язык по умолчанию для лида
    ai: bool = False


def _row(r: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: r[k] for k in keys}


def _lead(r: Any) -> dict[str, Any]:
    d = _row(r, LEAD_FIELDS)
    d["due"] = d.get("status") == "contacted" and bool(d.get("remind_at")) and d["remind_at"] <= now()
    try:
        d["pain_quotes"] = json.loads(r["pain_quotes"] or "[]")
    except (TypeError, ValueError):
        d["pain_quotes"] = []
    return d


def _csv_cell(value: Any) -> Any:
    """Ячейка, начинающаяся с = + - @, в Excel станет формулой — экранируем."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def create_app(
    database: Database | str | Path | None = None,
    *,
    settings: Settings | None = None,
    places: PlacesSource | None = None,
    reviews: ReviewsSource | None | bool = True,
    instagram: PlacesSource | None = None,
    paywall: bool | None = None,
    audit: Fetch | None | bool = True,
    monthly_places: int | None = None,
    cookie_secure: bool | None = None,
    ai_client: Any = None,
) -> FastAPI:
    """places/reviews=None|True → из настроек (Apify или демо). reviews=False — без отзывов."""
    if settings is None:
        load_dotenv(ROOT / ".env")
        settings = load_settings(os.environ)
    if database is None:
        database = os.getenv("DATABASE_URL") or os.getenv("NAVODKA_DB") or str(ROOT / "web" / "data" / "navodka.db")
    db = database if isinstance(database, Database) else Database(database)
    db.init()
    rules = load_rules(ROOT / "rules.yaml")

    demo = places is None and (os.getenv("NAVODKA_DEMO") == "1" or not settings.apify_token)
    if places is None:
        if demo:
            places, reviews = DemoPlaces(), (reviews if reviews not in (True, None) else None)
        else:
            apify_places, apify_reviews, apify_instagram = apify_sources(settings, rules)
            places, reviews = apify_places, (apify_reviews if reviews is True else reviews or None)
            instagram = instagram or apify_instagram
    elif reviews is True:
        reviews = None
    audit_fetch: Fetch | None = partial(http_fetch, timeout=rules.audit.timeout) if audit is True else (audit or None)
    ctx = Context(places=places, reviews=reviews or None, rules=rules, audit=audit_fetch, instagram=instagram)

    monthly = monthly_places if monthly_places is not None else int(os.getenv("NAVODKA_MONTHLY_PLACES", "5000"))
    site_monthly = int(os.getenv("NAVODKA_SITE_MONTHLY_PLACES", "20000"))
    secure = cookie_secure if cookie_secure is not None else os.getenv("NAVODKA_SECURE_COOKIE") == "1"
    throttle = auth.LoginThrottle()
    kaspi = billing.kaspi()
    # без оплаты в демо-режиме: там поиск ничего не стоит
    paywalled = (os.getenv("NAVODKA_PAYWALL", "1") == "1") if paywall is None else paywall
    paywalled = paywalled and not demo
    owners = billing.owner_emails()
    max_limit = min(500, settings.max_places_per_run)

    app = FastAPI(title="Наводка", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable) -> Response:
        # запросы, меняющие данные, — только со своей страницы
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            if origin and urlparse(origin).netloc != host:
                return JSONResponse({"detail": "Запрос с чужого сайта отклонён"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; img-src 'self' data:; frame-ancestors 'none'"
        )
        return response

    def conn() -> Iterator[Conn]:
        with db.session() as c:
            yield c

    DB = Annotated[Conn, Depends(conn)]

    def current(c: DB, navodka_sid: Annotated[str | None, Cookie()] = None) -> Any:
        agency = auth.agency_for_token(c, navodka_sid)
        if agency is None:
            raise HTTPException(401, "Войдите в кабинет")
        return agency

    Agency = Annotated[Any, Depends(current)]

    def set_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure, path="/"
        )

    AGENCY_COLUMNS = "id, name, email, plan, subscription_status, current_period_end"

    def searches_used(c: Conn, agency_id: int) -> int:
        return c.execute(
            "SELECT COUNT(*) AS n FROM searches WHERE agency_id = ? AND status != 'error'", (agency_id,)
        ).fetchone()["n"]

    def access_of(c: Conn, agency: Any) -> billing.Access:
        return billing.access(agency, searches_used(c, agency["id"]), owners)

    def me(agency: Any, c: Conn) -> dict[str, Any]:
        acc = access_of(c, agency)
        pending = billing.pending_request(c, agency["id"])
        return {
            "agency": agency["name"], "email": agency["email"], "demo": demo, "reviews": ctx.reviews is not None,
            "billing": {**acc.payload(), "paywall": paywalled, "kaspi": kaspi, "plans": billing.plans_payload(),
                        "pending": {"plan": pending["plan"], "amount": pending["amount"],
                                    "created_at": pending["created_at"]} if pending else None,
                        "admin": acc.kind == "owner"},
            "max_limit": max_limit, "statuses": STATUS_LABELS,
            "ai": ai_client is not None or pitch.ai_available(),
            "spheres": [{"label": sp.label, "title": sp.title} for sp in segments.SPHERES.values()],
            "expert_services": list(segments.EXPERT_SERVICES),
            "services": [{"key": sv.key, "sell": sv.sell, "short": sv.short,
                          "available": ctx.reviews is not None or not sv.needs_reviews} for sv in SERVICES.values()],
        }

    # --- вход ---

    @app.post("/api/auth/register", status_code=201)
    def register(body: Register, response: Response, c: DB) -> dict[str, Any]:
        try:
            with c.tx():
                row = c.execute(
                    "INSERT INTO agencies (name, email, pw_hash, created_at) VALUES (?, ?, ?, ?) RETURNING id",
                    (body.agency, body.email, auth.hash_password(body.password), now()),
                ).fetchone()
                token = auth.create_session(c, row["id"])
        except db.integrity_errors:
            raise HTTPException(409, "Этот e-mail уже зарегистрирован. Войдите в кабинет.") from None
        set_cookie(response, token)
        return me(c.execute(f"SELECT {AGENCY_COLUMNS} FROM agencies WHERE id = ?", (row["id"],)).fetchone(), c)

    @app.post("/api/auth/login")
    def login(body: Login, response: Response, c: DB) -> dict[str, Any]:
        email = body.email.strip().lower()
        if throttle.blocked(email):
            raise HTTPException(429, "Слишком много попыток. Подождите 15 минут.")
        row = c.execute(f"SELECT {AGENCY_COLUMNS}, pw_hash FROM agencies WHERE email = ?", (email,)).fetchone()
        if not auth.verify_password(body.password, row["pw_hash"] if row else auth.DUMMY_HASH) or row is None:
            throttle.fail(email)
            raise HTTPException(401, "Неверный e-mail или пароль")
        throttle.reset(email)
        with c.tx():
            token = auth.create_session(c, row["id"])
        set_cookie(response, token)
        return me(row, c)

    @app.post("/api/auth/logout", status_code=204)
    def logout(response: Response, c: DB, navodka_sid: Annotated[str | None, Cookie()] = None) -> None:
        with c.tx():
            auth.delete_session(c, navodka_sid)
        response.delete_cookie(COOKIE, path="/")

    @app.get("/api/me")
    def get_me(agency: Agency, c: DB) -> dict[str, Any]:
        return me(agency, c)

    # --- подписка ---

    @app.post("/api/billing/request", status_code=201)
    def payment_request(body: PaymentRequest, agency: Agency, c: DB) -> dict[str, Any]:
        """Агентство перевело деньги в Kaspi и просит включить тариф."""
        if access_of(c, agency).kind == "owner":
            raise HTTPException(400, "Ваш аккаунт ищет без подписки")
        try:
            billing.request_payment(c, agency["id"], body.plan, body.payer, now())
        except billing.BillingError as e:
            raise HTTPException(409, str(e)) from None
        log.warning("Заявка на оплату: агентство %s, тариф %s", agency["id"], body.plan)
        return me(agency, c)

    def owner_only(c: Conn, agency: Any) -> None:
        if access_of(c, agency).kind != "owner":
            raise HTTPException(403, "Только для владельца сервиса")

    @app.get("/api/admin/payments")
    def admin_payments(agency: Agency, c: DB) -> list[dict[str, Any]]:
        owner_only(c, agency)
        rows = c.execute(
            """SELECT p.id, p.plan, p.amount, p.payer, p.status, p.created_at, p.decided_at,
                      a.name AS agency, a.email, a.plan AS current_plan, a.current_period_end
               FROM payments p JOIN agencies a ON a.id = p.agency_id
               ORDER BY CASE WHEN p.status = 'pending' THEN 0 ELSE 1 END, p.id DESC LIMIT 100"""
        ).fetchall()
        return [{**{k: r[k] for k in ("id", "plan", "amount", "payer", "status", "created_at", "decided_at",
                                      "agency", "email", "current_plan")},
                 "plan_name": billing.PLANS[r["plan"]].name if r["plan"] in billing.PLANS else r["plan"],
                 "until": datetime.fromtimestamp(int(r["current_period_end"]), UTC).date().isoformat()
                 if r["current_period_end"] else None} for r in rows]

    @app.post("/api/admin/payments/{payment_id}")
    def admin_decide(payment_id: int, body: Decision, agency: Agency, c: DB) -> dict[str, str]:
        owner_only(c, agency)
        try:
            result = billing.decide(c, payment_id, body.approve, now())
        except billing.BillingError as e:
            raise HTTPException(409, str(e)) from None
        log.warning("Оплата %s: %s", payment_id, result)
        return {"status": result}

    # --- поиски ---

    def _active_ids(c: Conn, agency_id: int) -> list[int]:
        marks = ", ".join("?" for _ in ACTIVE)
        rows = c.execute(f"SELECT id FROM searches WHERE agency_id = ? AND status IN ({marks})", (agency_id, *ACTIVE))
        return [r["id"] for r in rows.fetchall()]

    @app.get("/api/searches")
    def list_searches(agency: Agency, c: DB) -> list[dict[str, Any]]:
        for search_id in _active_ids(c, agency["id"]):  # опрос статуса двигает поиск дальше
            advance(db, search_id, ctx)
        rows = c.execute(
            "SELECT * FROM searches WHERE agency_id = ? ORDER BY id DESC LIMIT 12", (agency["id"],)
        ).fetchall()
        return [_row(r, SEARCH_FIELDS) for r in rows]

    @app.post("/api/searches", status_code=202)
    def start_search(body: NewSearch, agency: Agency, c: DB) -> dict[str, Any]:
        if body.limit > max_limit:
            raise HTTPException(400, f"За один поиск можно проверить до {max_limit} мест")
        expert = segments.is_expert(body.niche)
        if expert:
            if ctx.instagram is None:
                raise HTTPException(400, "Поиск экспертов в Instagram недоступен в демо-режиме.")
            if body.service not in segments.EXPERT_SERVICES:
                names = ", ".join(SERVICES[k].short.lower() for k in segments.EXPERT_SERVICES)
                raise HTTPException(400, f"Экспертам из Instagram можно предложить: {names}.")
            if body.limit > instagram_src.MAX_PROFILES:
                raise HTTPException(400, f"В Instagram за один поиск — до {instagram_src.MAX_PROFILES} профилей.")
        elif body.niche.lower().strip().startswith(segments.EXPERTS):  # «эксперты» без сферы
            raise HTTPException(400, "Выберите сферу экспертов: " + ", ".join(
                sp.label for sp in segments.SPHERES.values()) + ".")
        elif body.service in INSTAGRAM_ONLY:
            raise HTTPException(400, "Запуск инфопродукта Наводка ищет среди экспертов: выберите нишу «эксперты» "
                                     "и сферу.")
        if SERVICES[body.service].needs_reviews and ctx.reviews is None and not expert:
            raise HTTPException(400, "Эта услуга ищет клиентов по отзывам 2ГИС, а в демо-режиме они недоступны. "
                                     "Выберите сайт или Instagram.")
        if segments.is_instagram(body.niche):
            if ctx.instagram is None:
                raise HTTPException(400, "Поиск фрилансеров в Instagram недоступен в демо-режиме.")
            if body.service != "leadparser":
                raise HTTPException(400, "Фрилансеров из Instagram Наводка ищет только под услугу «парсер клиентов».")
            if body.limit > instagram_src.MAX_PROFILES:
                raise HTTPException(400, f"В Instagram за один поиск — до {instagram_src.MAX_PROFILES} профилей.")
        place_cap = monthly
        if paywalled:
            acc = access_of(c, agency)
            if acc.kind == "trial":
                if acc.trial_left <= 0:
                    raise HTTPException(402, f"Пробные {billing.TRIAL_SEARCHES} поиска закончились. "
                                             "Оформите подписку, чтобы искать дальше.")
                if body.limit > billing.TRIAL_MAX_PLACES:
                    raise HTTPException(400, f"В пробном поиске — до {billing.TRIAL_MAX_PLACES} мест.")
            elif acc.kind == "paid":
                place_cap = acc.plan.places
                needs_reviews = SERVICES[body.service].needs_reviews or segments.uses_instagram(body.niche)
                if needs_reviews and not acc.plan.reviews:
                    raise HTTPException(402, f"В тарифе «{acc.plan.name}» нет поиска по отзывам и в Instagram. "
                                             "Он есть в тарифах «Агентство» и «Студия».")
        if _active_ids(c, agency["id"]):
            raise HTTPException(409, "Предыдущий поиск ещё идёт. Дождитесь его результатов.")
        month = datetime.now(UTC).strftime("%Y-%m")
        used = c.execute(
            "SELECT COALESCE(SUM(place_limit), 0) AS used FROM searches WHERE agency_id = ? AND status != 'error' "
            "AND substr(created_at, 1, 7) = ?",
            (agency["id"], month),
        ).fetchone()["used"]
        if not demo and used + body.limit > place_cap:
            left = max(0, place_cap - used)
            raise HTTPException(400, f"Лимит месяца — {place_cap} мест, осталось {left}. Уменьшите число мест.")
        # общий потолок на весь сайт: регистрация открыта, а платит за Apify владелец сайта
        everyone = c.execute(
            "SELECT COALESCE(SUM(place_limit), 0) AS used FROM searches WHERE status != 'error' AND demo = 0 "
            "AND substr(created_at, 1, 7) = ?",
            (month,),
        ).fetchone()["used"]
        if not demo and everyone + body.limit > site_monthly:
            raise HTTPException(429, "Поиск временно недоступен: исчерпан месячный лимит сервиса. Напишите нам.")
        with c.tx():
            search_id = c.execute(
                """INSERT INTO searches (agency_id, city, niche, place_limit, status, demo, created_at, service)
                   VALUES (?, ?, ?, ?, 'queued', ?, ?, ?) RETURNING id""",
                (agency["id"], region.search_city(body.city), body.niche, body.limit, int(demo), now(), body.service),
            ).fetchone()["id"]
        advance(db, search_id, ctx)  # запускаем Apify сразу; демо успевает целиком
        return _row(c.execute("SELECT * FROM searches WHERE id = ?", (search_id,)).fetchone(), SEARCH_FIELDS)

    # --- CRM ---

    def _leads(
        c: Conn, agency_id: int, status: str | None, q: str | None, pain: bool, service: str | None = None,
        due: bool = False,
    ) -> list[Any]:
        sql, args = "SELECT * FROM leads WHERE agency_id = ?", [agency_id]
        if due:
            sql += " AND status = 'contacted' AND remind_at IS NOT NULL AND remind_at <= ?"
            args.append(now())
        if service:
            sql += " AND service = ?"
            args.append(service)
        if status:
            sql += " AND status = ?"
            args.append(status)
        if pain:
            sql += " AND pain != ''"
        if q and q.strip():
            like = "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (" AND (lower(name) LIKE ? ESCAPE '\\' OR lower(address) LIKE ? ESCAPE '\\'"
                    " OR lower(reason) LIKE ? ESCAPE '\\' OR lower(note) LIKE ? ESCAPE '\\'"
                    " OR lower(pain) LIKE ? ESCAPE '\\')")
            args += [like] * 5
        return c.execute(sql + " ORDER BY score DESC, id DESC LIMIT 5000", args).fetchall()

    def _check_status(status: str | None, service: str | None = None) -> None:
        if status and status not in STATUSES:
            raise HTTPException(400, "Неизвестный статус")
        if service and service not in SERVICES:
            raise HTTPException(400, "Неизвестная услуга")

    def _funnel(c: Conn, agency_id: int) -> dict[str, int]:
        """Воронка до сделки: сколько лидов дошло до каждого шага (шаг включает всех, кто прошёл дальше)."""
        row = c.execute(
            "SELECT COUNT(*) AS found,"
            " SUM(CASE WHEN contacted_at IS NOT NULL OR status IN ('contacted', 'replied', 'call', 'won')"
            "     THEN 1 ELSE 0 END) AS contacted,"
            " SUM(CASE WHEN report_views > 0 THEN 1 ELSE 0 END) AS opened,"
            " SUM(CASE WHEN interest_at IS NOT NULL OR status IN ('replied', 'call', 'won') THEN 1 ELSE 0 END)"
            "     AS replied,"
            " SUM(CASE WHEN status = 'won' THEN 1 ELSE 0 END) AS won"
            " FROM leads WHERE agency_id = ?",
            (agency_id,),
        ).fetchone()
        return {k: int(row[k] or 0) for k in ("found", "contacted", "opened", "replied", "won")}

    @app.get("/api/leads")
    def list_leads(
        agency: Agency, c: DB, status: str | None = None, q: str | None = None, pain: bool = False,
        service: str | None = None, due: bool = False,
    ) -> dict[str, Any]:
        _check_status(status, service)
        counts = dict.fromkeys(STATUSES, 0)
        rows = c.execute("SELECT status, COUNT(*) AS n FROM leads WHERE agency_id = ? GROUP BY status", (agency["id"],))
        for r in rows.fetchall():
            counts[r["status"]] = r["n"]
        with_pain = c.execute(
            "SELECT COUNT(*) AS n FROM leads WHERE agency_id = ? AND pain != ''", (agency["id"],)
        ).fetchone()["n"]
        by_service = {r["service"]: r["n"] for r in c.execute(
            "SELECT service, COUNT(*) AS n FROM leads WHERE agency_id = ? GROUP BY service", (agency["id"],)
        ).fetchall()}
        due_count = c.execute(
            "SELECT COUNT(*) AS n FROM leads WHERE agency_id = ? AND status = 'contacted' AND remind_at IS NOT NULL "
            "AND remind_at <= ?", (agency["id"], now()),
        ).fetchone()["n"]
        return {
            "leads": [_lead(r) for r in _leads(c, agency["id"], status, q, pain, service, due)],
            "by_service": by_service,
            "due": due_count,
            "funnel": _funnel(c, agency["id"]),
            "counts": counts,
            "total": sum(counts.values()),
            "with_pain": with_pain,
        }

    @app.patch("/api/leads/{lead_id}")
    def update_lead(lead_id: int, body: LeadPatch, agency: Agency, c: DB) -> dict[str, Any]:
        lead = c.execute("SELECT * FROM leads WHERE id = ? AND agency_id = ?", (lead_id, agency["id"])).fetchone()
        if lead is None:
            raise HTTPException(404, "Лид не найден")
        changes: dict[str, Any] = body.model_dump(exclude_none=True, exclude={"followup"})
        if body.status and body.status != lead["status"]:
            if body.status == "contacted":  # написали первым сообщением — напомним дожать через REMIND_DAYS
                changes.update(contacted_at=now(), remind_at=in_days(REMIND_DAYS), followups=0)
            else:  # ответил, созвон, сделка, отказ или вернули в новые — напоминать не о чем
                changes["remind_at"] = None
        if body.followup:
            if (body.status or lead["status"]) != "contacted":
                raise HTTPException(400, "Напоминания есть только у лидов на этапе «Написали»")
            if body.followup == "sent":
                sent = (lead["followups"] or 0) + 1
                changes.update(followups=sent,
                               remind_at=in_days(REMIND_DAYS) if sent < outreach.FOLLOWUPS_MAX else None)
            else:
                changes["remind_at"] = in_days(REMIND_DAYS)
        if not changes:
            raise HTTPException(400, "Нечего сохранять")
        sets = ", ".join(f"{k} = ?" for k in changes)  # ключи — только поля модели и колонки выше
        with c.tx():
            c.execute(
                f"UPDATE leads SET {sets}, updated_at = ? WHERE id = ? AND agency_id = ?",
                (*changes.values(), now(), lead_id, agency["id"]),
            )
        return _lead(c.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone())

    @app.get("/api/leads/{lead_id}/draft")
    def lead_draft(lead_id: int, request: Request, agency: Agency, c: DB, lang: str | None = None) -> dict[str, Any]:
        row = c.execute("SELECT * FROM leads WHERE id = ? AND agency_id = ?", (lead_id, agency["id"])).fetchone()
        if row is None:
            raise HTTPException(404, "Лид не найден")
        lead = _lead(row)
        data = outreach.drafts(lead, agency["name"], lang)  # в заливе — английский или арабский
        data["report_url"] = None
        if lead.get("report_token"):  # разбор уже собран — первое сообщение сразу со ссылкой и сравнением
            data["report_url"] = _report_url(request, lead, lead["report_token"], data["lang"])
            data["first"] = pitch.template_message(lead, agency["name"], data["report_url"],
                                                   _market(c, row["search_id"]), data["lang"])
        data["wa_number"] = pitch.wa_number(lead)
        return data

    @app.get("/api/leads.csv")
    def export_leads(
        agency: Agency, c: DB, status: str | None = None, q: str | None = None, pain: bool = False,
        service: str | None = None,
    ) -> StreamingResponse:
        _check_status(status, service)
        buf = io.StringIO()
        buf.write("﻿")  # Excel узнаёт UTF-8
        w = csv.writer(buf)
        w.writerow(["Услуга", "Балл", "Название", "Рубрика", "Город", "Адрес", "Телефон", "WhatsApp", "Instagram",
                    "Что вместо сайта", "Причина", "Боль из отзывов", "Цитата из отзыва", "Рейтинг", "Отзывы",
                    "Ссылка 2ГИС", "Ниша", "Статус", "Заметка", "Найдено"])
        for r in _leads(c, agency["id"], status, q, pain, service):
            quotes = _lead(r)["pain_quotes"]
            w.writerow([_csv_cell(v) for v in (
                SERVICES[r["service"]].short if r["service"] in SERVICES else r["service"],
                r["score"], r["name"], r["category"], r["city"], r["address"], r["phone"], r["whatsapp"],
                r["instagram"], r["site"], r["reason"], r["pain"], quotes[0]["quote"] if quotes else "",
                r["rating"], r["reviews"], r["twogis_url"], r["niche"], STATUS_LABELS.get(r["status"], r["status"]),
                r["note"], r["found_at"][:10],
            )])
        name = f"navodka-leads-{datetime.now(UTC):%Y-%m-%d}.csv"
        return StreamingResponse(
            iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    # --- продажа лиду: первое сообщение и личный разбор ---

    def _market(c: Conn, search_id: Any) -> dict[str, Any]:
        if not search_id:
            return {}
        row = c.execute("SELECT market FROM searches WHERE id = ?", (search_id,)).fetchone()
        try:
            return json.loads(row["market"] or "{}") if row else {}
        except (TypeError, ValueError):
            return {}

    def _base_url(request: Request) -> str:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost"
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        return f"{proto}://{host}"

    def _report_url(request: Request, lead: dict[str, Any], token: str, lang: str) -> str:
        # язык по умолчанию для лида (английский в заливе, русский в Казахстане) — без параметра
        default = region.message_langs(lead)[0]
        suffix = f"?lang={lang}" if lang != default and lang in region.message_langs(lead) else ""
        return f"{_base_url(request)}/r/{token}{suffix}"

    @app.post("/api/leads/{lead_id}/pitch")
    def make_pitch(lead_id: int, body: PitchRequest, request: Request, agency: Agency, c: DB) -> dict[str, Any]:
        row = c.execute("SELECT * FROM leads WHERE id = ? AND agency_id = ?", (lead_id, agency["id"])).fetchone()
        if row is None:
            raise HTTPException(404, "Лид не найден")
        token = row["report_token"]
        if not token:
            token = secrets.token_urlsafe(9)
            with c.tx():
                c.execute("UPDATE leads SET report_token = ? WHERE id = ? AND report_token IS NULL", (token, lead_id))
            token = c.execute("SELECT report_token FROM leads WHERE id = ?", (lead_id,)).fetchone()["report_token"]
        lead = _lead(c.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone())
        market = _market(c, row["search_id"])
        gulf = region.is_gulf_lead(lead)
        # в заливе пишем по-английски или по-арабски; казахский там не к месту, и наоборот
        lang = region.pick_lang(lead, body.lang) if gulf or body.lang in region.LANGS else (body.lang or "ru")
        url = _report_url(request, lead, token, lang)
        text = None
        if body.ai or lang == "kk":
            text = pitch.ai_message(lead, agency["name"], url, market, lang=lang, client=ai_client)
        used_ai = text is not None
        if text is None:
            text = pitch.template_message(lead, agency["name"], url, market, lang if gulf else "ru")
        number = pitch.wa_number(lead)
        return {"text": text, "ai": used_ai, "report_url": url, "wa_number": number, "lang": lang,
                "wa_url": pitch.wa_link(number, text), "lead": lead}

    def _by_token(c: Conn, token: str) -> Any:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", token):
            return None
        return c.execute("SELECT * FROM leads WHERE report_token = ?", (token,)).fetchone()

    @app.get("/r/{token}", include_in_schema=False)
    def show_report(token: str, request: Request, c: DB, lang: str | None = None,
                    navodka_sid: Annotated[str | None, Cookie()] = None) -> HTMLResponse:
        row = _by_token(c, token)
        if row is None:
            return HTMLResponse(report.not_found(), status_code=404)
        viewer = auth.agency_for_token(c, navodka_sid)
        # своё агентство и превью ссылок в мессенджерах — не просмотр владельцем бизнеса
        own = viewer is not None and viewer["id"] == row["agency_id"]
        if not own and not report.is_bot(request.headers.get("user-agent")):
            with c.tx():
                c.execute("UPDATE leads SET report_views = report_views + 1, report_seen_at = ? WHERE id = ?",
                          (now(), row["id"]))
        agency_name = c.execute("SELECT name FROM agencies WHERE id = ?", (row["agency_id"],)).fetchone()["name"]
        lead = _lead(row)
        html = report.render(lead, agency_name, _market(c, row["search_id"]), token, region.pick_lang(lead, lang))
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

    @app.post("/r/{token}/interest", status_code=204)
    def report_interest(token: str, c: DB) -> None:
        row = _by_token(c, token)
        if row is None:
            raise HTTPException(404, "Разбор не найден")
        stamp = now()
        with c.tx():
            c.execute("UPDATE leads SET interest_at = COALESCE(interest_at, ?), updated_at = ? WHERE id = ?",
                      (stamp, stamp, row["id"]))
            c.execute("UPDATE leads SET status = 'replied', remind_at = NULL "
                      "WHERE id = ? AND status IN ('new', 'contacted')", (row["id"],))

    # --- страница ---

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
