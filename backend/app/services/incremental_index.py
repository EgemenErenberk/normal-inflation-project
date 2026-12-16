"""Reconcile staged monthly observations into immutable local index versions."""
from argparse import ArgumentParser
from collections import OrderedDict
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from uuid import uuid4

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..engine import bounded_product_index as bounded, product_index as pi
from . import offline_index
from .index_checkpoints import DiskBudget, MIB, inventory, log, read_json, valid_inventory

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
              Path(__file__).with_name("postgres_index.py"), Path(__file__).with_name("index_checkpoints.py"), REPO / "data/coicop_hierarchy.csv")
    return {"settings": json.loads(json.dumps(asdict(settings))), "methodology": pi.__version__,
            "input_contract": {path.name: sha256(path.read_bytes()).hexdigest() for path in inputs}}


# Exact Phase 4.8 source digests (LF and CRLF). The codec change does not
# affect logical observations or make existing Parquet checkpoints unreadable.
PRE_COMPRESSION_INPUTS = {
    "incremental_index.py": {
        "53f72b43a65fdd93c8729d770968ea69efcebff3272ba0218dbfd7815c1bbc35",
        "96adb4306e8467020778c6d3ae5b97fc8399b5eb2428d29a3334dc3fef8d0b4a",
    },
    "postgres_index.py": {
        "faf3c4ad7e88abd70a8790876125a0740643928b525e5a48acde5775c8604040",
        "4ede93a049b36b2d7a8f4faf1d53b2219f903be3590d8dbbb24caa558a5f47cf",
    },
}


def compatible_compression_config(saved, current):
    if saved == current:
        return True
    from .retention_contract import compatible_retention_config

    if compatible_retention_config(saved, current):
        return True
    contract = saved.get("input_contract", {})
    if not all(contract.get(name) in digests for name, digests in PRE_COMPRESSION_INPUTS.items()):
        return False
    return saved | {"input_contract": contract | {
        name: current["input_contract"][name] for name in PRE_COMPRESSION_INPUTS
    }} == current


def durable_tree(root):
    for directory, _, files in os.walk(root, topdown=False):
        for name in files:
            with (Path(directory) / name).open("r+b" if os.name == "nt" else "rb") as stream:
                os.fsync(stream.fileno())
        sync_dir(directory)


def checkpoint(path, payload):
    temporary = path.with_suffix(".new")
    write_json(temporary, payload)
    os.replace(temporary, path)
    sync_dir(path.parent)


def inode_size(root):
    from .index_checkpoints import usage
    return usage((root,))[root.name]


def prune_versions(versions, active, keep, protected=()):
    if active is None:
        return
    complete = sorted((path for path in versions.iterdir() if path.is_dir() and re.fullmatch(r"[a-f0-9]{32}", path.name)
                       and (path / "state.json").is_file() and path != active
                       and read_json(path / "state.json").get("status") == "complete"),
                      key=lambda path: ((path / "state.json").stat().st_mtime_ns, path.name), reverse=True)
    for path in complete[keep - 1:]:
        if path.name in protected:
            continue
        shutil.rmtree(path)
        log("engine_version_removed", version=path.name)


def recover_commit(pending, versions, previous):
    marker = pending / "candidate-id"
    if not marker.is_file():
        return
    value = marker.read_text(encoding="ascii")
    if len(value) == 32 and all(character in "0123456789abcdef" for character in value):
        abandoned = versions / value
        if abandoned == previous:
            shutil.rmtree(pending)
            return
        if abandoned.is_dir():
            shutil.rmtree(abandoned)
    marker.unlink()


def reconcile(root, prepare, *, base, until, batch_rows=8192, partition_rows=16000,
              scratch_mib=768, disk_mib=2048, force=False, min_free_mib=256, keep_versions=2, restart=False,
              protected=()):
    if min(batch_rows, partition_rows, scratch_mib, disk_mib, keep_versions) < 1 or min_free_mib < 0:
        raise ValueError("Invalid resource limits")
    if until < pd.Period(base, freq="M").start_time.date():
        raise ValueError("Cutoff precedes the reference month")
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        return _reconcile(root, prepare, base, until, batch_rows, partition_rows, scratch_mib, disk_mib,
                          force, min_free_mib, keep_versions, restart, protected)


def _reconcile(root, prepare, base, until, batch_rows, partition_rows, scratch_mib, disk_mib,
               force, min_free_mib, keep, restart, protected=()):
    wall, cpu = time.perf_counter(), time.process_time()
    pending = root / ".pending"
    pointer = root / "current.json"
    versions = root / "versions"
    versions.mkdir(exist_ok=True)
    identifier = read_json(pointer)["version"] if pointer.exists() else None
    if identifier is not None and not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Invalid engine version identifier")
    previous = versions / identifier if identifier else None
    recover_commit(pending, versions, previous)
    old = read_json(previous / "state.json") if previous else {}
    if old and (old.get("format") != FORMAT or old.get("status") != "complete"):
        raise ValueError("Unsupported or incomplete state version")
    config = configuration(base)
    window = {"base": base, "from": str((pd.Period(base, freq="M") - 1).start_time.date()), "until": str(until)}
    provider = getattr(prepare, "checkpoint_identity", None)
    identity = {"format": 1, "window": window, "configuration": config, "provider": provider}
    if old and (old["window"]["base"] != base or old["window"]["until"] > window["until"]
                or (isinstance(provider, dict) and "sources" in provider
                    and set(old["coverage"]["sources"]) != set(provider["sources"]))):
        raise ValueError("Use a separate state directory for a different source scope, base or earlier cutoff")
    plan = pending / "plan.json"
    if pending.exists():
        if restart:
            shutil.rmtree(pending)
        elif not plan.exists():
            if any(pending.iterdir()):
                raise ValueError("Unrecognized pending files preserved; move them aside or explicitly use --restart")
        else:
            saved = read_json(plan)
            if (not compatible_compression_config(saved.get("configuration", {}), config)
                    or (saved | {"configuration": config}) != identity):
                raise ValueError("Pending checkpoint has a different window, provider or methodology; resume it or explicitly use --restart")
    pending.mkdir(exist_ok=True)
    if not plan.exists():
        checkpoint(plan, identity)
    prune_versions(versions, previous, keep, protected)
    disk = DiskBudget(root, disk_mib * MIB, min_free_mib * MIB)
    disk.context = {"phase": "extraction"}
    # No unfinished calculation output is eligible for reuse.
    for work in (pending / "work", pending / "version", pending / "partition-work", pending / "metadata.sqlite"):
        if work.is_dir():
            shutil.rmtree(work)
        elif work.exists():
            work.unlink()
    disk()
    stage = pending / "extract"
    seal = pending / "extraction.json"
    if seal.exists() and provider is not None:
        saved = read_json(seal)
        if not stage.exists() or not valid_inventory(stage, saved["files"]):
            raise ValueError("Sealed extraction checkpoint failed validation; use --restart to reconcile again")
        sources, hashes = saved["sources"], saved["fingerprints"]
        extracted = 0
        captured_at = saved["captured_at"]
        log("extraction_resumed", sources=sorted(sources), blocks=len(hashes), **disk())
    else:
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()
        try:
            if getattr(prepare, "partitioned", False):
                sources, extracted, hashes = prepare(stage, disk, pending, previous, old.get("fingerprints", {}))
            else:
                sources, extracted = prepare(stage, disk)
                hashes = fingerprints(files_for(stage), batch_rows)
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                disk.fail("SQLite extraction quota or underlying filesystem exhausted", disk.measure())
            raise
        if not sources or any(value["status"] not in {"ok", "no_classified_prices"} for value in sources.values()):
            raise ValueError("Incomplete source reconciliation")
        if provider and "sources" in provider and set(provider["sources"]) != sources.keys():
            raise ValueError("Snapshot did not return the complete requested source scope")
        for source, info in sources.items():
            observed = sum(value["rows"] for key, value in hashes.items() if key.startswith(source + "/"))
            if info.get("classified_observations", observed) != observed:
                raise ValueError(f"Extracted row count differs from partition fingerprints for source {source}")
        durable_tree(stage)
        captured_at = datetime.now(timezone.utc).isoformat()
        checkpoint(seal, {"sources": sources, "fingerprints": hashes, "files": inventory(stage),
                          "captured_at": captured_at})
        log("extraction_sealed", sources=sorted(sources), blocks=len(hashes), observations=extracted,
            allocated_by_location=disk.breakdown(), **disk())
        captures = pending / "captures"
        if captures.exists():
            shutil.rmtree(captures)

    coverage = {"scope": "all_source_groups" if set(sources) == offline_index.ALL_CODES else "source_subset",
                "sources": sources, "watermarks": None, "strategy": "full_window_reconciliation"}
    if isinstance(provider, dict) and provider.get("kind") == "archive":
        coverage.update(strategy="observation_archive", archive=provider["archive"])
    if old and set(old["coverage"]["sources"]) != set(sources):
        raise ValueError("Use a separate state directory for a different source scope")
    previous_hashes = old.get("fingerprints", {})
    compatible = compatible_compression_config(old.get("configuration", {}), config)
    changed = {key for key in hashes.keys() | previous_hashes.keys() if hashes.get(key) != previous_hashes.get(key)}
    blocks = files_for(stage)
    codes = sorted({key[2] for key in blocks})
    affected = {key.rsplit("/", 1)[-1] for key in changed}
    if force or not compatible:
        affected.update(codes)
    computed, resumed, divisions = {}, [], {}

    def finish(version, status):
        measured = disk.measure()
        shutil.rmtree(pending)
        return {"status": status, "version": version, "calculated": computed, "reused_calculation_checkpoints": resumed,
                "database_rows_extracted": extracted, "wall_seconds": round(time.perf_counter() - wall, 3),
                "cpu_seconds": round(time.process_time() - cpu, 3), "peak_rss_mib": bounded.memory()[1],
                "temporary_bytes_sampled_peak": disk.temporary_peak, "allocated_bytes_sampled_peak": disk.peak,
                "persistent_bytes": inode_size(versions), "disk": measured}

    if not force and compatible and not changed and window == old.get("window") and coverage == old.get("coverage"):
        return finish(previous.name, "unchanged")
    candidate = pending / "version"
    candidate.mkdir()
    results = pending / "divisions"
    results.mkdir(exist_ok=True)
    work = pending / "work"
    work.mkdir()

    for division in codes:
        keys = [key for key in blocks if key[2] == division]
        inputs = [part for key in keys for part in blocks[key]]
        copy_files(inputs, candidate / "inputs", stage)
        if division not in affected:
            divisions[division] = old["divisions"][division]
            link_artifacts(previous, candidate, division)
            continue
        disk.context = {"phase": "calculation", "division": division, "completed_divisions": sorted(divisions),
                        "remaining_divisions": len(codes) - len(divisions)}
        log("division_start", **disk.context, **disk())
        path = results / division
        signature = {"/".join(key): hashes["/".join(key)] for key in keys}
        try:
            record = read_json(path / "result.json") if (path / "result.json").is_file() else None
        except json.JSONDecodeError:
            record = None
        if isinstance(record, dict) and record.get("inputs") == signature and valid_inventory(path, record.get("files")):
            resumed.append(division)
            log("division_resumed", **(disk.context | {"completed_divisions": [*divisions, division],
                                                      "remaining_divisions": len(codes) - len(divisions) - 1}))
        else:
            if path.exists():
                shutil.rmtree(path)
            part = work / "result"
            part.mkdir()
            ordered = sorted(inputs, key=lambda item: item[0])
            effective = disk.scratch(scratch_mib)
            try:
                info = bounded.build(work, UNIT, out_dir=part, settings=pi.Settings(reference=base, periods=("month",)),
                                     divisions=[division], input_files=ordered, batch_rows=batch_rows,
                                     partition_rows=partition_rows, scratch_mib=effective,
                                     check_disk=disk.during_calculation)["info"]
            except Exception as error:
                if isinstance(error, sqlite3.OperationalError) and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                    disk.fail("SQLite scratch quota or underlying filesystem exhausted",
                              disk.measure() | {"sqlite_quota_bytes": effective * MIB})
                raise
            disk.scratch_reserved = 0
            statistics = calculation_metrics(info, part, division, batch_rows)
            record = {"inputs": signature, "files": inventory(part), "metrics": statistics,
                      "division": {field: info[field] for field in ("monthly_sources", "periods", "first_day", "last_day")}}
            (part / "index_run_info.json").unlink(missing_ok=True)
            disk()
            checkpoint(part / "result.json", record)
            durable_tree(part)
            part.rename(path)
            sync_dir(results)
            computed[division] = statistics
            log("division_checkpoint", **(disk.context | statistics | disk() |
                {"completed_divisions": [*divisions, division], "remaining_divisions": len(codes) - len(divisions) - 1}),
                checkpoint=division, allocated_by_location=disk.breakdown())
        divisions[division] = record["division"]
        link_artifacts(path, candidate, division)
        disk()

    manifest = {"format": FORMAT, "status": "complete", "configuration": config, "window": window,
                "coverage": coverage, "fingerprints": hashes, "divisions": divisions,
                "captured_at": captured_at, "calculated_at": datetime.now(timezone.utc).isoformat()}
    checkpoint(candidate / "state.json", manifest)
    disk()
    durable_tree(candidate)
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
    published = finish(version, "complete")
    prune_versions(versions, versions / version, keep, protected)
    published["persistent_bytes"] = inode_size(versions)
    return published


def link_artifacts(source, target, division):
    for kind in ARTIFACTS:
        path = source / kind / f"division={division}.parquet"
        if path.is_file():
            copy_files([(None, path)], target, source)


def calculation_metrics(info, directory, division, batch_rows):
    path = directory / ARTIFACTS[0] / f"division={division}.parquet"
    periods = set()
    if path.is_file():
        with closing(pq.ParquetFile(path)) as product:
            for batch in product.iter_batches(batch_size=batch_rows, columns=["period"], use_threads=False):
                periods.update(batch.column(0).to_pylist())
    return {"observations": info["observations"], "products": info["products"],
            "periods": sorted(periods), "scratch_bytes": info["scratch_peak_bytes"]}


def already_batched(files, batch_rows):
    """Compacting full batches would recompress the same row groups."""
    for index, path in enumerate(files):
        with closing(pq.ParquetFile(path)) as parquet:
            metadata = parquet.metadata
            if (metadata.num_row_groups != 1 or metadata.num_rows > batch_rows
                    or (index < len(files) - 1 and metadata.num_rows != batch_rows)):
                return False
    return True


def compact_days(stage, batch_rows, disk, unchanged_days, *, compression_level=None):
    """Replace one day's fragments at a time, keeping the engine's row order."""
    for day in sorted(stage.glob("source-*/*/*")):
        files = sorted(day.glob("*.parquet"))
        if day in unchanged_days or len(files) < 2:
            continue
        disk.during_calculation()
        details = disk.last_details
        estimate = sum(file.stat().st_size for file in files)
        if (details["allocated_bytes"] + estimate > details["budget_bytes"]
                or details["filesystem_free_bytes"] - estimate < details["minimum_free_bytes"]):
            continue
        if compression_level is not None and already_batched(files, batch_rows):
            continue
        schema = pq.read_schema(files[0])
        if any(not schema.equals(pq.read_schema(file)) for file in files[1:]):
            continue
        output = day / "compact.tmp"
        with pq.ParquetWriter(output, schema, compression="zstd", compression_level=compression_level) as writer:
            combined = []
            count = 0
            for file in files:
                with closing(pq.ParquetFile(file)) as parquet:
                    for batch in parquet.iter_batches(batch_size=batch_rows, use_threads=False):
                        if count + batch.num_rows > batch_rows:
                            writer.write_table(pa.Table.from_batches(combined, schema=schema))
                            combined.clear()
                            count = 0
                        combined.append(batch)
                        count += batch.num_rows
                disk.during_calculation()
            if combined:
                writer.write_table(pa.Table.from_batches(combined, schema=schema))
        for file in files:
            file.unlink()
        output.rename(day / "000000000000.parquet")
        disk.during_calculation()


def reuse_published_blocks(part, hashes, previous, previous_hashes, batch_rows):
    reused_days = set()
    if previous is None:
        return reused_days
    cache = previous / "inputs"
    for key, files in files_for(part).items():
        name = "/".join(key)
        if hashes[name] != previous_hashes.get(name):
            continue
        source, month, division = key
        old_parts = sorted((cache / f"source-{source}" / division).glob(f"{month}-*/*.parquet"))
        if not old_parts:
            continue
        cached = [(date.fromisoformat(path.parent.name), path) for path in old_parts]
        try:
            cached_hash = fingerprints({key: cached}, batch_rows).get(name)
        except (OSError, pa.ArrowInvalid):
            cached_hash = None
        if cached_hash != hashes[name]:
            log("cached_input_replaced", source=source, month=month, division=division)
            continue
        for _, path in files:
            path.unlink()
        reused_days.update(path.parent for _, path in copy_files([(None, path) for path in old_parts], part, cache))
    return reused_days


def postgres_snapshot(base, until, sources, timeout, batch_rows, scratch_mib, *, since=None):
    from ..database import settings as database

    endpoint = (database.DATABASE_HOST, database.DATABASE_PORT, database.DATABASE_NAME, database.DATABASE_USER)
    endpoint_hash = sha256(json.dumps(endpoint).encode()).hexdigest()

    def prepare(stage, disk, pending, previous, previous_hashes, *, reconcile_days=None, compression_level=None):
        from sqlalchemy import text
        from . import postgres_index as pg

        hierarchy = pd.read_csv(REPO / "data/coicop_hierarchy.csv", dtype=str, keep_default_na=False)
        codes = set(hierarchy.loc[hierarchy.level.eq("7"), "code"])
        report, hashes = {}, {}
        total = 0
        captures = pending / "captures"
        captures.mkdir(exist_ok=True)
        outstanding = []
        periods = pd.period_range(since or (pd.Period(base, freq="M") - 1), until, freq="M")
        planned = len(sources) * len(periods)
        with pg.SessionLocal() as db:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": f"{timeout}s"})
            for source in sorted(sources):
                metadata = pending / "metadata.sqlite"
                cache_needed = pg.CATEGORY_SCHEMA_MAP[source] != "public"
                lru = OrderedDict()
                totals = {}
                for period in periods:
                    month = str(period)
                    disk.context = {"phase": "extraction", "source": source, "month": month,
                                    "completed_partitions": len(outstanding), "remaining_partitions": planned - len(outstanding)}
                    log("extraction_month_start", **disk.context, **disk())
                    part = pending / "partition-work"
                    part.mkdir()
                    reused_days = set()
                    chunk_start = period.start_time.date()

                    def finish_chunk(end):
                        nonlocal chunk_start
                        disk()
                        reused_days.update(reconcile_days(part, chunk_start, end))
                        chunk_start = end
                        disk()

                    store = closing(pg.metadata_store(metadata)) if cache_needed else nullcontext()
                    rows = classified = batches_written = 0
                    with store as cache:
                        if cache is not None:
                            cap = disk.scratch(scratch_mib)
                            page = cache.execute("PRAGMA page_size").fetchone()[0]
                            cache.execute(f"PRAGMA max_page_count = {cap * MIB // page}")
                        options = {"since": since} if since is not None else {}
                        if reconcile_days is not None:
                            options["on_chunk_end"] = finish_chunk
                        with closing(pg.extract_month(db, period, [source], until, lru,
                                                      batch_rows, 16384, cache, **options)) as batches:
                            for frame in batches:
                                if frame.empty:
                                    continue
                                rows += len(frame)
                                count, _ = pg.stage_batch(frame, part / f"source-{source}", batches_written, codes,
                                                          compression="zstd", compression_level=compression_level)
                                classified += count
                                batches_written += 1
                                disk.context.update(observations=rows, classified_observations=classified)
                                disk.during_calculation()
                    metadata.unlink(missing_ok=True)
                    disk.scratch_reserved = 0
                    details = {"observations": rows, "classified_observations": classified}
                    block_hashes = fingerprints(files_for(part), batch_rows)
                    saved = captures / f"{source}-{month}"
                    manifest = saved / "partition.json"
                    prior = read_json(manifest) if manifest.is_file() else None
                    if (prior and prior["counts"] == details and prior["fingerprints"] == block_hashes
                            and valid_inventory(saved, prior["files"])):
                        shutil.rmtree(part)
                        log("extraction_month_revalidated", **disk.context)
                    else:
                        reused_days.update(reuse_published_blocks(part, block_hashes, previous, previous_hashes, batch_rows))
                        compact_days(part, batch_rows, disk, reused_days, compression_level=compression_level)
                        checkpoint(part / "partition.json", {"counts": details, "fingerprints": block_hashes,
                                                              "files": inventory(part)})
                        durable_tree(part)
                        if saved.exists():
                            shutil.rmtree(saved)
                        part.rename(saved)
                        sync_dir(captures)
                    outstanding.append(saved)
                    totals[month] = details
                    hashes.update(block_hashes)
                    total += rows
                    log("extraction_month_checkpoint", **(disk.context | details | disk()))
                classified = sum(row["classified_observations"] for row in totals.values())
                report[source] = {"status": "ok" if classified else "no_classified_prices",
                                  "observations": sum(row["observations"] for row in totals.values()),
                                  "classified_observations": classified, "periods": totals}
        # A sealed extraction must come from one successfully completed read-only
        # transaction. Old partial partitions are reused only after re-reading them.
        for partition in outstanding:
            for files in files_for(partition).values():
                copy_files(files, stage, partition)
        return report, total, hashes

    prepare.partitioned = True
    prepare.checkpoint_identity = {"kind": "postgres", "endpoint": endpoint_hash, "sources": sorted(sources)}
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
    prepare.checkpoint_identity = {"kind": "stage", "path": str(source.resolve()), "expected": expected}
    return prepare


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--base", default="2026-11")
    parser.add_argument("--until", type=date.fromisoformat, required=True)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--stage", type=Path)
    inputs.add_argument("--archive-version", help="Committed archive ID or current in the state root")
    parser.add_argument("--allow-change-aware-preview", action="store_true",
                        help="Calculate a change-aware archive in an isolated state; publication is blocked")
    inputs.add_argument("--sources", nargs="+", choices=sorted(offline_index.ALL_CODES))
    parser.add_argument("--expected-observations", type=int)
    parser.add_argument("--confirm-extraction-complete", action="store_true")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--partition-rows", type=int, default=16000)
    parser.add_argument("--scratch-mib", type=int, default=768)
    parser.add_argument("--disk-mib", type=int, default=2048)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--keep-versions", type=int, default=2)
    parser.add_argument("--protect-version", action="append", default=[])
    parser.add_argument("--restart", action="store_true", help="Replace pending checkpoints with a fresh snapshot")
    parser.add_argument("--full", action="store_true", help="Recalculate all canonical divisions for comparison")
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.state.resolve().is_relative_to(REPO):
        parser.error("--state must be outside the repository")
    if args.archive_version:
        from .observation_archive import engine_provider
        prepare = engine_provider(args.state, args.archive_version, args.base, args.until,
                                  allow_change_aware_preview=args.allow_change_aware_preview)
    elif args.stage is not None:
        if args.state.resolve().is_relative_to(args.stage.resolve()) or args.stage.resolve().is_relative_to(args.state.resolve()):
            parser.error("--stage and --state must be disjoint")
        prepare = staged_snapshot(args.stage, args.base, args.until, args.batch_rows, args.expected_observations,
                                  args.confirm_extraction_complete)
    else:
        prepare = postgres_snapshot(args.base, args.until, set(args.sources or offline_index.ALL_CODES),
                                    args.timeout, args.batch_rows, args.scratch_mib)
    result = reconcile(args.state, prepare, base=args.base, until=args.until, batch_rows=args.batch_rows,
                       partition_rows=args.partition_rows, scratch_mib=args.scratch_mib, disk_mib=args.disk_mib,
                       force=args.full, min_free_mib=args.min_free_mib, keep_versions=args.keep_versions,
                       restart=args.restart, protected=set(args.protect_version))
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
