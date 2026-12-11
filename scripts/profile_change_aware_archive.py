"""Synthetic change-aware versus full archive and calculation benchmark."""
from contextlib import closing
from datetime import date, timedelta
import argparse
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import pandas as pd

from backend.app.services import incremental_index as engine, observation_archive as archive
from backend.app.services import ingestion_metadata as metadata
from backend.app.services.postgres_index import stage_batch, transfer_metrics

FIRST, END = date(2026, 10, 1), date(2026, 11, 30)
SOURCES = {"01", "08"}


def run(products):
    revision = False
    names = [f"Retail model {number}" for number in range(products)]

    def provider(base, until, groups, timeout, batch_rows, scratch_mib, *, since):
        def fetch(output, disk, *_):
            metrics = transfer_metrics.get()
            statuses = {}
            for code in sorted(groups):
                item = "0111393" if code == "01" else "0812002"
                rows = 0
                for offset in range(((until - (since or FIRST)).days + 1)):
                    day = (since or FIRST) + timedelta(days=offset)
                    frame = pd.DataFrame({"date": day, "store": code, "source_id": code, "product_name": names,
                                          "category": code, "price": 10.5, "in_index": True,
                                          "sub_category_number": item})
                    if revision and code == "01" and day >= date(2026, 11, 29):
                        frame.at[0, "price"] = 11.125
                    for split in range(0, products, batch_rows):
                        count, _ = stage_batch(frame.iloc[split:split+batch_rows], output / f"source-{code}",
                                               offset * products + split, {item}, compression="zstd")
                        rows += count
                    metrics["price_queries"] += 1
                    metrics["price_rows"] += len(frame)
                statuses[code] = {"status": "ok", "classified_observations": rows}
            return statuses, sum(entry["classified_observations"] for entry in statuses.values()), {}

        fetch.checkpoint_identity = {"endpoint": "simulated"}
        return fetch

    def capture(path, *args):
        path.unlink(missing_ok=True)
        records = {
            "files": [("public", ["prices", "01", "2026-11-29", "new" if revision else "old"])],
            "products": [(schema, [code, str(index), code, name, name, item, *([None] * 6)])
                         for schema, code, item in (("public", "01", "0111393"), ("s88", "08", "0812002"))
                         for index, name in enumerate(names)],
            "runs": [(schema, ["1", "2026-11-01", "2026-11-01", None, "success", None])
                     for schema in ("public", "s88")],
        }
        with closing(sqlite3.connect(path)) as db, db:
            for table, fields in metadata.TABLES.items():
                db.execute(f"CREATE TABLE {table} ({','.join(('schema', *fields))})")
                db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in ('schema', *fields))})",
                               ((schema, *("0" if value is None else "1" + value for value in row))
                                for schema, row in records[table]))
        args[-2]()  # Sample allocated disk with the synthetic metadata file present.
        return {name: len(rows) for name, rows in records.items()}

    def update(root, mode):
        result = archive.update(root, "2026-11", END, SOURCES, mode=mode)
        result["simulated_metadata_snapshot_rows"] = 2 * (2 * products + 3) if mode == "change-aware" else 0
        return result

    def calculate(root, preview):
        start = time.perf_counter()
        prepare = archive.engine_provider(root, "current", "2026-11", END, allow_change_aware_preview=preview)
        result = engine.reconcile(root, prepare, base="2026-11", until=END)
        return {"wall_seconds": time.perf_counter() - start, "divisions": sorted(result["calculated"])}

    with TemporaryDirectory(prefix="change-aware-profile-") as temp,             patch.object(engine, "postgres_snapshot", provider), patch.object(metadata, "capture", capture):
        root = Path(temp)
        preview, full = root / "preview", root / "full"
        output = {"baseline": update(preview, "change-aware")}
        calculate(preview, True)
        update(full, "full")
        calculate(full, False)
        output["no_change"] = update(preview, "change-aware")
        output["no_change_calculation"] = calculate(preview, True)
        revision = True
        output["changed_preview"] = update(preview, "change-aware")
        output["changed_full"] = update(full, "full")
        assert archive.validate(archive.resolve_version(preview / "archive"))["partitions"] == archive.validate(
            archive.resolve_version(full / "archive"))["partitions"]
        output["preview_calculation"] = calculate(preview, True)
        output["full_calculation"] = calculate(full, False)
        return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", type=int, default=820)
    args = parser.parse_args()
    if args.products < 1:
        parser.error("--products must be positive")
    print(json.dumps(run(args.products), indent=2))
