from collections import OrderedDict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pytest

from backend.app.engine import bounded_product_index as bounded
from backend.app.engine import product_index as reference
from backend.app.engine.basket_index import build_monthly_basket
from backend.app.engine.category_index import results_from_engine
from backend.app.engine.common_basket import compare, leaf_weights, summarize
from backend.app.services import offline_index
from test_product_index import every_day, write_days

UNIT = Path(reference.__file__).with_name("unit_normalization_2026_EN.py")


def test_compact_catalog_keeps_exact_identities_and_duplicate_observations(tmp_path):
    rows = [
        ("A", "0111393", "Pirinç 500 g", 5.0),
        ("A", "0111393", "Pirinç 1 kg", 10.0),
        ("A", "0111393", "Pirinç 500 g", 5.5),
        ("B", "0111393", "Pirinç 500 g", 5.0),
        ("A", "0111394", "Pirinç 500 g", 5.0),
        ("A", "0111393", "Pirinç farklı 500 g", 5.0),
    ]
    frame = pd.DataFrame(rows, columns=["source_id", "sub_category_number", "product_name", "price"])
    frame["store"], frame["category"], frame["in_index"] = "store", "01", True
    batches = pa.Table.from_pandas(frame).to_batches(max_chunksize=2)
    with closing(bounded.scratch_database(tmp_path / "compact.sqlite", 8)) as db:
        lookup = OrderedDict()
        module = reference.load_unit_module(UNIT)
        for offset, batch in enumerate(batches):
            assert bounded.stage_batch(db, batch, "01", 20480, 672, module, lookup, 2 * offset) == 2
        identities = db.execute("SELECT identity, count(*) FROM raw GROUP BY identity").fetchall()
        assert sorted(count for _, count in identities) == [1, 1, 1, 3]
        assert db.execute("SELECT count(*) FROM name").fetchone()[0] == 3
        assert [r[4] for r in next(bounded.raw_partitions(db, 3))] == [5.0, 10.0, 5.5]
        assert db.execute("SELECT count(*) FROM pragma_index_list('raw')").fetchone()[0] == 1


def assert_rows(left, right, keys):
    def ordered(frame):
        rows = (frame.sort_values(keys) if keys else frame).reset_index(drop=True).astype(object)
        return rows.where(rows.notna(), None)
    pd.testing.assert_frame_equal(
        ordered(left), ordered(right),
        check_dtype=False, rtol=1e-12, atol=1e-12,
    )


def test_interval_fills_match_row_expansion_across_period_edges():
    rng = np.random.default_rng(2026)
    days = [(kc, day, float(kc + day) / 10000, False)
            for kc in range(12) for day in sorted(rng.choice(np.arange(20460, 20570), size=15, replace=False))]
    observed = pd.DataFrame(days, columns=["kc", "day", "logp", "filled"])
    attrs = pd.DataFrame({"source_id": ["monthly"] * 6 + ["daily"] * 6})
    for limit in (0, 7, 36):
        settings = reference.Settings(fill_days=limit)
        expanded = reference.carry_forward(observed, limit, 20580)
        fills = reference.fill_intervals(observed, limit, 20580)
        for kind in ("month", "week"):
            old = reference.product_prices(expanded, attrs, kind, settings, {"monthly"})
            new = reference.product_prices(observed, attrs, kind, settings, {"monthly"}, fills=fills)
            assert_rows(old, new, ["kc", "p"])


@pytest.mark.parametrize("division,code", [("01", "0111393"), ("11", "1121101")])
def test_disk_engine_matches_reference_and_downstream(tmp_path, division, code):
    rows = []
    for d in every_day(date(2026, 2, 1), date(2026, 7, 8)):
        names = []
        if division == "01":
            names = ["Pirinç 500 g", "Pirinç 1 kg", "Model normal", "Model normal"]
        else:
            for lead in (3, 10):
                checkin = d + timedelta(days=lead)
                names.append(f"Otel A | Izmir | Oda | check-in {checkin}, 1 night, 2 adults")
        # A collection gap for one whole item and a tail that crosses month/week boundaries.
        for n, name in enumerate(names):
            if d.month in (4, 5) or (d.month == 7 and n == 0) or (d.month == 3 and n == 1):
                continue
            rows.append(dict(date=d.isoformat(), product_name=name, price=(20 + n) * (1.1 if d.month >= 3 else 1),
                             source_id="store-a", category=division, sub_category_number=code))
        if d.day in (2, 21):
            rows.append(dict(date=d.isoformat(), product_name="Sparse", price=(100 if d.month == 2 else 190),
                             source_id="store-b", category=division, sub_category_number=code))
        if d.month >= 6:
            rows.append(dict(date=d.isoformat(), product_name="New model", price=60,
                             source_id="store-c", category=division, sub_category_number=code))
    root = write_days(tmp_path, rows)
    files = []
    for day, path in reference.day_files(root / "prices", None, None):
        frame = pd.read_parquet(path)
        for index in range(len(frame)):
            part = path.with_name(f"split-{index}.parquet")
            frame.iloc[[index]].to_parquet(part, index=False)
            files.append((day, part))
    settings = reference.Settings(periods=("month", "week", "day"), daily_products=True, bridge_days=92)
    old = reference.build(root, UNIT, input_files=files, settings=settings, divisions=[division], write=False)
    out = tmp_path / "out"
    outcome = bounded.build(tmp_path, UNIT, out_dir=out, input_files=files, divisions=[division],
                            settings=settings, batch_rows=2, partition_rows=250, scratch_mib=32)
    assert outcome["info"]["monthly_sources"] == old["info"]["monthly_sources"] == ["store-b"]
    for kind in settings.periods:
        results = old["results"][kind]
        items = pd.read_parquet(out / f"item_index_{kind}")
        products = pd.read_parquet(out / f"product_prices_{kind}")
        assert_rows(results["item_index"], items, ["sub_category_number", "period"])
        assert_rows(results["product_prices"], products, ["sub_category_number", "key", "period"])
    hierarchy = pd.read_csv("data/coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    weights = pd.read_csv("data/weights/2026_weights.csv", dtype={"code": str}, keep_default_na=False)
    leaves = leaf_weights(hierarchy, weights)
    context = {"first": "2026-02-01", "last": "2026-07-08", "wait": 7, "window_known": True,
               "calculated": None, "failures": [], "sources": {}}
    prior = old["results"]["month"]
    ni, np_ = pd.read_parquet(out / "item_index_month"), pd.read_parquet(out / "product_prices_month")
    assert_rows(build_monthly_basket(prior["item_index"], hierarchy, weights),
                build_monthly_basket(ni, hierarchy, weights), ["code", "period"])
    old_basket = summarize(compare(prior["item_index"], prior["product_prices"], leaves, "2026-02", "2026-03"))
    new_basket = summarize(compare(ni, np_, leaves, "2026-02", "2026-03"))
    assert_rows(pd.DataFrame([old_basket]), pd.DataFrame([new_basket]), [])
    def categories(products):
        return pd.DataFrame([dict(division=division, **values)
                             for division, values in results_from_engine(products, context, settings, leaves.set_index("code"))])

    metrics = ["division", "current_period", "monthly_inflation", "common_coverage", "observed_product_count",
               "comparable_product_count", "comparable_item_count", "excluded_item_count", "calculation_status"]
    assert_rows(categories(prior["product_prices"])[metrics], categories(np_)[metrics], ["division", "current_period"])


def test_offline_input_verification_and_scope(tmp_path):
    stage = tmp_path / "source-08"
    path = stage / "05/2026-11-01/part.parquet"
    path.parent.mkdir(parents=True)
    pd.DataFrame([dict(date=date(2026, 11, 1), price=10, source_id="retailer", product_name="A",
                       store="retailer", category="08", sub_category_number="0511001", in_index=True)]).to_parquet(path)
    until = date(2026, 11, 30)
    with pytest.raises(ValueError, match="No extraction manifest"):
        offline_index.scan(stage, "2026-11", until, 2)
    with pytest.raises(ValueError, match="totals differ"):
        offline_index.scan(stage, "2026-11", until, 2, 2, extraction_confirmed=True)
    parts, report = offline_index.scan(stage, "2026-11", until, 2, 1, path.stat().st_size, True)
    assert report["scope"] == "source_subset" and list(parts) == ["05"]
    original = path.read_bytes()
    out = tmp_path / "results"
    offline_index.main(["--stage", str(stage), "--out", str(out), "--until", str(until),
                        "--expected-observations", "1", "--confirm-extraction-complete"])
    assert path.read_bytes() == original
    assert (out / "benchmark.json").is_file()
    assert pd.read_parquet(out / "item_index_month").empty

