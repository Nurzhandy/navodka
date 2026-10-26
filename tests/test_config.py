from pathlib import Path

import pytest

from leadgen.config import AuditRules, ConfigError, load_rules, load_settings


def test_load_rules_reads_repo_file():
    r = load_rules("rules.yaml")
    assert r.domains["linkpage"]["taplink.cc"] == "Taplink"
    assert r.domains["messenger"]["wa.me"] == "WhatsApp"
    assert r.reviews_points[0] == (200, 50)
    assert r.rating_points[0] == (4.5, 15)
    assert r.readiness_points["socials_in_card"] == 10
    assert r.max_branches == 10


def test_settings_defaults():
    s = load_settings({"APIFY_TOKEN": "t"})
    assert s.apify_token == "t"
    assert s.actor_id == "dami_studio/2gis-places-scraper"
    assert s.service_account_file == "credentials.json"
    assert (s.default_limit, s.max_places_per_run, s.price_per_1000) == (200, 2000, 0.5)


def test_settings_reads_overrides():
    s = load_settings({"DEFAULT_LIMIT": "50", "PRICE_PER_1000": "1.5", "GOOGLE_SHEET_ID": "abc"})
    assert (s.default_limit, s.price_per_1000, s.sheet_id) == (50, 1.5, "abc")


def test_require_lists_missing_env_names():
    s = load_settings({})
    with pytest.raises(ConfigError, match="APIFY_TOKEN.*GOOGLE_SHEET_ID"):
        s.require("apify_token", "sheet_id")


def test_require_passes_when_set():
    load_settings({"APIFY_TOKEN": "t"}).require("apify_token")


def test_load_settings_reads_dotenv_from_cwd_only(tmp_path, monkeypatch):
    monkeypatch.delenv("DEFAULT_LIMIT", raising=False)
    (tmp_path / ".env").write_text("DEFAULT_LIMIT=77\n", encoding="utf-8")
    sub = tmp_path / "other"
    sub.mkdir()
    monkeypatch.chdir(sub)
    assert load_settings().default_limit == 200   # .env родительской папки не подхватывается
    monkeypatch.chdir(tmp_path)
    assert load_settings().default_limit == 77
    monkeypatch.delenv("DEFAULT_LIMIT", raising=False)


def test_load_rules_reads_audit_section():
    a = load_rules("rules.yaml").audit
    assert (a.timeout, a.workers, a.old_copyright_years) == (10, 16, 3)
    assert a.points == {"dead": 20, "no_mobile": 20, "no_https": 10, "old_copyright": 5}


def test_rules_without_audit_section_use_defaults(tmp_path):
    text = Path("rules.yaml").read_text(encoding="utf-8").split("\naudit:")[0]
    (tmp_path / "r.yaml").write_text(text, encoding="utf-8")
    assert load_rules(tmp_path / "r.yaml").audit == AuditRules()


def test_network_is_blocked_in_tests():
    import requests

    with pytest.raises(RuntimeError, match="сеть"):
        requests.get("https://example.com")


@pytest.mark.parametrize("audit", ["{workers: 0}", "{timeout: 0}", "{timeout: abc}", "{old_copyright_years: 0}"])
def test_bad_audit_section_is_config_error(tmp_path, audit):
    text = Path("rules.yaml").read_text(encoding="utf-8").split("\naudit:")[0] + f"\naudit: {audit}\n"
    (tmp_path / "r.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="audit"):
        load_rules(tmp_path / "r.yaml")
