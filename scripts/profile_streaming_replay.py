"""Run with the target checkout on PYTHONPATH. All database operations are simulated."""
from argparse import ArgumentParser
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import time

import pandas as pd

from backend.app.services import ingestion_metadata as metadata, observation_archive as archive
from backend.app.services import postgres_index as pg
from backend.app.services.index_checkpoints import DiskBudget, usage
from backend.app.engine.publication_metadata import resolve_version


SOURCES = {"07", "08"}
OCT = date(2026, 10, 1)
NOV_END = date(2026, 11, 30)
DEC = date(2026, 12, 11)


class SimulatedInterruption(Exception):
    pass


class Session:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, *_):
        pass


def benchmark(root, rows_per_day, *, exercise_budget_retry=False):
    root.mkdir(parents=True, exist_ok=True)
    calls = Counter()
    peaks = Counter()
    free = {}
    phase = "baseline"
    interruption = False
    published = None
    now = datetime.now(timezone.utc)
    catalog = [dict(id="1", status="success", started_at=now.isoformat(), finished_at=now.isoformat())]

    def run(identifier, hours, commit, data_date):
        start = now - timedelta(hours=hours)
        return dict(id=identifier, started_at=start.isoformat(), finished_at=(start + timedelta(minutes=1)).isoformat(),
                    git_commit=commit * 40, data_date=data_date)

    failed, recovered = run("28", 3, "a", None), run("29", 2, "b", "2026-12-05")
    evidence = {"format": 1, "recoveries": [{
        "schema": "s88", "raw_categories": ["07", "08"], "failed": [failed], "recovery": recovered,
        "approval": {"operator": "synthetic benchmark", "approved_at": now.isoformat(),
                     "expires_at": (now + timedelta(hours=6)).isoformat(), "decision": "approve_full_schema_replay"},
        "reconciliation": {"coverage_verified": True, "catalog_completed": True,
                           "evidence": ["deterministic fixture"], "known_exceptions": []},
    }]}

    def visit(sources, timeout, batch_rows, disk, consume):
        consume("runs", "s88", [tuple("0" if record.get(key) is None else "1" + record[key]
                                      for key in metadata.TABLES["runs"]) for record in catalog])
        return {"s88": {"runs": len(catalog), "products": 0, "files": 0}}

    def prices(db, schema, params, product_cache, batch_rows, cache_entries, metadata_db):
        calls[phase, "queries"] += 1
        if interruption and calls[phase, "queries"] == 9:
            raise SimulatedInterruption
        code = params["code"]
        item = {"07": "0713001", "08": "0812002"}[code]
        periods = range((params["end"] - params["start"]).days - 1, -1, -1)
        for offset in periods:
            day = params["start"] + timedelta(days=offset)
            if phase != "baseline" and code == "08" and day == OCT + timedelta(days=2):
                continue
            values = []
            for number in range(rows_per_day):
                price = 1 + ((number * 173 + day.toordinal() * 17) % 10000) / 100
                if phase != "baseline" and code == "07" and day == OCT and number == 0:
                    price += 0.75
                values.append((day, price, f"Product {number} 1 kg", "store", "store", code, item, True))
            values.append(values[-1])
            calls[phase, "transferred"] += len(values)
            yield pd.DataFrame(values, columns=("date", "price", "product_name", "store", "source_id", "category",
                                                "sub_category_number", "in_index"))

    original_measure = DiskBudget.measure

    def measure(disk):
        result = original_measure(disk)
        peaks[phase, "managed_bytes"] = max(peaks[phase, "managed_bytes"], result["allocated_bytes"])
        filesystem_free = result["filesystem_free_bytes"]
        free[phase] = min(free.get(phase, filesystem_free), filesystem_free)
        # Compare identical accounting even when this script runs on Phase 4.7.
        archive_path = disk.root / "archive"
        work = archive_path / ".work"
        seen = {(entry.stat().st_dev, entry.stat().st_ino) for entry in (archive_path / "versions").rglob("*")}
        # usage in Phase 4.7 does not accept a pre-populated inode set.
        temporary = 0
        for entry in work.rglob("*"):
            stat = entry.stat()
            key = stat.st_dev, stat.st_ino
            if key not in seen:
                seen.add(key)
                temporary += stat.st_blocks * 512 if hasattr(stat, "st_blocks") else stat.st_size
        peaks[phase, "temporary_unique_bytes"] = max(peaks[phase, "temporary_unique_bytes"], temporary)
        return result

    def update(state, until, mode="change-aware", **kwargs):
        return archive.update(state, "2026-11", until, SOURCES, mode=mode, min_free_mib=0, **kwargs)

    state = root / "trial"
    with patch.object(pg, "SessionLocal", Session), patch.object(pg, "extract_foreign_chunk", prices), \
            patch.object(metadata, "visit_catalog", visit), patch.object(DiskBudget, "measure", measure):
        update(state, NOV_END)
        published = resolve_version(state / "archive")
        catalog.extend((dict(failed, status="failed"), dict(recovered, status="success")))
        phase = "interrupted"
        interruption = True
        start, cpu = time.perf_counter(), time.process_time()
        try:
            update(state, DEC, recovery_evidence=evidence)
        except SimulatedInterruption:
            pass
        else:
            raise AssertionError("expected an interruption")
        elapsed = {"wall_seconds": time.perf_counter() - start, "cpu_seconds": time.process_time() - cpu}
        assert resolve_version(state / "archive") == published
        previous_inodes = {path.stat().st_ino for path in (published / "inputs").rglob("*.parquet")}
        early_reused = sum(path.stat().st_ino in previous_inodes
                           for path in (state / "archive" / ".work").rglob("*.parquet"))
        retry_options = {}
        if exercise_budget_retry:
            stale = state / "archive" / ".work" / "replay-2026-10-01" / "interrupted-scratch"
            stale.write_bytes(b"x" * (2 * 2**20))
            retry_options["disk_mib"] = 2
        phase = "retry"
        interruption = False
        result = update(state, DEC, recovery_evidence=evidence, **retry_options)
        current = resolve_version(state / "archive")
        phase = "independent_full"
        reference = root / "reference"
        update(reference, DEC, "full")
        assert archive.validate(current)["partitions"] == archive.validate(resolve_version(reference / "archive"))["partitions"]
    return {
        "accounting": "allocated_blocks" if hasattr(root.stat(), "st_blocks") else "apparent_bytes",
        "rows_per_day_per_source": rows_per_day + 1,
        "stages": {name: ({"query_calls": calls[name, "queries"], "transferred": calls[name, "transferred"],
                           "min_filesystem_free_bytes": free[name]} |
                          {key: value for (stage, key), value in peaks.items() if stage == name})
                   for name in ("baseline", "interrupted", "retry", "independent_full")},
        "interrupted_time": elapsed,
        "interrupted_reused_links": early_reused,
        "retry_result": result,
        "persistent_unique_bytes": usage((state / "archive",))["archive"],
        "full_reconciliation_parity": True,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--rows-per-day", type=int, default=1024)
    parser.add_argument("--temp-parent", type=Path)
    args = parser.parse_args()
    if args.rows_per_day < 1:
        parser.error("--rows-per-day must be positive")
    with TemporaryDirectory(dir=args.temp_parent) as directory:
        print(json.dumps(benchmark(Path(directory), args.rows_per_day), indent=2))


if __name__ == "__main__":
    main()
