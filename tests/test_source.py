import pytest

from leadgen.sources.twogis_apify import SourceError, fetch_places
from tests.fakes import OK_RUN, FakeClient


def test_fetch_places_builds_run_input_and_returns_items():
    c = FakeClient(OK_RUN, [{"placeId": "1"}])
    assert fetch_places(c, "a/b", "Алматы", "кафе", 50) == [{"placeId": "1"}]
    assert c.actor_id == "a/b"
    assert c.run_input == {"searchQueries": ["кафе"], "city": "Алматы", "maxItems": 50, "locale": "ru_RU"}


def test_failed_run_raises():
    c = FakeClient({"status": "FAILED", "defaultDatasetId": "d"}, [])
    with pytest.raises(SourceError, match="FAILED"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_none_run_raises():
    c = FakeClient(None, [])
    with pytest.raises(SourceError):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_city_not_found_raises():
    c = FakeClient(OK_RUN, [{"error": "CITY_NOT_FOUND", "message": "City not found"}])
    with pytest.raises(SourceError, match="Алматы.*не найден"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)
