"""Личный разбор для бизнеса: публичная страница по ссылке из первого сообщения агентства.

Всё, что пришло из 2ГИС, выводится только через html.escape — это чужой текст.
"""

from __future__ import annotations

import re
from datetime import datetime
from html import escape
from typing import Any

from leadgen import i18n
from leadgen.outreach import owner_reason
from leadgen.pitch import comparisons, offer

# превью ссылок в мессенджерах — не человек: такие заходы не считаем просмотром
_BOTS = re.compile(
    r"whatsapp|facebookexternalhit|facebot|telegrambot|twitterbot|slackbot|discordbot|vkshare|skypeuripreview|"
    r"linkedinbot|googlebot|bingbot|yandex|bot\b|crawler|spider|preview|curl|wget|python-requests|httpx",
    re.I,
)

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря")


# подписи страницы: русский — как было, английский и арабский — для бизнесов в заливе
T: dict[str, dict[str, str]] = {
    "ru": {
        "from": "Разбор подготовило агентство", "business": "Ваш бизнес", "main": "Главное", "pain": "В отзывах:",
        "voices": "Что пишут ваши клиенты",
        "voices_note": "Это открытые отзывы в 2ГИС — их видит каждый, кто выбирает, куда пойти.",
        "of5": "из 5", "in2gis": "в 2ГИС", "vs": "Вы и другие места",
        "vs_note": "Сравнили с {n} местами из той же выдачи 2ГИС.", "you": "У вас", "others": "У других",
        "leaders": "Лидеры по отзывам", "own_site": "свой сайт", "todo": "Что можно сделать",
        "cta": "Хочу обсудить", "thanks": "Спасибо! {agency} свяжется с вами в ближайшее время.",
        "foot": "Данные — открытые карточка и отзывы 2ГИС. Сделано в Наводке.", "title": "Разбор для «{name}»",
        "retry": "Не получилось — попробуйте ещё раз",
    },
    "en": {
        "from": "Review prepared by", "business": "Your business", "main": "Key finding", "pain": "In reviews:",
        "voices": "What your customers say",
        "voices_note": "These are public 2GIS reviews — everyone choosing where to go can see them.",
        "of5": "of 5", "in2gis": "on 2GIS", "vs": "You and other places",
        "vs_note": "Compared with {n} places from the same 2GIS search.", "you": "You", "others": "Others",
        "leaders": "Top places by reviews", "own_site": "own website", "todo": "What can be done",
        "cta": "I'd like to discuss", "thanks": "Thank you! {agency} will contact you shortly.",
        "foot": "Data: public 2GIS listing and reviews.", "title": "Review for “{name}”",
        "retry": "Something went wrong — please try again",
    },
    "ar": {
        "from": "أعدّ هذا التحليل", "business": "نشاطكم التجاري", "main": "الأهم", "pain": "في التقييمات:",
        "voices": "ماذا يكتب عملاؤكم",
        "voices_note": "هذه تقييمات عامة على 2GIS — يراها كل من يختار إلى أين يذهب.",
        "of5": "من 5", "in2gis": "على 2GIS", "vs": "أنتم والأماكن الأخرى",
        "vs_note": "قارنّاكم مع {n} مكاناً من نفس نتائج البحث على 2GIS.", "you": "لديكم", "others": "لدى الآخرين",
        "leaders": "الأعلى تقييماً", "own_site": "موقع خاص", "todo": "ما الذي يمكن فعله",
        "cta": "أرغب في المناقشة", "thanks": "شكراً! سيتواصل معكم {agency} قريباً.",
        "foot": "البيانات: صفحة وتقييمات 2GIS العامة.", "title": "تحليل لـ «{name}»",
        "retry": "حدث خطأ — حاولوا مرة أخرى",
    },
}

MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")
MONTHS_AR = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
             "ديسمبر")


def is_bot(user_agent: str | None) -> bool:
    return not user_agent or bool(_BOTS.search(user_agent))


def _date(iso: str | None, lang: str = "ru") -> str:
    try:
        d = datetime.fromisoformat((iso or "")[:10])
    except ValueError:
        return ""
    months = {"en": MONTHS_EN, "ar": MONTHS_AR}.get(lang, MONTHS)
    return f"{d.day} {months[d.month - 1]} {d.year}"


def _rating(x: Any, lang: str = "ru") -> str:
    try:
        text = f"{float(x):.1f}"
    except (TypeError, ValueError):
        return "—"
    return text.replace(".", ",") if lang == "ru" else text


def _reviews(n: Any, lang: str = "ru") -> str:
    n = int(n or 0)
    if lang == "en":
        return f"{n} review" + ("" if n == 1 else "s")
    if lang == "ar":
        return f"{n} تقييم"
    word = "отзыв" if n % 10 == 1 and n % 100 != 11 else (
        "отзыва" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "отзывов")
    return f"{n} {word}"


def _safe_url(url: str | None) -> str | None:
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) else None


_ARABIC_FONT = """
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+Arabic:wght@400;500;600&display=swap">
  <style>[dir="rtl"] body, [dir="rtl"] h1, [dir="rtl"] h2, [dir="rtl"] h3, [dir="rtl"] .btn {
    font-family: "Noto Sans Arabic", "Golos Text", system-ui, sans-serif; }</style>"""


def render(lead: dict[str, Any], agency: str, market: dict[str, Any] | None, token: str, lang: str = "ru") -> str:
    e = escape
    t = T.get(lang, T["ru"])
    name = lead.get("name") or t["business"]
    meta = ", ".join(p for p in (lead.get("category"), lead.get("address"), lead.get("city")) if p)
    quotes = (lead.get("pain_quotes") or [])[:3]
    rows = comparisons(lead, market or {}, lang)
    if lang == "ru":
        city = ("в городе " + lead["city"]) if lead.get("city") else ""
        where = " ".join(p for p in (lead.get("niche") or "", city) if p)
        pain = lead.get("pain") or ""
    else:  # ниша поиска — русское слово агентства, бизнесу показываем только город
        where = lead.get("city") or ""
        pain = i18n.pain_summary(lead.get("pain") or "", lang)
    reason = owner_reason(lead, lang)
    interested = bool(lead.get("interest_at"))

    parts: list[str] = []
    parts.append(f"""
    <header class="r-head">
      <p class="r-from">{e(t["from"])} <b>{e(agency)}</b></p>
      <h1 class="r-title">{e(name)}</h1>
      <p class="r-meta">{e(meta)}</p>
    </header>
    <section class="r-card r-main">
      <span class="heat is-hot r-mark"><b>!</b></span>
      <div>
        <h2>{e(t["main"])}</h2>
        {f'<p class="r-reason">{e(reason)}</p>' if reason else ""}
        {f'<p class="pain">{e(t["pain"])} {e(pain)}</p>' if pain else ""}
      </div>
    </section>""")

    if quotes:
        items = []
        for q in quotes:
            link = _safe_url(q.get("url"))
            info = ", ".join(p for p in (f"{q['rating']} {t['of5']}" if q.get("rating") else "",
                                         _date(q.get("date"), lang)) if p)
            src = (f' — <a href="{e(link)}" target="_blank" rel="noopener noreferrer">{e(t["in2gis"])}</a>'
                   if link else "")
            items.append(f'<blockquote class="quote">«{e(q.get("quote") or "")}»'
                         f'<span class="voice-meta">{e(info)}{src}</span></blockquote>')
        parts.append(f"""
    <section class="r-card">
      <h2>{e(t["voices"])}</h2>
      <p class="r-note">{e(t["voices_note"])}</p>
      <div class="voices-list">{"".join(items)}</div>
    </section>""")

    if rows:
        trs = "".join(
            f'<tr><th scope="row">{e(r["label"])}</th>'
            f'<td class="{"r-bad" if r["bad"] == "true" else "r-ok"}">{e(r["you"])}</td><td>{e(r["market"])}</td></tr>'
            for r in rows
        )
        leaders = ""
        if market and market.get("leaders"):
            li = "".join(
                f'<li><b>{e(x["name"])}</b><span>{_rating(x.get("rating"), lang)} ★ · '
                f'{_reviews(x.get("reviews"), lang)}{(" · " + e(t["own_site"])) if x.get("site") else ""}</span></li>'
                for x in market["leaders"] if x.get("name") != name
            )
            if li:
                leaders = f'<h3>{e(t["leaders"])}</h3><ol class="r-leaders">{li}</ol>'
        parts.append(f"""
    <section class="r-card">
      <h2>{e(t["vs"])}{(" — " + e(where)) if where else ""}</h2>
      <p class="r-note">{e(t["vs_note"].format(n=int((market or {}).get("places") or 0)))}</p>
      <table class="r-compare">
        <thead><tr><th></th><th scope="col">{e(t["you"])}</th><th scope="col">{e(t["others"])}</th></tr></thead>
        <tbody>{trs}</tbody>
      </table>
      {leaders}
    </section>""")

    done = ' hidden' if interested else ''
    thanks = '' if interested else ' hidden'
    parts.append(f"""
    <section class="r-card r-offer">
      <h2>{e(t["todo"])}</h2>
      <p>{e(offer(lead.get("service") or "site", lang))}</p>
      <button class="btn btn-primary r-cta" type="button" id="r-interest"
        data-token="{e(token)}" data-retry="{e(t["retry"])}"{done}>{e(t["cta"])}</button>
      <p class="r-thanks" id="r-thanks"{thanks}>{e(t["thanks"].format(agency=agency))}</p>
    </section>
    <footer class="r-foot">{e(t["foot"])}</footer>""")

    title = t["title"].format(name=name)
    desc = pain or reason
    direction = ' dir="rtl"' if lang == "ar" else ""
    return f"""<!doctype html>
<html lang="{lang}"{direction}>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>{e(title)}</title>
  <meta property="og:title" content="{e(title)}">
  <meta property="og:description" content="{e(desc)}">
  <link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600&family=Unbounded:wght@500;700&display=swap">
  <link rel="stylesheet" href="/static/app.css">
  <link rel="stylesheet" href="/static/report.css">{_ARABIC_FONT if lang == "ar" else ""}
  <script type="module" src="/static/report.js"></script>
</head>
<body class="r-body">
  <main class="r-page">{"".join(parts)}
  </main>
</body>
</html>"""


def not_found() -> str:
    return """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Разбор не найден</title><link rel="stylesheet" href="/static/app.css">
<link rel="stylesheet" href="/static/report.css">
</head><body class="r-body"><main class="r-page"><section class="r-card"><h2>Разбор не найден</h2>
<p>Ссылка устарела или набрана с ошибкой.</p></section></main></body></html>"""
