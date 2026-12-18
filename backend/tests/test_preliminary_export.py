from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.engine.publication_metadata import GROUPS, metadata
from backend.app.main import app
from backend.app.services import incremental_index as engine, observation_archive as archive, preliminary_export
from test_change_aware_archive import catalog, update


def test_preview_weight_provenance_matches_loaded_bytes_and_rejects_other_years(tmp_path, monkeypatch):
    source = tmp_path / "weights.csv"
    raw = preliminary_export.WEIGHT_PATH.read_bytes() + b"\n"
    source.write_bytes(raw)
    monkeypatch.setattr(preliminary_export, "WEIGHT_PATH", source)
    window = {"from": "2026-10-01", "until": "2026-12-11"}
    _, weights, identified = preliminary_export.preview_references(window)
    assert set(weights.year) == {2026} and identified == sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="inside the 2026"):
        preliminary_export.preview_references(window | {"until": "2027-01-01"})
    source.write_bytes(raw.replace(b",2026,", b",2025,"))
    with pytest.raises(ValueError, match="requires the 2026"):
        preliminary_export.preview_references(window)


@pytest.fixture()
def committed(tmp_path, catalog):
    values, prices, *_ = catalog
    for _, row in values["runs"]:
        row.update(started_at="2020-01-01T00:00:00Z", finished_at="2020-01-01T01:00:00Z")
    templates = {row["source_id"]: row for row in prices}
    prices[:] = [dict(row, date=date(2026, month, day), price=row["price"] * (1.01 ** (month - 10)))
                 for row in templates.values() for month in (10, 11, 12)
                 for day in [*range(1, 10), 30 if month != 12 else 11]]
    cutoff = date(2026, 12, 11)
    root = tmp_path / "state"
    archived = update(root, until=cutoff, sources=GROUPS)
    provider = archive.engine_provider(root, "current", "2026-11", cutoff, allow_change_aware_preview=True)
    calculated = engine.reconcile(root, provider, base="2026-11", until=cutoff, scratch_mib=16, disk_mib=64)
    return root, calculated["version"], archived["version"], tmp_path / "preview" / "dashboard.json"


def test_daily_december_provisional_publication_preserves_closed_november(committed, catalog, tmp_path, monkeypatch):
    from backend.app.services import daily_research, preliminary_history as history, preliminary_rollover as rollover
    from test_preliminary_index_policy import approve
    from test_preliminary_rollover import dump

    state, engine_version, _, active_path = committed
    active = preliminary_export.export(state, engine_version, active_path, scratch_mib=16, min_free_mib=0)
    history_path = tmp_path / "history.json"
    history.import_export(active_path, history_path, initialize=True)
    november = history.read_history(history_path).months["2026-11"]
    assert november.revision.headline_closed is True
    assert history.read_history(history_path).months["2026-12"].revision.headline_closed is False
    for method, env, evidence in (
        ("root_mean_square", "PRELIMINARY_HEADLINE_POLICY_PATH", active.comparisons[0].link_evidence),
        ("jevons", "PRELIMINARY_JEVONS_POLICY_PATH", active.comparisons[0].jevons.link_evidence),
    ):
        path = tmp_path / method
        dump(path, approve().model_copy(update={"method": method, "contract_sha256": evidence.contract_sha256,
                                               "weight_sha256": active.weight_version, "min_coverage_pct": 1e-8,
                                               "min_shared_weight_pct": 1e-8, "min_items": 1}))
        monkeypatch.setenv(env, str(path))
    values, prices, *_ = catalog
    now = datetime.now(timezone.utc)
    for identifier, status, hours in [(43, "failed", 6), (44, "success", 4)]:
        values["runs"].append(("public", dict(id=identifier, status=status, data_date="2026-12-12",
                                             started_at=(now - timedelta(hours=hours)).isoformat(),
                                             finished_at=(now - timedelta(hours=hours - 1)).isoformat())))
    cutoff = date(2026, 12, 12)
    prices.extend(dict(row, date=cutoff) for row in list(prices) if row["date"] == date(2026, 12, 11))
    candidate = tmp_path / "candidate.json"

    def export_current():
        update(state, until=cutoff, sources=GROUPS, recovery_mode="provisional")
        provider = archive.engine_provider(state, "current", "2026-11", cutoff, allow_change_aware_preview=True)
        calculated = engine.reconcile(state, provider, base="2026-11", until=cutoff, scratch_mib=16, disk_mib=64)
        return preliminary_export.export(state, calculated["version"], candidate, comparison_month="2026-12",
                                         scratch_mib=16, min_free_mib=0)

    scoped = export_current()
    assert [row.current for row in scoped.comparisons] == ["2026-12"]
    with pytest.raises(ValueError, match="explicitly scoped"):
        preliminary_export.export(state, scoped.engine_version, tmp_path / "unscoped.json",
                                  scratch_mib=16, min_free_mib=0)
    with pytest.raises(ValueError, match="explicit publication opt-in"):
        daily_research.verify_candidate(candidate, history_path)
    daily_research.verify_candidate(candidate, history_path, recovery_mode="provisional")
    bundle = tmp_path / "rollover"
    args = dict(active_export=active_path, active_history=history_path, active_state=state, next_export=candidate,
                next_state=state, as_of=cutoff, min_free_mib=0, database_only_readiness=True, recovery_mode="provisional")
    rollover.publish_preliminary(bundle, **args)
    current_path, current_history = rollover.activation_paths(bundle)
    months = history.read_history(current_history).months
    assert months["2026-11"] == november
    december = months["2026-12"]
    assert december.headline.provisional_ingestion_recoveries[0].failed_run_id == "43"
    assert december.headline.observation_cutoff == cutoff

    # Replaying a recovered schema is not permission to revise accepted November prices.
    next_day = date(2026, 12, 13)
    for row in prices:
        if row["date"] == date(2026, 11, 1) and row["category"] == "01":
            row["price"] *= 1.001
    values["runs"].append(("public", dict(values["runs"][-1][1], id=45, data_date="2026-11-01")))
    cutoff = next_day
    export_current()
    with pytest.raises(ValueError, match="Historical revisions require explicit review"):
        rollover.publish_preliminary(bundle, **(args | {"as_of": cutoff}))
    assert rollover.activation_paths(bundle) == (current_path, current_history)


def test_committed_export_api_and_last_good(committed, monkeypatch):
    root, version, archived, output = committed
    with pytest.raises(ValueError, match="ineligible"):
        metadata(root / "versions" / version)
    payload = preliminary_export.export(root, version, output, batch_rows=3, scratch_mib=16, min_free_mib=0)
    assert payload.archive_version == archived and payload.engine_version == version
    nov, dec = payload.comparisons
    assert (nov.previous, nov.current, nov.status) == ("2026-10", "2026-11", "provisional")
    assert (dec.previous, dec.current, dec.status) == ("2026-11", "2026-12", "partial_window")
    assert nov.monthly_pct == pytest.approx(1) and dec.monthly_pct == pytest.approx(1)
    assert nov.jevons.monthly_pct == pytest.approx(nov.monthly_pct)
    assert dec.jevons.monthly_pct == pytest.approx(dec.monthly_pct)
    assert dec.observed_through == date(2026, 12, 11)
    assert dec.tracked_product_series > 0 and sum(dec.exclusion_reasons.values()) == dec.excluded_items
    assert dec.annual_pct is None and dec.previous_period_coverage is None
    assert set(payload.categories) == GROUPS
    assert all(row.price_index is None and row.annual_inflation is None
               for group in payload.categories.values() for row in group.historical_series)
    scoped = preliminary_export.export(root, version, output.with_name("current.json"), batch_rows=3,
                                       scratch_mib=16, min_free_mib=0, comparison_month="2026-12")
    assert scoped.comparisons == [dec]
    monkeypatch.setattr(settings, "PRELIMINARY_EXPORT_PATH", str(output))
    client = TestClient(app)
    assert client.get("/api/v1/preview/meta").json()["archive_version"] == archived
    params = {"start": "2026-10", "end": "2026-12"}
    rows = client.get("/api/v1/preview/comparisons", params=params).json()
    assert rows[0]["monthly_pct"] is None and rows[-1]["tracked_product_series"] == dec.tracked_product_series
    assert len(client.get("/api/v1/preview/categories", params=params).json()) == 13
    detail = client.get("/api/v1/preview/categories/01", params=params).json()
    assert detail["current"]["current_period"] == "2026-12" and detail["current"]["items"]

    original = output.read_bytes()
    with monkeypatch.context() as invalid:
        def fail(*args):
            raise ValueError("Independent matching check failed")

        invalid.setattr(preliminary_export.ProductStore, "validate_links", fail)
        with pytest.raises(ValueError, match="Independent"):
            preliminary_export.export(root, version, output, scratch_mib=16, min_free_mib=0)
    with monkeypatch.context() as interrupted:
        def stop(*args):
            raise OSError("activation interrupted")

        interrupted.setattr(preliminary_export.os, "replace", stop)
        with pytest.raises(OSError, match="interrupted"):
            preliminary_export.export(root, version, output, scratch_mib=16, min_free_mib=0)
    assert output.read_bytes() == original and not list(output.parent.glob(".preliminary-*"))

    path = root / "versions" / version / "state.json"
    manifest = preliminary_export.read_json(path)
    manifest["coverage"]["archive"]["version"] = "0" * 32
    engine.checkpoint(path, manifest)
    with pytest.raises(FileNotFoundError):
        preliminary_export.export(root, version, output, scratch_mib=16, min_free_mib=0)
    assert output.read_bytes() == original


def test_missing_and_malformed_export(tmp_path: Path, monkeypatch):
    output = tmp_path / "missing.json"
    monkeypatch.setattr(settings, "PRELIMINARY_EXPORT_PATH", str(output))
    client = TestClient(app)
    assert client.get("/api/v1/preview/meta").json() is None
    path = "/api/v1/preview/comparisons?start=2026-10&end=2026-11"
    assert client.get(path).json()[-1]["status"] == "unavailable"
    output.write_text("invalid", encoding="utf-8")
    assert client.get(path).status_code == 503
