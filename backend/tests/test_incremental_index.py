from datetime import date, timedelta
import json
import os
from pathlib import Path
import shutil

import pandas as pd
import pytest

from backend.app.engine import bounded_product_index, product_index
from backend.app.services import incremental_index as incremental
from backend.app.services.index_checkpoints import DiskBudget, MIB, usage

BASE = "2026-11"


def observations(until):
    start = date(2026, 10, 1)
    rows = []
    for offset in range((until - start).days + 1):
        day = start + timedelta(days=offset)
        for source, item, name, series in (
            ("01", "0111393", "Pirinç 500 g", "shop"),
            ("08", "0111393", "Pirinç 1 kg", "remote"),
            ("08", "0831001", "Phone", "remote"),
            ("08", "0111393", "Sparse", "monthly"),
        ):
            if series == "monthly" and day.day not in (2, 21):
                continue
            rows.append(dict(group=source, date=day, price=10 + day.month, product_name=name,
                             source_id=series, store=series, category=source,
                             sub_category_number=item, in_index=True))
    return pd.DataFrame(rows)


def snapshot(rows, stage):
    stage.mkdir()
    for (source, item, day), frame in rows.groupby(["group", "sub_category_number", "date"]):
        target = stage / f"source-{source}" / item[:2] / day.isoformat() / "part.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            frame = pd.concat([pd.read_parquet(target), frame.drop(columns="group")], ignore_index=True)
        frame.drop(columns="group", errors="ignore").to_parquet(target, index=False)
    return stage


def prepare(snapshot):
    def copy(stage, budget):
        shutil.copytree(snapshot, stage, dirs_exist_ok=True)
        budget()
        return {code: {"status": "ok"} for code in ("01", "08")}, 0
    return copy


def run(root, stage, until, **kwargs):
    return incremental.reconcile(root, prepare(stage), base=BASE, until=until,
                                 scratch_mib=16, disk_mib=64, **kwargs)


def assert_full(root, stage, version, work):
    for division in ("01", "08"):
        files = sorted((part for key, parts in incremental.files_for(stage).items() if key[-1] == division
                        for part in parts), key=lambda part: part[0])
        if not files:
            continue
        work.mkdir(exist_ok=True)
        bounded_product_index.build(work, incremental.UNIT, out_dir=work, divisions=[division], input_files=files,
                                    settings=product_index.Settings(reference=BASE, periods=("month",)))
        for artifact in incremental.ARTIFACTS:
            path = Path(artifact) / f"division={division}.parquet"
            expected = pd.read_parquet(work / path)
            actual = pd.read_parquet(root / "versions" / version / path)
            keys = ["period_type", "period", "sub_category_number"]
            if artifact == "product_prices_month":
                keys.append("key")
            pd.testing.assert_frame_equal(expected.sort_values(keys).reset_index(drop=True),
                                          actual.sort_values(keys).reset_index(drop=True), rtol=1e-12, atol=1e-12)


def test_incremental_lifecycle_matches_full(tmp_path):
    nov = date(2026, 11, 29)
    root = tmp_path / "state"
    rows = observations(nov)
    original = snapshot(rows, tmp_path / "initial")
    initial = run(root, original, nov)
    assert set(initial["calculated"]) == {"01", "08"}
    assert_full(root, original, initial["version"], tmp_path / "full-initial")
    unchanged = run(root, original, nov)
    assert unchanged["status"] == "unchanged"
    assert unchanged["version"] == initial["version"] and not unchanged["calculated"]

    dec = date(2026, 12, 2)
    daily_rows = observations(date(2026, 11, 30))
    next_day = snapshot(daily_rows, tmp_path / "next-day")
    daily = run(root, next_day, date(2026, 11, 30))
    assert_full(root, next_day, daily["version"], tmp_path / "full-next-day")
    rows = observations(dec)
    next_month = snapshot(rows, tmp_path / "next")
    latest = run(root, next_month, dec)
    assert_full(root, next_month, latest["version"], tmp_path / "full-next")

    october = rows.date.eq(date(2026, 10, 2))
    rows.loc[october & rows.product_name.eq("Pirinç 500 g"), "price"] = 17
    rows = rows.loc[~(october & rows.product_name.eq("Pirinç 1 kg"))].copy()
    added = rows.loc[october & rows.product_name.eq("Pirinç 500 g")].copy()
    added["product_name"] = "Pirinç 1 kg"  # new historical same-source package collision
    added["price"] = 35
    # Cross the median source-frequency threshold over the whole history.
    cadence = pd.concat([rows.loc[october & rows.source_id.eq("monthly")].assign(date=date(2026, month, day))
                         for month in (10, 11) for day in (3, 4, 5)], ignore_index=True)
    corrected = snapshot(pd.concat([rows, added, cadence]), tmp_path / "corrected")
    correction = run(root, corrected, dec)
    assert set(correction["calculated"]) == {"01"}
    state = json.loads((root / "versions" / correction["version"] / "state.json").read_text())
    assert "monthly" not in state["divisions"]["01"]["monthly_sources"]
    assert_full(root, corrected, correction["version"], tmp_path / "full-corrected")

    rows.loc[rows.product_name.eq("Pirinç 1 kg"), "sub_category_number"] = "0831001"
    reclassified = snapshot(rows, tmp_path / "reclassified")
    result = run(root, reclassified, dec)
    assert set(result["calculated"]) == {"01", "08"}
    assert_full(root, reclassified, result["version"], tmp_path / "full-reclassified")


def test_interruption_disk_budget_and_lock_keep_current_version(tmp_path, monkeypatch):
    until = date(2026, 11, 29)
    root = tmp_path / "state"
    source = snapshot(observations(until), tmp_path / "source")
    initial = run(root, source, until)
    pointer = root / "current.json"
    with incremental.exclusive(root), pytest.raises(RuntimeError, match="state lock"):
        run(root, source, until)
    with pytest.raises(OSError, match="disk budget"):
        incremental.reconcile(root, prepare(source), base=BASE, until=until, scratch_mib=16, disk_mib=1, force=True)
    with monkeypatch.context() as patch:
        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt
        patch.setattr(bounded_product_index, "build", interrupted)
        with pytest.raises(KeyboardInterrupt):
            run(root, source, until, force=True)
    assert json.loads(pointer.read_text())["version"] == initial["version"]
    pending = root / ".pending"
    pending.mkdir(exist_ok=True)
    abandoned = "a" * 32
    (pending / "candidate-id").write_text(abandoned, encoding="ascii")
    orphan = root / "versions" / abandoned
    orphan.mkdir()
    assert run(root, source, until)["status"] == "unchanged"
    assert not pending.exists() and not orphan.exists()


def test_verified_empty_source_snapshot_removes_all_previous_artifacts(tmp_path):
    until = date(2026, 11, 29)
    root = tmp_path / "state"
    source = snapshot(observations(until), tmp_path / "source")
    initial = run(root, source, until)
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "extraction.json").write_text(json.dumps({
        "base": BASE, "from": "2026-10-01", "until": str(until),
        "source_groups": {code: {"status": "no_classified_prices", "classified_observations": 0, "staged_bytes": 0}
                          for code in ("01", "08")},
    }))
    prepared = incremental.staged_snapshot(empty, BASE, until, 128, None, False)
    result = incremental.reconcile(root, prepared, base=BASE, until=until, scratch_mib=16, disk_mib=64)
    assert initial["version"] != result["version"]
    assert not list((root / "versions" / result["version"]).rglob("*.parquet"))
    assert list((root / "versions" / initial["version"]).rglob("*.parquet"))


def test_disk_accounting_hard_links_and_filesystem_floor(tmp_path):
    root = tmp_path / "state"
    original = root / "versions" / "data"
    linked = root / ".pending" / "data"
    original.parent.mkdir(parents=True)
    linked.parent.mkdir()
    original.write_bytes(b"x" * MIB)
    os.link(original, linked)
    charged = usage((original.parent, linked.parent))
    assert charged["versions"] >= MIB
    assert charged[".pending"] < MIB
    available = shutil.disk_usage(root).free
    budget = DiskBudget(root, 64 * MIB, available + MIB)
    with pytest.raises(OSError, match="filesystem_free_bytes - additional_bytes < minimum_free_bytes"):
        budget()


def test_extraction_budget_failure_reports_measured_condition(tmp_path):
    root = tmp_path / "state"

    def oversized(stage, disk):
        (stage / "oversized").write_bytes(b"x" * (2 * MIB))
        disk()
        raise AssertionError("oversized input was accepted")

    with pytest.raises(OSError, match=r"allocated_bytes \+ additional_bytes > budget_bytes.*filesystem_free_bytes"):
        incremental.reconcile(root, oversized, base=BASE, until=date(2026, 11, 30), disk_mib=1)
    assert not (root / "current.json").exists()
    assert not (root / ".pending" / "extraction.json").exists()


@pytest.mark.parametrize("corrupt_checkpoint", [False, True])
def test_sealed_snapshot_and_completed_division_survive_calculation_failure(tmp_path, monkeypatch, corrupt_checkpoint):
    until = date(2026, 11, 29)
    source = snapshot(observations(until), tmp_path / "source")
    root = tmp_path / "state"
    capture = prepare(source)
    captures, divisions = [], []
    build = bounded_product_index.build

    def provider(stage, budget):
        captures.append(stage)
        return capture(stage, budget)

    provider.checkpoint_identity = {"kind": "test", "sources": ["01", "08"]}

    def interrupt(*args, **kwargs):
        division = kwargs["divisions"][0]
        divisions.append(division)
        if len(divisions) == 2:
            with (args[0] / "scratch-simulation").open("wb") as stream:
                for _ in range(8):
                    stream.write(b"x" * MIB)
            kwargs["check_disk"](True)
        return build(*args, **kwargs)

    monkeypatch.setattr(bounded_product_index, "build", interrupt)
    options = dict(base=BASE, until=until, scratch_mib=16, disk_mib=8)
    with pytest.raises(OSError, match=r'disk budget exceeded.*"division": "08".*"phase": "calculation"'):
        incremental.reconcile(root, provider, **options)
    assert not (root / "current.json").exists()
    assert (root / ".pending" / "extraction.json").is_file()
    saved = root / ".pending" / "divisions" / "01"
    assert (saved / "result.json").is_file()
    if corrupt_checkpoint:
        (saved / "item_index_month" / "division=01.parquet").write_bytes(b"corrupt")
    result = incremental.reconcile(root, provider, **options)
    assert len(captures) == 1
    assert divisions == (["01", "08", "01", "08"] if corrupt_checkpoint else ["01", "08", "08"])
    assert result["reused_calculation_checkpoints"] == ([] if corrupt_checkpoint else ["01"])
    assert_full(root, source, result["version"], tmp_path / "full")


def test_postgres_partial_extraction_is_revalidated_and_retention_keeps_active(tmp_path, monkeypatch):
    from backend.app.services import postgres_index

    until = date(2026, 11, 30)
    root = tmp_path / "state"
    calls = []
    interrupted = True
    change = False

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, *_):
            return None

    def extract(db, period, sources, cutoff, cache, batch_rows, entries, metadata):
        code, = sources
        calls.append((code, str(period)))
        if interrupted and code == "02":
            raise RuntimeError("connection interrupted")
        if change and code == "02":
            return
        day = period.start_time.date().replace(day=2)
        frame = pd.DataFrame([dict(date=day, product_name=f"Product {code}", price=12.0 if change else 10.0,
                                   source_id=code, store=code, category=code, sub_category_number="0111393",
                                   in_index=True)])
        yield frame
        yield frame

    monkeypatch.setattr(postgres_index, "SessionLocal", Session)
    monkeypatch.setattr(postgres_index, "extract_month", extract)
    sources = {f"{number:02d}" for number in range(1, 14)}
    config = dict(base=BASE, until=until, scratch_mib=8, disk_mib=64, keep_versions=1)
    provider = incremental.postgres_snapshot(BASE, until, sources, 30, 8192, 8)
    with pytest.raises(RuntimeError, match="connection interrupted"):
        incremental.reconcile(root, provider, **config)
    assert (root / ".pending" / "captures" / "01-2026-10" / "partition.json").is_file()
    assert not (root / ".pending" / "extraction.json").exists()
    interrupted = False
    first = incremental.reconcile(root, provider, **config)
    assert calls.count(("01", "2026-10")) == 2  # fresh transaction revalidated the old checkpoint
    assert first["database_rows_extracted"] == 52
    current = root / "versions" / first["version"]
    assert incremental.read_json(current / "state.json")["coverage"]["scope"] == "all_source_groups"
    assert len(list((current / "inputs" / "source-01" / "01" / "2026-10-02").glob("*.parquet"))) == 1
    change = True
    second = incremental.reconcile(root, provider, **config)
    next_version = root / "versions" / second["version"]
    assert incremental.read_json(root / "current.json")["version"] == second["version"]
    assert not (next_version / "inputs" / "source-02").exists()
    assert not current.exists()
