import json
from pathlib import Path

import pytest

from leadgen.models import host_of, mobile_whatsapp, normalize


@pytest.mark.parametrize("raw,expected", [
    ("8 701 123 45 67", "https://wa.me/77011234567"),
    ("+7 (701) 123-45-67", "https://wa.me/77011234567"),
    ("87011234567", "https://wa.me/77011234567"),
    ("+77011234567", "https://wa.me/77011234567"),
    ("+7 727 123 45 67", None),
    ("8 7172 12 34 56", None),
    ("", None),
])
def test_mobile_whatsapp(raw, expected):
    assert mobile_whatsapp(raw) == expected


@pytest.mark.parametrize("url,expected", [
    ("https://www.Example.kz/path", "example.kz"),
    ("instagram.com/foo", "instagram.com"),
    ("https://M.INSTAGRAM.COM/bar/", "instagram.com"),
    ("http://", None),
    ("не указан", None),
    ("", None),
])
def test_host_of(url, expected):
    assert host_of(url) == expected


def test_normalize_fixture_all_items_parse():
    items = json.loads(Path("tests/fixtures/twogis_sample.json").read_text(encoding="utf-8"))
    leads = [normalize(i) for i in items]
    real = [lead for lead in leads if lead]
    assert real and all(lead.place_id and lead.name for lead in real)
    assert len(real) == len(items) - 1   # строка без placeId отброшена


def test_normalize_missing_place_id_returns_none():
    assert normalize({"name": "X"}) is None
    assert normalize({"placeId": "1"}) is None


def test_normalize_coerces_rating_and_reviews():
    lead = normalize({"placeId": "1", "name": "X", "rating": "4.7"})
    assert lead.rating == 4.7 and lead.reviews == 0
    assert normalize({"placeId": "1", "name": "X", "rating": None, "reviewCount": None}).rating is None
    assert normalize({"placeId": "1", "name": "X", "rating": "нет"}).rating is None


def test_normalize_merges_urls_and_detects_instagram_and_whatsapp():
    lead = normalize({"placeId": "1", "name": "X",
                      "website": "https://instagram.com/x",
                      "websites": ["https://instagram.com/x", "https://wa.me/77011234567", ""]})
    assert lead.urls == ["https://instagram.com/x", "https://wa.me/77011234567"]
    assert lead.instagram == "https://instagram.com/x"
    assert lead.whatsapp == "https://wa.me/77011234567"


def test_normalize_socials_and_category():
    lead = normalize({"placeId": "1", "name": "X", "categoryPrimary": None, "categories": ["Кафе"],
                      "socialProfiles": [{"type": "Instagram", "url": "https://instagram.com/y"},
                                         {"type": "whatsapp", "url": "https://wa.me/77770000000"}]})
    assert lead.category == "Кафе"
    assert lead.socials == {"instagram": "https://instagram.com/y", "whatsapp": "https://wa.me/77770000000"}
    assert lead.instagram == "https://instagram.com/y"
    assert lead.whatsapp == "https://wa.me/77770000000"


def test_normalize_generates_whatsapp_from_mobile_only():
    lead = normalize({"placeId": "1", "name": "X", "phones": ["+7 727 111 22 33", "8 701 123 45 67"]})
    assert lead.whatsapp == "https://wa.me/77011234567"
    assert lead.phones == ["+7 727 111 22 33", "8 701 123 45 67"]


def test_normalize_phone_field_used_when_phones_missing():
    lead = normalize({"placeId": "1", "name": "X", "phone": "8 701 123 45 67"})
    assert lead.phones == ["8 701 123 45 67"]


def test_normalize_string_shaped_lists():
    lead = normalize({"placeId": "1", "name": "X", "websites": "https://taplink.cc/x", "phones": "8 701 123 45 67",
                      "categories": "Кафе"})
    assert lead.urls == ["https://taplink.cc/x"]
    assert lead.phones == ["8 701 123 45 67"] and lead.whatsapp == "https://wa.me/77011234567"
    assert lead.category == "Кафе"


def test_normalize_odd_types_do_not_crash():
    lead = normalize({"placeId": 70000001030289213, "name": "X", "websites": 5, "phones": 7, "categories": 3,
                      "socialProfiles": 1})
    assert lead.place_id == "70000001030289213" and lead.urls == [] and lead.phones == []


def test_normalize_dict_shaped_social_profiles():
    lead = normalize({"placeId": "1", "name": "X", "socialProfiles": {"instagram": "https://instagram.com/y"}})
    assert lead.instagram == "https://instagram.com/y"
