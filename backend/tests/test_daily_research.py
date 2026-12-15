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
    with sqlite3.connect(tmp_path / "ingestion.sqlite") as snapshot:
        snapshot.execute("CREATE TABLE runs(schema,id,started_at,finished_at,data_date,status,git_commit)")
        snapshot.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", ("s201", *row))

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


def test_annual_rollover_stops_before_calculation(pipeline, monkeypatch):
    runtime, state, _, _ = pipeline
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    monkeypatch.setattr(daily, "check_ready", lambda *_: {"cutoff": "2027-01-01"})
    with pytest.raises(ValueError, match="2027 weights"):
        daily.run(runtime, state, "2027-01")
    weights = runtime / "weights.csv"
    weights.touch()
    monkeypatch.setenv("INFLATION_WEIGHT_YEAR", "2027")
    monkeypatch.setenv("INFLATION_WEIGHTS_PATH", str(weights))
    with pytest.raises(ValueError, match="Annual chain transition"):
        daily.run(runtime, state, "2027-01")


def test_same_year_rollover_requires_closing_and_dispatches_activate(pipeline, monkeypatch):
    runtime, state, root, _ = pipeline
    dashboard = root / "versions" / ENGINE / "dashboard.json"
    active = daily.load(dashboard)
    write(dashboard, active | {"observation_cutoff": "2026-11-30",
                               "comparisons": [{"current": "2026-11"}]})
    monkeypatch.setattr(daily, "preflight", lambda *_: None)
    with pytest.raises(ValueError, match="operator-verified closing"):
        daily.run(runtime, state, "2026-12")
    closing = runtime / "closing.json"
    write(closing, {"engine_version": ENGINE, "archive_version": ARCHIVE})
    monkeypatch.setenv("INFLATION_CLOSING_EXPORT", str(closing))
    monkeypatch.setenv("INFLATION_CLOSING_STATE", str(runtime / "closing-state"))
    calls = []
    monkeypatch.setattr(daily, "stage", lambda module, *args: calls.append((module, args)))
    daily.run(runtime, state, "2026-12")
    assert calls[0][1][0] == "rollover-check"
    assert calls[-1][0] == "preliminary_rollover" and calls[-1][1][0] == "activate"


@pytest.mark.skipif(os.name != "posix" or not shutil.which("flock"), reason="requires Linux flock")
def test_wrapper_rejects_concurrent_run(tmp_path):
    wrapper = Path(__file__).resolve().parents[2] / "deploy/run-inflation-publication.sh"
    with (tmp_path / "inflation-pipeline.lock").open("w") as lock:
        subprocess.run(["flock", "-n", str(lock.fileno())], pass_fds=[lock.fileno()], check=True)
        result = subprocess.run(["bash", wrapper], env=dict(os.environ, INFLATION_RUNTIME=str(tmp_path),
                                INFLATION_PUBLICATION_MODE="research"), capture_output=True)
        assert result.returncode == 1 and b"daily_research" not in result.stdout + result.stderr
