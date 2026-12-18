from datetime import date
from hashlib import sha256

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from backend.app.database import settings
from backend.app.main import app
from backend.app.services import preliminary_history as history
from backend.app.services import preliminary_export as exports
from backend.app.services import preliminary_index_policy as index_policy
from backend.app.services.preliminary_index_policy import HeadlinePolicy, headline_level
from backend.app.services.preliminary_inflation import HeadlineLinkEvidence, ProvisionalIngestionRecovery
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


def test_recovery_chain_recalculates_after_verified_revision(tmp_path, monkeypatch):
    source, store, approval = [tmp_path / name for name in ("export", "history", "policy")]
    policy = approve()
    dump(approval, policy)
    recovery = ProvisionalIngestionRecovery(schema_name="s201", failed_run_id="28", recovery_run_id="29",
                                            provenance="subsequent_completed_success")
    november = result(source, ["2026-11"], calc_day=10, closed={"2026-11"})
    november.observation_cutoff = date(2026, 12, 7)
    november.provisional_ingestion_recoveries = [recovery]
    november.comparisons[0].provisional_ingestion_recoveries = [recovery]
    dump(source, november)
    history.import_export(source, store, initialize=True)
    december = result(source, ["2026-12"], calc_day=11, closed={"2026-12"})
    december.observation_cutoff = date(2027, 1, 7)
    dump(source, december)
    history.import_export(source, store)
    before = history.read_history(store)
    assert history.closed_relative(before.months["2026-11"], "headline") is None
    assert before.months["2026-11"].revision.headline_closed is False
    assert headline_level(before, "2026-11", policy).status == "provisional"
    assert headline_level(before, "2026-12", policy).level == pytest.approx(102.01)
    assert headline_level(before, "2026-12", policy).recovery_dependencies == [recovery]
    assert headline_level(before, "2027-01", policy).reason == "missing_link"
    invalid = before.months["2026-11"].headline
    invalid.common_coverage_pct = 50
    assert headline_level(before, "2026-12", policy).level is None
    invalid.common_coverage_pct = 75
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(approval))
    url = "/api/v1/preview/history/research-series?start=2026-12&end=2026-12"
    with TestClient(app) as client:
        point = client.get(url).json()[0]["alternative"]
        assert point["status"] == "provisional" and point["recovery_dependencies"] == [recovery.model_dump()]
        verified = result(source, ["2026-11"], rate=2, calc_day=12, closed={"2026-11"})
        verified.observation_cutoff = date(2026, 12, 7)
        dump(source, verified)
        history.import_export(source, store)
        point = client.get(url).json()[0]["alternative"]
        assert point["status"] == "accepted_closed" and point["recovery_dependencies"] == []
        assert point["level"] == pytest.approx(103.02)
    assert history.read_history(store).months["2026-12"].revision == before.months["2026-12"].revision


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


@pytest.mark.parametrize(("scenario", "status", "reason"), [
    ("before_base", "unavailable", "before_base"),
    ("missing_month", "unavailable", "missing_link"),
    ("coverage", "unavailable", "insufficient_coverage"),
    ("overlap", "unavailable", "insufficient_basket_overlap"),
    ("weight_file", "unavailable", "policy_incompatible"),
    ("closed_revision", "unavailable", "closed_revision_requires_review"),
    ("provisional", "provisional", None),
    ("after_provisional", "unavailable", "missing_previous_level"),
])
def test_series_matches_single_level_policy_outcomes(tmp_path, scenario, status, reason):
    source, store = tmp_path / "export.json", tmp_path / "history.json"
    policy = approve()
    payload = result(source, ["2026-11", "2026-12"], day=11, closed={"2026-11"})
    if scenario == "weight_file":
        payload.weight_version = sha256(b"revised weight file").hexdigest()
        dump(source, payload)
    history.import_export(source, store, initialize=True)
    if scenario == "closed_revision":
        amendment = result(source, ["2026-11"], rate=1.5, calc_day=13, closed={"2026-11"})
        amendment.observation_cutoff = date(2026, 12, 31)
        dump(source, amendment)
        history.import_export(source, store)
    records = history.read_history(store)
    if scenario == "missing_month":
        records = records.model_copy(update={"months": {"2026-11": records.months["2026-11"]}})
    if scenario == "coverage":
        policy = policy.model_copy(update={"min_coverage_pct": 76})
    if scenario == "overlap":
        policy = policy.model_copy(update={"min_shared_weight_pct": 60})
    target = {"before_base": "2026-09", "after_provisional": "2027-01"}.get(scenario, "2026-12")
    periods = pd.period_range("2026-09", target, freq="M").astype(str)
    digest = "d" * 64
    series = index_policy.headline_levels(records, periods, policy, digest)
    assert series == [headline_level(records, period, policy, digest) for period in periods]
    point = series[-1]
    assert (point.status, point.reason) == (status, reason)
    assert point.level == (pytest.approx(102.01) if status == "provisional" else None)


def test_headline_series_reads_one_snapshot_and_walks_chain_once(tmp_path, monkeypatch):
    source, store, approval = (tmp_path / name for name in ("export.json", "history.json", "policy.json"))
    dump(approval, approve())
    result(source, ["2026-11", "2026-12"], day=11, closed={"2026-11"})
    history.import_export(source, store, initialize=True)
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(approval))
    checked, reads = [], []
    eligible, read_history = index_policy.eligible, history.history_for_api

    def validate(record, policy, previous, **options):
        checked.append(record.headline.current)
        return eligible(record, policy, previous, **options)

    def snapshot_once(path):
        reads.append(path)
        return read_history(path)

    monkeypatch.setattr(index_policy, "eligible", validate)
    monkeypatch.setattr(history, "history_for_api", snapshot_once)
    client = TestClient(app)
    url = "/api/v1/preview/history/headline-series"
    response = client.get(url, params={"start": "2026-09", "end": "2027-01"})
    assert response.status_code == 200
    assert response.headers["X-Inflation-History-Status"] == "current"
    assert reads == [str(store)] and checked == ["2026-11", "2026-12"]
    before, base, closed, open_, missing = response.json()
    assert before["reason"] == "before_base" and before["level"] is None
    assert base["period"] == base["base_period"] == "2026-10" and base["level"] == 100
    assert closed["status"] == "accepted_closed" and closed["level"] == 101
    assert open_["status"] == "provisional" and open_["level"] == pytest.approx(102.01)
    assert open_["coverage_pct"] == 80 and open_["observation_cutoff"] == "2026-12-11"
    assert missing["reason"] == "missing_previous_level" and missing["level"] is None
    assert "revision" not in open_
    filtered = client.get(url, params={"start": "2026-12", "end": "2026-12"}).json()
    assert filtered == [open_]
    previous_contract = client.get("/api/v1/preview/history/headline-level?end=2026-12").json()
    assert previous_contract["revision"]["number"] == 1
    assert {field: previous_contract[field] for field in open_} == open_
    assert client.get(url, params={"start": "2026-12", "end": "2026-10"}).status_code == 422
    assert client.get(url, params={"start": "bogus", "end": "2026-12"}).status_code == 422


def test_headline_series_unavailable_after_a_missing_month_or_incompatible_weights(tmp_path, monkeypatch):
    source, store, approval = (tmp_path / name for name in ("export.json", "history.json", "policy.json"))
    policy = approve()
    result(source, ["2026-11"], closed={"2026-11"})
    payload = exports.read_export(source)
    payload.observation_cutoff = date(2026, 12, 7)
    dump(source, payload)
    history.import_export(source, store, initialize=True)
    dump(approval, policy)
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(approval))
    client = TestClient(app)
    url = "/api/v1/preview/history/headline-series?start=2026-11&end=2027-01"
    assert [row["reason"] for row in client.get(url).json()] == [None, "missing_link", "missing_previous_level"]
    dump(approval, policy.model_copy(update={"weight_sha256": "f" * 64}))
    assert all(row["reason"] == "policy_incompatible" and row["level"] is None for row in client.get(url).json())
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", "")
    assert all(row["reason"] == "policy_not_approved" and row["level"] is None for row in client.get(url).json())
    dump(approval, policy)
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(approval))
    empty_path = tmp_path / "empty-history.json"
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(empty_path))
    assert client.get(url).status_code == 503
    dump(empty_path, history.History())
    empty = client.get(url)
    assert empty.status_code == 200
    assert len(empty.json()) == 3 and all(row["level"] is None for row in empty.json())
