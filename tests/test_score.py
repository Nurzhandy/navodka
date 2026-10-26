import pytest

from leadgen.config import load_rules
from leadgen.qualify import Qualification
from leadgen.score import score
from tests.factories import lead

rules = load_rules("rules.yaml")
NONE = Qualification(True, "none", "Нет сайта")


def test_spec_example_is_90():
    lead_ = lead(reviews=120, rating=4.7, whatsapp="https://wa.me/77011234567", phones=["8 701 123 45 67"])
    assert score(lead_, Qualification(True, "linkpage", "x"), rules) == 90


@pytest.mark.parametrize("reviews,pts", [(0, 0), (1, 10), (9, 10), (10, 25), (49, 25), (50, 40), (199, 40), (200, 50)])
def test_review_thresholds(reviews, pts):
    assert score(lead(reviews=reviews), NONE, rules) == pts


@pytest.mark.parametrize("rating,pts", [(None, 0), (3.4, 0), (3.5, 5), (4.0, 10), (4.49, 10), (4.5, 15)])
def test_rating_thresholds(rating, pts):
    assert score(lead(rating=rating), NONE, rules) == pts


@pytest.mark.parametrize("site_type,pts", [
    ("linkpage", 20), ("social", 15), ("messenger", 15), ("aggregator", 0), ("none", 0),
])
def test_readiness_by_site_type(site_type, pts):
    assert score(lead(), Qualification(True, site_type, ""), rules) == pts


def test_readiness_none_with_socials_in_card_gives_10():
    assert score(lead(socials={"telegram": "https://t.me/x"}), NONE, rules) == 10
    assert score(lead(instagram="https://instagram.com/x"), NONE, rules) == 10


def test_contact_phone_only_gives_8():
    assert score(lead(phones=["+7 727 000 00 00"]), NONE, rules) == 8


def test_contact_whatsapp_gives_15():
    assert score(lead(whatsapp="https://wa.me/77011234567"), NONE, rules) == 15


def test_no_contacts_minimal():
    assert score(lead(), NONE, rules) == 0


def test_max_is_100():
    best = lead(reviews=500, rating=5.0, whatsapp="https://wa.me/77011234567")
    assert score(best, Qualification(True, "linkpage", ""), rules) == 100


def test_bad_site_readiness_is_max_of_signals():
    q = Qualification(True, "bad_site", "x", site="http://x.kz", signals=("no_https", "old_copyright"))
    assert score(lead(), q, rules) == 10


def test_bad_site_ignores_socials_in_card_bonus():
    q = Qualification(True, "bad_site", "x", site="http://x.kz", signals=("old_copyright",))
    assert score(lead(instagram="https://instagram.com/x"), q, rules) == 5


def test_bad_site_example_is_100():
    q = Qualification(True, "bad_site", "x", site="http://x.kz", signals=("no_mobile",))
    lead_ = lead(reviews=954, rating=4.8, whatsapp="https://wa.me/77011234567")
    assert score(lead_, q, rules) == 100
