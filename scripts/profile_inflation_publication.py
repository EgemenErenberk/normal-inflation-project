"""Compare legacy and bounded materialization on the same synthetic monthly prices."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import pandas as pd

from backend.app.engine import basket_index, category_index, common_basket
from backend.app.engine.bounded_product_index import memory
from backend.app.engine.product_index import Settings
from backend.app.services.incremental_index import size
from backend.app.services.publish_inflation import inputs, publish, read_items, save_comparison

BASE, CURRENT = "2026-02", "2026-03"


def fixture(root, count):
    for kind in ("product_prices_month", "item_index_month"):
        (root / kind).mkdir(parents=True)
    hierarchy, weights = inputs()
    leaves = common_basket.leaf_weights(hierarchy, weights)
    for group, codes in leaves.groupby(leaves.code.str[:2]):
        item = codes.iloc[0].code
        path = f"division={group}.parquet"
        keys = [f"retailer::none::unit::monthly product series {number:08d}" for number in range(count)]
        chunks = []
        for month in (BASE, CURRENT):
            chunks.append(pd.DataFrame({"period": month, "sub_category_number": item, "key": keys, "valid": True,
                                        "relative": None if month == BASE else 1.12, "is_outlier": False,
                                        "price": 10.0 if month == BASE else 11.2}))
        pd.concat(chunks, ignore_index=True).to_parquet(root / "product_prices_month" / path, row_group_size=8192)
        pd.DataFrame({"period": [BASE, CURRENT], "sub_category_number": item, "index": [100., 112.],
                      "ref_period": BASE, "comparable": True, "is_complete": True, "link_ok": [False, True],
                      "n_matched": [0, count], "n_outliers": 0, "n_prev": [0, count], "n_products": count,
                      "bridged_from": pd.Series([None, None], dtype="string")}).to_parquet(root / "item_index_month" / path)
    (root / "groups.json").write_text(json.dumps({"base": BASE, "from": "2026-01-01", "until": "2026-04-09",
        "source_groups": {code: {"status": "ok", "last_observed_by_month": {CURRENT: "2026-03-31"}}
                          for code in leaves.code.str[:2].unique()}}))
    (root / "index_run_info.json").write_text(json.dumps({"settings": asdict(Settings(reference=BASE, periods=("month",))),
        "run_at": "2026-04-09T00:00:00+00:00", "first_day": "2026-02-01", "last_day": "2026-04-09"}))


def legacy(engine, out):
    started, cpu = time.perf_counter(), time.process_time()
    hierarchy, weights = inputs()
    leaves = common_basket.leaf_weights(hierarchy, weights)
    items = read_items(engine, BASE)
    products = pd.read_parquet(engine / "product_prices_month")
    report = common_basket.compare(items, products, leaves, BASE, CURRENT)
    valid = products.loc[products.period.eq(CURRENT) & products.valid & ~products.is_outlier & products.relative.notna()]
    common_basket.check_item(report, products, BASE, CURRENT, asdict(Settings()))
    report["relative"] = report.index.map(valid.relative.pow(2).groupby(valid.sub_category_number).mean().pow(.5))
    summary = common_basket.summarize(report)
    common_basket.check_total(report, summary)
    report["contribution_pp"] = 100 * report.weight_pct * (report.relative - 1) / summary["common_weight_pct"]
    groups = [dict(group=group, **common_basket.summarize(rows)) for group, rows in report.groupby("group")]
    summary.update(previous=BASE, current=CURRENT, status="provisional", tracked_product_series=int(valid.key.nunique()))
    save_comparison(out / "preliminary" / CURRENT, report, groups, summary)
    del products, valid
    context, settings = category_index.read_engine(engine)
    categories = {}
    for path in (engine / "product_prices_month").glob("*.parquet"):
        group = path.stem.split("=")[1]
        subset = leaves[leaves.code.str.startswith(group)].set_index("code")
        for code, row in category_index.results_from_engine(pd.read_parquet(path), context, settings, subset):
            categories.setdefault(code, []).append(row)
    (out / "categories.json").write_text(json.dumps(categories), encoding="utf-8")
    basket_index.build_monthly_basket(items, hierarchy, weights).to_parquet(out / "basket.parquet", index=False)
    return {"wall_seconds": time.perf_counter() - started, "cpu_seconds": time.process_time() - cpu,
            "peak_rss_mib": memory()[1], "temporary_bytes_sampled_peak": 0, "persistent_bytes": size(out),
            "monthly_pct": summary["monthly_pct"], "tracked_product_series": summary["tracked_product_series"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", type=int, default=20000, help="Series per division")
    parser.add_argument("--mode", choices=["legacy", "bounded"])
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    if options.mode:
        result = (legacy(options.engine, options.out) if options.mode == "legacy" else
                  publish(options.engine, options.out))
        if options.mode == "bounded":
            summary = json.loads((options.out / "versions" / result["version"] / "preliminary" / CURRENT /
                                  "summary.json").read_text(encoding="utf-8"))
            result.update(monthly_pct=summary["monthly_pct"], tracked_product_series=summary["tracked_product_series"])
        print(json.dumps(result))
        return
    if options.products < 1:
        parser.error("Positive product count required")
    with TemporaryDirectory(prefix="inflation-publish-bench-") as directory:
        root = Path(directory)
        engine = root / "engine"
        fixture(engine, options.products)
        results = {}
        for mode in ("legacy", "bounded"):
            result = subprocess.check_output([sys.executable, "-m", "scripts.profile_inflation_publication", "--mode",
                                              mode, "--engine", str(engine), "--out", str(root / mode)], encoding="utf-8")
            results[mode] = json.loads(result)
        print(json.dumps({"monthly_product_rows": options.products * 26, "input_bytes": size(engine), **results}, indent=2))


if __name__ == "__main__":
    main()
