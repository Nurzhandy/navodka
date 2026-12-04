"""Личный разбор для бизнеса: публичная страница по ссылке из первого сообщения агентства.

Всё, что пришло из 2ГИС, выводится только через html.escape — это чужой текст.
"""

from __future__ import annotations

import re
from datetime import datetime
from html import escape
from typing import Any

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


def is_bot(user_agent: str | None) -> bool:
    return not user_agent or bool(_BOTS.search(user_agent))


def _date(iso: str | None) -> str:
    try:
        d = datetime.fromisoformat((iso or "")[:10])
    except ValueError:
        return ""
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def _rating(x: Any) -> str:
    try:
        return f"{float(x):.1f}".replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def _reviews(n: Any) -> str:
    n = int(n or 0)
    word = "отзыв" if n % 10 == 1 and n % 100 != 11 else (
        "отзыва" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "отзывов")
    return f"{n} {word}"


def _safe_url(url: str | None) -> str | None:
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) else None


def render(lead: dict[str, Any], agency: str, market: dict[str, Any] | None, token: str) -> str:
    e = escape
    name = lead.get("name") or "Ваш бизнес"
    meta = ", ".join(p for p in (lead.get("category"), lead.get("address"), lead.get("city")) if p)
    quotes = (lead.get("pain_quotes") or [])[:3]
    rows = comparisons(lead, market or {})
    city = ("в городе " + lead["city"]) if lead.get("city") else ""
    where = " ".join(p for p in (lead.get("niche") or "", city) if p)
    interested = bool(lead.get("interest_at"))

    parts: list[str] = []
    parts.append(f"""
    <header class="r-head">
      <p class="r-from">Разбор подготовило агентство <b>{e(agency)}</b></p>
      <h1 class="r-title">{e(name)}</h1>
      <p class="r-meta">{e(meta)}</p>
    </header>
    <section class="r-card r-main">
      <span class="heat is-hot r-mark"><b>!</b></span>
      <div>
        <h2>Главное</h2>
        <p class="r-reason">{e(owner_reason(lead))}</p>
        {f'<p class="pain">В отзывах: {e(lead["pain"])}</p>' if lead.get("pain") else ""}
      </div>
    </section>""")

    if quotes:
        items = []
        for q in quotes:
            link = _safe_url(q.get("url"))
            info = ", ".join(p for p in (f"{q['rating']} из 5" if q.get("rating") else "", _date(q.get("date"))) if p)
            src = f' — <a href="{e(link)}" target="_blank" rel="noopener noreferrer">в 2ГИС</a>' if link else ""
            items.append(f'<blockquote class="quote">«{e(q.get("quote") or "")}»'
                         f'<span class="voice-meta">{e(info)}{src}</span></blockquote>')
        parts.append(f"""
    <section class="r-card">
      <h2>Что пишут ваши клиенты</h2>
      <p class="r-note">Это открытые отзывы в 2ГИС — их видит каждый, кто выбирает, куда пойти.</p>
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
                f'<li><b>{e(x["name"])}</b><span>{_rating(x.get("rating"))} ★ · {_reviews(x.get("reviews"))}'
                f'{" · свой сайт" if x.get("site") else ""}</span></li>'
                for x in market["leaders"] if x.get("name") != name
            )
            if li:
                leaders = f'<h3>Лидеры по отзывам</h3><ol class="r-leaders">{li}</ol>'
        parts.append(f"""
    <section class="r-card">
      <h2>Вы и другие места{(" — " + e(where)) if where else ""}</h2>
      <p class="r-note">Сравнили с {int((market or {}).get("places") or 0)} местами из той же выдачи 2ГИС.</p>
      <table class="r-compare">
        <thead><tr><th></th><th scope="col">У вас</th><th scope="col">У других</th></tr></thead>
        <tbody>{trs}</tbody>
      </table>
      {leaders}
    </section>""")

    done = ' hidden' if interested else ''
    thanks = '' if interested else ' hidden'
    parts.append(f"""
    <section class="r-card r-offer">
      <h2>Что можно сделать</h2>
      <p>{e(offer(lead.get("service") or "site"))}</p>
      <button class="btn btn-primary r-cta" type="button" id="r-interest"
        data-token="{e(token)}"{done}>Хочу обсудить</button>
      <p class="r-thanks" id="r-thanks"{thanks}>Спасибо! {e(agency)} свяжется с вами в ближайшее время.</p>
    </section>
    <footer class="r-foot">Данные — открытые карточка и отзывы 2ГИС. Сделано в Наводке.</footer>""")

    title = f"Разбор для «{name}»"
    desc = lead.get("pain") or owner_reason(lead)
    return f"""<!doctype html>
<html lang="ru">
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
  <link rel="stylesheet" href="/static/report.css">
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
