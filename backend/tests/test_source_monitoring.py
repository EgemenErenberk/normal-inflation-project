from datetime import date, datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import get_db
from backend.app.main import app
from backend.app.services import market_data
from fastapi.testclient import TestClient


class Records(list):
    def mappings(self):
        return self

    def all(self):
        return self


class SourceDatabase:
    def __init__(self):
        self.queries = []

    def execute(self, query, params=None):
        sql = str(query)
        self.queries.append(sql)
        if "all_sources" in sql:
            sources = [
                ("r1", "01", "Market", "chain", "active", "public"),
                ("r2", "03", "Giyim", "chain", "active", "public"),
                ("unused", "04", "Kurum", None, "active", "public"),
                ("failed", "06", "Hastane", None, "failed", "fdw"),
                ("empty", "06", "Diğer", None, "active", "fdw"),
            ]
            return Records([
                dict(id=id, category=code, name=name, retailer_id=retailer, retailer_name="Resmî Market" if retailer else name,
                     status=status, server=server)
                for id, code, name, retailer, status, server in sources
            ])
        assert "FILTER (WHERE rows_loaded > 0)" in sql
        assert "WHERE source_id = ANY" in sql
        if "public.ingestion_files" in sql:
            assert params["source_ids"] == ["r1", "r2", "unused"]
            return Records([
                dict(source_id="r1", rows_loaded=90, rows_rejected=10, last_loaded_at=datetime(2026, 12, 4, tzinfo=timezone.utc), max_data_date=date(2026, 12, 3)),
                dict(source_id="r2", rows_loaded=20, rows_rejected=0, last_loaded_at=datetime(2026, 11, 15, tzinfo=timezone.utc), max_data_date=date(2026, 11, 14)),
            ])
        assert params["source_ids"] == ["failed", "empty"]
        return Records([
            dict(source_id="empty", rows_loaded=0, rows_rejected=5, last_loaded_at=None, max_data_date=None),
        ])


def test_source_monitoring_uses_authoritative_source_metadata(monkeypatch):
    monkeypatch.setattr(market_data, "SERVER_SCHEMA_MAP", {"public": "public", "fdw": "s119"})
    database = SourceDatabase()
    results = {s.id: s for s in market_data.get_sources(database)}
    assert len(database.queries) == 3
    assert results["r1"].categoryCode == "01" and results["r1"].sourceName == "Market"
    assert results["r1"].retailerId == "chain" and results["r1"].retailers == ["Resmî Market"]
    assert results["r1"].coverage == 90 and results["r1"].status == "active"
    assert results["r2"].status == "delayed"
    unknown = results["unused"]
    assert unknown.status == "unknown"
    assert unknown.coverage is None and unknown.recordCount is None and unknown.lastSuccess is None
    assert unknown.frequency is None and unknown.type is None
    assert results["failed"].status == "error"
    assert results["empty"].coverage == 0 and results["empty"].lastSuccess is None


def test_sources_database_error_is_explicit(monkeypatch):
    def broken(_):
        raise SQLAlchemyError("failed query")

    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: object())
    monkeypatch.setattr(market_data, "get_sources", broken)
    response = TestClient(app).get("/api/v1/sources")
    assert response.status_code == 503
    assert "veritabanından" in response.json()["detail"]

