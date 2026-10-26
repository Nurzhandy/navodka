import pytest
import requests

from leadgen import site_audit
from leadgen.config import AuditRules
from leadgen.site_audit import Audit, BadCert, Page, Unreachable, audit_sites, check_site, http_fetch
from tests.fakes import GOOD_HTML, fake_fetch

R = AuditRules()
YEAR = 2026
DEAD = ("сайт не открывается",)


TEXT = "<p>" + "Стоматологическая клиника в Алматы: лечение, имплантация, отбеливание. " * 4 + "</p>"


def html(head="", body=""):
    return f"<html><head>{head}</head><body>{TEXT}{body}</body></html>"


VIEWPORT = '<meta name="viewport" content="width=device-width">'


def check(url, pages):
    return check_site(url, fake_fetch(pages), YEAR, R)


def test_good_site():
    a = check("http://rstom.kz/", {"https://rstom.kz/": Page(200, "https://rstom.kz/", GOOD_HTML)})
    assert a == Audit("http://rstom.kz/", "good")


@pytest.mark.parametrize("exc", [Unreachable("dns"), Unreachable("timeout")])
def test_dead_when_both_schemes_unreachable(exc):
    a = check("x.kz", {"https://x.kz": exc, "http://x.kz": exc})
    assert (a.verdict, a.signals, a.labels) == ("bad", ("dead",), DEAD)


def test_dead_when_bad_cert_and_http_unreachable():
    a = check("https://x.kz", {"https://x.kz": BadCert("cert"), "http://x.kz": Unreachable("x")})
    assert a.signals == ("dead",)


@pytest.mark.parametrize("status", [404, 410, 500, 502])
def test_dead_status(status):
    a = check("https://x.kz", {"https://x.kz": Page(status, "https://x.kz", GOOD_HTML)})
    assert (a.verdict, a.signals, a.labels) == ("bad", ("dead",), DEAD)


@pytest.mark.parametrize("status", [401, 403, 429, 503, 400])
def test_unknown_status(status):
    a = check("https://x.kz", {"https://x.kz": Page(status, "https://x.kz", GOOD_HTML)})
    assert (a.verdict, a.signals) == ("unknown", ())


def test_bad_cert_falls_back_to_http():
    a = check("https://x.kz", {"https://x.kz": BadCert("cert"), "http://x.kz": Page(200, "http://x.kz", GOOD_HTML)})
    assert (a.verdict, a.signals, a.labels) == ("bad", ("no_https",), ("нет HTTPS",))


def test_https_unreachable_http_works():
    a = check("x.kz", {"http://x.kz": Page(200, "http://x.kz", GOOD_HTML)})
    assert a.signals == ("no_https",)


def test_http_redirecting_to_https_has_https():
    # https://www.x.kz без сертификата, но http://www.x.kz уводит на https://x.kz — HTTPS у сайта есть
    a = check("http://www.x.kz", {"https://www.x.kz": BadCert("cert"),
                                  "http://www.x.kz": Page(200, "https://x.kz/", GOOD_HTML)})
    assert a.verdict == "good"


def test_https_redirects_to_http():
    a = check("https://x.kz", {"https://x.kz": Page(200, "http://x.kz/", GOOD_HTML)})
    assert a.signals == ("no_https",)


def test_path_kept_when_switching_scheme():
    a = check("http://site.kz/ru/", {"https://site.kz/ru/": Page(200, "https://site.kz/ru/", GOOD_HTML)})
    assert a.verdict == "good"


def test_no_viewport():
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(body="© 2025"))})
    assert (a.signals, a.labels) == (("no_mobile",), ("нет мобильной версии",))


@pytest.mark.parametrize("meta", [
    '<meta content="width=device-width" name="viewport">',
    "<META NAME='viewport' content='width=device-width'>",
    '<meta name=viewport content="width=device-width">',
])
def test_viewport_variants_count_as_mobile(meta):
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(meta, "© 2025"))})
    assert a.signals == ()


def test_viewport_word_outside_meta_tag_is_not_mobile():
    page = html('<meta charset="utf-8"><title>name="viewport"</title>')
    assert check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", page)}).signals == ("no_mobile",)


@pytest.mark.parametrize("footer,label", [
    ("© 2017 Клиника", "© 2017"), ("© 2023", "© 2023"), ("©2019", "© 2019"), ("Copyright © 2019 All rights", "© 2019"),
    ("&copy; 2015-2018", "© 2018"), ("&#169; 2020", "© 2020"),
])
def test_old_copyright(footer, label):
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(VIEWPORT, footer))})
    assert (a.signals, a.labels) == (("old_copyright",), (label,))


@pytest.mark.parametrize("footer", ["© 2009–2026", "© 2024", "© 2030", "Основано в 2010", ""])
def test_fresh_or_missing_copyright_no_signal(footer):
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(VIEWPORT, footer))})
    assert a.signals == ()


def test_copyright_in_scripts_styles_and_attributes_ignored():
    head = VIEWPORT + "<style>.copyright{color:#2019ff}</style><script>/* Copyright 2013 Twitter */</script>"
    body = '<!-- © 2012 шаблон --><div class="copyright 2016"></div><p>Клиника</p>'
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(head, body))})
    assert a.signals == ()


def test_copyright_split_by_tags():
    page = html(VIEWPORT, "<p>©<strong> 2017</strong></p>")
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", page)})
    assert a.labels == ("© 2017",)


def test_non_html_skips_content_checks():
    assert check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", "")}).verdict == "good"


def test_all_signals_order():
    a = check("http://x.kz", {"http://x.kz": Page(200, "http://x.kz", html(body="© 2015"))})
    assert a.signals == ("no_https", "no_mobile", "old_copyright")
    assert a.labels == ("нет HTTPS", "нет мобильной версии", "© 2015")


class _Resp:
    def __init__(self, body=b"", status=200, url="https://x.kz/", ctype="text/html; charset=utf-8", encoding="utf-8"):
        self.status_code, self.url, self.encoding = status, url, encoding
        self.headers = {"Content-Type": ctype}
        self.body = body
        self.closed = False

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]

    def close(self):
        self.closed = True


def fake_get(monkeypatch, *outcomes):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        out = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(site_audit.requests, "get", get)
    return calls


def test_http_fetch_maps_ssl_error(monkeypatch):
    fake_get(monkeypatch, requests.exceptions.SSLError("bad cert"))
    with pytest.raises(BadCert):
        http_fetch("https://x.kz", 10)


def test_http_fetch_retries_timeout_once(monkeypatch):
    calls = fake_get(monkeypatch, requests.exceptions.ReadTimeout("slow"))
    with pytest.raises(Unreachable):
        http_fetch("https://x.kz", 10)
    assert len(calls) == 2


def test_http_fetch_timeout_then_success(monkeypatch):
    fake_get(monkeypatch, requests.exceptions.ConnectTimeout("slow"), _Resp(b"<html>ok</html>"))
    assert http_fetch("https://x.kz", 10).html == "<html>ok</html>"


def test_http_fetch_connection_error(monkeypatch):
    calls = fake_get(monkeypatch, requests.exceptions.ConnectionError("dns"))
    with pytest.raises(Unreachable):
        http_fetch("https://x.kz", 10)
    assert len(calls) == 1


def test_http_fetch_page(monkeypatch):
    resp = _Resp("<html>© 2017</html>".encode(), status=200, url="https://www.x.kz/")
    calls = fake_get(monkeypatch, resp)
    assert http_fetch("https://x.kz", 7) == Page(200, "https://www.x.kz/", "<html>© 2017</html>")
    kwargs = calls[0][1]
    assert kwargs["timeout"] == 7 and kwargs["stream"] is True and "Mozilla" in kwargs["headers"]["User-Agent"]
    assert resp.closed


def test_http_fetch_non_html_is_empty(monkeypatch):
    fake_get(monkeypatch, _Resp(b"%PDF-1.4", ctype="application/pdf"))
    assert http_fetch("https://x.kz", 10).html == ""


def test_http_fetch_reads_at_most_1mb(monkeypatch):
    fake_get(monkeypatch, _Resp(b"a" * 3_000_000))
    assert len(http_fetch("https://x.kz", 10).html) <= 1_100_000


def test_http_fetch_without_declared_charset_reads_utf8(monkeypatch):
    fake_get(monkeypatch, _Resp("<html>© 2017</html>".encode(), ctype="text/html", encoding=None))
    assert "© 2017" in http_fetch("https://x.kz", 10).html


def test_audit_sites_checks_each_url_once():
    calls = []

    def fetch(u):
        calls.append(u)
        return Page(200, u, GOOD_HTML)

    run_ = audit_sites(["a.kz", "b.kz", "a.kz"], AuditRules(workers=4), YEAR, fetch)
    assert set(run_.results) == {"a.kz", "b.kz"} and sorted(calls) == ["https://a.kz", "https://b.kz"]
    assert run_.interrupted is False


def test_audit_sites_exception_is_unknown():
    def fetch(u):
        raise ValueError("странно")

    assert audit_sites(["a.kz"], R, YEAR, fetch).results["a.kz"] == Audit("a.kz", "unknown")


def test_all_dead_means_no_internet():
    urls = [f"s{i}.kz" for i in range(5)]
    results = audit_sites(urls, R, YEAR, fake_fetch({})).results
    assert {a.verdict for a in results.values()} == {"unknown"}


def test_few_dead_are_still_dead():
    urls = [f"s{i}.kz" for i in range(4)]
    results = audit_sites(urls, R, YEAR, fake_fetch({})).results
    assert {a.signals for a in results.values()} == {("dead",)}


def test_interrupt_returns_partial():
    def fetch(u):
        if u == "https://b.kz":
            raise KeyboardInterrupt
        return Page(200, u, GOOD_HTML)

    run_ = audit_sites(["a.kz", "b.kz", "c.kz"], AuditRules(workers=1), YEAR, fetch)
    assert run_.interrupted is True
    assert run_.results["a.kz"].verdict == "good" and "b.kz" not in run_.results


# --- находки финального ревью ---

@pytest.mark.parametrize("footer", [
    "© 2015–<script>document.write(new Date().getFullYear())</script>",
    '© 2014-<span id="year"></span> Клиника',
])
def test_copyright_year_drawn_by_js_is_not_old(footer):
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(VIEWPORT, footer))})
    assert a.signals == ()


def test_phone_digits_near_copyright_are_not_a_year():
    footer = "© ТОО Клиника. Тел: +7 727 2015 333"
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", html(VIEWPORT, footer))})
    assert a.signals == ()


@pytest.mark.parametrize("page", [
    '<html><head><meta http-equiv="refresh" content="0;url=/ru/"></head><body></body></html>',
    "<html><head><script>location.href='/ru/'</script></head><body>Загрузка…</body></html>",
])
def test_stub_page_without_viewport_is_unknown(page):
    a = check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", page)})
    assert (a.verdict, a.signals) == ("unknown", ())


def test_stub_page_over_http_still_no_https():
    page = '<html><head><meta http-equiv="refresh" content="0;url=/ru/"></head></html>'
    a = check("x.kz", {"http://x.kz": Page(200, "http://x.kz", page)})
    assert a.signals == ("no_https",)


def test_spa_shell_with_viewport_is_good():
    page = f'<html><head>{VIEWPORT}</head><body><div id="root"></div></body></html>'
    assert check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", page)}).verdict == "good"


def test_deep_path_404_rechecks_root():
    a = check("https://a.kz/ru/old", {"https://a.kz/ru/old": Page(404, "https://a.kz/ru/old", ""),
                                      "https://a.kz/": Page(200, "https://a.kz/", GOOD_HTML)})
    assert a.verdict == "good"


def test_deep_path_404_and_dead_root_is_dead():
    a = check("https://a.kz/ru/old", {"https://a.kz/ru/old": Page(404, "https://a.kz/ru/old", ""),
                                      "https://a.kz/": Page(404, "https://a.kz/", "")})
    assert a.signals == ("dead",)


def test_https_5xx_falls_back_to_http():
    a = check("https://x.kz", {"https://x.kz": Page(502, "https://x.kz", ""),
                               "http://x.kz": Page(200, "http://x.kz", GOOD_HTML)})
    assert (a.verdict, a.signals) == ("bad", ("no_https",))


@pytest.mark.parametrize("exc", [requests.exceptions.TooManyRedirects("loop"),
                                 requests.exceptions.InvalidURL("bad port")])
def test_redirect_loop_or_bad_url_is_not_dead(monkeypatch, exc):
    fake_get(monkeypatch, exc)
    a = audit_sites(["https://x.kz"], R, YEAR).results["https://x.kz"]
    assert a.verdict == "unknown"
