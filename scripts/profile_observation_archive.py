"""Benchmark archive reconciliation locally using a synthetic PostgreSQL adapter."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from backend.app.services import incremental_index, observation_archive
from backend.app.services.postgres_index import stage_batch


def run(products, windows, edits=False):
    start, end = date(2026, 10, 1), date(2026, 11, 30)
    sources = {"01", "08"}
    names = [f"Synthetic model {index}" for index in range(products)]
    revisions = {}

    def provider(base, until, groups, timeout, batch_rows, scratch_mib, *, since):
        def fetch(stage, disk, *_):
            rows = queries = batch_number = 0
            sources = {}
            for group in sorted(groups):
                day = since or start
                item = "0111393" if group == "01" else "0812002"
                classified = 0
                while day <= until:
                    for offset in range(0, products, batch_rows):
                        batch_names = names[offset:offset + batch_rows]
                        frame = pd.DataFrame({"date": [day] * len(batch_names), "store": group, "source_id": group,
                                              "product_name": batch_names, "category": group, "price": 10.5,
                                              "sub_category_number": item, "in_index": True})
                        if offset == 0 and (group, day) in revisions:
                            change = revisions[group, day]
                            if change == "delete":
                                frame = frame.iloc[1:]
                            elif change == "metadata":
                                frame.at[0, "product_name"] = "Corrected product identity"
                            elif change == "price":
                                frame.at[0, "price"] = 11.125
                            else:
                                extra = frame.iloc[[0]].assign(product_name="Arrived after last extraction")
                                frame = pd.concat([frame, extra], ignore_index=True)
                        count, _ = stage_batch(frame, stage / f"source-{group}", batch_number, {item}, compression="zstd")
                        batch_number += 1
                        rows += count
                        classified += count
                        disk.during_calculation()
                    day += timedelta(days=1)
                    queries += 1
                sources[group] = {"status": "ok", "classified_observations": classified}
            query_counts.append(queries)
            return sources, rows, {}

        fetch.checkpoint_identity = {"endpoint": "synthetic"}
        return fetch

    query_counts = []
    with TemporaryDirectory(prefix="archive-benchmark-") as directory,             patch.object(incremental_index, "postgres_snapshot", provider):
        root = Path(directory)
        result = {}
        cases = [("initial_full", None, {}), ("unchanged_full", None, {}),
                 *((f"unchanged_recent_{days}d", days, {}) for days in windows)]
        if edits:
            cases.extend([("daily_updates", 7, {("01", end): "new", ("08", end): "metadata",
                                               ("08", end - timedelta(days=2)): "delete"}),
                          ("historical_fallback", None, {("01", start): "price",
                                                        ("08", start + timedelta(days=2)): "late"})])
        for label, window, changes in cases:
            revisions.update(changes)
            result[label] = observation_archive.update(root, "2026-11", end, sources, mode="recent" if window else "full",
                                                        recent_days=window)
            result[label]["simulated_partition_reads"] = query_counts[-1]
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", type=int, default=820)
    parser.add_argument("--windows", nargs="+", type=int, default=[3, 7, 14, 30])
    parser.add_argument("--edits", action="store_true", help="Measure inserts, revisions, metadata changes and deletions")
    args = parser.parse_args()
    if min(args.products, *args.windows) < 1:
        parser.error("Positive sizes required")
    print(json.dumps(run(args.products, args.windows, args.edits), indent=2))


if __name__ == "__main__":
    main()
