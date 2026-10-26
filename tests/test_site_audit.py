import pytest

from leadgen.config import AuditRules
from leadgen.site_audit import Audit, BadCert, Page, Unreachable, check_site
from tests.fakes import GOOD_HTML, fake_fetch

R = AuditRules()
YEAR = 2026
DEAD = ("сайт не открывается",)


def html(head="", body=""):
    return f"<html><head>{head}</head><body>{body}</body></html>"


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


def test_non_html_skips_content_checks():
    assert check("https://x.kz", {"https://x.kz": Page(200, "https://x.kz", "")}).verdict == "good"


def test_all_signals_order():
    a = check("http://x.kz", {"http://x.kz": Page(200, "http://x.kz", html(body="© 2015"))})
    assert a.signals == ("no_https", "no_mobile", "old_copyright")
    assert a.labels == ("нет HTTPS", "нет мобильной версии", "© 2015")
