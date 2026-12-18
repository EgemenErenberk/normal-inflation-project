"""Versioned daily observations sharing the incremental engine's lock and disk budget."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import os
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
from . import incremental_index as engine, offline_index, ingestion_metadata, ingestion_recovery
from .index_checkpoints import DiskBudget, MIB, digest_file, inventory, log, read_json, usage

FORMAT = 1
SUPPORTED = offline_index.ALL_CODES
SUCCESS = {"ok", "no_classified_prices"}
CHANGE_AWARE = "metadata_change_aware_preview"
ARCHIVE_COMPRESSION_LEVEL = 6
# The prior catalog has the same format and exact comparison semantics.
STRICT_CATALOG_CONTRACTS = {
    "b6efb245c019a4e1a5e9dba607c64d231f809a1aed05eec9820a0280291135e6",
    "63a88cfcd2dde92542140565bdf03fdb86b586e994d4d9edcaf33bef6904d703",
}
# Phase 4.6 used the metadata module's file digest as its input contract.
# Only the run-planning policy changed. Both line endings represent the same v2 catalog.
PRIOR_METADATA_CONTRACTS = {
    "a95ca1ffcbd6b73ff9aba80b27289eaaaa3443b85756437e8c1fb309a2b86b98",
    "6055c381c84db44ade1b73f4a8bb0ba2fb0746fc970ce4495ab10656fd72aab9",
}
# Phase 4.7 digests (LF and CRLF). These files changed transport/checkpoint
# mechanics only. Other inputs and methodology must still match exactly.
LEGACY_ARCHIVE_INPUTS = {
    "incremental_index.py": {
        "855c72816a86396e4cc4f4e1518bf0379b03798ec047c0ab74e59228fd406edf",
        "a830b3e65793824867ac274b2b251f2f5c9d864baed5664b3a72e01266a8de60",
    },
    "postgres_index.py": {
        "faa84e4f6e0e7fd5d80ef1aa6d8356f88656863d9efeda76befa4ea81ee99e32",
        "1117f52e0139c9170eeb7a0b1c0b8775a67c19cdc76199b81b3e268f9befb681",
    },
    "index_checkpoints.py": {
        "4e436c76c936bb5add781adcc1ebb3815e594bbc8493bf44ff7c79e55f1ea2bb",
        "f879ba08735afd64c039ef3b9aae13cfad52f6932b96b5685c6a0f3df82586c5",
    },
}


def compatible_archive_config(saved, current):
    if engine.compatible_compression_config(saved, current):
        return True
    contract = saved.get("input_contract", {})
    if not all(contract.get(name) in digests for name, digests in LEGACY_ARCHIVE_INPUTS.items()):
        return False
    return saved | {"input_contract": contract | {name: current["input_contract"][name]
                                                  for name in LEGACY_ARCHIVE_INPUTS}} == current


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
    if marker["guarantee"] not in {"full_reconciliation", "recent_window_provisional", CHANGE_AWARE} or marker["cursor"] is not None:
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
    if marker["guarantee"] == CHANGE_AWARE:
        metadata = marker.get("ingestion_metadata", {})
        path = version / "ingestion.sqlite"
        if metadata.get("format") not in {1, ingestion_metadata.FORMAT} or not path.is_file():
            raise ValueError("Archive ingestion metadata missing or incompatible")
        if physical and digest_file(path) != metadata.get("sha256"):
            raise ValueError("Archive ingestion metadata checksum mismatch")
    changes = read_json(version / "changes.json")
    if (changes["version"] != marker["version"] or changes["guarantee"] != marker["guarantee"]
            or digest_file(version / "changes.json") != marker["changes_sha256"]
            or changes.get("ingestion_recoveries", []) != marker.get("ingestion_recoveries", [])
            or changes.get("provisional_ingestion_recoveries", []) != marker.get("provisional_ingestion_recoveries", [])):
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
           disk_mib=1536, scratch_mib=768, min_free_mib=256, keep=2, confirm_bootstrap_origin=False,
           rebaseline_metadata=False, recovery_evidence=None, protected=(), rollover_seed=None,
           recovery_mode="strict"):
    if mode == "exact":
        raise ValueError("Exact incremental extraction is disabled: no verified commit-ordered changes, deletes and metadata history")
    if (mode not in {"full", "recent", "bootstrap", "change-aware"} or not sources or sources - SUPPORTED
            or min(timeout, batch_rows, disk_mib, scratch_mib) < 1 or min_free_mib < 0 or keep < 2
            or (mode == "recent" and (recent_days is None or recent_days < 1))):
        raise ValueError("Invalid extraction scope or resource settings")
    if (mode == "bootstrap") != (bootstrap is not None):
        raise ValueError("Bootstrap requires a committed engine version directory")
    if rebaseline_metadata and mode != "change-aware":
        raise ValueError("Metadata rebaseline applies only to change-aware mode")
    if recovery_evidence is not None and mode != "change-aware":
        raise ValueError("Ingestion recovery evidence applies only to change-aware mode")
    if recovery_mode not in {"strict", "provisional"} or (recovery_mode == "provisional" and mode != "change-aware"):
        raise ValueError("Provisional ingestion recovery requires change-aware mode")
    if rollover_seed is not None and mode != "change-aware":
        raise ValueError("Rollover seed requires change-aware mode")
    recoveries = ingestion_recovery.parse(recovery_evidence) if recovery_evidence is not None else []
    if confirm_bootstrap_origin and mode != "bootstrap":
        raise ValueError("Origin attestation applies only to bootstrap")
    if bootstrap and (root.resolve().is_relative_to(bootstrap.resolve().parent.parent)
                      or bootstrap.resolve().is_relative_to(root.resolve())):
        raise ValueError("Bootstrap source and destination must be disjoint")
    active_window = window_for(base, until)
    root.mkdir(parents=True, exist_ok=True)
    with engine.exclusive(root), ingestion_recovery.catalog_mode(recovery_mode):
        try:
            return _update(root, active_window, sources, mode, recent_days, bootstrap, timeout,
                           batch_rows, DiskBudget(root, disk_mib * MIB, min_free_mib * MIB), scratch_mib, keep,
                           confirm_bootstrap_origin, rebaseline_metadata, recoveries, protected, rollover_seed, recovery_mode)
        except (Exception, KeyboardInterrupt):
            if mode == "change-aware":
                cleanup_unsealed_metadata(root / "archive" / ".work")
            raise


def cleanup_unsealed_metadata(work):
    if (work / "fresh.json").exists():
        return
    for name in ("ingestion-before.sqlite", "ingestion-verified.sqlite"):
        try:
            (work / name).unlink(missing_ok=True)
        except OSError as exc:
            log("archive_metadata_cleanup_failed", artifact=name, error=str(exc))


def _update(root, window, sources, mode, recent_days, bootstrap, timeout, batch_rows, disk, scratch_mib, keep,
            confirm_bootstrap_origin, rebaseline_metadata, recoveries, protected=(), rollover_seed=None,
            recovery_mode="strict"):
    start, cpu, started = time.perf_counter(), time.process_time(), stamp()
    archive = root / "archive"
    versions = archive / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    previous = resolve_version(archive) if (archive / "current.json").is_file() else None
    seeded = previous is None and rollover_seed is not None
    if seeded:
        previous = rollover_seed.resolve()
        if previous.stat().st_dev != versions.stat().st_dev:
            raise ValueError("Rollover archive seed requires a shared filesystem")
    try:
        prior = validate(previous) if previous else None
    except (OSError, ValueError, KeyError):
        if mode != "full":
            raise
        log("archive_full_recovery", previous_version=previous.name)
        prior = None
    config = engine.configuration(window["base"])
    if seeded and (prior["guarantee"] != CHANGE_AWARE or prior["window"]["from"] > window["from"]
                   or prior["window"]["until"] < window["from"]
                   or pd.Period(prior["window"]["base"], freq="M") >= pd.Period(window["base"], freq="M")):
        raise ValueError("Rollover seed lacks compatible committed overlap")
    if prior and ((not seeded and prior["window"]["base"] != window["base"]) or prior["window"]["until"] > window["until"]
                  or prior["sources"].keys() != sources):
        raise ValueError("Archive window or source scope conflicts with current generation")
    if mode == "recent" and not prior:
        raise ValueError("Recent extraction requires a validated full or bootstrapped archive")
    if prior and prior.get("provisional_ingestion_recoveries") and mode != "change-aware":
        raise ValueError("Provisional recovery can only be resolved through change-aware reconciliation")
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
    if mode == "recent" and (not endpoint or prior["endpoint"] != endpoint
                             or not compatible_archive_config(prior["configuration"], config)):
        raise ValueError("Recent mode needs a full archive from the same verified endpoint and input contract")
    identity = {"window": window, "sources": sorted(sources), "mode": mode, "refresh": refresh,
                "previous": previous.name if previous else None, "configuration": config, "endpoint": endpoint}
    if mode == "change-aware":
        identity["metadata_contract"] = digest_file(Path(ingestion_metadata.__file__))
        identity["rebaseline_metadata"] = rebaseline_metadata
        if recoveries:
            identity["recovery_evidence"] = recoveries
        if recovery_mode == "provisional":
            identity["recovery_mode"] = recovery_mode
        if seeded:
            identity["rollover_seed"] = str(previous)
    plan = work / "plan.json"
    old_plan = read_json(plan) if plan.is_file() else {}
    if (recovery_mode == "strict" and old_plan.get("metadata_contract") in STRICT_CATALOG_CONTRACTS
            and "metadata_contract" in identity):
        old_plan = old_plan | {"metadata_contract": identity["metadata_contract"]}
    sealed_plan = (work / "fresh.json").is_file()
    compatible_seal = (sealed_plan and compatible_archive_config(old_plan.get("configuration", {}), config)
                       and (old_plan | {"configuration": config}) == identity)
    if work.exists() and old_plan != identity and not compatible_seal:
        if ((recoveries or old_plan.get("recovery_evidence") or recovery_mode == "provisional"
             or old_plan.get("recovery_mode") == "provisional") and (work / "fresh.json").exists()
                and old_plan.get("previous") == identity["previous"]):
            raise ValueError("A sealed recovery checkpoint exists; resume with the same plan or move it aside")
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
    if mode == "change-aware" and sealed is None:
        # Discard obsolete unsealed bytes before taking the initial disk
        # measurement. A prior budget failure may have left no headroom.
        for replay in work.glob("replay-*"):
            if re.fullmatch(r"replay-\d{4}-\d{2}-\d{2}", replay.name) and replay.is_dir():
                shutil.rmtree(replay)
    disk()
    fresh.mkdir(exist_ok=True)
    candidate = work / "candidate"
    inputs = candidate / "inputs"
    inputs.mkdir(parents=True)
    transferred = 0
    transport = Counter()
    monthly = None
    scopes = dict.fromkeys(sources, refresh)
    metadata_counts = None
    observation_scope = None
    accepted = prior.get("ingestion_recoveries", []) if prior else []
    previous_provisional = prior.get("provisional_ingestion_recoveries", []) if prior else []
    provisional = []
    previously_accepted = len(accepted)
    if mode == "change-aware":
        verified = work / "ingestion-verified.sqlite"
        baseline = previous / "ingestion.sqlite" if prior and prior["guarantee"] == CHANGE_AWARE else None
        if baseline:
            saved = prior["ingestion_metadata"]
            saved_config = prior["configuration"]
            if seeded:
                saved_config = saved_config | {"settings": saved_config["settings"] | {"reference": window["base"]}}
            if not endpoint or prior["endpoint"] != endpoint or not compatible_archive_config(saved_config, config) or (
                    saved.get("category_schema_map") != scope_mapping(sources)):
                raise ValueError("Change-aware baseline endpoint, mapping or configuration differs")
            compatible = (saved["format"] == ingestion_metadata.FORMAT and saved.get("input_contract") in
                          (PRIOR_METADATA_CONTRACTS | STRICT_CATALOG_CONTRACTS | {identity["metadata_contract"]}))
            if not compatible:
                if not rebaseline_metadata:
                    raise ValueError("Incompatible ingestion metadata; use --rebaseline-metadata for a full bracketed replay")
                baseline = None
        if recovery_mode == "provisional" and baseline is None:
            raise ValueError("Provisional ingestion recovery requires a compatible committed metadata baseline")
        before = verified if sealed else work / "ingestion-before.sqlite"
        if sealed:
            if not verified.is_file() or digest_file(verified) != sealed.get("metadata_sha256"):
                raise ValueError("Verified metadata checkpoint is damaged")
            try:
                metadata_counts = ingestion_metadata.verify(verified, sources, timeout, batch_rows, disk)
            except ingestion_metadata.IngestionStateError:
                raise
            except ValueError:
                seal_path.unlink(missing_ok=True)
                verified.unlink(missing_ok=True)
                raise
        else:
            verified.unlink(missing_ok=True)
            metadata_counts = ingestion_metadata.capture(before, sources, timeout, batch_rows, disk, scratch_mib)
        accepted, allowed, replay = ingestion_recovery.authorize(
            before, baseline, sources, recoveries, accepted, previous_provisional)
        provisional, provisional_allowed, provisional_replay = ingestion_recovery.provisional_recoveries(
            before, sources, accepted, previous_provisional, recovery_mode)
        allowed.update(provisional_allowed)
        replay.update(provisional_replay)
        first = date.fromisoformat(window["from"])
        planned = ingestion_metadata.refresh_scopes(before, baseline, sources, first, cutoff,
                                                     date.fromisoformat(prior["window"]["until"]) if baseline else cutoff,
                                                     recovered=allowed)
        planned.update(dict.fromkeys(sources if rebaseline_metadata else replay, first))
        scopes = {code: str(day) for code, day in planned.items()}
        observation_scope = {code: {"from": day, "until": window["until"]} for code, day in sorted(scopes.items())}
        log("change_aware_scopes", scopes=observation_scope, metadata_rows=metadata_counts)
        if sealed:
            if sealed.get("scopes") != scopes:
                raise ValueError("Verified replay scope differs from checkpoint")
            report = sealed["sources"]
            log("archive_extraction_resumed", sources=sorted(report), rows_transferred=0)
        else:
            reconcile_days = daily_reconciler(previous, prior, batch_rows) if prior else None
            report, transferred = fetch_scopes(fresh, work, scopes, window, timeout, batch_rows,
                                               scratch_mib, disk, transport, reconcile_days=reconcile_days)
        try:
            after_counts = ingestion_metadata.verify(before, sources, timeout, batch_rows, disk)
            if metadata_counts != after_counts:
                raise ValueError("Ingestion metadata changed during capture; previous archive preserved")
        except ingestion_metadata.IngestionStateError:
            raise
        except ValueError:
            seal_path.unlink(missing_ok=True)
            verified.unlink(missing_ok=True)
            raise
        if not sealed:
            engine.durable_tree(fresh)
            os.link(before, verified)
            engine.checkpoint(seal_path, {"sources": report, "files": inventory(fresh), "scopes": scopes,
                                          "metadata_sha256": digest_file(verified)})
        if baseline and not scopes and prior["window"] == window and ingestion_metadata.same_metadata(before, baseline):
            shutil.rmtree(work)
            log("archive_unchanged", archive_version=previous.name, guarantee=CHANGE_AWARE)
            return {"status": "unchanged", "version": previous.name, "guarantee": CHANGE_AWARE,
                    "rows_transferred": 0, "metadata_rows": metadata_counts, "postgres_transport": dict(transport),
                    "reused_partitions": len(prior["partitions"]), "rewritten_partitions": 0, "deleted_partitions": 0,
                    "wall_seconds": time.perf_counter() - start, "cpu_seconds": time.process_time() - cpu,
                    "peak_rss_mib": bounded_product_index.memory()[1],
                    "temporary_bytes_sampled_peak": disk.temporary_peak,
                    "allocated_bytes_sampled_peak": disk.peak, "filesystem_free_bytes_sampled_min": disk.minimum_free_observed,
                    "persistent_bytes": usage((archive,))["archive"]}
    elif sealed is not None:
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
            options = {"compression_level": ARCHIVE_COMPRESSION_LEVEL} if getattr(fetch, "partitioned", False) else {}
            report, transferred, monthly = fetch(fresh, disk, work, reusable, known, **options)
        except Exception as error:
            log("archive_source_extraction_failed", error_type=type(error).__name__, **disk.context)
            raise
        finally:
            transfer_metrics.reset(token)
    if set(report) != sources or any(value["status"] not in SUCCESS for value in report.values()):
        raise ValueError("An archive requires all requested sources")
    if sealed is None and mode != "change-aware":
        engine.durable_tree(fresh)
        engine.checkpoint(seal_path, {"sources": report, "files": inventory(fresh), "monthly_fingerprints": monthly})
    extracted = time.perf_counter()
    prior_parts = daily_parts(previous / "inputs") if prior else {}
    if seeded:
        prior_parts = {key: files for key, files in prior_parts.items() if key[1] >= window["from"]}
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
        if source not in scopes or day < scopes[source]:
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
    if mode == "change-aware":
        changes.update(guarantee=CHANGE_AWARE, refreshed_scopes=observation_scope, refreshed_window=None,
                       refreshed_partitions=[key for key in sorted(prior_hashes.keys() | hashes.keys())
                                             if key.split("/")[0] in scopes
                                             and key.split("/")[1] >= scopes[key.split("/")[0]]],
                       historical_revision_risk="Metadata-bracketed replay; direct or untracked database edits may remain")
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
    if mode == "change-aware":
        metadata_path = baseline if baseline and ingestion_metadata.same_metadata(before, baseline) else verified
        os.link(metadata_path, candidate / "ingestion.sqlite")
        state["ingestion_metadata"] = {"format": ingestion_metadata.FORMAT, "sha256": digest_file(candidate / "ingestion.sqlite"),
                                       "category_schema_map": scope_mapping(sources), "rows": metadata_counts,
                                       "input_contract": identity["metadata_contract"]}
    elif mode != "recent":
        state["monthly_fingerprints"] = monthly
    if accepted:
        changes["ingestion_recoveries"] = state["ingestion_recoveries"] = accepted
    if provisional:
        changes["provisional_ingestion_recoveries"] = state["provisional_ingestion_recoveries"] = provisional
    engine.checkpoint(candidate / "changes.json", changes)
    state["changes_sha256"] = digest_file(candidate / "changes.json")
    engine.checkpoint(candidate / "archive.json", state)
    engine.durable_tree(candidate)
    validate(candidate, candidate_id=version)
    disk()
    for entry in accepted[previously_accepted:]:
        ingestion_recovery.require_active_approval(entry["proof"], datetime.now(timezone.utc))
    destination = versions / version
    candidate.rename(destination)
    engine.sync_dir(versions)
    # Until the pointer advances, a crash leaves the previous archive authoritative.
    validation_done = time.perf_counter()
    engine.checkpoint(archive / "current.json", {"version": version})
    log("archive_activated", archive_version=version, guarantee=changes["guarantee"],
        provisional_ingestion_recoveries=len(provisional))
    shutil.rmtree(work)
    collect(root, versions, destination, keep, protected)
    return {"version": version, "guarantee": changes["guarantee"], "rows_transferred": transferred,
            "postgres_transport": dict(transport), "metadata_rows": metadata_counts,
            "affected_divisions": changes["affected_divisions"], "deleted_partitions": len(changes["deleted_partitions"]),
            "reused_partitions": len(changes["reused_partitions"]), "rewritten_partitions": len(changes["rewritten_partitions"]),
            "extraction_seconds": extracted - start, "change_seconds": changes_done - extracted,
            "validation_seconds": validation_done - changes_done, "wall_seconds": time.perf_counter() - start,
            "cpu_seconds": time.process_time() - cpu, "peak_rss_mib": bounded_product_index.memory()[1],
            "temporary_bytes_sampled_peak": disk.temporary_peak,
            "allocated_bytes_sampled_peak": disk.peak, "filesystem_free_bytes_sampled_min": disk.minimum_free_observed,
            "persistent_bytes": usage((archive,))["archive"]}


def scope_mapping(sources):
    return {code: ingestion_metadata.CATEGORY_SCHEMA_MAP[code] for code in sorted(sources)}


def daily_reconciler(previous, prior, batch_rows):
    inputs = previous / "inputs"
    cached = daily_parts(inputs)
    signatures = prior["partitions"]

    def reconcile(part, start, end):
        reused = set()
        eligible = {key: files for key, files in daily_parts(part).items()
                    if key in cached and start <= files[0][0] < end}
        for key, signature in engine.fingerprints(eligible, batch_rows).items():
            if signature != signatures[key]:
                continue
            old = cached[tuple(key.split("/"))]
            for _, path in old:
                if digest_file(path) != prior["files"].get(path.relative_to(inputs).as_posix()):
                    raise ValueError(f"Previous archive checksum mismatch during replay: {key}")
            if engine.fingerprints({tuple(key.split("/")): old}, batch_rows)[key] != signature:
                raise ValueError(f"Previous archive logical fingerprint mismatch during replay: {key}")
            for _, path in eligible[tuple(key.split("/"))]:
                path.unlink()
            reused.update(path.parent for _, path in engine.copy_files(old, part, inputs))
        return reused

    return reconcile


def fetch_scopes(fresh, work, scopes, window, timeout, batch_rows, scratch_mib, disk, transport, *, reconcile_days=None):
    from .postgres_index import transfer_metrics

    groups = defaultdict(set)
    for code, day in scopes.items():
        groups[day].add(code)
    report = {code: dict(status="ok") for code in read_json(work / "plan.json")["sources"] if code not in scopes}
    transferred = 0
    token = transfer_metrics.set(transport)
    try:
        for day, codes in sorted(groups.items()):
            pending = work / ("replay-" + day)
            pending.mkdir(exist_ok=True)
            for name in ("partition-work", "metadata.sqlite"):
                path = pending / name
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            fetch = engine.postgres_snapshot(window["base"], date.fromisoformat(window["until"]), codes, timeout,
                                             batch_rows, scratch_mib, since=date.fromisoformat(day))
            if getattr(fetch, "partitioned", False):
                statuses, rows, _ = fetch(fresh, disk, pending, None, {}, reconcile_days=reconcile_days,
                                          compression_level=ARCHIVE_COMPRESSION_LEVEL)
            else:
                statuses, rows, _ = fetch(fresh, disk, pending, None, {})
            if statuses.keys() != codes or any(value["status"] not in SUCCESS for value in statuses.values()):
                raise ValueError("Authoritative replay failed for required categories")
            report.update(statuses)
            transferred += rows
    finally:
        transfer_metrics.reset(token)
    return report, transferred


def engine_provider(root, requested, base, until, *, allow_change_aware_preview=False):
    archive = root / "archive"
    path = resolve_version(archive) if requested == "current" else version_path(archive, requested)
    marker = validate(path, physical=False)
    if marker["window"] != window_for(base, until):
        raise ValueError("Archive does not match requested calculation window")
    if not compatible_archive_config(marker["configuration"], engine.configuration(base)):
        raise ValueError("Archive input contract differs from the engine")
    provenance = {"version": path.name, "guarantee": marker["guarantee"]}
    if provenance["guarantee"] != "full_reconciliation" and not (
        allow_change_aware_preview and provenance["guarantee"] == CHANGE_AWARE
    ):
        raise ValueError("Recent-window and change-aware archives are preview-only and cannot activate an engine result")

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


def collect(root, versions, current, keep, protected=()):
    plan = root / ".pending" / "plan.json"
    pin = ((read_json(plan).get("provider") or {}).get("archive") or {}).get("version") if plan.is_file() else None
    paths = sorted((path for path in versions.iterdir() if path != current and re.fullmatch(r"[0-9a-f]{32}", path.name)
                    and (path / "archive.json").is_file()),
                   key=lambda path: path.stat().st_mtime_ns, reverse=True)
    current_guarantee = read_json(current / "archive.json")["guarantee"]
    fallback = None
    if current_guarantee == CHANGE_AWARE:
        fallback = next((path for path in paths if read_json(path / "archive.json").get("guarantee")
                         == "full_reconciliation"), None)
    for path in paths[keep - 1:]:
        if path.name != pin and path != fallback and path.name not in protected:
            shutil.rmtree(path)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("action", choices=["update", "inspect", "validate", "changes", "rollback", "gc"])
    parser.add_argument("--mode", choices=["full", "recent", "exact", "bootstrap", "change-aware"], default="full")
    parser.add_argument("--base", default="2026-11")
    parser.add_argument("--until", type=date.fromisoformat)
    parser.add_argument("--sources", nargs="+", choices=sorted(SUPPORTED), default=sorted(SUPPORTED))
    parser.add_argument("--recent-days", type=int)
    parser.add_argument("--rebaseline-metadata", action="store_true", help="Build a new verified metadata baseline via full price replay")
    parser.add_argument("--recovery-evidence", type=Path, help="Operator-approved recovery JSON for change-aware updates")
    parser.add_argument("--recovery-mode", choices=["strict", "provisional"], default="strict")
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
    parser.add_argument("--protect-version", action="append", default=[])
    parser.add_argument("--rollover-seed", type=Path)
    args = parser.parse_args()
    if args.state.resolve().is_relative_to(engine.REPO):
        parser.error("--state must be outside the checkout")
    if (args.recovery_evidence or args.recovery_mode != "strict") and args.action != "update":
        parser.error("Recovery options require update")
    if args.action == "update":
        if args.until is None:
            parser.error("update requires --until")
        result = update(args.state, args.base, args.until, set(args.sources), mode=args.mode,
                        recent_days=args.recent_days, bootstrap=args.engine_version, timeout=args.timeout,
                        batch_rows=args.batch_rows, disk_mib=args.disk_mib, scratch_mib=args.scratch_mib,
                        min_free_mib=args.min_free_mib, keep=args.keep, confirm_bootstrap_origin=args.confirm_bootstrap_origin,
                        rebaseline_metadata=args.rebaseline_metadata,
                        recovery_evidence=read_json(args.recovery_evidence) if args.recovery_evidence else None,
                        protected=set(args.protect_version), rollover_seed=args.rollover_seed,
                        recovery_mode=args.recovery_mode)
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
