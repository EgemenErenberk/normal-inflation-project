"""Unit tests for the Group 1 market-data endpoints (no live DB required)."""

import os
import sys
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from fastapi.testclient import TestClient

sys.path.append(os.path.abspath("backend"))

from backend.app.database import get_db
from backend.app.main import app
from backend.app.schemas import (
    DataSourceOut,
    PlatformMetaOut,
    PriceObservationOut,
    ProductHistoryOut,
    ProductPriceOut,
    RetailerOut,
)
from backend.app.services import market_data


def _override_db():
    yield None


@pytest.mark.parametrize("successful_at", [datetime(2026, 12, 11, 12, tzinfo=timezone.utc), None])
def test_meta_successful_ingestion_uses_only_success_records(successful_at):
    db = MagicMock()
    db.execute.return_value.mappings.return_value.one.return_value = {
        "first_period": date(2026, 10, 1),
        "last_period": date(2026, 12, 1),
        "last_updated": successful_at,
    }
    meta = market_data.get_meta(db)
    query = str(db.execute.call_args.args[0])
    assert "FROM public.all_ingestion_runs WHERE status = 'success'" in query
    assert meta.lastSuccessfulIngestion == (successful_at.isoformat() if successful_at else None)
    assert meta.lastUpdated


def test_meta_endpoint(monkeypatch):
    app.dependency_overrides[get_db] = _override_db
    try:
        monkeypatch.setattr(
            market_data,
            "get_meta",
            lambda _db: PlatformMetaOut(
                lastUpdated="2026-12-01T06:41:45+00:00",
                dataThrough="2026-12",
                firstPeriod="2025-01",
                isDemo=False,
            ),
        )
        client = TestClient(app)
        resp = client.get("/api/v1/meta")
        assert resp.status_code == 200
        body = resp.json()
        assert body["firstPeriod"] == "2025-01"
        assert body["dataThrough"] == "2026-12"
        assert body["isDemo"] is False
    finally:
        app.dependency_overrides.clear()


def test_retailers_and_cities_endpoints(monkeypatch):
    app.dependency_overrides[get_db] = _override_db
    try:
        monkeypatch.setattr(
            market_data,
            "get_retailers",
            lambda _db: [
                RetailerOut(id="migros", name="Migros", channel="Mağaza + Çevrim içi"),
                RetailerOut(id="a101", name="A101", channel="Mağaza"),
            ],
        )
        monkeypatch.setattr(market_data, "get_cities", lambda _db: ["Adana", "Ankara", "İstanbul"])
        client = TestClient(app)

        r_ret = client.get("/api/v1/retailers")
        assert r_ret.status_code == 200
        assert len(r_ret.json()) == 2
        assert r_ret.json()[0]["name"] == "Migros"

        r_cit = client.get("/api/v1/cities")
        assert r_cit.status_code == 200
        assert r_cit.json() == ["Adana", "Ankara", "İstanbul"]
    finally:
        app.dependency_overrides.clear()


def test_sources_endpoint(monkeypatch):
    app.dependency_overrides[get_db] = _override_db
    try:
        monkeypatch.setattr(
            market_data,
            "get_sources",
            lambda _db: [
                DataSourceOut(
                    id="01_Food/Getir",
                    name="01 · Getir",
                    type="Web kazıma",
                    retailers=["Getir"],
                    lastSuccess="2026-12-01T06:30:00+00:00",
                    recordCount=12500,
                    coverage=99.5,
                    status="active",
                    frequency="Günlük",
                )
            ],
        )
        client = TestClient(app)
        resp = client.get("/api/v1/sources")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["id"] == "01_Food/Getir"
        assert data[0]["status"] == "active"
    finally:
        app.dependency_overrides.clear()


def test_prices_and_product_history_endpoints(monkeypatch):
    app.dependency_overrides[get_db] = _override_db
    try:
        monkeypatch.setattr(
            market_data,
            "get_prices",
            lambda **_kwargs: [
                ProductPriceOut(
                    productId="30000053090",
                    coicopCode="0312224",
                    categoryCode="03",
                    retailerId="hm",
                    retailerName="H&M",
                    city=None,
                    displayName="Örnek Ürün",
                    unit="1 adet",
                    date="2026-11-01",
                    price=549.9,
                    firstPrice=499.9,
                    change=10.0,
                )
            ],
        )
        monkeypatch.setattr(
            market_data,
            "get_product_history",
            lambda **_kwargs: ProductHistoryOut(
                productId="30000053090",
                coicopCode="0312224",
                retailerName="H&M",
                city=None,
                displayName="Örnek Ürün",
                unit="1 adet",
                observations=[
                    PriceObservationOut(date="2026-10-27", price=499.9),
                    PriceObservationOut(date="2026-11-19", price=549.9),
                ],
            ),
        )
        client = TestClient(app)

        r_prices = client.get("/api/v1/prices", params={"start": "2025-12", "end": "2026-12", "category": "03"})
        assert r_prices.status_code == 200
        rows = r_prices.json()
        assert len(rows) == 1
        assert rows[0]["productId"] == "30000053090"

        r_hist = client.get("/api/v1/products/30000053090/history", params={"start": "2025-12", "end": "2026-12"})
        assert r_hist.status_code == 200
        hist = r_hist.json()
        assert hist["productId"] == "30000053090"
        assert len(hist["observations"]) == 2
    finally:
        app.dependency_overrides.clear()


def test_prices_rejects_invalid_period():
    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        resp = client.get("/api/v1/prices", params={"start": "2026-13", "end": "2026-12"})
        assert resp.status_code == 422
    finally:
        app.dependency_overrides.clear()
