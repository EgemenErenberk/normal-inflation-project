import json

import pytest
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.main import app

PATH = "/api/v1/inflation/preliminary"


@pytest.mark.parametrize("rate", [0, 0.123456789])
def test_preliminary_api_keeps_precision_and_uses_requested_period(tmp_path, monkeypatch, rate):
    artifact = {
        "previous": "2024-01", "current": "2024-02", "status": "provisional",
        "observed_through": "2024-02-29", "monthly_pct": rate,
        "common_items": 4, "tracked_product_series": 125, "common_weight_pct": 39, "basket_weight_pct": 100,
        "engine_month_complete": False, "excluded_items": 1,
        "missing_groups": [{"code": "01", "missing_weight_pct": 61}],
    }
    (tmp_path / "summary.json").write_text(json.dumps(artifact))
    monkeypatch.setattr(settings, "PRELIMINARY_BASKET_PATH", str(tmp_path))
    client = TestClient(app)
    response = client.get(PATH, params={"start": "2024-01", "end": "2024-03"})
    assert response.status_code == 200
    january, february, march = response.json()
    assert january["monthly_pct"] is None
    assert february["monthly_pct"] == rate
    assert february["common_coverage_pct"] == 39
    assert february["common_items"] == 4
    assert february["tracked_product_series"] == 125
    assert february["missing_groups"] == artifact["missing_groups"]
    assert february["engine_month_complete"] is False
    assert march["status"] == "unavailable" and march["monthly_pct"] is None

    artifact.update(common_items=0, common_weight_pct=0, monthly_pct=None)
    (tmp_path / "summary.json").write_text(json.dumps(artifact))
    row = client.get(PATH, params={"start": "2024-01", "end": "2024-02"}).json()[-1]
    assert row["status"] == "no_comparable_items" and row["monthly_pct"] is None
    assert row["tracked_product_series"] is None

    artifact.update(observed_through="2024-02-14")
    (tmp_path / "summary.json").write_text(json.dumps(artifact))
    row = client.get(PATH, params={"start": "2024-01", "end": "2024-02"}).json()[-1]
    assert row["status"] == "partial_window"

    (tmp_path / "summary.json").write_text("{")
    assert client.get(PATH, params={"start": "2024-01", "end": "2024-02"}).status_code == 503
