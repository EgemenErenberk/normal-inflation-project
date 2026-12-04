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
    fields = ["index", "comparable", "is_complete", "link_ok", "n_matched", "n_outliers", "n_prev", "n_products"]
    counts = products.groupby(["period", code]).agg(
        observed_series=("valid", "size"), valid_series=("valid", "sum"),
    )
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
    data = Path(__file__).resolve().parents[3] / "data"
    hierarchy = pd.read_csv(data / "coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    weights = pd.read_csv(data / "weights" / "2026_weights.csv", dtype={"code": str, "parent_code": str}, keep_default_na=False)
    metadata = json.loads((args.engine / "groups.json").read_text(encoding="utf-8"))
    run_settings = json.loads((args.engine / "index_run_info.json").read_text(encoding="utf-8"))["settings"]
    previous, current = str(args.previous), str(args.current)
    leaves = leaf_weights(hierarchy, weights)
    items = pd.read_parquet(args.engine / "item_index_month")
    if not items.loc[items.comparable, "ref_period"].eq(previous).all():
        parser.error("The engine run must use the previous month as the reference")
    products = pd.read_parquet(args.engine / "product_prices_month", filters=[("period", "in", [previous, current])])
    report = compare(items, products, leaves, previous, current)
    common = report.loc[report.included]
    used = products.loc[products.period.eq(current) & products.valid & ~products.is_outlier
                        & products.relative.notna() & products.sub_category_number.isin(common.index)]
    if not used.groupby("sub_category_number").size().reindex(common.index, fill_value=0).eq(common.current_n_matched).all():
        raise ValueError("Retained product series do not match the item link counts")
    independent_item = check_item(report, products, previous, current, run_settings)
    report["jevons_relative"] = report["relative"]
    squared_means = used.relative.pow(2).groupby(used.sub_category_number).mean()
    report["relative"] = report.index.to_series().map(squared_means.pow(0.5))
    result = summarize(report)
    report["contribution_pp"] = (100 * report.weight_pct * (report.relative - 1) / result["common_weight_pct"]
                                 if result["common_weight_pct"] else float("nan"))
    source_groups = metadata["source_groups"]
    expected_groups = set(weights.loc[weights["parent_code"].eq(""), "code"])
    audit = read_coverage_audit(args.coverage, args.current, expected_groups) if args.coverage else None
    groups = [dict(group=group, contribution_pp=math.fsum(rows.contribution_pp.dropna()), **summarize(rows))
              for group, rows in report.groupby("group") if group in expected_groups]
    if result["monthly_pct"] is not None and not math.isclose(
        math.fsum(row["contribution_pp"] for row in groups), result["monthly_pct"], abs_tol=1e-10
    ):
        raise ValueError("Group contributions do not reproduce the monthly result")
    missing_groups = [
        {"code": row["group"], "missing_weight_pct": row["basket_weight_pct"] - row["common_weight_pct"]}
        for row in groups if not math.isclose(row["basket_weight_pct"], row["common_weight_pct"], abs_tol=1e-10)
    ]
    source_failures = {code: "not_requested" for code in expected_groups - source_groups.keys()}
    source_failures.update({code: state["status"] for code, state in source_groups.items()
                            if state["status"] not in {"ok", "no_classified_prices"}})
    month_end = args.current.end_time.date()
    dates = [state.get("last_observed_by_month", {}).get(current) for state in source_groups.values()]
    actual = max(filter(None, dates), default=None)
    if actual is None and args.observed_through is not None:
        actual = args.observed_through.isoformat()
    partial = not actual or actual < month_end.isoformat() or source_failures or (audit is not None and not audit["calendar_verified"])
    result.update(previous=previous, current=current, observed_through=actual, source_failures=source_failures,
                  status="partial_window" if partial else "provisional",
                  excluded_items=int((~report.included).sum()), missing_groups=missing_groups, source_audit=audit,
                  tracked_product_series=int(used.key.nunique()) if not common.empty else None,
                  engine_month_complete=bool(report.included.any() and report.loc[report.included, "current_is_complete"].eq(True).all()),
                  method="root_mean_square",
                  independent_item_check=independent_item,
                  independent_total_check=check_total(report, result))
    args.out.mkdir(parents=True, exist_ok=True)
    report.to_csv(args.out / "items.csv", encoding="utf-8-sig")
    report.loc[~report.included].to_csv(args.out / "excluded.csv", encoding="utf-8-sig")
    pd.DataFrame(groups).to_csv(args.out / "groups.csv", index=False, encoding="utf-8-sig")
    (args.out / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
