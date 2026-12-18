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


def check_ready(path, timeout, attempts, delay, cycle_day, archive=None, *, mode="manifest", state=None,
                disk_mib=1792, reserve=256, recovery_mode="strict"):
    for attempt in range(attempts):
        try:
            args = ["--archive", archive] if archive else []
            if mode == "database-only":
                args += ["--mode", mode, "--state", state, "--disk-mib", disk_mib, "--min-free-mib", reserve]
                if recovery_mode == "provisional":
                    args += ["--recovery-mode", recovery_mode]
            return stage("research_readiness", *([path] if path else []), "--timeout", timeout,
                         "--cycle-day", cycle_day, *args, capture=True)
        except subprocess.CalledProcessError:
            if attempt + 1 == attempts:
                raise ValueError("Catalog readiness retries exhausted")
            sleep(delay)


def publication_inputs(root):
    if (root / "current.json").is_file():
        active = root / "versions" / version(root)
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


def weight_arguments(year):
    def table(target):
        if os.getenv("INFLATION_WEIGHT_YEAR") == str(target) and os.getenv("INFLATION_WEIGHTS_PATH"):
            path = env_path("INFLATION_WEIGHTS_PATH")
            if not path.is_file():
                raise ValueError(f"Configured weights file is missing for {target}")
            return path
        if os.getenv("INFLATION_WEIGHTS_DIR"):
            path = env_path("INFLATION_WEIGHTS_DIR") / f"{target}_weights.csv"
            if path.is_file():
                return path
        if target == 2026:
            return Path(__file__).resolve().parents[3] / "data/weights/2026_weights.csv"
        return None

    if bool(os.getenv("INFLATION_WEIGHT_YEAR")) != bool(os.getenv("INFLATION_WEIGHTS_PATH")):
        raise ValueError("Set both INFLATION_WEIGHT_YEAR and INFLATION_WEIGHTS_PATH")
    current = table(year)
    if current:
        return ["--weight-year", year, "--weights-path", current]
    if os.getenv("INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW") == "1":
        previous = table(year - 1)
        if previous:
            return ["--weight-year", year - 1, "--weights-path", previous, "--previous-year-weights"]
    raise ValueError(f"Explicit verified {year} weights are required")


def prepare_close(state, baseline, cutoff, output, root, history, timeout, reserve, archive_disk, engine_disk, recoveries):
    active = load(baseline)
    base = active["reference_period"]
    month = max(row["current"] for row in active["comparisons"])
    weights = weight_arguments(int(month[:4]))
    until, pin = pending_window(state, base, date.fromisoformat(active["observation_cutoff"]), cutoff)
    pins = protection(root, state, baseline, history)
    for day in sorted({until, cutoff}):
        common = ["--state", state, "--base", base, "--until", day, "--timeout", timeout, "--min-free-mib", reserve,
                  "--scratch-mib", os.getenv("INFLATION_ENGINE_SCRATCH_MIB", "768"), *pins]
        if pin is None or day != until:
            stage("observation_archive", "update", "--mode", "change-aware", *common, *recoveries, "--disk-mib", archive_disk)
            pin = version(state / "archive")
        stage("incremental_index", *common, "--archive-version", pin, "--allow-change-aware-preview",
              "--disk-mib", engine_disk, "--keep-versions", os.getenv("INFLATION_ENGINE_KEEP_VERSIONS", "2"))
    stage("preliminary_export", "--state", state, "--engine-version", version(state), "--output", output,
          "--closing-month", month, "--min-free-mib", reserve, *weights,
          "--scratch-mib", os.getenv("INFLATION_PUBLICATION_SCRATCH_MIB", "384"))
    return state / "archive/versions" / pin


def run(runtime, state, base):
    cycle_day = datetime.now(timezone.utc).date()
    root = env_path("INFLATION_RESEARCH_ROOT")
    if root.is_relative_to(state) or state.is_relative_to(root):
        raise ValueError("Research bundle and engine state must be separate")
    dashboard, history, bootstrap = publication_inputs(root)
    active = load(dashboard)
    floor = date.fromisoformat(active["observation_cutoff"])
    active_info = dashboard.with_name("rollover.json")
    info = load(active_info) if not bootstrap and active_info.is_file() else {}
    state = Path(info["next"]["state"]).resolve() if info else state
    base = active["reference_period"]
    if root.is_relative_to(state) or state.is_relative_to(root):
        raise ValueError("Research bundle and active engine state must be separate")
    mode = os.getenv("INFLATION_READINESS_MODE", "manifest")
    if mode not in {"manifest", "database-only"}:
        raise ValueError("Invalid INFLATION_READINESS_MODE")
    recovery_mode = os.getenv("INFLATION_RECOVERY_MODE", "strict")
    if recovery_mode not in {"strict", "provisional"} or (recovery_mode == "provisional" and mode != "database-only"):
        raise ValueError("Provisional recovery requires database-only readiness")
    manifest = env_path("INFLATION_READINESS_MANIFEST") if mode == "manifest" else None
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
    archive_disk = os.getenv("INFLATION_ARCHIVE_DISK_MIB", "1792")
    engine_disk = os.getenv("INFLATION_ENGINE_DISK_MIB", "2304")
    readiness_options = ({"mode": mode, "state": state, "disk_mib": engine_disk, "reserve": reserve}
                         if mode == "database-only" else {})
    if recovery_mode == "provisional":
        readiness_options["recovery_mode"] = recovery_mode
    ready = check_ready(manifest, timeout, attempts, delay, cycle_day, **readiness_options)
    if mode == "database-only":
        print(json.dumps({"event": "database_only_research_readiness", **ready}), file=sys.stderr, flush=True)
    available = date.fromisoformat(ready["cutoff"])
    if available < floor:
        raise ValueError(f"Verified cutoff {available} precedes last published cutoff {floor}")
    current = max(row["current"] for row in active["comparisons"])
    baseline, closing_state = dashboard, state
    if info.get("closing_pending"):
        baseline = dashboard.with_name("closing-baseline.json")
        if sha256(baseline.read_bytes()).hexdigest() != info["files"]["closing-baseline.json"]:
            raise ValueError("Pending closing baseline checksum mismatch")
        closing_state = Path(info["closing_baseline_state"]).resolve()

    plan = None
    seed = None
    target_state = state
    if str(available)[:7] != current or info.get("closing_pending"):
        plan = stage("daily_research", "month-plan", baseline, available, capture=True)
        window = plan["next_preliminary_window"]
        if window is None:
            raise ValueError("New month requires a verified adjacent rollover window")
        base = window["base"]
        if base != active["reference_period"]:
            target_state = runtime / "research-months" / base
            origin = load(baseline)
            seed = closing_state / "archive/versions" / origin["archive_version"]
    if any(root.is_relative_to(path) or path.is_relative_to(root) for path in (target_state, closing_state)):
        raise ValueError("Monthly states and publication root must be separate")
    preflight((runtime, target_state, closing_state, root), reserve + 2 * bundle)
    cutoff, pin = pending_window(target_state, base, floor, available)
    target = str(cutoff)[:7]
    weights = weight_arguments(int(target[:4]))
    closing_cutoff = date.fromisoformat(plan["closing_cutoff"]) if plan else None
    close_now = closing_cutoff is not None and cutoff >= closing_cutoff
    state = target_state
    pins = protection(root, state, dashboard, history)
    common = ["--state", state, "--base", base, "--until", cutoff, "--timeout", timeout,
              "--min-free-mib", reserve, "--scratch-mib", os.getenv("INFLATION_ENGINE_SCRATCH_MIB", "768"), *pins]
    recoveries = ["--recovery-evidence", env_path("INFLATION_RECOVERY_EVIDENCE")] if os.getenv("INFLATION_RECOVERY_EVIDENCE") else []
    if recovery_mode == "provisional":
        recoveries += ["--recovery-mode", recovery_mode]
    if pin is None:
        stage("observation_archive", "update", "--mode", "change-aware", *common, *recoveries,
              *(["--rollover-seed", seed] if seed and not (state / "archive/current.json").is_file() else []),
              "--disk-mib", archive_disk)
        pin = version(state / "archive")
    if len(pin) != 32 or any(c not in "0123456789abcdef" for c in pin):
        raise ValueError("Invalid archive checkpoint version")
    archive_path = state / "archive/versions" / pin
    archive = load(archive_path / "archive.json")
    if (archive["guarantee"] != "metadata_change_aware_preview" or archive["window"]["until"] != str(cutoff)
            or set(archive["sources"]) != SOURCES):
        raise ValueError("Committed archive does not match the expected preview guarantee and cutoff")
    if mode == "database-only" and check_ready(None, timeout, 1, 0, cycle_day, archive_path, **(readiness_options | {"state": state})) != ready:
        raise ValueError("Database readiness changed before calculation")
    stage("incremental_index", *common, "--archive-version", pin, "--allow-change-aware-preview",
          "--disk-mib", engine_disk,
          "--keep-versions", os.getenv("INFLATION_ENGINE_KEEP_VERSIONS", "2"))
    preflight((runtime, root), reserve + 2 * bundle)
    with TemporaryDirectory(prefix=".research-export-", dir=runtime) as directory:
        candidate = Path(directory) / "candidate.json"
        stage("preliminary_export", "--state", state, "--engine-version", version(state), "--output", candidate,
              "--comparison-month", target, "--min-free-mib", reserve, *weights,
              "--scratch-mib", os.getenv("INFLATION_PUBLICATION_SCRATCH_MIB", "384"))
        publication = ["publish-preliminary", *bootstrap]
        closing = None
        if close_now:
            closing = Path(directory) / "closing.json"
            closing_archive = prepare_close(closing_state, baseline, closing_cutoff, closing, root, history,
                                            timeout, reserve, archive_disk, engine_disk, recoveries)
            if mode == "database-only" and check_ready(
                    None, timeout, 1, 0, cycle_day, closing_archive,
                    **(readiness_options | {"state": closing_state})) != ready:
                raise ValueError("Database readiness changed during closing")
            publication = ["activate", *bootstrap, "--closing-export", closing, "--closing-state", closing_state]
        if os.getenv("INFLATION_DRIFT_REVIEW"):
            publication += ["--drift-review", env_path("INFLATION_DRIFT_REVIEW")]
        recovery_args = ["--recovery-mode", recovery_mode] if recovery_mode == "provisional" else []
        stage("daily_research", "validate", candidate, history, *([closing] if closing else []), *recovery_args)
        final = check_ready(manifest, timeout, 1, 0, cycle_day, archive_path,
                            **(readiness_options | {"state": state} if readiness_options else {}))
        if final != ready or (manifest and sha256(manifest.read_bytes()).hexdigest() != ready["manifest_sha256"]):
            raise ValueError("Catalog readiness changed during calculation; publication stopped")
        if mode == "database-only":
            publication += ["--database-only-readiness"]
        publication += recovery_args
        stage("preliminary_rollover", *publication, "--root", root, "--next-state", state, "--next-export", candidate,
              "--as-of", cutoff, "--min-free-mib", reserve, "--bundle-mib", bundle)


def verify_candidate(path, history_path, closing=None, *, recovery_mode="strict"):
    from . import preliminary_history as history, preliminary_export as exports
    from .preliminary_index_policy import eligible, headline_level, read_policy
    from .preliminary_inflation import previous_year_preview

    saved = history.read_history(history_path)
    methods = (("root_mean_square", "PRELIMINARY_HEADLINE_POLICY_PATH"), ("jevons", "PRELIMINARY_JEVONS_POLICY_PATH"))
    records = saved.months.copy()
    for file in (closing, path) if closing else (path,):
        artifact = exports.read_export(file)
        if artifact.provisional_ingestion_recoveries and recovery_mode != "provisional":
            raise ValueError("Provisional ingestion recovery requires explicit publication opt-in")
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
                monthly_only = (previous_year_preview(record.headline) or
                                (record.headline.research_weights is not None
                                 and record.revision.provenance.weight_version != policy.weight_sha256))
                problem = eligible(record, policy, None, monthly_only=monthly_only,
                                   allow_provisional_ingestion=bool(record.headline.provisional_ingestion_recoveries))
                if problem:
                    raise ValueError(f"{method} {month} is not eligible: {problem}")
                if not monthly_only:
                    point = headline_level(history.History(months=records), month, policy, policy_digest)
                    if point.level is None:
                        raise ValueError(f"{method} {month} is not eligible: {point.reason}")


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
    verify.add_argument("--recovery-mode", choices=["strict", "provisional"], default="strict")
    rollover = commands.add_parser("rollover-check")
    for name in ("active", "closing", "closing_state", "next_state"):
        rollover.add_argument(name, type=Path)
    rollover.add_argument("base")
    rollover.add_argument("cutoff")
    plan = commands.add_parser("month-plan")
    plan.add_argument("active", type=Path)
    plan.add_argument("cutoff", type=date.fromisoformat)
    args = parser.parse_args()
    if args.command == "run":
        run(args.runtime.resolve(), args.state.resolve(), args.base)
    elif args.command == "validate":
        verify_candidate(args.candidate, args.history, args.closing, recovery_mode=args.recovery_mode)
    elif args.command == "month-plan":
        from .preliminary_export import read_export
        from .preliminary_rollover import rollover_plan

        print(json.dumps(rollover_plan(read_export(args.active), args.cutoff)))
    else:
        verify_rollover(args.active, args.closing, args.closing_state, args.next_state, args.base, args.cutoff)


if __name__ == "__main__":
    main()
