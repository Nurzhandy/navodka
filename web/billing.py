"""Подписка: тарифы, пробные поиски и оплата через Stripe.

Доступ к поиску решается здесь:
- владелец сайта (e-mail из NAVODKA_OWNER_EMAILS) ищет без подписки;
- у кого подписка активна — по лимитам своего тарифа;
- остальные — пробные TRIAL_SEARCHES поисков до TRIAL_MAX_PLACES мест.

Состояние подписки приходит только из вебхука Stripe (подпись проверяется), страница оплаты — Stripe Checkout.
Цены передаются в Checkout прямо в запросе (price_data), заводить товары в кабинете Stripe не нужно.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

TRIAL_SEARCHES = 3
TRIAL_MAX_PLACES = 50
ACTIVE_STATUSES = ("active", "trialing")
CURRENCY = "kzt"  # у Stripe тенге — с тиынами: сумма × 100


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


@dataclass
class Access:
    kind: str  # owner | paid | trial
    plan: Plan | None
    trial_left: int
    status: str

    def payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "plan": self.plan.key if self.plan else None,
            "plan_name": self.plan.name if self.plan else None,
            "status": self.status,
            "trial_left": self.trial_left,
            "trial_total": TRIAL_SEARCHES,
            "trial_max_places": TRIAL_MAX_PLACES,
        }


def access(agency: Any, searches_used: int, owners: set[str]) -> Access:
    status = agency["subscription_status"] or ""
    if str(agency["email"]).lower() in owners:
        return Access("owner", None, 0, status)
    plan = PLANS.get(agency["plan"] or "")
    if plan and status in ACTIVE_STATUSES:
        return Access("paid", plan, 0, status)
    return Access("trial", None, max(0, TRIAL_SEARCHES - searches_used), status)


def plans_payload() -> list[dict[str, Any]]:
    return [{"key": p.key, "name": p.name, "price": p.price, "places": p.places, "reviews": p.reviews,
             "note": p.note} for p in PLANS.values()]


class BillingError(Exception):
    pass


class StripeBilling:
    """Тонкая обёртка над Stripe: Checkout, портал клиента, проверка вебхука."""

    def __init__(self, secret_key: str, webhook_secret: str) -> None:
        import stripe

        self.stripe = stripe
        self.key = secret_key
        self.webhook_secret = webhook_secret

    def checkout_url(self, agency: Any, plan: Plan, base_url: str) -> str:
        params: dict[str, Any] = {
            "mode": "subscription",
            "client_reference_id": str(agency["id"]),
            "line_items": [{
                "quantity": 1,
                "price_data": {
                    "currency": CURRENCY,
                    "unit_amount": plan.price * 100,
                    "recurring": {"interval": "month"},
                    "product_data": {"name": f"Наводка — тариф «{plan.name}»"},
                },
            }],
            "metadata": {"agency_id": str(agency["id"]), "plan": plan.key},
            "subscription_data": {"metadata": {"agency_id": str(agency["id"]), "plan": plan.key}},
            # session_id подставляет Stripe: по нему кабинет сам проверит оплату, не дожидаясь вебхука
            "success_url": f"{base_url}/?billing=success&session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{base_url}/?billing=cancel",
            "allow_promotion_codes": True,
        }
        if agency["stripe_customer_id"]:
            params["customer"] = agency["stripe_customer_id"]
        else:
            params["customer_email"] = agency["email"]
        try:
            session = self.stripe.checkout.Session.create(api_key=self.key, **params)
        except self.stripe.StripeError as e:
            raise BillingError(str(e.user_message or e)) from e
        return str(session.url)

    def session(self, session_id: str) -> dict[str, Any]:
        """Сессия Checkout вместе с подпиской — прямо из Stripe, по секретному ключу."""
        try:
            obj = self.stripe.checkout.Session.retrieve(session_id, api_key=self.key, expand=["subscription"])
        except self.stripe.StripeError as e:
            raise BillingError(str(e.user_message or e)) from e
        return json.loads(json.dumps(obj.to_dict(), default=str))

    def portal_url(self, customer_id: str, base_url: str) -> str:
        try:
            session = self.stripe.billing_portal.Session.create(
                api_key=self.key, customer=customer_id, return_url=f"{base_url}/",
            )
        except self.stripe.StripeError as e:
            raise BillingError(str(e.user_message or e)) from e
        return str(session.url)

    def event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        """Проверяет подпись Stripe и возвращает событие как словарь."""
        try:
            self.stripe.Webhook.construct_event(payload, signature or "", self.webhook_secret)
        except (ValueError, self.stripe.SignatureVerificationError) as e:
            raise BillingError("Неверная подпись вебхука") from e
        return json.loads(payload)


def from_env(env: dict[str, str] | None = None) -> StripeBilling | None:
    env = env if env is not None else dict(os.environ)
    key, secret = env.get("STRIPE_SECRET_KEY", ""), env.get("STRIPE_WEBHOOK_SECRET", "")
    return StripeBilling(key, secret) if key and secret else None


# --- что вебхук или возврат с оплаты меняют в базе ---

def confirm_session(c: Any, agency_id: int, session: dict[str, Any]) -> str:
    """Возврат со страницы оплаты: включаем тариф, если сессия этого агентства и оплачена."""
    if str(session.get("client_reference_id")) != str(agency_id):
        raise BillingError("Эта оплата не от вашего аккаунта")
    if session.get("mode") != "subscription" or session.get("status") != "complete":
        raise BillingError("Оплата ещё не завершена")
    plan = (session.get("metadata") or {}).get("plan")
    if plan not in PLANS:
        raise BillingError("Неизвестный тариф в оплате")
    sub = session.get("subscription")
    sub_id, status, end = (sub.get("id"), sub.get("status") or "active", _period_end(sub)) if isinstance(sub, dict) \
        else (sub, "active", None)
    with c.tx():
        c.execute(
            "UPDATE agencies SET stripe_customer_id = ?, stripe_subscription_id = ?, plan = ?, "
            "subscription_status = ?, current_period_end = COALESCE(?, current_period_end) WHERE id = ?",
            (session.get("customer"), sub_id, plan, status, end, agency_id),
        )
    return f"confirm: агентство {agency_id} → {plan} ({status})"


def _period_end(sub: dict[str, Any]) -> int | None:
    end = sub.get("current_period_end")
    if end is None:  # в новых версиях API срок — у позиции подписки
        items = (sub.get("items") or {}).get("data") or []
        end = items[0].get("current_period_end") if items else None
    return int(end) if end else None


def apply_event(c: Any, event: dict[str, Any]) -> str:
    """Обновляет подписку агентства по событию Stripe. Возвращает, что сделано (для лога и тестов)."""
    kind = event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}

    if kind == "checkout.session.completed" and obj.get("mode") == "subscription":
        agency_id = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("agency_id")
        plan = (obj.get("metadata") or {}).get("plan")
        if not agency_id or plan not in PLANS:
            return "skip: нет агентства или тарифа"
        with c.tx():
            c.execute(
                "UPDATE agencies SET stripe_customer_id = ?, stripe_subscription_id = ?, plan = ?, "
                "subscription_status = 'active' WHERE id = ?",
                (obj.get("customer"), obj.get("subscription"), plan, int(agency_id)),
            )
        return f"checkout: агентство {agency_id} → {plan}"

    if kind in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        meta = obj.get("metadata") or {}
        status = "canceled" if kind.endswith("deleted") else str(obj.get("status") or "")
        row = c.execute(
            "SELECT id FROM agencies WHERE stripe_subscription_id = ?", (obj.get("id"),)
        ).fetchone()
        if row is None and meta.get("agency_id"):
            row = c.execute("SELECT id FROM agencies WHERE id = ?", (int(meta["agency_id"]),)).fetchone()
        if row is None:
            return "skip: подписка не найдена"
        plan = meta.get("plan") if meta.get("plan") in PLANS else None
        with c.tx():
            c.execute(
                "UPDATE agencies SET stripe_subscription_id = ?, stripe_customer_id = COALESCE(?, stripe_customer_id), "
                "subscription_status = ?, plan = COALESCE(?, plan), current_period_end = ? WHERE id = ?",
                (obj.get("id"), obj.get("customer"), status, plan, _period_end(obj), row["id"]),
            )
        return f"subscription: агентство {row['id']} → {status}"

    return f"skip: {kind}"
