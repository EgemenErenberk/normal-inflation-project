"""Reconcile staged monthly observations into immutable local index versions."""
from argparse import ArgumentParser
from collections import OrderedDict
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

import pandas as pd
import pyarrow.parquet as pq

from ..engine import bounded_product_index as bounded, product_index as pi
from . import offline_index

REPO = Path(__file__).resolve().parents[3]
UNIT = offline_index.UNIT_SCRIPT
FORMAT = 1
ARTIFACTS = ("product_prices_month", "item_index_month")


@contextmanager
def exclusive(root):
    """The OS releases the lock on process exit, including SIGKILL."""
    with (root / "run.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"1")
        stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            acquire()
        except OSError as error:
            raise RuntimeError("Another incremental run holds this state lock") from error
        yield


def write_json(path, payload):
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def size(path, seen=None):
    seen = set() if seen is None else seen
    total = 0
    for entry in path.rglob("*"):
        if entry.is_file():
            stat = entry.stat()
            identifier = (stat.st_dev, stat.st_ino)
            if identifier not in seen:
                total += stat.st_size
                seen.add(identifier)
    return total


def files_for(stage):
    blocks = {}
    for path in sorted(stage.glob("source-*/*/*/*.parquet")):
        source, division, day, _ = path.relative_to(stage).parts
        key = source.removeprefix("source-"), day[:7], division
        blocks.setdefault(key, []).append((date.fromisoformat(day), path))
    return blocks


def fingerprints(blocks, batch_rows):
    """Hash the logical row stream, independent of Parquet row group boundaries."""
    hashes = {}
    for key, files in blocks.items():
        digest = sha256()
        count = 0
        for day, path in files:
            with closing(pq.ParquetFile(path)) as parquet:
                for batch in parquet.iter_batches(batch_size=batch_rows, columns=pi.READ_COLUMNS, use_threads=False):
                    columns = batch.to_pydict()
                    for row in zip(*(columns[name] for name in pi.READ_COLUMNS)):
                        # Order is retained because legacy first-source attributes can depend on it.
                        digest.update(json.dumps((day, row), default=str, ensure_ascii=False,
                                                 separators=(",", ":")).encode("utf-8"))
                        digest.update(b"\n")
                    count += batch.num_rows
        hashes["/".join(key)] = {"sha256": digest.hexdigest(), "rows": count}
    return hashes


def copy_files(files, target, stage):
    copied = []
    for day, path in files:
        destination = target / path.relative_to(stage)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.link(path, destination)
        copied.append((day, destination))
    return copied


def configuration(base):
    settings = pi.Settings(reference=base, periods=("month",))
    inputs = (Path(pi.__file__), Path(bounded.__file__), UNIT, Path(__file__),
              Path(__file__).with_name("postgres_index.py"), REPO / "data/coicop_hierarchy.csv")
    return {"settings": json.loads(json.dumps(asdict(settings))), "methodology": pi.__version__,
            "input_contract": {path.name: sha256(path.read_bytes()).hexdigest() for path in inputs}}


def reconcile(root, prepare, *, base, until, batch_rows=8192, partition_rows=16000,
              scratch_mib=768, disk_mib=2048, force=False):
    if min(batch_rows, partition_rows, scratch_mib, disk_mib) < 1:
        raise ValueError("Resource limits must be positive")
    if until < pd.Period(base, freq="M").start_time.date():
        raise ValueError("Cutoff precedes the reference month")
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        return _reconcile(root, prepare, base, until, batch_rows, partition_rows, scratch_mib, disk_mib, force)


def _reconcile(root, prepare, base, until, batch_rows, partition_rows, scratch_mib, disk_mib, force):
    wall, cpu = time.perf_counter(), time.process_time()
    pending = root / ".pending"
    pointer = root / "current.json"
    versions = root / "versions"
    versions.mkdir(exist_ok=True)
    previous = versions / json.loads(pointer.read_text(encoding="utf-8"))["version"] if pointer.exists() else None
    if pending.exists():
        marker = pending / "candidate-id"
        if marker.is_file():
            identifier = marker.read_text(encoding="ascii")
            if len(identifier) == 32 and all(character in "0123456789abcdef" for character in identifier):
                abandoned = versions / identifier
                if abandoned != previous and abandoned.is_dir():
                    shutil.rmtree(abandoned)
        shutil.rmtree(pending)
    old = json.loads((previous / "state.json").read_text(encoding="utf-8")) if previous else {}
    if old and (old.get("format") != FORMAT or old.get("status") != "complete"):
        raise ValueError("Unsupported or incomplete state version")
    pending.mkdir()
    retained = size(versions)
    budget = disk_mib * 2**20
    reserve = scratch_mib * 2**20
    peak = 0

    def check_disk(extra=0, *, measured=False):
        nonlocal peak
        temporary = size(pending)
        peak = max(peak, temporary + (extra if measured else 0))
        if retained + temporary + extra > budget or shutil.disk_usage(root).free < extra:
            raise OSError("Incremental disk budget exceeded")

    def metrics(version, status, computed, extracted):
        return {"status": status, "version": version, "calculated": computed, "database_rows_extracted": extracted,
                "wall_seconds": round(time.perf_counter() - wall, 3), "cpu_seconds": round(time.process_time() - cpu, 3),
                "peak_rss_mib": bounded.memory()[1], "temporary_bytes_sampled_peak": peak,
                "persistent_bytes": size(versions)}

    try:
        check_disk()
        stage = pending / "extract"
        stage.mkdir()
        sources, extracted = prepare(stage, check_disk)
        if not sources or any(source["status"] not in {"ok", "no_classified_prices"} for source in sources.values()):
            raise ValueError("Incomplete source reconciliation")
        config = configuration(base)
        window = {"base": base, "from": str((pd.Period(base, freq="M") - 1).start_time.date()), "until": str(until)}
        coverage = {"scope": "all_source_groups" if set(sources) == offline_index.ALL_CODES else "source_subset",
                    "sources": sources, "watermarks": None, "strategy": "full_window_reconciliation"}
        if old and (set(old["coverage"]["sources"]) != set(sources) or old["window"]["base"] != base
                    or old["window"]["until"] > window["until"]):
            raise ValueError("Use a separate state directory for a different source scope, base or earlier cutoff")
        blocks = files_for(stage)
        hashes = fingerprints(blocks, batch_rows)
        previous_hashes = old.get("fingerprints", {})
        compatible = old.get("configuration") == config and set(old.get("coverage", {}).get("sources", {})) == set(sources)
        changed = {key for key in hashes.keys() | previous_hashes.keys() if hashes.get(key) != previous_hashes.get(key)}
        affected = {key.rsplit("/", 1)[-1] for key in changed}
        if force or not compatible:
            affected.update(key[2] for key in blocks)
        if not force and compatible and not changed and window == old.get("window") and coverage == old.get("coverage"):
            return metrics(previous.name, "unchanged", {}, extracted)

        candidate = pending / "version"
        candidate.mkdir()
        cache = candidate / "inputs"
        computed = {}
        divisions = {}
        for division in sorted({key[2] for key in blocks}):
            keys = [key for key in blocks if key[2] == division]
            inputs = []
            for key in keys:
                if compatible and "/".join(key) not in changed:
                    cached = sorted((previous / "inputs" / f"source-{key[0]}" / division).glob(f"{key[1]}-*/*.parquet"))
                    if not cached:
                        raise ValueError(f"Missing cached input for {'/'.join(key)}")
                    inputs.extend(copy_files([(date.fromisoformat(path.parent.name), path) for path in cached],
                                             cache, previous / "inputs"))
                else:
                    inputs.extend(copy_files(blocks[key], cache, stage))
            if division not in affected:
                divisions[division] = old["divisions"][division]
                for kind in ARTIFACTS:
                    path = previous / kind / f"division={division}.parquet"
                    if path.exists():
                        copy_files([(None, path)], candidate, previous)
                continue
            check_disk(reserve)
            ordered = sorted(inputs, key=lambda part: part[0])
            info = bounded.build(pending, UNIT, out_dir=candidate, settings=pi.Settings(reference=base, periods=("month",)),
                                 divisions=[division], input_files=ordered, batch_rows=batch_rows,
                                 partition_rows=partition_rows, scratch_mib=scratch_mib)["info"]
            divisions[division] = {field: info[field] for field in ("monthly_sources", "periods", "first_day", "last_day")}
            product_path = candidate / ARTIFACTS[0] / f"division={division}.parquet"
            periods = set()
            with closing(pq.ParquetFile(product_path)) if product_path.exists() else nullcontext() as product:
                if product is not None:
                    for batch in product.iter_batches(batch_size=batch_rows, columns=["period"], use_threads=False):
                        periods.update(batch.column(0).to_pylist())
            computed[division] = {"observations": info["observations"], "products": info["products"],
                                  "periods": sorted(periods), "scratch_bytes": info["scratch_peak_bytes"]}
            check_disk(info["scratch_peak_bytes"], measured=True)

        (candidate / "index_run_info.json").unlink(missing_ok=True)
        manifest = {"format": FORMAT, "status": "complete", "configuration": config, "window": window,
                    "coverage": coverage, "fingerprints": hashes, "divisions": divisions}
        write_json(candidate / "state.json", manifest)
        check_disk()
        # Persist the immutable generation before making it visible to readers.
        for directory, _, files in os.walk(candidate, topdown=False):
            for name in files:
                with (Path(directory) / name).open("r+b" if os.name == "nt" else "rb") as stream:
                    os.fsync(stream.fileno())
            sync_dir(directory)
        version = uuid4().hex
        write_json(pending / "current.json", {"version": version})
        with (pending / "candidate-id").open("w", encoding="ascii") as stream:
            stream.write(version)
            stream.flush()
            os.fsync(stream.fileno())
        sync_dir(pending)
        candidate.rename(versions / version)
        sync_dir(versions)
        os.replace(pending / "current.json", pointer)
        sync_dir(root)
        return metrics(version, "complete", computed, extracted)
    finally:
        # Keep the recovery marker if an exception happened between rename and commit.
        marker = pending / "candidate-id"
        if not marker.exists() or (pointer.exists() and
                                  json.loads(pointer.read_text(encoding="utf-8"))["version"] ==
                                  marker.read_text(encoding="ascii")):
            shutil.rmtree(pending)


def postgres_snapshot(base, until, sources, timeout, batch_rows, scratch_mib):
    def prepare(stage, check_disk):
        from sqlalchemy import text
        from . import postgres_index as pg

        hierarchy = pd.read_csv(REPO / "data/coicop_hierarchy.csv", dtype=str, keep_default_na=False)
        codes = set(hierarchy.loc[hierarchy.level.eq("7"), "code"])
        report = {}
        total = 0
        with pg.SessionLocal() as db:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": f"{timeout}s"})
            for source in sorted(sources):
                directory = stage / f"source-{source}"
                metadata = stage / "metadata.sqlite"
                check_disk(scratch_mib * 2**20)
                store = (nullcontext() if pg.CATEGORY_SCHEMA_MAP[source] == "public"
                         else closing(pg.metadata_store(metadata)))
                rows = classified = index = 0
                months = {}
                lru = OrderedDict()
                with store as cache:
                    if cache is not None:
                        page = cache.execute("PRAGMA page_size").fetchone()[0]
                        cache.execute(f"PRAGMA max_page_count = {scratch_mib * 2**20 // page}")
                    for period in pd.period_range(pd.Period(base, freq="M") - 1, until, freq="M"):
                        before_rows, before_classified = rows, classified
                        with closing(pg.extract_month(db, period, [source], until, lru,
                                                      batch_rows, 16384, cache)) as batches:
                            for frame in batches:
                                if not frame.empty:
                                    rows += len(frame)
                                    count, _ = pg.stage_batch(frame, directory, index, codes)
                                    classified += count
                                    index += 1
                                    check_disk()
                        months[str(period)] = {"observations": rows - before_rows,
                                               "classified_observations": classified - before_classified}
                metadata.unlink(missing_ok=True)
                total += rows
                report[source] = {"status": "ok" if classified else "no_classified_prices",
                                  "observations": rows, "classified_observations": classified, "periods": months}
        return report, total
    return prepare


def staged_snapshot(source, base, until, batch_rows, expected, confirmed):
    def prepare(stage, check_disk):
        paths, report = offline_index.scan(source, base, until, batch_rows, expected_rows=expected,
                                           extraction_confirmed=confirmed, allow_empty=True)
        counts = dict.fromkeys(report["source_groups"], 0)
        periods = {code: dict.fromkeys(map(str, pd.period_range(pd.Period(base, freq="M") - 1, until, freq="M")), 0)
                   for code in counts}
        for parts in paths.values():
            for day, path in parts:
                origin = source.parent if source.name.startswith("source-") else source
                relative = path.relative_to(origin)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                check_disk(path.stat().st_size)
                shutil.copyfile(path, target)
                code = relative.parts[0].removeprefix("source-")
                count = pq.read_metadata(target).num_rows
                counts[code] += count
                periods[code][day.isoformat()[:7]] += count
                check_disk()
        return {code: {"status": "ok" if count else "no_classified_prices", "classified_observations": count,
                       "periods": {month: {"classified_observations": rows} for month, rows in periods[code].items()}}
                for code, count in counts.items()}, 0
    return prepare


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--base", default="2026-11")
    parser.add_argument("--until", type=date.fromisoformat, required=True)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--stage", type=Path)
    inputs.add_argument("--sources", nargs="+", choices=sorted(offline_index.ALL_CODES))
    parser.add_argument("--expected-observations", type=int)
    parser.add_argument("--confirm-extraction-complete", action="store_true")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--partition-rows", type=int, default=16000)
    parser.add_argument("--scratch-mib", type=int, default=768)
    parser.add_argument("--disk-mib", type=int, default=2048)
    parser.add_argument("--full", action="store_true", help="Recalculate all canonical divisions for comparison")
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.state.resolve().is_relative_to(REPO):
        parser.error("--state must be outside the repository")
    if args.stage is not None:
        if args.state.resolve().is_relative_to(args.stage.resolve()) or args.stage.resolve().is_relative_to(args.state.resolve()):
            parser.error("--stage and --state must be disjoint")
        prepare = staged_snapshot(args.stage, args.base, args.until, args.batch_rows, args.expected_observations,
                                  args.confirm_extraction_complete)
    else:
        prepare = postgres_snapshot(args.base, args.until, set(args.sources or offline_index.ALL_CODES),
                                    args.timeout, args.batch_rows, args.scratch_mib)
    result = reconcile(args.state, prepare, base=args.base, until=args.until, batch_rows=args.batch_rows,
                       partition_rows=args.partition_rows, scratch_mib=args.scratch_mib, disk_mib=args.disk_mib,
                       force=args.full)
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
