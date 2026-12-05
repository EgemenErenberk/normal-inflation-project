"""Calculate a private, matched-basket comparison without changing publication."""

import argparse
import json
import math
from decimal import Decimal
from pathlib import Path

import pandas as pd

from .aggregate import period_change


def leaf_weights(hierarchy, weights):
    by_code = weights.set_index("code")
    sibling_totals = weights.groupby("parent_code")["weight_pct"].sum()
    effective = {"": 100.0}
    for code in sorted(by_code.index, key=len):
        row = by_code.loc[code]
        parent = row["parent_code"]
        effective[code] = effective[parent] * row["weight_pct"] / sibling_totals[parent]
    leaves = hierarchy.loc[hierarchy.level.eq("7"), ["code", "name_tr", "parent_code"]].copy()
    leaves["weight_pct"] = leaves.parent_code.map(effective) / leaves.groupby("parent_code").code.transform("size")
    if leaves["weight_pct"].isna().any() or not math.isclose(leaves.weight_pct.sum(), 100):
        raise ValueError("COICOP leaf weights do not cover the reference basket")
    return leaves


def compare(items, products, leaves, previous, current):
    code = "sub_category_number"
    counts = products.groupby(["period", code]).agg(
        observed_series=("valid", "size"), valid_series=("valid", "sum"),
    )
    return compare_from_counts(items, counts, leaves, previous, current)


def compare_from_counts(items, counts, leaves, previous, current):
    code = "sub_category_number"
    fields = ["index", "comparable", "is_complete", "link_ok", "n_matched", "n_outliers", "n_prev", "n_products"]
    report = leaves.set_index("code").copy()
    for label, month in (("previous", previous), ("current", current)):
        metrics = items.loc[items.period.eq(month)].set_index(code)[fields]
        history = counts.loc[counts.index.get_level_values("period") == month]
        metrics = metrics.join(history.droplevel("period"), how="outer")
        report = report.join(metrics.add_prefix(f"{label}_"), how="outer")
    if not report.index.is_unique:
        raise ValueError("Expected a unique item index for each period")
    for label in ("previous", "current"):
        value = report[f"{label}_index"]
        report[f"{label}_available"] = value.gt(0) & value.lt(math.inf)
        report[f"{label}_calculable"] = report[f"{label}_available"] & report[f"{label}_comparable"].eq(True)

    common = report.previous_calculable & report.current_calculable & report.current_link_ok.eq(True)
    report["included"] = common & report.weight_pct.notna()
    report["relative"] = (report.current_index / report.previous_index).where(report.included)

    def reason(row):
        if pd.isna(row.weight_pct):
            return "weight_unmapped"
        for label in ("previous", "current"):
            if pd.isna(row[f"{label}_observed_series"]):
                return f"{label}_no_engine_price_rows"
            if row[f"{label}_valid_series"] == 0:
                return f"{label}_insufficient_observation_days"
        if pd.notna(row.current_link_ok) and not row.current_link_ok:
            return "link_failed_with_outliers" if row.current_n_outliers > 0 else "insufficient_product_matches"
        if not row.previous_calculable or not row.current_calculable:
            return "noncomparable_or_invalid_index"
        return ""

    report["reason"] = report.apply(lambda row: "" if row.included else reason(row), axis=1)
    report["group"] = report.index.str[:2]
    return report.sort_values("weight_pct", ascending=False)


def summarize(report):
    selected = report.loc[report.included]
    total = math.fsum(report.weight_pct.dropna())
    common = math.fsum(selected.weight_pct)
    weighted_relative = math.fsum(selected.weight_pct * selected.relative) / common if common else None
    return {
        "basket_weight_pct": total,
        "previous_month_weight_pct": math.fsum(report.loc[report.previous_available, "weight_pct"].dropna()),
        "current_month_weight_pct": math.fsum(report.loc[report.current_available, "weight_pct"].dropna()),
        "previous_weight_pct": math.fsum(report.loc[report.previous_calculable, "weight_pct"].dropna()),
        "current_weight_pct": math.fsum(report.loc[report.current_calculable, "weight_pct"].dropna()),
        "common_weight_pct": common,
        "common_share_of_group_pct": 100 * common / total if total else None,
        "common_items": len(selected),
        "monthly_pct": period_change(weighted_relative, 1) if weighted_relative is not None else None,
        "annual_pct": None,
    }


def check_item(report, products, previous, current, settings):
    eligible = report.loc[report.included & report.current_n_matched.gt(0)]
    for code in eligible.index:
        item = products.loc[products.sub_category_number.eq(code) & products.valid]
        left = item.loc[item.period.eq(previous), ["key", "price"]].rename(columns={"price": "previous_price"})
        right = item.loc[item.period.eq(current), ["key", "price"]]
        if left.key.duplicated().any() or right.key.duplicated().any():
            continue
        pairs = left.merge(right, on="key", validate="one_to_one")
        log_ratios = [math.log(new / old) for new, old in zip(pairs.price, pairs.previous_price)]
        retained = [value for value in log_ratios if abs(value) <= math.log(settings["band"])]
        denominator = len(left) if settings["link_base"] == "prev" else max(len(left), len(right))
        required = max(1, math.ceil(settings["link_share"] * denominator))
        if len(retained) != report.at[code, "current_n_matched"] or len(retained) < required:
            raise ValueError(f"Independent matching or outlier check failed for {code}")
        independent = math.exp(math.fsum(retained) / len(retained))
        engine = report.at[code, "relative"]
        if not math.isclose(independent, engine, rel_tol=1e-10):
            raise ValueError(f"Independent Jevons check failed for {code}")
        return {"code": code, "pairs": len(retained), "outliers_excluded": len(pairs) - len(retained),
                "required_pairs": required, "price_relative": independent, "engine_relative": engine}
    return None


def check_total(report, result):
    covered = report.loc[report.included]
    if covered.empty:
        return None
    weights = [Decimal(str(value)) for value in covered.weight_pct]
    changes = [Decimal(str(relative)) - 1 for relative in covered.relative]
    total = sum(weights)
    monthly = 100 * sum(weight * change for weight, change in zip(weights, changes)) / total
    if not math.isclose(float(total), result["common_weight_pct"], abs_tol=1e-10) or not math.isclose(
        float(monthly), result["monthly_pct"], abs_tol=1e-10
    ):
        raise ValueError("Independent common-weight calculation differs from the summary")
    return {"common_weight_pct": float(total), "monthly_pct": float(monthly)}


def read_coverage_audit(path, period, expected_groups):
    queries = json.loads((path / "queries.json").read_text(encoding="utf-8"))
    start, end = period.start_time, (period + 1).start_time
    expected = list(pd.date_range(start, end, inclusive="left"))
    successful = {code: [] for code in expected_groups}
    for interval in queries["intervals"]:
        code = interval["group"]
        if code in successful and interval["status"] == "ok":
            successful[code].extend(pd.date_range(interval["start"], interval["end_exclusive"], inclusive="left"))
    sources = pd.read_csv(path / "sources.csv", dtype={"group": str})
    sources = sources.loc[sources.group.isin(expected_groups)]
    last = sources["last_day"].loc[sources["last_day"].notna()]
    if any(not start <= pd.Timestamp(day) < end for day in last):
        raise ValueError("Source coverage audit does not describe the selected month")
    return {
        "calendar_verified": all(sorted(days) == expected for days in successful.values()),
        "sources_at_month_end": int(sources.timing.eq("month_end").sum()),
        "early_daily_sources": int(sources.timing.eq("early_daily").sum()),
        "uncertain_sources": int(sources.timing.eq("uncertain").sum()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--previous", default="2026-10", type=lambda v: pd.Period(v, freq="M"))
    parser.add_argument("--current", default="2026-11", type=lambda v: pd.Period(v, freq="M"))
    parser.add_argument("--observed-through", type=lambda v: pd.Timestamp(v).date())
    parser.add_argument("--coverage", type=Path, help="Directory of the current month's daily coverage audit")
    args = parser.parse_args()
    if args.current != args.previous + 1:
        parser.error("Specify two consecutive periods")
    from contextlib import closing
    import sqlite3
    from tempfile import TemporaryDirectory
    from .publication_metadata import category_settings, metadata
    from .publication_stats import ProductStore
    from ..services.publish_inflation import inputs, read_items, save_comparison

    hierarchy, weights = inputs()
    leaves = leaf_weights(hierarchy, weights)
    source_meta, info = metadata(args.engine)
    settings = category_settings(info)
    previous, current = str(args.previous), str(args.current)
    audit = read_coverage_audit(args.coverage, args.current, set(leaves.code.str[:2])) if args.coverage else None
    source_groups = source_meta["source_groups"]
    if args.observed_through and args.observed_through.strftime("%Y-%m") != current:
        parser.error("Observed-through evidence must be within the selected month")
    paths = sorted((args.engine / "product_prices_month").glob("division=*.parquet"))
    if not paths:
        parser.error("No monthly product artifacts")
    with TemporaryDirectory() as scratch, closing(sqlite3.connect(Path(scratch) / "products.sqlite")) as db:
        store = ProductStore(db, 384 * 2**20)
        store.load(paths, first=previous, last=current, batch_rows=8192, disk_check=lambda: None)
        stats = store.statistics()
        report, groups, result = store.comparison(stats, read_items(args.engine, settings.reference), leaves,
                                                  previous, current, settings, source_groups, audit=audit,
                                                  observed_through=args.observed_through.isoformat() if args.observed_through else None)
    save_comparison(args.out, report, groups, result)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
