import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.app.services.incremental_index import fingerprints
from scripts import delta_observation_prototype as proto
from scripts.profile_delta_observation_storage import SCHEMA, generate, synthetic_row


def write(path, rows):
    with pq.ParquetWriter(path, SCHEMA) as writer:
        for start in range(0, len(rows), 2048):
            data = [dict(zip(proto.COLUMNS, row)) for row in rows[start:start+2048]]
            writer.write_table(pa.Table.from_pylist(data, schema=SCHEMA))


def assert_equivalent(temp, base, expected, target, result):
    day = synthetic_row(0)[0]
    actual = list(proto.read_result(target, base, SCHEMA, result))
    expected_rows = list(proto.parquet_rows([expected], SCHEMA, 2048))
    assert list(map(proto.row_key, actual)) == list(map(proto.row_key, expected_rows))
    materialized = temp / "test-decoded.parquet"
    write(materialized, actual)
    assert pq.read_schema(materialized).equals(SCHEMA)
    assert fingerprints({("test",): [(day, expected)]}, 2048) == fingerprints(
        {("test",): [(day, materialized)]}, 2048)
    for path in target.glob("*.parquet"):
        assert pq.read_schema(path).equals(SCHEMA)


def test_sparse_changes_in_160000_observations(tmp_path):
    data = tmp_path / "data"
    generate(data)
    base, expected = [data / "base.parquet"], data / "fresh.parquet"
    target = tmp_path / "result"
    result = proto.produce(target, base, proto.parquet_rows([expected], SCHEMA, 2048), SCHEMA, min_free=0)
    assert result["mode"] == "delta" and result["commands"] < 16
    assert not (target / "full.parquet").exists()
    assert_equivalent(tmp_path, base, expected, target, result)


@pytest.mark.parametrize("scenario,wanted", [
    ("reorder", "delta"), ("duplicate", "delta"), ("first", "delta"),
    ("large", "full"), ("same", "base"), ("empty", "empty"),
    ("new_day", "full"), ("late_fallback", "full"),
])
def test_ordered_representation(tmp_path, scenario, wanted):
    original = [synthetic_row(i) for i in range(200)]
    if scenario == "first":
        original[1] = (original[1][0], original[1][1], *original[0][2:])
    rows = list(original)
    if scenario == "reorder":
        rows[:5] = reversed(rows[:5])
    if scenario == "duplicate":
        original.insert(16, original[16])
    if scenario == "first":
        rows[0] = (*rows[0][:3], "Changed first store", *rows[0][4:])
    if scenario == "large":
        rows = [synthetic_row(i) for i in range(1000, 1200)]
    if scenario == "empty":
        rows = []
    if scenario == "late_fallback":
        rows[5:7] = [synthetic_row(989)]
        rows[130:] = [synthetic_row(i) for i in range(1300, 1370)]
    old, expected = tmp_path / "base.parquet", tmp_path / "fresh.parquet"
    write(old, original)
    write(expected, rows)
    base = [] if scenario == "new_day" else [old]
    target = tmp_path / "result"
    seen = []

    def single_pass():
        for ordinal, row in enumerate(rows):
            seen.append(ordinal)
            yield row

    result = proto.produce(target, base, single_pass(), SCHEMA, min_free=0, lookahead=12,
                           delta_limit=4096 if scenario in {"large", "late_fallback"} else 131072)
    assert seen == list(range(len(rows)))
    assert result["mode"] == wanted
    assert result["fallback"] == (scenario in {"large", "late_fallback"})
    if scenario == "late_fallback":
        assert result["commands"] >= 4  # consumed prefix includes both inserts and deletes
    assert_equivalent(tmp_path, base, expected, target, result)


def test_disk_failure_keeps_base_and_no_output(tmp_path):
    old = tmp_path / "base.parquet"
    rows = [synthetic_row(i) for i in range(100)]
    write(old, rows)
    original = old.read_bytes()
    block = {("test",): [(rows[0][0], old)]}
    expected = fingerprints(block, 2048)
    target = tmp_path / "result"
    with pytest.raises(proto.DiskLimit, match="output limit"):
        proto.produce(target, [old], iter(rows), SCHEMA, min_free=0, disk_limit=100)
    assert old.read_bytes() == original
    assert fingerprints(block, 2048) == expected
    assert sorted(tmp_path.iterdir()) == [old]


def test_different_physical_column_order_keeps_field_types(tmp_path):
    rows = [synthetic_row(i) for i in range(4)]
    base, fresh = tmp_path / "old.parquet", tmp_path / "fresh.parquet"
    write(base, rows)
    write(fresh, rows[1:])
    table = pq.read_table(fresh).select(list(reversed(proto.COLUMNS)))
    pq.write_table(table, fresh)
    schema = proto.parquet_schema([fresh])
    target = tmp_path / "result"
    result = proto.produce(target, [base], proto.parquet_rows([fresh], schema, 2048), schema, min_free=0)
    assert result["mode"] == "delta"
    assert_equivalent(tmp_path, [base], fresh, target, result)
