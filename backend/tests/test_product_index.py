"""Tests for backend/app/engine/product_index.py (task 3.4, spec v0.5).

Synthetic pipeline outputs are written to a temporary folder. Tests that need
Neslihan's unit script look for it in INFLATION_UNIT_SCRIPT, by default
../unit_normalization_2026_EN.py (the workspace folder), and are skipped otherwise.
"""
import math
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from backend.app.engine import product_index as pi

UNIT_SCRIPT = os.environ.get("INFLATION_UNIT_SCRIPT", "../unit_normalization_2026_EN.py")
needs_units = pytest.mark.skipif(not Path(UNIT_SCRIPT).exists(), reason="unit script not available")


def write_days(root: Path, rows: list[dict]) -> Path:
    """rows: dicts with date, product_name, price and optional source/item/category."""
    df = pd.DataFrame(rows)
    df["source_id"] = df.get("source_id", pd.Series("01_Food/StoreA", index=df.index)).fillna("01_Food/StoreA")
    df["store"] = df["source_id"].str.split("/").str[-1]
    df["category"] = df.get("category", pd.Series("01", index=df.index)).fillna("01")
    df["sub_category_number"] = df.get("sub_category_number", pd.Series("0111101", index=df.index)).fillna("0111101")
    df["in_index"] = True
    df["product_id"] = df["source_id"] + "::" + df["product_name"]
    for d, g in df.groupby("date"):
        f = root / "prices" / f"date={d}"
        f.mkdir(parents=True, exist_ok=True)
        g.assign(date=pd.Timestamp(d)).to_parquet(f / "part-0.parquet", index=False)
    return root


def every_day(first: date, last: date):
    d = first
    while d <= last:
        yield d
        d += timedelta(days=1)


def monthly(root, products, months, **extra):
    """products: {name: [price per month]} -> one price per day, constant inside each month."""
    rows = []
    for name, prices in products.items():
        for (y, m), p in zip(months, prices):
            if p is None:
                continue
            first = date(y, m, 1)
            last = (pd.Timestamp(first) + pd.offsets.MonthEnd(0)).date()
            for d in every_day(first, last):
                rows.append({"date": d.isoformat(), "product_name": name, "price": p, **extra})
    return write_days(root, rows)


def run(root, unit=None, **kw):
    s = pi.Settings(periods=("month",), **kw)
    return pi.build(root, unit, settings=s, write=False)["results"]["month"]


FEB_APR = [(2026, 2), (2026, 3), (2026, 4)]


def test_vehicle_listings_cannot_enter_petrol_or_diesel_indices(tmp_path):
    rows = []
    for day in every_day(date(2026, 2, 1), date(2026, 3, 31)):
        for code in ("0722101", "0722201", "0711104"):
            rows.append({
                "date": day.isoformat(), "product_name": f"listing {code}", "price": 500_000,
                "source_id": "07_Transport/VehiclePrices/Arabam", "category": "07",
                "sub_category_number": code,
            })
        rows.append({
            "date": day.isoformat(), "product_name": "Petrol 95", "price": 45,
            "source_id": "07_Transport/FuelAndTariffs/Opet", "category": "07",
            "sub_category_number": "0722201",
        })
    products = run(write_days(tmp_path, rows))["product_prices"]
    assert set(zip(products["source_id"], products["sub_category_number"])) == {
        ("07_Transport/VehiclePrices/Arabam", "0711104"),
        ("07_Transport/FuelAndTariffs/Opet", "0722201"),
    }


def test_same_source_and_name_remain_separate_across_items(tmp_path):
    rows = []
    for item, march_price in (("0111101", 110), ("0111102", 125)):
        for day in every_day(date(2026, 2, 1), date(2026, 3, 31)):
            rows.append({
                "date": day.isoformat(), "product_name": "same label",
                "sub_category_number": item, "price": 100 if day.month == 2 else march_price,
            })
    items = run(write_days(tmp_path, rows))["item_index"]
    march = items.loc[items.period.eq("2026-03")].set_index("sub_category_number")
    assert march["index"].to_dict() == pytest.approx({"0111101": 110, "0111102": 125})


def test_jevons_link_matches_note_example(tmp_path):
    # two shoe models with relatives 1.10 and 1.21 -> 115.37 (Neslihan's note, point 1)
    monthly(tmp_path, {"model a": [100, 110], "model b": [100, 121]}, FEB_APR[:2])
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-02", "index"] == pytest.approx(100)
    assert idx.loc["2026-03", "index"] == pytest.approx(100 * math.sqrt(1.10 * 1.21), abs=1e-6)
    assert round(idx.loc["2026-03", "index"], 2) == 115.37


def test_chaining_and_change_from_levels(tmp_path):
    monthly(tmp_path, {"x": [100, 103, 105]}, FEB_APR)
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-04", "index"] == pytest.approx(105)
    assert idx.loc["2026-04", "change_prev"] == pytest.approx((105 / 103 - 1) * 100)   # 1.94 %


def test_new_product_enters_after_two_months_without_moving_index(tmp_path):
    monthly(tmp_path, {"a": [100, 100, 100], "b": [None, 50, 60]}, FEB_APR)
    idx = run(tmp_path, link_share=0.0)["item_index"].set_index("period")
    assert idx.loc["2026-03", "index"] == pytest.approx(100)          # b is new, not matched
    assert idx.loc["2026-03", "n_new"] == 1
    assert idx.loc["2026-04", "index"] == pytest.approx(100 * math.sqrt(1.2))


def test_link_break_starts_new_non_comparable_segment(tmp_path):
    # 10 products in Feb, only 1 of them still there in Mar together with 9 new ones -> 10 % < 30 %
    feb = {f"p{i}": [100, None] for i in range(1, 10)}
    feb["p0"] = [100, 110]
    mar_new = {f"n{i}": [None, 50] for i in range(9)}
    monthly(tmp_path, {**feb, **mar_new}, FEB_APR[:2])
    idx = run(tmp_path)["item_index"].set_index("period")
    assert not idx.loc["2026-03", "link_ok"]
    assert idx.loc["2026-03", "index"] == pytest.approx(100)
    assert idx.loc["2026-03", "segment"] == 2
    assert not idx.loc["2026-03", "comparable"]
    assert idx.loc["2026-02", "comparable"]


def test_item_starting_late_is_not_comparable(tmp_path):
    monthly(tmp_path, {"fee": [None, 10, 11]}, FEB_APR, sub_category_number="1262101",
            category="12", source_id="12_Insurance/Bank")
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-03", "ref_period"] == "2026-03"
    assert not idx.loc["2026-03", "comparable"]
    assert idx.loc["2026-04", "index"] == pytest.approx(110)


def test_outlier_left_out_of_link(tmp_path):
    monthly(tmp_path, {"a": [100, 105], "b": [100, 105], "c": [100, 1000]}, FEB_APR[:2])
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-03", "n_outliers"] == 1
    assert idx.loc["2026-03", "index"] == pytest.approx(105)


def test_month_needs_five_observed_days(tmp_path):
    rows = [{"date": d.isoformat(), "product_name": "a", "price": 10}
            for d in every_day(date(2026, 2, 1), date(2026, 2, 28))]
    rows += [{"date": f"2026-03-0{i}", "product_name": "a", "price": 12} for i in (1, 2, 3)]
    write_days(tmp_path, rows)
    pp = run(tmp_path)["product_prices"].set_index("period")
    assert not pp.loc["2026-03", "valid"]          # 3 observed days < 5


def test_geometric_mean_of_daily_prices(tmp_path):
    rows = [{"date": f"2026-02-{d:02d}", "product_name": "a", "price": p}
            for d, p in [(2, 10), (3, 40), (4, 10), (5, 40), (6, 10), (9, 40)]]
    write_days(tmp_path, rows)
    pp = run(tmp_path)["product_prices"].set_index("period")
    assert pp.loc["2026-02", "price"] == pytest.approx(20)       # sqrt(10*40), not 25


def test_carry_forward_flags_filled_days(tmp_path):
    rows = [{"date": "2026-02-02", "product_name": "a", "price": 10},
            {"date": "2026-02-05", "product_name": "a", "price": 12},
            {"date": "2026-02-20", "product_name": "a", "price": 12},
            {"date": "2026-02-28", "product_name": "b", "price": 1}]
    write_days(tmp_path, rows)
    s = pi.Settings(periods=("day",))
    pp = pi.build(tmp_path, settings=s, write=False)["results"]["day"]["product_prices"]
    a = pp[pp["key"].str.endswith("::a")].set_index("period")
    assert a.loc["2026-02-03", "days_filled"] == 1 and a.loc["2026-02-03", "price"] == pytest.approx(10)
    assert "2026-02-13" not in a.index        # gap of 14 days: not filled beyond 7 days
    assert "2026-02-12" in a.index and "2026-02-27" in a.index


def test_fuel_query_date_removed_and_hotel_lead_time_kept(tmp_path):
    rows = []
    for d in every_day(date(2026, 2, 1), date(2026, 3, 31)):
        q = d.isoformat()
        ci = (d + timedelta(days=10)).isoformat()
        rows.append({"date": q, "product_name": f"EPDK | il kodu 34 | X AS | Otogaz | TL/litre | sorgu tarihi: {q}",
                     "price": 20 if d.month == 2 else 22, "source_id": "07_Transport/EPDK",
                     "sub_category_number": "0722101", "category": "07"})
        rows.append({"date": q, "product_name": f"Otel A | Izmir | Oda | check-in {ci}, 1 night, 2 adults",
                     "price": 1000 if d.month == 2 else 1100, "source_id": "11_Restaurants/Enuygun",
                     "sub_category_number": "1121101", "category": "11"})
    write_days(tmp_path, rows)
    res = run(tmp_path)
    keys = res["product_prices"]["key"].unique()
    assert len(keys) == 2                                            # one product each, not one per day
    assert any("check in +10d 1 night" in k for k in keys)        # lead time in place of the date
    idx = res["item_index"].set_index(["sub_category_number", "period"])
    assert idx.loc[("0722101", "2026-03"), "index"] == pytest.approx(110)
    assert idx.loc[("1121101", "2026-03"), "index"] == pytest.approx(110)


def test_is_complete_waits_seven_days(tmp_path):
    rows = [{"date": d.isoformat(), "product_name": "a", "price": 10}
            for d in every_day(date(2026, 2, 1), date(2026, 3, 5))]
    write_days(tmp_path, rows)
    idx = run(tmp_path)["item_index"].set_index("period")
    assert not idx.loc["2026-02", "is_complete"]       # data ends 5 March < 28 Feb + 7 days
    rows += [{"date": "2026-03-07", "product_name": "a", "price": 10}]
    write_days(tmp_path, rows)
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-02", "is_complete"]


@needs_units
def test_package_change_continues_on_unit_price(tmp_path):
    unit = UNIT_SCRIPT
    monthly(tmp_path, {"Süt 1 L": [30, None], "Süt 900 ml": [None, 30]}, FEB_APR[:2])
    res = run(tmp_path, unit)
    keys = res["product_prices"]["key"].unique()
    assert len(keys) == 1                                            # same product, unit price
    idx = res["item_index"].set_index("period")
    assert idx.loc["2026-03", "index"] == pytest.approx(100 / 0.9)   # +11.1 %: shrinkflation shows


@needs_units
def test_two_sizes_sold_together_stay_separate(tmp_path):
    monthly(tmp_path, {"Pirinç 500 g": [20, 21], "Pirinç 1 kg": [35, 35]}, FEB_APR[:2])
    res = run(tmp_path, UNIT_SCRIPT)
    assert res["product_prices"]["key"].nunique() == 2


@needs_units
def test_unit_and_shelf_prices_never_mixed(tmp_path):
    monthly(tmp_path, {"Deterjan 2 kg": [100, 100], "Deterjan büyük boy": [100, 120]}, FEB_APR[:2])
    pp = run(tmp_path, UNIT_SCRIPT)["product_prices"]
    assert set(pp["price_basis"]) == {"unit", "shelf"}
    assert pp.groupby("key")["price_basis"].nunique().max() == 1


# ----------------------------------------------------------------- v0.2.0: metrics and v0.6 options
def test_links_broken_counts_segment_restarts(tmp_path):
    feb = {f"p{i}": [100, None] for i in range(1, 10)}
    feb["p0"] = [100, 110]
    monthly(tmp_path, {**feb, **{f"n{i}": [None, 50] for i in range(9)}}, FEB_APR[:2])
    info = pi.build(tmp_path, settings=pi.Settings(periods=("month",)), write=False)["info"]
    assert info["periods"]["month"]["links_broken"] == 1


def test_new_source_with_one_month_is_not_monthly(tmp_path):
    # 3 days of data in its only month: a new source, not a monthly one
    rows = [{"date": f"2026-03-{d:02d}", "product_name": "a", "price": 10, "source_id": "01_Food/Getir"}
            for d in (28, 29, 30)]
    rows += [{"date": d.isoformat(), "product_name": "b", "price": 5}
             for d in every_day(date(2026, 2, 1), date(2026, 3, 31))]
    write_days(tmp_path, rows)
    info = pi.build(tmp_path, settings=pi.Settings(periods=("month",)), write=False)["info"]
    assert "01_Food/Getir" not in info["monthly_sources"]
    pp = run(tmp_path)["product_prices"]
    assert not pp[pp["source_id"] == "01_Food/Getir"]["valid"].any()        # 3 days < 5


def test_link_base_prev_keeps_chain_when_new_products_arrive(tmp_path):
    # 4 products continue (+10 %), 20 new ones arrive with a new source: 4/24 < 30 % but 4/4 = 100 %
    prods = {f"a{i}": [100, 110] for i in range(4)}
    prods.update({f"n{i}": [None, 50] for i in range(20)})
    monthly(tmp_path, prods, FEB_APR[:2])
    assert not run(tmp_path)["item_index"].set_index("period").loc["2026-03", "link_ok"]
    idx = run(tmp_path, link_base="prev")["item_index"].set_index("period")
    assert idx.loc["2026-03", "link_ok"] and idx.loc["2026-03", "comparable"]
    assert idx.loc["2026-03", "index"] == pytest.approx(110)


MAY_AUG = [(2026, m) for m in range(2, 9)]


def collection_gap(tmp_path):
    # 10 products Feb-May and Aug; June: 1 product only, July: nothing (collection gap)
    prods = {f"a{i}": [100, 100, 100, 110, None, None, 121] for i in range(10)}
    prods["a0"] = [100, 100, 100, 110, 115, None, 121]
    return monthly(tmp_path, prods, MAY_AUG)


def test_without_bridge_gap_starts_new_segment(tmp_path):
    collection_gap(tmp_path)
    idx = run(tmp_path)["item_index"].set_index("period")
    assert idx.loc["2026-06", "segment"] == 2 and not idx.loc["2026-08", "comparable"]


def test_bridge_links_may_to_august_over_the_gap(tmp_path):
    collection_gap(tmp_path)
    idx = run(tmp_path, bridge_days=92)["item_index"].set_index("period")
    assert idx.loc["2026-06", "gap"] and math.isnan(idx.loc["2026-06", "index"])
    assert "2026-07" not in idx.index
    assert idx.loc["2026-08", "bridged_from"] == "2026-05"
    assert idx.loc["2026-08", "n_matched"] == 10 and idx.loc["2026-08", "n_prev"] == 10
    assert idx.loc["2026-08", "index"] == pytest.approx(121)
    assert idx.loc["2026-08", "comparable"] and (idx["segment"] == 1).all()
    assert idx.loc["2026-08", "change_prev"] == pytest.approx(10)          # change since May


def test_bridge_too_long_starts_new_segment(tmp_path):
    collection_gap(tmp_path)
    idx = run(tmp_path, bridge_days=40)["item_index"].set_index("period")   # 1 month: no bridge
    assert idx.loc["2026-06", "segment"] == 2 and not idx["gap"].any()
    assert idx.loc["2026-08", "segment"] == 3 and not idx.loc["2026-08", "comparable"]
