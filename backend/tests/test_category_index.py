import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.engine.category_index import attach_indices, results_from_engine
from backend.app.engine.common_basket import leaf_weights
from backend.app.engine.product_index import Settings
from backend.app.main import app


def test_category_weights_divide_only_among_comparable_items():
    hierarchy = pd.DataFrame([
        ("0111101", "A", "01111", "7"),
        ("0111102", "B", "01111", "7"),
        ("0111103", "C", "01111", "7"),
        ("0211101", "D", "02111", "7"),
    ], columns=["code", "name_tr", "parent_code", "level"])
    weights = pd.DataFrame([
        ("01", "", 60), ("02", "", 40), ("01111", "01", 60), ("02111", "02", 40),
    ], columns=["code", "parent_code", "weight_pct"])
    leaves = leaf_weights(hierarchy, weights).set_index("code")
    assert leaves.weight_pct.tolist() == [20, 20, 20, 40]
    data = pd.DataFrame([
        ("2026-10", "a1", "0111101", True, None, False),
        ("2026-10", "a2", "0111101", True, None, False),
        ("2026-10", "b", "0111102", True, None, False),
        ("2026-10", "c", "0111103", True, None, False),
        ("2026-10", "d", "0211101", True, None, False),
        ("2026-11", "a1", "0111101", True, 1.21, False),
        ("2026-11", "a2", "0111101", True, 1.0, False),
        ("2026-11", "b", "0111102", True, 0.96, False),
        ("2026-11", "c", "0111103", True, 2.0, True),
        ("2026-11", "d", "0211101", True, 0.8, False),
    ], columns=["period", "key", "sub_category_number", "valid", "relative", "is_outlier"])
    context = {"first": "2026-10-01", "last": "2026-11-30", "calculated": None,
               "window_known": True, "wait": 7, "failures": [], "sources": {}}
    rows = {(div, row["current_period"]): row for div, row in results_from_engine(data, context, Settings(), leaves)}
    food = rows["01", "2026-11"]
    assert food["monthly_inflation"] == pytest.approx(3)
    assert food["common_coverage"] == pytest.approx(200 / 3)
    assert food["current_period_coverage"] == 100
    assert food["comparable_item_count"] == 2 and food["comparable_product_count"] == 3
    assert food["excluded_item_count"] == 1
    assert food["items"][-1]["reason"] == "outliers_below_match_threshold"
    assert food["calculation_status"] == "preliminary"
    assert rows["02", "2026-11"]["monthly_inflation"] == pytest.approx(-20)
    assert rows["01", "2026-10"]["monthly_inflation"] is None
    duplicated = pd.concat([data, data.iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="Duplicate monthly product series"):
        list(results_from_engine(duplicated, context, Settings(), leaves))


def test_index_chain_does_not_cross_a_missing_link():
    rows = [
        {"current_period": "2026-02", "base_eligible": True, "monthly_inflation": None, "window_complete": True},
        {"current_period": "2026-03", "base_eligible": False, "monthly_inflation": 5, "window_complete": True},
        {"current_period": "2026-05", "base_eligible": False, "monthly_inflation": 2, "window_complete": True},
    ]
    attach_indices(rows)
    assert rows[0]["price_index"] == 100
    assert rows[1]["price_index"] == 105
    assert rows[1]["annual_inflation"] is None
    assert rows[2]["price_index"] is None


def test_annual_change_needs_twelve_consecutive_completed_links():
    calendar = pd.period_range("2026-02", "2027-03", freq="M")
    rows = [{"current_period": str(month), "base_eligible": i == 0,
             "monthly_inflation": 1, "window_complete": i < 13}
            for i, month in enumerate(calendar)]
    attach_indices(rows)
    assert rows[11]["annual_inflation"] is None
    assert rows[12]["annual_inflation"] == pytest.approx(100 * (1.01 ** 12 - 1))
    assert rows[13]["price_index"] is None


def test_category_summary_and_detail_api(tmp_path, monkeypatch):
    artifact = tmp_path / "categories.json"
    current = {
        "previous_period": "2026-10", "current_period": "2026-11", "monthly_inflation": 0,
        "calculation_status": "partial_coverage", "calendar_window": True, "common_coverage": 80,
        "items": [{"code": "0111101", "name": "A", "weight": 1, "monthly": 0, "reason": None}],
    }
    december = {"previous_period": "2026-11", "current_period": "2026-12", "monthly_inflation": 2,
                "calculation_status": "preliminary", "calendar_window": False}
    artifact.write_text(json.dumps({"01": {"historical_series": [current]}, "02": {"historical_series": [december]}}))
    monkeypatch.setattr(settings, "CATEGORY_INDEX_PATH", str(artifact))
    client = TestClient(app)
    url = "/api/v1/inflation/categories"
    dates = {"start": "2026-10", "end": "2026-12"}
    response = client.get(url, params=dates)
    assert response.status_code == 200
    categories = response.json()
    assert len(categories) == 13
    assert categories[0]["current"]["monthly_inflation"] == 0
    assert categories[1]["current"]["current_period"] == "2026-11"
    assert "items" not in categories[0]["current"]
    assert categories[0]["historical_series"][-1]["monthly_inflation"] is None
    assert categories[-1]["current"]["calculation_status"] == "unavailable"
    assert client.get(url, params={**dates, "month": "2026-12"}).json()[0]["current"]["monthly_inflation"] is None
    assert client.get(url + "/01", params=dates).json()["current"]["items"][0]["monthly"] == 0
    assert client.get(url + "/14", params=dates).status_code == 404
    assert client.get(url, params={**dates, "month": "2026-09"}).status_code == 422

