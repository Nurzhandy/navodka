"""Подписка без платёжного шлюза: оплата переводом в Kaspi, владелец подтверждает её в кабинете.

Доступ к поиску решается здесь:
- владелец сайта (e-mail из NAVODKA_OWNER_EMAILS) ищет без подписки и подтверждает оплаты;
- у кого тариф оплачен и срок не истёк — по лимитам своего тарифа;
- остальные — пробные TRIAL_SEARCHES поисков до TRIAL_MAX_PLACES мест.

Агентство переводит деньги по реквизитам (NAVODKA_KASPI_DETAILS, NAVODKA_KASPI_URL) и жмёт «Я оплатил»:
появляется заявка. Владелец сверяет её с приходом в Kaspi и включает тариф на PERIOD_DAYS дней.
Срок продлевается от текущего конца, если тариф ещё действует. Номера карт сайт не видит и не хранит.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

TRIAL_SEARCHES = 3
TRIAL_MAX_PLACES = 50
PERIOD_DAYS = 30
REMIND_DAYS = 3
PAYMENT_STATUSES = ("pending", "approved", "rejected")


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    price: int  # ₸ в месяц
    places: int  # мест в месяц
    reviews: bool  # услуги с отзывами 2ГИС и фрилансеры в Instagram
    note: str


PLANS: dict[str, Plan] = {p.key: p for p in (
    Plan("start", "Старт", 9_900, 1_000, False, "Сайт, ведение Instagram и AI-видео: услуги без чтения отзывов"),
    Plan("agency", "Агентство", 20_000, 3_000, True, "Все услуги с отзывами, фрилансеры в Instagram, CRM"),
    Plan("studio", "Студия", 49_000, 10_000, True, "Для команд: больше мест на те же услуги"),
)}


def owner_emails(env: dict[str, str] | None = None) -> set[str]:
    raw = (env if env is not None else os.environ).get("NAVODKA_OWNER_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def kaspi(env: dict[str, str] | None = None) -> dict[str, str]:
    """Куда переводить: текст реквизитов и (по желанию) ссылка на оплату в Kaspi."""
    env = env if env is not None else dict(os.environ)
    return {"details": env.get("NAVODKA_KASPI_DETAILS", "").strip(), "url": env.get("NAVODKA_KASPI_URL", "").strip()}


def _now() -> datetime:
    return datetime.now(UTC)


def _until(agency: Any) -> datetime | None:
    end = agency["current_period_end"]
    return datetime.fromtimestamp(int(end), UTC) if end else None


@dataclass
class Access:
    kind: str  # owner | paid | trial
    plan: Plan | None
    trial_left: int
    until: datetime | None

    def payload(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or _now()
        days_left = max(0, (self.until - now).days) if self.until else None
        return {
            "kind": self.kind,
            "plan": self.plan.key if self.plan else None,
            "plan_name": self.plan.name if self.plan else None,
            "until": self.until.date().isoformat() if self.until else None,
            "days_left": days_left,
            "renew_soon": self.kind == "paid" and days_left is not None and days_left < REMIND_DAYS,
            "trial_left": self.trial_left,
            "trial_total": TRIAL_SEARCHES,
            "trial_max_places": TRIAL_MAX_PLACES,
        }


def access(agency: Any, searches_used: int, owners: set[str], now: datetime | None = None) -> Access:
    now = now or _now()
    if str(agency["email"]).lower() in owners:
        return Access("owner", None, 0, None)
    plan, until = PLANS.get(agency["plan"] or ""), _until(agency)
    if plan and until and until > now:
        return Access("paid", plan, 0, until)
    return Access("trial", None, max(0, TRIAL_SEARCHES - searches_used), until)


def plans_payload() -> list[dict[str, Any]]:
    return [{"key": p.key, "name": p.name, "price": p.price, "places": p.places, "reviews": p.reviews,
             "note": p.note} for p in PLANS.values()]


class BillingError(Exception):
    pass


# --- заявки на оплату ---

def pending_request(c: Any, agency_id: int) -> Any:
    return c.execute(
        "SELECT * FROM payments WHERE agency_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1", (agency_id,)
    ).fetchone()


def request_payment(c: Any, agency_id: int, plan_key: str, payer: str, created_at: str) -> int:
    if plan_key not in PLANS:
        raise BillingError("Неизвестный тариф")
    if pending_request(c, agency_id):
        raise BillingError("Заявка на оплату уже ждёт проверки. Мы включим тариф, как только увидим перевод.")
    with c.tx():
        row = c.execute(
            "INSERT INTO payments (agency_id, plan, amount, payer, status, created_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?) RETURNING id",
            (agency_id, plan_key, PLANS[plan_key].price, payer, created_at),
        ).fetchone()
    return int(row["id"])


def decide(c: Any, payment_id: int, approve: bool, decided_at: str, now: datetime | None = None) -> str:
    """Владелец подтвердил или отклонил перевод. Подтверждение включает тариф на PERIOD_DAYS дней."""
    now = now or _now()
    pay = c.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if pay is None:
        raise BillingError("Заявка не найдена")
    if pay["status"] != "pending":
        raise BillingError("Эта заявка уже рассмотрена")
    with c.tx():
        if approve:
            agency = c.execute(
                "SELECT plan, current_period_end FROM agencies WHERE id = ?", (pay["agency_id"],)
            ).fetchone()
            current = _until(agency)
            start = current if current and current > now else now
            end = start + timedelta(days=PERIOD_DAYS)
            c.execute(
                "UPDATE agencies SET plan = ?, subscription_status = 'active', current_period_end = ? WHERE id = ?",
                (pay["plan"], int(end.timestamp()), pay["agency_id"]),
            )
        c.execute(
            "UPDATE payments SET status = ?, decided_at = ? WHERE id = ?",
            ("approved" if approve else "rejected", decided_at, payment_id),
        )
    return "approved" if approve else "rejected"
