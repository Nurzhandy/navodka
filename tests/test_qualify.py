from collections import Counter

import pytest

from leadgen.config import load_rules
from leadgen.qualify import Qualification, apply_audit, branch_counts, classify_url, qualify, real_urls
from leadgen.site_audit import Audit
from tests.factories import lead

rules = load_rules("rules.yaml")


@pytest.mark.parametrize("url,expected", [
    ("https://instagram.com/foo", ("social", "Instagram")),
    ("Instagram.com/foo", ("social", "Instagram")),
    ("https://M.INSTAGRAM.COM/bar/", ("social", "Instagram")),
    ("www.taplink.cc/x", ("linkpage", "Taplink")),
    ("https://wa.me/77011234567", ("messenger", "WhatsApp")),
    ("https://2gis.kz/almaty/firm/1", ("aggregator", "2ГИС")),
    ("https://stom-dent.kz", ("real", "stom-dent.kz")),
    ("https://notinstagram.com/x", ("real", "notinstagram.com")),
    ("http://", None),
    ("не указан", None),
])
def test_classify_url(url, expected):
    assert classify_url(url, rules) == expected


def test_no_urls_is_lead():
    assert qualify(lead(), Counter(), rules) == Qualification(True, "none", "Нет сайта")


def test_broken_url_only_is_lead_none():
    assert qualify(lead(urls=["не указан"]), Counter(), rules) == Qualification(True, "none", "Нет сайта")


def test_taplink_is_lead():
    q = qualify(lead(urls=["https://taplink.cc/x"]), Counter(), rules)
    assert q == Qualification(True, "linkpage", "Вместо сайта Taplink")


def test_real_site_among_socials_not_lead():
    q = qualify(lead(urls=["https://instagram.com/x", "https://dent.kz"]), Counter(), rules)
    assert (q.is_lead, q.site_type, q.reason) == (False, "real", "Сайт есть")


def test_linkpage_beats_social():
    q = qualify(lead(urls=["https://instagram.com/x", "https://linktr.ee/x"]), Counter(), rules)
    assert q == Qualification(True, "linkpage", "Вместо сайта Linktree")


def test_messenger_reason():
    q = qualify(lead(urls=["https://t.me/x"]), Counter(), rules)
    assert q == Qualification(True, "messenger", "Вместо сайта Telegram")


def test_aggregator_only():
    q = qualify(lead(urls=["https://kaspi.kz/shop/x"]), Counter(), rules)
    assert q == Qualification(True, "aggregator", "Только карточка на агрегаторе")


def test_chain_over_max_branches_not_lead():
    q = qualify(lead(org_id="o"), Counter({"o": rules.max_branches + 1}), rules)
    assert (q.is_lead, q.site_type, q.reason) == (False, "chain", "Сеть")


def test_exactly_max_branches_still_lead():
    assert qualify(lead(org_id="o"), Counter({"o": rules.max_branches}), rules).is_lead


def test_branch_counts_ignores_none_org():
    counts = branch_counts([lead(org_id="a"), lead(org_id="a"), lead(org_id=None)])
    assert counts == Counter({"a": 2})


def test_2gis_biz_minisite_is_lead():
    q = qualify(lead(urls=["http://dentalstudia02.2gis.biz/", "http://zapis.kz/dental-clinic"]), Counter(), rules)
    assert q == Qualification(True, "linkpage", "Вместо сайта визитка 2ГИС")


def test_chain_by_branch_count_from_card():
    assert not qualify(lead(org_id="o", branches=11), Counter({"o": 1}), rules).is_lead
    assert qualify(lead(org_id="o", branches=4), Counter({"o": 1}), rules).is_lead


def test_real_almaty_sample():
    import json
    from pathlib import Path

    from leadgen.models import normalize

    items = json.loads(Path("tests/fixtures/twogis_real_almaty.json").read_text(encoding="utf-8"))
    leads = [normalize(i) for i in items]
    counts = branch_counts(leads)
    picked = {x.place_id: qualify(x, counts, rules).reason for x in leads if qualify(x, counts, rules).is_lead}
    assert picked == {
        "70000001095046199": "Нет сайта",
        "70000001045918424": "Вместо сайта визитка 2ГИС",
        "70000001091414928": "Вместо сайта визитка 2ГИС",
        "70000001063390473": "Нет сайта",
        "70000001065539662": "Нет сайта",
        "70000001044298186": "Нет сайта",
    }


REAL = Qualification(False, "real", "Сайт есть")
BAD = Audit("http://x.kz", "bad", ("no_mobile", "old_copyright"), ("нет мобильной версии", "© 2017"))


def test_real_urls_skip_socials():
    assert real_urls(lead(urls=["http://drbabur.kz", "http://www.tiktok.com/@dr.babur"]), rules) == ["http://drbabur.kz"]


def test_bad_site_becomes_lead():
    q = apply_audit(REAL, lead(urls=["http://x.kz"]), {"http://x.kz": BAD}, rules)
    assert q == Qualification(True, "bad_site", "Плохой сайт: нет мобильной версии, © 2017",
                              site="http://x.kz", signals=("no_mobile", "old_copyright"))


def test_one_good_site_is_not_lead():
    audits = {"http://x.kz": BAD, "http://y.kz": Audit("http://y.kz", "good")}
    assert apply_audit(REAL, lead(urls=["http://x.kz", "http://y.kz"]), audits, rules) == REAL


def test_unknown_is_unchecked():
    audits = {"http://x.kz": BAD, "http://y.kz": Audit("http://y.kz", "unknown")}
    q = apply_audit(REAL, lead(urls=["http://x.kz", "http://y.kz"]), audits, rules)
    assert q == Qualification(False, "unchecked", "Сайт не проверен")


def test_missing_audit_is_unchecked():
    assert apply_audit(REAL, lead(urls=["http://x.kz"]), {}, rules).site_type == "unchecked"


def test_non_real_untouched():
    q = Qualification(True, "social", "Вместо сайта Instagram")
    assert apply_audit(q, lead(urls=["https://instagram.com/x"]), {}, rules) is q
