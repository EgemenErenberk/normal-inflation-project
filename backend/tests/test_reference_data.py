"""Validation tests for DB-17 (TÜİK 2026 weights) and DB-18 (COICOP 2018 hierarchy)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WEIGHTS_CSV = REPO_ROOT / "data" / "weights" / "2026_weights.csv"
HIERARCHY_CSV = REPO_ROOT / "data" / "coicop_hierarchy.csv"
WEIGHTS_README = REPO_ROOT / "data" / "weights" / "README.md"


def _load_hierarchy() -> pd.DataFrame:
    return pd.read_csv(
        HIERARCHY_CSV,
        dtype={"code": str, "parent_code": str, "weight_code": str, "coicop_version": str},
        keep_default_na=False,
    )


def _load_weights() -> pd.DataFrame:
    return pd.read_csv(
        WEIGHTS_CSV,
        dtype={"code": str, "parent_code": str},
        keep_default_na=False,
    )


def test_reference_files_exist():
    assert WEIGHTS_CSV.is_file(), f"Missing {WEIGHTS_CSV}"
    assert HIERARCHY_CSV.is_file(), f"Missing {HIERARCHY_CSV}"
    assert WEIGHTS_README.is_file(), f"Missing {WEIGHTS_README}"


def test_coicop_hierarchy_structure_and_version():
    df = _load_hierarchy()
    assert len(df) == 752
    assert list(df.columns) == [
        "code",
        "level",
        "name_tr",
        "name_en",
        "parent_code",
        "weight_code",
        "coicop_version",
    ]
    assert not df["code"].duplicated().any()
    assert (df["coicop_version"] == "2018").all()
    assert (df["name_tr"].str.strip() != "").all()
    assert (df["name_en"].str.strip() != "").all()

    # Code character length must match level
    assert (df["code"].str.len() == df["level"]).all()
    assert df["level"].value_counts().to_dict() == {2: 13, 3: 43, 4: 94, 5: 174, 7: 428}

    # Main divisions 01..13 must all be present with empty parent_code
    l2 = df[df["level"] == 2]
    assert sorted(l2["code"].tolist()) == [f"{i:02d}" for i in range(1, 14)]
    assert (l2["parent_code"] == "").all()

    # Every non-level-2 parent_code must exist and be at the expected parent level
    level_by_code = df.set_index("code")["level"].to_dict()
    for child_lvl, expected_parent_lvl in [(3, 2), (4, 3), (5, 4), (7, 5)]:
        sub = df[df["level"] == child_lvl]
        assert (sub["parent_code"] != "").all()
        assert sub["parent_code"].isin(level_by_code).all()
        assert (sub["parent_code"].map(level_by_code) == expected_parent_lvl).all()

    # weight_code must always exist and point to level <= 5 (level 5 for level 7 items)
    assert df["weight_code"].isin(level_by_code).all()
    assert (df["weight_code"].map(level_by_code) <= 5).all()
    l7 = df[df["level"] == 7]
    assert (l7["weight_code"] == l7["parent_code"]).all()


def test_weights_2026_levels_totals_and_parent_consistency():
    w = _load_weights()
    h = _load_hierarchy()

    assert len(w) == 324
    assert list(w.columns) == [
        "code",
        "level",
        "name_tr",
        "name_en",
        "parent_code",
        "year",
        "weight_pct",
        "source",
    ]
    assert (w["year"] == 2026).all()
    assert set(w["level"].unique()) == {2, 3, 4, 5}
    assert not w["code"].duplicated().any()
    assert set(w["code"]) == set(h[h["level"] <= 5]["code"])

    w["weight_pct"] = w["weight_pct"].astype(float)
    assert (w["weight_pct"] >= 0).all()

    # Total weights at every weighted level must equal 100.00% (within 4-decimal rounding)
    sums = w.groupby("level")["weight_pct"].sum().to_dict()
    assert sums[2] == pytest.approx(100.0, abs=1e-6)
    for lvl in (3, 4, 5):
        assert sums[lvl] == pytest.approx(100.0, abs=5e-4)

    # Parent weight must equal sum of direct children weights (4-decimal rounding tolerance)
    for parent_lvl in (2, 3, 4):
        parents = w[w["level"] == parent_lvl].set_index("code")["weight_pct"]
        children = w[w["level"] == parent_lvl + 1].groupby("parent_code")["weight_pct"].sum()
        assert set(parents.index) == set(children.index)
        max_diff = (parents - children).abs().max()
        assert max_diff <= 2e-4
