from datetime import date
from hashlib import sha256

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from backend.app.database import settings
from backend.app.main import app
from backend.app.services import preliminary_history as history
from backend.app.services import preliminary_export as exports
from backend.app.services.preliminary_index_policy import HeadlinePolicy, headline_level
from backend.app.services.preliminary_inflation import HeadlineLinkEvidence
from test_preliminary_history import snapshot
from test_preliminary_rollover import dump


WEIGHTS = "a" * 64
CONTRACT = "b" * 64


def test_contract_pins_aggregation_code_but_allows_moving_reference(tmp_path, monkeypatch):
    aggregation = tmp_path / "basket.py"
    aggregation.write_bytes(b"first calculation")
    monkeypatch.setattr(exports.common_basket, "__file__", str(aggregation))
    config = {"settings": {"reference": "2026-11", "complete_after_days": 7}, "methodology": "test",
              "input_contract": {key: "test" for key in ("product_index.py", "bounded_product_index.py",
                                                         "unit_normalization_2026_EN.py")}}
    hierarchy = pd.DataFrame([{"code": "01"}])
    original = exports.headline_contract(config, hierarchy)
    config["settings"]["reference"] = "2026-12"
    assert exports.headline_contract(config, hierarchy) == original
    aggregation.write_bytes(b"changed calculation")
    assert exports.headline_contract(config, hierarchy) != original


def approve():
    return HeadlinePolicy(format=1, approval_id="test", approved_by="independent reviewer",
                          methodology_evidence="synthetic compatible universe and matched sources",
                          base_period="2026-10", contract_sha256=CONTRACT, weight_sha256=WEIGHTS,
                          min_coverage_pct=70, min_shared_weight_pct=40, min_items=2)


def result(path, months, *, rate=1, day=None, calc_day=10, closed=()):
    export = snapshot(path, months, rate=rate, day=day, calc_day=calc_day)
    export.weight_year, export.weight_version = 2026, WEIGHTS
    for row in export.comparisons:
        row.engine_month_complete = row.current in closed
        row.common_items = 2
        weights = {"0111393": 45, "0812002": 30} if row.current == "2026-11" else {"0111393": 45, "0812003": 35}
        row.common_coverage_pct = sum(weights.values())
        row.link_evidence = HeadlineLinkEvidence(contract_sha256=CONTRACT, observation_start=export.observation_start,
                                                included_weights=weights, checked_monthly_pct=rate, total_weight=100,
                                                complete_after_days=7)
    dump(path, export)
    return export


def test_daily_provisional_revision_and_promotion(tmp_path, monkeypatch):
    source, store, approval = (tmp_path / name for name in ("export.json", "history.json", "policy.json"))
    policy = approve()
    dump(approval, policy)
    result(source, ["2026-11", "2026-12"], day=11, closed={"2026-11"})
    original = sha256(source.read_bytes()).hexdigest()
    history.import_export(source, store, initialize=True)
    before = history.read_history(store)
    assert headline_level(before, "2026-10", policy).level == 100
    assert headline_level(before, "2026-11", policy).status == "accepted_closed"
    first = headline_level(before, "2026-12", policy)
    assert first.level == pytest.approx(102.01) and first.status == "provisional"
    assert first.coverage_pct == 80 and first.observation_cutoff == date(2026, 12, 11)
    assert first.revision.provenance.export_sha256 == original
    assert headline_level(before, "2027-01", policy).reason == "missing_previous_level"

    updated = result(source, ["2026-12"], day=12, rate=2, calc_day=11)
    history.import_export(source, store)
    updated.exported_at = updated.calculated_at.replace(hour=12)
    dump(source, updated)
    assert history.import_export(source, store)["changed"] == 0
    second = headline_level(history.read_history(store), "2026-12", policy)
    assert second.level == pytest.approx(103.02) and second.status == "provisional"
    assert second.revision.number == 2

    completed = result(source, ["2026-12"], rate=3, calc_day=12, closed={"2026-12"})
    completed.observation_cutoff = date(2027, 1, 7)
    dump(source, completed)
    history.import_export(source, store)
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(approval))
    client = TestClient(app)
    api = client.get("/api/v1/preview/history/headline-level?end=2026-12").json()
    assert api["status"] == "accepted_closed" and api["level"] == pytest.approx(104.03)
    assert api["revision"]["number"] == 3 and api["policy_sha256"] == sha256(approval.read_bytes()).hexdigest()

    amended = result(source, ["2026-11"], rate=1.5, calc_day=13, closed={"2026-11"})
    amended.observation_cutoff = date(2026, 12, 31)
    dump(source, amended)
    history.import_export(source, store)
    after = history.read_history(store)
    assert headline_level(after, "2026-12", policy).reason == "closed_revision_requires_review"
    policy.reviewed_closed_revisions["2026-11"] = after.months["2026-11"].revision.digest
    assert headline_level(after, "2026-12", policy).level == pytest.approx(104.545)


def test_disabled_policy_missing_evidence_weights_and_overlap_fail_closed(tmp_path):
    source, store = tmp_path / "source", tmp_path / "history"
    policy = approve()
    export = result(source, ["2026-11", "2026-12"], day=11, closed={"2026-11"})
    export.comparisons[0].link_evidence = None
    dump(source, export)
    history.import_export(source, store, initialize=True)
    data = history.read_history(store)
    assert headline_level(data, "2026-12").reason == "policy_not_approved"
    assert headline_level(data, "2026-12", policy).reason == "missing_link_evidence"
    other = tmp_path / "other-history"
    result(source, ["2026-11", "2026-12"], day=11, closed={"2026-11"})
    history.import_export(source, other, initialize=True)
    data = history.read_history(other)
    assert headline_level(data, "2026-12", policy.model_copy(update={"min_shared_weight_pct": 60})).reason == "insufficient_basket_overlap"
    assert headline_level(data, "2026-12", policy.model_copy(update={"weight_sha256": "c" * 64})).reason == "policy_incompatible"
