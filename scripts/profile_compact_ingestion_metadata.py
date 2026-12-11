"""Reproduce the format 1 versus format 2 metadata lifecycle without PostgreSQL."""
from contextlib import closing
from datetime import date
import argparse
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time

from backend.app.engine.bounded_product_index import memory
from backend.app.services import ingestion_metadata as compact
from backend.app.services.index_checkpoints import DiskBudget
from backend.app.services.incremental_index import REPO
from backend.app.services.market_data import CATEGORY_SCHEMA_MAP
from scripts.profile_index_baseline import load_baseline

MIB = 2**20
CATEGORIES = {schema: sorted(code for code, owner in CATEGORY_SCHEMA_MAP.items() if owner == schema)
              for schema in compact.SCHEMAS}
BRANDS = ("Anatolian Market Select", "Home Collection", "Daily Essentials", "Urban Goods", "Bosphorus Living")
GROUPS = ("Rice grain family pack", "Natural mineral water", "Compact automatic appliance",
          "Organic pantry essentials", "Sensitive skin laundry detergent", "Moisturizing intensive care")


class LegacyWriter:
    def __init__(self, db):
        self.db = db
        for table, columns in compact.TABLES.items():
            fields = ",".join(f"{column} TEXT NOT NULL" for column in ("schema", *columns))
            db.execute(f"CREATE TABLE {table} ({fields}, PRIMARY KEY({compact.KEYS[table]})) WITHOUT ROWID")
        db.execute("CREATE INDEX product_source ON products(schema,source_id,category)")

    def __call__(self, name, schema, batch):
        params = ",".join("?" for _ in range(len(compact.TABLES[name]) + 1))
        self.db.executemany(f"INSERT INTO {name} VALUES ({params})", ((schema, *row) for row in batch))


def source(number):
    return f"1retail-observation-source/marketplace/branch-{number % 2800:04d}"


def row_for(table, number, schema, changed):
    if table == "products":
        brand = BRANDS[number % len(BRANDS)]
        pack = str((number % 19 + 1) * 100)
        group = GROUPS[(number // 7) % len(GROUPS)]
        title = f"{brand} {group} {pack} g Special Edition SKU-{(number * 2789) % 10000019:08d}"
        key = title.lower().replace(" ", "-")
        category = CATEGORIES[schema][number % len(CATEGORIES[schema])]
        return ("1" + category, "1" + str(number), source(number), "1" + title, "1" + key,
                "10111393" if number != changed else "10812002", "1" + category, "101113",
                "1" + brand, "1" + pack, "1g", "1" if number % 4 else "0")
    if table == "files":
        return (f"1prices/snapshots/{schema}/{number:06d}.csv", source(number),
                f"12026-11-{number % 30 + 1:02d}", f"1{(number * 987654323):040x}")
    return ("1" + str(number), "12026-11-02 00:03:00", "12026-11-02 00:05:00", "0", "1success", "0")


def feed(products, files, runs, consume, changed=None):
    for table, size in (("files", files), ("runs", runs), ("products", products)):
        for index, schema in enumerate(compact.SCHEMAS):
            numbers = range(index, size, len(compact.SCHEMAS))
            for start in range(0, len(numbers), 8192):
                consume(table, schema, [row_for(table, number, schema, changed) for number in numbers[start:start+8192]])


def make_snapshot(path, writer, products, files, runs, changed=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA cache_size=-4096")
        feed(products, files, runs, writer(db), changed)


def dbstat(path):
    with closing(sqlite3.connect(path)) as db:
        try:
            return dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
        except sqlite3.OperationalError:
            roots = dict(db.execute("SELECT name,rootpage FROM sqlite_schema WHERE rootpage > 0"))
    # The bundled Windows SQLite can omit dbstat. Count B-tree and overflow
    # pages from the database file using the same roots as dbstat.
    with path.open("rb") as stream:
        header = stream.read(100)
        page_size = int.from_bytes(header[16:18], "big")
        page_size = 65536 if page_size == 1 else page_size
        usable = page_size - header[20]
        minimum = ((usable - 12) * 32) // 255 - 23

        def number(data, position, width=4):
            return int.from_bytes(data[position:position + width], "big")

        def varint(data, offset):
            value = 0
            for index in range(9):
                byte = data[offset + index]
                if index == 8:
                    return (value << 8) | byte, offset + 9
                value = (value << 7) | (byte & 127)
                if byte < 128:
                    return value, offset + index + 1

        def page(number):
            stream.seek((number - 1) * page_size)
            data = stream.read(page_size)
            if len(data) != page_size:
                raise ValueError("Invalid B-tree page")
            return data

        sizes = {}
        visited = set()
        for name, root in {"sqlite_schema": 1, **roots}.items():
            count = 0
            pending = [root]
            while pending:
                current = pending.pop()
                if current in visited:
                    raise ValueError("SQLite page belongs to multiple B-trees")
                visited.add(current)
                data = page(current)
                count += 1
                offset = 100 if current == 1 else 0
                kind = data[offset]
                interior = kind in (2, 5)
                if interior:
                    pending.append(number(data, offset + 8))
                cells = offset + (12 if interior else 8)
                for index in range(number(data, offset + 3, 2)):
                    position = number(data, cells + 2 * index, 2)
                    if interior:
                        pending.append(number(data, position))
                        position += 4
                    if kind == 5:
                        continue
                    payload, position = varint(data, position)
                    if kind == 13:
                        _, position = varint(data, position)
                    maximum = usable - 35 if kind == 13 else ((usable - 12) * 64) // 255 - 23
                    if payload <= maximum:
                        continue
                    local = minimum + (payload - minimum) % (usable - 4)
                    if local > maximum:
                        local = minimum
                    overflow = number(data, position + local)
                    while overflow:
                        if overflow in visited:
                            raise ValueError("Duplicate SQLite overflow page")
                        visited.add(overflow)
                        count += 1
                        overflow = number(page(overflow), 0)
            sizes[name] = count * page_size
        sizes["other_pages"] = path.stat().st_size - sum(sizes.values())
        return sizes


def run(mode, products, files, runs):
    writer = LegacyWriter if mode == "legacy" else compact.SnapshotWriter
    implementation = (load_baseline("services", "ingestion_metadata", "0466e2f")
                      if mode == "legacy" else compact)
    with TemporaryDirectory(prefix="compact-metadata-profile-") as directory:
        root = Path(directory)
        prior, before, after = (root / name for name in ("prior.sqlite", "before.sqlite", "after.sqlite"))
        make_snapshot(prior, writer, products, files, runs)
        start, cpu = time.perf_counter(), time.process_time()
        make_snapshot(before, writer, products, files, runs)
        capture = time.perf_counter() - start
        same_start = time.perf_counter()
        assert implementation.same_metadata(before, prior)
        comparison = time.perf_counter() - same_start
        verify_start = time.perf_counter()
        if mode == "legacy":
            make_snapshot(after, writer, products, files, runs)
            assert implementation.same_metadata(before, after)
        else:
            with closing(compact.connect_readonly(before)) as db:
                verifier = compact.SnapshotVerifier(db)
                feed(products, files, runs, verifier)
                verifier.finish()
        verification = time.perf_counter() - verify_start
        working = before.stat().st_size + (after.stat().st_size if after.exists() else 0)
        wall, elapsed_cpu = time.perf_counter() - start, time.process_time() - cpu
        peak_rss = memory()[1]
        snapshot_bytes = before.stat().st_size
        lifecycle = working + prior.stat().st_size
        breakdown = dbstat(before)
        window = dict(sources=set(CATEGORY_SCHEMA_MAP), first=date(2026, 10, 1),
                      cutoff=date(2026, 11, 30), old_cutoff=date(2026, 11, 30))
        unchanged = implementation.refresh_scopes(before, prior, **window)
        assert unchanged == {}
        after.unlink(missing_ok=True)
        before.unlink()
        make_snapshot(before, writer, min(products, 20000), files, runs, 1)
        prior.unlink()
        make_snapshot(prior, writer, min(products, 20000), files, runs)
        changed = implementation.refresh_scopes(before, prior, **window)
        expected = CATEGORIES[compact.SCHEMAS[1]][1 % len(CATEGORIES[compact.SCHEMAS[1]])]
        assert changed == {expected: window["first"]}
        return {"mode": mode, "products": products, "files": files, "runs": runs,
                "snapshot_bytes": snapshot_bytes,
                "dbstat": breakdown,
                "capture_seconds": capture, "comparison_seconds": comparison, "post_verification_seconds": verification,
                "wall_seconds": wall, "cpu_seconds": elapsed_cpu, "process_peak_rss_mib": peak_rss,
                "temporary_snapshot_bytes": working, "total_lifecycle_snapshot_bytes": lifecycle,
                "simultaneous_snapshots": 3 if mode == "legacy" else 2,
                "unchanged_scopes": unchanged, "changed_scopes": {code: str(day) for code, day in changed.items()}}


def live(root, timeout, disk_mib, scratch_mib, min_free_mib):
    root = root.resolve()
    if root.is_relative_to(REPO):
        raise ValueError("Live probe root must be outside the checkout")
    root.mkdir(parents=True, exist_ok=False)
    pending = root / ".pending"
    pending.mkdir()
    path = pending / "metadata.sqlite"
    disk = DiskBudget(root, disk_mib * MIB, min_free_mib * MIB)
    disk.context = {"phase": "compact_metadata_probe"}
    sources = set(CATEGORY_SCHEMA_MAP)
    start, cpu = time.perf_counter(), time.process_time()
    counts = compact.capture(path, sources, timeout, 8192, disk, scratch_mib)
    captured = time.perf_counter()
    if compact.verify(path, sources, timeout, 8192, disk) != counts:
        raise ValueError("Ingestion counts changed while verifying live probe")
    finished = time.perf_counter()
    peak = memory()[1]
    return {"rows": counts, "capture_seconds": captured - start, "post_verification_seconds": finished - captured,
            "cpu_seconds": time.process_time() - cpu, "process_peak_rss_mib": peak,
            "snapshot_bytes": path.stat().st_size, "dbstat": dbstat(path),
            "peak_managed_bytes": disk.peak, "simultaneous_snapshots": 1}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["legacy", "compact"])
    parser.add_argument("--products", type=int, default=1943992)
    parser.add_argument("--files", type=int, default=36393)
    parser.add_argument("--runs", type=int, default=108)
    parser.add_argument("--live-state", type=Path)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--disk-mib", type=int, default=1536)
    parser.add_argument("--scratch-mib", type=int, default=768)
    parser.add_argument("--min-free-mib", type=int, default=256)
    args = parser.parse_args()
    if args.products < 2 or min(args.files, args.runs) < 0:
        parser.error("At least two products and nonnegative file/run counts are required")
    if args.live_state:
        if args.mode != "compact" or min(args.timeout, args.disk_mib, args.scratch_mib) < 1 or args.min_free_mib < 0:
            parser.error("Live probes require compact mode and valid resource limits")
        result = live(args.live_state, args.timeout, args.disk_mib, args.scratch_mib, args.min_free_mib)
    else:
        result = run(args.mode, args.products, args.files, args.runs)
    print(json.dumps(result, indent=2))
