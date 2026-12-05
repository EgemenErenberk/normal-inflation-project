from collections import OrderedDict, namedtuple
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
import json
import sys

import pandas as pd
import pytest
from sqlalchemy.exc import SQLAlchemyError

from backend.app.engine import product_index
from backend.app.services import postgres_index as pipeline

Product = namedtuple("Product", "raw_product_id product_name source_id sub_category_number")


class Cursor:
    def __init__(self, rows, columns):
        self.rows = rows
        self.columns = columns
        self.closed = False

    def keys(self):
        return self.columns

    def partitions(self, size):
        for start in range(0, len(self.rows), size):
            yield self.rows[start:start + size]

    def close(self):
        self.closed = True


class Database:
    def __init__(self, rows=(), fail=False):
        self.rows = rows
        self.fail = fail
        self.cursors = []
        self.lookups = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        assert all(cursor.closed for cursor in self.cursors)

    def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM s88.raw_prices" in sql:
            assert statement.get_execution_options()["yield_per"] == 2
            if self.fail and params["start"] >= date(2026, 3, 1):
                raise SQLAlchemyError("fixture failure")
            rows = [row for row in self.rows if params["start"] <= row[1] < params["end"]]
            cursor = Cursor(rows, ["raw_product_id", "date", "price"])
            self.cursors.append(cursor)
            return cursor
        if "FROM s88.raw_products" in sql:
            self.lookups.extend(params["ids"])
            return [Product(i, f"Example {i}", f"source-{i % 3}",
                            {1: "0811001", 2: "0511001", 3: "1311001", 4: "0511001"}[i])
                    for i in params["ids"] if i != 99]
        assert "READ ONLY" in sql or "statement_timeout" in sql


def test_streaming_bounds_batches_cache_and_closes_on_interrupt():
    day = date(2026, 2, 1)
    rows = [(i, day, Decimal("120.25")) for i in [1, 1, 2, 99, 3, 1]]
    db = Database(rows)
    cache = OrderedDict()
    options = {"code": "08", "start": day, "end": day + timedelta(days=1)}
    generator = pipeline.extract_foreign_chunk(db, "s88", options, cache, 2, 1)
    first = next(generator)
    assert first.price.tolist() == [120.25, 120.25]
    generator.close()
    assert db.cursors[0].closed
    batches = list(pipeline.extract_foreign_chunk(db, "s88", options, cache, 2, 1))
    assert [len(frame) for frame in batches] == [2, 1, 2]
    assert list(cache) == [1]
    assert db.lookups.count(1) == 2
    assert sum(len(frame) for frame in pipeline.extract_foreign_chunk(Database(), "s88", options, OrderedDict(), 2, 0)) == 0


def test_disk_metadata_prevents_repeated_fdw_lookups_after_eviction(tmp_path):
    day = date(2026, 2, 1)
    ids = [1, 2, 3, 99, 1, 2, 3, 99]
    database = Database([(identifier, day, 100) for identifier in ids])
    options = {"code": "08", "start": day, "end": day + timedelta(days=1)}
    with closing(pipeline.metadata_store(tmp_path / "test.sqlite")) as store:
        result = list(pipeline.extract_foreign_chunk(database, "s88", options, OrderedDict(), 2, 1, store))
    assert database.lookups == [1, 2, 3, 99]
    assert sum(map(len, result)) == 6


def test_multipart_cross_category_outputs_match_original_daily_layout(tmp_path):
    day = date(2026, 2, 1)
    days = [day + timedelta(days=i) for i in range(64)]
    data = [(i, current, Decimal(str(price)))
            for current in days for i in [1, 2, 3, 4, 1]
            for price in [100 if current.month == 2 else (250 if i == 3 else 115)]]
    db = Database(data)
    settings = product_index.Settings(periods=("month",))
    source = tmp_path / "source-08"
    for n, frame in enumerate(pipeline.extract_foreign_chunk(
        db, "s88", {"code": "08", "start": day, "end": days[-1] + timedelta(days=1)}, OrderedDict(), 2, 2,
    )):
        pipeline.stage_batch(frame, source, n, {"0811001", "0511001", "1311001"})
    assert {p.name for p in source.iterdir()} == {"05", "08", "13"}
    for group in ["05", "08", "13"]:
        root = tmp_path / group
        files = []
        for folder in sorted((source / group).iterdir()):
            parts = sorted(folder.glob("*.parquet"))
            files.extend((date.fromisoformat(folder.name), path) for path in parts)
            old = root / "prices" / f"date={folder.name}" / "part-0.parquet"
            old.parent.mkdir(parents=True)
            pd.concat([pd.read_parquet(path) for path in parts], ignore_index=True).to_parquet(old)
        assert len(files) > 50
        original = product_index.build(root, settings=settings, divisions=[group], write=False)["results"]["month"]
        optimized = product_index.build(root, settings=settings, divisions=[group], write=False,
                                        input_files=files)["results"]["month"]
        for kind in original:
            pd.testing.assert_frame_equal(original[kind], optimized[kind], rtol=1e-12, atol=1e-12)
        if group == "13":
            assert optimized["product_prices"].is_outlier.any()
        if group == "05":
            assert optimized["product_prices"].source_id.nunique() == 2
    assert len(list((source / "08" / day.isoformat()).glob("*.parquet"))) == 2
    # An earlier price correction must affect an unchanged later observation.
    correction = sorted((source / "08" / day.isoformat()).glob("*.parquet"))[0]
    corrected = pd.read_parquet(correction)
    corrected["price"] = 120.0
    corrected.to_parquet(correction, index=False)
    files = sorted((date.fromisoformat(p.parent.name), p) for p in (source / "08").glob("*/*.parquet"))
    result = product_index.build(tmp_path, settings=settings, divisions=["08"], write=False, input_files=files)
    index = result["results"]["month"]["item_index"].set_index("period")
    assert index.at["2026-03", "index"] < 115


@pytest.mark.parametrize("allow_partial", [False, True])
def test_failed_extraction_cleans_staging_without_publish(tmp_path, monkeypatch, allow_partial):
    db = Database([(1, date(2026, 2, 1), 100)], fail=True)
    monkeypatch.setattr(pipeline, "SessionLocal", lambda: db)
    out = tmp_path / "out"
    command = ["postgres_index", "--base", "2026-02", "--until", "2026-03-01", "--divisions", "08",
               "--out", str(out), "--batch-rows", "2"]
    if allow_partial:
        monkeypatch.setattr(sys, "argv", [*command, "--allow-partial"])
        pipeline.main()
        assert set(p.name for p in out.iterdir()) == {"groups.json"}
        assert json.loads((out / "groups.json").read_text())["source_groups"]["08"]["status"] == "database_unavailable"
    else:
        monkeypatch.setattr(sys, "argv", command)
        with pytest.raises(SystemExit):
            pipeline.main()
        assert not list(out.iterdir())


def test_interrupted_calculation_removes_staging_and_has_no_manifest(tmp_path, monkeypatch):
    db = Database([(1, date(2026, 2, 1), 100)])
    monkeypatch.setattr(pipeline, "SessionLocal", lambda: db)
    hierarchy = pd.DataFrame({"level": ["7"], "code": ["0811001"]})
    monkeypatch.setattr(pipeline.pd, "read_csv", lambda *_args, **_kw: hierarchy)

    def interrupt(*_args, **_kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(pipeline, "build", interrupt)
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["postgres_index", "--base", "2026-02", "--until", "2026-02-01",
                                     "--divisions", "08", "--out", str(out), "--batch-rows", "2"])
    with pytest.raises(KeyboardInterrupt):
        pipeline.main()
    assert not list(out.iterdir())

