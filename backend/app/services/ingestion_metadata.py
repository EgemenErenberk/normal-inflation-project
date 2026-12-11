"""Bounded, commit-bracketed ingestion metadata for preview reconciliation."""
from contextlib import closing
from datetime import date, timedelta
import sqlite3

from sqlalchemy import text

from . import postgres_index as pg
from .market_data import CATEGORY_SCHEMA_MAP
from .index_checkpoints import MIB

FORMAT = 1
TABLES = {
    "files": ("path", "source_id", "data_date", "blob_sha"),
    "products": ("category", "id", "source_id", "product_name", "product_key", "coicop_code",
                 "category_number", "sub_category_number", "brand", "pack_qty", "pack_unit", "variant_key"),
    "runs": ("id", "started_at", "finished_at", "data_date", "status", "git_commit"),
}
NAMES = {"files": "ingestion_files", "products": "raw_products", "runs": "ingestion_runs"}


def capture(path, sources, timeout, batch_rows, disk, scratch_mib):
    """Every call opens a fresh read-only transaction, including the post-check."""
    path.unlink(missing_ok=True)
    cap = disk.scratch(scratch_mib)
    schemas = {CATEGORY_SCHEMA_MAP[code] for code in sources}
    counts = {}
    try:
        with closing(sqlite3.connect(path)) as local, pg.SessionLocal() as remote:
            local.execute("PRAGMA journal_mode=OFF")
            local.execute("PRAGMA temp_store=FILE")
            local.execute("PRAGMA cache_size=-4096")
            page = local.execute("PRAGMA page_size").fetchone()[0]
            local.execute(f"PRAGMA max_page_count={cap * MIB // page}")
            remote.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            remote.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": f"{timeout}s"})
            for name, columns in TABLES.items():
                definition = ",".join(f"{column} TEXT NOT NULL" for column in ("schema", *columns))
                keys = {"files": "schema,path", "products": "schema,category,id", "runs": "schema,id"}
                local.execute(f"CREATE TABLE {name} ({definition}, PRIMARY KEY({keys[name]})) WITHOUT ROWID")
            local.execute("CREATE INDEX product_source ON products(schema,source_id,category)")
            for schema in sorted(schemas):
                counts[schema] = {}
                # Reject any unfinished ingestion, even when another run appears newer.
                running = remote.execute(text(f"""
                    SELECT 1 FROM {schema}.ingestion_runs WHERE finished_at IS NULL LIMIT 1
                """)).first()
                if running:
                    raise ValueError(f"Unfinished ingestion in {schema}")
                for name in ("runs", "files", "products"):
                    columns = TABLES[name]
                    # Text with a typed null prefix is exact across Python and FDW adapters.
                    fields = ",".join(
                        f"CASE WHEN {column} IS NULL THEN '0' ELSE '1' || {column}::text END AS {column}"
                        for column in columns
                    )
                    # A successful probe of all required columns also validates readable FDW mappings.
                    query = text(f"SELECT {fields} FROM {schema}.{NAMES[name]}")
                    params = ",".join("?" for _ in ("schema", *columns))
                    total = 0
                    with closing(remote.execute(query.execution_options(yield_per=batch_rows))) as rows:
                        for batch in rows.partitions(batch_rows):
                            local.executemany(f"INSERT INTO {name} VALUES ({params})",
                                              ((schema, *row) for row in batch))
                            total += len(batch)
                            disk.during_calculation()
                    counts[schema][name] = total
                run = remote.execute(text(f"SELECT status,finished_at FROM {schema}.ingestion_runs "
                                          "ORDER BY started_at DESC NULLS LAST,id DESC LIMIT 1")).first()
                if not run or run[0] != "success" or run[1] is None:
                    raise ValueError(f"Latest ingestion is missing, unfinished or unsuccessful in {schema}")
                replay = remote.execute(text(f"SELECT status,finished_at FROM {schema}.ingestion_runs "
                                             "WHERE data_date IS NOT NULL OR status IS DISTINCT FROM 'success' "
                                             "ORDER BY started_at DESC NULLS LAST,id DESC LIMIT 1")).first()
                if replay and (replay[0] != "success" or replay[1] is None):
                    raise ValueError(f"Latest material ingestion did not succeed in {schema}")
            local.commit()
    finally:
        disk.scratch_reserved = 0
    disk()
    return counts


def value(encoded):
    return encoded[1:] if encoded.startswith("1") else None


def attach(db, path):
    db.execute("ATTACH DATABASE ? AS prior", (path.resolve().as_uri() + "?mode=ro",))
    db.execute("PRAGMA temp_store=FILE")
    db.execute("PRAGMA cache_size=-4096")


def differences(db, table, side):
    other = "prior" if side == "main" else "main"
    keys = {"files": "schema,path", "products": "schema,category,id", "runs": "schema,id"}[table].split(",")
    key_match = " AND ".join(f"a.{key}=b.{key}" for key in keys)
    equality = " AND ".join(f"a.{column}=b.{column}" for column in TABLES[table])
    return db.execute(f"""SELECT a.* FROM {side}.{table} a WHERE NOT EXISTS
        (SELECT 1 FROM {other}.{table} b WHERE {key_match} AND {equality})""")


def same_metadata(left, right):
    with closing(sqlite3.connect(left.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        attach(db, right)
        return all(differences(db, table, side).fetchone() is None
                   for table in TABLES for side in ("main", "prior"))


def refresh_scopes(current, previous, sources, first, cutoff, old_cutoff):
    if previous is None:
        return dict.fromkeys(sources, first)
    by_schema = {schema: {code for code in sources if CATEGORY_SCHEMA_MAP[code] == schema}
                 for schema in set(CATEGORY_SCHEMA_MAP.values())}
    scopes = {}

    def mark(codes, raw_day):
        try:
            day = max(first, date.fromisoformat(raw_day)) if raw_day else first
        except ValueError:
            day = first
        if day <= cutoff:
            for code in codes:
                scopes[code] = min(day, scopes.get(code, day))

    with closing(sqlite3.connect(current.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        attach(db, previous)
        for side in ("main", "prior"):
            for schema, category, *_ in differences(db, "products", side):
                code = value(category)
                mark({code} if code in by_schema[schema] else by_schema[schema], None)
            for schema, _, source, day, _ in differences(db, "files", side):
                # The existing ingestion record has no category. Discover both old
                # and new locations, and widen if either catalog cannot resolve it.
                old = {value(row[0]) for row in db.execute(
                    "SELECT DISTINCT category FROM prior.products WHERE schema=? AND source_id=?", (schema, source))}
                new = {value(row[0]) for row in db.execute(
                    "SELECT DISTINCT category FROM main.products WHERE schema=? AND source_id=?", (schema, source))}
                known = {code for code, owner in CATEGORY_SCHEMA_MAP.items() if owner == schema}
                categories = (old | new) & by_schema[schema] if old and new and old | new <= known else by_schema[schema]
                mark(categories, value(day))
        for schema, _, _, finished, day, status, _ in differences(db, "runs", "main"):
            if value(status) != "success" or value(finished) is None:
                raise ValueError(f"New or modified unsuccessful ingestion evidence in {schema}")
            if value(day) is not None:
                mark(by_schema[schema], value(day))
        for schema, *_ in differences(db, "runs", "prior"):
            mark(by_schema[schema], None)
    if old_cutoff < cutoff:
        mark(sources, str(old_cutoff + timedelta(days=1)))
    return scopes
