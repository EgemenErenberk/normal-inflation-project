"""Read-only verification of the upstream daily catalog completion manifest."""

from argparse import ArgumentParser
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from contextlib import closing
import sqlite3

SCHEMAS = ("public", "s119", "s201", "s88")
UTC = timezone.utc
DATABASE_PREVIEW = {"mode": "database-only", "catalog_completion_verified": False,
                    "cutoff_basis": "minimum_latest_file_date", "full_coverage_verified": False}


def check(manifest, now, inspect, cycle_day=None):
    cycle = datetime.combine(cycle_day or now.astimezone(UTC).date(), time(6, 30), UTC)
    night = cycle - timedelta(hours=7)
    published = datetime.fromisoformat(manifest["published_at"])
    if (manifest["format"] != 1 or published.utcoffset() is None or datetime.fromisoformat(manifest["cycle"]) != cycle
            or not cycle <= published <= now or set(manifest["schemas"]) != set(SCHEMAS)):
        raise ValueError("Incomplete, stale or premature 06:30 UTC catalog manifest")
    published = published.astimezone(UTC)
    through = []
    for schema in SCHEMAS:
        declared = manifest["schemas"][schema]
        cutoff = date.fromisoformat(declared["complete_through"])
        last = date.fromisoformat(declared["latest_file_date"])
        count = declared["latest_date_file_count"]
        if not (declared["catalog_complete"] is True and last <= published.date()
                and cutoff <= published.date() and type(count) is int and count > 0):
            raise ValueError(f"Invalid catalog scope for {schema}")
        runs, file_day, file_count = inspect(schema, night, last)
        if (not runs or any(row["status"] != "success" or row["finished_at"] is None for row in runs)
                or not any(night <= row["started_at"] < cycle and row["started_at"] <= row["finished_at"] <= published
                           for row in runs)
                or runs[-1]["id"] != declared["run_id"]
                or not cycle <= runs[-1]["started_at"] <= runs[-1]["finished_at"] <= published):
            raise ValueError(f"Missing, unfinished, failed or unattested 23:30/06:30 UTC ingestion in {schema}")
        if (file_day, file_count) != (last, count):
            raise ValueError(f"File catalog does not match upstream evidence in {schema}")
        # A zero-file run can attest an already-settled day, but cannot extend
        # this schema's watermark past its latest observed file date.
        through.append(min(cutoff, last))
    return min(through)


def verify_failed_runs(db, archive, text, recovery_mode="strict"):
    marker = json.loads((archive / "archive.json").read_bytes())
    provisional = marker.get("provisional_ingestion_recoveries", [])
    if provisional and recovery_mode != "provisional":
        raise ValueError("Provisional recovery still requires independent verification")
    provisional_rows = {(entry["schema"], entry["rows"][0][1]): tuple(entry["rows"][0][1:]) for entry in provisional}
    reviewed = {(entry["proof"]["schema"], run["id"]) for entry in marker.get("ingestion_recoveries", [])
                for run in entry["proof"]["failed"]}
    fields = ("id", "started_at", "finished_at", "data_date", "status", "git_commit")
    encoded = ",".join(f"CASE WHEN {field} IS NULL THEN '0' ELSE '1' || {field}::text END" for field in fields)
    with closing(sqlite3.connect((archive / "ingestion.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as snapshot:
        for entry in provisional:
            failed, successor = entry["rows"]
            for identity in (failed, successor):
                saved = snapshot.execute(f"SELECT schema,{','.join(fields)} FROM runs WHERE schema=? AND id=?",
                                         identity[:2]).fetchone()
                if saved != tuple(identity):
                    raise ValueError(f"Provisional ingestion identity differs from archived metadata in {entry['schema']}")
        for schema in SCHEMAS:
            query = text(f"SELECT {encoded} FROM {schema}.ingestion_runs WHERE status IS DISTINCT FROM 'success'")
            for row in db.execute(query.execution_options(yield_per=128)):
                saved = snapshot.execute(f"SELECT {','.join(fields)} FROM runs WHERE schema=? AND id=?",
                                         (schema, row[0])).fetchone()
                key = (schema, row[0][1:])
                pending = provisional_rows.get((schema, row[0])) == tuple(row)
                if (saved != tuple(row) or (key == ("s201", "28") and key not in reviewed and not pending)
                        or (recovery_mode == "provisional" and row[4] == "1failed" and key not in reviewed
                            and not pending)):
                    raise ValueError(f"Unverified ingestion failure in {schema}, run {key[1]}")


def check_database(now, inspect, cycle_day=None, recovery_mode="strict"):
    morning = datetime.combine(cycle_day or now.astimezone(UTC).date(), time(6, 30), UTC)
    night = morning - timedelta(hours=7)
    if now < morning:
        raise ValueError("06:30 UTC ingestion window has not started")
    dates, evidence = [], {}
    for schema in SCHEMAS:
        runs, latest, count = inspect(schema, night, None)
        starts = [row["started_at"] for row in runs if row["status"] == "success"]
        if recovery_mode == "provisional":
            from .ingestion_recovery import completed_recoveries

            try:
                pairs = completed_recoveries(runs, now)
            except ValueError as exc:
                raise ValueError(f"Unsafe ingestion in {schema}: {exc}") from exc
            starts.extend(failed["started_at"] for failed, _ in pairs)
        if (any((row["status"] != "success" and recovery_mode != "provisional")
                or row["started_at"] is None or row["finished_at"] is None
                or not row["started_at"] <= row["finished_at"] <= now for row in runs)
                or not any(night <= start < morning for start in starts)
                or not any(morning <= start < night + timedelta(days=1) for start in starts)
                or any(row["started_at"] >= night + timedelta(days=1) for row in runs)):
            raise ValueError(f"Missing, failed, unfinished or later ingestion in {schema}")
        if latest is None or latest > now.astimezone(UTC).date() or count < 1:
            raise ValueError(f"No usable file catalog date in {schema}")
        dates.append(latest)
        evidence[schema] = [latest, count, [dict(row) for row in runs]]
    return {**DATABASE_PREVIEW, "cutoff": str(min(dates)),
            "catalog_run_sha256": sha256(json.dumps(evidence, default=str, sort_keys=True).encode()).hexdigest()}


def inspect_readiness(path, timeout, archive=None, cycle_day=None, *, mode="manifest", state=None,
                      disk_mib=1792, min_free_mib=256, recovery_mode="strict"):
    from sqlalchemy import text
    from ..database import SessionLocal

    raw = path.read_bytes() if mode == "manifest" else None
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SELECT set_config('statement_timeout', :value, true)"), {"value": f"{timeout}s"})

        def inspect(schema, cycle, last):
            scope = "" if recovery_mode == "provisional" else "WHERE started_at >= :cycle OR finished_at IS NULL"
            runs = db.execute(text(f"""SELECT id,started_at,finished_at,status,data_date,git_commit FROM {schema}.ingestion_runs
                {scope} ORDER BY started_at,id"""), {"cycle": cycle} if scope else {}).mappings().all()
            catalog = db.execute(text(f"""SELECT max(data_date),
                count(*) FILTER (WHERE data_date = COALESCE(CAST(:last AS date),
                    (SELECT max(data_date) FROM {schema}.ingestion_files))) FROM {schema}.ingestion_files"""),
                {"last": last}).one()
            return runs, *catalog

        now = datetime.now(UTC)
        if mode == "manifest":
            cutoff = check(json.loads(raw), now, inspect, cycle_day)
            result = {"cutoff": str(cutoff), "manifest_sha256": sha256(raw).hexdigest()}
        else:
            result = check_database(now, inspect, cycle_day, recovery_mode)
        if archive is not None:
            verify_failed_runs(db, archive, text, recovery_mode)
    if mode == "database-only" and archive is not None:
        from . import ingestion_metadata, ingestion_recovery
        from .index_checkpoints import DiskBudget, MIB

        marker = json.loads((archive / "archive.json").read_bytes())
        with ingestion_recovery.catalog_mode(recovery_mode):
            ingestion_metadata.verify(archive / "ingestion.sqlite", set(marker["sources"]), timeout, 8192,
                                      DiskBudget(state, disk_mib * MIB, min_free_mib * MIB))
    return result


def inspect_manifest(path, timeout, archive=None, cycle_day=None):
    return inspect_readiness(path, timeout, archive, cycle_day)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, nargs="?")
    parser.add_argument("--mode", choices=["manifest", "database-only"], default="manifest")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--disk-mib", type=int, default=1792)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--cycle-day", type=date.fromisoformat)
    parser.add_argument("--recovery-mode", choices=["strict", "provisional"], default="strict")
    args = parser.parse_args()
    if args.mode == "manifest" and args.manifest is None:
        parser.error("Manifest mode requires a manifest path")
    if args.mode == "database-only" and args.archive and not args.state:
        parser.error("Database-only archive verification requires the state path")
    if args.recovery_mode == "provisional" and args.mode != "database-only":
        parser.error("Provisional recovery requires database-only readiness")
    print(json.dumps(inspect_readiness(args.manifest, args.timeout, args.archive, args.cycle_day,
                                      mode=args.mode, state=args.state, disk_mib=args.disk_mib,
                                      min_free_mib=args.min_free_mib, recovery_mode=args.recovery_mode)))


if __name__ == "__main__":
    main()
