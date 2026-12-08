"""Disk-backed product index. The in-memory engine remains the regression reference."""

from collections import OrderedDict
from contextlib import ExitStack, closing
from dataclasses import asdict
from datetime import date, datetime
from itertools import groupby, islice
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import product_index as pi


RAW = ["source_id", "sub_category_number", "product_name", "day", "price", "store", "category", "in_index"]
EPOCH = date(1970, 1, 1)
ITEM_STRINGS = ("period_type", "period", "sub_category_number", "category", "ref_period", "bridged_from")
ITEM_BOOLS = {"in_index", "link_ok", "comparable", "gap", "is_complete"}
ITEM_FLOATS = {"link", "index", "change_prev"}


def memory():
    if sys.platform.startswith("linux"):
        readings = {}
        with open("/proc/self/status", encoding="utf-8") as status:
            for line in status:
                name, _, value = line.partition(":")
                if name in {"VmRSS", "VmHWM"}:
                    readings[name] = round(int(value.split()[0]) / 1024, 2)
        return readings.get("VmRSS"), readings.get("VmHWM")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                        ("current", ctypes.c_size_t), ("rest", ctypes.c_size_t * 6)]

        counters = Counters()
        counters.size = ctypes.sizeof(counters)
        get_handle = ctypes.windll.kernel32.GetCurrentProcess
        get_handle.restype = wintypes.HANDLE
        get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
        get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        if get_memory(get_handle(), ctypes.byref(counters), counters.size):
            return round(counters.current / 2**20, 2), round(counters.peak / 2**20, 2)
    return None, None


class Monitor:
    def __init__(self, path, division, check_disk=None):
        self.path = path
        self.check_disk = check_disk
        self.division = division
        self.wall = time.perf_counter()
        self.cpu = time.process_time()
        self.scratch_peak = 0
        self.peak_rss_mib = None

    def __call__(self, stage, **counts):
        if self.check_disk is not None:
            self.check_disk(stage == "calculation_done")
        rss, peak = memory()
        self.peak_rss_mib = peak
        scratch = self.path.stat().st_size if self.path.exists() else 0
        self.scratch_peak = max(scratch, self.scratch_peak)
        print(json.dumps({"stage": stage, "division": self.division, "rss_mib": rss, "peak_rss_mib": peak,
                          "wall_seconds": round(time.perf_counter() - self.wall, 3),
                          "cpu_seconds": round(time.process_time() - self.cpu, 3),
                          "sqlite_bytes": scratch, **counts}), file=sys.stderr, flush=True)


def scratch_database(path, scratch_mib):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode = OFF")
    db.execute("PRAGMA synchronous = OFF")
    db.execute("PRAGMA temp_store = FILE")
    db.execute("PRAGMA cache_size = -8192")
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    db.execute(f"PRAGMA max_page_count = {scratch_mib * 2**20 // page_size}")
    db.executescript("""
        CREATE TABLE source (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                             store TEXT, category TEXT, in_index INTEGER);
        CREATE TABLE item (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, first_source INTEGER);
        CREATE TABLE normalized (id INTEGER PRIMARY KEY, basis TEXT NOT NULL, unit TEXT NOT NULL, key TEXT NOT NULL,
                                 UNIQUE(basis, unit, key));
        CREATE TABLE name (id INTEGER PRIMARY KEY, raw TEXT NOT NULL UNIQUE, normalized INTEGER NOT NULL);
        CREATE TABLE identity (id INTEGER PRIMARY KEY, source INTEGER NOT NULL, item INTEGER NOT NULL,
                               normalized INTEGER NOT NULL, UNIQUE(source, item, normalized));
        CREATE TABLE raw (identity INTEGER NOT NULL, seq INTEGER NOT NULL, name INTEGER NOT NULL,
                          day INTEGER NOT NULL, price REAL NOT NULL, PRIMARY KEY(identity, seq)) WITHOUT ROWID;
        CREATE TABLE source_days (source INTEGER, month INTEGER, day INTEGER,
                                  PRIMARY KEY(source, month, day)) WITHOUT ROWID;
        CREATE TABLE products (
            kind TEXT, item TEXT, p INTEGER, kc INTEGER, store TEXT, unit_basis INTEGER,
            logp REAL, matched INTEGER, outlier INTEGER, log_relative REAL,
            PRIMARY KEY (kind, item, p, kc)
        ) WITHOUT ROWID;
    """)
    return db


def stage_observations(db, files, division, unit_mod, batch_rows, monitor):
    descriptions = OrderedDict()
    rows = 0
    for number, (observed, path) in enumerate(files):
        day = (observed - EPOCH).days
        month = (observed.year - 1970) * 12 + observed.month - 1
        with closing(pq.ParquetFile(path)) as parquet:
            batches = parquet.iter_batches(batch_size=batch_rows, columns=pi.READ_COLUMNS, use_threads=False)
            for batch in batches:
                rows += stage_batch(db, batch, division, day, month, unit_mod, descriptions, rows)
                if monitor.check_disk is not None:
                    monitor.check_disk()
        if (number + 1) % 100 == 0:
            monitor("read_days_progress", files=number + 1, observations=rows)
    db.commit()
    return rows


def describe_ids(db, names, unit_mod, descriptions):
    found = {name: descriptions[name] for name in names if name in descriptions}
    missing = [name for name in names if name not in found]
    for start in range(0, len(missing), 500):
        batch_names = missing[start:start + 500]
        placeholders = ",".join("?" for _ in batch_names)
        found.update((name, (identifier, normalized)) for name, identifier, normalized in db.execute(
            f"SELECT raw, id, normalized FROM name WHERE raw IN ({placeholders})", batch_names,
        ))
    missing = [name for name in missing if name not in found]
    if missing:
        desc = pi.describe_names(pd.Series(missing, dtype=str), unit_mod)
        for name, basis, unit, key in zip(missing, desc.basis, desc.unit, desc.base_key):
            values = (basis, unit, key)
            db.execute("INSERT OR IGNORE INTO normalized(basis,unit,key) VALUES (?,?,?)", values)
            normalized = db.execute("SELECT id FROM normalized WHERE basis=? AND unit=? AND key=?", values).fetchone()[0]
            identifier = db.execute("INSERT INTO name(raw,normalized) VALUES (?,?)", (name, normalized)).lastrowid
            found[name] = (identifier, normalized)
    for name in names:
        descriptions[name] = found[name]
        descriptions.move_to_end(name)
        if len(descriptions) > 8192:
            descriptions.popitem(last=False)
    return found


def stage_batch(db, batch, division, day, month, unit_mod, descriptions, offset):
    frame = batch.to_pandas()
    frame = frame.loc[frame.price.gt(0)].copy()
    raw_codes = frame.sub_category_number.astype(str)
    frame["item"] = raw_codes.map({code: pi.normalise_item_code(code) for code in raw_codes.unique()})
    wrong = frame.source_id.eq("07_Transport/VehiclePrices/Arabam") & frame.item.isin(["0722101", "0722201"])
    frame = frame.loc[~wrong & frame.item.str.startswith(division)]
    if frame.empty:
        return 0
    names = describe_ids(db, frame.product_name.unique().tolist(), unit_mod, descriptions)
    sources = {}
    for row in frame.drop_duplicates("source_id").itertuples(index=False):
        source = str(row.source_id)
        db.execute("INSERT OR IGNORE INTO source(name,store,category,in_index) VALUES (?,?,?,?)",
                   (source, str(row.store), str(row.category), bool(row.in_index)))
        sources[source] = db.execute("SELECT id FROM source WHERE name=?", (source,)).fetchone()[0]
    items = {}
    for row in frame.drop_duplicates("item").itertuples(index=False):
        db.execute("INSERT OR IGNORE INTO item(code,first_source) VALUES (?,?)", (row.item, sources[str(row.source_id)]))
        items[row.item] = db.execute("SELECT id FROM item WHERE code=?", (row.item,)).fetchone()[0]
    db.executemany("INSERT OR IGNORE INTO source_days VALUES (?,?,?)",
                   ((source, month, day) for source in sources.values()))

    identities = {}
    def observations():
        fields = frame[["source_id", "item", "product_name", "price"]]
        for sequence, (source, item, name, price) in enumerate(fields.itertuples(index=False, name=None), offset):
            raw_name, normalized = names[name]
            # Complete equality of the normalized fields is enforced in SQLite.
            # Hotel lead times and R18 are still resolved on complete histories.
            key = (sources[str(source)], items[item], normalized)
            identity = identities.get(key)
            if identity is None:
                existing = db.execute("SELECT id FROM identity WHERE source=? AND item=? AND normalized=?", key).fetchone()
                identity = (existing[0] if existing else
                            db.execute("INSERT INTO identity(source,item,normalized) VALUES (?,?,?)", key).lastrowid)
                identities[key] = identity
            yield identity, sequence, raw_name, day, float(price)

    db.executemany("INSERT INTO raw VALUES (?,?,?,?,?)", observations())
    return len(frame)


def classify_monthly(db):
    # Median of distinct observed days over months with any observations.
    return {row[0] for row in db.execute("""
        WITH months AS (
            SELECT source, month, count(*) AS days FROM source_days GROUP BY source, month
        ), ranked AS (
            SELECT source, days, row_number() OVER (PARTITION BY source ORDER BY days) AS rank,
                count(*) OVER (PARTITION BY source) AS months FROM months
        )
        SELECT s.name FROM ranked r JOIN source s ON r.source=s.id
        WHERE months >= 2 AND rank IN ((months + 1)/2, (months + 2)/2)
        GROUP BY r.source HAVING avg(days) <= 3
    """)}


def raw_partitions(db, partition_rows):
    # Two consecutive records with the same logical identity never straddle
    # partitions. A pathological individual series fails explicitly.
    cursor = db.execute("""
        SELECT r.identity, s.name, i.code, n.raw, r.day, r.price, s.store, s.category, s.in_index
        FROM raw r CROSS JOIN identity k ON k.id=r.identity
        CROSS JOIN source s ON s.id=k.source CROSS JOIN item i ON i.id=k.item
        CROSS JOIN name n ON n.id=r.name
        ORDER BY r.identity, r.seq
    """)
    partition = []
    try:
        for _, group in groupby(cursor, key=lambda row: row[0]):
            series = list(islice(group, partition_rows + 1))
            if len(series) > partition_rows:
                raise ValueError(f"Single normalized product exceeds --partition-rows ({partition_rows})")
            if len(partition) + len(series) > partition_rows:
                yield partition
                partition = []
            partition.extend(row[1:] for row in series)
        if partition:
            yield partition
    finally:
        cursor.close()


def parquet_table(frame, strings):
    # A bridge column can be entirely NULL in one item and populated in another.
    for column in strings:
        frame[column] = frame[column].astype(pd.StringDtype())
    return pa.Table.from_pandas(frame, preserve_index=False)


def append_frame(stack, writers, frame, path, strings):
    table = parquet_table(frame, strings)
    if path not in writers:
        path.parent.mkdir(parents=True, exist_ok=True)
        writers[path] = stack.enter_context(pq.ParquetWriter(path, table.schema, compression="snappy"))
    writers[path].write_table(table)


def product_stage(db, out, division, settings, last_day, monthly, unit_mod, partition_rows, monitor):
    total_products = total_rows = 0
    with ExitStack() as stack:
        writers = {}
        with closing(raw_partitions(db, partition_rows)) as partitions:
            for number, rows in enumerate(partitions, 1):
                monitor("describe_names_begin", partition=number, rows=len(rows))
                raw = pd.DataFrame.from_records(rows, columns=RAW)
                del rows
                for field in ("product_name", "source_id", "sub_category_number", "store", "category"):
                    raw[field] = raw[field].astype("category")
                raw["in_index"] = raw.in_index.astype(bool)
                names = pd.Series(raw.product_name.cat.categories)
                desc = pi.describe_names(names, unit_mod)
                codes, keys = pd.factorize(desc.basis + "::" + desc.unit + "::" + desc.base_key)
                monitor("build_keys_begin", partition=number, distinct_names=len(names))
                daily, attrs = pi.build_keys(raw, desc, np.asarray(keys, dtype=object), codes)
                del raw, names, desc, codes, keys
                monitor("fill_intervals_begin", partition=number, observed_rows=len(daily), products=len(attrs))
                fills = pi.fill_intervals(daily, settings.fill_days, last_day)
                expanded = int((fills.end - fills.start + 1).sum())
                for kind in settings.periods:
                    monitor("product_prices_begin", partition=number, kind=kind, filled_days=expanded)
                    if kind == "day":
                        materialized = pi.carry_forward(daily, settings.fill_days, last_day)
                        pp = pi.product_prices(materialized, attrs, kind, settings, monthly)
                        del materialized
                    else:
                        pp = pi.product_prices(daily, attrs, kind, settings, monthly, fills=fills)
                    if kind != "day" or settings.daily_products:
                        finished = pi.finish_products(pp, attrs, kind, settings, last_day)
                        append_frame(stack, writers, finished, out / f"product_prices_{kind}/division={division}.parquet",
                                     ("period_type", "period", "key", "store", "source_id", "sub_category_number",
                                      "category", "price_basis", "unit"))
                        del finished
                    valid = pp.loc[pp.valid]
                    items = attrs.sub_category_number.to_numpy()
                    stores = attrs.store.to_numpy()
                    unit_basis = attrs.price_basis.eq("unit").to_numpy()
                    # Store only the fields the item phase needs. The product
                    # output includes invalid observations and is written above.
                    db.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?)", (
                        (kind, items[row.kc], int(row.p), total_products + int(row.kc),
                         stores[row.kc], int(unit_basis[row.kc]),
                         float(row.logp), bool(row.matched), bool(row.is_outlier), float(row.log_rel) if row.matched else None)
                        for row in valid.itertuples(index=False)
                    ))
                    total_rows += len(pp)
                    monitor("product_prices_done", partition=number, kind=kind, product_rows=len(pp))
                    del valid, pp
                total_products += len(attrs)
                del daily, attrs, fills
        db.commit()
    return total_products, total_rows


ITEM_SUMMARY = """
    SELECT item, p, count(*) AS n_products, count(DISTINCT store) AS n_stores,
        sum(unit_basis) AS n_unit_basis, sum(matched) AS n_matched_all, sum(outlier) AS n_outliers,
        sum(CASE WHEN matched AND NOT outlier THEN 1 ELSE 0 END) AS n_matched,
        avg(CASE WHEN matched AND NOT outlier THEN log_relative END) AS log_link
    FROM products WHERE kind = ? AND item = ? GROUP BY item, p ORDER BY p
"""


def item_stage(db, out, division, settings, last_day, monitor):
    results = {}
    for kind in settings.periods:
        summary = dict(items=0, rows=0, links_broken=0, links_bridged=0, gap_rows=0, items_comparable=0)
        basis_rows = product_rows = 0
        with ExitStack() as stack:
            writers = {}
            def bridge(item, previous, current, band):
                return db.execute("""
                    SELECT count(*), avg(b.logp - a.logp)
                    FROM products a JOIN products b
                    ON b.kind=a.kind AND b.item=a.item AND b.kc=a.kc AND b.p=?
                    WHERE a.kind=? AND a.item=? AND a.p=? AND abs(b.logp - a.logp) <= ?
                """, (current, kind, item, previous, band)).fetchone()

            for item, in_index in db.execute("""
                SELECT i.code, s.in_index FROM item i JOIN source s ON i.first_source=s.id ORDER BY i.code
            """):
                query = db.execute(ITEM_SUMMARY, (kind, item))
                raw = pd.DataFrame.from_records(query.fetchall(), columns=[col[0] for col in query.description])
                if raw.empty:
                    continue
                monitor("chain_begin", kind=kind, item=item, periods=len(raw))
                raw["log_link"] = raw.log_link.astype(float)
                frame = pi.finalize_item_index(raw, {item: bool(in_index)}, kind, settings, last_day, bridge_lookup=bridge)
                if frame.empty:
                    continue
                append_frame(stack, writers, frame, out / f"item_index_{kind}/division={division}.parquet", ITEM_STRINGS)
                summary["items"] += 1
                summary["rows"] += len(frame)
                summary["links_broken"] += int(((frame.segment > 1) & frame.period.eq(frame.ref_period)).sum())
                summary["links_bridged"] += int(frame.bridged_from.notna().sum())
                summary["gap_rows"] += int(frame.gap.sum())
                summary["items_comparable"] += int(frame.comparable.any())
                basis_rows += int(frame.n_unit_basis.sum())
                product_rows += int(frame.n_products.sum())
            if not writers:
                empty = pd.DataFrame({column: pd.Series(dtype="string" if column in ITEM_STRINGS else
                                                       bool if column in ITEM_BOOLS else float if column in ITEM_FLOATS else "int64")
                                      for column in pi.ITEM_COLUMNS})
                append_frame(stack, writers, empty, out / f"item_index_{kind}/division={division}.parquet", ITEM_STRINGS)
        summary["unit_basis_items_pct"] = round(100 * basis_rows / max(product_rows, 1), 1)
        results[kind] = summary
        monitor("item_index_done", kind=kind, **summary)
    return results


def build(prices_root, unit_script=None, *, settings=None, out_dir, divisions, input_files,
          batch_rows=8192, partition_rows=16000, scratch_mib=1024, check_disk=None):
    """Calculate a complete canonical division without holding its product dataset in RAM."""
    if len(divisions) != 1 or min(batch_rows, partition_rows, scratch_mib) < 1:
        raise ValueError("Select one canonical division and positive batch, partition and scratch limits")
    s = settings or pi.Settings(periods=("month",))
    division = divisions[0]
    since = (pd.Timestamp(s.reference + "-01") - pd.offsets.MonthBegin(1)).date()
    files = [(day, path) for day, path in input_files if day >= since]
    if not files:
        raise FileNotFoundError("No staged files in the calculation window")
    last_day = (files[-1][0] - EPOCH).days
    out = Path(out_dir)
    with TemporaryDirectory(dir=prices_root) as directory:
        path = Path(directory) / "calculation.sqlite"
        monitor = Monitor(path, division, check_disk)
        with closing(scratch_database(path, scratch_mib)) as db:
            unit_mod = pi.load_unit_module(unit_script)
            monitor("read_days_begin", files=len(files))
            stage_start = time.perf_counter()
            observations = stage_observations(db, files, division, unit_mod, batch_rows, monitor)
            staging_seconds = time.perf_counter() - stage_start
            staging_sqlite_bytes = path.stat().st_size
            monitor("monthly_sources_begin", observations=observations)
            monthly = classify_monthly(db)
            monitor("monthly_sources_done", sources=len(monthly))
            product_start = time.perf_counter()
            products, product_rows = product_stage(db, out, division, s, last_day, monthly, unit_mod, partition_rows, monitor)
            product_seconds = time.perf_counter() - product_start
            periods = item_stage(db, out, division, s, last_day, monitor)
            monitor("calculation_done", observations=observations, products=products, product_rows=product_rows)
        info = {"version": pi.__version__, "run_at": datetime.now().isoformat(timespec="seconds"),
                "prices_root": str(prices_root), "first_day": str(files[0][0]), "last_day": str(files[-1][0]),
                "unit_script": str(unit_script) if unit_script is not None else None,
                "settings": asdict(s), "divisions": divisions, "monthly_sources": sorted(monthly),
                "unclassified_rows_by_source": {}, "periods": periods, "observations": observations,
                "scratch_peak_bytes": monitor.scratch_peak, "calculation": "disk_backed",
                "products": products, "staging_seconds": round(staging_seconds, 3),
                "staging_sqlite_bytes": staging_sqlite_bytes, "product_seconds": round(product_seconds, 3),
                "peak_rss_mib": monitor.peak_rss_mib,
                "cpu_seconds": round(time.process_time() - monitor.cpu, 3),
                "seconds": round(time.perf_counter() - monitor.wall, 3)}
    (out / "index_run_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return {"info": info}

