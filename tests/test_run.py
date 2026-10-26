import json
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest

import run
from leadgen.sheets import COLUMNS
from tests.fakes import OK_RUN, FakeClient, FakeWorksheet, make_run

ROOT = Path(__file__).resolve().parent.parent
ITEMS = json.loads((ROOT / "tests/fixtures/twogis_sample.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 10, 26, 14, 5)
PID = COLUMNS.index("placeId")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Чистая папка без настоящего .env, но с rules.yaml."""
    shutil.copy(ROOT / "rules.yaml", tmp_path / "rules.yaml")
    monkeypatch.chdir(tmp_path)
    for var in ("APIFY_TOKEN", "GOOGLE_SHEET_ID", "MAX_PLACES_PER_RUN", "DEFAULT_LIMIT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("APIFY_TOKEN", "t")
    monkeypatch.setenv("GOOGLE_SHEET_ID", "s")
    return tmp_path


def call(argv, items=ITEMS, ws=None, client=None):
    ws = ws if ws is not None else FakeWorksheet([])
    client = client or FakeClient(OK_RUN, items)
    code = run.main(argv, client=client, worksheet=ws, today=date(2026, 10, 26), now=NOW)
    return code, ws, client


def test_end_to_end_with_fixture(capsys):
    code, ws, _ = call(["--city", "Алматы", "--niche", "стоматология", "--limit", "15"])
    assert code == 0
    assert ws.values[0] == COLUMNS
    ids = [r[PID] for r in ws.values[1:]]
    assert "70000001000001" in ids          # Taplink → лид
    assert "70000001000002" not in ids      # нормальный сайт → не лид
    scores = [int(r[0]) for r in ws.values[1:]]
    assert scores == sorted(scores, reverse=True)
    out = capsys.readouterr().out
    assert "≈ $" in out and "Найдено 6 → лидов 4" in out and "сайт есть 1" in out and "битые 1" in out


def test_second_run_adds_nothing(capsys):
    ws = FakeWorksheet([])
    call(["--city", "Алматы", "--niche", "стоматология"], ws=ws)
    rows_after_first = len(ws.values)
    code, ws, _ = call(["--city", "Алматы", "--niche", "стоматология"], ws=ws)
    assert code == 0 and len(ws.values) == rows_after_first
    assert "новых в таблице 0" in capsys.readouterr().out


def test_budget_over_cap_aborts_before_apify(monkeypatch, capsys):
    monkeypatch.setenv("MAX_PLACES_PER_RUN", "100")
    code, ws, client = call(["--city", "Алматы", "--niche", "кафе", "--limit", "200"])
    assert code == 1 and client.run_input is None and ws.values == []
    assert "MAX_PLACES_PER_RUN" in capsys.readouterr().out


def test_missing_token_aborts(monkeypatch, capsys):
    monkeypatch.setenv("APIFY_TOKEN", "")
    code = run.main(["--city", "Алматы", "--niche", "кафе"], worksheet=FakeWorksheet([]), now=NOW)
    assert code == 1 and "APIFY_TOKEN" in capsys.readouterr().out


def test_sheet_failure_saves_csv(isolated, capsys):
    code, _, _ = call(["--city", "Алматы", "--niche", "стоматология"], ws=FakeWorksheet([], fail_on_append=True))
    assert code == 1
    files = list((isolated / "out").glob("leads_*.csv"))
    assert [f.name for f in files] == ["leads_2026-10-26_140500.csv"]
    assert "--upload" in capsys.readouterr().out


def test_upload_reads_csv_and_dedupes(isolated, monkeypatch):
    call(["--city", "Алматы", "--niche", "стоматология"], ws=FakeWorksheet([], fail_on_append=True))
    monkeypatch.setenv("APIFY_TOKEN", "")
    ws = FakeWorksheet([])
    path = "out/leads_2026-10-26_140500.csv"
    assert run.main(["--upload", path], worksheet=ws, now=NOW) == 0
    n = len(ws.values)
    assert n > 1
    assert run.main(["--upload", path], worksheet=ws, now=NOW) == 0
    assert len(ws.values) == n


def test_zero_results_is_not_error(capsys):
    code, ws, _ = call(["--city", "Алматы", "--niche", "кафе"], items=[])
    assert code == 0 and "Найдено 0" in capsys.readouterr().out


def test_source_error_exit_1_sheet_untouched(capsys):
    client = FakeClient(make_run("FAILED"), [])
    code, ws, _ = call(["--city", "Алматы", "--niche", "кафе"], client=client)
    assert code == 1 and ws.values == [] and "FAILED" in capsys.readouterr().out


def test_batch_builds_city_x_niche_jobs(isolated):
    (isolated / "b.yaml").write_text(
        "- city: Алматы\n  niches: [кафе, салон]\n  limit: 30\n- city: Астана\n  niches: [кафе, салон]\n",
        encoding="utf-8")
    args = run.parse_args(["--batch", "b.yaml"])
    jobs = run.load_jobs(args, run.load_settings())
    assert [(j.city, j.niche, j.limit) for j in jobs] == [
        ("Алматы", "кафе", 30), ("Алматы", "салон", 30), ("Астана", "кафе", 200), ("Астана", "салон", 200)]


def test_city_without_niche_is_usage_error():
    with pytest.raises(SystemExit):
        run.parse_args(["--city", "Алматы"])


class _FlakyClient(FakeClient):
    """Первый запуск отдаёт данные, второй падает неожиданной ошибкой."""

    def __init__(self, items):
        super().__init__(OK_RUN, items)
        self.calls = 0

    def actor(self, actor_id):
        self.calls += 1
        if self.calls > 1:
            self.call_error = RuntimeError("сеть упала")
        return super().actor(actor_id)


def test_batch_error_in_later_job_still_writes_earlier_rows(isolated, capsys):
    (isolated / "b.yaml").write_text("- city: Алматы\n  niches: [стоматология, салон]\n  limit: 10\n", encoding="utf-8")
    ws = FakeWorksheet([])
    code = run.main(["--batch", "b.yaml"], client=_FlakyClient(ITEMS), worksheet=ws, today=date(2026, 10, 26), now=NOW)
    assert code == 1
    assert len(ws.values) > 1
    assert "сеть упала" in capsys.readouterr().out


def test_card_that_breaks_normalize_counted_as_broken(monkeypatch, capsys):
    import leadgen.models

    real = leadgen.models.normalize

    def flaky(raw):
        if raw.get("placeId") == "70000001000002":
            raise TypeError("странная карточка")
        return real(raw)

    monkeypatch.setattr(run, "normalize", flaky)
    code, _, _ = call(["--city", "Алматы", "--niche", "стоматология"])
    assert code == 0 and "битые 2" in capsys.readouterr().out


@pytest.mark.parametrize("yaml_text", [
    "- city: Алматы\n  niches: стоматология\n",
    "- city: Алматы\n",
    "city: Алматы\n",
    "- city: Алматы\n  niches: [кафе]\n  limit: -5\n",
])
def test_bad_batch_file_is_config_error_before_apify(isolated, yaml_text, capsys):
    (isolated / "b.yaml").write_text(yaml_text, encoding="utf-8")
    client = FakeClient(OK_RUN, ITEMS)
    code = run.main(["--batch", "b.yaml"], client=client, worksheet=FakeWorksheet([]), now=NOW)
    assert code == 1 and client.run_input is None
    assert "Ошибка настройки" in capsys.readouterr().out


def test_negative_limit_rejected(capsys):
    code, _, client = call(["--city", "Алматы", "--niche", "кафе", "--limit", "-1"])
    assert code == 1 and client.run_input is None
