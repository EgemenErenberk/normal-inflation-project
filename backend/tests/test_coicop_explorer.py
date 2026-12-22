import math
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.main import app
from backend.app.services import coicop_explorer as explorer, preliminary_history
from backend.app.services.category_inflation import CategoryItem
from backend.app.services.preliminary_inflation import JevonsComparison

from test_preliminary_history import snapshot


RATES = {"0111311": 0, "0114111": 1.25, "0114201": -2.25, "0112214": None,
         "0722201": 4, "0722101": 10}
EXCLUDED = "0722101"


def publish(source, store, months, *, calc_day=10, evidence=True, drift=False, scale=1, initialize=True,
            reference_matches=True, recoveries=None):
    export = snapshot(source, months, day=11, calc_day=calc_day)
    digest, allocation, _ = explorer.reference_weights()
    export.weight_version = digest if reference_matches else "b" * 64
    export.weight_year = 2026
    members = {code: allocation[code] for code, rate in RATES.items() if rate is not None and code != EXCLUDED}
    total = math.fsum(members.values())
    expected = math.fsum(RATES[code] * weight * scale for code, weight in members.items()) / total
    for comparison in export.comparisons:
        comparison.provisional_ingestion_recoveries = recoveries
        comparison.common_items = len(members)
        comparison.common_coverage_pct = total
        if evidence:
            comparison.jevons = JevonsComparison(monthly_pct=expected + int(drift), link_evidence={
                "contract_sha256": "a" * 64, "observation_start": export.observation_start,
                "total_weight": 100, "included_weights": members, "checked_monthly_pct": expected,
                "complete_after_days": 7,
            })
    export.provisional_ingestion_recoveries = recoveries
    for division, series in export.categories.items():
        for category in series.historical_series:
            category.items = [
                CategoryItem(code=code, name=code, weight=weight,
                             monthly=RATES[code] * scale if RATES.get(code) is not None else None,
                             reason="missing_link" if RATES.get(code) is None else None)
                for code, weight in allocation.items() if code.startswith(division)
            ]
            category.contribution_pp = 123  # Legacy RMS field must never feed this API.
    source.write_text(export.model_dump_json(), encoding="utf-8")
    preliminary_history.import_export(source, store, initialize=initialize)
    return expected, members


@pytest.fixture
def publication(tmp_path, monkeypatch):
    source, store = tmp_path / "export.json", tmp_path / "history.json"
    expected, members = publish(source, store, ["2026-10", "2026-12"])
    monkeypatch.setattr(settings, "PRELIMINARY_ROLLOVER_ROOT", "")
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(store))
    return source, store, expected, members


def test_reconciliation_across_all_levels(publication):
    _, store, expected, members = publication
    record = preliminary_history.read_history(store).months["2026-12"]
    nodes, children, _, _ = explorer.reference()
    results = explorer.rollups(record)
    for parent, codes in children.items():
        contribution = math.fsum(results[code]["contribution_pp"] or 0 for code in codes)
        assert contribution == pytest.approx((results[parent]["contribution_pp"] or 0) if parent else expected, abs=1e-10)
    assert {int(row["level"]) for row in nodes.values()} == {2, 3, 4, 5, 7}
    _, allocation, official = explorer.reference_weights()
    food = results["01"]
    food_weight = math.fsum(weight for code, weight in members.items() if code.startswith("01"))
    assert food["coverage_pct"] == pytest.approx(100 * food_weight / food["allocated_basket_weight_pct"])
    assert food["normalized_contribution_weight_pct"] == pytest.approx(100 * food_weight / sum(members.values()))
    assert food["official_weight_pct"] == official["01"]
    bread = results["0111311"]
    assert bread["monthly_inflation_pct"] == bread["contribution_pp"] == 0
    assert bread["official_weight_pct"] is None and bread["allocated_basket_weight_pct"] == allocation["0111311"]
    assert results["0114201"]["contribution_pp"] < 0
    assert results["0112214"]["monthly_inflation_pct"] is None
    assert results["0112214"]["contribution_pp"] is None
    assert results[EXCLUDED]["monthly_inflation_pct"] == 10
    assert results[EXCLUDED]["rate_basis"] == "published_category_items"
    assert results[EXCLUDED]["contribution_pp"] is None


@pytest.mark.parametrize("evidence,drift,reason", [
    (False, False, "missing_jevons_evidence"),
    (True, True, "jevons_reconciliation_failed"),
])
def test_unavailable_contributions(tmp_path, evidence, drift, reason):
    store = tmp_path / "history.json"
    publish(tmp_path / "export.json", store, ["2026-12"], evidence=evidence, drift=drift)
    row = explorer.rollups(preliminary_history.read_history(store).months["2026-12"])["0114201"]
    assert row["monthly_inflation_pct"] == -2.25
    assert row["rate_basis"] == "published_category_items"
    assert row["contribution_pp"] is None and row["contribution_unavailable_reason"] == reason


def test_unknown_weight_identity_and_recovery_provenance(tmp_path):
    from backend.app.services.preliminary_inflation import ProvisionalIngestionRecovery

    store = tmp_path / "history.json"
    recovery = ProvisionalIngestionRecovery(schema_name="s88", failed_run_id="40", recovery_run_id="41",
                                            provenance="subsequent_completed_success")
    publish(tmp_path / "export.json", store, ["2026-12"], reference_matches=False, recoveries=[recovery])
    record = preliminary_history.read_history(store).months["2026-12"]
    row = explorer.node("01", "2026-12", record)
    assert row["allocated_basket_weight_pct"] > 0
    assert row["official_weight_pct"] is None
    assert row["weight_source"] == "published_item_weights" and row["weight_identity"] == "b" * 64
    assert row["contribution_pp"] is not None
    assert row["provisional"] and row["provisional_ingestion_recoveries"] == [recovery]


def test_unmapped_published_item_blocks_reconciliation_but_preserves_known_rates(publication):
    _, store, _, _ = publication
    record = preliminary_history.read_history(store).months["2026-12"].model_copy(deep=True)
    record.categories["08"].items.append(
        CategoryItem(code="0812003", name="Unmapped legacy item", weight=1, monthly=1, reason=None)
    )
    rows = explorer.collect(record)
    assert rows["0114111"]["monthly_inflation_pct"] == 1.25
    assert rows["0114111"]["rate_basis"] == "published_category_items"
    assert rows["0114111"]["contribution_pp"] is None
    assert rows["0114111"]["contribution_unavailable_reason"] == "jevons_reconciliation_failed"


def test_routes_history_search_and_revision(publication):
    source, store, _, _ = publication
    prefix = "/api/v1/preview/coicop"
    params = {"period": "2026-12"}
    with TestClient(app) as client:
        roots = client.get(prefix, params=params)
        assert roots.status_code == 200 and len(roots.json()) == 13
        assert roots.headers["X-Inflation-History-Status"] == "current"
        food = client.get(f"{prefix}/01", params=params).json()
        assert all(child["parent_code"] == "01" and child["level"] == 3 for child in food["children"])
        bread = client.get(f"{prefix}/0111311", params=params).json()
        assert not bread["children"]
        assert [ref["code"] for ref in bread["node"]["breadcrumbs"]] == ["01", "011", "0111", "01113", "0111311"]
        for query in ("EKMEK", "bread", "süt", "semi-skimmed", "0722201"):
            assert client.get(f"{prefix}/search", params={**params, "q": query}).json()
        ranked = client.get(f"{prefix}/contributions", params=params).json()
        assert ranked["positive"][0]["code"] == "0722201"
        assert ranked["negative"][0]["code"] == "0114201"
        assert all(row["code"] != EXCLUDED for row in ranked["positive"])
        url = f"{prefix}/0722201/history?start=2026-10&end=2026-12"
        first, gap, latest = client.get(url).json()
        assert first["monthly_inflation_pct"] == latest["monthly_inflation_pct"] == 4
        assert gap["monthly_inflation_pct"] is None and gap["revision"] is None
        assert latest["provisional"] is True
        publish(source, store, ["2026-12"], calc_day=12, scale=2, initialize=False)
        first_new, _, latest_new = client.get(url).json()
        assert first_new == first
        assert latest_new["revision"] == 2 and latest_new["revision_digest"] != latest["revision_digest"]
        assert latest_new["monthly_inflation_pct"] == 8
        assert client.get(f"{prefix}/bad", params=params).status_code == 404
        assert client.get(prefix, params={"period": "2026-13"}).status_code == 422
        assert client.get(f"{prefix}/0111311/history?start=2023-12&end=2026-12").status_code == 422
        missing = client.get(f"{prefix}/contributions?period=2026-11").json()
        assert missing == {"period": "2026-11", "positive": [], "negative": [],
                           "contribution_unavailable_reason": "missing_publication"}
        assert client.get("/api/v1/preview/categories/01?start=2026-10&end=2026-12").status_code == 200
        assert client.get("/api/v1/reference/coicop").status_code == 200


def test_full_hierarchy_fixture_benchmark(publication):
    _, store, _, _ = publication
    record = preliminary_history.read_history(store).months["2026-12"]
    started = perf_counter()
    for _ in range(30):
        result = explorer.collect(record)
    cold = (perf_counter() - started) / 30
    cached = explorer.rollups(record)
    started = perf_counter()
    for _ in range(1000):
        assert explorer.rollups(record) is cached
    warm = (perf_counter() - started) / 1000
    print(f"COICOP fixture: {sum(len(group.items) for group in record.categories.values())} items, "
          f"{len(result)} nodes, {cold * 1000:.3f} ms uncached, {warm * 1e6:.3f} us cached")
    assert result == cached


def test_explorer_routes_are_read_only(publication, monkeypatch):
    from sqlalchemy import event
    from backend.app.database import engine

    _, store, _, _ = publication
    original = (store.read_bytes(), store.stat().st_mtime_ns)

    def unexpected(*args, **kwargs):
        pytest.fail("Explorer attempted to open a database connection or write publication history")

    monkeypatch.setattr(preliminary_history.os, "replace", unexpected)
    with TestClient(app) as client:
        event.listen(engine, "do_connect", unexpected)
        event.listen(engine, "checkout", unexpected)
        try:
            prefix = "/api/v1/preview/coicop"
            for route in (
                "?period=2026-12", "/0111311?period=2026-12",
                "/search?period=2026-12&q=bread", "/contributions?period=2026-12",
                "/0111311/history?start=2026-10&end=2026-12",
            ):
                assert client.get(prefix + route).status_code == 200
        finally:
            event.remove(engine, "checkout", unexpected)
            event.remove(engine, "do_connect", unexpected)
    assert (store.read_bytes(), store.stat().st_mtime_ns) == original
