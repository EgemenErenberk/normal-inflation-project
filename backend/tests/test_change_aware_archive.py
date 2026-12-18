from collections import defaultdict
from copy import deepcopy
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pandas as pd
import pytest

from backend.app.services import ingestion_metadata as metadata, incremental_index as engine
from backend.app.services import observation_archive as archive
from backend.app.services.index_checkpoints import digest_file, read_json
from backend.app.engine.publication_metadata import resolve_version
from backend.app.engine import common_basket, publication_metadata
from backend.app.engine.publication_stats import ProductStore
from backend.app.services.publish_inflation import inputs, read_items

BASE = "2026-11"
END = date(2026, 11, 30)


def product(schema, code, identifier, store, item):
    return schema, dict(category=code, id=identifier, source_id=store, product_name=f"Rice {store} 1 kg",
                        coicop_code=item)


def file(schema, name, store, day, blob):
    return schema, dict(path=name, source_id=store, data_date=day, blob_sha=blob)


@pytest.fixture()
def catalog(monkeypatch):
    values = {
        "runs": [(schema, dict(id=1, started_at="2026-11-01", finished_at="2026-11-02", status="success"))
                 for schema in ("public", "s88")],
        "products": [product("public", "01", 1, "A", "0111393"), product("public", "01", 2, "B", "0111393"),
                     product("s88", "08", 1, "C", "0812002")],
        "files": [file("public", "a.csv", "A", "2026-11-15", "old"),
                  file("s88", "c.csv", "C", "2026-11-30", "c")],
    }
    prices = []
    for _, raw in values["products"]:
        for day in ("2026-10-01", "2026-11-15", "2026-11-30"):
            prices.append(dict(date=date.fromisoformat(day), category=raw["category"], source_id=raw["source_id"],
                               store=raw["source_id"], product_name=raw["product_name"],
                               sub_category_number=raw["coicop_code"], price=1.5, in_index=True))
    calls = []
    mutate = []
    endpoint = ["test-endpoint"]

    def visit(sources, timeout, batch_rows, disk, consume):
        if mutate:
            action = mutate.pop(0)
            if action:
                action()
        for table, fields in metadata.TABLES.items():
            for schema, row in values[table]:
                consume(table, schema, [tuple("0" if row.get(field) is None else "1" + str(row[field])
                                              for field in fields)])
        return {table: len(rows) for table, rows in values.items()}

    def provider(base, until, codes, timeout, batch_rows, scratch_mib, *, since):
        def fetch(output, disk, *_):
            calls.append((codes, since))
            counts = defaultdict(int)
            for index, row in enumerate(prices):
                date_value = row["date"]
                code = row["category"]
                if code not in codes or date_value < (since or date(2026, 10, 1)) or date_value > until:
                    continue
                path = output / f"source-{code}" / row["sub_category_number"][:2] / str(date_value) / f"{index:03}.parquet"
                path.parent.mkdir(parents=True, exist_ok=True)
                pd.DataFrame([row]).to_parquet(path, index=False)
                counts[code] += 1
            return {code: {"status": "ok" if counts[code] else "no_classified_prices",
                           "classified_observations": counts[code]} for code in codes}, sum(counts.values()), {}

        fetch.checkpoint_identity = {"endpoint": endpoint[0]}
        return fetch

    monkeypatch.setattr(metadata, "visit_catalog", visit)
    monkeypatch.setattr(engine, "postgres_snapshot", provider)
    return values, prices, calls, mutate, endpoint


def update(root, mode="change-aware", until=END, *, sources=None, **options):
    return archive.update(root, BASE, until, sources or {"01", "08"}, mode=mode,
                          **({"disk_mib": 64, "scratch_mib": 8} | options))


def test_month_rollover_reuses_committed_overlap(tmp_path, catalog):
    old, new = tmp_path / "november", tmp_path / "december"
    previous = update(old)
    seed = old / "archive/versions" / previous["version"]
    values, prices, calls, *_ = catalog
    day = date(2026, 12, 1)
    prices.append(dict(prices[1], date=day))
    values["files"].append(file("public", "december.csv", "A", str(day), "december"))
    calls.clear()
    result = archive.update(new, "2026-12", day, {"01", "08"}, mode="change-aware",
                            rollover_seed=seed, disk_mib=64, scratch_mib=8)
    committed = new / "archive/versions" / result["version"]
    files = [path for path in (seed / "inputs").rglob("*.parquet") if path.parent.name >= "2026-11-01"]
    assert files and all(path.samefile(committed / path.relative_to(seed)) for path in files)
    assert all(path.parent.name >= "2026-11-01" for path in (committed / "inputs").rglob("*.parquet"))
    assert all(since >= date(2026, 11, 1) for _, since in calls)
    assert archive.resolve_version(old / "archive") == seed


def test_retention_contract_updates_old_archive_and_reuses_engine(tmp_path, catalog, monkeypatch):
    from backend.app.services.retention_contract import PHASE_410

    configuration = engine.configuration

    def old_configuration(base):
        config = configuration(base)
        config["input_contract"]["incremental_index.py"] = sorted(PHASE_410)[-1]
        return config

    with monkeypatch.context() as old:
        old.setattr(engine, "configuration", old_configuration)
        update(tmp_path)
        provider = archive.engine_provider(tmp_path, "current", BASE, END, allow_change_aware_preview=True)
        first = engine.reconcile(tmp_path, provider, base=BASE, until=END, scratch_mib=16, disk_mib=64)

    _, _, calls, _, _ = catalog
    calls.clear()
    archived = update(tmp_path)
    assert archived["status"] == "unchanged"
    assert calls == []
    provider = archive.engine_provider(tmp_path, "current", BASE, END, allow_change_aware_preview=True)
    result = engine.reconcile(tmp_path, provider, base=BASE, until=END, scratch_mib=16, disk_mib=64)
    assert result["version"] == first["version"]
    assert not result["calculated"]


@pytest.fixture()
def recovery(tmp_path, catalog):
    root = tmp_path / "state"
    sources = {"01", "07", "08"}
    values, prices, calls, mutate, _ = catalog
    values["products"].append(product("s88", "07", 2, "D", "0711101"))
    prices.append(dict(prices[-3], category="07", source_id="D", store="D", sub_category_number="0711101"))
    first = update(root, sources=sources)["version"]
    now = datetime.now(timezone.utc)

    def run(identifier, hours, git, **kwargs):
        return dict(id=str(identifier), started_at=(now - timedelta(hours=hours)).isoformat(),
                    finished_at=(now - timedelta(hours=hours - 1)).isoformat(), git_commit=git * 40, **kwargs)

    failed = run(28, 9, "a", data_date=None)
    earlier = run(27, 13, "c", data_date=None)
    success = run(29, 5, "b", data_date="2026-11-25")
    values["runs"].extend([("s88", dict(item, status="failed", written_rows=0)) for item in (earlier, failed)])
    values["runs"].append(("s88", dict(success, status="success")))
    # The old price changed despite the failed run reporting zero counters.
    prices[-1]["price"] = 2.5
    values["files"][0][1]["blob_sha"] = "unrelated-public-update"
    proof = dict(schema="s88", raw_categories=["07", "08"], failed=[earlier, failed], recovery=success,
                 approval=dict(operator="fixture operator", decision="approve_full_schema_replay",
                               approved_at=(now - timedelta(hours=1)).isoformat(),
                               expires_at=(now + timedelta(hours=1)).isoformat()),
                 reconciliation=dict(coverage_verified=True, catalog_completed=True,
                                     evidence=["Matched source tree and catalog logs"], known_exceptions=[]))
    document = {"format": 1, "recoveries": [proof]}

    def perform(*, approved=True, **kwargs):
        return update(root, sources=sources, recovery_evidence=document if approved else None, **kwargs)

    return root, first, document, perform


def test_recovery_replays_full_schema_and_matches_independent_full_archive(tmp_path, catalog, recovery):
    root, first, document, perform = recovery
    _, _, calls, _, _ = catalog
    work = root / "archive" / ".work"
    with pytest.raises(ValueError, match="unsuccessful ingestion"):
        perform(approved=False)
    assert current(root).name == first
    assert not list(work.glob("ingestion-*.sqlite"))

    previous_manifest = current(root) / "archive.json"
    baseline = read_json(previous_manifest)
    baseline["ingestion_metadata"]["input_contract"] = sorted(archive.PRIOR_METADATA_CONTRACTS)[0]
    engine.checkpoint(previous_manifest, baseline)
    cutoff = date(2026, 12, 4)
    perform(until=cutoff)
    recovered = current(root)
    assert calls[-2:] == [({"07", "08"}, date(2026, 10, 1)), ({"01"}, date(2026, 11, 15))]
    changes = read_json(recovered / "changes.json")
    assert changes["refreshed_scopes"] == {
        "01": {"from": "2026-11-15", "until": "2026-12-04"},
        **{code: {"from": "2026-10-01", "until": "2026-12-04"} for code in ("07", "08")},
    }
    state = archive.validate(recovered)
    assert state["guarantee"] == archive.CHANGE_AWARE
    assert state["ingestion_recoveries"][0]["proof"] == document["recoveries"][0]
    reference = tmp_path / "reference"
    update(reference, "full", cutoff, sources={"01", "07", "08"})
    assert state["partitions"] == archive.validate(current(reference))["partitions"]

    for approved in (True, False):
        assert perform(approved=approved, until=cutoff)["status"] == "unchanged"
    assert current(root) == recovered
    archive.maintenance(root, "rollback", first)
    assert current(root).name == first
    with pytest.raises(ValueError, match="unsuccessful ingestion"):
        perform(approved=False, until=cutoff)
    archive.maintenance(root, "rollback", recovered.name)
    assert archive.validate(current(root))["ingestion_recoveries"] == state["ingestion_recoveries"]


@pytest.mark.parametrize("issue,message", [
    ("schema", "assigned raw categories"), ("id", "is missing"), ("commit", "differs from approval"),
    ("time", "differs from approval"), ("expired", "stale"), ("scope", "assigned raw categories"),
    ("partial", "unsuccessful ingestion"), ("catalog", "catalog completion"),
])
def test_recovery_evidence_fails_closed(recovery, issue, message):
    root, first, document, perform = recovery
    proof = document["recoveries"][0]
    if issue == "schema":
        proof["schema"] = "public"
    elif issue == "id":
        proof["failed"][0]["id"] = "100"
    elif issue == "commit":
        proof["recovery"]["git_commit"] = "e" * 40
    elif issue == "time":
        proof["failed"][0]["started_at"] = proof["failed"][0]["finished_at"]
    elif issue == "expired":
        proof["approval"]["expires_at"] = datetime.now(timezone.utc).isoformat()
    elif issue == "scope":
        proof["raw_categories"] = ["08"]
    elif issue == "partial":
        proof["failed"].pop()
    elif issue == "catalog":
        proof["reconciliation"]["catalog_completed"] = False
    with pytest.raises(ValueError, match=message):
        perform()
    assert current(root).name == first
    assert not list((root / "archive" / ".work").glob("ingestion-*.sqlite"))


def test_provisional_recovery_replays_once_then_requires_independent_verification(catalog, recovery):
    root, first, document, perform = recovery
    values, _, calls, _, _ = catalog
    for _, run in values["runs"][:2]:
        run.update(started_at="2020-01-01T00:00:00Z", finished_at="2020-01-01T01:00:00Z")
    cutoff = date(2026, 12, 4)
    result = perform(approved=False, until=cutoff, recovery_mode="provisional")
    published = current(root)
    assert published.name == result["version"] and published.name != first
    entries = archive.validate(published)["provisional_ingestion_recoveries"]
    assert [(entry["rows"][0][1], entry["rows"][1][1]) for entry in entries] == [("127", "129"), ("128", "129")]
    assert all(not entry["coverage_verified"] and not entry["catalog_completed"] for entry in entries)
    scopes = read_json(published / "changes.json")["refreshed_scopes"]
    assert all(scopes[code]["from"] == "2026-10-01" for code in ("07", "08"))
    calls.clear()
    assert perform(approved=False, until=cutoff, recovery_mode="provisional")["status"] == "unchanged"
    assert calls == []
    with pytest.raises(ValueError, match="independent verification"):
        perform(approved=False, until=cutoff)
    assert current(root) == published
    reviewed = perform(until=cutoff)
    marker = archive.validate(current(root))
    assert reviewed["version"] != published.name and "provisional_ingestion_recoveries" not in marker
    assert marker["ingestion_recoveries"][0]["proof"] == document["recoveries"][0]
    assert archive.validate(published)["provisional_ingestion_recoveries"] == entries


@pytest.mark.parametrize("unfinished", [False, True])
def test_provisional_recovery_rejects_new_unresolved_ingestion(catalog, recovery, unfinished):
    root, first, _, perform = recovery
    values, _, _, _, _ = catalog
    for _, run in values["runs"][:2]:
        run.update(started_at="2020-01-01T00:00:00Z", finished_at="2020-01-01T01:00:00Z")
    now = datetime.now(timezone.utc)
    values["runs"].append(("s88", {"id": 44, "status": "failed",
                                    "started_at": (now - timedelta(minutes=2)).isoformat(),
                                    "finished_at": None if unfinished else now.isoformat()}))
    with pytest.raises(ValueError, match="unfinished|invalid timestamp|no subsequent"):
        perform(approved=False, recovery_mode="provisional")
    assert current(root).name == first


def test_provisional_recovery_rejects_metadata_drift(catalog, recovery):
    root, first, _, perform = recovery
    values, _, _, mutate, _ = catalog
    for _, run in values["runs"][:2]:
        run.update(started_at="2020-01-01T00:00:00Z", finished_at="2020-01-01T01:00:00Z")
    mutate.extend([None, lambda: values["files"][0][1].update(blob_sha="changed-during-replay")])
    with pytest.raises(ValueError, match="metadata changed"):
        perform(approved=False, recovery_mode="provisional")
    assert current(root).name == first


@pytest.mark.parametrize("approved", [True, False])
def test_provisional_release_accepts_only_known_prior_catalog_hash(tmp_path, catalog, monkeypatch, approved):
    real_digest = archive.digest_file
    original = sorted(archive.STRICT_CATALOG_CONTRACTS)[0] if approved else "0" * 64
    with monkeypatch.context() as baseline:
        baseline.setattr(archive, "digest_file", lambda path:
                          original if path == Path(archive.ingestion_metadata.__file__) else real_digest(path))
        initial = update(tmp_path)["version"]
    _, _, calls, _, _ = catalog
    calls.clear()
    if approved:
        assert update(tmp_path)["status"] == "unchanged"
    else:
        with pytest.raises(ValueError, match="Incompatible ingestion metadata"):
            update(tmp_path)
    assert current(tmp_path).name == initial and calls == []


def test_recovery_rejects_new_and_modified_failures(catalog, recovery):
    root, first, document, perform = recovery
    values, _, _, _, _ = catalog
    row = deepcopy(values["runs"][-2][1])
    values["runs"].append(("s88", dict(row, id="31")))
    with pytest.raises(ValueError, match="unsuccessful ingestion"):
        perform()
    assert current(root).name == first
    values["runs"].pop()
    recovered = perform()["version"]
    values["runs"][-2][1]["git_commit"] = "f" * 40
    with pytest.raises(ValueError, match="differs from approval"):
        perform(approved=False)
    assert current(root).name == recovered
    assert document["recoveries"][0]["failed"][1]["git_commit"] == "a" * 40


def test_recovery_metadata_drift_and_disk_error_leave_previous_archive(catalog, recovery):
    root, first, _, perform = recovery
    values, _, _, mutate, _ = catalog
    with pytest.raises(OSError, match="budget"):
        perform(disk_mib=1)
    mutate.extend([None, lambda: values["files"][0][1].update(blob_sha="raced")])
    with pytest.raises(ValueError, match="changed during"):
        perform()
    assert current(root).name == first
    assert not list((root / "archive" / ".work").glob("ingestion-*.sqlite"))


def test_recovery_resumes_sealed_replay_after_activation_failure(catalog, recovery, monkeypatch):
    root, first, _, perform = recovery
    _, _, calls, _, _ = catalog
    real = engine.checkpoint

    def fail(path, data):
        if path == root / "archive" / "current.json":
            raise OSError("activation interrupted")
        return real(path, data)

    with monkeypatch.context() as failure:
        failure.setattr(engine, "checkpoint", fail)
        with pytest.raises(OSError, match="activation interrupted"):
            perform()
    work = root / "archive" / ".work"
    assert current(root).name == first
    assert (work / "ingestion-verified.sqlite").samefile(work / "ingestion-before.sqlite")
    with pytest.raises(ValueError, match="sealed recovery checkpoint"):
        perform(approved=False)
    assert (work / "fresh.json").is_file()

    def running(*args):
        raise metadata.IngestionStateError("Unfinished ingestion in s88")

    with monkeypatch.context() as failure:
        failure.setattr(metadata, "verify", running)
        with pytest.raises(ValueError, match="Unfinished ingestion"):
            perform()
    assert (work / "fresh.json").is_file()
    assert current(root).name == first
    count = len(calls)
    assert perform()["rows_transferred"] == 0
    assert len(calls) == count


def current(root):
    return resolve_version(root / "archive")


@pytest.mark.parametrize("edit,expected", [
    ("modified", {"01": "2026-11-15"}),
    ("new", {"01": "2026-11-30"}),
    ("late", {"01": "2026-10-01"}),
    ("removed_file", {"01": "2026-11-15"}),
    ("removed_product", {"08": "2026-10-01"}),
    ("reclassify", {"08": "2026-10-01"}),
    ("move", {"01": "2026-10-01", "08": "2026-10-01"}),
])
def test_replay_matches_full(tmp_path, catalog, edit, expected):
    values, prices, calls, _, _ = catalog
    root = tmp_path / "change-aware"
    baseline = update(root)
    assert baseline["guarantee"] == archive.CHANGE_AWARE
    assert update(root)["status"] == "unchanged" and len(calls) == 1
    for row in prices.copy():
        if edit == "removed_file" and row["source_id"] == "A" and row["date"] >= date(2026, 11, 15):
            prices.remove(row)
        if edit == "removed_product" and row["source_id"] == "C":
            prices.remove(row)
        if edit == "reclassify" and row["source_id"] == "C":
            row["sub_category_number"] = "0111393"
        if edit == "move" and row["source_id"] == "A":
            row["category"] = "08"
    if edit == "modified":
        values["files"][0][1]["blob_sha"] = "changed"
        prices[1]["price"] = 1.75
    if edit in {"new", "late"}:
        day = "2026-10-01" if edit == "late" else "2026-11-30"
        values["files"].append(file("public", "new.csv", "A", day, "new"))
        prices.append(next(row for row in prices if row["source_id"] == "A" and str(row["date"]) == day).copy())
    if edit == "removed_file":
        values["files"].pop(0)
    if edit == "removed_product":
        values["products"].pop()
    if edit == "reclassify":
        values["products"][-1][1]["coicop_code"] = "0111393"
    if edit == "move":
        values["products"][0] = product("s88", "08", 2, "A", "0111393")
    update(root)
    active = current(root)
    changes = read_json(active / "changes.json")
    assert {code: span["from"] for code, span in changes["refreshed_scopes"].items()} == expected
    if edit == "reclassify":
        assert changes["affected_divisions"] == ["01", "08"]
    reference = tmp_path / "full"
    update(reference, "full")
    assert archive.validate(active)["partitions"] == archive.validate(current(reference))["partitions"]
    with pytest.raises(ValueError, match="preview-only"):
        archive.engine_provider(root, "current", BASE, END)


def test_failed_or_changed_ingestion_preserves_active(tmp_path, catalog):
    values, _, _, mutate, endpoint = catalog
    root = tmp_path / "state"
    first = update(root)["version"]
    mutate.extend([None, lambda: values["files"][0][1].update(blob_sha="unstable")])
    with pytest.raises(ValueError, match="changed during"):
        update(root)
    assert current(root).name == first
    values["runs"].append(("public", dict(id=2, status="failed", finished_at="2026-11-30")))
    with pytest.raises(ValueError, match="unsuccessful ingestion"):
        update(root)
    values["runs"].pop()
    endpoint[0] = "new-endpoint"
    with pytest.raises(ValueError, match="endpoint"):
        update(root)
    assert current(root).name == first


def test_format_one_needs_fresh_baseline_and_cutoff_is_contiguous(tmp_path, catalog):
    _, _, calls, _, _ = catalog
    update(tmp_path, "full")
    old = current(tmp_path)
    assert "ingestion_metadata" not in archive.validate(old)
    update(tmp_path)
    assert calls[-1][1] == date(2026, 10, 1)
    metadata_database = current(tmp_path) / "ingestion.sqlite"
    update(tmp_path, until=date(2026, 12, 4))
    assert calls[-1][1] == date(2026, 12, 1)
    assert metadata_database.samefile(current(tmp_path) / "ingestion.sqlite")
    assert archive.validate(old)["guarantee"] == "full_reconciliation"


def test_preview_engine_equivalence_and_publication_barrier(tmp_path, catalog):
    _, prices, _, _, _ = catalog
    prices.append(prices[0].copy())
    results = []
    for mode in ("full", "change-aware"):
        root = tmp_path / mode
        update(root, mode)
        results.append(root)
    assert_calculation_parity(tmp_path, results, END)


def assert_calculation_parity(tmp_path, roots, cutoff):
    results = []
    for root in roots:
        provider = archive.engine_provider(root, "current", BASE, cutoff, allow_change_aware_preview=True)
        result = engine.reconcile(root, provider, base=BASE, until=cutoff, scratch_mib=16, disk_mib=64)
        results.append(root / "versions" / result["version"])
    for artifact in engine.ARTIFACTS:
        frames = [pd.read_parquet(path / artifact) for path in results]
        keys = ["period_type", "period", "sub_category_number"]
        if artifact.startswith("product"):
            keys.append("key")
        pd.testing.assert_frame_equal(*(frame.sort_values(keys).reset_index(drop=True) for frame in frames),
                                      rtol=1e-12, atol=1e-12)
    hierarchy, weights = inputs()
    leaves = common_basket.leaf_weights(hierarchy, weights)
    summaries = []
    settings = publication_metadata.category_settings({"settings": engine.configuration(BASE)["settings"]})
    context = {"first": "2026-10-01", "last": "2026-11-30", "window_known": False,
               "calculated": None, "wait": 7, "sources": {}, "failures": []}
    for index, path in enumerate(results):
        with closing(sqlite3.connect(tmp_path / f"summary-{index}.sqlite")) as db:
            store = ProductStore(db, 16 * 2**20)
            store.load(sorted((path / "product_prices_month").glob("*.parquet")),
                       first="2026-10", last=BASE, batch_rows=8192, disk_check=lambda: None)
            stats = store.statistics()
            source_groups = read_json(path / "state.json")["coverage"]["sources"]
            _, _, summary = store.comparison(stats, read_items(path, BASE), leaves, "2026-10", BASE, settings, source_groups)
            categories = list(store.categories(stats, context, settings, leaves.set_index("code"), {}))
            summaries.append((summary, categories))
    assert summaries[0] == summaries[1]
    with pytest.raises(ValueError, match="ineligible"):
        publication_metadata.metadata(results[1])


def test_change_aware_checkpoint_survives_failed_activation_and_revalidates(tmp_path, catalog, monkeypatch):
    _, _, calls, _, _ = catalog
    update(tmp_path, "full")
    original = current(tmp_path)
    real = engine.checkpoint

    def fail(path, data):
        if path == tmp_path / "archive" / "current.json":
            raise OSError("activation interrupted")
        return real(path, data)

    with monkeypatch.context() as failure:
        failure.setattr(engine, "checkpoint", fail)
        with pytest.raises(OSError, match="activation interrupted"):
            update(tmp_path)
    assert current(tmp_path) == original
    work = tmp_path / "archive" / ".work"
    assert (work / "ingestion-verified.sqlite").samefile(work / "ingestion-before.sqlite")
    assert not (work / "ingestion-after.sqlite").exists()
    plan_path = work / "plan.json"
    legacy = read_json(plan_path)
    for name, digests in archive.LEGACY_ARCHIVE_INPUTS.items():
        legacy["configuration"]["input_contract"][name] = sorted(digests)[0]
    engine.checkpoint(plan_path, legacy)
    count = len(calls)
    assert update(tmp_path)["rows_transferred"] == 0
    assert len(calls) == count
    archive.maintenance(tmp_path, "rollback", original.name)
    assert current(tmp_path) == original


def test_legacy_generation_requires_rebaseline_and_remains_rollback_capable(tmp_path, catalog):
    update(tmp_path)
    original = current(tmp_path)
    database = original / "ingestion.sqlite"
    database.unlink()
    with closing(sqlite3.connect(database)) as legacy, legacy:
        legacy.execute("CREATE TABLE products (schema TEXT,category TEXT,id TEXT)")
    manifest = read_json(original / "archive.json")
    manifest["ingestion_metadata"].update(format=1, sha256=digest_file(database))
    engine.checkpoint(original / "archive.json", manifest)
    with pytest.raises(ValueError, match="--rebaseline-metadata"):
        update(tmp_path)
    assert current(tmp_path) == original
    newer = archive.update(tmp_path, BASE, END, {"01", "08"}, mode="change-aware",
                           rebaseline_metadata=True, disk_mib=64, scratch_mib=8)
    assert newer["rows_transferred"] > 0
    assert archive.validate(current(tmp_path))["ingestion_metadata"]["format"] == 2
    archive.maintenance(tmp_path, "rollback", original.name)
    assert archive.validate(current(tmp_path))["ingestion_metadata"]["format"] == 1
    with database.open("ab") as stream:
        stream.write(b"corruption")
    with pytest.raises(ValueError, match="checksum"):
        update(tmp_path)


@pytest.mark.parametrize("issue,message", [("running", "Unfinished"), ("failed", "unsuccessful"),
                                           ("material_failure", "Latest material ingestion did not succeed"),
                                           ("permission", "FDW permission")])
def test_live_adapter_checks_schema_availability_and_ingestion_evidence(tmp_path, monkeypatch, issue, message):
    from backend.app.services.index_checkpoints import DiskBudget, MIB

    class Result:
        def __init__(self, rows=()):
            self.rows = rows

        def first(self):
            return next(iter(self.rows), None)

        def partitions(self, _):
            yield self.rows

        def close(self):
            pass

    class Remote:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, statement, params=None):
            sql = str(statement)
            if "s88." in sql and issue == "permission":
                raise PermissionError("FDW permission denied")
            if "finished_at IS NULL" in sql:
                return Result([(1,)] if issue == "running" else [])
            if "ORDER BY started_at" in sql:
                if issue == "material_failure" and "WHERE data_date" not in sql:
                    return Result([("success", "2026-11-30")])
                return Result([("failed", "2026-11-30")])
            return Result()

    monkeypatch.setattr(metadata.pg, "SessionLocal", Remote)
    with pytest.raises((PermissionError, ValueError), match=message):
        metadata.capture(tmp_path / "candidate.sqlite", {"08"}, 1, 8, DiskBudget(tmp_path, 16 * MIB, 0), 8)
