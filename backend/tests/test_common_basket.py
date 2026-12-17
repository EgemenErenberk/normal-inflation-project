import pandas as pd
import pytest

from backend.app.engine.common_basket import check_total, compare, leaf_weights, summarize


@pytest.mark.parametrize(("index", "monthly"), [(110, 10), (100, 0)])
def test_common_basket_uses_same_weights_and_requires_valid_link(index, monthly):
    hierarchy = pd.DataFrame([
        {"code": code, "name_tr": code, "level": "7", "parent_code": "01111"}
        for code in ("0111111", "0111112", "0111113")
    ])
    weights = pd.DataFrame([
        ("01", "", 100), ("011", "01", 100), ("0111", "011", 100), ("01111", "0111", 100),
    ], columns=["code", "parent_code", "weight_pct"])
    items = pd.DataFrame([
        ("2026-10", "0111111", 100, True),
        ("2026-10", "0111112", 100, True),
        ("2026-10", "0111113", 100, True),
        ("2026-11", "0111111", index, True),
        ("2026-11", "0111112", 150, False),
    ], columns=["period", "sub_category_number", "index", "link_ok"]).assign(
        comparable=True, is_complete=True, n_matched=1, n_outliers=0, n_prev=1, n_products=1
    )
    products = items[["period", "sub_category_number"]].assign(valid=True)
    result = compare(items, products, leaf_weights(hierarchy, weights), "2026-10", "2026-11")
    summary = summarize(result)
    assert summary["common_items"] == 1
    assert summary["common_weight_pct"] == pytest.approx(100 / 3)
    assert summary["monthly_pct"] == pytest.approx(monthly)
    assert summary["annual_pct"] is None
    assert result.at["0111112", "reason"] == "insufficient_product_matches"
    assert result.at["0111113", "reason"] == "current_no_engine_price_rows"
    assert check_total(result, summary)["monthly_pct"] == pytest.approx(monthly)
    items.loc[items.period.eq("2026-11"), "link_ok"] = False
    empty = summarize(compare(items, products, leaf_weights(hierarchy, weights), "2026-10", "2026-11"))
    assert empty["common_weight_pct"] == 0
    assert empty["monthly_pct"] is None
