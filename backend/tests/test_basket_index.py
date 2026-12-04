import pandas as pd
from fastapi.testclient import TestClient

from backend.app.database import settings
from backend.app.engine.basket_index import build_monthly_basket
from backend.app.main import app


def test_incomplete_basket_and_missing_annual_comparison(tmp_path, monkeypatch):
    hierarchy = pd.DataFrame([
        {"code": "0111111", "level": "7", "parent_code": "01111"},
        {"code": "0111112", "level": "7", "parent_code": "01111"},
    ])
    weights = pd.DataFrame([
        {"code": code, "parent_code": code[:-1] if len(code) > 2 else "", "weight_pct": 100}
        for code in ("01", "011", "0111", "01111")
    ])
    items = pd.DataFrame([
        {"period": month, "sub_category_number": code, "index": index,
         "comparable": True, "is_complete": True}
        for month, index, codes in (
            ("2026-02", 100, ["0111111", "0111112"]),
            ("2026-03", 110, ["0111111"]),
            ("2027-02", 120, ["0111111", "0111112"]),
        )
        for code in codes
    ])
    basket = build_monthly_basket(items, hierarchy, weights)
    path = tmp_path / "basket.parquet"
    basket.assign(base_period="2026-02").to_parquet(path, index=False)
    monkeypatch.setattr(settings, "BASKET_INDEX_PATH", str(path))
    response = TestClient(app).get("/api/v1/inflation", params={"start": "2026-02", "end": "2027-02"})
    assert response.status_code == 200
    periods = {point["period"]: point for point in response.json()["series"]}
    first, partial, annual = (periods[period] for period in ("2026-02", "2026-03", "2027-02"))
    assert first["annual"] is None
    assert partial["index"] is None
    assert partial["coverage_pct"] == 50
    assert partial["status"] == "incomplete"
    assert periods["2026-04"]["index"] is None
    assert annual["monthly"] is None
    assert abs(annual["annual"] - 20) < 1e-9
