"""Черновики сообщений владельцу бизнеса: первое и повторные.

Текст строится из того, что Наводка уже знает о лиде: услуга агентства, причина, цитата из отзыва,
рекламный текст в 2ГИС. Повод — проблема самого бизнеса, а не «нам нужен клиент».
Ничего не обещаем от имени агентства (сроки, цены): это агентство допишет само, черновик редактируется.
"""

from __future__ import annotations

import re
from typing import Any

FOLLOWUPS_MAX = 2  # после стольких повторных напоминания прекращаются


def _short_name(name: str) -> str:
    """«Astra Dent, стоматологическая клиника» → «Astra Dent»."""
    return (name or "").split(",")[0].strip() or "добрый день"


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def _quote(lead: dict[str, Any]) -> str:
    """Самая короткая цитата клиента — её легче прочитать в мессенджере."""
    quotes = [q.get("quote", "").strip() for q in lead.get("pain_quotes") or [] if q.get("quote")]
    if not quotes:
        return ""
    best = min(quotes, key=len)
    return best if len(best) <= 140 else best[:137].rstrip() + "…"


def _promo(reason: str) -> str:
    m = re.search(r"«(.+?)»", reason or "")
    return m.group(1) if m else ""


def _hello(lead: dict[str, Any], agency: str) -> str:
    who = f"Это {agency}." if agency else ""
    return f"Здравствуйте, {_short_name(lead.get('name', ''))}! {who}".strip()


def owner_reason(lead: dict[str, Any]) -> str:
    """Причина отбора так, чтобы её можно было показать самому владельцу: без «плохой сайт» и внутренних меток."""
    reason = (lead.get("reason") or "").strip().rstrip(".")
    if str(lead.get("place_id") or "").startswith("ig:") or reason.startswith("Фрилансер в Instagram"):
        return "Нашли ваш профиль в Instagram"
    if reason.startswith("Плохой сайт:"):
        return "На сайте есть проблемы: " + reason.split(":", 1)[1].strip()
    if reason.startswith("Вместо сайта"):
        return reason + " — своего сайта пока нет"
    if reason == "Нет сайта":
        return "Своего сайта пока нет"
    if reason.startswith("Платят за рекламу в 2ГИС"):
        return reason.replace("Платят за рекламу в 2ГИС", "Вы даёте рекламу в 2ГИС", 1).split(". Видео-каналов нет")[0]
    return reason


def _site_observation(reason: str) -> str:
    """Причина отбора на языке владельца: без «плохой сайт», вежливо и по делу."""
    if not reason:
        return ""
    if reason.startswith("Плохой сайт:"):
        return f"Заметили по вашему сайту: {reason.split(':', 1)[1].strip()}."
    if reason.startswith("Вместо сайта"):
        return f"Заметили, что {_lower_first(reason)} у вас."
    if reason == "Нет сайта":
        return "Заметили, что у вас пока нет сайта."
    return f"Посмотрели вашу карточку в 2ГИС: {_lower_first(reason)}."


def first_message(lead: dict[str, Any], agency: str) -> str:
    service = lead.get("service") or "site"
    reason = (lead.get("reason") or "").strip().rstrip(".")
    quote = _quote(lead)
    hello = _hello(lead, agency)
    said = f" В отзывах 2ГИС клиенты пишут: «{quote}»." if quote else ""

    if service == "chatbot":
        body = (f"{said.strip() or 'Заметили, что до вас бывает сложно дозвониться.'} Можем подключить чат-бота "
                "в WhatsApp: он отвечает клиентам сразу, даже ночью, и записывает их. "
                "Рассказать, как это работает у похожих бизнесов?")
    elif service == "booking":
        body = (f"{said.strip() or 'Заметили, что клиентам непросто записаться.'} Можем сделать онлайн-запись: "
                "клиент сам выбирает время, без звонков и ожидания. Показать, как это выглядит?")
    elif service == "reputation":
        body = (f"Посмотрели ваши отзывы в 2ГИС: {_lower_first(reason)}.{said} Помогаем отвечать на отзывы "
                "и поднимать рейтинг. Можем бесплатно прислать короткий разбор ваших отзывов?")
    elif service == "smm":
        body = ("Не нашли ваш Instagram в карточке 2ГИС, а клиенты часто ищут его перед визитом. "
                "Ведём Instagram для бизнеса: контент, Reels, ответы в директ. Интересно обсудить?")
    elif service == "aivideo":
        body = ("Видим, что у вас есть Instagram, но нет TikTok и YouTube. Делаем короткие видео для Reels "
                "и TikTok с помощью ИИ — быстро и без съёмочной группы. Прислать пример для вашей ниши?")
    elif service == "aiads":
        promo = _promo(reason)
        seen = f"Видели вашу рекламу в 2ГИС: «{promo}»." if promo else "Видели, что вы даёте рекламу в 2ГИС."
        body = (f"{seen} Можем сделать к ней видео-креативы для таргета в Instagram и TikTok. "
                "Прислать пример?")
    elif service == "leadparser":
        body = ("Помогаем агентствам и фрилансерам находить клиентов: сервис сам находит бизнесы, которым "
                "нужны ваши услуги, и показывает причину и WhatsApp. Хотите попробовать бесплатно?")
    else:  # site
        body = (f"{_site_observation(reason)}{said} Делаем сайты, через которые клиенты сами записываются "
                "и сразу пишут в WhatsApp. Показать пару примеров?").strip()
    return f"{hello}\n\n{body}"


def followup_message(lead: dict[str, Any], agency: str) -> str:
    """Повторное сообщение: первое — мягкое напоминание, второе — последнее, с простым «нет»."""
    name = _short_name(lead.get("name", ""))
    if lead.get("report_views") and not lead.get("interest_at"):
        sign = f" Это {agency}." if agency else ""
        return (f"Здравствуйте, {name}!{sign} Видели, что вы открыли наш разбор. Остались вопросы? "
                "Можем коротко созвониться и показать, что сделали бы первым делом.")
    if (lead.get("followups") or 0) >= 1:
        return (f"Здравствуйте, {name}! Последний раз напомню о себе. Если тема сейчас неактуальна — просто "
                "ответьте «нет», и больше не побеспокоим. Если интересно — пришлю пример за пять минут.")
    sign = f" Это снова {agency}." if agency else ""
    return (f"Здравствуйте, {name}!{sign} Писали вам пару дней назад. Если сейчас неудобно — подскажите, "
            "кому лучше написать или когда вернуться к разговору?")


def drafts(lead: dict[str, Any], agency: str) -> dict[str, Any]:
    contacted = lead.get("status") == "contacted"
    return {
        "first": first_message(lead, agency),
        "followup": followup_message(lead, agency),
        "suggest": "followup" if contacted else "first",
        "followups": lead.get("followups") or 0,
        "followups_max": FOLLOWUPS_MAX,
    }
