"""Publication regressions using the real bounded product engine."""
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import math
from threading import Event

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings as api_settings
from backend.app.engine import bounded_product_index, category_index, common_basket, product_index
from backend.app.engine.publication_metadata import metadata, resolve_version
from backend.app.main import app
from backend.app.services import publish_inflation as publication
from backend.app.services.incremental_index import UNIT, exclusive
from backend.app.services.publication_paths import pinned

BASE = "2026-11"


def make_engine(root, base=BASE, scale=1.0):
    data = root / "inputs" / "source-01"
    reference = pd.Period(base, freq="M")
    calculation = product_index.Settings(reference=base, periods=("month",))
    months = [reference - 1, reference, reference + 1]
    for division, item in (("01", "0111393"), ("08", "0812002")):
        parts = []
        for offset, month in enumerate(months):
            days = [month.start_time.date().replace(day=day) for day in range(1, 9)] + [month.end_time.date()]
            for day in days:
                path = data / division / day.isoformat() / "prices.parquet"
                path.parent.mkdir(parents=True)
                pd.DataFrame({
                    "price": [10.0 * (1.1 * scale)**offset, 10.0 * (1.3 * scale)**offset],
                    "date": [day, day], "product_name": ["Model A", "Model B"], "source_id": "store",
                    "store": "store", "category": "01", "sub_category_number": item, "in_index": True,
                }).to_parquet(path, index=False)
                parts.append((day, path))
        bounded_product_index.build(root, UNIT, settings=calculation, out_dir=root, divisions=[division], input_files=parts)
    state = {"format": 1, "status": "complete", "window": {"base": base, "from": str(months[0].start_time.date()),
              "until": str(months[-1].end_time.date())},
             "configuration": {"methodology": product_index.__version__, "settings": asdict(calculation)},
             "coverage": {"scope": "source_subset", "sources": {"01": {"status": "ok"}}}}
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return root


@pytest.fixture()
def engine(tmp_path):
    return make_engine(tmp_path / "engine")


def publish(engine, root, **kwargs):
    return publication.publish(engine, root, allow_partial=True, scratch_mib=16, disk_mib=64, batch_rows=3, **kwargs)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("base", ["2026-11", "2026-02"])
def test_reference_and_legacy_equivalence(tmp_path, base):
    engine = make_engine(tmp_path / "legacy-copy", base)
    root = tmp_path / "published"
    with pytest.raises(ValueError, match="all successful source"):
        publication.publish(engine, root, scratch_mib=16, disk_mib=64)
    result = publish(engine, root)
    active = resolve_version(root)
    later = str(pd.Period(base) + 1)
    summary = load(active / "preliminary" / base / "summary.json")
    assert result["comparisons"] == [base, later]
    assert summary["source_failures"]["08"] == "not_requested"
    assert summary["status"] == "partial_window"
    assert summary["tracked_product_series"] == 2 and summary["common_items"] == 2
    assert summary["monthly_pct"] == pytest.approx((math.sqrt((1.1**2 + 1.3**2) / 2) - 1) * 100, abs=1e-12)
    assert summary["independent_total_check"]["monthly_pct"] == pytest.approx(summary["monthly_pct"])
    categories = load(active / "category-inflation.json")
    row = next(row for row in categories["01"]["historical_series"] if row["current_period"] == base)
    assert row["monthly_inflation"] == pytest.approx((math.sqrt(1.1 * 1.3) - 1) * 100, abs=1e-12)
    assert row["price_index"] is None and row["annual_inflation"] is None
    assert pd.read_parquet(active / "basket.parquet").base_period.unique().tolist() == [base]

    hierarchy, weights = publication.inputs()
    leaves = common_basket.leaf_weights(hierarchy, weights)
    stats = pd.read_parquet(engine / "product_prices_month")
    items = pd.read_parquet(engine / "item_index_month")
    legacy_report = common_basket.compare(items, stats, leaves, base, later)
    valid = stats.loc[stats.period.eq(later) & stats.valid & ~stats.is_outlier & stats.relative.notna()]
    legacy_report["relative"] = legacy_report.index.map(valid.relative.pow(2).groupby(valid.sub_category_number).mean().pow(.5))
    expected = common_basket.summarize(legacy_report)
    actual = load(active / "preliminary" / later / "summary.json")
    assert actual["monthly_pct"] == pytest.approx(expected["monthly_pct"], abs=1e-12)
    context, cfg = category_index.read_engine(engine)
    legacy_category = dict(category_index.results_from_engine(stats, context, cfg, leaves.set_index("code"), hierarchy.set_index("code").name_tr.to_dict()))
    assert categories["01"]["historical_series"][-1] == legacy_category["01"] | {
        "base_eligible": False, "price_index": None, "cumulative_inflation": None, "annual_inflation": None,
    }

    groups, info = metadata(engine)
    (engine / "state.json").unlink()
    (engine / "groups.json").write_text(json.dumps(groups), encoding="utf-8")
    (engine / "index_run_info.json").write_text(json.dumps(info), encoding="utf-8")
    publish(engine, tmp_path / "legacy-publication")
    legacy_active = resolve_version(tmp_path / "legacy-publication")
    assert load(legacy_active / "category-inflation.json") == categories


def test_api_retention_failure_and_rollback(engine, tmp_path, monkeypatch):
    root = tmp_path / "published"
    first = publish(engine, root, keep=2)["version"]
    monkeypatch.setattr(api_settings, "PUBLICATION_ROOT", str(root))
    with TestClient(app) as client:
        endpoint = "/api/v1/inflation/categories/01?start=2026-10&end=2026-11&month=2026-11"
        initial = client.get(endpoint)
        assert initial.status_code == 200 and initial.headers["X-Inflation-Generation"] == first
        assert initial.json()["base_period"] == BASE
        with exclusive(root), pytest.raises(RuntimeError, match="lock"):
            publish(engine, root)
        with pytest.raises(OSError, match="capacity"):
            publication.publish(engine, root, disk_mib=1)
        assert resolve_version(root).name == first
        changed_engine = make_engine(tmp_path / "correction", scale=1.05)
        second = publish(changed_engine, root, keep=2)["version"]
        changed = client.get(endpoint)
        assert changed.headers["X-Inflation-Generation"] == second
        assert changed.json()["current"]["monthly_inflation"] != initial.json()["current"]["monthly_inflation"]
        generation = {"X-Inflation-Generation": first}
        for path in ("/api/v1/inflation?start=2026-10&end=2026-11",
                     "/api/v1/inflation/preliminary?start=2026-10&end=2026-11", endpoint):
            response = client.get(path, headers=generation)
            assert response.status_code == 200 and response.headers["X-Inflation-Generation"] == first
        publication.rollback(root, first)
        reverted = client.get(endpoint)
        assert reverted.headers["X-Inflation-Generation"] == first and reverted.json() == initial.json()
        collecting = Event()
        retain = publication.retain

        def observe_retention(*args):
            collecting.set()
            retain(*args)

        monkeypatch.setattr(publication, "retain", observe_retention)
        with ThreadPoolExecutor(max_workers=1) as executor:
            with pinned(root, first) as old:
                future = executor.submit(publish, engine, root, keep=2)
                assert collecting.wait(20)
                assert (old / "category-inflation.json").is_file()
            third = future.result(timeout=20)["version"]
        assert resolve_version(root).name == third
        assert len(list((root / "versions").iterdir())) == 2
        assert client.get(endpoint, headers=generation).status_code == 409


def test_corrupt_product_does_not_publish(engine, tmp_path):
    root = tmp_path / "published"
    first = publish(engine, root)["version"]
    path = engine / "product_prices_month" / "division=01.parquet"
    rows = pd.read_parquet(path)
    mask = rows.period.eq(BASE) & rows.relative.notna()
    rows.loc[mask, "relative"] *= 1.02
    rows.to_parquet(path, index=False)
    with pytest.raises(ValueError, match="relative disagrees"):
        publish(engine, root)
    assert resolve_version(root).name == first


