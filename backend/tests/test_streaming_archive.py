from datetime import date

import pandas as pd
import pytest

from backend.app.services import incremental_index as engine
from backend.app.services import observation_archive as archive
from backend.app.services.index_checkpoints import inventory
from scripts.profile_streaming_replay import benchmark
from test_change_aware_archive import assert_calculation_parity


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
