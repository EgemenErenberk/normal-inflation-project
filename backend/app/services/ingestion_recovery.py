"""Explicit operator authorization for a metadata-bracketed schema replay."""
from datetime import date, datetime, timezone
from contextlib import closing, contextmanager
from contextvars import ContextVar
import re

from . import ingestion_metadata as metadata

PROVISIONAL_CATALOG = ContextVar("provisional_ingestion_catalog", default=False)


@contextmanager
def catalog_mode(mode):
    token = PROVISIONAL_CATALOG.set(mode == "provisional")
    try:
        yield
    finally:
        PROVISIONAL_CATALOG.reset(token)


def require(condition, reason):
    if not condition:
        raise ValueError(f"Ingestion recovery evidence: {reason}")


def fields(record, *keys):
    require(isinstance(record, dict) and record.keys() == set(keys), f"expected fields {', '.join(keys)}")


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Ingestion recovery evidence: invalid timestamp") from exc
    require(result.utcoffset() is not None, "timestamps must include a UTC offset")
    return result.astimezone(timezone.utc)


def run_times(run):
    fields(run, "id", "started_at", "finished_at", "data_date", "git_commit")
    require(isinstance(run["id"], str) and re.fullmatch(r"[1-9][0-9]*", run["id"]), "invalid run ID")
    require(isinstance(run["git_commit"], str) and re.fullmatch(r"[0-9a-f]{40}", run["git_commit"]),
            "expected a full Git commit")
    day = run["data_date"]
    require(day is None or isinstance(day, str) and date.fromisoformat(day).isoformat() == day,
            "invalid run data date")
    start, finish = timestamp(run["started_at"]), timestamp(run["finished_at"])
    require(start <= finish, "run finished before its start")
    return start, finish


def parse(document):
    fields(document, "format", "recoveries")
    require(type(document["format"]) is int and document["format"] == 1, "unsupported format")
    require(isinstance(document["recoveries"], list) and document["recoveries"], "expected recovery entries")
    by_run = {}
    for proof in document["recoveries"]:
        fields(proof, "schema", "raw_categories", "failed", "recovery", "approval", "reconciliation")
        schema = proof["schema"]
        categories = sorted(code for code, owner in metadata.CATEGORY_SCHEMA_MAP.items() if owner == schema)
        require(categories and proof["raw_categories"] == categories, "expected all assigned raw categories")
        require(isinstance(proof["failed"], list) and proof["failed"], "expected failed runs")
        start, finish = run_times(proof["recovery"])
        approval = proof["approval"]
        fields(approval, "operator", "approved_at", "expires_at", "decision")
        approved, expires = timestamp(approval["approved_at"]), timestamp(approval["expires_at"])
        require(isinstance(approval["operator"], str) and approval["operator"].strip()
                and approval["decision"] == "approve_full_schema_replay" and finish <= approved < expires,
                "invalid operator approval")
        reconciliation = proof["reconciliation"]
        fields(reconciliation, "coverage_verified", "catalog_completed", "evidence", "known_exceptions")
        require(reconciliation["coverage_verified"] is True and reconciliation["catalog_completed"] is True,
                "reconciliation must attest coverage and catalog completion")
        for key in ("evidence", "known_exceptions"):
            entries = reconciliation[key]
            require(isinstance(entries, list) and (entries or key == "known_exceptions")
                    and all(isinstance(item, str) and item.strip() for item in entries), f"invalid {key}")
        for run in proof["failed"]:
            _, failed_finish = run_times(run)
            key = (schema, run["id"])
            require(failed_finish <= start and run["id"] != proof["recovery"]["id"] and key not in by_run,
                    "failed run must be unique and precede its recovery")
            by_run[key] = proof
    return document["recoveries"]


def run_row(db, schema, expected, status):
    row = db.execute(f"SELECT schema,{','.join(metadata.TABLES['runs'])} FROM runs WHERE schema=? AND id=?",
                     (schema, "1" + expected["id"])).fetchone()
    require(row is not None, f"{schema} run {expected['id']} is missing")
    _, _, start, finish, day, actual_status, commit = row
    require(metadata.value(start) is not None and metadata.value(finish) is not None
            and timestamp(metadata.value(start)) == timestamp(expected["started_at"])
            and timestamp(metadata.value(finish)) == timestamp(expected["finished_at"])
            and metadata.value(day) == expected["data_date"] and metadata.value(commit) == expected["git_commit"]
            and metadata.value(actual_status) == status, f"{schema} run {expected['id']} differs from approval")
    return row


def require_active_approval(proof, now):
    approval = proof["approval"]
    require(timestamp(approval["approved_at"]) <= now < timestamp(approval["expires_at"]),
            f"approval for {proof['schema']} is stale or not yet effective")


def completed_recoveries(runs, now):
    """Pair each completed failure with the first later completed success."""
    pending, pairs = [], []
    for row in runs:
        start, finish = row["started_at"], row["finished_at"]
        require(start is not None and finish is not None and start <= finish <= now,
                "unfinished or invalid ingestion run")
        require(row["status"] in {"failed", "success"}, "unsupported ingestion status")
        if row["status"] == "failed":
            pending.append(row)
        else:
            remaining = []
            for failed in pending:
                if failed["finished_at"] <= start:
                    pairs.append((failed, row))
                else:
                    remaining.append(failed)
            pending = remaining
    require(not pending, "failed ingestion has no subsequent completed success")
    return pairs


def provisional_recoveries(current, sources, accepted, previous_entries, mode):
    verified = {(entry["proof"]["schema"], "1" + run["id"]) for entry in accepted
                for run in entry["proof"]["failed"]}
    if mode == "strict":
        require(all((entry["schema"], entry["rows"][0][1]) in verified for entry in previous_entries),
                "provisional recovery still requires independent verification")
        return [], set(), set()

    entries, allowed, replay = [], set(), set()
    previous = {(entry["schema"], entry["rows"][0][1]): entry for entry in previous_entries}
    now = datetime.now(timezone.utc)
    with closing(metadata.connect_readonly(current)) as db:
        for schema in sorted({metadata.CATEGORY_SCHEMA_MAP[code] for code in sources}):
            raw = db.execute("""SELECT schema,id,started_at,finished_at,data_date,status,git_commit
                FROM runs WHERE schema=?""", (schema,)).fetchall()
            runs = [{"started_at": timestamp(metadata.value(row[2])),
                     "finished_at": timestamp(metadata.value(row[3])), "status": metadata.value(row[5]),
                     "raw": row} for row in raw]
            runs.sort(key=lambda row: (row["started_at"], int(metadata.value(row["raw"][1]))))
            for failed, successor in completed_recoveries(runs, now):
                row = failed["raw"]
                key = (schema, row[1])
                if key in verified:
                    continue
                categories = sorted(code for code, owner in metadata.CATEGORY_SCHEMA_MAP.items() if owner == schema)
                require(set(categories) <= sources, f"archive does not include all categories for {schema}")
                entry = {"schema": schema, "raw_categories": categories,
                         "rows": [list(row), list(successor["raw"])],
                         "provenance": "subsequent_completed_success",
                         "coverage_verified": False, "catalog_completed": False}
                earlier = previous.pop(key, None)
                require(earlier is None or earlier == entry, "previously recorded provisional recovery changed")
                if earlier is None:
                    replay.update(categories)
                entries.append(entry)
                allowed.add(row)
    require(previous.keys() <= verified, "previously recorded provisional recovery disappeared")
    return entries, allowed, replay


def authorize(current, previous, sources, requested, accepted, provisional=()):
    if not requested and not accepted:
        return accepted, set(), set()
    now = datetime.now(timezone.utc)
    allowed, replay = set(), set()
    updated = list(accepted)
    with closing(metadata.connect_readonly(current)) as db:
        for entry in provisional:
            for row in entry["rows"]:
                current_row = db.execute(
                    f"SELECT schema,{','.join(metadata.TABLES['runs'])} FROM runs WHERE schema=? AND id=?",
                    row[:2],
                ).fetchone()
                require(list(current_row or ()) == row, "previously recorded provisional run changed")
        for entry in accepted:
            proof = entry["proof"]
            rows = [run_row(db, proof["schema"], run, "failed") for run in proof["failed"]]
            rows.append(run_row(db, proof["schema"], proof["recovery"], "success"))
            require([list(row) for row in rows] == entry["rows"], "previously approved run changed")
        pending = [proof for proof in requested if not any(entry["proof"] == proof for entry in accepted)]
        if pending:
            require(previous is not None, "a compatible prior metadata baseline is required")
            db.execute("ATTACH DATABASE ? AS prior", (previous.resolve().as_uri() + "?mode=ro",))
        for proof in pending:
            schema = proof["schema"]
            require_active_approval(proof, now)
            require(set(proof["raw_categories"]) <= sources, f"archive does not include all categories for {schema}")
            rows = [run_row(db, schema, run, "failed") for run in proof["failed"]]
            for row in rows:
                prior = db.execute("SELECT 1 FROM prior.runs WHERE schema=? AND id=?", row[:2]).fetchone()
                provisional_match = any(entry["rows"][0] == list(row) for entry in provisional)
                require(prior is None or provisional_match,
                        f"{schema} run {metadata.value(row[1])} already exists in the baseline")
            rows.append(run_row(db, schema, proof["recovery"], "success"))
            allowed.update(rows[:-1])
            replay.update(proof["raw_categories"])
            updated.append({"proof": proof, "rows": [list(row) for row in rows]})
    return updated, allowed, replay
