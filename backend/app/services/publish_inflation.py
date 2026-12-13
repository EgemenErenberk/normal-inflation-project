"""Materialize and atomically publish validated inflation artifacts."""
from argparse import ArgumentParser
from contextlib import closing, nullcontext
from datetime import datetime, timezone
import json
from io import BytesIO
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
import warnings
from tempfile import TemporaryDirectory
from uuid import uuid4

import pandas as pd

from ..engine import basket_index, category_index, common_basket
from ..engine.bounded_product_index import memory
from ..engine.publication_metadata import GROUPS, category_settings, metadata, read_json, resolve_version
from ..engine.publication_stats import ProductStore
from .category_inflation import CategoryPeriodDetail
from .incremental_index import REPO, exclusive, size, sync_dir
from .index_checkpoints import MIB, usage
from .preliminary_inflation import ComparisonArtifact
from .publication_paths import lease


def json_file(path, value):
    with path.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, ensure_ascii=False, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())


def log(stage, **details):
    print(json.dumps({"stage": stage, "peak_rss_mib": memory()[1], **details}), file=sys.stderr, flush=True)


WEIGHT_PATH = REPO / "data/weights/2026_weights.csv"


def inputs(*, weights_bytes=None):
    hierarchy = pd.read_csv(REPO / "data/coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    weights = pd.read_csv(WEIGHT_PATH if weights_bytes is None else BytesIO(weights_bytes),
                          dtype={"code": str, "parent_code": str},
                          keep_default_na=False)
    if hierarchy.code.duplicated().any() or weights.code.duplicated().any():
        raise ValueError("Duplicate COICOP reference entries")
    return hierarchy, weights


def read_items(engine, base):
    columns = ["period", "sub_category_number", "index", "comparable", "is_complete", "link_ok", "n_matched",
               "n_outliers", "n_prev", "n_products", "ref_period", "bridged_from"]
    paths = sorted((engine / "item_index_month").glob("division=*.parquet"))
    if not paths:
        raise ValueError("No monthly item output")
    items = pd.concat((pd.read_parquet(path, columns=columns) for path in paths), ignore_index=True)
    if items.duplicated(["period", "sub_category_number"]).any() or not items.loc[
            items.comparable.eq(True), "ref_period"].eq(base).all():
        raise ValueError("Item index duplicates or reference mismatch")
    if not items["index"].dropna().map(lambda value: math.isfinite(value) and value > 0).all():
        raise ValueError("Invalid item index")
    return items


def save_comparison(out, report, groups, summary):
    ComparisonArtifact.model_validate(summary).comparison()
    out.mkdir(parents=True, exist_ok=True)
    report.to_csv(out / "items.csv", encoding="utf-8-sig")
    report.loc[~report.included].to_csv(out / "excluded.csv", encoding="utf-8-sig")
    pd.DataFrame(groups).to_csv(out / "groups.csv", index=False, encoding="utf-8-sig")
    json_file(out / "summary.json", summary)


def quality(summary):
    return (summary["monthly_pct"] is not None, summary["status"] != "partial_window")


def generate(engine, candidate, scratch, previous, *, allow_partial, batch_rows, scratch_bytes, disk_check):
    source_meta, info = metadata(engine)
    settings = category_settings(info)
    base = settings.reference
    if source_meta.get("base", base) != base:
        raise ValueError("Engine base does not match its settings")
    sources = source_meta["source_groups"]
    failed = {key for key, value in sources.items() if value["status"] not in {"ok", "no_classified_prices"}}
    if (failed or sources.keys() != GROUPS) and not allow_partial:
        raise ValueError("Publication requires all successful source groups; use --allow-partial for explicitly labeled previews")
    log("manifest_validated", engine=engine.name, base=base, source_groups=len(sources))
    old_manifest = read_json(previous / "publication.json") if previous else {}
    if old_manifest and (old_manifest["base_period"] != base or old_manifest["source_scope"] != sorted(sources)
                         or old_manifest["observed_until"] > source_meta["until"]):
        raise ValueError("Publication scope, base or cutoff conflicts with active history")
    hierarchy, weights = inputs()
    names = hierarchy.set_index("code").name_tr.to_dict()
    leaves = common_basket.leaf_weights(hierarchy, weights)
    context, _ = category_index.read_engine(engine)
    items = read_items(engine, base)
    if items.empty or not items.period.between(base, source_meta["until"][:7]).all():
        raise ValueError("No usable item output inside the manifest window")
    paths = sorted((engine / "product_prices_month").glob("division=*.parquet"))
    if not paths:
        raise ValueError("No monthly product output")
    if old_manifest:
        shutil.copytree(previous / "preliminary", candidate / "preliminary", copy_function=os.link)
    else:
        (candidate / "preliminary").mkdir()
    old_categories = read_json(previous / "category-inflation.json") if previous else {}
    history = {code: {row["current_period"]: row for row in artifact["historical_series"]}
               for code, artifact in old_categories.items()}
    with closing(sqlite3.connect(scratch)) as db:
        store = ProductStore(db, scratch_bytes)
        store.load(paths, first=source_meta["from"][:7], last=source_meta["until"][:7], batch_rows=batch_rows,
                   disk_check=disk_check)
        stats = store.statistics()
        months = sorted(set(stats.index.get_level_values(0)))
        log("products_loaded", months=months, sqlite_bytes=scratch.stat().st_size)
        pairs = 0
        for current in months:
            prior = str(pd.Period(current, freq="M") - 1)
            if current < base or prior not in months:
                continue
            reports, groups, summary = store.comparison(stats, items, leaves, prior, current, settings, sources)
            target = candidate / "preliminary" / current
            if target.exists():
                existing = read_json(target / "summary.json")
                if quality(existing) > quality(summary):
                    continue
                shutil.rmtree(target)
            save_comparison(target, reports, groups, summary)
            log("comparison_validated", current=current, included_items=summary["common_items"])
            pairs += 1
            disk_check()
        for division, row in store.categories(stats, context, settings, leaves.set_index("code"), names):
            month = row["current_period"]
            start = pd.Period(base, freq="M")
            row["base_eligible"] = bool(month == base and context["window_known"] and not context["failures"]
                                        and pd.Timestamp(context["first"]) <= start.start_time
                                        and pd.Timestamp(context["last"]) >= start.end_time.normalize() +
                                        pd.Timedelta(days=context["wait"]) and row["current_period_coverage"] > 0)
            rows = history.setdefault(division, {})
            if month not in rows or category_index.comparison_quality(row) >= category_index.comparison_quality(rows[month]):
                rows[month] = row
        sampled_scratch = scratch.stat().st_size
    scratch.unlink()
    payload = {}
    summaries = sorted((candidate / "preliminary").glob("*/summary.json"))
    if not summaries:
        raise ValueError("No adjacent monthly comparisons to publish")
    for file in summaries:
        summary = read_json(file)
        if summary["status"] != "provisional" or summary["monthly_pct"] is None:
            continue
        contributions = pd.read_csv(file.parent / "groups.csv", dtype={"group": str}).set_index("group")
        for code, months in history.items():
            row = months.get(summary["current"])
            if row and row["previous_period"] == summary["previous"] and contributions.at[code, "common_weight_pct"] > 0:
                row["contribution_pp"] = float(contributions.at[code, "contribution_pp"])
                row["contribution_method"] = summary["method"]
    for group in weights.loc[weights.parent_code.eq("")].itertuples():
        rows = history.get(group.code, {})
        series = [rows[month] for month in sorted(rows)]
        category_index.attach_indices(series, base)
        for row in series:
            CategoryPeriodDetail.model_validate(row)
            if str(pd.Period(row["current_period"], freq="M") - 1) != row["previous_period"]:
                raise ValueError(f"Invalid category comparison for {group.code}")
            for field in ("previous_period_coverage", "current_period_coverage", "common_coverage", "excluded_weight"):
                if row[field] is not None and not -1e-9 <= row[field] <= 100 + 1e-9:
                    raise ValueError(f"Invalid category coverage for {group.code}")
        payload[group.code] = {"category_code": group.code, "category_name": group.name_tr,
                               "category_weight": group.weight_pct, "base_period": base, "historical_series": series}
    json_file(candidate / "category-inflation.json", payload)

    basket = basket_index.build_monthly_basket(items, hierarchy, weights)
    if failed or sources.keys() != GROUPS:
        basket[["index", "monthly", "annual"]] = None
    basket["base_period"] = base
    basket["input_groups"] = ",".join(sorted(set(items.sub_category_number.str[:2])))
    if not basket.coverage_pct.between(-1e-9, 100 + 1e-9).all() or basket.duplicated(["period", "code"]).any():
        raise ValueError("Invalid basket coverage or shape")
    for field in ("index", "monthly", "annual"):
        if not basket[field].dropna().map(math.isfinite).all():
            raise ValueError(f"Nonfinite basket {field}")
    basket.to_parquet(candidate / "basket.parquet", index=False)
    return {
        "format": 1, "status": "validated", "base_period": base, "source_scope": sorted(sources),
        "eligibility": "partial_preview" if failed or sources.keys() != GROUPS else "all_sources_reconciled",
        "observed_until": source_meta["until"], "engine_version": engine.name, "observation_archive": info.get("archive"),
        "created_at": datetime.now(timezone.utc).isoformat(), "comparisons": [file.parent.name for file in summaries],
        "comparisons_recomputed": pairs, "product_scratch_bytes": sampled_scratch,
    }


def retain(root, keep):
    if keep < 2:
        raise ValueError("Keep at least two publication generations")
    with lease(root, exclusive=True):
        active = resolve_version(root)
        versions = sorted((path for path in (root / "versions").iterdir()
                           if (path / "publication.json").is_file()),
                          key=lambda path: read_json(path / "publication.json")["created_at"], reverse=True)
        protected = {active, *[path for path in versions if path != active][:keep - 1]}
        for path in versions:
            if path not in protected:
                shutil.rmtree(path)


def activate(root, version):
    temporary = root / ".next.json"
    json_file(temporary, {"version": version})
    os.replace(temporary, root / "current.json")
    sync_dir(root)


def rollback(root, version):
    if not re.fullmatch(r"[a-f0-9]{32}", version):
        raise ValueError("Invalid rollback identifier")
    with exclusive(root):
        candidate = root / "versions" / version
        manifest = read_json(candidate / "publication.json")
        if (manifest["status"] != "validated" or not manifest["comparisons"]
                or any(not (candidate / name).is_file() for name in ("category-inflation.json", "basket.parquet"))
                or any(not (candidate / "preliminary" / month / "summary.json").is_file()
                       for month in manifest["comparisons"])):
            raise ValueError("Cannot roll back to an unvalidated generation")
        activate(root, version)


def publish(engine, root, *, allow_partial=False, batch_rows=8192, scratch_mib=384, disk_mib=768, keep=3,
            min_free_mib=256):
    if min(batch_rows, scratch_mib, disk_mib) < 1 or keep < 2 or min_free_mib < 0:
        raise ValueError("Invalid publication resource configuration")
    started, cpu = time.perf_counter(), time.process_time()
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        versions = root / "versions"
        versions.mkdir(exist_ok=True)
        # Only unpublished work directories from this writer are recoverable here.
        for abandoned in root.glob(".staging-*"):
            if abandoned.is_dir():
                shutil.rmtree(abandoned)
        previous = resolve_version(root) if (root / "current.json").exists() else None
        budget, floor = disk_mib * MIB, min_free_mib * MIB
        used = sum(usage((versions,)).values())
        free = shutil.disk_usage(root).free
        reservation = min(scratch_mib * MIB, budget - used, free - floor)
        if reservation < MIB:
            raise OSError(f"Insufficient publication disk capacity: allocated={used}, budget={budget}, "
                          f"filesystem_free={free}, minimum_free={floor}, scratch_capacity={reservation}")
        with TemporaryDirectory(prefix=".staging-", dir=root) as temporary:
            stage = Path(temporary)
            candidate = stage / "generation"
            candidate.mkdir()
            peak = 0

            def disk_check():
                nonlocal peak
                measured = usage((versions, stage))
                retained, transient = measured[versions.name], measured[stage.name]
                peak = max(peak, transient)
                available = shutil.disk_usage(root).free
                if retained + transient > budget:
                    raise OSError(f"Publication disk budget exceeded: allocated={retained + transient}, budget={budget}")
                if available < floor:
                    raise OSError(f"Publication filesystem floor reached: filesystem_free={available}, minimum_free={floor}")

            result = generate(engine, candidate, stage / "products.sqlite", previous, allow_partial=allow_partial,
                              batch_rows=batch_rows, scratch_bytes=reservation, disk_check=disk_check)
            json_file(candidate / "publication.json", result)
            disk_check()
            for directory, _, names in os.walk(candidate, topdown=False):
                for name in names:
                    with (Path(directory) / name).open("r+b" if os.name == "nt" else "rb") as handle:
                        os.fsync(handle.fileno())
                sync_dir(directory)
            version = uuid4().hex
            candidate.rename(versions / version)
            sync_dir(versions)
            activate(root, version)
        try:
            retain(root, keep)
        except OSError as error:
            warnings.warn(f"Publication committed; retention could not finish: {error}", stacklevel=2)
        return dict(result, version=version, wall_seconds=time.perf_counter() - started, cpu_seconds=time.process_time() - cpu,
                    peak_rss_mib=memory()[1], temporary_bytes_sampled_peak=peak, persistent_bytes=size(root))


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--state", type=Path)
    source.add_argument("--legacy", type=Path)
    source.add_argument("--rollback")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--scratch-mib", type=int, default=384)
    parser.add_argument("--disk-mib", type=int, default=768)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--keep", type=int, default=3)
    args = parser.parse_args(argv)
    if args.out.resolve().is_relative_to(REPO):
        parser.error("--out must be outside the checkout")
    if args.rollback:
        rollback(args.out, args.rollback)
        return
    source_path = (args.state or args.legacy).resolve()
    out = args.out.resolve()
    if source_path.is_relative_to(out) or out.is_relative_to(source_path):
        parser.error("engine and publication roots must be disjoint")
    with exclusive(args.state) if args.state else nullcontext():
        engine = resolve_version(args.state) if args.state else args.legacy
        result = publish(engine, out, allow_partial=args.allow_partial, batch_rows=args.batch_rows,
                         scratch_mib=args.scratch_mib, disk_mib=args.disk_mib, keep=args.keep,
                         min_free_mib=args.min_free_mib)
    print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
