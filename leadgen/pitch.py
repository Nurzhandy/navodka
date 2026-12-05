"""Как продать лиду: рынок ниши для сравнения, первое сообщение в WhatsApp и ссылка на него.

Рынок считается по всем местам того же поиска (уже оплачены — сравнение бесплатное):
«у 7 из 12 стоматологий рядом есть сайт, у вас нет». Сообщение — черновик outreach.first_message
плюс сравнение и ссылка;
если задан ANTHROPIC_API_KEY, Claude переписывает его живым языком (по-русски или по-казахски),
а при любой ошибке остаётся шаблон — демо не падает без интернета.
"""

from __future__ import annotations

import logging
import os
import re
import statistics
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from leadgen import region
from leadgen.config import Rules
from leadgen.models import Lead, host_of, mobile_whatsapp
from leadgen.outreach import first_message, owner_reason
from leadgen.qualify import classify_url

log = logging.getLogger(__name__)

AI_MODEL = "claude-opus-5-5"
_BOOKING_HOSTS = ("zapis.kz", "dikidi", "yclients", "booking", "altegio", "easyweek", "restoplace",
                  "fresha", "vagaro", "setmore", "calendly", "sevenrooms", "eatapp", "opentable")
_VIDEO = ("tiktok", "youtube")
LEADERS = 3


# --- рынок ниши ---

def _has_site(lead: Lead, rules: Rules) -> bool:
    return any((c := classify_url(u, rules)) and c[0] == "real" for u in lead.urls)


def _has_booking(lead: Lead) -> bool:
    return any(any(b in (host_of(u) or "") for b in _BOOKING_HOSTS) for u in lead.urls)


def _has_video(lead: Lead) -> bool:
    return any(k in lead.socials for k in _VIDEO) or any(
        h in u for u in lead.urls for h in ("tiktok.com", "youtube.com", "youtu.be"))


def market_stats(leads: list[Lead], rules: Rules) -> dict[str, Any]:
    """Сводка по всем местам поиска: доли с сайтом, Instagram, онлайн-записью, видео; рейтинг; лидеры."""
    places = [lead for lead in leads if not lead.place_id.startswith("ig:")]
    if not places:
        return {}
    n = len(places)
    rated = [lead.rating for lead in places if lead.rating]
    reviews = sorted(lead.reviews for lead in places)
    leaders = sorted(places, key=lambda lead: (-lead.reviews, -(lead.rating or 0)))[:LEADERS]
    return {
        "places": n,
        "with_site": sum(_has_site(lead, rules) for lead in places),
        "with_instagram": sum(bool(lead.instagram or "instagram" in lead.socials) for lead in places),
        "with_booking": sum(_has_booking(lead) for lead in places),
        "with_video": sum(_has_video(lead) for lead in places),
        "with_whatsapp": sum(bool(lead.whatsapp) for lead in places),
        "avg_rating": round(statistics.fmean(rated), 2) if rated else None,
        "median_reviews": int(statistics.median(reviews)) if reviews else 0,
        "leaders": [
            {"name": lead.name, "rating": lead.rating, "reviews": lead.reviews,
             "site": _has_site(lead, rules), "instagram": bool(lead.instagram or "instagram" in lead.socials)}
            for lead in leaders
        ],
    }


def _share(part: int, total: int) -> str:
    return f"{part} из {total}"


# подписи сравнения на английском и арабском: русская подпись → (en, ar)
_CMP: dict[str, tuple[str, str]] = {
    "Рейтинг в 2ГИС": ("Rating on 2GIS", "التقييم على 2GIS"),
    "Отзывов": ("Reviews", "عدد التقييمات"),
    "Свой сайт": ("Own website", "موقع خاص"),
    "Instagram в карточке": ("Instagram on the listing", "إنستغرام في الصفحة"),
    "Онлайн-запись": ("Online booking", "الحجز الإلكتروني"),
    "TikTok или YouTube": ("TikTok or YouTube", "تيك توك أو يوتيوب"),
    "WhatsApp для клиентов": ("WhatsApp for customers", "واتساب للعملاء"),
    "нет": ("none", "لا يوجد"),
    "с проблемами": ("has issues", "به مشاكل"),
    "клиенты жалуются на связь": ("customers complain they can't reach you", "العملاء يشتكون من صعوبة التواصل"),
}


def _translate_row(row: dict[str, str], lang: str) -> dict[str, str]:
    i = 1 if lang == "ar" else 0
    out = dict(row)
    out["label"] = _CMP.get(row["label"], (row["label"],) * 2)[i]
    out["you"] = _CMP.get(row["you"], (row["you"].replace(",", "."),) * 2)[i]
    m = re.fullmatch(r"(?:есть у |указан у )?(\d+) из (\d+)", row["market"])
    if m:
        a, b = m.groups()
        out["market"] = f"{a} من {b}" if lang == "ar" else f"{a} of {b}"
    elif m := re.fullmatch(r"([\d,]+) в среднем", row["market"]):
        out["market"] = (f"{m.group(1).replace(',', '.')} في المتوسط" if lang == "ar"
                         else f"{m.group(1).replace(',', '.')} on average")
    elif m := re.fullmatch(r"(\d+) у типичного места", row["market"]):
        out["market"] = f"{m.group(1)} لدى المكان المعتاد" if lang == "ar" else f"{m.group(1)} at a typical place"
    out["key"] = row["you"]  # русское значение — по нему выбирается строка для сообщения
    return out


def comparisons(lead: dict[str, Any], market: dict[str, Any], lang: str = "ru") -> list[dict[str, str]]:
    """Строки «вы — рынок» для отчёта: только те, где сравнение работает на продажу."""
    if lang in region.LANGS:
        return [_translate_row(r, lang) for r in comparisons(lead, market)]
    if not market or not market.get("places"):
        return []
    n = market["places"]
    rows: list[dict[str, str]] = []
    avg = market.get("avg_rating")
    if avg and lead.get("rating"):
        rows.append({"label": "Рейтинг в 2ГИС", "you": _num(lead["rating"]), "market": f"{_num(avg)} в среднем",
                     "bad": str(lead["rating"] < avg - 0.05).lower()})
    med = market.get("median_reviews") or 0
    if med:
        rows.append({"label": "Отзывов", "you": str(lead.get("reviews") or 0), "market": f"{med} у типичного места",
                     "bad": str((lead.get("reviews") or 0) < med).lower()})
    service = lead.get("service") or "site"
    if service == "site" and market["with_site"]:
        rows.append({"label": "Свой сайт", "you": "нет" if not _lead_has_site(lead) else "с проблемами",
                     "market": f"есть у {_share(market['with_site'], n)}", "bad": "true"})
    if service == "smm" and market["with_instagram"]:
        rows.append({"label": "Instagram в карточке", "you": "нет",
                     "market": f"есть у {_share(market['with_instagram'], n)}", "bad": "true"})
    if service == "booking" and market["with_booking"]:
        rows.append({"label": "Онлайн-запись", "you": "нет",
                     "market": f"есть у {_share(market['with_booking'], n)}", "bad": "true"})
    if service in ("aivideo", "aiads") and market["with_video"]:
        rows.append({"label": "TikTok или YouTube", "you": "нет",
                     "market": f"есть у {_share(market['with_video'], n)}", "bad": "true"})
    if service == "chatbot" and market["with_whatsapp"]:
        rows.append({"label": "WhatsApp для клиентов", "you": "клиенты жалуются на связь",
                     "market": f"указан у {_share(market['with_whatsapp'], n)}", "bad": "true"})
    return rows


def _lead_has_site(lead: dict[str, Any]) -> bool:
    return (lead.get("reason") or "").startswith("Плохой сайт")


def _num(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


# --- что предлагаем ---

OFFERS = {
    "site": "Делаем сайты с онлайн-записью и кнопкой WhatsApp, чтобы клиенты из поиска не уходили к конкурентам.",
    "chatbot": "Ставим WhatsApp-бота: он отвечает клиентам за секунды, круглосуточно, и сам записывает их.",
    "booking": "Подключаем онлайн-запись: клиент сам выбирает время, вы не теряете заявки и не путаете записи.",
    "reputation": "Берём отзывы на себя: отвечаем на каждый, поднимаем рейтинг и возвращаем недовольных клиентов.",
    "smm": "Ведём Instagram под ключ: контент, Reels и заявки в директ.",
    "aivideo": "Делаем AI-видео для Reels и TikTok без съёмочной группы — за пару дней.",
    "aiads": "Делаем AI-видеокреативы для таргета: реклама заметнее и дешевле статичных баннеров.",
    "leadparser": "Находим бизнесы, которым прямо сейчас нужны ваши услуги, — с доказательством из отзывов 2ГИС.",
    "launch": "Упаковываем вашу экспертизу в онлайн-продукт — курс, марафон или наставничество — "
              "и запускаем продажи вашей аудитории: прогрев, вебинар, продающие страницы, приём оплат.",
}


OFFERS_GULF: dict[str, tuple[str, str]] = {
    "site": ("We build websites with online booking and a WhatsApp button, so customers from search "
             "don't go to competitors.",
             "نصمم مواقع مع حجز إلكتروني وزر واتساب حتى لا يذهب العملاء من البحث إلى المنافسين."),
    "chatbot": ("We set up a WhatsApp bot that replies to customers in seconds, around the clock, and books them in.",
                "نجهز روبوت واتساب يرد على العملاء خلال ثوانٍ على مدار الساعة ويحجز لهم بنفسه."),
    "booking": ("We add online booking: customers pick a time themselves, and you never lose or mix up a booking.",
                "نضيف الحجز الإلكتروني: يختار العميل الوقت بنفسه ولا تضيع الحجوزات أو تختلط."),
    "reputation": ("We take care of your reviews: reply to each one, grow your rating and win back unhappy customers.",
                   "نتولى تقييماتكم: نرد على كل تقييم ونرفع التقييم العام ونستعيد العملاء غير الراضين."),
    "smm": ("We run your Instagram end to end: content, Reels and leads in DMs.",
            "ندير حسابكم على إنستغرام بالكامل: محتوى وريلز وطلبات عبر الرسائل."),
    "aivideo": ("We make AI videos for Reels and TikTok without a film crew, in a couple of days.",
                "نصنع فيديوهات بالذكاء الاصطناعي لريلز وتيك توك بدون فريق تصوير خلال يومين."),
    "aiads": ("We make AI video ads for targeting: more noticeable and cheaper than static banners.",
              "نصنع إعلانات فيديو بالذكاء الاصطناعي للاستهداف: أكثر لفتاً للنظر وأرخص من الصور الثابتة."),
    "leadparser": ("We find businesses that need your services right now, with proof from 2GIS reviews.",
                   "نجد الأنشطة التي تحتاج خدماتكم الآن، مع دليل من تقييمات 2GIS."),
    "launch": ("We turn your expertise into an online product — a course, a challenge or mentoring — and launch "
               "sales to your audience: warm-up, webinar, sales pages and payments.",
               "نحوّل خبرتكم إلى منتج رقمي — دورة أو تحدٍّ أو إرشاد — ونطلق مبيعاته لجمهوركم: تهيئة وندوة "
               "وصفحات بيع واستقبال المدفوعات."),
}


def offer(service: str, lang: str = "ru") -> str:
    if lang in region.LANGS:
        return OFFERS_GULF.get(service, OFFERS_GULF["site"])[1 if lang == "ar" else 0]
    return OFFERS.get(service, OFFERS["site"])


# --- первое сообщение ---

_REPORT_LINE = {"ru": "Собрали для вас короткий разбор: {url}", "en": "We put together a short review for you: {url}",
                "ar": "أعددنا لكم تحليلاً قصيراً: {url}"}


def template_message(lead: dict[str, Any], agency: str, report_url: str, market: dict[str, Any] | None,
                     lang: str = "ru") -> str:
    """Тот же вежливый черновик под услугу (outreach), плюс сравнение с нишей и ссылка на личный разбор."""
    tail = [_market_line(lead, market, lang), _REPORT_LINE.get(lang, _REPORT_LINE["ru"]).format(url=report_url)]
    return first_message(lead, agency, lang) + "\n\n" + " ".join(t for t in tail if t)


def _market_line(lead: dict[str, Any], market: dict[str, Any] | None, lang: str = "ru") -> str:
    if lang in region.LANGS:
        rows = [r for r in comparisons(lead, market or {}, lang) if r["key"] in ("нет", "с проблемами")]
        if not rows:
            return ""
        r = rows[0]
        if lang == "ar":
            return f"للمقارنة: {r['label']} متوفر لدى {r['market']} من الأماكن المشابهة في مدينتكم."
        return f"For comparison: {r['label'].lower()} — {r['market']} similar places in your city have it."
    rows = [r for r in comparisons(lead, market or {}) if r["you"] in ("нет", "с проблемами")]
    if not rows:
        return ""
    r = rows[0]
    where = " ".join(p for p in (lead.get("niche") or "", "в городе " + lead["city"] if lead.get("city") else "") if p)
    return f"Для сравнения: {r['label'].lower()} {r['market']} мест ({where})." if where else ""


# --- Claude ---

def ai_available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY"))


_SYSTEM = """Ты пишешь первое сообщение в WhatsApp от digital-агентства владельцу малого бизнеса ({country}).
Правила:
- 4–6 коротких предложений, без markdown, без эмодзи-гирлянд (максимум одно), обращение на «вы».
- Опирайся только на факты из данных. Ничего не выдумывай: ни цифр, ни отзывов, ни гарантий.
- Начни с того, кто пишет (название агентства), затем конкретное наблюдение (лучше всего — цитата клиента из отзыва),
  затем чем агентство поможет, затем ссылка на разбор ровно в том виде, как дана, и мягкий вопрос в конце.
- Тон: живой, уважительный, без продажного пафоса и без давления.
- Верни только текст сообщения."""

_LANGUAGES = {
    "ru": "на русском языке",
    "kk": "на казахском языке (қазақ тілінде), ссылку не переводи",
    "en": "на английском языке (English), вежливо и по-деловому, ссылку не меняй",
    "ar": "на арабском языке (العربية, современный литературный), ссылку не меняй",
}


def ai_message(lead: dict[str, Any], agency: str, report_url: str, market: dict[str, Any] | None,
               lang: str = "ru", client: Any = None) -> str | None:
    """Сообщение от Claude. None — ключа нет, ошибка или отказ: тогда берём шаблон."""
    if client is None:
        if not ai_available():
            return None
        try:
            import anthropic
        except ImportError:
            return None
        client = anthropic.Anthropic(timeout=40.0, max_retries=1)
    gulf = region.is_gulf_lead(lead)
    facts = {
        "агентство": agency,
        "бизнес": lead.get("name"), "рубрика": lead.get("category"), "город": lead.get("city"),
        "почему лид": owner_reason(lead, "en" if gulf else "ru"), "жалобы в отзывах": lead.get("pain"),
        "цитаты клиентов": [q.get("quote") for q in (lead.get("pain_quotes") or [])[:3]],
        "рейтинг": lead.get("rating"), "отзывов": lead.get("reviews"),
        "сравнение с нишей": comparisons(lead, market or {}, "en" if gulf else "ru"),
        "что предлагаем": offer(lead.get("service") or "site", "en" if gulf else "ru"),
        "ссылка на разбор": report_url,
        "черновик": template_message(lead, agency, report_url, market, lang if gulf else "ru"),
    }
    language = _LANGUAGES.get(lang, _LANGUAGES["ru"])
    country = ("страна Персидского залива, пиши в местной деловой манере" if gulf
               else "Россия" if region.is_russia_lead(lead) else "Казахстан")
    try:
        response = client.messages.create(
            model=AI_MODEL,
            max_tokens=2000,
            output_config={"effort": "low"},
            system=_SYSTEM.format(country=country),
            messages=[{"role": "user", "content": f"Напиши сообщение {language}. Данные:\n{facts}"}],
        )
    except Exception as e:  # сеть, ключ, лимиты — шаблон всё равно есть
        log.warning("Claude не ответил: %s", e)
        return None
    if getattr(response, "stop_reason", None) in ("refusal", "max_tokens"):  # отказ или текст оборвался
        return None
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    if not text:
        return None
    if report_url not in text:  # ссылка — главное в сообщении, без неё отчёт не откроют
        text += f"\n{report_url}"
    return text


# --- WhatsApp ---

def wa_number(lead: dict[str, Any]) -> str | None:
    """Номер для wa.me: из ссылки WhatsApp карточки или из мобильного телефона."""
    url = (lead.get("whatsapp") or "").strip()
    if url:
        parsed = urlparse(url if "://" in url else "https://" + url)
        digits = re.sub(r"\D", "", parsed.path) or re.sub(r"\D", "", (parse_qs(parsed.query).get("phone") or [""])[0])
        if len(digits) >= 10:
            return digits
    from_phone = mobile_whatsapp(lead.get("phone") or "")
    return from_phone.rsplit("/", 1)[-1] if from_phone else None


def wa_link(number: str | None, text: str) -> str:
    """wa.me с готовым текстом; без номера — выбор контакта в WhatsApp."""
    return f"https://wa.me/{number or ''}?text={quote(text)}"
