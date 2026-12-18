from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess

import pytest

from backend.app.services import daily_research as daily, research_readiness as readiness

NOW = datetime(2026, 12, 15, 7, tzinfo=timezone.utc)
DAY = date(2026, 12, 14)
ENGINE, ARCHIVE = "a" * 32, "b" * 32


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def manifest():
    return {"format": 1, "cycle": "2026-12-15T06:30:00Z", "published_at": "2026-12-15T06:50:00Z",
            "schemas": {schema: {"run_id": 31, "catalog_complete": True, "complete_through": str(DAY),
                                 "latest_file_date": str(DAY), "latest_date_file_count": 10}
                        for schema in readiness.SCHEMAS}}


def inspect(schema, cycle, last):
    # Zero files from today's run can coexist with the unchanged prior catalog.
    morning = cycle + timedelta(hours=7)
    return [{"id": identifier, "status": "success", "started_at": start,
             "finished_at": start + timedelta(minutes=15), "files_loaded": 0}
            for identifier, start in ((30, cycle), (31, morning))], DAY, 10


def test_success_with_zero_new_files_and_complete_catalog():
    assert readiness.check(manifest(), NOW, inspect) == DAY


def test_database_only_cutoff_and_no_catalog_guarantee():
    def catalog(schema, night, last):
        runs, day, count = inspect(schema, night, last)
        return runs, day - timedelta(days=schema == "s88"), count

    result = readiness.check_database(NOW, catalog)
    assert result["cutoff"] == "2026-12-13"
    assert not result["catalog_completion_verified"] and not result["full_coverage_verified"]
    assert "manifest_sha256" not in result and "catalog_complete" not in result


def test_database_only_provisional_recovery_keeps_cycle_and_drift_guards():
    def catalog(schema, night, last):
        runs, day, count = inspect(schema, night, last)
        if schema == "s201":
            before = night - timedelta(hours=2)
            runs.insert(0, dict(runs[0], id=28, status="failed", started_at=before,
                                 finished_at=before + timedelta(minutes=30)))
        return runs, day, count

    with pytest.raises(ValueError, match="s201"):
        readiness.check_database(NOW, catalog)
    result = readiness.check_database(NOW, catalog, recovery_mode="provisional")
    assert result["cutoff"] == str(DAY) and not result["catalog_completion_verified"]

    def changed(schema, night, last):
        runs, day, count = catalog(schema, night, last)
        runs[-1]["git_commit"] = "new identity"
        return runs, day, count

    assert readiness.check_database(NOW, changed, recovery_mode="provisional") != result


@pytest.mark.parametrize("defect", [None, "missing_night", "unfinished_night", "missing_recovery", "changed"])
def test_december_18_production_night_failures(defect):
    now = datetime(2026, 12, 18, 8, tzinfo=timezone.utc)

    def catalog(schema, night, last):
        runs, _, count = inspect(schema, night, last)
        if schema in {"s88", "public"}:
            failed, recovered = (40, 41) if schema == "s88" else (43, 44)
            runs[0].update(id=failed, status="failed")
            runs[1].update(id=recovered)
            assert runs[0]["started_at"].isoformat() == "2026-12-17T23:30:00+00:00"
            assert runs[1]["started_at"].isoformat() == "2026-12-18T06:30:00+00:00"
            if defect == "missing_night":
                runs.pop(0)
            elif defect == "unfinished_night":
                runs[0]["finished_at"] = None
            elif defect == "missing_recovery":
                runs.pop()
            elif defect == "changed":
                runs[1]["git_commit"] = "changed"
        return runs, date(2026, 12, 17), count

    with pytest.raises(ValueError):
        readiness.check_database(now, catalog)
    if defect not in {None, "changed"}:
        with pytest.raises(ValueError):
            readiness.check_database(now, catalog, recovery_mode="provisional")
    else:
        result = readiness.check_database(now, catalog, recovery_mode="provisional")
        assert result["cutoff"] == "2026-12-17"
        if defect == "changed":
            defect = None
            assert readiness.check_database(now, catalog, recovery_mode="provisional") != result


@pytest.mark.parametrize("status", ["failed", "running", "missing"])
def test_database_only_requires_both_completed_cycles(status):
    def catalog(schema, night, last):
        runs, day, count = inspect(schema, night, last)
        if schema == "s201":
            if status == "missing":
                runs.pop(0)
            else:
                runs[0]["status"] = status
        return runs, day, count

    with pytest.raises(ValueError, match="s201"):
        readiness.check_database(NOW, catalog)


def test_missing_night_and_midnight_recheck():
    def missing(schema, night, last):
        runs, day, count = inspect(schema, night, last)
        return runs[1:], day, count

    with pytest.raises(ValueError, match="23:30"):
        readiness.check(manifest(), NOW, missing)
    after_midnight = NOW.replace(day=16, hour=0)
    with pytest.raises(ValueError, match="premature"):
        readiness.check(manifest(), after_midnight, inspect)
    assert readiness.check(manifest(), after_midnight, inspect, NOW.date()) == DAY

    def newer(schema, night, last):
        runs, day, count = inspect(schema, night, last)
        runs.append(dict(runs[-1], id=32, started_at=after_midnight - timedelta(minutes=30),
                         finished_at=after_midnight))
        return runs, day, count

    with pytest.raises(ValueError, match="unattested"):
        readiness.check(manifest(), after_midnight, newer, NOW.date())


@pytest.mark.parametrize("status", ["failed", "running"])
def test_later_success_cannot_hide_failed_or_running_ingestion(status):
    def unsafe(schema, cycle, last):
        runs, day, count = inspect(schema, cycle, last)
        if schema == "s201":
            runs.insert(0, dict(runs[0], id=28, status=status, finished_at=None if status == "running" else NOW))
        return runs, day, count

    with pytest.raises(ValueError, match="s201"):
        readiness.check(manifest(), NOW, unsafe)


def test_catalog_missing_or_max_date_is_not_proof():
    missing = manifest()
    missing["schemas"]["s88"]["catalog_complete"] = False
    with pytest.raises(ValueError, match="s88"):
        readiness.check(missing, NOW, inspect)
    complete = manifest()
    complete["schemas"]["s88"]["complete_through"] = "2026-12-12"
    assert readiness.check(complete, NOW, inspect) == date(2026, 12, 12)


def test_unverified_run_28_needs_committed_recovery(tmp_path):
    marker = tmp_path / "archive.json"
    write(marker, {})
    row = ("128", "1start", "1finish", "0", "1failed", "0")
    successor = ("129", "1later", "1done", "0", "1success", "0")
    with sqlite3.connect(tmp_path / "ingestion.sqlite") as snapshot:
        snapshot.execute("CREATE TABLE runs(schema,id,started_at,finished_at,data_date,status,git_commit)")
        snapshot.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", ("s201", *row))
        snapshot.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", ("s201", *successor))

    class Query(str):
        def execution_options(self, **kwargs):
            return self

    class ReadOnlyCatalog:
        def execute(self, query):
            return [row] if "s201." in query else []

    with pytest.raises(ValueError, match="s201, run 28"):
        readiness.verify_failed_runs(ReadOnlyCatalog(), tmp_path, Query)
    write(marker, {"ingestion_recoveries": [{"proof": {"schema": "s201", "failed": [{"id": "28"}]}}]})
    readiness.verify_failed_runs(ReadOnlyCatalog(), tmp_path, Query)
    write(marker, {"provisional_ingestion_recoveries": [
        {"schema": "s201", "rows": [["s201", *row], ["s201", *successor]]},
    ]})
    readiness.verify_failed_runs(ReadOnlyCatalog(), tmp_path, Query, "provisional")
    with pytest.raises(ValueError, match="independent verification"):
        readiness.verify_failed_runs(ReadOnlyCatalog(), tmp_path, Query)


@pytest.fixture()
def pipeline(tmp_path, monkeypatch):
    runtime, state, root = (tmp_path / name for name in ("runtime", "engine", "bundle"))
    runtime.mkdir()
    active = root / "versions" / ENGINE
    history = active / "history.json"
    write(root / "current.json", {"version": ENGINE})
    write(active / "dashboard.json", {"observation_cutoff": "2026-12-11", "reference_period": "2026-11",
                                      "comparisons": [{"current": "2026-12"}],
                                      "engine_version": ENGINE, "archive_version": ARCHIVE})
    write(history, {"months": {"2026-11": {"revision": {"provenance": {
        "engine_version": "c" * 32, "archive_version": "d" * 32}},
        "superseded": [], "headline": {"method": "root_mean_square", "jevons": {"method": "jevons"}}}}})
    write(state / "current.json", {"version": ENGINE})
    write(state / "archive/current.json", {"version": ARCHIVE})
    write(state / "archive/versions" / ARCHIVE / "archive.json",
          {"guarantee": "metadata_change_aware_preview", "window": {"until": str(DAY)}, "sources": sorted(daily.SOURCES)})
    evidence = runtime / "readiness.json"
    write(evidence, manifest())
    monkeypatch.setenv("INFLATION_RESEARCH_ROOT", str(root))
    monkeypatch.setenv("INFLATION_READINESS_MANIFEST", str(evidence))
    monkeypatch.setattr(daily, "check_ready", lambda *_: {"cutoff": str(DAY), "manifest_sha256": sha256(evidence.read_bytes()).hexdigest()})
    return runtime, state, root, history


def test_daily_pipeline_stages_and_historical_protection(pipeline, monkeypatch):
    runtime, state, root, history = pipeline
    calls = []
    checks = []
    ready = daily.check_ready

    def record_ready(*args):
        checks.append(args)
        return ready(*args)

    monkeypatch.setattr(daily, "check_ready", record_ready)
    for name in ("INFLATION_ARCHIVE_DISK_MIB", "INFLATION_ENGINE_DISK_MIB", "INFLATION_ENGINE_SCRATCH_MIB",
                 "INFLATION_MIN_FREE_MIB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(daily, "stage", lambda module, *args: calls.append((module, args)))
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    original = history.read_bytes()
    daily.run(runtime, state, "2026-11")
    assert [module for module, _ in calls] == [
        "observation_archive", "incremental_index", "preliminary_export", "daily_research", "preliminary_rollover",
    ]
    assert "c" * 32 in calls[1][1] and "d" * 32 in calls[0][1]
    assert "--allow-change-aware-preview" in calls[1][1] and "--restart" not in calls[1][1]
    assert checks[0][4] == checks[1][4] and len(checks[1]) == 6
    for (_, args), budget in zip(calls[:2], ("1792", "2304"), strict=True):
        assert args[args.index("--disk-mib") + 1] == budget
        assert args[args.index("--scratch-mib") + 1] == "768"
        assert args[args.index("--min-free-mib") + 1] == 256
    assert calls[-1][1][0] == "publish-preliminary"
    assert history.read_bytes() == original


def test_disk_and_publish_failure_leave_last_good(pipeline, monkeypatch):
    runtime, state, root, history = pipeline
    pointer = (root / "current.json").read_bytes()
    original = history.read_bytes()
    monkeypatch.setattr(daily.shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(1000, 999, 1))
    with pytest.raises(OSError, match="Disk preflight"):
        daily.run(runtime, state, "2026-11")
    monkeypatch.setattr(daily, "preflight", lambda *_: None)

    def stop(module, *args):
        if module == "preliminary_rollover":
            raise subprocess.CalledProcessError(1, "publication")

    monkeypatch.setattr(daily, "stage", stop)
    with pytest.raises(subprocess.CalledProcessError):
        daily.run(runtime, state, "2026-11")
    assert (root / "current.json").read_bytes() == pointer and history.read_bytes() == original


@pytest.mark.parametrize("changed", [False, True])
def test_database_only_rechecks_same_archive_before_and_after_engine(pipeline, monkeypatch, changed):
    runtime, state, root, _ = pipeline
    monkeypatch.setenv("INFLATION_READINESS_MODE", "database-only")
    monkeypatch.setenv("INFLATION_RECOVERY_MODE", "provisional")
    monkeypatch.delenv("INFLATION_READINESS_MANIFEST")
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    checks, calls = [], []

    def ready(path, timeout, attempts, delay, cycle_day, archive=None, **options):
        assert path is None and options["mode"] == "database-only"
        assert options["recovery_mode"] == "provisional"
        checks.append((archive, cycle_day))
        return {"cutoff": str(DAY), "catalog_run_sha256": "changed" if changed and len(checks) == 3 else "same"}

    monkeypatch.setattr(daily, "check_ready", ready)
    monkeypatch.setattr(daily, "stage", lambda module, *args: calls.append((module, args)))
    if changed:
        with pytest.raises(ValueError, match="during calculation"):
            daily.run(runtime, state, "2026-11")
        assert all(module != "preliminary_rollover" for module, _ in calls)
    else:
        daily.run(runtime, state, "2026-11")
        assert "--database-only-readiness" in calls[-1][1]
    assert checks[0][0] is None and checks[1] == checks[2] and checks[1][0].name == ARCHIVE
    archive_stage = next(args for module, args in calls if module == "observation_archive")
    assert archive_stage[archive_stage.index("--recovery-mode") + 1] == "provisional"
    validation = next(args for module, args in calls if module == "daily_research" and args[0] == "validate")
    assert validation[-2:] == ("--recovery-mode", "provisional")
    if not changed:
        assert "--recovery-mode" in calls[-1][1] and "provisional" in calls[-1][1]


def test_interrupted_engine_resumes_pinned_archive(pipeline, monkeypatch):
    runtime, state, _, _ = pipeline
    write(state / ".pending/plan.json", {"window": {"base": "2026-11", "until": str(DAY)},
                                         "provider": {"archive": {"version": ARCHIVE}}})
    calls = []
    monkeypatch.setattr(daily, "stage", lambda module, *args: calls.append((module, args)))
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    daily.run(runtime, state, "2026-11")
    assert calls[0][0] == "incremental_index" and ARCHIVE in calls[0][1]
    assert all(module != "observation_archive" for module, _ in calls)


@pytest.mark.parametrize(("current", "cutoff", "action", "weight_year"), [
    ("2026-12", "2026-12-31", "publish-preliminary", 2026),
    ("2026-12", "2027-01-01", "publish-preliminary", 2026),
    ("2026-12", "2027-01-02", "publish-preliminary", 2027),
    ("2026-12", "2027-01-07", "activate", 2027),
    ("2026-12", "2027-01-09", "activate", 2027),
    ("2027-01", "2027-02-08", "activate", 2027),
    ("2027-02", "2027-03-02", "publish-preliminary", 2027),
])
def test_automatic_monthly_windows(pipeline, monkeypatch, current, cutoff, action, weight_year):
    from types import SimpleNamespace

    from backend.app.services.preliminary_rollover import rollover_plan

    runtime, state, root, _ = pipeline
    dashboard = root / "versions" / ENGINE / "dashboard.json"
    data = daily.load(dashboard)
    floor = current + "-11"
    data.update(observation_cutoff=floor, comparisons=[{"current": current}])
    if current.startswith("2027"):
        data["reference_period"] = current
    write(dashboard, data)
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    monkeypatch.setenv("INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW", "1")
    monkeypatch.setenv("INFLATION_WEIGHTS_DIR", str(runtime))
    if weight_year == 2027:
        (runtime / "2027_weights.csv").touch()
    monkeypatch.setenv("INFLATION_READINESS_MODE", "database-only")
    monkeypatch.setattr(daily, "check_ready", lambda *_, **__: {"cutoff": cutoff})
    monkeypatch.setenv("INFLATION_RECOVERY_MODE", "provisional")
    calls = []

    def stages(module, *args, **kwargs):
        calls.append((module, args))
        if args[0] == "month-plan":
            return rollover_plan(SimpleNamespace(comparisons=[SimpleNamespace(current=current)],
                                                 reference_period=data["reference_period"],
                                                 observation_cutoff=date.fromisoformat(floor)), args[2])
        if module == "observation_archive":
            target_state = args[args.index("--state") + 1]
            end = args[args.index("--until") + 1]
            write(target_state / "archive/current.json", {"version": ARCHIVE})
            write(target_state / "archive/versions" / ARCHIVE / "archive.json",
                  {"guarantee": "metadata_change_aware_preview", "window": {"until": str(end)},
                   "sources": sorted(daily.SOURCES)})
            write(target_state / "current.json", {"version": ENGINE})

    monkeypatch.setattr(daily, "stage", stages)
    daily.run(runtime, state, "2026-11")
    assert calls[-1][0] == "preliminary_rollover" and calls[-1][1][0] == action
    assert "--database-only-readiness" in calls[-1][1]
    assert calls[-1][1][calls[-1][1].index("--recovery-mode") + 1] == "provisional"
    export = next(args for module, args in calls if module == "preliminary_export")
    assert export[export.index("--weight-year") + 1] == weight_year
    assert ("--previous-year-weights" in export) == (cutoff[:4] != str(weight_year))
    if cutoff[:7] != current:
        assert export[export.index("--state") + 1] == runtime / "research-months" / cutoff[:7]
    if action == "activate":
        closed = next(args for module, args in calls if module == "preliminary_export" and "--closing-month" in args)
        assert closed[closed.index("--closing-month") + 1] == current
        old_engine = next(args for module, args in calls if module == "incremental_index"
                          and args[args.index("--state") + 1] == state)
        assert str(old_engine[old_engine.index("--until") + 1]).endswith("-07")


def test_unconfigured_previous_year_preview_stops(monkeypatch, tmp_path):
    monkeypatch.delenv("INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW", raising=False)
    monkeypatch.setenv("INFLATION_WEIGHTS_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="2027 weights"):
        daily.weight_arguments(2027)


def test_pending_close_uses_saved_state_and_baseline(pipeline, monkeypatch):
    from types import SimpleNamespace

    from backend.app.services.preliminary_rollover import rollover_plan

    runtime, old_state, root, _ = pipeline
    active = root / "versions" / ENGINE
    next_state = runtime / "research-months/2027-01"
    baseline = active / "closing-baseline.json"
    baseline.write_bytes((active / "dashboard.json").read_bytes())
    write(active / "dashboard.json", daily.load(baseline) | {
        "observation_cutoff": "2027-01-03", "reference_period": "2027-01",
        "comparisons": [{"current": "2027-01"}],
    })
    write(active / "rollover.json", {"next": {"state": str(next_state)}, "closing_pending": True,
                                    "closing_baseline_state": str(old_state),
                                    "files": {baseline.name: sha256(baseline.read_bytes()).hexdigest()}})
    write(next_state / "archive/current.json", {"version": ARCHIVE})
    write(next_state / "current.json", {"version": ENGINE})
    write(next_state / "archive/versions" / ARCHIVE / "archive.json",
          {"guarantee": "metadata_change_aware_preview", "window": {"until": "2027-01-06"},
           "sources": sorted(daily.SOURCES)})
    monkeypatch.setenv("INFLATION_PREVIOUS_YEAR_WEIGHT_PREVIEW", "1")
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    monkeypatch.setattr(daily, "check_ready", lambda *_: {
        "cutoff": "2027-01-06",
        "manifest_sha256": sha256((runtime / "readiness.json").read_bytes()).hexdigest(),
    })
    calls = []

    def stages(module, *args, **kwargs):
        calls.append((module, args))
        if args[0] == "month-plan":
            assert args[1] == baseline
            return rollover_plan(SimpleNamespace(comparisons=[SimpleNamespace(current="2026-12")],
                                                 reference_period="2026-11",
                                                 observation_cutoff=date(2026, 12, 11)), args[2])

    monkeypatch.setattr(daily, "stage", stages)
    daily.run(runtime, old_state, "2026-11")
    args = calls[-1][1]
    assert args[0] == "publish-preliminary"
    assert args[args.index("--next-state") + 1] == next_state
    assert "--closing-export" not in args


@pytest.mark.skipif(os.name != "posix" or not shutil.which("flock"), reason="requires Linux flock")
def test_wrapper_rejects_concurrent_run(tmp_path):
    wrapper = Path(__file__).resolve().parents[2] / "deploy/run-inflation-publication.sh"
    with (tmp_path / "inflation-pipeline.lock").open("w") as lock:
        subprocess.run(["flock", "-n", str(lock.fileno())], pass_fds=[lock.fileno()], check=True)
        result = subprocess.run(["bash", wrapper], env=dict(os.environ, INFLATION_RUNTIME=str(tmp_path),
                                INFLATION_PUBLICATION_MODE="research"), capture_output=True)
        assert result.returncode == 1 and b"daily_research" not in result.stdout + result.stderr
