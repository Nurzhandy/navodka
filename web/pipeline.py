"""Поиск агентства по шагам — так он работает и на сервере, и в бессерверных функциях Vercel.

    queued  → запускаем актор мест 2ГИС
    places  → ждём его; потом отбор, проверка сайтов, балл (leadgen, как в run.py) → запускаем актор отзывов
    reviews → ждём его; находим боль в отзывах, пересчитываем балл → лиды в CRM
    done / error

Шаг делает тот, кто опрашивает статус поиска (страница кабинета каждые 2–3 секунды). Фоновых потоков нет:
если сервер перезапустится, Apify-запуск продолжит работать, а поиск продолжится со следующего опроса.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from leadgen import segments
from leadgen.config import Rules, Settings
from leadgen.models import Lead, normalize
from leadgen.pitch import market_stats
from leadgen.qualify import Qualification, branch_counts
from leadgen.reviews import ReviewInsight, by_place, quotes_payload, rescore
from leadgen.services import SERVICES, evaluate, is_chain, review_candidates
from leadgen.sheets import COLUMNS, to_row
from leadgen.site_audit import Fetch
from leadgen.sources import instagram
from leadgen.sources.twogis_apify import SourceError, places_from_items
from run import Summary, process
from web.db import Conn, Database, ago, now

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
ACTIVE = ("queued", "places", "reviews")
CLAIM_SECONDS = 240  # столько шаг может идти, прежде чем другой опрос перехватит поиск
MAX_AGE_SECONDS = 45 * 60
REVIEW_PRICE_USD = 0.0005


class PlacesSource(Protocol):
    def start(self, city: str, niche: str, limit: int) -> str: ...
    def result(self, token: str, city: str, limit: int) -> list[dict[str, Any]] | None: ...


class ReviewsSource(Protocol):
    def start(self, urls: list[str], per_place: int) -> str: ...
    def result(self, token: str) -> list[dict[str, Any]] | None: ...


# --- Apify ---

class _Actor:
    def __init__(self, client: Any, actor_id: str) -> None:
        self.client, self.actor_id = client, actor_id

    def start(self, run_input: dict[str, Any], max_items: int, max_usd: float) -> str:
        try:
            run = self.client.actor(self.actor_id).start(
                run_input=run_input, max_items=max_items, max_total_charge_usd=Decimal(str(round(max_usd, 2))),
            )
        except Exception as e:  # неверный токен, нет кредита, сеть
            raise SourceError(f"Apify: {e}") from e
        return str(run.id)

    def result(self, token: str) -> list[dict[str, Any]] | None:
        try:
            run = self.client.run(token).get()
            if run is None:
                raise SourceError("Apify: запуск не найден")
            status = str(getattr(run.status, "value", run.status))
            if status in ("READY", "RUNNING"):
                return None
            if status != "SUCCEEDED":
                raise SourceError(f"Apify: запуск завершился со статусом {status}")
            return [i for i in self.client.dataset(run.default_dataset_id).iterate_items() if isinstance(i, dict)]
        except SourceError:
            raise
        except Exception as e:
            raise SourceError(f"Apify: {e}") from e


class ApifyPlaces:
    def __init__(self, client: Any, settings: Settings) -> None:
        self.actor = _Actor(client, settings.actor_id)
        self.price = settings.price_per_1000

    def start(self, city: str, niche: str, limit: int) -> str:
        # locale не передаём: с "ru_RU" актор не находит казахстанские места (см. twogis_apify.py)
        run_input: dict[str, Any] = {"searchQueries": segments.queries(niche, city), "city": city,
                                     "maxItems": limit}
        if per_query := segments.per_query(niche, limit, city):
            run_input["maxItemsPerQuery"] = per_query
        return self.actor.start(run_input, limit, max_usd=limit / 1000 * self.price * 1.5 + 0.05)

    def result(self, token: str, city: str, limit: int) -> list[dict[str, Any]] | None:
        items = self.actor.result(token)
        return None if items is None else places_from_items(items, city, limit)


class ApifyReviews:
    def __init__(self, client: Any, actor_id: str) -> None:
        self.actor = _Actor(client, actor_id)

    def start(self, urls: list[str], per_place: int) -> str:
        total = len(urls) * per_place
        run_input = {
            "startUrls": [{"url": u} for u in urls],
            "maxPlaces": len(urls),
            "maxReviewsPerPlace": per_place,
            "maxItems": total,
            "onlyWithText": True,
        }
        return self.actor.start(run_input, total, max_usd=total * REVIEW_PRICE_USD * 1.5 + 0.05)

    def result(self, token: str) -> list[dict[str, Any]] | None:
        return self.actor.result(token)


class ApifyInstagram:
    """Фрилансеры из Instagram: по одному запуску актора на профессию, токен — список запусков."""

    def __init__(self, client: Any) -> None:
        self.actor = _Actor(client, instagram.ACTOR_ID)

    def start(self, city: str, niche: str, limit: int) -> str:
        sphere = segments.expert_sphere(niche)
        qs = (instagram.queries(city, sphere.queries, sphere.queries_en) if sphere else instagram.queries(city))
        n = instagram.per_query(limit, len(qs))
        runs = [
            self.actor.start({"search": q, "searchType": "user", "searchLimit": n}, n,
                             max_usd=n * instagram.PRICE_PER_PROFILE_USD * 1.5 + 0.05)
            for q in qs
        ]
        return json.dumps(runs)

    def result(self, token: str, city: str, limit: int) -> list[dict[str, Any]] | None:
        items: list[dict[str, Any]] = []
        for run in json.loads(token):
            part = self.actor.result(run)
            if part is None:
                return None
            items.extend(part)
        return instagram.places_from_profiles(items, city, limit)


def apify_sources(settings: Settings, rules: Rules) -> tuple[PlacesSource, ReviewsSource, PlacesSource]:
    from apify_client import ApifyClient

    client = ApifyClient(settings.apify_token)
    return ApifyPlaces(client, settings), ApifyReviews(client, rules.reviews.actor_id), ApifyInstagram(client)


# --- демо без Apify ---

def _raw_from_row(r: dict[str, str]) -> dict[str, Any]:
    """Строка старой выгрузки → карточка в формате 2ГИС, чтобы прогнать её через тот же отбор."""
    return {
        "placeId": r.get("placeId"),
        "name": r.get("Название"),
        "categoryPrimary": r.get("Рубрика"),
        "city": r.get("Город"),
        "address": r.get("Адрес"),
        "phones": [r["Телефон"]] if r.get("Телефон") else [],
        "website": r.get("Что вместо сайта") or None,
        "socialProfiles": [{"type": "instagram", "url": r["Instagram"]}] if r.get("Instagram") else [],
        "rating": r.get("Рейтинг") or None,
        "reviewCount": r.get("Отзывы") or 0,
        "url": r.get("Ссылка 2ГИС"),
    }


def demo_items(root: Path = ROOT) -> list[dict[str, Any]]:
    """Настоящие карточки стоматологий Алматы из тестов и прошлых выгрузок."""
    fixture = root / "tests" / "fixtures" / "twogis_real_almaty.json"
    items: list[dict[str, Any]] = json.loads(fixture.read_text(encoding="utf-8")) if fixture.exists() else []
    seen = {i.get("placeId") for i in items}
    for path in sorted((root / "out").glob("leads_*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("placeId") and row["placeId"] not in seen:
                    seen.add(row["placeId"])
                    items.append(_raw_from_row(row))
    return items


class DemoPlaces:
    def __init__(self, root: Path = ROOT) -> None:
        self.root = root

    def start(self, city: str, niche: str, limit: int) -> str:
        return "demo"

    def result(self, token: str, city: str, limit: int) -> list[dict[str, Any]] | None:
        return demo_items(self.root)[:limit]


# --- шаги поиска ---

@dataclass
class Context:
    places: PlacesSource
    reviews: ReviewsSource | None
    rules: Rules
    audit: Fetch | None
    instagram: PlacesSource | None = None


def _claim(c: Conn, search_id: int) -> bool:
    with c.tx():
        cur = c.execute(
            "UPDATE searches SET claimed_at = ? WHERE id = ? AND status IN ('queued', 'places', 'reviews') "
            "AND (claimed_at IS NULL OR claimed_at < ?)",
            (now(), search_id, ago(CLAIM_SECONDS)),
        )
    return cur.rowcount == 1


def _update(c: Conn, search_id: int, **fields: Any) -> None:
    sets = ", ".join(f"{k} = ?" for k in fields)  # ключи — только имена колонок из этого модуля
    with c.tx():
        c.execute(f"UPDATE searches SET {sets} WHERE id = ?", (*fields.values(), search_id))


def _fail(c: Conn, search_id: int, message: str) -> None:
    _update(c, search_id, status="error", error=message, finished_at=now(), claimed_at=None)


def advance(database: Database, search_id: int, ctx: Context) -> None:
    """Продвинуть поиск на сколько получится. Безопасно вызывать сколько угодно раз и из разных мест."""
    with database.session() as c:
        if not _claim(c, search_id):
            return
        try:
            _step(c, search_id, ctx)
        except SourceError as e:
            _fail(c, search_id, str(e))
        except Exception:
            log.exception("Поиск %s упал", search_id)
            _fail(c, search_id, "Поиск остановился из-за ошибки на сервере. Запустите его ещё раз.")
        finally:
            with c.tx():
                c.execute("UPDATE searches SET claimed_at = NULL WHERE id = ?", (search_id,))


def _places(s: Any, ctx: Context) -> list[dict[str, Any]] | None:
    """Места из 2ГИС; для готового сегмента (например «бренды одежды») — без тех, кто под него не подходит."""
    if segments.uses_instagram(s["niche"]):
        items = ctx.instagram.result(s["places_run"], s["city"], s["place_limit"]) if ctx.instagram else []
        sphere = segments.expert_sphere(s["niche"])
        if sphere is None or items is None:
            return items
        return [raw for raw in items if segments.expert_ok(sphere, raw)]  # эксперт именно этой сферы
    items = ctx.places.result(s["places_run"], s["city"], s["place_limit"])
    if items is None or s["demo"]:
        return items
    return segments.keep(s["niche"], items)


def _step(c: Conn, search_id: int, ctx: Context) -> None:
    s = c.execute("SELECT * FROM searches WHERE id = ?", (search_id,)).fetchone()
    if s is None or s["status"] not in ACTIVE:
        return
    if s["created_at"] < ago(MAX_AGE_SECONDS):
        _fail(c, search_id, "Поиск шёл дольше 45 минут и остановлен. Запустите его ещё раз.")
        return

    status = s["status"]
    if status == "queued":
        source = ctx.instagram if segments.uses_instagram(s["niche"]) else ctx.places
        if source is None:
            _fail(c, search_id, "Поиск в Instagram сейчас недоступен.")
            return
        token = source.start(s["city"], s["niche"], s["place_limit"])
        _update(c, search_id, status="places", places_run=token)
        status, s = "places", {**dict(s), "places_run": token}

    service = s["service"] or "site"
    if service != "site" or segments.is_expert(s["niche"]):  # у экспертов из Instagram нет карточки 2ГИС
        _service_step(c, s, status, ctx, service)
        return

    if status == "places":
        items = _places(s, ctx)
        if items is None:
            return
        summary = Summary()
        rows = process(items, s["niche"], ctx.rules, date.today(), summary, ctx.audit)
        _update(c, search_id, found=summary.found, leads=summary.leads, market=_market(items, ctx.rules))
        targets = _review_targets(rows, ctx.rules) if ctx.reviews and ctx.rules.reviews.enabled else []
        if not targets:
            _finish(c, s, rows, {}, set(), ctx.rules)
            return
        token = ctx.reviews.start([url for _, url in targets], ctx.rules.reviews.per_place)
        payload = {"rows": rows, "review_ids": [pid for pid, _ in targets]}
        _update(c, search_id, status="reviews", reviews_run=token, payload=json.dumps(payload, ensure_ascii=False))
        status, s = "reviews", {**dict(s), "reviews_run": token, "payload": json.dumps(payload)}

    if status == "reviews":
        payload = json.loads(s["payload"] or "{}")
        rows, review_ids = payload.get("rows", []), set(payload.get("review_ids", []))
        try:
            items = ctx.reviews.result(s["reviews_run"]) if ctx.reviews else []
        except SourceError as e:  # без отзывов лиды всё равно ценны — не теряем оплаченный поиск мест
            log.warning("Отзывы для поиска %s не получены: %s", search_id, e)
            _finish(c, s, rows, {}, set(), ctx.rules, reviews_failed=True)
            return
        if items is None:
            return
        _finish(c, s, rows, by_place(items), review_ids, ctx.rules)


def _service_step(c: Conn, s: Any, status: str, ctx: Context, service: str) -> None:
    """Чат-бот, онлайн-запись, отзывы, Instagram: смотрим все места (кроме сетей), доказательство — в отзывах."""
    if status == "places":
        items = _places(s, ctx)
        if items is None:
            return
        leads = [lead for lead in (_safe_normalize(raw) for raw in items) if lead]
        _update(c, s["id"], market=json.dumps(market_stats(leads, ctx.rules), ensure_ascii=False))
        branches = branch_counts(leads)
        leads = [lead for lead in leads if not is_chain(lead, branches, ctx.rules)]
        if not SERVICES[service].needs_reviews or segments.is_expert(s["niche"]):
            _update(c, s["id"], found=len(items))
            _finish_service(c, s, service, leads, {}, set(), ctx.rules)
            return
        targets = review_candidates(leads, ctx.rules)
        if not targets or ctx.reviews is None:
            _update(c, s["id"], found=len(items))
            _finish_service(c, s, service, leads, {}, set(), ctx.rules, reviews_failed=ctx.reviews is None)
            return
        token = ctx.reviews.start([lead.twogis_url for lead in targets], ctx.rules.reviews.per_place)
        payload = json.dumps({"leads": [asdict(lead) for lead in targets]}, ensure_ascii=False)
        _update(c, s["id"], found=len(items), leads=len(targets), status="reviews", reviews_run=token, payload=payload)
        status, s = "reviews", {**dict(s), "reviews_run": token, "payload": payload}

    if status == "reviews":
        leads = [Lead(**d) for d in json.loads(s["payload"] or "{}").get("leads", [])]
        ids = {lead.place_id for lead in leads}
        try:
            items = ctx.reviews.result(s["reviews_run"]) if ctx.reviews else []
        except SourceError as e:
            log.warning("Отзывы для поиска %s не получены: %s", s["id"], e)
            _finish_service(c, s, service, leads, {}, set(), ctx.rules, reviews_failed=True)
            return
        if items is None:
            return
        _finish_service(c, s, service, leads, by_place(items), ids, ctx.rules)


def _market(items: list[dict[str, Any]], rules: Rules) -> str:
    """Все места поиска, а не только лиды, — чтобы сравнить лида с нишей в отчёте."""
    leads = [lead for lead in (_safe_normalize(raw) for raw in items) if lead]
    return json.dumps(market_stats(leads, rules), ensure_ascii=False)


def _safe_normalize(raw: dict[str, Any]) -> Lead | None:
    try:
        return normalize(raw)
    except Exception as e:  # одна странная карточка не должна валить весь поиск
        log.warning("Пропущена битая карточка %s: %s", raw.get("placeId"), e)
        return None


def _finish_service(
    c: Conn, s: Any, service: str, leads: list[Lead], insights: dict[str, ReviewInsight], review_ids: set[str],
    rules: Rules, *, reviews_failed: bool = False,
) -> None:
    rows, per_row = [], {}
    for lead in leads:
        insight = insights.get(lead.place_id) or (ReviewInsight() if lead.place_id in review_ids else None)
        verdict = evaluate(service, lead, insight, rules, date.today())
        if verdict is None:
            continue
        q = Qualification(True, service, verdict.reason)
        rows.append(to_row(lead, q, verdict.score, s["niche"], date.today()))
        per_row[lead.place_id] = (insight, verdict.quotes)
    _finish(c, s, rows, {}, set(), rules, reviews_failed=reviews_failed, service=service, per_row=per_row,
            checked=len(review_ids) if insights or review_ids else 0)


def _review_targets(rows: list[list[Any]], rules: Rules) -> list[tuple[str, str]]:
    """Лучшие лиды поиска, у которых есть ссылка на карточку 2ГИС: (placeId, ссылка)."""
    idx_score, idx_url, idx_pid = COLUMNS.index("Балл"), COLUMNS.index("Ссылка 2ГИС"), COLUMNS.index("placeId")
    ranked = sorted(rows, key=lambda r: -(r[idx_score] or 0))
    return [(str(r[idx_pid]), r[idx_url]) for r in ranked if r[idx_url]][: rules.reviews.max_places]


_INSERT = """
INSERT INTO leads (
    agency_id, search_id, place_id, score, base_score, name, category, city, address, phone, whatsapp, instagram,
    site, reason, rating, reviews, twogis_url, niche, pain, pain_quotes, reviews_checked, unanswered_negative,
    service, status, note, found_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', '', ?, ?)
ON CONFLICT (agency_id, place_id, service) DO NOTHING
"""


def _num(value: Any, kind: type) -> Any:
    try:
        return kind(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _finish(
    c: Conn, s: Any, rows: list[list[Any]], insights: dict[str, ReviewInsight], review_ids: set[str],
    rules: Rules, *, reviews_failed: bool = False, service: str = "site",
    per_row: dict[str, tuple[ReviewInsight | None, list[dict]]] | None = None, checked: int | None = None,
) -> None:
    """Лиды в CRM. per_row — для услуг кроме сайта: балл уже посчитан, цитаты отобраны под услугу."""
    added = counted = 0
    stamp = now()
    with c.tx():
        for row in rows:
            v = dict(zip(COLUMNS, row))
            pid = str(v["placeId"])
            base = _num(v["Балл"], int) or 0
            if per_row is not None:
                insight, quotes = per_row[pid]
                score = base
            else:
                # место отдали на проверку, а отзывов с текстом нет — это тоже результат: боли не видно
                insight = insights.get(pid) or (ReviewInsight() if pid in review_ids else None)
                quotes = quotes_payload(insight) if insight else []
                score = rescore(base, insight, rules.reviews)
            counted += insight is not None
            cur = c.execute(_INSERT, (
                s["agency_id"], s["id"], pid, score, base,
                v["Название"] or "", v["Рубрика"] or "", v["Город"] or "", v["Адрес"] or "", v["Телефон"] or "",
                v["WhatsApp"] or "", v["Instagram"] or "", v["Что вместо сайта"] or "", v["Причина"] or "",
                _num(v["Рейтинг"], float), _num(v["Отзывы"], int) or 0, v["Ссылка 2ГИС"] or "", v["Ниша"] or "",
                insight.summary() if insight else "",
                json.dumps(quotes, ensure_ascii=False),
                insight.checked if insight else None, insight.unanswered_negative if insight else 0,
                service, stamp, stamp,
            ))
            added += cur.rowcount
        c.execute(
            """UPDATE searches SET status = 'done', leads = ?, added = ?, duplicates = ?, reviews_checked = ?,
               reviews_failed = ?, payload = NULL, finished_at = ? WHERE id = ?""",
            (len(rows), added, len(rows) - added, counted if checked is None else checked, int(reviews_failed),
             stamp, s["id"]),
        )
