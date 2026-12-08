from datetime import date
from hashlib import sha256
import subprocess

import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.engine import product_index as pi
from backend.app.services import incremental_index as incremental, migrate_compact_checkpoints as migration
from backend.app.services.index_checkpoints import inventory, read_json
from scripts.profile_index_baseline import load_baseline
from test_incremental_index import assert_full, observations, prepare, snapshot


def test_migrate_validated_phase41_clone_and_reject_corruption(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    with incremental.exclusive(source):
        pending = source / ".pending"
        staged = pending / "extract" / "source-08" / "08" / "2026-11-30"
        staged.mkdir(parents=True)
        pq.write_table(pa.table({name: [None] for name in pi.READ_COLUMNS}), staged / "part.parquet")
        division = pending / "divisions" / "08"
        output = division / "item_index_month" / "division=08.parquet"
        output.parent.mkdir(parents=True)
        pq.write_table(pa.table({name: [None] for name in pi.ITEM_COLUMNS}), output)
        signatures = {"08/2026-11/08": {"rows": 1, "sha256": "logical hash"}}
        incremental.checkpoint(division / "result.json", {
            "inputs": signatures, "files": inventory(division),
        })
        incremental.checkpoint(pending / "extraction.json", {
            "files": inventory(pending / "extract"), "fingerprints": signatures, "sources": {"08": {"status": "ok"}},
        })
        config = incremental.configuration("2026-11")
        baseline = subprocess.check_output(["git", "show", f"{migration.BASELINE}:{migration.ENGINE_PATH}"])
        config["input_contract"]["bounded_product_index.py"] = sha256(baseline).hexdigest()
        incremental.checkpoint(pending / "plan.json", {"format": 1, "configuration": config,
                               "provider": {"kind": "postgres", "sources": ["08"]},
                               "window": {"base": "2026-11", "from": "2026-10-01", "until": "2026-11-30"}})
    target = tmp_path / "clone"
    assert migration.migrate(source, target)["divisions"] == ["08"]
    assert read_json(pending / "plan.json")["configuration"] == config
    assert read_json(target / ".pending" / "plan.json")["configuration"] == incremental.configuration("2026-11")
    assert output.samefile(target / output.relative_to(source))
    output.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Invalid division checkpoint 08"):
        migration.migrate(source, tmp_path / "must-not-activate")
    assert not (tmp_path / "must-not-activate").exists()


def test_resume_compact_engine_after_cloning_legacy_completed_division(tmp_path, monkeypatch):
    until = date(2026, 11, 30)
    rows = observations(until)
    stage = snapshot(rows.loc[rows.date.map(lambda value: value.day in (2, 21))], tmp_path / "stage")
    original = tmp_path / "original"
    baseline = load_baseline("engine", "bounded_product_index", migration.BASELINE)
    baseline_code = subprocess.check_output(["git", "show", f"{migration.BASELINE}:{migration.ENGINE_PATH}"])
    configuration = incremental.configuration
    capture = prepare(stage)

    def legacy_config(month):
        config = configuration(month)
        config["input_contract"]["bounded_product_index.py"] = sha256(baseline_code).hexdigest()
        return config

    def stop_in_second_division(*args, **kwargs):
        if kwargs["divisions"] == ["08"]:
            raise KeyboardInterrupt
        return baseline.build(*args, **kwargs)

    capture.checkpoint_identity = {"kind": "test", "sources": ["01", "08"]}
    options = dict(base="2026-11", until=until, scratch_mib=8, disk_mib=32)
    with monkeypatch.context() as legacy:
        legacy.setattr(incremental, "configuration", legacy_config)
        legacy.setattr(incremental.bounded, "build", stop_in_second_division)
        with pytest.raises(KeyboardInterrupt):
            incremental.reconcile(original, capture, **options)
    clone = tmp_path / "clone"
    assert migration.migrate(original, clone)["divisions"] == ["01"]

    def unexpected_extraction(*_):
        raise AssertionError("A verified sealed extraction must be reused")

    unexpected_extraction.checkpoint_identity = capture.checkpoint_identity
    result = incremental.reconcile(clone, unexpected_extraction, **options)
    assert result["reused_calculation_checkpoints"] == ["01"]
    assert list(result["calculated"]) == ["08"]
    assert_full(clone, stage, result["version"], tmp_path / "full")
    assert (original / ".pending" / "divisions" / "01" / "result.json").is_file()
