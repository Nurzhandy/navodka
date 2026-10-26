import json
from pathlib import Path

import pytest

from leadgen.sources.twogis_apify import SourceError, fetch_places
from tests.fakes import OK_RUN, FakeClient, make_run


def test_fetch_places_builds_run_input_and_returns_items():
    c = FakeClient(OK_RUN, [{"placeId": "1"}])
    assert fetch_places(c, "a/b", "Алматы", "кафе", 50) == [{"placeId": "1"}]
    assert c.actor_id == "a/b"
    assert c.run_input == {"searchQueries": ["кафе"], "city": "Алматы", "maxItems": 50}


def test_failed_run_raises():
    c = FakeClient(make_run("FAILED"), [])
    with pytest.raises(SourceError, match="FAILED"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_none_run_raises():
    c = FakeClient(None, [])
    with pytest.raises(SourceError):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_city_not_found_raises():
    bad = json.loads(Path("tests/fixtures/twogis_bad_city.json").read_text(encoding="utf-8"))
    c = FakeClient(OK_RUN, bad)
    with pytest.raises(SourceError, match="Алматы.*не найден"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_passes_max_items_to_platform_and_truncates():
    c = FakeClient(OK_RUN, [{"placeId": str(i)} for i in range(10)])
    assert len(fetch_places(c, "a/b", "Алматы", "кафе", 3)) == 3
    assert c.call_kwargs["max_items"] == 3


def test_apify_api_error_becomes_source_error():
    c = FakeClient(OK_RUN, [], call_error=RuntimeError("401 Unauthorized"))
    with pytest.raises(SourceError, match="401"):
        fetch_places(c, "a/b", "Алматы", "кафе", 5)


def test_diagnostic_no_results_row_is_dropped():
    diag = {"ok": False, "_diagnostic": True, "charged": False, "errorCode": "NO_RESULTS", "city": "Алматы"}
    c = FakeClient(OK_RUN, [diag, {"placeId": "1"}])
    assert fetch_places(c, "a/b", "Алматы", "кафе", 5) == [{"placeId": "1"}]
