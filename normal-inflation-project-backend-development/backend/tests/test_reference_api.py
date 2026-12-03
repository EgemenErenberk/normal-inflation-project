"""Tests for the reference-data API endpoints.
These tests run without any database connection – they only read the CSV
files that live in the project root under ``data/``.
"""

import os
from fastapi.testclient import TestClient

# Ensure the backend package is importable
import sys
sys.path.append(os.path.abspath("backend"))

from backend.app.main import app

client = TestClient(app)

def test_coicop_endpoint():
    resp = client.get("/api/v1/reference/coicop")
    assert resp.status_code == 200, "COICOP endpoint should return 200"
    data = resp.json()
    assert isinstance(data, list), "Response must be a list"
    assert len(data) == 752, f"Expected 752 COICOP rows, got {len(data)}"
    # Basic column sanity checks
    sample = data[0]
    for col in ["code", "level", "name_tr", "name_en", "parent_code", "weight_code", "coicop_version"]:
        assert col in sample, f"Missing column {col} in COICOP data"

def test_weights_endpoint():
    resp = client.get("/api/v1/reference/weights")
    assert resp.status_code == 200, "Weights endpoint should return 200"
    data = resp.json()
    assert isinstance(data, list), "Response must be a list"
    assert len(data) == 324, f"Expected 324 weight rows, got {len(data)}"
    # Basic column sanity checks
    sample = data[0]
    for col in ["code", "level", "name_tr", "name_en", "parent_code", "year", "weight_pct", "source"]:
        assert col in sample, f"Missing column {col} in weights data"

def test_missing_csv_handling(monkeypatch):
    # Simulate missing CSV files by patching Path.is_file to return False for the specific filenames
    from pathlib import Path
    original_is_file = Path.is_file

    def fake_is_file(self):
        if self.name.endswith("coicop_hierarchy.csv") or self.name.endswith("2026_weights.csv"):
            return False
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)

    # COICOP endpoint should now raise a 500 error
    resp = client.get("/api/v1/reference/coicop")
    assert resp.status_code == 500

    # Weights endpoint should also raise a 500 error
    resp = client.get("/api/v1/reference/weights")
    assert resp.status_code == 500
