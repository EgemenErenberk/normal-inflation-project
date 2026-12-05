"""Validate and benchmark staged PostgreSQL price Parquet without a database."""

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..engine import bounded_product_index as bounded
from ..engine import product_index as reference

CODE = re.compile(r"0[1-9]|1[0-3]")
ALL_CODES = {f"{number:02d}" for number in range(1, 14)}
UNIT_SCRIPT = Path(reference.__file__).with_name("unit_normalization_2026_EN.py")


def scan(root, base, until, batch_rows, expected_rows=None, expected_bytes=None, extraction_confirmed=False,
         *, allow_empty=False):
    single_source = root.name.startswith("source-") and root.is_dir()
    sources = [root] if single_source else sorted(path for path in root.glob("source-*") if path.is_dir())
    manifest_path = (root.parent if single_source else root) / "extraction.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    if ((not sources and not (allow_empty and manifest))
            or any(not CODE.fullmatch(path.name.removeprefix("source-")) for path in sources)):
        raise ValueError("Supply source-NN or a stage containing source-NN directories")
    start = (pd.Period(base, freq="M") - 1).start_time.date()
    selected = {source.name.removeprefix("source-") for source in sources}
    declared = {}
    if manifest is None:
        if expected_rows is None or not extraction_confirmed:
            raise ValueError("No extraction manifest: supply --confirm-extraction-complete and --expected-observations")
    else:
        if (manifest["base"], manifest["from"], manifest["until"]) != (base, start.isoformat(), until.isoformat()):
            raise ValueError("Requested period differs from the extraction manifest")
        groups = manifest["source_groups"]
        if not groups or any(not CODE.fullmatch(code) for code in groups):
            raise ValueError("Invalid source groups in extraction manifest")
        if selected - groups.keys():
            raise ValueError("Unlisted source directory in the extraction stage")
        if not single_source:
            selected = set(groups)
        if any(groups.get(code, {}).get("status") not in {"ok", "no_classified_prices"} for code in selected):
            raise ValueError("The selected extraction is incomplete")
        declared_rows = sum(groups[code]["classified_observations"] for code in selected)
        declared_bytes = sum(groups[code]["staged_bytes"] for code in selected)
        declared = {code: (groups[code]["classified_observations"], groups[code]["staged_bytes"]) for code in selected}
        if expected_rows not in (None, declared_rows) or expected_bytes not in (None, declared_bytes):
            raise ValueError("Expected counts conflict with the extraction manifest")
        expected_rows, expected_bytes = declared_rows, declared_bytes

    files = defaultdict(list)
    counts = defaultdict(int)
    bytes_read = 0
    actual = {}
    for source in sources:
        source_rows = source_bytes = 0
        paths = sorted(source.rglob("*.parquet"))
        if not paths and declared.get(source.name.removeprefix("source-")) != (0, 0):
            raise ValueError(f"No staged Parquet in {source.name}")
        for path in paths:
            group, day_text, _ = path.relative_to(source).parts
            day = date.fromisoformat(day_text)
            if not CODE.fullmatch(group) or not start <= day <= until:
                raise ValueError(f"Unexpected staged division or date: {path}")
            with closing(pq.ParquetFile(path)) as parquet:
                schema = parquet.schema_arrow
                if not set(reference.READ_COLUMNS).issubset(schema.names):
                    raise ValueError(f"Missing staged columns: {path}")
                for name in ("product_name", "store", "source_id", "category", "sub_category_number"):
                    column = schema.field(name).type
                    if not (pa.types.is_string(column) or pa.types.is_large_string(column)):
                        raise ValueError(f"Invalid staged text schema for {name}: {path}")
                if not pa.types.is_boolean(schema.field("in_index").type):
                    raise ValueError(f"Invalid staged in_index schema: {path}")
                price_type = schema.field("price").type
                if not (pa.types.is_floating(price_type) or pa.types.is_integer(price_type) or pa.types.is_decimal(price_type)):
                    raise ValueError(f"Invalid staged price schema: {path}")
                for batch in parquet.iter_batches(batch_size=batch_rows, columns=reference.READ_COLUMNS, use_threads=False):
                    data = batch.to_pydict()
                    for price, observed, item, name, provider in zip(
                        data["price"], data["date"], data["sub_category_number"], data["product_name"], data["source_id"]
                    ):
                        if (price is None or not math.isfinite(price) or price <= 0 or observed is None
                                or pd.Timestamp(observed).date() != day or not reference.normalise_item_code(item).startswith(group)
                                or not isinstance(name, str) or not isinstance(provider, str)):
                            raise ValueError(f"Invalid staged observation in {path}")
                    counts[group] += batch.num_rows
                    source_rows += batch.num_rows
            source_bytes += path.stat().st_size
            files[group].append((day, path))
        actual[source.name.removeprefix("source-")] = source_rows, source_bytes
        bytes_read += source_bytes
    if declared and any(actual.get(source, (0, 0)) != totals for source, totals in declared.items()):
        raise ValueError("Staged per-source counts differ from the extraction manifest")
    if sum(counts.values()) != expected_rows or (expected_bytes is not None and bytes_read != expected_bytes):
        raise ValueError(f"Staged totals differ from expected count or bytes: {sum(counts.values())} rows, {bytes_read} bytes")
    if not files and not allow_empty:
        raise ValueError("No staged observations")
    for parts in files.values():
        parts.sort(key=lambda part: part[0])
    complete = manifest is not None and selected == ALL_CODES and not single_source
    return files, {"scope": "all_source_groups" if complete else "source_subset",
                   "source_groups": sorted(selected), "observations": dict(counts), "input_bytes": bytes_read,
                   "completeness_evidence": "extraction_manifest" if manifest else "operator_confirmed_counts"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base", default="2026-11")
    parser.add_argument("--until", type=date.fromisoformat, required=True)
    parser.add_argument("--divisions", nargs="+", help="Canonical divisions to run; default: all staged divisions")
    parser.add_argument("--expected-observations", type=int)
    parser.add_argument("--expected-bytes", type=int)
    parser.add_argument("--confirm-extraction-complete", action="store_true")
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--partition-rows", type=int, default=16000)
    parser.add_argument("--scratch-mib", type=int, default=1024)
    parser.add_argument("--reference", action="store_true", help="Profile the original in-memory calculation")
    args = parser.parse_args(argv)
    if min(args.batch_rows, args.partition_rows, args.scratch_mib) < 1:
        parser.error("Resource limits must be positive")
    if args.out.exists() or args.out.resolve().is_relative_to(args.stage.resolve()):
        parser.error("--out must be a new directory outside the input stage")
    validation = bounded.Monitor(args.stage / ".validation-metrics-unused", None)
    validation("validate_stage_begin")
    files, report = scan(args.stage, args.base, args.until, args.batch_rows, args.expected_observations,
                         args.expected_bytes, args.confirm_extraction_complete)
    validation("validate_stage_done", observations=sum(report["observations"].values()), input_bytes=report["input_bytes"])
    requested = sorted(set(args.divisions or files))
    if set(requested) - files.keys():
        parser.error("At least one requested canonical division has no staged files")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as temporary:
        stage = Path(temporary)
        result = stage / "results"
        result.mkdir()
        estimates = {}
        for code in requested:
            settings = reference.Settings(reference=args.base, periods=("month",))
            common = dict(settings=settings, out_dir=result, divisions=[code], input_files=files[code])
            if args.reference:
                computed = reference.build(stage, str(UNIT_SCRIPT), stage_callback=bounded.Monitor(stage / "unused", code),
                                           **common)
            else:
                computed = bounded.build(stage, UNIT_SCRIPT, batch_rows=args.batch_rows,
                                         partition_rows=args.partition_rows, scratch_mib=args.scratch_mib, **common)
            estimates[code] = computed["info"]
            del computed
        report["calculated"] = estimates
        report["result_bytes"] = sum(path.stat().st_size for path in result.rglob("*") if path.is_file())
        (result / "benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        result.rename(args.out)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()

