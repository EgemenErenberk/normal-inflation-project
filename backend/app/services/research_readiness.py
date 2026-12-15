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


def verify_failed_runs(db, archive, text):
    marker = json.loads((archive / "archive.json").read_bytes())
    reviewed = {(entry["proof"]["schema"], run["id"]) for entry in marker.get("ingestion_recoveries", [])
                for run in entry["proof"]["failed"]}
    fields = ("id", "started_at", "finished_at", "data_date", "status", "git_commit")
    encoded = ",".join(f"CASE WHEN {field} IS NULL THEN '0' ELSE '1' || {field}::text END" for field in fields)
    with closing(sqlite3.connect((archive / "ingestion.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as snapshot:
        for schema in SCHEMAS:
            query = text(f"SELECT {encoded} FROM {schema}.ingestion_runs WHERE status IS DISTINCT FROM 'success'")
            for row in db.execute(query.execution_options(yield_per=128)):
                saved = snapshot.execute(f"SELECT {','.join(fields)} FROM runs WHERE schema=? AND id=?",
                                         (schema, row[0])).fetchone()
                key = (schema, row[0][1:])
                if saved != tuple(row) or (key == ("s201", "28") and key not in reviewed):
                    raise ValueError(f"Unverified ingestion failure in {schema}, run {key[1]}")


def inspect_manifest(path, timeout, archive=None, cycle_day=None):
    from sqlalchemy import text
    from ..database import SessionLocal

    raw = path.read_bytes()
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SELECT set_config('statement_timeout', :value, true)"), {"value": f"{timeout}s"})

        def inspect(schema, cycle, last):
            runs = db.execute(text(f"""SELECT id,started_at,finished_at,status FROM {schema}.ingestion_runs
                WHERE started_at >= :cycle OR finished_at IS NULL ORDER BY started_at,id"""),
                {"cycle": cycle}).mappings().all()
            catalog = db.execute(text(f"""SELECT max(data_date),
                count(*) FILTER (WHERE data_date = :last) FROM {schema}.ingestion_files"""),
                {"last": last}).one()
            return runs, *catalog

        cutoff = check(json.loads(raw), datetime.now(UTC), inspect, cycle_day)
        if archive is not None:
            verify_failed_runs(db, archive, text)
    return {"cutoff": str(cutoff), "manifest_sha256": sha256(raw).hexdigest()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--cycle-day", type=date.fromisoformat)
    args = parser.parse_args()
    print(json.dumps(inspect_manifest(args.manifest, args.timeout, args.archive, args.cycle_day)))


if __name__ == "__main__":
    main()
