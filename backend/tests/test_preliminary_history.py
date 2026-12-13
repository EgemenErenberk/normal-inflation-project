from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.engine.publication_metadata import GROUPS
from backend.app.main import app
from backend.app.services import preliminary_history as history
from backend.app.services.category_inflation import CategoryPeriodDetail
from backend.app.services.preliminary_export import CategoryHistory, DashboardExport, ValidatedIndex
from backend.app.services.preliminary_inflation import PreliminaryComparison


def snapshot(path, months, *, rate=1.0, day=None, calc_day=10, indexed=False):
    periods = [pd.Period(month, freq="M") for month in months]
    reference = str(periods[0])
    last = periods[-1].end_time.date()
    cutoff = last if day is None else last.replace(day=day)
    calculated = datetime(2030, 1, calc_day, tzinfo=timezone.utc)
    comparisons = [PreliminaryComparison(
        previous=str(month - 1), current=str(month), monthly_pct=rate, method="root_mean_square",
        common_coverage_pct=75, common_items=12, observed_through=min(month.end_time.date(), cutoff),
        status="partial_window" if month.end_time.date() > cutoff else "provisional",
        calculated_at=calculated, observation_cutoff=cutoff,
    ) for month in periods]
    categories = {code: CategoryHistory(base_period=reference, historical_series=[
        CategoryPeriodDetail(previous_period=row.previous, current_period=row.current, monthly_inflation=rate,
                             common_coverage=85, comparable_item_count=4,
                             calendar_window=row.status != "partial_window", calculation_status="preliminary")
        for row in comparisons
    ]) for code in GROUPS}
    points = {}
    if indexed:
        for pos, month in enumerate(periods):
            points[str(month)] = {key: ValidatedIndex(
                level=100 * 1.01**pos, series=key, base_period=reference,
                methodology=method, methodology_version="1", weight_version="test-weights",
                validation_id=f"test-{month}",
            ) for key, method in (("headline", "root_mean_square"), ("01", history.CATEGORY_METHOD))}
    payload = DashboardExport(format=1, engine_version="1" * 32, archive_version="2" * 32,
                              archive_guarantee="metadata_change_aware_preview", reference_period=reference,
                              observation_start=(periods[0] - 1).start_time.date(), observation_cutoff=cutoff,
                              calculated_at=calculated, exported_at=calculated, comparisons=comparisons,
                              categories=categories, validated_indices=points,
                              methodology_version="1", weight_version="test-weights")
    path.write_text(payload.model_dump_json(), encoding="utf-8")
    return payload


def review_export(export):
    review = export.with_name("review.json")
    review.write_text(history.IndexReview(export_sha256=sha256(export.read_bytes()).hexdigest(),
                                         reviewer="synthetic reviewer", basis_evidence="test-fixture-proof").model_dump_json())
    return review


def test_import_append_update_stale_atomic_and_legacy(tmp_path, monkeypatch):
    export, store = tmp_path / "export.json", tmp_path / "history.json"
    old = snapshot(export, ["2026-11", "2026-12"], day=11)
    # The existing dashboard format has no methodology version or explicit indices.
    export.write_text(old.model_dump_json(exclude={"validated_indices", "methodology_version", "weight_version"}))
    with pytest.raises(FileNotFoundError, match="explicitly authorize"):
        history.import_export(export, store)
    assert history.import_export(export, store, initialize=True)["changed"] == 2
    before = store.read_bytes()
    assert history.import_export(export, store)["changed"] == 0
    assert store.read_bytes() == before
    snapshot(export, ["2026-12", "2027-01"], calc_day=11, rate=2)
    assert history.import_export(export, store)["changed"] == 2
    data = history.read_history(store)
    assert sorted(data.months) == ["2026-11", "2026-12", "2027-01"]
    assert data.months["2026-11"].revision.number == 1
    revised = data.months["2026-12"]
    assert revised.revision.number == 2 and revised.superseded[0].number == 1
    assert revised.headline.monthly_pct == 2 and revised.headline.status == "provisional"
    assert all(set(record.categories) == GROUPS for record in data.months.values())
    after = store.read_bytes()

    # A mixed import with a new month before a stale one is rejected as a unit.
    older = snapshot(export, ["2027-01", "2027-02"], calc_day=9)
    older.comparisons.reverse()
    export.write_text(older.model_dump_json())
    with pytest.raises(ValueError, match="Stale"):
        history.import_export(export, store)
    assert store.read_bytes() == after

    snapshot(export, ["2027-02"], calc_day=12)
    def stop(*args):
        raise OSError("interrupted")
    monkeypatch.setattr(history.os, "replace", stop)
    with pytest.raises(OSError, match="interrupted"):
        history.import_export(export, store)
    assert store.read_bytes() == after and not list(tmp_path.glob(".history-*"))


def test_validated_36_month_index_and_compatibility(tmp_path, monkeypatch):
    export, target = tmp_path / "export.json", tmp_path / "history.json"
    periods = [str(period) for period in pd.period_range("2024-01", periods=37, freq="M")]
    snapshot(export, periods, indexed=True)
    history.import_export(export, target, review_path=review_export(export), initialize=True)
    current = history.read_history(target)
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(target))
    client = TestClient(app)
    for months in sorted(history.WINDOWS):
        for series in ("headline", "01"):
            result = history.period_result(current, periods[-1], months, series)
            assert result.monthly_or_cumulative_pct == pytest.approx(100 * (1.01**months - 1))
            assert result.status == "provisional"
            response = client.get("/api/v1/preview/history/period",
                                  params={"end": periods[-1], "months": months, "series": series})
            assert response.status_code == 200 and response.json() == result.model_dump()

    for field in ("base_period", "methodology", "methodology_version", "weight_version", "series"):
        changed = current.model_copy(deep=True)
        setattr(changed.months[periods[-2]].indices["headline"], field, "2020-01" if field == "base_period" else "other")
        assert history.period_result(changed, periods[-1], 36).reason == "incompatible_index"
    changed = current.model_copy(deep=True)
    del changed.months[periods[9]]
    assert history.period_result(changed, periods[-1], 36).missing_months == [periods[9]]
    changed = current.model_copy(deep=True)
    changed.months[periods[-1]].headline.status = "partial_window"
    assert history.period_result(changed, periods[-1], 36).status == "partial_window"
    assert history.period_result(changed, periods[-1], 1).status == "partial_window"
    assert history.period_result(current, periods[-1], 3, "08").reason == "no_validated_index"


@pytest.mark.parametrize("months", sorted(history.WINDOWS))
def test_direct_and_api_period_on_empty_history(tmp_path, monkeypatch, months):
    target = tmp_path / "empty.json"
    target.write_text(history.History().model_dump_json())
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(target))
    client = TestClient(app)
    for series in ("headline", "01"):
        missing = history.period_result(None, "2026-12", months, series)
        empty = history.period_result(history.History(), "2026-12", months, series)
        assert missing == empty
        assert empty.reason == "missing_months" and empty.monthly_or_cumulative_pct is None
        response = client.get("/api/v1/preview/history/period",
                              params={"end": "2026-12", "months": months, "series": series})
        assert response.status_code == 200 and response.json() == empty.model_dump()
    assert client.get("/api/v1/preview/history/meta").json()["available_months"] == []


@pytest.mark.parametrize("what", ["category", "index", "guarantee", "category_window", "rebase"])
def test_reject_revision_that_removes_previously_accepted_data(tmp_path, what):
    source, target = tmp_path / "export.json", tmp_path / "history.json"
    old = snapshot(source, ["2026-11"], indexed=True)
    old.archive_guarantee = "full_reconciliation"
    source.write_text(old.model_dump_json())
    history.import_export(source, target, review_path=review_export(source), initialize=True)
    baseline = target.read_bytes()
    new = snapshot(source, ["2026-11"], indexed=True, calc_day=11, rate=2)
    new.archive_guarantee = "full_reconciliation"
    if what == "category":
        new.categories["01"].historical_series[0].monthly_inflation = None
    elif what == "category_window":
        new.categories["01"].historical_series[0].calendar_window = False
    elif what == "index":
        new.validated_indices = {}
    elif what == "rebase":
        new.weight_version = "other-weights"
        for value in new.validated_indices["2026-11"].values():
            value.weight_version = new.weight_version
    else:
        new.archive_guarantee = "metadata_change_aware_preview"
    source.write_text(new.model_dump_json())
    with pytest.raises(ValueError, match="removes accepted"):
        history.import_export(source, target, review_path=review_export(source))
    assert target.read_bytes() == baseline


@pytest.mark.parametrize("field", ["series", "methodology", "methodology_version", "weight_version", "base_period"])
def test_index_review_identity_must_match_calculation_provenance(tmp_path, field):
    source, target = tmp_path / "export.json", tmp_path / "history.json"
    data = snapshot(source, ["2026-11"], indexed=True)
    with pytest.raises(ValueError, match="separate reviewed"):
        history.import_export(source, target, initialize=True)
    review = review_export(source)
    setattr(data.validated_indices["2026-11"]["01"], field, "2026-01" if field == "base_period" else "mismatch")
    source.write_text(data.model_dump_json())
    with pytest.raises(ValueError, match="exact export"):
        history.import_export(source, target, review_path=review, initialize=True)
    with pytest.raises(ValueError, match="Index identity"):
        history.import_export(source, target, review_path=review_export(source), initialize=True)
    assert not target.exists()


def test_new_index_revision_requires_fresh_review_and_replaces_level(tmp_path):
    source, target = tmp_path / "export.json", tmp_path / "history.json"
    snapshot(source, ["2026-11"], indexed=True)
    review = review_export(source)
    history.import_export(source, target, review_path=review, initialize=True)
    revised = snapshot(source, ["2026-11"], indexed=True, calc_day=11, rate=2)
    revised.validated_indices["2026-11"]["headline"].level = 102
    source.write_text(revised.model_dump_json())
    with pytest.raises(ValueError, match="exact export"):
        history.import_export(source, target, review_path=review)
    history.import_export(source, target, review_path=review_export(source))
    active = history.read_history(target).months["2026-11"]
    assert active.indices["headline"].level == 102 and active.revision.number == 2
    assert active.superseded[0].index_review.export_sha256 != active.revision.index_review.export_sha256


@pytest.mark.parametrize("failure", ["missing", "invalid", "checksum", "denied"])
def test_api_serves_last_good_explicitly_and_does_not_fall_back_when_cold(tmp_path, monkeypatch, failure):
    source, target = tmp_path / "export.json", tmp_path / "history.json"
    snapshot(source, ["2026-11"])
    history.import_export(source, target, initialize=True)
    monkeypatch.setattr(settings, "PRELIMINARY_EXPORT_PATH", str(source))
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(target))
    client = TestClient(app)
    path = "/api/v1/preview/comparisons?start=2026-11&end=2026-11"
    first = client.get(path)
    assert first.headers["X-Inflation-History-Status"] == "current"
    valid = target.read_bytes()
    if failure == "missing":
        target.unlink()
        with pytest.raises(FileNotFoundError, match="explicitly authorize"):
            history.import_export(source, target)
    elif failure == "invalid":
        target.write_text("{broken")
    elif failure == "checksum":
        edited = json.loads(valid)
        edited["months"]["2026-11"]["headline"]["monthly_pct"] = 5
        target.write_text(json.dumps(edited))
    original = history.read_history
    with monkeypatch.context() as broken:
        if failure == "denied":
            def deny(_):
                raise PermissionError("temporary permissions")
            broken.setattr(history, "read_history", deny)
        stale = client.get(path)
        assert stale.json() == first.json() and stale.headers["X-Inflation-History-Status"] == "stale"
        assert client.get("/api/v1/preview/history/meta").json()["history_status"] == "stale"
        history._last_good.pop(target)
        assert client.get(path).status_code == 503
    if failure != "denied":
        target.write_bytes(valid)
    assert history.read_history is original
    assert client.get(path).headers["X-Inflation-History-Status"] == "current"


def test_api_retains_months_after_rolling_export(tmp_path: Path, monkeypatch):
    export, store = tmp_path / "export.json", tmp_path / "history.json"
    snapshot(export, ["2026-11", "2026-12"], day=11)
    history.import_export(export, store, initialize=True)
    snapshot(export, ["2027-01"], calc_day=11)
    history.import_export(export, store)
    monkeypatch.setattr(settings, "PRELIMINARY_EXPORT_PATH", str(export))
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    client = TestClient(app)
    root = "/api/v1/preview"
    meta = client.get(root + "/history/meta").json()
    assert meta["available_months"] == ["2026-11", "2026-12", "2027-01"]
    assert meta["latest_monthly"]["current"] == "2027-01"
    rows = client.get(root + "/comparisons?start=2026-10&end=2026-12").json()
    assert [r["status"] for r in rows] == ["unavailable", "provisional", "partial_window"]
    detail = client.get(root + "/categories/01?start=2026-10&end=2027-01&month=2026-11").json()
    assert detail["base_period"] == "2026-11" and len(detail["historical_series"]) == 4
    revisions = client.get(root + "/history/revisions?start=2026-12&end=2026-12").json()
    assert [r["period"] for r in revisions] == ["2026-12"]
    assert revisions[0]["category_method"] != revisions[0]["headline_method"]
    period = client.get(root + "/history/period?end=2027-01&months=3").json()
    assert period["monthly_or_cumulative_pct"] is None and period["reason"] == "missing_months"
    assert period["incomplete_window"]
