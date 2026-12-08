from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backend.app.services import incremental_index as engine, observation_archive as archive, publish_inflation
from backend.app.services.index_checkpoints import read_json
from backend.app.engine.publication_metadata import resolve_version


BASE = "2026-11"
START = date(2026, 11, 30)
SOURCES = {"01", "08"}
KEYS = ["period_type", "period", "sub_category_number", "key"]


def row(day, code="01", item="0111393", price=10.0, name="Rice 1 kg"):
    return dict(date=date.fromisoformat(day), category=code, sub_category_number=item, price=price,
                product_name=name, store=code, source_id=code, in_index=True)


@pytest.fixture()
def feed(monkeypatch):
    values = [row("2026-10-02"), row("2026-10-02"), row("2026-11-15", price=11.0),
              row("2026-11-29", price=12.0), row("2026-10-02", "08"), row("2026-11-29", "08")]
    calls = []
    failures = []

    def provider(base, until, sources, timeout, batch_rows, scratch_mib, *, since):
        def capture(stage, disk, *_):
            if failures:
                raise RuntimeError("source interruption")
            rows = [item for item in values if item["category"] in sources and (since is None or item["date"] >= since)
                    and item["date"] <= until]
            calls.append((since, len(rows)))
            counts = {code: 0 for code in sources}
            for idx, item in enumerate(rows):
                path = (stage / f"source-{item['category']}" / item["sub_category_number"][:2] /
                        str(item["date"]) / f"{idx:05d}.parquet")
                path.parent.mkdir(parents=True, exist_ok=True)
                pd.DataFrame([item]).to_parquet(path, index=False)
                counts[item["category"]] += 1
                disk()
            return {code: {"status": "ok" if counts[code] else "no_classified_prices"} for code in sources}, len(rows), {}

        capture.checkpoint_identity = {"endpoint": "fixture"}
        return capture

    monkeypatch.setattr(engine, "postgres_snapshot", provider)
    return values, calls, failures


def update(root, mode="full", **kw):
    return archive.update(root, BASE, START, SOURCES, mode=mode, disk_mib=64, scratch_mib=8, **kw)


def current(root):
    return resolve_version(root / "archive")


def calculate(root):
    return engine.reconcile(root, archive.engine_provider(root, "current", BASE, START), base=BASE, until=START,
                            disk_mib=64, scratch_mib=8)["version"]


def test_recent_edits_deletions_and_reclassification_match_full_then_bootstrap(tmp_path, feed):
    rows, calls, _ = feed
    root = tmp_path / "rolling"
    first = update(root)
    seed = current(root)
    original = next((seed / "inputs" / "source-01" / "01" / "2026-10-02").glob("*.parquet"))
    rows[:] = [item for item in rows if not (item["date"].day == 29 and item["category"] == "01")]
    rows.append(row("2026-11-30", item="0812002", price=16.0625000001, name="Updated new identity"))
    rows.append(row("2026-11-28", price=12.2))
    recent = update(root, "recent", recent_days=7)
    active = current(root)
    assert calls[-1][0] == date(2026, 11, 24) and recent["rows_transferred"] < first["rows_transferred"]
    assert original.samefile(active / original.relative_to(seed))
    changes = read_json(active / "changes.json")
    assert changes["affected_divisions"] == ["01", "08"]
    assert changes["deleted_partitions"] == ["01/2026-11-29/01"]
    assert changes["row_changes"] is None and changes["cursor"] is None
    with pytest.raises(ValueError, match="preview-only"):
        calculate(root)
    reference = tmp_path / "full"
    update(reference)
    assert archive.validate(active)["partitions"] == archive.validate(current(reference))["partitions"]
    # A full audit promotes the guarantee while reusing identical history.
    update(root)
    observed, expected = calculate(root), calculate(reference)
    for kind in engine.ARTIFACTS:
        path = Path(kind)
        left = pd.read_parquet(root / "versions" / observed / path)
        right = pd.read_parquet(reference / "versions" / expected / path)
        keys = KEYS if kind.startswith("product") else KEYS[:-1]
        pd.testing.assert_frame_equal(left.sort_values(keys).reset_index(drop=True),
                                      right.sort_values(keys).reset_index(drop=True), rtol=1e-12, atol=1e-12)
    published = []
    for path, version in ((root, observed), (reference, expected)):
        output = path / "published"
        publish_inflation.publish(path / "versions" / version, output, allow_partial=True, scratch_mib=16, disk_mib=64)
        published.append(resolve_version(output))
    comparison = "preliminary/2026-11/summary.json"
    assert read_json(published[0] / comparison) == read_json(published[1] / comparison)
    left, right = [read_json(path / "category-inflation.json") for path in published]
    for payload in (left, right):
        for group in payload.values():
            for period in group["historical_series"]:
                period.pop("last_calculated_at")
    assert left == right
    clone = tmp_path / "bootstrap"
    seed_engine = reference / "versions" / expected
    assert update(clone, "bootstrap", bootstrap=seed_engine)["rows_transferred"] == 0
    assert archive.validate(current(clone))["partitions"] == archive.validate(current(reference))["partitions"]
    with pytest.raises(ValueError, match="same verified endpoint"):
        update(clone, "recent", recent_days=7)
    with pytest.raises(ValueError, match="scope"):
        archive.update(tmp_path / "wrong", BASE, START, {"01"}, mode="bootstrap", bootstrap=seed_engine)


def test_failed_activation_recovery_corruption_gc_and_exact_mode(tmp_path, feed, monkeypatch):
    _, calls, failures = feed
    root = tmp_path / "state"
    first = update(root)["version"]
    failures.append(True)
    with pytest.raises(RuntimeError, match="source interruption"):
        update(root)
    assert current(root).name == first
    failures.clear()
    real = engine.checkpoint

    def fail_pointer(path, data):
        if path == root / "archive" / "current.json":
            raise OSError("interrupted pointer")
        return real(path, data)

    with monkeypatch.context() as failing:
        failing.setattr(engine, "checkpoint", fail_pointer)
        with pytest.raises(OSError, match="interrupted pointer"):
            update(root)
    assert current(root).name == first
    total_calls = len(calls)
    second = update(root)
    assert len(calls) == total_calls and second["rows_transferred"] == 0
    assert second["rewritten_partitions"] == 0
    assert len(list((root / "archive" / "versions").iterdir())) == 2
    old = current(root)
    (old / "changes.json").write_text("{}", encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        update(root, "recent", recent_days=3)
    recovered = update(root)
    assert read_json(current(root) / "changes.json")["invalidation"] == "all_divisions_after_corrupt_baseline"
    with pytest.raises(ValueError, match="Exact incremental extraction is disabled"):
        update(root, "exact")
    assert current(root).name == recovered["version"]


def test_recent_preserves_unchecked_history_and_refuses_gap(tmp_path, feed):
    rows, _, _ = feed
    root = tmp_path / "state"
    update(root)
    rows[0] = row("2026-10-02", price=999.0)
    update(root, "recent", recent_days=3)
    before = archive.validate(current(root))
    with pytest.raises(ValueError, match="unqueried days"):
        archive.update(root, BASE, date(2026, 12, 10), SOURCES, mode="recent", recent_days=2)
    update(root)
    assert before["partitions"]["01/2026-10-02/01"] != archive.validate(current(root))["partitions"]["01/2026-10-02/01"]


def test_extractor_bounds_public_and_fdw_source_queries(monkeypatch):
    from backend.app.services import postgres_index

    calls = []

    def public(db, query, params, batch):
        calls.append(("public", params))
        return iter(())

    def foreign(db, schema, params, *args):
        calls.append((schema, params))
        return iter(())

    monkeypatch.setattr(postgres_index, "streamed_frames", public)
    monkeypatch.setattr(postgres_index, "extract_foreign_chunk", foreign)
    cutoff = date(2026, 11, 15)
    since = date(2026, 11, 5)
    for code in ("01", "08"):
        list(postgres_index.extract_month(None, pd.Period(BASE), [code], cutoff, {}, since=since))
    assert [entry[1]["start"] for entry in calls] == [since, since, date(2026, 11, 12)]
    assert all(params["end"] <= date(2026, 11, 16) for _, params in calls)


def test_archive_disk_floor_and_reader_lock_preserve_active(tmp_path, feed):
    root = tmp_path / "state"
    first = update(root)["version"]
    with engine.exclusive(root), pytest.raises(RuntimeError, match="state lock"):
        update(root, "recent", recent_days=3)
    with pytest.raises(OSError, match="minimum_free_bytes"):
        update(root, "recent", recent_days=3, min_free_mib=10**9)
    assert current(root).name == first


def test_crash_after_commit_and_explicit_rollback(tmp_path, feed, monkeypatch):
    root = tmp_path / "state"
    first = update(root)["version"]
    checkpoint = engine.checkpoint

    def crash_after_pointer(path, payload):
        checkpoint(path, payload)
        if path == root / "archive" / "current.json":
            raise KeyboardInterrupt

    with monkeypatch.context() as interrupted:
        interrupted.setattr(engine, "checkpoint", crash_after_pointer)
        with pytest.raises(KeyboardInterrupt):
            update(root)
    committed = current(root)
    assert committed.name != first and archive.validate(committed)["cursor"] is None
    archive.maintenance(root, "rollback", first)
    assert current(root).name == first
    archive.maintenance(root, "gc", 2)
    assert committed.is_dir()
    part = next((committed / "inputs").rglob("*.parquet"))
    part.unlink()
    part.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="checksum"):
        archive.maintenance(root, "rollback", committed.name)
    assert current(root).name == first
