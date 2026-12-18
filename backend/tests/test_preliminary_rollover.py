from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from backend.app.database import settings
from backend.app.main import app
from backend.app.services import preliminary_chain as chain, preliminary_export as exports
from backend.app.services import preliminary_history as history, preliminary_rollover as rollover
from test_change_aware_archive import catalog, current, update
from test_preliminary_history import snapshot


@pytest.mark.parametrize("period, cutoff, ready, next_month", [
    ("2026-12", date(2027, 1, 6), False, None),
    ("2026-12", date(2027, 1, 7), True, "2027-01"),
    ("2027-01", date(2027, 2, 7), True, "2027-02"),
    ("2028-02", date(2028, 3, 7), True, "2028-03"),
])
def test_month_end_leap_year_and_overlap(tmp_path, period, cutoff, ready, next_month):
    active = snapshot(tmp_path / "export.json", [period], day=11)
    plan = rollover.rollover_plan(active, cutoff)
    assert plan["ready_on_calendar"] == ready
    if ready:
        assert plan["next_window"] == {"base": next_month, "from": period + "-01", "until": str(cutoff)}
    if period == "2028-02":
        assert plan["overlap_until"] == "2028-02-29"


def test_explicit_weights_and_december_close_only(tmp_path):
    crossing = {"base": "2027-01", "from": "2026-12-01", "until": "2027-01-11"}
    with pytest.raises(ValueError, match="explicit weights"):
        exports.preview_references(crossing)
    raw = exports.WEIGHT_PATH.read_bytes().replace(b",2026,", b",2027,")
    synthetic = tmp_path / "weights.csv"
    synthetic.write_bytes(raw)
    _, _, fingerprint = exports.preview_references(crossing, weight_year=2027, weights_path=synthetic)
    assert fingerprint == sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="2027 reference"):
        exports.preview_references(crossing, weight_year=2027, weights_path=exports.WEIGHT_PATH)
    closing = {"base": "2026-11", "from": "2026-10-01", "until": "2027-01-07"}
    assert exports.preview_references(closing, closing_month="2026-12")[2] == sha256(exports.WEIGHT_PATH.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="closing-month"):
        exports.preview_references(closing | {"until": "2027-01-08"}, closing_month="2026-12")


def dump(path, payload):
    path.write_text(payload.model_dump_json(), encoding="utf-8")


def reviewed_draft(path, periods, *, series="headline", existing=None):
    review = chain.LinkReview(export_sha256=sha256(path.read_bytes()).hexdigest(), reviewer="synthetic",
                              coverage_basis="test-defined basket and boundary overlap", series=series,
                              base_period=periods[0], links={
                                  month: chain.ReviewedLink(relative=1.01, evidence=f"proof-{month}")
                                  for month in periods[1:]
                              })
    return chain.draft_chain(path.read_bytes(), review.model_dump_json().encode(), existing)


@pytest.mark.parametrize("series", ["headline", "01"])
def test_reviewed_36_month_chain_missing_and_downstream_revision(tmp_path, series):
    path, target, attestation = (tmp_path / name for name in ("export", "history", "review"))
    periods = [str(month) for month in pd.period_range("2026-01", periods=37, freq="M")]
    payload = snapshot(path, periods, calc_day=10)
    for row in payload.comparisons:
        row.engine_month_complete = True
    for division in payload.categories.values():
        for row in division.historical_series:
            row.window_complete = True
    dump(path, payload)
    draft = reviewed_draft(path, periods, series=series)
    dump(path, draft)
    with pytest.raises(ValueError, match="separate reviewed"):
        history.import_export(path, target, initialize=True)
    dump(attestation, history.IndexReview(export_sha256=sha256(path.read_bytes()).hexdigest(), reviewer="second review",
                                         basis_evidence="reviewed level and basket proof",
                                         chain_bases={series: periods[0]}))
    history.import_export(path, target, initialize=True, review_path=attestation)
    accepted = history.read_history(target)
    assert history.period_result(accepted, periods[-1], 36, series).monthly_or_cumulative_pct == pytest.approx(
        100 * (1.01**36 - 1))
    missing = accepted.model_copy(deep=True)
    del missing.months[periods[1]]
    assert history.period_result(missing, periods[-1], 3, series).reason == "invalid_chain"
    changed = accepted.model_copy(deep=True)
    changed.months[periods[1]].revision.provenance.engine_version = "3" * 32
    assert history.period_result(changed, periods[-1], 3, series).reason == "invalid_chain"
    broken = payload.model_copy(deep=True)
    broken.comparisons[-1].status = "partial_window"
    dump(path, broken)
    with pytest.raises(ValueError, match="closed comparison"):
        reviewed_draft(path, periods, series=series)
    wrong_rate = payload.model_copy(deep=True)
    if series == "headline":
        wrong_rate.comparisons[-1].monthly_pct = 2
    else:
        wrong_rate.categories["01"].historical_series[-1].monthly_inflation = 2
    dump(path, wrong_rate)
    with pytest.raises(ValueError, match="disagrees"):
        reviewed_draft(path, periods, series=series)


def test_activation_preserves_last_good_and_api_switches_as_a_pair(tmp_path, monkeypatch):
    active, closing, following = [tmp_path / name for name in ("active.json", "closing.json", "next.json")]
    old_state, next_state, root = [tmp_path / name for name in ("old", "next", "rollover")]
    old_state.mkdir()
    next_state.mkdir()
    snapshot(active, ["2026-11", "2026-12"], day=11)
    closed = snapshot(closing, ["2026-12"], calc_day=11, rate=1.5)
    closed.reference_period = "2026-11"
    closed.observation_start = date(2026, 10, 1)
    closed.observation_cutoff = date(2027, 1, 7)
    closed.comparisons[0].engine_month_complete = True
    for value in closed.categories.values():
        value.base_period = "2026-11"
    dump(closing, closed)
    next_ = snapshot(following, ["2027-01"], day=11, calc_day=12, rate=2)
    next_.weight_year = 2027
    dump(following, next_)
    monkeypatch.setattr(rollover, "prepared", lambda source, root, **_: (exports.read_export(source), root))
    empty = {"overlap_changed_partitions": 0, "affected_overlap_days": [],
             "outside_window_metadata_months": [], "uncertain_metadata": []}
    report = {"previous_months_to_closing": empty,
              "closing_to_next": empty | {"outside_window_metadata_months": ["2026-10"]}}
    monkeypatch.setattr(rollover, "transition_drift", lambda *args: report)
    args = dict(active_export=active, active_history=None, closing_export=closing, closing_state=old_state,
                next_export=following, next_state=next_state, as_of=date(2027, 1, 11), min_free_mib=0)
    old_bytes = active.read_bytes()
    with pytest.raises(ValueError, match="Historical revisions"):
        rollover.activate(root, **args)
    assert not (root / "current.json").exists() and active.read_bytes() == old_bytes
    review = tmp_path / "review.json"
    dump(review, rollover.DriftReview(active_archive=closed.archive_version, closing_archive=closed.archive_version,
                                     next_archive=next_.archive_version, drift_sha256=rollover.digest(report),
                                     reviewer="synthetic", disposition="Flag and defer affected older months"))
    args["drift_review"] = review
    next_.comparisons[0].monthly_pct = None
    dump(following, next_)
    with pytest.raises(ValueError, match="missing an eligible"):
        rollover.activate(root, **args)
    next_.comparisons[0].monthly_pct = 2
    dump(following, next_)
    replace = rollover.os.replace
    with monkeypatch.context() as interrupted:
        def fail(source, destination):
            if Path(destination) == root / "current.json":
                raise OSError("pointer interrupted")
            return replace(source, destination)
        interrupted.setattr(rollover.os, "replace", fail)
        with pytest.raises(OSError, match="pointer interrupted"):
            rollover.activate(root, **args)
    assert not (root / "current.json").exists() and active.read_bytes() == old_bytes
    result = rollover.activate(root, **args)
    assert rollover.activate(root, **args)["version"] == result["version"]
    assert rollover.activate(root, **args)["reused"]
    output, stored = rollover.activation_paths(root)
    assert exports.read_export(output).comparisons[0].status == "partial_window"
    history_months = history.read_history(stored).months
    assert sorted(history_months) == ["2026-11", "2026-12", "2027-01"]
    assert history_months["2026-12"].headline.monthly_pct == 1.5
    monkeypatch.setattr(settings, "PRELIMINARY_ROLLOVER_ROOT", str(root))
    client = TestClient(app)
    assert client.get("/api/v1/preview/meta").json()["reference_period"] == "2027-01"
    assert client.get("/api/v1/preview/history/meta").json()["available_months"] == sorted(history_months)
    jan_close, feb_export = tmp_path / "january-closed.json", tmp_path / "february.json"
    feb_state = tmp_path / "feb-state"
    feb_state.mkdir()
    january = snapshot(jan_close, ["2027-01"], calc_day=13)
    january.observation_cutoff = date(2027, 2, 7)
    january.comparisons[0].engine_month_complete = True
    dump(jan_close, january)
    snapshot(feb_export, ["2027-02"], calc_day=14, day=11)
    monkeypatch.setattr(rollover, "transition_drift", lambda *args: {"closing_to_next": empty})
    later = rollover.activate(root, active_export=None, active_history=None, closing_export=jan_close,
                              closing_state=next_state, next_export=feb_export, next_state=feb_state,
                              min_free_mib=0, as_of=date(2027, 2, 11))
    assert later["version"] != result["version"]
    assert client.get("/api/v1/preview/meta").json()["reference_period"] == "2027-02"
    rollover.rollback(root, result["version"])
    assert client.get("/api/v1/preview/meta").json()["reference_period"] == "2027-01"


def test_retention_is_read_only_and_protects_engine_archive_links(tmp_path):
    root = tmp_path / "state"
    for index in range(4):
        key = str(index) * 32
        archive = root / "archive" / "versions" / key
        archive.mkdir(parents=True)
        (archive / "archive.json").write_text(json.dumps({"guarantee": "full_reconciliation" if index == 0 else "preview"}))
        engine = root / "versions" / key
        engine.mkdir(parents=True)
        (engine / "state.json").write_text(json.dumps({"coverage": {"archive": {"version": key}}}))
    before = sorted(root.rglob("*"))
    report = rollover.retention_report([root], protected=["1" * 32])[0]
    assert report["allocated_unique_bytes"] > 0
    assert len(report["versions"]["archive"]["protected"]) == 4
    assert sorted(root.rglob("*")) == before


def test_real_metadata_difference_reports_outside_month(tmp_path, catalog):
    values, _, *_ = catalog
    first, second = tmp_path / "first", tmp_path / "second"
    update(first)
    schema, before = values["files"][0]
    values["files"][0] = (schema, dict(before, data_date="2026-10-15", blob_sha="moved"))
    update(second)
    report = rollover.drift(current(first), current(second), "2026-11-01", "2026-11-30")
    assert report["outside_window_metadata_months"] == ["2026-10"]
    assert report["overlap_changed_partitions"] == 0


def test_chain_extension_across_reference_change_requires_unchanged_weights(tmp_path):
    source, store, review = (tmp_path / name for name in ("source", "store", "review"))
    anchor = snapshot(source, ["2026-11"])
    anchor.comparisons[0].engine_month_complete = True
    dump(source, anchor)
    draft = reviewed_draft(source, ["2026-11"])
    dump(source, draft)
    dump(review, history.IndexReview(export_sha256=sha256(source.read_bytes()).hexdigest(), reviewer="test",
                                    basis_evidence="proof", chain_bases={"headline": "2026-11"}))
    history.import_export(source, store, initialize=True, review_path=review)
    saved = history.read_history(store)
    later = snapshot(source, ["2026-12"], calc_day=11)
    later.comparisons[0].engine_month_complete = True
    later.weight_version = "incompatible"
    dump(source, later)
    with pytest.raises(ValueError, match="Incompatible method, weights"):
        reviewed_draft(source, ["2026-11", "2026-12"], existing=saved)
    later.weight_version = anchor.weight_version
    dump(source, later)
    point = reviewed_draft(source, ["2026-11", "2026-12"], existing=saved).validated_indices["2026-12"]["headline"]
    assert point.level == pytest.approx(101) and point.base_period == "2026-11"


def test_chain_draft_keeps_headline_and_category_as_separate_series(tmp_path):
    source = tmp_path / "source"
    payload = snapshot(source, ["2026-11"])
    payload.comparisons[0].engine_month_complete = True
    payload.categories["01"].historical_series[0].window_complete = True
    dump(source, payload)
    raw = source.read_bytes()
    reviews = [chain.LinkReview(export_sha256=sha256(raw).hexdigest(), reviewer="test",
                                coverage_basis="synthetic", series=series, base_period="2026-11").model_dump_json().encode()
               for series in ("headline", "01")]
    points = chain.draft_chains(raw, reviews).validated_indices["2026-11"]
    assert points["headline"].methodology == "root_mean_square"
    assert points["01"].methodology == history.CATEGORY_METHOD
    with pytest.raises(ValueError, match="Duplicate"):
        chain.draft_chains(raw, [reviews[0], reviews[0]])


def test_january_preview_before_wait_and_december_refresh_without_january_weights(tmp_path, monkeypatch):
    active, jan, closed, root = (tmp_path / name for name in ("active", "january", "december", "root"))
    old_state, jan_state, close_state = (tmp_path / name for name in ("old-state", "jan-state", "close-state"))
    snapshot(active, ["2026-11", "2026-12"], day=11, calc_day=1)
    january = snapshot(jan, ["2027-01"], day=3, calc_day=2)
    january.weight_year = 2027
    dump(jan, january)
    december = snapshot(closed, ["2026-12"], calc_day=3)
    december.reference_period = "2026-11"
    december.weight_year = 2026
    december.observation_start = date(2026, 10, 1)
    december.observation_cutoff = date(2027, 1, 7)
    december.comparisons[0].engine_month_complete = True
    for category in december.categories.values():
        category.base_period = "2026-11"
    dump(closed, december)
    monkeypatch.setattr(rollover, "prepared", lambda source, root, **_: (exports.read_export(source), root))
    monkeypatch.setattr(rollover, "drift", lambda *args: {})
    activation = dict(active_export=active, active_history=None, active_state=old_state, min_free_mib=0)
    advance = rollover.publish_preliminary(root, **activation, next_export=jan, next_state=jan_state,
                                           as_of=date(2027, 1, 3))
    assert advance["closing_pending"] and exports.read_export(rollover.activation_paths(root)[0]).reference_period == "2027-01"
    january.exported_at = january.exported_at.replace(minute=1)
    dump(jan, january)
    replay = rollover.publish_preliminary(root, **activation, next_export=jan, next_state=jan_state,
                                          as_of=date(2027, 1, 3))
    assert replay["reused"] and replay["version"] == advance["version"]
    required = rollover.rollover_plan(exports.read_export(active), date(2027, 1, 3))
    assert required["next_window"] is None and required["next_preliminary_window"]["base"] == "2027-01"
    separate = tmp_path / "december-root"
    close = rollover.publish_preliminary(separate, **activation, next_export=closed, next_state=close_state,
                                         as_of=date(2027, 1, 7), database_only_readiness=True)
    assert not close["closing_pending"]
    published = rollover.resolve_version(separate)
    assert rollover.read_json(published / "rollover.json")["readiness"] == {
        "mode": "database-only", "catalog_completion_verified": False,
        "cutoff_basis": "minimum_latest_file_date", "full_coverage_verified": False,
    }
    assert exports.read_export(rollover.activation_paths(separate)[0]).comparisons[0].engine_month_complete
    later = snapshot(jan, ["2027-01"], day=7, calc_day=4)
    later.weight_year = 2027
    dump(jan, later)
    promoted = rollover.activate(root, active_export=None, active_history=None,
                                 closing_export=closed, closing_state=close_state,
                                 next_export=jan, next_state=jan_state, min_free_mib=0,
                                 as_of=date(2027, 1, 7), database_only_readiness=True)
    assert promoted["previous"] == advance["version"]
    history_rows = history.read_history(rollover.activation_paths(root)[1]).months
    assert history_rows["2026-12"].headline.engine_month_complete
    assert history_rows["2027-01"].headline.status == "partial_window"
    assert rollover.read_json(rollover.resolve_version(root) / "rollover.json")["readiness"]["mode"] == "database-only"


def test_previous_year_weights_are_preview_only_and_can_be_replaced(tmp_path):
    from backend.app.services.preliminary_index_policy import eligible
    from backend.app.services.preliminary_inflation import ResearchWeights
    from test_preliminary_index_policy import approve

    window = {"base": "2027-01", "from": "2026-12-01", "until": "2027-01-11"}
    _, _, identity = exports.preview_references(window, weight_year=2026, weights_path=exports.WEIGHT_PATH,
                                                previous_year_weights=True)
    source, history_path = tmp_path / "january.json", tmp_path / "history.json"
    january = snapshot(source, ["2027-01"], day=11)
    january.weight_year = 2026
    january.weight_version = identity
    january.comparisons[0].research_weights = ResearchWeights(
        year=2026, identity=identity, status="previous_year_preview")
    dump(source, january)
    history.import_export(source, history_path, initialize=True)
    record = history.read_history(history_path).months["2027-01"]
    assert eligible(record, approve(), None) == "previous_year_weights"
    assert record.revision.headline_closed is False
    assert history.closed_relative(record, "headline") is None
    january.weight_year = 2027
    january.weight_version = "e" * 64
    january.comparisons[0].research_weights = ResearchWeights(
        year=2027, identity=january.weight_version, status="annual_weights")
    dump(source, january)
    history.import_export(source, history_path)
    accepted = history.read_history(history_path).months["2027-01"]
    assert accepted.superseded[0].digest == record.revision.digest
    assert accepted.headline.research_weights.year == 2027


def test_rollover_cli_keeps_provisional_recovery_without_finalizing(tmp_path, monkeypatch, capsys):
    from backend.app.services.preliminary_index_policy import eligible, headline_level
    from backend.app.services.preliminary_inflation import ProvisionalIngestionRecovery
    from test_preliminary_index_policy import approve

    active, closing, following, root = (tmp_path / name for name in ("active", "closing", "next", "bundle"))
    old_state, new_state = tmp_path / "old-state", tmp_path / "new-state"
    snapshot(active, ["2026-11", "2026-12"], day=11, calc_day=1)
    closed = snapshot(closing, ["2026-12"], calc_day=3)
    closed.reference_period = "2026-11"
    closed.weight_year = 2026
    closed.observation_start = date(2026, 10, 1)
    closed.observation_cutoff = date(2027, 1, 7)
    closed.comparisons[0].engine_month_complete = True
    for category in closed.categories.values():
        category.base_period = "2026-11"
    next_ = snapshot(following, ["2027-01"], day=8, calc_day=4)
    next_.weight_year = 2027
    provisional = [ProvisionalIngestionRecovery(schema_name="s201", failed_run_id="28", recovery_run_id="29",
                                                provenance="subsequent_completed_success")]
    for path, artifact in ((closing, closed), (following, next_)):
        artifact.provisional_ingestion_recoveries = provisional
        artifact.comparisons[0].provisional_ingestion_recoveries = provisional
        dump(path, artifact)
    monkeypatch.setattr(rollover, "prepared", lambda source, state, **_: (exports.read_export(source), state))
    monkeypatch.setattr(rollover, "drift", lambda *args: {})
    argv = ["preliminary_rollover", "activate", "--root", str(root), "--active-export", str(active),
            "--active-state", str(old_state), "--closing-export", str(closing), "--closing-state", str(old_state),
            "--next-export", str(following), "--next-state", str(new_state), "--as-of", "2027-01-08", "--min-free-mib", "0"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="database-only"):
        rollover.main()
    assert not (root / "current.json").exists()
    monkeypatch.setattr(sys, "argv", [*argv, "--database-only-readiness"])
    with pytest.raises(ValueError, match="explicit opt-in"):
        rollover.main()
    assert not (root / "current.json").exists()
    monkeypatch.setattr(sys, "argv", [*argv, "--database-only-readiness", "--recovery-mode", "provisional"])
    rollover.main()
    result = json.loads(capsys.readouterr().out)
    assert set(result["provisional_ingestion_recoveries"]) == {"closing", "next"}
    saved = history.read_history(rollover.activation_paths(root)[1])
    record = saved.months["2026-12"]
    assert record.revision.headline_closed is False
    assert history.closed_relative(record, "headline") is None
    assert eligible(record, approve(), None) == "provisional_ingestion_recovery"
    assert headline_level(saved, "2027-01", approve()).level is None
