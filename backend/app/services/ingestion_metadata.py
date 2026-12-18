"""Bounded, commit-bracketed ingestion metadata for preview reconciliation."""
from collections import Counter, OrderedDict
from contextlib import closing
from datetime import date, timedelta
import json
from os.path import commonprefix
import re
import sqlite3
import zlib

from sqlalchemy import text

from . import postgres_index as pg
from .market_data import CATEGORY_SCHEMA_MAP
from .index_checkpoints import MIB

FORMAT = 2
SCHEMAS = tuple(sorted(set(CATEGORY_SCHEMA_MAP.values())))
TABLES = {
    "files": ("path", "source_id", "data_date", "blob_sha"),
    "products": ("category", "id", "source_id", "product_name", "product_key", "coicop_code",
                 "category_number", "sub_category_number", "brand", "pack_qty", "pack_unit", "variant_key"),
    "runs": ("id", "started_at", "finished_at", "data_date", "status", "git_commit"),
}
NAMES = {"files": "ingestion_files", "products": "raw_products", "runs": "ingestion_runs"}


KEYS = {"files": "schema,path", "products": "schema,category,id", "runs": "schema,id"}
ATTRIBUTES = (5, 6, 7, 9, 10, 11)
WORDS = re.compile(rb"[A-Za-z]{4,}")
TOKEN = re.compile(bytes((255,)) + rb"(.)", re.DOTALL)


class IngestionStateError(ValueError):
    """A source cannot be verified while its ingestion state is unsafe."""


def value(encoded):
    return encoded[1:] if encoded.startswith("1") else None


def encoded_body(row):
    name, key = row[3], row[4]
    # A slug often shares most of its characters with the name. Preserve the
    # exact tail and prefix length, including different case and punctuation.
    if name.startswith("1") and key.startswith("1"):
        slug = name.lower().replace(" ", "-")
        prefix = len(slug) if slug == key else len(commonprefix((slug, key)))
        if prefix >= 12:
            key = [prefix, key[prefix:]]
    return json.dumps([name, key], ensure_ascii=False, separators=(",", ":")).encode()


def attributes(row):
    return json.dumps([row[index] for index in ATTRIBUTES], ensure_ascii=False, separators=(",", ":"))


def pack(row, tokens):
    raw = encoded_body(row)
    encoded = WORDS.sub(lambda word: tokens.get(word[0], word[0]), raw)
    if len(encoded) < len(raw) * 0.85:
        return b"T" + encoded
    compressed = zlib.compress(raw, level=1)
    return b"Z" + compressed if len(compressed) < len(raw) else b"J" + raw


def unpack(data, tokens):
    if data.startswith(b"T"):
        return TOKEN.sub(lambda match: tokens[match[1][0]], data[1:])
    return zlib.decompress(data[1:]) if data.startswith(b"Z") else data[1:]


def dictionary(db, catalog="main"):
    row = db.execute(f"SELECT tokens FROM {catalog}.codec").fetchone()
    return row[0].split(b" ") if row and row[0] else []


def compact_key(schema, category, identifier):
    cat, product = value(category), value(identifier)
    if cat and len(cat) == 2 and cat.isascii() and cat.isdecimal():
        category = int(cat)
    if product and len(product) <= 20:
        try:
            number = int(product)
            if str(number) == product and -2**63 <= number < 2**63:
                identifier = number
        except ValueError:
            pass
    return SCHEMAS.index(schema), category, identifier


def catalog_category(category):
    return f"{category:02d}" if isinstance(category, int) else value(category)


class SnapshotWriter:
    def __init__(self, db):
        self.db = db
        self.cache = OrderedDict()
        self.tokens = None
        self.ordinals = dict.fromkeys(TABLES, 0)
        db.execute(f"PRAGMA user_version={FORMAT}")
        for name in ("files", "runs"):
            definition = ",".join(f"{column} TEXT NOT NULL" for column in ("schema", *TABLES[name]))
            db.execute(f"CREATE TABLE {name} ({definition}, ordinal INTEGER NOT NULL, "
                       f"PRIMARY KEY({KEYS[name]})) WITHOUT ROWID")
        db.executescript("""
            CREATE TABLE strings (id INTEGER PRIMARY KEY, value TEXT NOT NULL UNIQUE);
            CREATE TABLE codec (tokens BLOB NOT NULL);
            CREATE TABLE products (
                schema INTEGER NOT NULL, category NOT NULL, id NOT NULL, source INTEGER NOT NULL,
                brand INTEGER NOT NULL, attributes INTEGER NOT NULL, body BLOB NOT NULL, ordinal INTEGER NOT NULL,
                PRIMARY KEY(schema,category,id)
            ) WITHOUT ROWID;
            CREATE TABLE source_categories (
                schema INTEGER NOT NULL, source INTEGER NOT NULL, category NOT NULL,
                PRIMARY KEY(schema,source,category)
            ) WITHOUT ROWID;
        """)

    def string(self, value):
        identifier = self.cache.get(value)
        if identifier is None:
            self.db.execute("INSERT OR IGNORE INTO strings(value) VALUES (?)", (value,))
            identifier = self.db.execute("SELECT id FROM strings WHERE value=?", (value,)).fetchone()[0]
            self.cache[value] = identifier
        self.cache.move_to_end(value)
        if len(self.cache) > 8192:
            self.cache.popitem(last=False)
        return identifier

    def __call__(self, name, schema, batch):
        start = self.ordinals[name]
        self.ordinals[name] += len(batch)
        if name != "products":
            params = ",".join("?" for _ in range(len(TABLES[name]) + 2))
            self.db.executemany(f"INSERT INTO {name} VALUES ({params})",
                                ((schema, *row, index) for index, row in enumerate(batch, start)))
            return
        memberships = set()
        if self.tokens is None and batch:
            frequencies = Counter(word for row in batch[:256] for word in WORDS.findall(encoded_body(row)))
            tokens = [word for word, count in frequencies.most_common(256) if count > 1]
            self.db.execute("INSERT INTO codec VALUES (?)", (b" ".join(tokens),))
            self.tokens = {word: bytes((255, index)) for index, word in enumerate(tokens)}

        def compact_rows():
            for index, row in enumerate(batch, start):
                schema_id, category, identifier = compact_key(schema, row[0], row[1])
                source, brand = self.string(row[2]), self.string(row[8])
                memberships.add((schema_id, source, category))
                yield schema_id, category, identifier, source, brand, self.string(attributes(row)), pack(row, self.tokens), index

        self.db.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?,?)", compact_rows())
        self.db.executemany("INSERT OR IGNORE INTO source_categories VALUES (?,?,?)", memberships)


def visit_catalog(sources, timeout, batch_rows, disk, consume):
    schemas = {CATEGORY_SCHEMA_MAP[code] for code in sources}
    counts = {}
    with pg.SessionLocal() as remote:
        remote.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        remote.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": f"{timeout}s"})
        for schema in sorted(schemas):
            counts[schema] = {}
            # Reject any unfinished ingestion, even when another run appears newer.
            running = remote.execute(text(f"""
                SELECT 1 FROM {schema}.ingestion_runs WHERE finished_at IS NULL LIMIT 1
            """)).first()
            if running:
                raise IngestionStateError(f"Unfinished ingestion in {schema}")
            for name in ("runs", "files", "products"):
                columns = TABLES[name]
                # Text with a typed null prefix is exact across Python and FDW adapters.
                fields = ",".join(
                    f"CASE WHEN {column} IS NULL THEN '0' ELSE '1' || {column}::text END AS {column}"
                    for column in columns
                )
                # A successful probe of all required columns also validates readable FDW mappings.
                query = text(f"SELECT {fields} FROM {schema}.{NAMES[name]}")
                total = 0
                with closing(remote.execute(query.execution_options(yield_per=batch_rows))) as rows:
                    for batch in rows.partitions(batch_rows):
                        consume(name, schema, batch)
                        total += len(batch)
                        disk.during_calculation()
                counts[schema][name] = total
            run = remote.execute(text(f"SELECT status,finished_at FROM {schema}.ingestion_runs "
                                      "ORDER BY started_at DESC NULLS LAST,id DESC LIMIT 1")).first()
            if not run or run[0] != "success" or run[1] is None:
                raise IngestionStateError(f"Latest ingestion is missing, unfinished or unsuccessful in {schema}")
            replay = remote.execute(text(f"SELECT status,finished_at FROM {schema}.ingestion_runs "
                                         "WHERE data_date IS NOT NULL OR status IS DISTINCT FROM 'success' "
                                         "ORDER BY started_at DESC NULLS LAST,id DESC LIMIT 1")).first()
            if replay and (replay[0] != "success" or replay[1] is None):
                from .ingestion_recovery import PROVISIONAL_CATALOG

                if not PROVISIONAL_CATALOG.get():
                    raise IngestionStateError(f"Latest material ingestion did not succeed in {schema}")
    return counts


def capture(path, sources, timeout, batch_rows, disk, scratch_mib):
    path.unlink(missing_ok=True)
    cap = disk.scratch(scratch_mib)
    try:
        with closing(sqlite3.connect(path)) as local:
            local.execute("PRAGMA journal_mode=OFF")
            local.execute("PRAGMA temp_store=FILE")
            local.execute("PRAGMA cache_size=-4096")
            page = local.execute("PRAGMA page_size").fetchone()[0]
            local.execute(f"PRAGMA max_page_count={cap * MIB // page}")
            writer = SnapshotWriter(local)
            counts = visit_catalog(sources, timeout, batch_rows, disk, writer)
            local.commit()
    finally:
        disk.scratch_reserved = 0
    disk()
    return counts


class SnapshotVerifier:
    """Exact unordered verification, with one bit per captured row."""
    def __init__(self, db):
        self.db = db
        self.tokens = dictionary(db)
        self.remaining = {name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in TABLES}
        self.sizes = self.remaining.copy()
        self.seen = {name: bytearray((count + 7) // 8) for name, count in self.remaining.items()}

    def __call__(self, name, schema, batch):
        if name == "products":
            for offset in range(0, len(batch), 200):
                part = batch[offset:offset + 200]
                placeholders = ",".join("(?,?,?,?)" for _ in part)
                keys = [value for pos, row in enumerate(part)
                        for value in (pos, *compact_key(schema, row[0], row[1]))]
                with closing(self.db.execute(f"""
                    WITH keys(pos,schema,category,id) AS (VALUES {placeholders})
                    SELECT p.ordinal,s.value,b.value,a.value,p.body
                    FROM keys k LEFT JOIN products p ON p.schema=k.schema AND p.category=k.category AND p.id=k.id
                    LEFT JOIN strings s ON s.id=p.source LEFT JOIN strings b ON b.id=p.brand
                    LEFT JOIN strings a ON a.id=p.attributes ORDER BY k.pos
                """, keys)) as matches:
                    for row, found in zip(part, matches, strict=True):
                        equal = found[0] is not None and found[1:4] == (row[2], row[8], attributes(row)) and (
                            unpack(found[4], self.tokens) == encoded_body(row)
                        )
                        self.mark(name, found[0] if equal else None)
            return
        fields = ",".join(TABLES[name])
        key = KEYS[name].split(",")[1]
        for row in batch:
            found = self.db.execute(f"SELECT ordinal,{fields} FROM {name} WHERE schema=? AND {key}=?",
                                    (schema, row[0])).fetchone()
            self.mark(name, found[0] if found and found[1:] == tuple(row) else None)

    def mark(self, name, ordinal):
        if ordinal is None:
            raise ValueError("Ingestion metadata changed during capture; previous archive preserved")
        bucket, bit = divmod(ordinal, 8)
        if not 0 <= ordinal < self.sizes[name] or self.seen[name][bucket] & (1 << bit):
            raise ValueError("Duplicate or invalid ingestion metadata identity during verification")
        self.seen[name][bucket] |= 1 << bit
        self.remaining[name] -= 1

    def finish(self):
        if any(self.remaining.values()):
            raise ValueError("Ingestion metadata changed during capture; previous archive preserved")


def verify(path, sources, timeout, batch_rows, disk):
    with closing(connect_readonly(path)) as db:
        verifier = SnapshotVerifier(db)
        counts = visit_catalog(sources, timeout, batch_rows, disk, verifier)
        verifier.finish()
    return counts


def connect_readonly(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    if db.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
        db.close()
        raise ValueError("Incompatible compact ingestion metadata format")
    db.execute("PRAGMA cache_size=-4096")
    return db


def attach(db, path):
    db.execute("ATTACH DATABASE ? AS prior", (path.resolve().as_uri() + "?mode=ro",))
    if db.execute("PRAGMA prior.user_version").fetchone()[0] != FORMAT:
        raise ValueError("Incompatible prior ingestion metadata format")
    db.execute("PRAGMA temp_store=FILE")
    db.execute("PRAGMA cache_size=-4096")
    main, prior = dictionary(db), dictionary(db, "prior")
    same_dictionary = main == prior

    def equal(left, right):
        return (same_dictionary and left == right) or unpack(left, main) == unpack(right, prior)

    db.create_function("body_equal", 2, equal, deterministic=True)


def differences(db, table, side):
    other = "prior" if side == "main" else "main"
    if table == "products":
        bodies = "a.body,b.body" if side == "main" else "b.body,a.body"
        rows = db.execute(f"""SELECT a.schema,a.category FROM {side}.products a
            JOIN {side}.strings source ON source.id=a.source JOIN {side}.strings brand ON brand.id=a.brand
            JOIN {side}.strings attrs ON attrs.id=a.attributes
            WHERE NOT EXISTS (SELECT 1 FROM {other}.products b
            JOIN {other}.strings bs ON bs.id=b.source JOIN {other}.strings bb ON bb.id=b.brand
            JOIN {other}.strings ba ON ba.id=b.attributes
            WHERE a.schema=b.schema AND a.category=b.category AND a.id=b.id
            AND source.value=bs.value AND brand.value=bb.value AND attrs.value=ba.value AND body_equal({bodies}))""")
        return ((SCHEMAS[schema], category) for schema, category in rows)
    keys = KEYS[table].split(",")
    key_match = " AND ".join(f"a.{key}=b.{key}" for key in keys)
    equality = " AND ".join(f"a.{column}=b.{column}" for column in TABLES[table])
    return db.execute(f"""SELECT a.schema,{','.join('a.' + column for column in TABLES[table])} FROM {side}.{table} a WHERE NOT EXISTS
        (SELECT 1 FROM {other}.{table} b WHERE {key_match} AND {equality})""")


def same_metadata(left, right):
    with closing(connect_readonly(left)) as db:
        attach(db, right)
        return all(next(iter(differences(db, table, side)), None) is None
                   for table in TABLES for side in ("main", "prior"))


def refresh_scopes(current, previous, sources, first, cutoff, old_cutoff, *, recovered=()):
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

    with closing(connect_readonly(current)) as db:
        attach(db, previous)
        for side in ("main", "prior"):
            for schema, category, *_ in differences(db, "products", side):
                code = catalog_category(category)
                mark({code} if code in by_schema[schema] else by_schema[schema], None)
            for schema, _, source, day, _ in differences(db, "files", side):
                # The existing ingestion record has no category. Discover both old
                # and new locations, and widen if either catalog cannot resolve it.
                old, new = (
                    {catalog_category(row[0]) for row in db.execute(f"""
                        SELECT m.category FROM {catalog}.strings s JOIN {catalog}.source_categories m ON m.source=s.id
                        WHERE m.schema=? AND s.value=?""", (SCHEMAS.index(schema), source))}
                    for catalog in ("prior", "main")
                )
                known = {code for code, owner in CATEGORY_SCHEMA_MAP.items() if owner == schema}
                categories = (old | new) & by_schema[schema] if old and new and old | new <= known else by_schema[schema]
                mark(categories, value(day))
        for row in differences(db, "runs", "main"):
            schema, _, _, finished, day, status, _ = row
            if row in recovered:
                continue
            if value(status) != "success" or value(finished) is None:
                raise ValueError(f"New or modified unsuccessful ingestion evidence in {schema}")
            if value(day) is not None:
                mark(by_schema[schema], value(day))
        for schema, *_ in differences(db, "runs", "prior"):
            mark(by_schema[schema], None)
    if old_cutoff < cutoff:
        mark(sources, str(old_cutoff + timedelta(days=1)))
    return scopes
