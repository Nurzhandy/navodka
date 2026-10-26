"""Быстрая проверка существующего сайта: открывается ли, есть ли HTTPS, мобильная версия, свежий ли ©."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import partial

import requests

from leadgen.config import AuditRules

log = logging.getLogger(__name__)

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
# копирайт ищем только в видимом тексте: в скриптах/стилях лицензии библиотек и цвета вида #2019ff
_HIDDEN = re.compile(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]*>")
_MAX_BODY = 1_000_000
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}
# столько сайтов подряд «не открылось» — скорее пропал интернет, чем умерли все сайты
_NO_INTERNET_MIN = 5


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
    text = _TAG.sub(" ", _HIDDEN.sub(" ", html))
    years = [
        int(y)
        for m in _COPYRIGHT.finditer(text)
        for y in _YEAR.findall(text, m.end(), m.end() + 60)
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
    # решает, где сайт в итоге открылся: http://www → https://без www — HTTPS у сайта есть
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


def _get(url: str, timeout: float) -> requests.Response:
    for attempt in (1, 2):
        try:
            return requests.get(url, timeout=timeout, stream=True, allow_redirects=True, headers=_HEADERS)
        except requests.exceptions.SSLError as e:
            raise BadCert(str(e)) from None
        except requests.exceptions.Timeout as e:
            if attempt == 2:
                raise Unreachable(str(e)) from None
        except requests.exceptions.RequestException as e:
            raise Unreachable(str(e)) from None
    raise AssertionError("unreachable")


def _decode(body: bytes, resp: requests.Response, ctype: str) -> str:
    # без charset в заголовке requests подставляет ISO-8859-1 — для КЗ-сайтов это почти всегда неправда
    encoding = (resp.encoding if "charset=" in ctype else None) or "utf-8"
    try:
        return body.decode(encoding, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def http_fetch(url: str, timeout: float) -> Page:
    resp = _get(url, timeout)
    try:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "html" not in ctype:
            return Page(resp.status_code, resp.url, "")
        body = b""
        for chunk in resp.iter_content(chunk_size=65536):
            body += chunk
            if len(body) >= _MAX_BODY:
                break
        return Page(resp.status_code, resp.url, _decode(body[:_MAX_BODY], resp, ctype))
    except requests.exceptions.RequestException as e:
        raise Unreachable(str(e)) from None
    finally:
        resp.close()


@dataclass
class AuditRun:
    results: dict[str, Audit] = field(default_factory=dict)
    interrupted: bool = False


def audit_sites(urls: list[str], rules: AuditRules, year: int, fetch: Fetch | None = None) -> AuditRun:
    fetch = fetch or partial(http_fetch, timeout=rules.timeout)
    run = AuditRun()
    pool = ThreadPoolExecutor(max_workers=rules.workers)
    try:
        futures = {pool.submit(check_site, u, fetch, year, rules): u for u in dict.fromkeys(urls)}
        for future in as_completed(futures):
            url = futures[future]
            try:
                run.results[url] = future.result()
            except Exception as e:  # один странный сайт не должен валить прогон
                log.warning("Не удалось проверить %s: %s", url, e)
                run.results[url] = Audit(url, "unknown")
    except KeyboardInterrupt:
        run.interrupted = True
    finally:
        pool.shutdown(wait=not run.interrupted, cancel_futures=True)

    results = run.results.values()
    if len(run.results) >= _NO_INTERNET_MIN and all(a.signals == ("dead",) for a in results):
        log.warning("Все сайты не открылись — похоже, нет доступа в интернет; сайты не проверены")
        run.results = {u: Audit(u, "unknown") for u in run.results}
    return run
