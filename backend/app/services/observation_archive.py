"""Versioned daily observations sharing the incremental engine's lock and disk budget."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4

import pandas as pd
import pyarrow.parquet as pq

from ..engine import bounded_product_index, product_index
from ..engine.publication_metadata import resolve_version, version_path
from . import incremental_index as engine, offline_index
from .index_checkpoints import DiskBudget, MIB, digest_file, inventory, log, read_json, usage

FORMAT = 1
SUPPORTED = offline_index.ALL_CODES
SUCCESS = {"ok", "no_classified_prices"}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def window_for(base, until):
    reference = pd.Period(base, freq="M")
    if str(reference) != base or until < reference.start_time.date():
        raise ValueError("Invalid archive window")
    return {"base": base, "from": str((reference - 1).start_time.date()), "until": str(until)}


def daily_parts(inputs):
    parts = defaultdict(list)
    for path in sorted(inputs.rglob("*.parquet")):
        source, division, day, filename = path.relative_to(inputs).parts
        group = source.removeprefix("source-")
        if source != f"source-{group}" or group not in SUPPORTED or division not in SUPPORTED:
            raise ValueError("Invalid archive partition path")
        parsed = date.fromisoformat(day)
        if str(parsed) != day or path.is_symlink():
            raise ValueError("Invalid archive date or symbolic link")
        parts[(group, day, division)].append((parsed, path))
    return parts


def validate(version, *, physical=True, candidate_id=None):
    marker = read_json(version / "archive.json")
    window = marker["window"]
    if marker["format"] != FORMAT or marker["version"] != (candidate_id or version.name) or marker["status"] != "committed":
        raise ValueError("Invalid archive manifest or version")
    if marker["guarantee"] not in {"full_reconciliation", "recent_window_provisional"} or marker["cursor"] is not None:
        raise ValueError("Unsupported archive guarantee or cursor")
    if window != window_for(window["base"], date.fromisoformat(window["until"])):
        raise ValueError("Invalid archive calendar")
    sources = marker["sources"]
    if not sources or sources.keys() - SUPPORTED or any(entry["status"] not in SUCCESS for entry in sources.values()):
        raise ValueError("Unreconciled archive source")
    inputs = version / "inputs"
    if (not inputs.is_dir() or (physical and inventory(inputs) != marker["files"])
            or not (version / "changes.json").is_file()):
        raise ValueError("Archive checksum or required artifact mismatch")
    changes = read_json(version / "changes.json")
    if (changes["version"] != marker["version"] or changes["guarantee"] != marker["guarantee"]
            or digest_file(version / "changes.json") != marker["changes_sha256"]):
        raise ValueError("Archive change manifest mismatch")
    parts = daily_parts(inputs)
    if {"/".join(key) for key in parts} != marker["partitions"].keys():
        raise ValueError("Archive partition manifest mismatch")
    for source, day, division in parts:
        if source not in sources or not window["from"] <= day <= window["until"]:
            raise ValueError("Archive observations outside declared scope")
        if physical:
            files = parts[(source, day, division)]
            for _, file in files:
                if not set(product_index.READ_COLUMNS).issubset(pq.read_schema(file).names):
                    raise ValueError("Archive Parquet schema mismatch")
    return marker


def change_manifest(version, previous, old, new, window, sources, refresh, mode, started):
    affected = sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))
    locations = [key.split("/") for key in affected]
    return {
        "format": FORMAT, "version": version, "previous_version": previous, "mode": mode,
        "guarantee": "recent_window_provisional" if mode == "recent" else "full_reconciliation",
        "started_at": started, "completed_at": stamp(), "window": window, "source_scope": sorted(sources),
        "refreshed_window": {"from": refresh, "until": window["until"]},
        "refreshed_partitions": sorted(key for key in old.keys() | new.keys() if key.split("/")[1] >= refresh),
        "reused_partitions": sorted(key for key in new if new[key] == old.get(key)),
        "rewritten_partitions": sorted(set(affected) & new.keys()),
        "deleted_partitions": sorted(set(affected) - new.keys()),
        "affected_sources": sorted({part[0] for part in locations}),
        "affected_dates": sorted({part[1] for part in locations}),
        "affected_months": sorted({part[1][:7] for part in locations}),
        "affected_divisions": sorted({part[2] for part in locations}),
        "affected_items": None, "changed_products": None, "row_changes": None,
        "invalidation": "whole_affected_canonical_division",
        "source_failures": {}, "cursor": None,
        "historical_revision_risk": f"Dates before {refresh} were not rechecked" if mode == "recent" else None,
    }


def bootstrap_inputs(directory, window, sources, batch_rows):
    manifest = read_json(directory / "state.json")
    if (manifest["format"] != engine.FORMAT or manifest["status"] != "complete" or manifest["window"] != window
            or set(manifest["coverage"]["sources"]) != sources
            or manifest["coverage"].get("archive", {}).get("guarantee", "full_reconciliation") != "full_reconciliation"):
        raise ValueError("Engine state scope, status or history is incompatible with bootstrap")
    cfg = manifest["configuration"]
    current = engine.configuration(window["base"])
    invariant_files = {"bounded_product_index.py", "product_index.py", "unit_normalization_2026_EN.py", "coicop_hierarchy.csv"}
    if (cfg["methodology"] != current["methodology"] or cfg["settings"] != current["settings"]
            or any(cfg["input_contract"].get(name) != current["input_contract"][name] for name in invariant_files)):
        raise ValueError("Engine methodology or observation semantics differ")
    inputs = directory / "inputs"
    if not inputs.is_dir() or engine.fingerprints(engine.files_for(inputs), batch_rows) != manifest["fingerprints"]:
        raise ValueError("Engine input fingerprint mismatch")
    return inputs, manifest["coverage"]["sources"]


def update(root, base, until, sources, *, mode, recent_days=None, bootstrap=None, timeout=30, batch_rows=8192,
           disk_mib=1536, scratch_mib=768, min_free_mib=256, keep=2, confirm_bootstrap_origin=False):
    if mode == "exact":
        raise ValueError("Exact incremental extraction is disabled: no verified commit-ordered changes, deletes and metadata history")
    if (mode not in {"full", "recent", "bootstrap"} or not sources or sources - SUPPORTED
            or min(timeout, batch_rows, disk_mib, scratch_mib) < 1 or min_free_mib < 0 or keep < 2
            or (mode == "recent" and (recent_days is None or recent_days < 1))):
        raise ValueError("Invalid extraction scope or resource settings")
    if (mode == "bootstrap") != (bootstrap is not None):
        raise ValueError("Bootstrap requires a committed engine version directory")
    if confirm_bootstrap_origin and mode != "bootstrap":
        raise ValueError("Origin attestation applies only to bootstrap")
    if bootstrap and (root.resolve().is_relative_to(bootstrap.resolve().parent.parent)
                      or bootstrap.resolve().is_relative_to(root.resolve())):
        raise ValueError("Bootstrap source and destination must be disjoint")
    active_window = window_for(base, until)
    root.mkdir(parents=True, exist_ok=True)
    with engine.exclusive(root):
        return _update(root, active_window, sources, mode, recent_days, bootstrap, timeout,
                       batch_rows, DiskBudget(root, disk_mib * MIB, min_free_mib * MIB), scratch_mib, keep,
                       confirm_bootstrap_origin)


def _update(root, window, sources, mode, recent_days, bootstrap, timeout, batch_rows, disk, scratch_mib, keep,
            confirm_bootstrap_origin):
    start, cpu, started = time.perf_counter(), time.process_time(), stamp()
    archive = root / "archive"
    versions = archive / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    previous = resolve_version(archive) if (archive / "current.json").is_file() else None
    try:
        prior = validate(previous) if previous else None
    except (OSError, ValueError, KeyError):
        if mode != "full":
            raise
        log("archive_full_recovery", previous_version=previous.name)
        prior = None
    config = engine.configuration(window["base"])
    if prior and (prior["window"]["base"] != window["base"] or prior["window"]["until"] > window["until"]
                  or prior["sources"].keys() != sources):
        raise ValueError("Archive window or source scope conflicts with current generation")
    if mode == "recent" and not prior:
        raise ValueError("Recent extraction requires a validated full or bootstrapped archive")
    cutoff = date.fromisoformat(window["until"])
    refresh = window["from"]
    if mode == "recent":
        refresh = max(refresh, str(cutoff - timedelta(days=min(recent_days, (cutoff - date.fromisoformat(refresh)).days + 1) - 1)))
        if refresh > str(date.fromisoformat(prior["window"]["until"]) + timedelta(days=1)):
            raise ValueError("Recent window leaves unqueried days after the prior archive")
    disk.context = {"phase": "observation_archive", "mode": mode}
    log("archive_extraction_started", window=window, refresh_from=refresh, sources=sorted(sources))
    work = archive / ".work"
    fetch = (engine.postgres_snapshot(window["base"], cutoff, sources, timeout, batch_rows, scratch_mib,
                                     since=date.fromisoformat(refresh) if mode == "recent" else None)
             if bootstrap is None or confirm_bootstrap_origin else None)
    endpoint = fetch.checkpoint_identity.get("endpoint") if fetch else None
    if mode == "recent" and (not endpoint or prior["endpoint"] != endpoint or prior["configuration"] != config):
        raise ValueError("Recent mode needs a full archive from the same verified endpoint and input contract")
    identity = {"window": window, "sources": sorted(sources), "mode": mode, "refresh": refresh,
                "previous": previous.name if previous else None, "configuration": config, "endpoint": endpoint}
    if work.exists() and (not (work / "plan.json").is_file() or read_json(work / "plan.json") != identity):
        shutil.rmtree(work)
    work.mkdir(exist_ok=True)
    engine.checkpoint(work / "plan.json", identity)
    seal_path = work / "fresh.json"
    fresh = work / "fresh"
    sealed = read_json(seal_path) if seal_path.is_file() else None
    if sealed and (not fresh.is_dir() or inventory(fresh) != sealed["files"]):
        raise ValueError("Archive extraction checkpoint is damaged; move the work directory aside and reconcile")
    cleanup = ("candidate", "partition-work", "metadata.sqlite")
    for name in (*cleanup, "fresh") if sealed is None else cleanup:
        path = work / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    disk()
    fresh.mkdir(exist_ok=True)
    candidate = work / "candidate"
    inputs = candidate / "inputs"
    inputs.mkdir(parents=True)
    transferred = 0
    transport = Counter()
    monthly = None
    if sealed is not None:
        report = sealed["sources"]
        monthly = sealed.get("monthly_fingerprints")
        log("archive_extraction_resumed", sources=sorted(report), rows_transferred=0)
    elif bootstrap is not None:
        from .migrate_compact_checkpoints import read_lease

        with read_lease(bootstrap.parent.parent):
            external, report = bootstrap_inputs(bootstrap, window, sources, batch_rows)
            engine.copy_files([part for files in daily_parts(external).values() for part in files], fresh, external)
            monthly = read_json(bootstrap / "state.json")["fingerprints"]
    else:
        from .postgres_index import transfer_metrics

        token = transfer_metrics.set(transport)
        try:
            reusable = previous if prior is not None and mode == "full" else None
            known = (prior.get("monthly_fingerprints") or
                     engine.fingerprints(engine.files_for(previous / "inputs"), batch_rows)) if reusable else {}
            report, transferred, monthly = fetch(fresh, disk, work, reusable, known)
        except Exception as error:
            log("archive_source_extraction_failed", error_type=type(error).__name__, **disk.context)
            raise
        finally:
            transfer_metrics.reset(token)
    if set(report) != sources or any(value["status"] not in SUCCESS for value in report.values()):
        raise ValueError("An archive requires all requested sources")
    if sealed is None:
        engine.durable_tree(fresh)
        engine.checkpoint(seal_path, {"sources": report, "files": inventory(fresh), "monthly_fingerprints": monthly})
    extracted = time.perf_counter()
    prior_parts = daily_parts(previous / "inputs") if prior else {}
    prior_hashes = prior["partitions"] if prior else {}
    fresh_parts = daily_parts(fresh)
    fresh_hashes = engine.fingerprints(fresh_parts, batch_rows)
    for source, evidence in report.items():
        actual = sum(signature["rows"] for (group, _, _), signature in
                     ((key, fresh_hashes["/".join(key)]) for key in fresh_parts) if group == source)
        if actual != evidence.get("classified_observations", actual):
            raise ValueError(f"Classified row count mismatch for source {source}")
    counts = defaultdict(Counter)
    hashes = {}
    for key in sorted(prior_parts.keys() | fresh_parts.keys()):
        source, day, division = key
        name = "/".join(key)
        if source not in sources or not window["from"] <= day <= window["until"]:
            raise ValueError("Extracted observations outside archive scope")
        if day < refresh:
            if key in fresh_parts:
                raise ValueError("Extractor returned data outside authoritative refresh")
            chosen, origin, signature = prior_parts[key], previous / "inputs", prior_hashes[name]
        elif key not in fresh_parts:
            continue  # A successful authoritative query can delete the entire day.
        else:
            signature = fresh_hashes[name]
            if signature == prior_hashes.get(name):
                chosen, origin = prior_parts[key], previous / "inputs"
            else:
                chosen, origin = fresh_parts[key], fresh
        engine.copy_files(chosen, inputs, origin)
        hashes[name] = signature
        counts[source][day[:7]] += signature["rows"]
    # Reports describe the complete archive, including carried history.
    for code in report:
        report[code] = {"status": "ok" if counts[code] else "no_classified_prices",
                        "classified_observations": sum(counts[code].values()),
                        "periods": {month: {"classified_observations": rows} for month, rows in counts[code].items()}}
    version = uuid4().hex
    changes = change_manifest(version, previous.name if previous else None, prior_hashes, hashes,
                              window, report, refresh, mode, started)
    if previous and not prior:
        changes["affected_sources"] = sorted(sources)
        changes["affected_divisions"] = sorted(SUPPORTED)
        changes["invalidation"] = "all_divisions_after_corrupt_baseline"
    changes_done = time.perf_counter()
    log("archive_change_manifest", changed=len(changes["rewritten_partitions"]), reused=len(changes["reused_partitions"]))
    state = {"format": FORMAT, "status": "committed", "version": version, "window": window, "sources": report,
             "guarantee": changes["guarantee"], "cursor": None, "partitions": hashes,
             "files": inventory(inputs), "created_at": stamp(),
             "configuration": config, "endpoint": endpoint,
             "origin_evidence": ("operator_attested" if confirm_bootstrap_origin else "bootstrap_unknown"
                                 if mode == "bootstrap" else "configured_database_endpoint")}
    if mode != "recent":
        state["monthly_fingerprints"] = monthly
    engine.checkpoint(candidate / "changes.json", changes)
    state["changes_sha256"] = digest_file(candidate / "changes.json")
    engine.checkpoint(candidate / "archive.json", state)
    engine.durable_tree(candidate)
    validate(candidate, candidate_id=version)
    disk()
    destination = versions / version
    candidate.rename(destination)
    engine.sync_dir(versions)
    # Until the pointer advances, a crash leaves the previous archive authoritative.
    validation_done = time.perf_counter()
    engine.checkpoint(archive / "current.json", {"version": version})
    log("archive_activated", archive_version=version, guarantee=changes["guarantee"])
    shutil.rmtree(work)
    collect(root, versions, destination, keep)
    return {"version": version, "guarantee": changes["guarantee"], "rows_transferred": transferred,
            "postgres_transport": dict(transport),
            "reused_partitions": len(changes["reused_partitions"]), "rewritten_partitions": len(changes["rewritten_partitions"]),
            "extraction_seconds": extracted - start, "change_seconds": changes_done - extracted,
            "validation_seconds": validation_done - changes_done, "wall_seconds": time.perf_counter() - start,
            "cpu_seconds": time.process_time() - cpu, "peak_rss_mib": bounded_product_index.memory()[1],
            "temporary_bytes_sampled_peak": disk.temporary_peak,
            "persistent_bytes": usage((archive,))["archive"]}


def engine_provider(root, requested, base, until):
    archive = root / "archive"
    path = resolve_version(archive) if requested == "current" else version_path(archive, requested)
    marker = validate(path, physical=False)
    if marker["window"] != window_for(base, until):
        raise ValueError("Archive does not match requested calculation window")
    if marker["configuration"] != engine.configuration(base):
        raise ValueError("Archive input contract differs from the engine")
    provenance = {"version": path.name, "guarantee": marker["guarantee"]}
    if provenance["guarantee"] != "full_reconciliation":
        raise ValueError("Recent-window archives are preview-only and cannot activate an engine result")

    def prepare(stage, check_disk):
        current = validate(path)
        engine.copy_files([part for files in daily_parts(path / "inputs").values() for part in files], stage, path / "inputs")
        check_disk()
        return current["sources"], 0

    prepare.checkpoint_identity = {"kind": "archive", "archive": provenance, "sources": sorted(marker["sources"])}
    return prepare


def maintenance(root, action, value):
    archive = root / "archive"
    with engine.exclusive(root):
        current = resolve_version(archive)
        if action == "rollback":
            target = version_path(archive, value)
            validate(target)
            engine.checkpoint(archive / "current.json", {"version": value})
            log("archive_rollback_completed", archive_version=value)
        else:
            if value < 2:
                raise ValueError("Keep at least two archive versions")
            collect(root, archive / "versions", current, value)


def collect(root, versions, current, keep):
    plan = root / ".pending" / "plan.json"
    pin = ((read_json(plan).get("provider") or {}).get("archive") or {}).get("version") if plan.is_file() else None
    paths = sorted((path for path in versions.iterdir() if path != current and re.fullmatch(r"[0-9a-f]{32}", path.name)
                    and (path / "archive.json").is_file()),
                   key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in paths[keep - 1:]:
        if path.name != pin:
            shutil.rmtree(path)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("action", choices=["update", "inspect", "validate", "changes", "rollback", "gc"])
    parser.add_argument("--mode", choices=["full", "recent", "exact", "bootstrap"], default="full")
    parser.add_argument("--base", default="2026-11")
    parser.add_argument("--until", type=date.fromisoformat)
    parser.add_argument("--sources", nargs="+", choices=sorted(SUPPORTED), default=sorted(SUPPORTED))
    parser.add_argument("--recent-days", type=int)
    parser.add_argument("--engine-version", type=Path)
    parser.add_argument("--confirm-bootstrap-origin", action="store_true",
                        help="Attest that the source version came from the currently configured PostgreSQL endpoint")
    parser.add_argument("--version")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--batch-rows", type=int, default=8192)
    parser.add_argument("--disk-mib", type=int, default=1536)
    parser.add_argument("--scratch-mib", type=int, default=768)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--keep", type=int, default=2)
    args = parser.parse_args()
    if args.state.resolve().is_relative_to(engine.REPO):
        parser.error("--state must be outside the checkout")
    if args.action == "update":
        if args.until is None:
            parser.error("update requires --until")
        result = update(args.state, args.base, args.until, set(args.sources), mode=args.mode,
                        recent_days=args.recent_days, bootstrap=args.engine_version, timeout=args.timeout,
                        batch_rows=args.batch_rows, disk_mib=args.disk_mib, scratch_mib=args.scratch_mib,
                        min_free_mib=args.min_free_mib, keep=args.keep, confirm_bootstrap_origin=args.confirm_bootstrap_origin)
    elif args.action in {"rollback", "gc"}:
        if args.action == "rollback" and not args.version:
            parser.error("rollback requires --version")
        maintenance(args.state, args.action, args.version if args.action == "rollback" else args.keep)
        return
    else:
        with engine.exclusive(args.state):
            archive = args.state / "archive"
            path = version_path(archive, args.version) if args.version else resolve_version(archive)
            state = validate(path)
            result = read_json(path / "changes.json") if args.action == "changes" else state
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
