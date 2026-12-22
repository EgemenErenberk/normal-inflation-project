"""Shared overlay regressions. Run against both legacy and modern application trees."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.main import app
from backend.app.services import coicop_explorer as explorer, preliminary_history as history
from backend.app.services.preliminary_inflation import PreliminaryComparison
from test_preliminary_history import snapshot


URL = "/api/v1/preview/coicop/01?period=2026-12"
MODERN = "research_weights" in PreliminaryComparison.model_fields


@pytest.fixture
def files(tmp_path, monkeypatch):
    source, store = tmp_path / "export.json", tmp_path / "history.json"
    export = snapshot(source, ["2026-11", "2026-12"], day=11)
    export.comparisons[0].engine_month_complete = True
    export.weight_year = 2026
    export.weight_version = explorer.reference_weights()[0]
    source.write_text(export.model_dump_json(exclude_none=True), encoding="utf-8")
    history.import_export(source, store, initialize=True)
    monkeypatch.setattr(settings, "PRELIMINARY_ROLLOVER_ROOT", "")
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    monkeypatch.setattr(settings, "PRELIMINARY_EXPORT_PATH", str(source))
    return source, store


def test_absent_metadata_preserves_revision_and_closure(files):
    _, store = files
    raw = json.loads(store.read_bytes())
    for month in raw["months"].values():
        for key in ("research_weights", "provisional_ingestion_recoveries"):
            month["headline"].pop(key, None)
    store.write_text(json.dumps(raw), encoding="utf-8")
    with TestClient(app) as client:
        rows = client.get("/api/v1/preview/coicop/01/history?start=2026-11&end=2026-12").json()
    assert [r["provisional"] for r in rows] == [False, True]
    for row in rows:
        revision = raw["months"][row["period"]]["revision"]
        assert row["revision_digest"] == revision["digest"]
        assert row["weight_identity"] == revision["provenance"]["weight_version"]
        assert row["weight_year"] == 2026 and row["weight_status"] is None
        assert row["provisional_ingestion_recoveries"] == []


def test_invalid_revision_is_not_served_on_cold_read(files):
    _, store = files
    raw = json.loads(store.read_bytes())
    raw["months"]["2026-12"]["revision"]["digest"] = "0" * 64
    store.write_text(json.dumps(raw), encoding="utf-8")
    with TestClient(app) as client:
        assert client.get(URL).status_code == 503


@pytest.mark.parametrize("target", ["history", "comparison", "export"])
@pytest.mark.parametrize("key,value", [
    ("research_weights", {"year": 2025, "identity": "a" * 64, "status": "previous_year_preview"}),
    ("provisional_ingestion_recoveries", [{"schema_name": "s88", "failed_run_id": "40",
                                          "recovery_run_id": "41", "provenance": "subsequent_completed_success"}]),
])
def test_legacy_check_rejects_new_evidence_even_with_warm_cache(files, target, key, value):
    source, store = files
    path = store if target == "history" else source
    section = "months" if target == "history" else "comparisons"
    explorer._check_legacy_file(path, explorer._identity(path), section)
    raw = json.loads(path.read_bytes())
    row = (raw["months"]["2026-12"]["headline"] if target == "history"
           else raw["comparisons"][-1] if target == "comparison" else raw)
    row[key] = value
    with TestClient(app) as client:
        assert client.get(URL).status_code == 200
        path.write_text(json.dumps(raw), encoding="utf-8")
        with pytest.raises(ValueError, match="unsupported"):
            explorer._check_legacy_file(path, explorer._identity(path), section)
        if not MODERN:
            assert client.get(URL).status_code == 503
            assert client.get("/api/v1/preview/coicop/contributions?period=2026-12").status_code == 503


@pytest.mark.skipif(not MODERN, reason="The legacy model cannot encode modern evidence")
def test_modern_metadata_is_preserved(files):
    from backend.app.services.preliminary_inflation import ProvisionalIngestionRecovery, ResearchWeights

    source, _ = files
    export = snapshot(source, ["2026-12"], day=11)
    export.weight_version, export.weight_year = "a" * 64, 2025
    row = export.comparisons[0]
    row.research_weights = ResearchWeights(year=2025, identity=export.weight_version, status="previous_year_preview")
    recovery = ProvisionalIngestionRecovery(schema_name="s88", failed_run_id="40", recovery_run_id="41",
                                            provenance="subsequent_completed_success")
    row.provisional_ingestion_recoveries = export.provisional_ingestion_recoveries = [recovery]
    record = next(iter(history.imported_records(export)))
    result = explorer.node("01", "2026-12", record)
    assert result["weight_status"] == "previous_year_preview" and result["weight_year"] == 2025
    assert result["provisional"] and result["provisional_ingestion_recoveries"] == [recovery]
