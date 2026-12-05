"""Тексты для бизнеса на английском и арабском (страны залива).

CRM агентства остаётся на русском: причины лидов и метки боли хранятся по-русски. Здесь они переводятся
на язык владельца бизнеса — для черновиков сообщений и страницы личного разбора. Перевод по правилам:
причин немного, и каждая собирается в leadgen/qualify.py и leadgen/services.py по шаблону.
Что не узнали — пустая строка: тогда сообщение обходится без наблюдения, но не показывает русский текст.
"""

from __future__ import annotations

import re

# вид боли → (английский, арабский); русские метки — в leadgen/reviews.py
PAIN_LABELS: dict[str, tuple[str, str]] = {
    "unreachable": ("hard to reach by phone", "صعوبة الوصول إليكم بالهاتف"),
    "messenger": ("no replies on WhatsApp and social media", "عدم الرد على واتساب ووسائل التواصل"),
    "booking": ("hard to book an appointment", "صعوبة حجز موعد"),
    "waiting": ("long waiting times", "انتظار طويل"),
    "info": ("outdated business information", "معلومات غير محدّثة عن النشاط"),
}

_SITE_PROBLEMS: dict[str, tuple[str, str]] = {
    "сайт не открывается": ("the website doesn't open", "الموقع لا يفتح"),
    "нет HTTPS": ("no HTTPS", "لا يوجد HTTPS"),
    "нет мобильной версии": ("no mobile version", "لا توجد نسخة للجوال"),
}


def _idx(lang: str) -> int:
    return 1 if lang == "ar" else 0


def _num(text: str) -> str:
    return text.replace(",", ".")


def pain_label(kind: str, lang: str) -> str:
    pair = PAIN_LABELS.get(kind)
    return pair[_idx(lang)] if pair else ""


def _ru_pain_kinds() -> dict[str, str]:
    from leadgen.reviews import PAIN_KINDS

    return {label: kind for kind, (label, _) in PAIN_KINDS.items()}


def _pains(text: str, lang: str) -> str:
    """«не дозвониться (2), сложно записаться» → «hard to reach by phone (2), hard to book an appointment»."""
    kinds = _ru_pain_kinds()
    out = []
    for part in (p.strip() for p in re.split(r",\s+", text.strip())):  # «рейтинг 4,1» — не разделитель
        m = re.fullmatch(r"(.+?)(?:\s*\((\d+)\))?", part)
        if not m:
            continue
        label, n = m.group(1).strip(), m.group(2)
        if label in kinds:
            t = pain_label(kinds[label], lang)
            out.append(f"{t} ({n})" if n else t)
            continue
        neg = re.fullmatch(r"(\d+) негативн\w* отзыв\w* без ответа(?: владельца)?", label)
        if neg:
            k = neg.group(1)
            out.append(f"{k} {'تقييمات سلبية بدون رد' if lang == 'ar' else 'negative reviews without a reply'}")
            continue
        rating = re.fullmatch(r"[Рр]ейтинг (\d+[,.]\d)", label)
        if rating:
            out.append(f"{'التقييم' if lang == 'ar' else 'rating'} {_num(rating.group(1))}")
    return ("، " if lang == "ar" else ", ").join(out)


def pain_summary(pain: str, lang: str) -> str:
    """Сводка боли из CRM («не дозвониться (2), 3 негативных отзыва без ответа») на языке бизнеса."""
    return _pains(pain or "", lang)


def owner_reason(reason: str, lang: str, *, instagram_profile: bool = False) -> str:
    """Причина отбора — так, чтобы её можно было показать владельцу, на английском или арабском."""
    ar = lang == "ar"
    r = (reason or "").strip().rstrip(".")
    if instagram_profile or r.startswith("Фрилансер в Instagram"):
        return "وجدنا حسابكم على إنستغرام" if ar else "We found your Instagram profile"
    if r == "Нет сайта":
        return "ليس لديكم موقع إلكتروني خاص بعد" if ar else "You don't have your own website yet"
    if r == "Только карточка на агрегаторе":
        return ("لديكم صفحة على منصة تجميع فقط، بدون موقع خاص" if ar
                else "You only have a listing on an aggregator, no website of your own")
    if m := re.fullmatch(r"Вместо сайта (.+)", r):
        what = m.group(1)
        return f"تستخدمون {what} بدلاً من موقع إلكتروني" if ar else f"You use {what} instead of a website"
    if r.startswith("Плохой сайт:"):
        found = [p.strip() for p in r.split(":", 1)[1].split(",")]
        problems = []
        for p in found:
            if p in _SITE_PROBLEMS:
                problems.append(_SITE_PROBLEMS[p][_idx(lang)])
            elif m := re.fullmatch(r"© ?(\d{4})", p):
                problems.append(f"آخر تحديث © {m.group(1)}" if ar else f"last updated © {m.group(1)}")
        joined = "، ".join(problems) if ar else ", ".join(problems)
        if ar:
            return "في موقعكم مشاكل: " + joined if problems else "في موقعكم بعض المشاكل"
        return "Your website has issues: " + joined if problems else "Your website has some issues"
    if r.startswith("Платят за рекламу в 2ГИС"):
        promo = re.search(r"«(.+?)»", r)
        tail = f": «{promo.group(1)}»" if promo else ""
        return f"تعلنون على 2GIS{tail}" if ar else f"You advertise on 2GIS{tail}"
    if r.startswith("Нет Instagram в карточке"):
        return "لا يوجد حساب إنستغرام في صفحتكم على 2GIS" if ar else "There's no Instagram on your 2GIS listing"
    if r.startswith("Ведут Instagram, но нет TikTok"):
        return "لديكم إنستغرام لكن لا يوجد تيك توك أو يوتيوب" if ar else "You have Instagram but no TikTok or YouTube"
    if r.startswith("Нет видео-каналов"):
        return "لا يوجد تيك توك أو يوتيوب أو إنستغرام" if ar else "No TikTok, YouTube or Instagram"
    if r.startswith("Клиенты пишут:"):
        pains = _pains(r.split(":", 1)[1], lang)
        if pains:
            return f"يذكر العملاء في التقييمات: {pains}" if ar else f"Customers mention in reviews: {pains}"
        return ""
    if re.match(r"\d+ негативн|[Рр]ейтинг \d", r):  # работа с отзывами
        pains = _pains(r, lang)
        return (pains[:1].upper() + pains[1:]) if pains else ""
    if "2ГИС" in r and ("отзыв" in r or "рекламу" in r or "продают услуги" in r):  # парсер клиентов
        return "وجدنا شركتكم على 2GIS" if ar else "We found your company on 2GIS"
    return ""
