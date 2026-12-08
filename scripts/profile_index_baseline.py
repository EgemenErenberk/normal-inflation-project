"""Profile the current foreign extraction path with synthetic data and no database.

Run from the repository root with python -m scripts.profile_index_baseline.
"""

import argparse
from collections import OrderedDict, namedtuple
from contextlib import closing
from datetime import date, timedelta
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import numpy as np
import pandas as pd

from backend.app.services import postgres_index


def peak_rss_mib():
    if os.name != "nt":
        import resource

        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(value / (1024 ** 2 if sys.platform == "darwin" else 1024), 2)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (field, ctypes.c_size_t) for field in (
                "peak", "working", "quota_peak_paged", "quota_paged",
                "quota_peak_nonpaged", "quota_nonpaged", "pagefile", "peak_pagefile",
            )
        ]

    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    read_counters = ctypes.windll.psapi.GetProcessMemoryInfo
    read_counters.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    read_counters.restype = wintypes.BOOL
    if not read_counters(process(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return round(counters.peak / 1024 ** 2, 2)


def load_baseline(package="services", name="postgres_index", revision="eae36a2"):
    root = Path(__file__).resolve().parents[1]
    path = f"{revision}:backend/app/{package}/{name}.py"
    source = subprocess.check_output(["git", "show", path], cwd=root)
    module = ModuleType(f"backend.app.{package}._historical_{name}")
    sys.modules[module.__name__] = module
    exec(compile(source, path, "exec"), module.__dict__)
    return module


def profile(rows, product_count, chunks, streamed=False, batch_rows=8192, cache_entries=16384):
    start = time.perf_counter()
    checkpoints = []

    def measure(stage, **counts):
        checkpoints.append({"stage": stage, "peak_rss_mib": peak_rss_mib(),
                            "elapsed_seconds": round(time.perf_counter() - start, 3), **counts})

    product = namedtuple("Product", "raw_product_id product_name source_id sub_category_number")
    lookup = OrderedDict()
    offset = 0

    class SyntheticCursor:
        def keys(self):
            return ["raw_product_id", "date", "price"]

        def partitions(self, size):
            for first in range(0, rows, size):
                yield [(i % product_count + offset, date(2026, 11, 1), 100.0)
                       for i in range(first, min(rows, first + size))]

        def close(self):
            pass

    class SyntheticDatabase:
        def connection(self):
            return self

        def execute(self, statement, params):
            if "raw_prices" in str(statement):
                return SyntheticCursor()
            return (product(i, f"Product {i}", "08_Communication/example", "0831001")
                    for i in params["ids"])

    def prices(*_args, **_kwargs):
        ids = np.arange(rows, dtype=np.int64) % product_count + offset
        frame = pd.DataFrame({"raw_product_id": ids, "date": date(2026, 11, 1), "price": 100.0})
        measure("price_frame", rows=len(frame), cached_products=len(lookup))
        return frame

    original_merge = pd.DataFrame.merge

    def tracked_merge(left, right, *args, **kwargs):
        measure("metadata_frame", rows=len(right), cached_products=len(lookup))
        merged = original_merge(left, right, *args, **kwargs)
        measure("joined_frame", rows=len(merged))
        return merged

    measure("imports")
    with tempfile.TemporaryDirectory() as directory:
        if streamed:
            number = total_rows = temporary_bytes = 0
            metadata = Path(directory) / "metadata.sqlite"
            with closing(postgres_index.metadata_store(metadata)) as store:
                for chunk in range(chunks):
                    offset = chunk * product_count
                    for frame in postgres_index.extract_foreign_chunk(SyntheticDatabase(), "s88", {"code": "08"},
                                                                      lookup, batch_rows, cache_entries, store):
                        count, size = postgres_index.stage_batch(frame, Path(directory), number, {"0831001"})
                        number += 1
                        total_rows += count
                        temporary_bytes += size
                    measure("parquet", rows=total_rows, bytes=temporary_bytes, metadata_bytes=metadata.stat().st_size,
                            cached_products=len(lookup))
            return checkpoints
        baseline = load_baseline()
        with patch.object(baseline.pd, "read_sql_query", prices), patch.object(pd.DataFrame, "merge", tracked_merge):
            for chunk in range(chunks):
                offset = chunk * product_count
                frame = baseline.extract_foreign_chunk(SyntheticDatabase(), "s88", {"code": "08"}, lookup)
                measure("enriched_frame", rows=len(frame), cached_products=len(lookup))
                path = Path(directory) / f"chunk-{chunk}.parquet"
                frame.to_parquet(path, index=False)
                measure("parquet", bytes=path.stat().st_size)
                del frame
    return checkpoints


def calculation_profile(product_count, days, optimized, bounded_mode=False, batch_rows=8192, baseline_revision="eae36a2",
                        baseline_bounded=False, name_length=0):
    from backend.app.engine import bounded_product_index
    from backend.app.engine import product_index as current

    engine = (bounded_product_index if bounded_mode else current if optimized else
              load_baseline("engine", "product_index", baseline_revision))
    if baseline_bounded:
        engine = load_baseline("engine", "bounded_product_index", baseline_revision)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        files = []
        names = [f"{'Synthetic retailer product listing ' * name_length}Model {i}" for i in range(product_count)]
        for offset in range(days):
            day = date(2026, 2, 1) + timedelta(days=offset)
            path = root / "prices" / f"date={day}" / "part-0.parquet"
            path.parent.mkdir(parents=True)
            frame = pd.DataFrame({"date": day, "price": 100 if day.month == 2 else 112,
                                  "product_name": names, "store": "Example", "source_id": "example",
                                  "category": "08", "sub_category_number": "0831001", "in_index": True})
            frame.to_parquet(path, index=False)
            files.append((day, path))
        input_bytes = sum(path.stat().st_size for _, path in files)
        wall, cpu = time.perf_counter(), time.process_time()
        initial_rss = peak_rss_mib()
        options = {"input_files": files} if optimized or bounded_mode else {}
        if bounded_mode:
            options["batch_rows"] = batch_rows
        out = root / "out"
        settings_type = current.Settings if bounded_mode else engine.Settings
        calculated = engine.build(root, settings=settings_type(periods=("month",)), divisions=["08"], out_dir=out, **options)
        result = pd.read_parquet(out / "item_index_month")
        return {
            "observations": product_count * days, "setup_peak_rss_mib": initial_rss,
            "peak_rss_mib": peak_rss_mib(), "wall_seconds": round(time.perf_counter() - wall, 3),
            "cpu_seconds": round(time.process_time() - cpu, 3), "temporary_input_bytes": input_bytes,
            "output_bytes": sum(path.stat().st_size for path in out.rglob("*") if path.is_file()),
            "item_results": result[["period", "index", "n_matched"]].to_dict("records"),
            "scratch_peak_bytes": calculated["info"].get("scratch_peak_bytes", 0),
            "staging_seconds": calculated["info"].get("staging_seconds"),
            "staging_sqlite_bytes": calculated["info"].get("staging_sqlite_bytes"),
            "product_seconds": calculated["info"].get("product_seconds"),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=300_000)
    parser.add_argument("--products", type=int, default=40_000)
    parser.add_argument("--chunks", type=int, default=3)
    parser.add_argument("--streamed", action="store_true")
    parser.add_argument("--calculation", action="store_true")
    parser.add_argument("--bounded", action="store_true", help="Use the disk-backed calculation (requires --calculation)")
    parser.add_argument("--baseline-revision", default="eae36a2")
    parser.add_argument("--baseline-bounded", action="store_true", help="Use the disk-backed engine from --baseline-revision")
    parser.add_argument("--name-prefix-repeats", type=int, default=0)
    parser.add_argument("--days", type=int, default=65)
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--cache-entries", type=int, default=16384)
    args = parser.parse_args()
    if min(args.rows, args.products, args.chunks) < 1 or args.products > args.rows:
        parser.error("Require positive sizes and at least one row per product")
    if args.batch_rows < 1 or args.cache_entries < 0:
        parser.error("Batch size must be positive and cache size must be nonnegative")
    if args.calculation:
        if args.days < 1:
            parser.error("Calculation fixture requires at least one day")
        if args.baseline_bounded and not args.bounded:
            parser.error("--baseline-bounded requires --bounded")
        print(json.dumps(calculation_profile(args.products, args.days, args.streamed, args.bounded,
                                             args.batch_rows, args.baseline_revision, args.baseline_bounded,
                                             args.name_prefix_repeats), indent=2))
        return
    if args.bounded:
        parser.error("--bounded requires --calculation")
    wall = time.perf_counter()
    cpu = time.process_time()
    samples = profile(args.rows, args.products, args.chunks, args.streamed, args.batch_rows, args.cache_entries)
    print(json.dumps({"checkpoints": samples, "observations": args.rows * args.chunks,
                      "wall_seconds": round(time.perf_counter() - wall, 3),
                      "cpu_seconds": round(time.process_time() - cpu, 3)}, indent=2))


if __name__ == "__main__":
    main()

