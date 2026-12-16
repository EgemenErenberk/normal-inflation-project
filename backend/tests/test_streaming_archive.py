from datetime import date

import pandas as pd
import pyarrow.parquet as pq
import pytest

from backend.app.services import incremental_index as engine
from backend.app.services import observation_archive as archive
from backend.app.services import postgres_index as pg
from backend.app.services.index_checkpoints import DiskBudget, MIB, inventory
from backend.app.services.retention_contract import COMPATIBILITY_FIX, DAILY_RETENTION, PHASE_410
from scripts.profile_streaming_replay import benchmark
from test_change_aware_archive import assert_calculation_parity


def test_level_six_preserves_order_and_only_compacts_fragmented_days(tmp_path, monkeypatch):
    day = date(2026, 11, 12)
    row = dict(date=day, category="08", price=5., product_name="Item", source_id="store",
               store="store", sub_category_number="0812002", in_index=True)
    paths = {}
    for label, level in (("default", None), ("level6", archive.ARCHIVE_COMPRESSION_LEVEL)):
        stage = tmp_path / label
        pg.stage_batch(pd.DataFrame([row, row]), stage / "source-08", 0, {"0812002"},
                       compression="zstd", compression_level=level)
        pg.stage_batch(pd.DataFrame([dict(row, price=3.5)]), stage / "source-08", 1, {"0812002"},
                       compression="zstd", compression_level=level)
        pg.stage_batch(pd.DataFrame([dict(row, date=day.replace(day=13))]), stage / "source-08", 2, {"0812002"},
                       compression="zstd", compression_level=level)
        paths[label] = stage

    stage = paths["level6"]
    singleton = next(stage.glob("source-08/08/2026-11-13/*.parquet"))
    singleton_before = singleton.stat()
    before = engine.fingerprints(archive.daily_parts(paths["default"]), 2)
    actual_writer = pq.ParquetWriter
    levels = []

    def writer(*args, **kwargs):
        levels.append(kwargs["compression_level"])
        return actual_writer(*args, **kwargs)

    monkeypatch.setattr(engine.pq, "ParquetWriter", writer)
    disk = DiskBudget(tmp_path, 32 * MIB, 0)
    engine.compact_days(stage, 2, disk, set(), compression_level=archive.ARCHIVE_COMPRESSION_LEVEL)
    assert levels == []
    assert engine.fingerprints(archive.daily_parts(stage), 2) == before
    engine.compact_days(stage, 4, disk, set(), compression_level=archive.ARCHIVE_COMPRESSION_LEVEL)
    assert levels == [6]
    assert singleton.stat().st_ino == singleton_before.st_ino
    assert engine.fingerprints(archive.daily_parts(stage), 2) == before


def test_previous_compression_contract_is_compatible_without_relaxing_other_inputs():
    current = engine.configuration("2026-11")
    prior = current | {"input_contract": current["input_contract"] | {
        name: sorted(digests)[0] for name, digests in engine.PRE_COMPRESSION_INPUTS.items()
    }}
    assert archive.compatible_archive_config(prior, current)
    assert engine.compatible_compression_config(prior, current)
    prior["input_contract"]["product_index.py"] = "changed"
    assert not archive.compatible_archive_config(prior, current)


@pytest.mark.parametrize("baseline", sorted(PHASE_410 | DAILY_RETENTION))
def test_retention_contract_only_accepts_reviewed_source_identities(baseline):
    name = "incremental_index.py"
    current = engine.configuration("2026-11")
    assert current["input_contract"][name] in COMPATIBILITY_FIX
    prior = current | {"input_contract": current["input_contract"] | {name: baseline}}
    deployed = current | {"input_contract": current["input_contract"] | {name: sorted(DAILY_RETENTION)[0]}}
    unknown = current | {"input_contract": current["input_contract"] | {name: "0" * 64}}
    for compatible in (engine.compatible_compression_config, archive.compatible_archive_config):
        assert compatible(prior, current)
        if baseline in PHASE_410:
            assert compatible(prior, deployed)
        assert not compatible(unknown, current)
        assert not compatible(prior, unknown)
        assert not compatible(current, prior)
        assert not compatible(prior | {"settings": prior["settings"] | {"reference": "2026-12"}}, current)
        assert not compatible(prior | {"methodology": "unreviewed"}, current)
        assert not compatible(prior | {"input_contract": prior["input_contract"] | {"product_index.py": "changed"}},
                              current)


def test_chunk_reuse_before_interruption_and_full_reconciliation(tmp_path):
    result = benchmark(tmp_path, 2, exercise_budget_retry=True)
    assert result["full_reconciliation_parity"]
    assert result["interrupted_reused_links"] > 0
    assert result["stages"]["interrupted"]["query_calls"] == 9
    assert result["stages"]["retry"]["query_calls"] == result["stages"]["independent_full"]["query_calls"]
    assert result["retry_result"]["deleted_partitions"] == 1
    assert result["retry_result"]["rewritten_partitions"] == 23
    assert result["retry_result"]["reused_partitions"] == 120
    assert_calculation_parity(tmp_path, [tmp_path / "reference", tmp_path / "trial"], date(2026, 12, 11))


@pytest.mark.parametrize("changed", ["none", "checksum", "logical", "price"])
def test_daily_fingerprint_and_integrity(tmp_path, changed):
    previous = tmp_path / "version"
    part = tmp_path / "part"
    day = date(2026, 10, 2)
    relative = f"source-07/07/{day}/00.parquet"
    old = previous / "inputs" / relative
    fresh = part / relative
    row = dict(date=day, category="07", price=5., product_name="Item", source_id="store",
               store="store", sub_category_number="0711101", in_index=True)
    for path in (old, fresh):
        path.parent.mkdir(parents=True)
        pd.DataFrame([row, row]).to_parquet(path, index=False)
    files = archive.daily_parts(previous / "inputs")
    fingerprints = engine.fingerprints(files, 2)
    monthly = engine.fingerprints(engine.files_for(previous / "inputs"), 2)
    assert fingerprints.keys().isdisjoint(monthly.keys())
    prior = {"partitions": fingerprints, "files": inventory(previous / "inputs")}
    if changed == "checksum":
        old.write_bytes(old.read_bytes() + b"corrupt")
        with pytest.raises(ValueError, match="checksum mismatch"):
            archive.daily_reconciler(previous, prior, 2)(part, day, day.replace(day=3))
    elif changed == "logical":
        pd.DataFrame([row]).to_parquet(old, index=False)
        prior["files"] = inventory(previous / "inputs")
        with pytest.raises(ValueError, match="logical fingerprint mismatch"):
            archive.daily_reconciler(previous, prior, 2)(part, day, day.replace(day=3))
    else:
        if changed == "price":
            pd.DataFrame([row, dict(row, price=5.5)]).to_parquet(fresh, index=False)
        reconcile = archive.daily_reconciler(previous, prior, 2)
        assert reconcile(part, date(2026, 10, 1), day) == set()
        assert not old.samefile(fresh)
        reconcile(part, day, day.replace(day=3))
        assert old.samefile(fresh) == (changed == "none")
    assert len(pd.read_parquet(fresh)) == 2
