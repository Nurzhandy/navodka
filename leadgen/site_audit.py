"""Быстрая проверка существующего сайта: открывается ли, есть ли HTTPS, мобильная версия, свежий ли ©."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from leadgen.config import AuditRules

_LABELS = {
    "dead": "сайт не открывается",
    "no_https": "нет HTTPS",
    "no_mobile": "нет мобильной версии",
}
_BLOCKED = {401, 403, 429, 503}  # обычно защита от ботов — о сайте ничего не знаем
_GONE = {404, 410}
_VIEWPORT = re.compile(r"<meta\b[^>]*\bname\s*=\s*[\"']?viewport\b", re.IGNORECASE)
_COPYRIGHT = re.compile(r"©|&copy;|&#169;|copyright", re.IGNORECASE)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


@dataclass
class Page:
    status: int
    final_url: str
    html: str  # "" — ответ не HTML


class Unreachable(Exception):
    """DNS, соединение, таймаут."""


class BadCert(Exception):
    """Сертификат HTTPS не прошёл проверку."""


Fetch = Callable[[str], Page]


@dataclass
class Audit:
    url: str
    verdict: str  # good | bad | unknown
    signals: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()


def _with_scheme(url: str, scheme: str) -> str:
    rest = url.split("://", 1)[1] if "://" in url else url
    return f"{scheme}://{rest}"


def _dead(url: str) -> Audit:
    return Audit(url, "bad", ("dead",), (_LABELS["dead"],))


def _copyright_year(html: str, year: int) -> int | None:
    years = [
        int(y)
        for m in _COPYRIGHT.finditer(html)
        for y in _YEAR.findall(html, m.end(), m.end() + 60)
        if 1990 <= int(y) <= year
    ]
    return max(years, default=None)


def check_site(url: str, fetch: Fetch, year: int, rules: AuditRules) -> Audit:
    signals: list[str] = []
    labels: list[str] = []

    def flag(signal: str, label: str | None = None) -> None:
        signals.append(signal)
        labels.append(label or _LABELS[signal])

    try:
        page = fetch(_with_scheme(url, "https"))
    except (BadCert, Unreachable):
        try:
            page = fetch(_with_scheme(url, "http"))
        except (BadCert, Unreachable):
            return _dead(url)
        flag("no_https")
    else:
        if page.final_url.lower().startswith("http://"):
            flag("no_https")

    if page.status in _GONE or (page.status >= 500 and page.status not in _BLOCKED):
        return _dead(url)
    if page.status >= 400:
        return Audit(url, "unknown")

    if page.html:
        if not _VIEWPORT.search(page.html):
            flag("no_mobile")
        latest = _copyright_year(page.html, year)
        if latest is not None and latest <= year - rules.old_copyright_years:
            flag("old_copyright", f"© {latest}")

    return Audit(url, "bad" if signals else "good", tuple(signals), tuple(labels))
