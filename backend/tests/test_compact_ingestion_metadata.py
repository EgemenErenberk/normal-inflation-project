from contextlib import closing
from datetime import date
import sqlite3

import pytest

from backend.app.services import ingestion_metadata as meta


def product(identifier="11", category="101", name="1Anatolian rice special edition", key="1anatolian-rice-special-edition",
            attributes="0"):
    return (category, identifier, "1shop-scope", name, key, "10111393", "101", "101113", "1Brand",
            "1500", "1g", attributes)


def write(path, rows):
    with closing(sqlite3.connect(path)) as db, db:
        writer = meta.SnapshotWriter(db)
        for schema, row in rows:
            writer("products", schema, [row])
        assert db.execute("SELECT count(*) FROM source_categories").fetchone()[0] <= len(rows)


def verify(path, rows):
    with closing(meta.connect_readonly(path)) as db:
        verifier = meta.SnapshotVerifier(db)
        for schema, row in rows:
            verifier("products", schema, [row])
        verifier.finish()


def test_format2_is_exact_across_dictionary_and_row_order(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    rows = [
        ("public", product(name="1Anatolian Anatolian rice special edition", key="1anatolian-anatolian-rice-special-edition")),
        ("public", product("101", name="1Large laundry product store family box", key="1not-slug")),
        ("s88", product(category="108", name="1Mineral Mineral water ıÜç emoji 🛒", key="1")),
    ]
    write(before, rows)
    write(after, list(reversed(rows)))
    assert meta.same_metadata(before, after)
    verify(before, list(reversed(rows)))
    with closing(meta.connect_readonly(before)) as left, closing(meta.connect_readonly(after)) as right:
        assert meta.dictionary(left) != meta.dictionary(right)
    with closing(meta.connect_readonly(before)) as db:
        assert db.execute("SELECT typeof(id),count(*) FROM products GROUP BY typeof(id) ORDER BY typeof(id)").fetchall() == [
            ("integer", 2), ("text", 1),
        ]
        assert not db.execute("SELECT name FROM sqlite_schema WHERE name='product_source'").fetchall()
    original = rows[0][1]
    attribute_changed = (*original[:-1], "1")
    key_changed = (*original[:4], original[4] + "!", *original[5:])
    for mutated in (rows[:-1], [*rows, rows[1]], [("public", attribute_changed), *rows[1:]],
                    [("public", key_changed), *rows[1:]]):
        with pytest.raises(ValueError):
            verify(before, mutated)


def test_compact_comparison_detects_moves_and_packaging_changes(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    write(before, [("public", product()), ("s88", product(category="108"))])
    write(after, [("public", product(category="103")), ("s88", product(category="108", attributes="1new pack"))])
    assert not meta.same_metadata(before, after)
    first, last = date(2026, 10, 1), date(2026, 11, 30)
    assert meta.refresh_scopes(after, before, {"01","03","08"}, first, last, last) == dict.fromkeys(
        ("01", "03", "08"), first,
    )


def test_legacy_database_is_rejected_as_comparison_input(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE products (id TEXT)")
    with pytest.raises(ValueError, match="Incompatible"):
        meta.connect_readonly(path)
