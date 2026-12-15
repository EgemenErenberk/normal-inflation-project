"""Run the research publication stages under the wrapper's pipeline lock."""

from argparse import ArgumentParser
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import sleep

MIB = 1024**2
SOURCES = {f"{number:02d}" for number in range(1, 14)}


def load(path):
    return json.loads(path.read_bytes())


def version(root):
    value = load(root / "current.json")["version"]
    if len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError(f"Invalid committed version at {root}")
    return value


def env_path(name):
    return Path(os.environ[name]).expanduser().resolve()


def stage(module, *args, capture=False):
    print(json.dumps({"event": "research_stage", "stage": module}), file=sys.stderr, flush=True)
    result = subprocess.run([sys.executable, "-u", "-m", f"backend.app.services.{module}", *map(str, args)],
                            check=True, stdout=subprocess.PIPE if capture else None, text=True)
    return json.loads(result.stdout) if capture else None


def check_ready(path, timeout, attempts, delay, cycle_day, archive=None):
    for attempt in range(attempts):
        try:
            args = ["--archive", archive] if archive else []
            return stage("research_readiness", path, "--timeout", timeout, "--cycle-day", cycle_day, *args, capture=True)
        except subprocess.CalledProcessError:
            if attempt + 1 == attempts:
                raise ValueError("Catalog readiness retries exhausted")
            sleep(delay)


def publication_inputs(root):
    if (root / "current.json").is_file():
        active = root / "versions" / version(root)
        metadata = active / "rollover.json"
        if metadata.is_file() and load(metadata).get("closing_pending"):
            raise ValueError("Active bundle has a pending close; finish the existing reviewed rollover first")
        return active / "dashboard.json", active / "history.json", []
    export = env_path("INFLATION_ACTIVE_EXPORT")
    history = env_path("INFLATION_ACTIVE_HISTORY")
    return export, history, ["--active-export", export, "--active-history", history,
                             "--active-state", env_path("INFLATION_ACTIVE_STATE")]


def protection(root, state, dashboard, history):
    protected = set()
    dashboards = [dashboard, *(root / "versions").glob("*/dashboard.json"),
                  *(root / "versions").glob("*/closing-baseline.json")]
    histories = [history, *(root / "versions").glob("*/history.json")]
    for setting, paths in (("INFLATION_ACTIVE_EXPORT", dashboards), ("INFLATION_ACTIVE_HISTORY", histories)):
        if os.getenv(setting):
            paths.append(env_path(setting))
    for path in set(dashboards):
        row = load(path)
        protected.update((row["engine_version"], row["archive_version"]))
    for path in set(histories):
        for month in load(path)["months"].values():
            for revision in (month["revision"], *month["superseded"]):
                origin = revision["provenance"]
                protected.update((origin["engine_version"], origin["archive_version"]))
    for path in (state / "versions").glob("*/state.json"):
        archive = load(path).get("coverage", {}).get("archive") or {}
        if archive.get("version"):
            protected.add(archive["version"])
    return [arg for item in sorted(protected) for arg in ("--protect-version", item)]


def preflight(paths, minimum):
    for path in paths:
        existing = next(parent for parent in (path, *path.parents) if parent.exists())
        free = shutil.disk_usage(existing).free
        if free < minimum * MIB:
            raise OSError(f"Disk preflight: {path} has {free} free bytes, requires {minimum * MIB}")


def pending_window(state, base, floor, ready):
    plans = [load(path) for path in (state / ".pending/plan.json", state / "archive/.work/plan.json") if path.is_file()]
    windows = {(p["window"]["base"], date.fromisoformat(p["window"]["until"])) for p in plans}
    if not windows:
        return ready, None
    if len(windows) != 1:
        raise ValueError("Archive and calculation checkpoint windows differ; operator review required")
    requested_base, cutoff = windows.pop()
    if requested_base != base or not floor <= cutoff <= ready:
        raise ValueError("Pending checkpoint is outside the verified window; preserving checkpoint")
    engine_plan = state / ".pending/plan.json"
    pin = (load(engine_plan).get("provider") or {}).get("archive") if engine_plan.is_file() else None
    if engine_plan.is_file() and not pin:
        raise ValueError("Pending calculation is not archive-backed; preserving checkpoint")
    return cutoff, pin["version"] if pin else None


def run(runtime, state, base):
    cycle_day = datetime.now(timezone.utc).date()
    root = env_path("INFLATION_RESEARCH_ROOT")
    if root.is_relative_to(state) or state.is_relative_to(root):
        raise ValueError("Research bundle and engine state must be separate")
    dashboard, history, bootstrap = publication_inputs(root)
    active = load(dashboard)
    floor = date.fromisoformat(active["observation_cutoff"])
    last_month = max(row["current"] for row in active["comparisons"])
    manifest = env_path("INFLATION_READINESS_MANIFEST")
    timeout = int(os.getenv("INFLATION_STATEMENT_TIMEOUT", "30"))
    attempts = int(os.getenv("INFLATION_READINESS_ATTEMPTS", "6"))
    delay = int(os.getenv("INFLATION_READINESS_DELAY", "300"))
    reserve = int(os.getenv("INFLATION_MIN_FREE_MIB", "256"))
    bundle = int(os.getenv("INFLATION_RESEARCH_BUNDLE_MIB", "32"))
    if not (1 <= attempts <= 12 and 0 <= delay <= 600 and timeout > 0 and reserve >= 256 and bundle > 0):
        raise ValueError("Invalid readiness or disk safety configuration")
    preflight((runtime, state, root), reserve + 2 * bundle)
    if not (state / "archive/current.json").is_file():
        raise ValueError("A committed change-aware archive is required; initialize a new state only through reviewed rollover")
    ready = check_ready(manifest, timeout, attempts, delay, cycle_day)
    available = date.fromisoformat(ready["cutoff"])
    if available < floor:
        raise ValueError(f"Verified cutoff {available} precedes last published cutoff {floor}")
    cutoff, pin = pending_window(state, base, floor, available)
    target = str(cutoff)[:7]
    weights = []
    year = os.getenv("INFLATION_WEIGHT_YEAR")
    weights_path = os.getenv("INFLATION_WEIGHTS_PATH")
    if cutoff.year != 2026 or year or weights_path:
        if year != str(cutoff.year) or not weights_path or not Path(weights_path).is_file():
            raise ValueError(f"Explicit verified {cutoff.year} weights are required")
        weights = ["--weight-year", year, "--weights-path", Path(weights_path)]
    if cutoff.year != floor.year:
        raise ValueError("Annual chain transition requires independently reviewed compatible policies and links")
    publication = ["publish-preliminary", *bootstrap]
    closing = None
    if target != last_month:
        if not os.getenv("INFLATION_CLOSING_EXPORT") or not os.getenv("INFLATION_CLOSING_STATE"):
            raise ValueError(f"Rollover from {last_month} requires an operator-verified closing export and state")
        closing = env_path("INFLATION_CLOSING_EXPORT")
        closing_state = env_path("INFLATION_CLOSING_STATE")
        stage("daily_research", "rollover-check", dashboard, closing, closing_state, state, base, cutoff)
        publication = ["activate", *bootstrap, "--closing-export", closing, "--closing-state", closing_state]
        if os.getenv("INFLATION_DRIFT_REVIEW"):
            publication += ["--drift-review", env_path("INFLATION_DRIFT_REVIEW")]
    elif base != active["reference_period"]:
        raise ValueError("Daily refresh must preserve the published reference period")
    pins = protection(root, state, dashboard, history)
    if closing:
        closure = load(closing)
        for key in ("engine_version", "archive_version"):
            pins.extend(("--protect-version", closure[key]))
    common = ["--state", state, "--base", base, "--until", cutoff, "--timeout", timeout,
              "--min-free-mib", reserve, "--scratch-mib", os.getenv("INFLATION_ENGINE_SCRATCH_MIB", "768"), *pins]
    recoveries = ["--recovery-evidence", env_path("INFLATION_RECOVERY_EVIDENCE")] if os.getenv("INFLATION_RECOVERY_EVIDENCE") else []
    if pin is None:
        stage("observation_archive", "update", "--mode", "change-aware", *common, *recoveries,
              "--disk-mib", os.getenv("INFLATION_ARCHIVE_DISK_MIB", "1792"))
        pin = version(state / "archive")
    if len(pin) != 32 or any(c not in "0123456789abcdef" for c in pin):
        raise ValueError("Invalid archive checkpoint version")
    archive_path = state / "archive/versions" / pin
    archive = load(archive_path / "archive.json")
    if (archive["guarantee"] != "metadata_change_aware_preview" or archive["window"]["until"] != str(cutoff)
            or set(archive["sources"]) != SOURCES):
        raise ValueError("Committed archive does not match the expected preview guarantee and cutoff")
    stage("incremental_index", *common, "--archive-version", pin, "--allow-change-aware-preview",
          "--disk-mib", os.getenv("INFLATION_ENGINE_DISK_MIB", "2304"),
          "--keep-versions", os.getenv("INFLATION_ENGINE_KEEP_VERSIONS", "2"))
    preflight((runtime, root), reserve + 2 * bundle)
    with TemporaryDirectory(prefix=".research-export-", dir=runtime) as directory:
        candidate = Path(directory) / "candidate.json"
        stage("preliminary_export", "--state", state, "--engine-version", version(state), "--output", candidate,
              "--comparison-month", target, "--min-free-mib", reserve, *weights,
              "--scratch-mib", os.getenv("INFLATION_PUBLICATION_SCRATCH_MIB", "384"))
        stage("daily_research", "validate", candidate, history, *([closing] if closing else []))
        final = check_ready(manifest, timeout, 1, 0, cycle_day, archive_path)
        if final != ready or sha256(manifest.read_bytes()).hexdigest() != ready["manifest_sha256"]:
            raise ValueError("Catalog readiness changed during calculation; publication stopped")
        stage("preliminary_rollover", *publication, "--root", root, "--next-state", state, "--next-export", candidate,
              "--as-of", cutoff, "--min-free-mib", reserve, "--bundle-mib", bundle)


def verify_candidate(path, history_path, closing=None):
    from . import preliminary_history as history, preliminary_export as exports
    from .preliminary_index_policy import eligible, headline_level, read_policy

    saved = history.read_history(history_path)
    methods = (("root_mean_square", "PRELIMINARY_HEADLINE_POLICY_PATH"), ("jevons", "PRELIMINARY_JEVONS_POLICY_PATH"))
    records = saved.months.copy()
    for file in (closing, path) if closing else (path,):
        artifact = exports.read_export(file)
        digest = sha256(file.read_bytes()).hexdigest()
        for record in history.imported_records(artifact, export_sha256=digest):
            month = record.headline.current
            prior = records.get(month)
            if prior and prior.revision.digest == record.revision.digest:
                record = prior
            if prior and prior.revision.digest != record.revision.digest:
                if prior.revision.headline_closed is not False:
                    raise ValueError(f"Closed or unclassified month {month} requires review")
                record.superseded = [*prior.superseded, prior.revision]
            records[month] = record
            for method, setting in methods:
                policy, policy_digest = read_policy(env_path(setting))
                if policy.method != method or policy.base_period != "2026-10":
                    raise ValueError(f"Invalid approved {method} policy")
                problem = eligible(record, policy, None)
                point = headline_level(history.History(months=records), month, policy, policy_digest)
                if problem or point.level is None:
                    raise ValueError(f"{method} {month} is not eligible: {problem or point.reason}")


def verify_rollover(active, closing, closing_state, next_state, base, cutoff):
    from .preliminary_export import read_export
    from .preliminary_rollover import prepared, rollover_plan

    plan = rollover_plan(read_export(active), date.fromisoformat(cutoff))
    if not plan["ready_on_calendar"] or not plan["next_window"] or plan["next_window"]["base"] != base:
        raise ValueError("Rollover requires the verified closing window and the next reference state")
    closed, _ = prepared(closing, closing_state)
    if (closing_state.resolve() == next_state.resolve() or len(closed.comparisons) != 1
            or closed.comparisons[0].current != plan["closing_month"] or not closed.comparisons[0].engine_month_complete
            or closed.comparisons[0].status != "provisional" or closed.comparisons[0].source_failures
            or str(closed.observation_cutoff) != plan["closing_cutoff"]):
        raise ValueError("Closing artifact is not the verified monthly close")


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    daily = commands.add_parser("run")
    daily.add_argument("runtime", type=Path)
    daily.add_argument("state", type=Path)
    daily.add_argument("base")
    verify = commands.add_parser("validate")
    verify.add_argument("candidate", type=Path)
    verify.add_argument("history", type=Path)
    verify.add_argument("closing", type=Path, nargs="?")
    rollover = commands.add_parser("rollover-check")
    for name in ("active", "closing", "closing_state", "next_state"):
        rollover.add_argument(name, type=Path)
    rollover.add_argument("base")
    rollover.add_argument("cutoff")
    args = parser.parse_args()
    if args.command == "run":
        run(args.runtime.resolve(), args.state.resolve(), args.base)
    elif args.command == "validate":
        verify_candidate(args.candidate, args.history, args.closing)
    else:
        verify_rollover(args.active, args.closing, args.closing_state, args.next_state, args.base, args.cutoff)


if __name__ == "__main__":
    main()
