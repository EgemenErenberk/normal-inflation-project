import math

import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.main import app
from backend.app.services.category_inflation import CategoryItem
from backend.app.services import preliminary_history as history
from backend.app.services.jevons_headline import enrich_export, reconcile
from backend.app.services.preliminary_index_policy import headline_level
from test_preliminary_index_policy import approve, dump, result


def test_elementary_formulas_and_eligible_observations():
    from sqlite3 import connect

    from backend.app.engine.publication_stats import ProductStore

    ratios = (0.8, 1.25)
    with connect(":memory:") as connection:
        store = ProductStore(connection, 1024**2)
        connection.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?)", [
            ("2026-12", "0111393", str(index), valid, ratio, outlier, 10)
            for index, (valid, ratio, outlier) in enumerate([
                (1, ratios[0], 0), (1, ratios[1], 0), (0, 1.3, 0), (1, 1.8, 1), (1, None, 0),
            ])
        ])
        row = store.statistics().iloc[0]
    jevons, rms = math.exp(row["mean"]), math.sqrt(row.squares)
    assert row["size"] == 2
    assert jevons == pytest.approx(math.sqrt(math.prod(ratios)))
    assert rms == pytest.approx(math.sqrt((0.8**2 + 1.25**2) / 2))
    assert rms >= jevons
    assert jevons * math.exp(math.fsum(math.log(1 / x) for x in ratios) / len(ratios)) == pytest.approx(1)


def test_enrich_legacy_history_and_serve_independent_chains(tmp_path, monkeypatch):
    source, active, rms_path, jevons_path = (tmp_path / name for name in ("export", "history", "rms", "jevons"))
    exported = result(source, ["2026-11", "2026-12"], rate=3, day=11, closed={"2026-11"})
    for comparison in exported.comparisons:
        for code, group in exported.categories.items():
            category = next(row for row in group.historical_series if row.current_period == comparison.current)
            items = [{"code": item, "weight": weight, "monthly": 0.5 if code == "01" else 2, "name": item, "reason": None}
                     for item, weight in comparison.link_evidence.included_weights.items() if item.startswith(code)]
            category.items = [CategoryItem.model_validate(item) for item in items]
            category.monthly_inflation = items[0]["monthly"] if items else None
            category.comparable_item_count = len(items)
            category.common_coverage = 100 if items else 0
    dump(source, exported)
    history.import_export(source, active, initialize=True)
    original = active.read_bytes()
    rms_policy = approve()
    existing = headline_level(history.read_history(active), "2026-12", rms_policy)
    enrich_export(exported)
    earlier, current = [row.jevons for row in exported.comparisons]
    assert earlier.monthly_pct == pytest.approx((45 * 0.5 + 30 * 2) / 75)
    assert current.monthly_pct == pytest.approx((45 * 0.5 + 35 * 2) / 80)
    dump(source, exported)
    with pytest.raises(ValueError, match="Stale"):
        history.import_export(source, active)
    assert active.read_bytes() == original
    assert history.import_export(source, active, enrich_jevons=True)["changed"] == 2
    assert history.import_export(source, active, enrich_jevons=True)["changed"] == 0
    new = history.read_history(active)
    assert headline_level(new, "2026-12", rms_policy).level == existing.level
    assert new.months["2026-12"].superseded[0].digest == existing.revision.digest
    jevons_policy = rms_policy.model_copy(update={"method": "jevons",
                                                "contract_sha256": current.link_evidence.contract_sha256})
    dump(rms_path, rms_policy)
    dump(jevons_path, jevons_policy)
    monkeypatch.setattr(settings, "PRELIMINARY_HISTORY_PATH", str(active))
    monkeypatch.setattr(settings, "PRELIMINARY_HEADLINE_POLICY_PATH", str(rms_path))
    monkeypatch.setattr(settings, "PRELIMINARY_JEVONS_POLICY_PATH", str(jevons_path))
    with TestClient(app) as client:
        base, closed, provisional, gap = client.get(
            "/api/v1/preview/history/research-series?start=2026-10&end=2027-01"
        ).json()
        assert base["primary"]["level"] == base["alternative"]["level"] == 100
        assert closed["primary"]["status"] == "accepted_closed"
        assert closed["primary"]["observation_status"] == "closed"
        assert provisional["primary"]["method"] == "jevons"
        assert provisional["primary"]["status"] == "provisional"
        assert provisional["primary"]["level"] == pytest.approx(100 * (1 + earlier.monthly_pct / 100)
                                                                * (1 + current.monthly_pct / 100))
        assert provisional["alternative"]["level"] == existing.level
        assert gap["primary"]["level"] is None and gap["alternative"]["level"] is None
        legacy = client.get("/api/v1/preview/comparisons?start=2026-12&end=2026-12").json()[0]
        assert legacy["method"] == "root_mean_square" and legacy["monthly_pct"] == 3
        assert legacy["jevons"]["monthly_pct"] == current.monthly_pct
        monthly = client.get("/api/v1/preview/history/period?end=2026-12&method=jevons").json()
        assert monthly["monthly_or_cumulative_pct"] == current.monthly_pct
        jevons_path.write_text("invalid policy", encoding="utf-8")
        isolated = client.get("/api/v1/preview/history/research-series?start=2026-12&end=2026-12").json()[0]
        assert isolated["primary"]["level"] is None and isolated["primary"]["reason"] == "policy_unreadable"
        assert isolated["alternative"]["level"] == existing.level
    group = new.months["2026-12"].categories["01"]
    result_ = reconcile({"0111393": (45, 1.005)}, {"01": group.model_copy(update={"monthly_inflation": 5})}, lambda _: None)
    assert result_.unavailable_reason == "category_reconciliation_failed"
