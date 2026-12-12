"""Standalone ordered observation delta. No archive writer or database access."""
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from itertools import chain, islice
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import shutil
import struct

import pyarrow as pa
import pyarrow.parquet as pq


COLUMNS = ("date", "price", "product_name", "store", "source_id",
           "category", "sub_category_number", "in_index")
OP = struct.Struct("<cQ")
MIB = 2**20


class DiskLimit(OSError):
    pass


def allocated(path):
    info = path.stat()
    return getattr(info, "st_blocks", None) * 512 if hasattr(info, "st_blocks") else info.st_size


@dataclass
class Budget:
    limit: int
    reserve: int
    peak: int = 0

    def check(self, root, extra=0):
        used = sum(allocated(p) for p in root.iterdir() if p.is_file())
        self.peak = max(self.peak, used)
        free = shutil.disk_usage(root).free
        if used + extra > self.limit or free - extra < self.reserve:
            raise DiskLimit(f"output limit: used={used}, additional={extra}, free={free}, "
                            f"limit={self.limit}, reserve={self.reserve}")


def same_schema(left, right):
    return (len(left) == len(right) == len(COLUMNS) and
            set(left.names) == set(right.names) == set(COLUMNS) and
            all(left.field(name).equals(right.field(name), check_metadata=False) for name in COLUMNS))


def validate_schema(schema):
    if len(schema) != len(COLUMNS) or set(schema.names) != set(COLUMNS):
        raise ValueError("Expected exactly eight observation columns")
    for field in schema:
        kind = field.type
        if not (pa.types.is_string(kind) or pa.types.is_large_string(kind)
                or pa.types.is_integer(kind) or pa.types.is_boolean(kind)
                or pa.types.is_date32(kind) or pa.types.is_float32(kind) or pa.types.is_float64(kind)):
            raise ValueError(f"Unsupported lossless prototype type: {field.name} {kind}")


def parquet_schema(paths):
    if not paths:
        raise ValueError("Supply an authoritative schema for an empty input")
    schema = pq.read_schema(paths[0])
    validate_schema(schema)
    return schema


def parquet_rows(paths, schema, batch_rows):
    for path in paths:
        with closing(pq.ParquetFile(path)) as file:
            if not same_schema(schema, file.schema_arrow):
                raise ValueError(f"Different observation schema: {path}")
            for batch in file.iter_batches(batch_size=batch_rows, use_threads=False):
                columns = batch.to_pydict()
                yield from zip(*(columns[name] for name in COLUMNS))


def row_key(row):
    # Keep signed zero distinct. The existing SQL input excludes nonfinite
    # prices, and this prototype rejects values outside that contract.
    if any(isinstance(value, float) and not math.isfinite(value) for value in row):
        raise ValueError("Nonfinite observation values are outside the prototype contract")
    return tuple(struct.pack("<d", value) if isinstance(value, float) else value for value in row)


def row_bytes(row):
    if any(isinstance(value, float) and not math.isfinite(value) for value in row):
        raise ValueError("Nonfinite observation values are outside the prototype contract")
    size = 64 + sum(len(value.encode("utf-8")) if isinstance(value, str) else 8 for value in row)
    if size > MIB:
        raise ValueError("A single observation exceeds the prototype's 1 MiB byte cap")
    return size


class Window:
    def __init__(self, source):
        self.source = iter(source)
        self.pending = deque()

    def fill(self, width):
        if len(self.pending) >= width:
            return
        size = sum(row_bytes(row) for _, row in self.pending)
        while len(self.pending) < width and size < MIB:
            row = next(self.source, None)
            if row is None:
                break
            size += row_bytes(row)
            self.pending.append((row_key(row), row))

    def first(self):
        self.fill(1)
        return self.pending[0][0] if self.pending else None

    def remaining(self):
        return chain((row for _, row in self.pending), self.source)


def alignment(old, new, width):
    old.fill(width)
    new.fill(width)
    old_positions = {}
    for i, (key, _) in enumerate(old.pending):
        old_positions.setdefault(key, i)
    choices = ((old_positions[key] + j, old_positions[key], j)
               for j, (key, _) in enumerate(new.pending) if key in old_positions)
    match = min(choices, default=None)
    return match[1:] if match is not None else (len(old.pending), len(new.pending))


class ParquetSink:
    def __init__(self, path, schema, budget, batch_rows, level):
        self.path, self.schema, self.budget = path, schema, budget
        self.batch_rows, self.level = batch_rows, level
        self.writer = None
        self.buffer = []
        self.buffer_bytes = 0

    def append(self, row):
        size = row_bytes(row)
        if self.buffer_bytes + size > MIB or len(self.buffer) >= self.batch_rows:
            self.flush()
        self.buffer.append(row)
        self.buffer_bytes += size

    def flush(self):
        if not self.buffer:
            return
        # Preflight before encoding, then measure actual blocks after each write.
        self.budget.check(self.path.parent, 2 * self.buffer_bytes + 128 * 1024)
        if self.writer is None:
            options = {} if self.level is None else {"compression_level": self.level}
            self.writer = pq.ParquetWriter(self.path, self.schema, compression="zstd", **options)
        columns = dict(zip(COLUMNS, zip(*self.buffer)))
        arrays = [pa.array(columns[field.name], type=field.type) for field in self.schema]
        self.writer.write_batch(pa.RecordBatch.from_arrays(arrays, schema=self.schema))
        self.buffer.clear()
        self.buffer_bytes = 0
        self.budget.check(self.path.parent)

    def close(self):
        try:
            self.flush()
        finally:
            if self.writer is not None:
                self.writer.close()
                self.writer = None
        self.budget.check(self.path.parent)

    def abort(self):
        if self.writer is not None:
            self.writer.close()
            self.writer = None


class Edits:
    def __init__(self, file, budget, root):
        self.file, self.budget, self.root = file, budget, root
        self.code = None
        self.count = self.commands = 0

    def add(self, code, count=1):
        if count == 0:
            return
        if code != self.code:
            self.flush()
            self.code = code
        self.count += count

    def flush(self):
        if self.count:
            if self.commands % 128 == 0:
                self.budget.check(self.root, 64 * 1024)
            self.file.write(OP.pack(self.code, self.count))
            self.commands += 1
            self.count = 0


def apply_edits(root, base_paths, schema, batch_rows, *, prefix=False):
    base = parquet_rows(base_paths, schema, batch_rows)
    inserts_path = root / "inserts.parquet"
    inserts = parquet_rows([inserts_path] if inserts_path.exists() else [], schema, batch_rows)
    with closing(base), closing(inserts), (root / "edits.bin").open("rb") as edits:
        while packed := edits.read(OP.size):
            if len(packed) != OP.size:
                raise ValueError("Truncated edit")
            code, count = OP.unpack(packed)
            if code not in {b"K", b"D", b"I"} or not count:
                raise ValueError("Invalid edit")
            src = inserts if code == b"I" else base
            for _ in range(count):
                row = next(src, None)
                if row is None:
                    raise ValueError("Edit exceeds input length")
                if code != b"D":
                    yield row
        if next(inserts, None) is not None or (not prefix and next(base, None) is not None):
            raise ValueError("Edit does not cover inputs")


def write_full(root, rows, schema, budget, batch_rows, level):
    sink = ParquetSink(root / "full.parquet", schema, budget, batch_rows, level)
    try:
        for row in rows:
            sink.append(row)
        sink.close()
    finally:
        sink.abort()
    return "full" if sink.path.exists() else "empty"


def compare(root, old, new, base_paths, schema, budget, batch_rows, width, limit, level):
    inserts = ParquetSink(root / "inserts.parquet", schema, budget, batch_rows, None)
    old, new = Window(old), Window(new)
    changed = 0
    inserted_bytes = 0
    fallback = False
    had_rows = False
    try:
        with (root / "edits.bin").open("wb") as file:
            edits = Edits(file, budget, root)
            while (left := old.first()) is not None or new.first() is not None:
                right = new.first()
                if left == right:
                    old.pending.popleft()
                    new.pending.popleft()
                    edits.add(b"K")
                    had_rows = True
                    continue
                deletes, additions = alignment(old, new, width)
                added_rows = [row for _, row in islice(new.pending, additions)]
                cost = sum(row_bytes(row) for row in added_rows)
                if inserted_bytes + cost + OP.size * (2 * (changed + deletes + additions) + 1) > limit:
                    fallback = True
                    break
                changed += deletes + additions
                inserted_bytes += cost
                for _ in range(deletes):
                    old.pending.popleft()
                for _ in range(additions):
                    inserts.append(new.pending.popleft()[1])
                edits.add(b"D", deletes)
                edits.add(b"I", additions)
                had_rows |= bool(additions)
            edits.flush()
        inserts.close()
    finally:
        inserts.abort()
    if fallback:
        prefix = apply_edits(root, base_paths, schema, batch_rows, prefix=True)
        with closing(prefix):
            mode = write_full(root, chain(prefix, new.remaining()), schema, budget, batch_rows, level)
    elif not had_rows:
        mode = "empty"
    elif changed == 0:
        mode = "base"
    else:
        return "delta", edits.commands, False
    for path in (root / "edits.bin", inserts.path):
        path.unlink(missing_ok=True)
    return mode, edits.commands, fallback


def produce(target, base_paths, authoritative_rows, schema, *, mode="delta", batch_rows=2048,
            lookahead=32, delta_limit=128 * 1024, disk_limit=128 * MIB, min_free=256 * MIB):
    validate_schema(schema)
    if (mode not in {"delta", "full", "level6"} or not 1 <= batch_rows <= 8192
            or not 1 <= lookahead <= 128 or min(delta_limit, disk_limit) < 1 or min_free < 0):
        raise ValueError("Invalid prototype limits")
    if target.exists():
        raise FileExistsError(target)
    for path in base_paths:
        if not same_schema(schema, pq.read_schema(path)):
            raise ValueError(f"Incompatible base schema: {path}")
    budget = Budget(disk_limit, min_free)
    with TemporaryDirectory(dir=target.parent, prefix=".delta-trial-") as temp:
        staging = Path(temp) / "output"
        staging.mkdir()
        budget.check(staging)
        commands, fallback = 0, False
        if mode == "delta" and base_paths:
            old = parquet_rows(base_paths, schema, batch_rows)
            with closing(old):
                result, commands, fallback = compare(staging, old, authoritative_rows, base_paths, schema,
                                                     budget, batch_rows, lookahead, delta_limit, 6)
        else:
            result = write_full(staging, authoritative_rows, schema, budget, batch_rows,
                                None if mode == "full" else 6)
        budget.check(staging)
        physical = sum(allocated(p) for p in staging.iterdir())
        staging.rename(target)
    return {"mode": result, "commands": commands, "fallback": fallback,
            "physical_bytes": physical, "peak_temporary_bytes": budget.peak,
            "accounting": "allocated_blocks" if hasattr(target.stat(), "st_blocks") else "apparent_bytes"}


def read_result(root, base_paths, schema, result, batch_rows=2048):
    mode = result["mode"]
    if mode == "delta":
        yield from apply_edits(root, base_paths, schema, batch_rows)
    elif mode != "empty":
        paths = base_paths if mode == "base" else [root / "full.parquet"]
        yield from parquet_rows(paths, schema, batch_rows)
