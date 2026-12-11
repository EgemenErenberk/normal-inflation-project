"""Aggregate monthly item indices into the 2026 COICOP basket."""

import argparse
import math
from pathlib import Path

import pandas as pd

from .aggregate import period_change, weighted_index


def build_monthly_basket(items, hierarchy, weights):
    """Return monthly indices and coverage for every weighted node and the basket.

    Items without individual weights share their five-digit parent's weight
    equally. Incomplete or noncomparable baskets produce coverage only.
    """
    if items.duplicated(["period", "sub_category_number"]).any():
        raise ValueError("Expected one item index per COICOP code and month")

    item_groups = hierarchy.loc[
        hierarchy["level"].astype(str).eq("7")
    ].groupby("parent_code")["code"].agg(list).to_dict()
    shares = weights.set_index("code")["weight_pct"].astype(float)
    children = weights.assign(parent_code=weights["parent_code"].fillna("")).groupby(
        "parent_code"
    )["code"].agg(list).to_dict()
    weighted_codes = sorted(shares.index, key=len, reverse=True)
    periods = pd.PeriodIndex(items["period"], freq="M")
    rows = []
    previous = {}

    grouped = {period: month for period, month in items.assign(period=periods).groupby("period")}
    calendar = pd.period_range(periods.min(), periods.max(), freq="M") if len(periods) else []
    for period in calendar:
        month = grouped.get(period, items.iloc[:0])
        valid = month.loc[
            month["comparable"].eq(True)
            & month["is_complete"].eq(True)
            & month["index"].map(math.isfinite)
            & month["index"].gt(0)
        ].set_index("sub_category_number")["index"].to_dict()
        results = {}
        for code in [*weighted_codes, ""]:
            if len(code) == 5:
                codes = item_groups.get(code, [])
                values = [valid.get(item) for item in codes]
                child_weights = [1] * len(codes)
                coverage = [float(value is not None) for value in values]
            else:
                codes = children.get(code, [])
                values = [results[child][0] for child in codes]
                child_weights = [shares[child] for child in codes]
                coverage = [results[child][1] for child in codes]

            total = math.fsum(child_weights)
            available = [
                (value, weight) for value, weight in zip(values, child_weights)
                if weight > 0
            ]
            covered = (
                math.fsum(weight * fraction for weight, fraction in zip(child_weights, coverage)) / total
                if total else 0.0
            )
            index = None
            if available and all(value is not None for value, _ in available):
                index = weighted_index(
                    [value for value, _ in available],
                    [weight / total for _, weight in available],
                )
                previous[code, period] = index
            results[code] = index, covered

            monthly = previous.get((code, period - 1))
            annual = previous.get((code, period - 12))
            rows.append({
                "period": str(period),
                "code": code or "headline",
                "index": index,
                "coverage_pct": covered * 100,
                "monthly": period_change(index, monthly) if index is not None and monthly is not None else None,
                "annual": period_change(index, annual) if index is not None and annual is not None else None,
            })
    return pd.DataFrame(rows, columns=["period", "code", "index", "coverage_pct", "monthly", "annual"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=Path, required=True, help="item_index_month Parquet directory")
    parser.add_argument("--out", type=Path, required=True, help="Output Parquet file")
    parser.add_argument("--base", default="2026-02", help="Base used by the item-index run")
    args = parser.parse_args()
    data = Path(__file__).resolve().parents[3] / "data"
    hierarchy = pd.read_csv(data / "coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    weights = pd.read_csv(data / "weights" / "2026_weights.csv", dtype=str, keep_default_na=False)
    items = pd.read_parquet(args.items)
    if not items.loc[items["comparable"].eq(True), "ref_period"].eq(args.base).all():
        parser.error("--base does not match the comparable item-index rows")
    basket = build_monthly_basket(items, hierarchy, weights)
    basket["base_period"] = args.base
    basket["input_groups"] = ",".join(sorted(set(items["sub_category_number"].str[:2])))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    basket.to_parquet(args.out, index=False)


if __name__ == "__main__":
    main()
