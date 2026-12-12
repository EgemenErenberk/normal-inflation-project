"""Build Task 3.4 monthly item output from bounded read-only PostgreSQL extracts."""

import argparse
from collections import OrderedDict
import json
from contextlib import closing, nullcontext
from contextvars import ContextVar
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..database import SessionLocal
from ..engine.bounded_product_index import build
from ..engine.product_index import Settings, normalise_item_code
from .market_data import CATEGORY_SCHEMA_MAP

transfer_metrics = ContextVar("postgres_transfer_metrics", default=None)


def streamed_frames(db, statement, params, batch_rows):
    """Request a server-side cursor and close it even if a consumer fails."""
    result = db.execute(text(statement).execution_options(yield_per=batch_rows), params)
    metrics = transfer_metrics.get()
    if metrics is not None:
        metrics["price_queries"] += 1
    try:
        columns = list(result.keys())
        for batch in result.partitions(batch_rows):
            if metrics is not None:
                metrics["price_rows"] += len(batch)
            yield pd.DataFrame.from_records(batch, columns=columns, coerce_float=True)
    finally:
        result.close()


def enrich_prices(db, schema, prices, code, product_cache, cache_entries, metadata_db=None):
    """Resolve metadata for the current batch with a bounded LRU across batches."""
    ids = [int(value) for value in prices.raw_product_id.unique()]
    metadata = {}
    for identifier in ids:
        if identifier in product_cache:
            metadata[identifier] = product_cache[identifier]
            product_cache.move_to_end(identifier)
    unseen = [identifier for identifier in ids if identifier not in metadata]
    if metadata_db is not None:
        for offset in range(0, len(unseen), 500):
            keys = unseen[offset:offset + 500]
            placeholders = ",".join("?" for _ in keys)
            for identifier, name, source, item in metadata_db.execute(
                f"SELECT id, name, source, item FROM products WHERE id IN ({placeholders})", keys,
            ):
                metadata[identifier] = (name, source, item) if name is not None else None
        unseen = [identifier for identifier in unseen if identifier not in metadata]
    for offset in range(0, len(unseen), 5000):
        batch = unseen[offset:offset + 5000]
        found = {row.raw_product_id: tuple(row[1:]) for row in db.execute(text(f"""
            SELECT id AS raw_product_id, product_name, source_id::text AS source_id,
                   coicop_code AS sub_category_number
            FROM {schema}.raw_products
            WHERE category = :code AND id = ANY(:ids) AND product_name IS NOT NULL
        """), {"code": code, "ids": batch})}
        metrics = transfer_metrics.get()
        if metrics is not None:
            metrics["metadata_queries"] += 1
            metrics["metadata_rows"] += len(found)
        for identifier in batch:
            metadata[identifier] = found.get(identifier)
        if metadata_db is not None:
            metadata_db.executemany("INSERT INTO products VALUES (?, ?, ?, ?)", (
                (identifier, *(metadata[identifier] or (None, None, None))) for identifier in batch
            ))
    if cache_entries:
        for identifier in ids:
            product_cache[identifier] = metadata[identifier]
            product_cache.move_to_end(identifier)
            if len(product_cache) > cache_entries:
                product_cache.popitem(last=False)
    # Keep the observation order and duplicates. Products without metadata were
    # also excluded by the former inner join.
    keys = prices.pop("raw_product_id")
    positions = [i for i, identifier in enumerate(keys) if metadata[int(identifier)] is not None]
    if not positions:
        return pd.DataFrame()
    if len(positions) != len(prices):
        keys = keys.iloc[positions]
        prices = prices.iloc[positions].reset_index(drop=True)
    product_columns = zip(*(metadata[int(identifier)] for identifier in keys))
    for column, values in zip(("product_name", "source_id", "sub_category_number"), product_columns):
        prices[column] = values
    prices["store"] = prices["source_id"]
    prices["category"] = code
    prices["in_index"] = True
    return prices


def extract_foreign_chunk(db, schema, params, product_cache, batch_rows, cache_entries, metadata_db=None):
    # Date-filter the foreign prices before resolving IDs. A join across foreign
    # tables can time out even if the driver fetches its result in batches.
    with closing(streamed_frames(db, f"""
        SELECT raw_product_id, price_date AS date, price
        FROM {schema}.raw_prices
        WHERE category = :code AND price_date >= :start AND price_date < :end
          AND price > 0 AND price::text NOT IN ('NaN', 'Infinity')
    """, params, batch_rows)) as batches:
        for prices in batches:
            yield enrich_prices(db, schema, prices, params["code"], product_cache, cache_entries, metadata_db)


def extract_month(db, period, divisions, until, product_cache, batch_rows=8192, cache_entries=16384,
                  metadata_db=None, *, since=None, on_chunk_end=None):
    for code in divisions:
        schema = CATEGORY_SCHEMA_MAP[code]
        start = max(period.start_time.date(), since) if since is not None else period.start_time.date()
        end = min((period + 1).start_time.date(), until + timedelta(days=1))
        while start < end:
            chunk_end = end if schema == "public" else min(end, start + timedelta(days=7))
            params = {"code": code, "start": start, "end": chunk_end}
            if schema != "public":
                yield from extract_foreign_chunk(db, schema, params, product_cache, batch_rows, cache_entries, metadata_db)
            else:
                yield from streamed_frames(db, f"""
                    SELECT r.price_date AS date, r.price, p.product_name,
                           p.source_id::text AS store, p.source_id::text AS source_id,
                           p.category AS category, p.coicop_code AS sub_category_number,
                           TRUE AS in_index
                    FROM {schema}.raw_prices r
                    JOIN {schema}.raw_products p
                      ON p.id = r.raw_product_id AND p.category = r.category
                    WHERE r.category = :code AND r.price_date >= :start AND r.price_date < :end
                      AND r.price > 0 AND r.price::text NOT IN ('NaN', 'Infinity')
                      AND p.product_name IS NOT NULL
                """, params, batch_rows)
            if on_chunk_end is not None:
                on_chunk_end(chunk_end)
            start = chunk_end


def stage_batch(frame, source_dir, batch_number, item_codes, *, compression="snappy", compression_level=None):
    raw_codes = frame["sub_category_number"].astype(str)
    canonical = raw_codes.map({value: normalise_item_code(value) for value in raw_codes.unique()})
    grouped = frame.loc[canonical.isin(item_codes)].groupby([canonical.str[:2], frame["date"]])
    rows_written = bytes_written = 0
    for (item_group, day), rows in grouped:
        directory = source_dir / item_group / day.isoformat()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{batch_number:012d}.parquet"
        rows.to_parquet(path, index=False, compression=compression, compression_level=compression_level)
        rows_written += len(rows)
        bytes_written += path.stat().st_size
    return rows_written, bytes_written


def metadata_store(path):
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA cache_size = -2048")
    connection.execute("PRAGMA journal_mode = OFF")
    connection.execute("PRAGMA synchronous = OFF")
    connection.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, source TEXT, item TEXT)")
    return connection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="2026-02")
    parser.add_argument("--until", required=True, type=date.fromisoformat)
    parser.add_argument("--divisions", nargs="+", required=True, choices=CATEGORY_SCHEMA_MAP)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=60, help="Query timeout in seconds")
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--cache-entries", type=int, default=16384)
    parser.add_argument("--calculation-batch-rows", type=int, default=8192)
    parser.add_argument("--partition-rows", type=int, default=16000)
    parser.add_argument("--scratch-mib", type=int, default=1024)
    parser.add_argument("--allow-partial", action="store_true", help="Keep successful groups and report failures")
    args = parser.parse_args()
    args.divisions = list(dict.fromkeys(args.divisions))
    base = pd.Period(args.base, freq="M")
    if args.until < base.start_time.date():
        parser.error("--until must be within or after the base month")
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.batch_rows < 1 or args.cache_entries < 0:
        parser.error("--batch-rows must be positive and --cache-entries must be nonnegative")
    if min(args.calculation_batch_rows, args.partition_rows, args.scratch_mib) < 1:
        parser.error("calculation resource limits must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("--out must be empty to prevent mixing different runs")
    unit_script = Path(__file__).resolve().parents[1] / "engine" / "unit_normalization_2026_EN.py"
    settings = Settings(reference=str(base), periods=("month",))
    data = Path(__file__).resolve().parents[3] / "data"
    hierarchy = pd.read_csv(data / "coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    item_codes = set(hierarchy.loc[hierarchy.level.eq("7"), "code"])
    sources = {}
    computed = {}
    with TemporaryDirectory(dir=args.out) as directory:
        stage = Path(directory)
        for code in args.divisions:
            source_dir = stage / f"source-{code}"
            last_observed = {}
            first_observed = {}
            observations = classified_observations = staged_bytes = 0
            metadata_path = stage / f"metadata-{code}.sqlite"
            store = (nullcontext() if CATEGORY_SCHEMA_MAP[code] == "public"
                     else closing(metadata_store(metadata_path)))
            try:
                with store as metadata_db, SessionLocal() as db:
                    db.execute(text("SET TRANSACTION READ ONLY"))
                    db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"),
                               {"timeout": f"{args.timeout}s"})
                    product_cache = OrderedDict()
                    batch_number = 0
                    for period in pd.period_range(base - 1, args.until, freq="M"):
                        with closing(extract_month(db, period, [code], args.until, product_cache,
                                                   args.batch_rows, args.cache_entries, metadata_db)) as batches:
                            for frame in batches:
                                if frame.empty:
                                    continue
                                observations += len(frame)
                                latest = frame["date"].max()
                                earliest = frame["date"].min()
                                first_observed[str(period)] = min(earliest, first_observed.get(str(period), earliest))
                                last_observed[str(period)] = max(latest, last_observed.get(str(period), latest))
                                rows_written, bytes_written = stage_batch(frame, source_dir, batch_number, item_codes)
                                classified_observations += rows_written
                                staged_bytes += bytes_written
                                batch_number += 1
                            frame = None
                    product_cache.clear()
                sources[code] = {"status": "ok" if source_dir.exists() else "no_classified_prices"}
            except (pd.errors.DatabaseError, SQLAlchemyError) as error:
                cause = error.__cause__ if isinstance(error, pd.errors.DatabaseError) else error
                state = getattr(getattr(cause, "orig", None), "sqlstate", None)
                sources[code] = {"status": state or "database_unavailable"}
                if not args.allow_partial:
                    parser.exit(1, f"Extraction failed for source group {code}: {sources[code]['status']}\n")
            finally:
                if metadata_path.exists():
                    metadata_bytes = metadata_path.stat().st_size
                    metadata_path.unlink()
                else:
                    metadata_bytes = 0
            sources[code]["last_observed_by_month"] = {
                month: day.isoformat() for month, day in last_observed.items()
            }
            sources[code]["first_observed_by_month"] = {
                month: day.isoformat() for month, day in first_observed.items()
            }
            sources[code].update(observations=observations, classified_observations=classified_observations,
                                 staged_bytes=staged_bytes, metadata_bytes=metadata_bytes)
            print("source", code, sources[code], flush=True)

        extraction = {"base": str(base), "from": (base - 1).start_time.date().isoformat(),
                      "until": str(args.until), "source_groups": sources}
        (stage / "extraction.json").write_text(json.dumps(extraction, indent=2), encoding="utf-8")
        output = stage / "results"
        output.mkdir()
        calculations = {}
        for item_group in CATEGORY_SCHEMA_MAP:
            files = []
            for source_code, source in sources.items():
                if source["status"] != "ok":
                    continue
                for path in sorted((stage / f"source-{source_code}" / item_group).glob("*/*.parquet")):
                    files.append((date.fromisoformat(path.parent.name), path))
            if not files:
                continue
            # Stable date sort preserves source/category and batch order within a day.
            files.sort(key=lambda pair: pair[0])
            result = build(stage, str(unit_script), settings=settings, out_dir=output,
                           divisions=[item_group], input_files=files, batch_rows=args.calculation_batch_rows,
                           partition_rows=args.partition_rows, scratch_mib=args.scratch_mib)
            computed[item_group] = result["info"]["periods"]["month"]
            calculations[item_group] = {name: result["info"].get(name) for name in
                                        ("observations", "seconds", "cpu_seconds", "peak_rss_mib", "scratch_peak_bytes")}
            print("item", item_group, computed[item_group], flush=True)
            del result
        report = {**extraction, "item_groups": computed, "calculations": calculations,
                  "temporary_parquet_bytes": sum(group["staged_bytes"] for group in sources.values()),
                  "batch_rows": args.batch_rows, "cache_entries": args.cache_entries}
        (output / "groups.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        for entry in sorted(output.iterdir(), key=lambda path: path.name == "groups.json"):
            entry.rename(args.out / entry.name)


if __name__ == "__main__":
    main()
