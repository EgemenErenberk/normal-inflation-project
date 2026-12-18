"""Plan and activate a monthly preview from committed, separately prepared candidates."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

import pandas as pd
from pydantic import BaseModel

from ..engine.product_index import Settings
from ..engine.publication_metadata import read_json, resolve_version, version_path
from . import ingestion_metadata as metadata, preliminary_export as exports, preliminary_history as history
from .incremental_index import checkpoint, durable_tree, exclusive, sync_dir
from .index_checkpoints import MIB, usage
from .observation_archive import CHANGE_AWARE, window_for
from .research_readiness import DATABASE_PREVIEW
from .preliminary_inflation import previous_year_preview

logger = logging.getLogger(__name__)


def rollover_plan(active: exports.DashboardExport, as_of: date):
    current = max(row.current for row in active.comparisons)
    closing_month = pd.Period(current, freq="M")
    following = closing_month + 1
    month_end = closing_month.end_time.date()
    close_at = month_end + timedelta(days=Settings().complete_after_days)
    if as_of < active.observation_cutoff:
        raise ValueError("Cutoff precedes the active export")
    if as_of > following.end_time.date():
        raise ValueError("Monthly rollover cannot skip a month")
    return {
        "closing_month": current,
        "closing_cutoff": str(close_at),
        "closing_window": window_for(active.reference_period, close_at),
        "ready_on_calendar": as_of >= close_at,
        "next_window": window_for(str(following), as_of) if as_of >= close_at else None,
        "next_preliminary_window": window_for(str(following), as_of) if as_of >= following.start_time.date() else None,
        "overlap_from": str(closing_month.start_time.date()),
        "overlap_until": str(month_end),
        "closing_weight_year": closing_month.year,
        "next_weight_year": following.year,
    }


def activation_paths(root, export_path=None, history_path=None):
    if root:
        selected = resolve_version(Path(root))
        return selected / "dashboard.json", selected / "history.json"
    return export_path, history_path


def prepared(source, root, *, legacy=False):
    artifact = exports.read_export(source)
    if artifact is None:
        raise FileNotFoundError(source)
    engine, state, provenance = exports.committed_pair(root, artifact.engine_version)
    window = state["window"]
    if (artifact.archive_version != provenance["version"] or artifact.archive_guarantee != provenance["guarantee"]
            or artifact.reference_period != window["base"]
            or artifact.observation_start.isoformat() != window["from"]
            or artifact.observation_cutoff.isoformat() != window["until"]
            or artifact.calculated_at.isoformat() != state["calculated_at"]
            or (not legacy or artifact.methodology_version is not None)
            and artifact.methodology_version != state["configuration"]["methodology"]
            or state["configuration"]["settings"]["complete_after_days"] != Settings().complete_after_days):
        raise ValueError("Candidate export does not match the committed engine")
    if (not legacy and (not artifact.weight_version or not re.fullmatch(r"[0-9a-f]{64}", artifact.weight_version)
                        or any(int(row.current[:4]) - int(previous_year_preview(row)) != artifact.weight_year
                               for row in artifact.comparisons))):
        raise ValueError("Candidate lacks explicit applicable annual weight provenance")
    if artifact.provisional_ingestion_recoveries != provenance.get("provisional_ingestion_recoveries"):
        raise ValueError("Candidate provisional ingestion provenance differs from the committed archive")
    archive = version_path(root / "archive", artifact.archive_version)
    return artifact, archive


def drift(old, new, first, last):
    prior = read_json(old / "archive.json")
    current = read_json(new / "archive.json")
    older, newer = prior["partitions"], current["partitions"]
    overlap = [key for key in sorted(older.keys() | newer.keys())
               if first <= key.split("/")[1] <= last and older.get(key) != newer.get(key)]
    if not any(first <= key.split("/")[1] <= last for key in older.keys() & newer.keys()):
        raise ValueError("Candidate lacks common archived overlap")
    flags = set()
    dates = set()
    if not all(marker["guarantee"] == CHANGE_AWARE and marker["ingestion_metadata"]["format"] == metadata.FORMAT
               for marker in (prior, current)):
        flags.add("metadata_comparison_unavailable")
    else:
        with closing(metadata.connect_readonly(new / "ingestion.sqlite")) as db:
            metadata.attach(db, old / "ingestion.sqlite")
            for side in ("main", "prior"):
                if next(iter(metadata.differences(db, "products", side)), None) is not None:
                    flags.add("product_changes_have_no_historical_date")
                for table, column in (("files", 3), ("runs", 4)):
                    for change in metadata.differences(db, table, side):
                        raw_day = metadata.value(change[column])
                        try:
                            day = date.fromisoformat(raw_day) if raw_day else None
                        except ValueError:
                            day = None
                        if day is None:
                            flags.add(f"undated_{table}_changes")
                        elif day.isoformat() < first:
                            dates.add(day.isoformat()[:7])
    # Keep the report bounded by month rather than retaining every historical row.
    observation = {"overlap_changed_partitions": len(overlap),
                   "affected_overlap_days": sorted({key.split("/")[1] for key in overlap}),
                   "outside_window_metadata_months": sorted(dates),
                   "uncertain_metadata": sorted(flags)}
    return observation


class DriftReview(BaseModel):
    active_archive: str
    closing_archive: str
    next_archive: str
    drift_sha256: str
    reviewer: exports.Identifier
    disposition: exports.Identifier


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def review_drift(report, active_archive, closing_archive, next_archive, review_path):
    if not any(any(comparison.values()) for comparison in report.values()):
        return None
    if review_path is None:
        raise ValueError(f"Historical revisions require explicit review: {report}; drift_sha256={digest(report)}")
    review = DriftReview.model_validate_json(review_path.read_bytes())
    if (review.active_archive != active_archive or review.closing_archive != closing_archive
            or review.next_archive != next_archive
            or review.drift_sha256 != digest(report)):
        raise ValueError("Historical review does not match the exact candidate pair and drift")
    return review.model_dump()


def retention_report(roots, protected=()):
    protected = set(protected)
    seen = set()
    reports = []
    for root in roots:
        pending = root / ".pending" / "plan.json"
        archive_root = root / "archive"
        archive_plan = archive_root / ".work" / "plan.json"
        pinned = set(protected)
        if pending.is_file():
            provider = read_json(pending).get("provider") or {}
            pinned.add((provider.get("archive") or {}).get("version"))
        if archive_plan.is_file():
            pinned.add(read_json(archive_plan).get("previous"))
        engine_paths = sorted((root / "versions").glob("*/state.json"))
        for item in engine_paths:
            pinned.add(((read_json(item)["coverage"]).get("archive") or {}).get("version"))
        inventories = {}
        for label, namespace, manifest in (("engine", root, "state.json"), ("archive", archive_root, "archive.json")):
            paths = sorted((namespace / "versions").glob(f"*/{manifest}"),
                           key=lambda path: path.parent.stat().st_mtime_ns, reverse=True)
            keep = {path.parent.name for path in paths[:2]} | pinned
            if (namespace / "current.json").is_file():
                keep.add(resolve_version(namespace).name)
            if label == "archive":
                full = next((path.parent.name for path in paths
                             if read_json(path)["guarantee"] == "full_reconciliation"), None)
                keep.add(full)
            inventories[label] = {
                "protected": [path.parent.name for path in paths if path.parent.name in keep],
                "unreferenced_candidates": [path.parent.name for path in paths if path.parent.name not in keep],
            }
        reports.append({"state": str(root), "allocated_unique_bytes": usage((root,), seen=seen)[root.name],
                        "filesystem_free_bytes": shutil.disk_usage(root).free, "versions": inventories})
    return reports


def commit_bundle(root, stage, bundle, result, limit, floor):
    versions = root / "versions"
    versions.mkdir(exist_ok=True)
    if versions.resolve().parent != root:
        raise ValueError("Rollover version directory must stay inside the activation root")
    version = uuid4().hex
    result["files"] = {path.name: sha256(path.read_bytes()).hexdigest()
                       for path in bundle.glob("*.json")}
    checkpoint(bundle / "rollover.json", result)
    result["bundle_allocated_bytes"] = usage((bundle,))[bundle.name]
    if result["bundle_allocated_bytes"] > limit or shutil.disk_usage(root).free < floor:
        raise OSError("Rollover bundle exceeded its budget")
    checkpoint(bundle / "rollover.json", result)
    durable_tree(bundle)
    bundle.rename(versions / version)
    sync_dir(versions)
    pointer = stage / "current.json"
    checkpoint(pointer, {"version": version})
    try:
        os.replace(pointer, root / "current.json")
    except OSError:
        shutil.rmtree(versions / version, ignore_errors=True)
        raise
    try:
        sync_dir(root)
    except OSError:
        logger.warning("Rollover is active but directory sync failed", exc_info=True)
        result["durability_warning"] = True
    return dict(result, version=version, reused=False)


def recovery_metadata(database_only, recovery_mode, **artifacts):
    recoveries = {name: [entry.model_dump(mode="json") for entry in artifact.provisional_ingestion_recoveries]
                  for name, artifact in artifacts.items() if artifact.provisional_ingestion_recoveries}
    if recoveries and (not database_only or recovery_mode != "provisional"):
        raise ValueError("Provisional ingestion recovery requires database-only research publication and explicit opt-in")
    return {"provisional_ingestion_recoveries": recoveries} if recoveries else {}


def pending_baseline(version, record):
    path = version / "closing-baseline.json"
    if sha256(path.read_bytes()).hexdigest() != record["files"].get(path.name):
        raise ValueError("Pending closing baseline checksum mismatch")
    return path, Path(record["closing_baseline_state"])


def activate(root, *, active_export, active_history, closing_export, closing_state, next_export, next_state, active_state=None,
             as_of, drift_review=None, closing_index_review=None, next_index_review=None,
             min_free_mib=256, bundle_mib=32, database_only_readiness=False, recovery_mode="strict"):
    source_roots = [closing_state.resolve(), next_state.resolve()]
    root = root.resolve()
    if (source_roots[0] == source_roots[1] or any(root.is_relative_to(path) or path.is_relative_to(root)
                                                   for path in source_roots)
            or min_free_mib < 0 or bundle_mib < 1 or (root / "archive").exists()
            or (root / ".pending").exists()):
        raise ValueError("Rollover requires separate input state roots and a separate activation directory")
    inputs = [closing_export, next_export, drift_review, closing_index_review, next_index_review]
    limit = bundle_mib * MIB
    if sum(path.stat().st_size for path in inputs if path) > limit:
        raise OSError("Rollover inputs exceed the JSON staging budget")
    input_hashes = {path: sha256(path.read_bytes()).hexdigest() for path in inputs if path}
    readiness = {"readiness": DATABASE_PREVIEW} if database_only_readiness else {}
    request = digest([str(as_of), *map(str, source_roots), *(input_hashes.get(path) for path in inputs),
                      *([readiness] if readiness else []), *(["provisional"] if recovery_mode == "provisional" else [])])
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        previous = resolve_version(root) if (root / "current.json").is_file() else None
        pending = False
        if previous:
            record = read_json(previous / "rollover.json")
            if record["request"] == request and (not record.get("provisional_ingestion_recoveries")
                                                 or recovery_mode == "provisional"):
                return dict(record, version=previous.name, reused=True)
            active_export, active_history = previous / "dashboard.json", previous / "history.json"
            active_state = Path(record["next"]["state"])
            pending = bool(record.get("closing_pending"))
            if pending:
                active_export, active_state = pending_baseline(previous, record)
        active = exports.read_export(active_export)
        if active is None:
            raise ValueError("An existing validated dashboard is required")
        plan = rollover_plan(active, as_of)
        if not plan["next_window"]:
            raise ValueError("The closing window has not reached the engine waiting period")
        closed, closed_archive = prepared(closing_export, source_roots[0])
        next_, next_archive = prepared(next_export, source_roots[1])
        active, active_archive = prepared(active_export, active_state or source_roots[0], legacy=True)
        if closed.methodology_version != next_.methodology_version:
            raise ValueError("Rollover cannot change the engine methodology")
        closing_rows, next_rows = closed.comparisons, next_.comparisons
        if (len(closing_rows) != 1 or closing_rows[0].current != plan["closing_month"]
                or closing_rows[0].status != "provisional" or closing_rows[0].monthly_pct is None
                or not closing_rows[0].engine_month_complete
                or closed.observation_cutoff.isoformat() != plan["closing_cutoff"]
                or closed.reference_period != plan["closing_window"]["base"]
                or closed.observation_start.isoformat() != plan["closing_window"]["from"]):
            raise ValueError("Closing export does not contain a completed usable comparison for the planned window")
        active_row = next(row for row in active.comparisons if row.current == plan["closing_month"])
        if active.weight_version and closed.weight_version != active.weight_version and not (
                previous_year_preview(active_row) and not previous_year_preview(closing_rows[0])):
            raise ValueError("Closing weights differ from the published monthly weights")
        window = plan["next_window"]
        if (next_.reference_period != window["base"] or next_.observation_start.isoformat() != window["from"]
                or next_.observation_cutoff != as_of or len(next_rows) != 1 or next_rows[0].current != window["base"]
                or next_rows[0].previous != plan["closing_month"] or next_rows[0].monthly_pct is None
                or next_rows[0].observed_through is None
                or (as_of < pd.Period(window["base"], freq="M").end_time.date()
                    and next_rows[0].status != "partial_window")):
            raise ValueError("Candidate is missing an eligible adjacent comparison for the next window")
        report = transition_drift(plan, active_archive, closed_archive, next_archive)
        accepted_review = review_drift(report, active.archive_version, closed.archive_version,
                                       next_.archive_version, drift_review)
        floor = min_free_mib * MIB
        source_size = sum(path.stat().st_size for path in (active_export, active_history, closing_export, next_export) if path)
        if source_size > limit or shutil.disk_usage(root).free < floor + 2 * limit:
            raise OSError("Insufficient space for bounded rollover JSON staging")
        if active_history:
            current_history = history.read_history(active_history)
            if ({row.current for row in active.comparisons} - current_history.months.keys()
                    or any(month > (window["base"] if pending else plan["closing_month"])
                           for month in current_history.months)):
                raise ValueError("Accepted history does not cover the current dashboard or is ahead of the rollover")
        result = {**readiness, **recovery_metadata(database_only_readiness, recovery_mode, closing=closed, next=next_),
                  "format": 1, "request": request, "previous": previous.name if previous else None,
                  "plan": plan, "drift": report, "drift_review": accepted_review,
                  "closing": {"engine": closed.engine_version, "archive": closed.archive_version},
                  "next": {"engine": next_.engine_version, "archive": next_.archive_version,
                           "state": str(source_roots[1])}}
        with TemporaryDirectory(prefix=".rollover-", dir=root, ignore_cleanup_errors=True) as temp:
            stage = Path(temp)
            bundle = stage / "generation"
            bundle.mkdir()
            target = bundle / "history.json"
            if active_history:
                shutil.copyfile(active_history, target)
                # Reject invalid copied history before staging imports.
                history.read_history(target)
            else:
                history.import_export(active_export, target, initialize=True)
            history.import_export(closing_export, target, review_path=closing_index_review)
            history.import_export(next_export, target, review_path=next_index_review)
            merged = history.read_history(target)
            for candidate in (closed, next_):
                for month, points in candidate.validated_indices.items():
                    if any(point.chain_evidence and not history.verified_chain(merged.months, month, series)
                           for series, point in points.items()):
                        raise ValueError(f"Prepared candidate includes an invalid reviewed chain at {month}")
            dashboard = bundle / "dashboard.json"
            shutil.copyfile(next_export, dashboard)
            if (sha256(dashboard.read_bytes()).hexdigest() != input_hashes[next_export]
                    or any(sha256(path.read_bytes()).hexdigest() != expected for path, expected in input_hashes.items())):
                raise ValueError("Prepared input changed during rollover")
            return commit_bundle(root, stage, bundle, result, limit, floor)


def publish_preliminary(root, *, active_export, active_history, active_state, next_export, next_state,
                        as_of, drift_review=None, min_free_mib=256, bundle_mib=32, database_only_readiness=False,
                        recovery_mode="strict"):
    """Refresh the current panel or advance its open month while closure is pending."""
    root, next_state = root.resolve(), next_state.resolve()
    if (root.is_relative_to(next_state) or next_state.is_relative_to(root)
            or (root / "archive").exists() or (root / ".pending").exists()
            or min_free_mib < 0 or bundle_mib < 1):
        raise ValueError("Preview activation requires a separate output root and valid limits")
    limit, floor = bundle_mib * MIB, min_free_mib * MIB
    if next_export.stat().st_size > limit:
        raise OSError("Preview candidate exceeds its budget")
    candidate_sha = sha256(next_export.read_bytes()).hexdigest()
    readiness = {"readiness": DATABASE_PREVIEW} if database_only_readiness else {}
    request = digest(["preliminary", str(as_of), str(next_state), candidate_sha,
                      sha256(drift_review.read_bytes()).hexdigest() if drift_review else None,
                      *([readiness] if readiness else []), *(["provisional"] if recovery_mode == "provisional" else [])])
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root):
        previous = resolve_version(root) if (root / "current.json").is_file() else None
        baseline, baseline_state = None, None
        if previous:
            old = read_json(previous / "rollover.json")
            if old["request"] == request and (not old.get("provisional_ingestion_recoveries")
                                              or recovery_mode == "provisional"):
                return dict(old, version=previous.name, reused=True)
            active_export, active_history = previous / "dashboard.json", previous / "history.json"
            active_state = Path(old["next"]["state"])
            if old.get("closing_pending"):
                baseline, baseline_state = pending_baseline(previous, old)
        if not active_export or not active_state:
            raise ValueError("Preview activation requires the active export and its engine state")
        active, active_archive = prepared(active_export, active_state, legacy=True)
        candidate, candidate_archive = prepared(next_export, next_state)
        recovery = recovery_metadata(database_only_readiness, recovery_mode, next=candidate)
        if (previous and old.get("readiness") == readiness.get("readiness") and candidate.observation_cutoff == as_of
                and active == candidate.model_copy(update={"exported_at": active.exported_at})):
            return dict(old, version=previous.name, reused=True)
        current = pd.Period(max(row.current for row in active.comparisons), freq="M")
        if len(candidate.comparisons) != 1:
            raise ValueError("Preview activation requires one candidate comparison")
        row = candidate.comparisons[0]
        target = pd.Period(row.current, freq="M")
        active_row = next(item for item in active.comparisons if item.current == str(current))
        weight_promotion = (previous_year_preview(active_row) and not previous_year_preview(row)
                            and candidate.weight_year == target.year)
        if (target not in {current, current + 1} or (baseline and target != current)
                or candidate.observation_cutoff != as_of or as_of < active.observation_cutoff
                or (row.monthly_pct is None) or row.observed_through is None or row.source_failures
                or candidate.validated_indices):
            raise ValueError("Invalid refresh or next preliminary comparison")
        if ((active.methodology_version and active.methodology_version != candidate.methodology_version)
                or (target.year == current.year and active.weight_version
                    and active.weight_version != candidate.weight_version and not weight_promotion)):
            raise ValueError("Preview method or same-year weights changed; explicit review is required")
        if target == current + 1:
            plan = rollover_plan(active, as_of)
            window = plan["next_preliminary_window"]
            if (not window or candidate.reference_period != row.current
                    or candidate.observation_start.isoformat() != window["from"] or row.status != "partial_window"):
                raise ValueError("New preliminary result must use its own adjacent window and remain partial")
            baseline, baseline_state = active_export, active_state
            first, last = current.start_time.date(), min(current.end_time.date(), active.observation_cutoff)
        else:
            if (candidate.reference_period != active.reference_period
                    or candidate.observation_start != active.observation_start
                    or candidate.weight_year != int(row.current[:4]) - int(previous_year_preview(row))):
                raise ValueError("Refresh must preserve the active reference and applicable weight year")
            # At most the existing completion wait may spill past the target.
            if as_of > target.end_time.date() + timedelta(days=Settings().complete_after_days):
                raise ValueError("Refresh exceeds the closing wait window")
            first, last = active.observation_start, (current - 1).end_time.date()
        report = {"retained_history": drift(active_archive, candidate_archive, str(first), str(last))}
        review = review_drift(report, active.archive_version, active.archive_version,
                              candidate.archive_version, drift_review)
        paths = (active_export, active_history, next_export, baseline)
        if (sum(path.stat().st_size for path in paths if path) > limit
                or shutil.disk_usage(root).free < floor + 2 * limit):
            raise OSError("Insufficient headroom for preview bundle")
        info = {**readiness, **recovery,
                "format": 1, "request": request, "previous": previous.name if previous else None,
                "closing_pending": baseline is not None, "drift": report, "drift_review": review,
                "next": {"engine": candidate.engine_version, "archive": candidate.archive_version, "state": str(next_state)}}
        with TemporaryDirectory(prefix=".rollover-", dir=root, ignore_cleanup_errors=True) as temp:
            stage = Path(temp)
            bundle = stage / "generation"
            bundle.mkdir()
            target_history = bundle / "history.json"
            if active_history:
                shutil.copyfile(active_history, target_history)
                archived = history.read_history(target_history)
                if {item.current for item in active.comparisons} - archived.months.keys():
                    raise ValueError("Accepted history is missing active comparisons")
            else:
                history.import_export(active_export, target_history, initialize=True)
            dashboard = bundle / "dashboard.json"
            shutil.copyfile(next_export, dashboard)
            if sha256(dashboard.read_bytes()).hexdigest() != candidate_sha:
                raise ValueError("Preview candidate changed while staging")
            history.import_export(dashboard, target_history)
            if baseline:
                shutil.copyfile(baseline, bundle / "closing-baseline.json")
                info["closing_baseline_state"] = str(baseline_state.resolve())
            return commit_bundle(root, stage, bundle, info, limit, floor)


def transition_drift(plan, active_archive, closed_archive, next_archive):
    prior_end = (date.fromisoformat(plan["overlap_from"]) - timedelta(days=1)).isoformat()
    return {
        "previous_months_to_closing": drift(active_archive, closed_archive,
                                            plan["closing_window"]["from"], prior_end),
        "closing_to_next": drift(closed_archive, next_archive, plan["overlap_from"], plan["overlap_until"]),
    }


def rollback(root, version):
    with exclusive(root):
        current = resolve_version(root)
        target = version_path(root, version)
        record = read_json(target / "rollover.json")
        if record["format"] != 1 or exports.read_export(target / "dashboard.json") is None:
            raise ValueError("Invalid rollback generation")
        if any(sha256((target / name).read_bytes()).hexdigest() != record["files"].get(name)
               for name in ("dashboard.json", "history.json")):
            raise ValueError("Invalid rollback artifact checksum")
        if record.get("closing_pending"):
            pending_baseline(target, record)
        history.read_history(target / "history.json")
        if current != target:
            checkpoint(root / "current.json", {"version": version})
        return {"version": version, "previous": current.name}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "activate", "publish-preliminary", "rollback"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--version")
    for name in ("active-export", "active-history", "active-state", "closing-export", "closing-state",
                 "next-export", "next-state", "drift-review", "closing-index-review", "next-index-review"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--bundle-mib", type=int, default=32)
    parser.add_argument("--database-only-readiness", action="store_true")
    parser.add_argument("--recovery-mode", choices=["strict", "provisional"], default="strict")
    args = parser.parse_args()
    if args.action == "rollback":
        if not args.version:
            parser.error("Rollback requires --version")
        print(json.dumps(rollback(args.root, args.version)))
        return
    if not args.as_of:
        parser.error("Plan or activation requires --as-of")
    if args.action == "plan":
        active_path, history_path = activation_paths(
            args.root if (args.root / "current.json").is_file() else None, args.active_export, args.active_history)
        active_state = args.active_state or args.closing_state
        if (args.root / "current.json").is_file():
            selected = resolve_version(args.root)
            activation = read_json(selected / "rollover.json")
            active_state = Path(activation["next"]["state"])
            if activation.get("closing_pending"):
                active_path, active_state = pending_baseline(selected, activation)
        active = exports.read_export(active_path)
        if active is None:
            parser.error("Plan requires an existing validated export")
        accepted = history.read_history(history_path)
        protected = {version for record in (accepted.months.values() if accepted else ())
                     for revision in [record.revision, *record.superseded]
                     for version in (revision.provenance.engine_version, revision.provenance.archive_version)}
        protected.update((active.engine_version, active.archive_version))
        report = rollover_plan(active, args.as_of)
        report["retention"] = retention_report([path for path in (args.closing_state, args.next_state) if path],
                                                protected)
        if all((args.closing_state, args.closing_export, args.next_state, args.next_export)):
            _, closed = prepared(args.closing_export, args.closing_state)
            _, next_ = prepared(args.next_export, args.next_state)
            _, original = prepared(active_path, active_state, legacy=True)
            report["drift"] = transition_drift(report, original, closed, next_)
            report["drift_sha256"] = digest(report["drift"])
    elif args.action == "publish-preliminary":
        if not args.next_state or not args.next_export:
            parser.error("Preview publication requires the prepared candidate export and state")
        report = publish_preliminary(
            args.root, active_export=args.active_export, active_history=args.active_history,
            active_state=args.active_state, next_export=args.next_export, next_state=args.next_state,
            as_of=args.as_of, drift_review=args.drift_review, min_free_mib=args.min_free_mib, bundle_mib=args.bundle_mib,
            database_only_readiness=args.database_only_readiness, recovery_mode=args.recovery_mode)
    else:
        if not all((args.closing_state, args.closing_export, args.next_state, args.next_export)):
            parser.error("Activation requires both prepared exports and state roots")
        kwargs = vars(args).copy()
        del kwargs["action"], kwargs["version"]
        report = activate(**kwargs)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
