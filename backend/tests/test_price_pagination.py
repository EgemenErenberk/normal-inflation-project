from datetime import date

from backend.app.services import market_data


class PriceQueryResult(list):
    def mappings(self):
        return self

    def all(self):
        return self


class PriceDatabase:
    def execute(self, statement, params):
        if "raw_products p" in str(statement):
            return PriceQueryResult([
                dict(id=identifier, category="04", coicop_code="0441101",
                     source_id="store", product_name=str(identifier), pack_qty=1, pack_unit="adet")
                for identifier in range(1, 5)
            ][:params["cand_limit"]])
        return PriceQueryResult([
            dict(raw_product_id=identifier, period_start=date(2026, 3, 1), avg_price=10)
            for identifier in params["pids"]
        ])


def test_price_offset_returns_next_filtered_page(monkeypatch):
    monkeypatch.setattr(market_data, "_load_source_lookup", lambda db: {})
    options = dict(start="2026-03", end="2026-03", category="04")
    first = market_data.get_prices(PriceDatabase(), limit=2, **options)
    second = market_data.get_prices(PriceDatabase(), limit=2, offset=2, **options)
    assert [row.productId for row in first] == ["1", "2"]
    assert [row.productId for row in second] == ["3", "4"]
