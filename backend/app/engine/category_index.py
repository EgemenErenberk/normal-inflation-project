"""Materialize division statistics from the existing monthly product engine outputs."""

import argparse
from contextlib import closing
import sqlite3
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import numpy as np
import pandas as pd

from .common_basket import leaf_weights
from .product_index import link_passes
from .publication_metadata import GROUPS, category_settings, metadata as engine_metadata

ROOT = Path(__file__).resolve().parents[3]
BASE = "2026-02"


def as_month(value):
    return pd.Period(value, freq="M")


def read_engine(path, audit=None):
    metadata, info = engine_metadata(path)
    return observation_context(metadata, info, audit)


def observation_context(metadata, info, audit=None):
    sources = metadata["source_groups"]
    audit_failures = set()
    if audit is not None:
        audited_month = metadata["until"][:7]
        source_days = pd.read_csv(audit / "sources.csv", dtype={"group": str}).dropna(subset=["first_day", "last_day"])
        if any(not source_days[field].str.startswith(audited_month).all() for field in ("first_day", "last_day")):
            raise ValueError("Source observation dates do not match the audited month")
        queries = json.loads((audit / "queries.json").read_text(encoding="utf-8"))
        audit_failures = {entry["group"] for entry in queries["intervals"] if entry["status"] != "ok"}
        for group, rows in source_days.groupby("group"):
            source = sources.setdefault(group, {"status": "not_requested"})
            source.setdefault("first_observed_by_month", {})[audited_month] = rows.first_day.min()
            source.setdefault("last_observed_by_month", {})[audited_month] = rows.last_day.max()
    failures = sorted((GROUPS - sources.keys()) | {code for code, source in sources.items()
                      if source["status"] not in {"ok", "no_classified_prices"}})
    window_known = "until" in metadata and sources.keys() == GROUPS
    context = {
        "first": metadata.get("from", info["first_day"]), "last": metadata.get("until", info["last_day"]),
        "calculated": info["run_at"], "failures": failures, "window_known": window_known,
        "sources": sources, "wait": info["settings"]["complete_after_days"], "audit_failures": audit_failures,
        "observations": metadata.get("canonical_observations", sources),
    }
    settings = category_settings(info)
    return context, settings


def month_counts(product_rows, month):
    return product_rows.loc[month] if month in product_rows.index.get_level_values(0) else pd.Series(dtype="int64")


def results_from_engine(products, context, settings, leaves, names=None):
    names = names or {}
    code = "sub_category_number"
    observed = products.groupby(["period", code]).size()
    counts = products.loc[products.valid].groupby(["period", code]).size()
    outlier_counts = products.loc[products.valid & products.is_outlier].groupby(["period", code]).size()
    rates = products.relative
    retained = products.loc[products.valid & ~products.is_outlier & rates.gt(0) & np.isfinite(rates),
                            ["period", code, "key", "relative"]].copy()
    if products.duplicated(["period", code, "key"]).any():
        raise ValueError("Duplicate monthly product series in an expenditure item")
    retained["log_relative"] = np.log(retained.relative)
    links = retained.groupby(["period", code]).log_relative.agg(["size", "mean"])
    periods = sorted(products.period.unique())
    def product_counts(month, division, used):
        frame = products.loc[products.period.eq(month)]
        rows = frame.loc[frame[code].str.startswith(division)]
        selected = retained.loc[retained.period.eq(month) & retained[code].isin(used)]
        return (int(rows.key.nunique()) if not rows.empty else None, int(selected.key.nunique()))
    yield from results_from_stats(observed, counts, outlier_counts, links, periods, product_counts, context,
                                 settings, leaves, names)


def results_from_stats(observed, counts, outlier_counts, links, periods, product_counts, context,
                       settings, leaves, names):
    groups = dict(tuple(leaves.groupby(leaves.index.str[:2])))
    children = {division: dict(tuple(frame.groupby(frame.index.str[:3]))) for division, frame in groups.items()}
    for month in periods:
        period = as_month(month)
        previous = str(period - 1)
        prior = month_counts(counts, previous)
        current = month_counts(counts, month)
        previous_observed = month_counts(observed, previous)
        current_observed = month_counts(observed, month)
        this_link = month_counts(links, month)
        if not isinstance(this_link, pd.DataFrame):
            this_link = pd.DataFrame(columns=["size", "mean"])
        stats = leaves.join(this_link)
        stats["reason"] = "insufficient_matches"
        stats.loc[~stats.index.isin(prior.index) | ~stats.index.isin(current.index), "reason"] = "observation_threshold"
        stats.loc[~stats.index.isin(previous_observed.index) | ~stats.index.isin(current_observed.index), "reason"] = "missing_observations"
        matched = stats["size"].fillna(0)
        prior_size = prior.reindex(stats.index, fill_value=0)
        current_size = current.reindex(stats.index, fill_value=0)
        common = link_passes(matched, prior_size, current_size, settings)
        outliers = month_counts(outlier_counts, month).reindex(stats.index, fill_value=0)
        filtered_below_threshold = ~common & link_passes(matched + outliers, prior_size, current_size, settings)
        stats.loc[filtered_below_threshold, "reason"] = "outliers_below_match_threshold"
        stats["relative"] = np.exp(stats["mean"].astype(float)).where(common)
        failures = sorted(set(context["failures"]) | (context.get("audit_failures", set()) if month == context["last"][:7] else set()))
        calendar_window = (context["window_known"] and not failures
                           and pd.Timestamp(context["first"]) <= (period - 1).start_time
                           and pd.Timestamp(context["last"]) >= period.end_time.normalize())
        window_complete = calendar_window and pd.Timestamp(context["last"]) >= (
            period.end_time.normalize() + pd.Timedelta(days=context["wait"]))
        for division, weighted in groups.items():
            subset = stats.loc[weighted.index]
            total = float(subset.weight_pct.sum())
            used = subset.loc[subset.relative.notna()]
            common_weight = float(used.weight_pct.sum())
            coverage = 100 * common_weight / total
            observed_count, tracked = product_counts(month, division, used.index)
            monthly = 100 * math.fsum(used.weight_pct * (used.relative - 1)) / common_weight if common_weight else None
            source = context.get("observations", context["sources"]).get(division, {})
            def observation_range(target):
                return {
                    "start": source.get("first_observed_by_month", {}).get(target),
                    "end": source.get("last_observed_by_month", {}).get(target),
                }
            status = ("unavailable" if observed_count is None else "insufficient_data" if monthly is None
                      else "preliminary" if not window_complete else "partial_coverage"
                      if not math.isclose(coverage, 100) else "complete")
            def rate(part):
                part = part.dropna(subset=["relative"])
                weight = float(part.weight_pct.sum())
                return 100 * math.fsum(part.weight_pct * (part.relative - 1)) / weight if weight else None
            item_rows = [
                {"code": item, "name": row.name_tr, "weight": row.weight_pct,
                 "monthly": (row.relative - 1) * 100 if pd.notna(row.relative) else None,
                 "reason": None if pd.notna(row.relative) else row.reason}
                for item, row in subset.iterrows()
            ]
            yield division, {
                "previous_period": previous, "current_period": month, "monthly_inflation": monthly,
                "previous_period_coverage": 100 * subset.loc[subset.index.isin(prior.index), "weight_pct"].sum() / total if previous in periods else None,
                "current_period_coverage": 100 * subset.loc[subset.index.isin(current.index), "weight_pct"].sum() / total,
                "common_coverage": coverage if previous in periods else None,
                "observed_product_count": observed_count,
                "comparable_product_count": int(tracked) if previous in periods else None,
                "comparable_item_count": len(used) if previous in periods else None,
                "excluded_item_count": len(subset) - len(used) if previous in periods else None,
                "excluded_weight": 100 - coverage if previous in periods else None,
                "previous_observations": observation_range(previous), "current_observations": observation_range(month),
                "calendar_window": calendar_window, "window_complete": window_complete, "calculation_status": status,
                "last_observation_date": observation_range(month)["end"],
                "last_calculated_at": context["calculated"], "source_failures": failures,
                "items": item_rows if previous in periods else [],
                "subcategories": [{"code": k, "name": names.get(k, k),
                                   "weight": float(v.weight_pct.sum()), "monthly": rate(subset.loc[v.index])}
                                  for k, v in children[division].items()],
            }


def attach_indices(history, base=BASE):
    levels = {}
    for row in history:
        period = as_month(row["current_period"])
        previous = levels.get(period - 1)
        monthly = row["monthly_inflation"]
        if str(period) == base and row["base_eligible"]:
            levels[period] = 100.0
        elif previous is not None and monthly is not None and row["window_complete"]:
            levels[period] = previous * (1 + monthly / 100)
        index = levels.get(period)
        annual_base = levels.get(period - 12)
        row["price_index"] = index
        row["cumulative_inflation"] = index - 100 if index is not None else None
        row["annual_inflation"] = 100 * (index / annual_base - 1) if index is not None and annual_base is not None else None


def comparison_quality(row):
    return (row["window_complete"], row["calendar_window"], row["monthly_inflation"] is not None,
            row["previous_period_coverage"] is not None, -len(row["source_failures"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, action="append", required=True,
                        help="Monthly engine output, oldest or less complete runs first")
    parser.add_argument("--aggregate", type=Path, help="Optional aggregate comparison directory")
    parser.add_argument("--coverage", type=Path, help="Optional source date audit for one engine run's final month")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    weights = pd.read_csv(ROOT / "data/weights/2026_weights.csv", dtype={"code": str}, keep_default_na=False)
    hierarchy = pd.read_csv(ROOT / "data/coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    if weights.code.duplicated().any() or hierarchy.code.duplicated().any():
        raise ValueError("Duplicate COICOP hierarchy or expenditure-weight code")
    names = hierarchy.set_index("code").name_tr.to_dict()
    leaves = leaf_weights(hierarchy, weights).set_index("code")
    if not leaves.index.is_unique:
        raise ValueError("Duplicate expenditure-item weight allocation")
    summaries = {}
    calculated = datetime.now(timezone.utc).isoformat()
    audit_month = None
    if args.coverage:
        days = pd.read_csv(args.coverage / "sources.csv", usecols=["last_day"]).last_day.dropna()
        audit_month = days.max()[:7] if not days.empty else None
    from .publication_stats import ProductStore

    references = set()
    for engine in args.engine:
        metadata, info = engine_metadata(engine)
        audit = args.coverage if audit_month and metadata.get("until", "")[:7] == audit_month else None
        context, settings = read_engine(engine, audit)
        references.add(settings.reference)
        context["calculated"] = info.get("run_at") or calculated
        paths = sorted((engine / "product_prices_month").glob("division=*.parquet"))
        if not paths:
            raise ValueError(f"No monthly product results in {engine}")
        with TemporaryDirectory() as temporary, closing(sqlite3.connect(Path(temporary) / "products.sqlite")) as db:
            store = ProductStore(db, 384 * 2**20)
            store.load(paths, first=context["first"][:7], last=context["last"][:7], batch_rows=8192, disk_check=lambda: None)
            for division, row in store.categories(store.statistics(), context, settings, leaves, names):
                base = as_month(settings.reference)
                row["base_eligible"] = bool(context["window_known"] and not context["failures"]
                                            and pd.Timestamp(context["first"]) <= base.start_time
                                            and pd.Timestamp(context["last"]) >= base.end_time.normalize() + pd.Timedelta(days=context["wait"])
                                            and row["current_period_coverage"] > 0)
                history = summaries.setdefault(division, {})
                month = row["current_period"]
                if month not in history or comparison_quality(row) >= comparison_quality(history[month]):
                    history[month] = row
    if args.aggregate:
        summary = json.loads((args.aggregate / "summary.json").read_text(encoding="utf-8"))
        if summary["status"] == "provisional" and summary["monthly_pct"] is not None:
            contributions = pd.read_csv(args.aggregate / "groups.csv", dtype={"group": str}).set_index("group")
            if not math.isclose(contributions.contribution_pp.sum(), summary["monthly_pct"], abs_tol=1e-10):
                raise ValueError("Category contributions differ from the aggregate result")
            for division, periods in summaries.items():
                row = periods.get(summary["current"])
                if (row is not None and row["previous_period"] == summary["previous"]
                        and contributions.at[division, "common_weight_pct"] > 0):
                    row["contribution_pp"] = float(contributions.at[division, "contribution_pp"])
                    row["contribution_method"] = summary.get("method")
    # Standalone legacy materialization can merge monthly rates across several
    # input runs. Rebuild levels from a verified anchor, never from their levels.
    reference = BASE if BASE in references else min(references)
    payload = {}
    for category in weights.loc[weights.parent_code.eq("")].itertuples():
        rows = summaries.get(category.code, {})
        history = [rows[p] for p in sorted(rows)]
        attach_indices(history, reference)
        payload[category.code] = {"category_code": category.code, "category_name": category.name_tr,
                                  "category_weight": category.weight_pct, "base_period": reference, "historical_series": history}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.out.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
        temporary.replace(args.out)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

