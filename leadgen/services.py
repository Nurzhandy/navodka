"""Что продаёт агентство — и по каким признакам бизнесу это нужно.

«Сайт» отбирается как раньше (qualify.py + site_audit.py + отзывы). Остальные услуги решаются здесь:
по отзывам 2ГИС (чат-бот, онлайн-запись, работа с отзывами) или по карточке (Instagram, AI-видео).
AI-видео — два разных продукта: органика для соцсетей (нет TikTok и YouTube) и креативы для таргета
(бизнес уже платит за рекламу в 2ГИС — бюджет на рекламу есть).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from leadgen.config import Rules
from leadgen.models import Lead, host_of
from leadgen.qualify import classify_url
from leadgen.reviews import PAIN_KINDS, ReviewInsight, _plural, quotes_payload
from leadgen.score import _by_threshold
from leadgen.segments import is_digital


@dataclass(frozen=True)
class Service:
    key: str
    sell: str  # «чтобы продать …» — винительный падеж
    short: str  # метка в CRM
    needs_reviews: bool
    pain_kinds: tuple[str, ...] = ()


SERVICES: dict[str, Service] = {s.key: s for s in (
    Service("site", "сайт", "Сайт", needs_reviews=False),
    Service("chatbot", "чат-бота для WhatsApp", "Чат-бот", needs_reviews=True, pain_kinds=("unreachable", "messenger")),
    Service("booking", "онлайн-запись", "Онлайн-запись", needs_reviews=True, pain_kinds=("booking", "waiting")),
    Service("reputation", "работу с отзывами", "Отзывы", needs_reviews=True),
    Service("smm", "ведение Instagram", "Instagram", needs_reviews=False),
    Service("aivideo", "AI-видео для соцсетей", "AI-видео", needs_reviews=False),
    Service("aiads", "AI-видео для таргета", "AI-таргет", needs_reviews=False),
    Service("leadparser", "парсер клиентов", "Парсер", needs_reviews=False),
    # только для экспертов из Instagram: создать инфопродукт (курс, марафон, гайд) и продать его аудитории
    Service("launch", "запуск инфопродукта", "Запуск", needs_reviews=False),
)}
INSTAGRAM_ONLY = ("launch",)  # услуги без карточки 2ГИС — ищем только экспертов
VIDEO_CHANNELS = ("tiktok", "youtube")
DEFAULT = "site"


@dataclass
class Verdict:
    reason: str
    score: int
    quotes: list[dict]


def is_chain(lead: Lead, branches: Counter[str], rules: Rules) -> bool:
    in_run = branches[lead.org_id] if lead.org_id else 0
    return max(in_run, lead.branches or 0) > rules.max_branches


def _audience(lead: Lead, rules: Rules, *, with_rating: bool = True) -> int:
    """Насколько живой бизнес и легко ли до него достучаться: отзывы, рейтинг, WhatsApp/телефон."""
    points = _by_threshold(lead.reviews, rules.reviews_points)
    if with_rating:
        points += _by_threshold(lead.rating, rules.rating_points)
    if lead.whatsapp:
        points += rules.contact_points["whatsapp"]
    elif lead.phones:
        points += rules.contact_points["phone"]
    return points


def review_candidates(leads: list[Lead], rules: Rules) -> list[Lead]:
    """Чьи отзывы читать: самые обсуждаемые места с карточкой 2ГИС (у кого отзывов нет — боль не увидеть)."""
    with_reviews = [lead for lead in leads if lead.twogis_url and lead.reviews > 0]
    return sorted(with_reviews, key=lambda lead: -lead.reviews)[: rules.reviews.max_places]


def _ordered_quotes(insight: ReviewInsight, kinds: tuple[str, ...]) -> list[dict]:
    """Сначала цитаты про то, что продаёт агентство."""
    quotes = quotes_payload(insight, limit=20)
    return sorted(quotes, key=lambda q: q["kind"] not in kinds)[:5]


def _pain_reason(insight: ReviewInsight, kinds: tuple[str, ...]) -> tuple[str, int]:
    counts = Counter(p.kind for p in insight.pains if p.kind in kinds)
    parts = [f"{PAIN_KINDS[k][0]} ({n})" if n > 1 else PAIN_KINDS[k][0] for k, n in counts.most_common()]
    return ("Клиенты пишут: " + ", ".join(parts) if parts else ""), sum(counts.values())


# в рекламном тексте есть конкретное предложение — значит, рекламу делают всерьёз и считают отдачу
_OFFER = re.compile(r"скидк|акци|рассрочк|бесплатн|подар|кешбэк|\d\s*%|\d\s*(₸|тг|тенге)"
                    r"|discount|\boff\b|free|offer|cashback|installment|\b(aed|qar|omr|bhd|sar)\b"
                    r"|خصم|عرض|مجان|هدية", re.I)


def _card_score(lead: Lead, rules: Rules, evidence: int) -> int:
    """AI-видео: признаки из карточки. Аудитория (до 80) сжата до 60, чтобы баллы не упирались в 100."""
    return min(100, round(_audience(lead, rules) * 0.75) + evidence)


def _has_video(lead: Lead) -> bool:
    """Видео уже снимают: в карточке есть TikTok или YouTube."""
    video_links = any(h in u for u in lead.urls for h in ("tiktok.com", "youtube.com", "youtu.be"))
    return video_links or any(k in lead.socials for k in VIDEO_CHANNELS)


_BOOKING_HOSTS = ("zapis.kz", "dikidi", "yclients", "booking", "altegio", "easyweek", "fresha", "calendly",
                  "setmore", "vagaro", "taplink.cc/booking")

# фрилансер из Instagram продаёт услуги бизнесу, если об этом сказано в имени или шапке профиля
_FREELANCE = re.compile(
    r"таргет|smm|смм|маркетолог|маркетинг|реклам|продвижен|сайт|лендинг|tilda|тильд|веб|web|дизайн|"
    r"reels|рилс|мобилограф|контент|чат-бот|чатбот|бот\b|автоматизац|meta ads|tiktok ads|трафик|заявк|лидоген|"
    r"marketing|digital|content|creator|ugc|\bpr\b"
)
_TAKES_ORDERS = re.compile(r"услуг|заявк|клиент|пиш|direct|директ|запис|консультац|заказ|жаз|хабарлас")


def _instagram_freelancer(lead: Lead, rules: Rules) -> Verdict | None:
    text = f"{lead.name} {lead.category} {lead.bio}".lower().replace("ё", "е")
    if not _FREELANCE.search(text):
        return None
    parts, evidence = [], 0
    followers = lead.followers or 0
    if followers < 2000:
        parts.append(f"{followers} подписчиков — клиентов ищет сам")
        evidence += 20
    elif followers < 10000:
        parts.append(f"{followers} подписчиков")
        evidence += 10
    else:
        parts.append(f"{followers} подписчиков — скорее блогер или школа")
    if _TAKES_ORDERS.search(text):
        parts.append("в шапке зовёт клиентов")
        evidence += 10
    contact = rules.contact_points["whatsapp"] if lead.whatsapp else 0
    if lead.whatsapp:
        parts.append("WhatsApp в профиле")
    return Verdict("Фрилансер в Instagram: " + ", ".join(parts), min(100, 40 + contact + evidence), [])


def _leadparser(lead: Lead, rules: Rules, today: date | None) -> Verdict | None:
    """Парсер клиентов нужен тем, кто сам продаёт услуги бизнесу, и сильнее всего — тем, у кого клиентов мало."""
    if lead.place_id.startswith("ig:"):
        return _instagram_freelancer(lead, rules)
    if not is_digital(lead.name, lead.category):
        return None
    parts, evidence = [], 0
    if lead.reviews < 10:
        parts.append(f"мало отзывов в 2ГИС ({lead.reviews}) — клиентов пока немного" if lead.reviews
                     else "нет отзывов в 2ГИС — клиентов пока немного")
        evidence += 20
    elif lead.reviews < 30:
        parts.append(f"{lead.reviews} отзывов в 2ГИС — клиентская база небольшая")
        evidence += 10
    if lead.advertised:
        parts.append("платят за рекламу в 2ГИС — ищут клиентов")
        evidence += 15
    year = int(lead.created[:4]) if lead.created[:4].isdigit() else None
    if year and today and today.year - year <= 1:
        parts.append(f"в 2ГИС с {year} года — молодая компания")
        evidence += 10
    if not parts:
        parts.append("продают услуги бизнесу")
    contact = rules.contact_points["whatsapp"] if lead.whatsapp else rules.contact_points["phone"] if lead.phones else 0
    reason = "; ".join(parts)
    return Verdict(reason[0].upper() + reason[1:], min(100, 40 + contact + evidence), [])


# --- эксперты из Instagram: нутрициологи, тренеры, преподаватели музыки ---

_SELLS = re.compile(r"курс|марафон|консультац|запис|онлайн|программ|клиент|ученик|урок|занят|тренировк|"
                    r"индивидуальн|групп|course|lesson|class|coaching|program|online|session|booking")
_DM = re.compile(r"пиш|директ|direct|\bdm\b|whatsapp|ватсап|вацап|вотсап|в лс|личк|message|text me|жаз")
# уже продаёт инфопродукт — значит, запуски делает (агентству — продюсирование следующего)
_INFOPRODUCT = re.compile(r"курс|марафон|интенсив|вебинар|гайд|чек-лист|чеклист|поток|клуб|школа|академи|"
                          r"мастер-класс|воркшоп|практикум|наставничеств|менторств|"
                          r"course|marathon|webinar|guide|masterclass|workshop|academy|bootcamp|program")
# продаёт своё время: консультации, личные сессии, индивидуальные занятия — потолок дохода
_PERSONAL = re.compile(r"консультац|сесси|индивидуальн|персональн|личн\w* (работ|прием|приём)|"
                       r"запис|урок|занят|тренировк|сопровожд|разбор|consult|session|1:1|one-on-one|private")
_BOOKS = re.compile(r"запис|урок|занят|тренировк|консультац|пробн|lesson|class|session|booking|trial")


def _expert_base(lead: Lead, rules: Rules) -> tuple[int, list[str]]:
    """Аудитория эксперта: подписчики (есть кому продавать, но агентство ещё по карману), WhatsApp, продажи в шапке."""
    followers = lead.followers or 0
    parts = [f"{followers} подписчиков"]
    score = 30
    if 1000 <= followers < 20000:
        score += 20
    elif 20000 <= followers < 100000:
        score += 15
    elif followers >= 100000:
        score += 5
        parts[0] += " — крупный блогер"
    else:
        score += 10
    text = f"{lead.name} {lead.bio}".lower().replace("ё", "е")
    if _SELLS.search(text):
        score += 10
        parts.append("продаёт занятия или курсы")
    if lead.whatsapp:
        score += rules.contact_points["whatsapp"]
        parts.append("WhatsApp в профиле")
    return score, parts


def _instagram_expert(service: str, lead: Lead, rules: Rules) -> Verdict | None:
    """Эксперт из Instagram — лид ли он для услуги. Доказательство — в шапке профиля, отзывов 2ГИС у него нет."""
    if service not in ("launch", "site", "chatbot", "booking", "smm", "aivideo"):
        return None
    base, parts = _expert_base(lead, rules)
    text = f"{lead.name} {lead.bio}".lower().replace("ё", "е")
    links = [c for c in (classify_url(u, rules) for u in lead.urls) if c]
    if service == "launch":
        followers = lead.followers or 0
        if followers < 1000:  # продавать инфопродукт пока некому
            return None
        if _INFOPRODUCT.search(text):
            why = "Уже продаёт курсы или марафоны — можно продюсировать следующий запуск"
            evidence = 5
        elif _PERSONAL.search(text):
            why = "Продаёт только личное время — консультации и занятия, своего инфопродукта нет"
            evidence = 25
        else:
            why = "Есть аудитория, но ничего не продаёт — инфопродукта нет"
            evidence = 15
        if 3000 <= followers < 100000:
            evidence += 5  # аудитория, на которой запуск окупается
    elif service == "site":
        if any(kind == "real" for kind, _ in links):
            return None
        labels = sorted({label for _, label in links})
        why = (f"Вместо сайта {', '.join(labels)} в шапке Instagram" if labels
               else "Нет сайта: в шапке Instagram нет ссылки")
        evidence = 15 if labels else 20
    elif service == "chatbot":
        if not _DM.search(text) and not lead.whatsapp:
            return None
        why = "Заявки принимает вручную — в директ или WhatsApp"
        evidence = 20
    elif service == "booking":
        booking = any(any(b in (host_of(u) or "") for b in _BOOKING_HOSTS) for u in lead.urls)
        if booking or not _BOOKS.search(text):
            return None
        why = "Записывает на занятия вручную — онлайн-записи в шапке нет"
        evidence = 20
    elif service == "smm":
        followers = lead.followers or 0
        if followers >= 10000:
            return None
        why = f"Эксперт в Instagram, но аудитория небольшая ({followers}) — блог не растёт"
        evidence = 20 if followers < 3000 else 10
    else:  # aivideo
        why = "Эксперт в Instagram — AI-видео для Reels без съёмок"
        evidence = 10
    return Verdict(f"{why}; {', '.join(parts)}", min(100, base + evidence), [])


def evaluate(service: str, lead: Lead, insight: ReviewInsight | None, rules: Rules,
             today: date | None = None) -> Verdict | None:
    """Лид ли этот бизнес для услуги агентства. None — нет признаков, что услуга ему нужна."""
    if lead.place_id.startswith("ig:") and service != "leadparser":  # эксперт из Instagram
        return _instagram_expert(service, lead, rules)
    if service == "smm":
        if lead.instagram or "instagram" in lead.socials:
            return None
        others = sorted({k for k in lead.socials if k not in ("whatsapp",)})
        reason = "Нет Instagram в карточке 2ГИС" + (f", есть только {', '.join(others)}" if others else "")
        evidence = 15 if others else 20
        return Verdict(reason, min(100, _audience(lead, rules) + evidence), [])

    if service == "aivideo":
        # Видео уже снимают — есть TikTok или YouTube. Иначе видео-канала нет: с Instagram — готовы к Reels.
        if _has_video(lead):
            return None
        has_instagram = bool(lead.instagram or "instagram" in lead.socials)
        reason = ("Ведут Instagram, но нет TikTok и YouTube — нет видео для Reels и рекламы" if has_instagram
                  else "Нет видео-каналов: ни TikTok, ни YouTube, ни Instagram")
        return Verdict(reason, _card_score(lead, rules, 25 if has_instagram else 10), [])

    if service == "aiads":
        if not lead.advertised:
            return None
        has_video = _has_video(lead)
        promo = " ".join(lead.promo.split())
        reason = "Платят за рекламу в 2ГИС" + (f": «{promo[:120]}»" if promo else "")
        if not has_video:
            reason += ". Видео-каналов нет — креативов для таргета, скорее всего, тоже"
        offer = bool(_OFFER.search(promo.lower()))
        return Verdict(reason, _card_score(lead, rules, 15 + (0 if has_video else 15) + (10 if offer else 0)), [])

    if service == "leadparser":
        return _leadparser(lead, rules, today)

    if insight is None:  # остальным услугам нужны отзывы
        return None

    if service == "reputation":
        unanswered = insight.unanswered_negative
        low = lead.rating is not None and lead.rating < 4.5 and lead.reviews >= 10
        if not unanswered and not low:
            return None
        parts = []
        if unanswered:
            word = _plural(unanswered, "негативный отзыв", "негативных отзыва", "негативных отзывов")
            parts.append(f"{unanswered} {word} без ответа владельца")
        if low:
            parts.append(f"рейтинг {lead.rating:.1f}".replace(".", ","))
        evidence = (20 if unanswered >= 3 else 12 if unanswered else 0)
        evidence += 10 if lead.rating is not None and lead.rating < 4.0 else 5 if low else 0
        score = _audience(lead, rules, with_rating=False) + min(evidence, 25)
        reason = ", ".join(parts)
        quotes = quotes_payload(insight, unanswered=True) or quotes_payload(insight)
        return Verdict(reason[0].upper() + reason[1:], min(100, score), quotes)

    kinds = SERVICES[service].pain_kinds
    reason, found = _pain_reason(insight, kinds)
    if not found:
        return None
    evidence = 25 if found >= 2 else 15
    return Verdict(reason, min(100, _audience(lead, rules) + evidence), _ordered_quotes(insight, kinds))
