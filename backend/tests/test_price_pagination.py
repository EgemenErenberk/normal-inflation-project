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
            assert params["end_date"] == date(2026, 3, 31)
            return PriceQueryResult([
                dict(id=identifier, category="04", coicop_code="0441101",
                     source_id="store", product_name=str(identifier), pack_qty=1, pack_unit="adet")
                for identifier in range(params["cursor"] + 1, 6)
            ][:params["cand_limit"]])
        assert "raw_prices" in str(statement)
        return PriceQueryResult([
            dict(raw_product_id=identifier, price_date=date(2026, 3, day), price=price)
            for identifier in params["pids"] if identifier != 2
            for day, price in [(1, 10), (28, 12)]
        ])


def test_price_offset_returns_next_filtered_page(monkeypatch):
    monkeypatch.setattr(market_data, "_load_source_lookup", lambda db: {})
    options = dict(start="2026-03", end="2026-03", category="04")
    first = market_data.get_prices(PriceDatabase(), limit=2, **options)
    second = market_data.get_prices(PriceDatabase(), limit=2, offset=2, **options)
    assert [row.productId for row in first] == ["1", "3"]
    assert [row.productId for row in second] == ["4", "5"]
    assert first[0].date == "2026-03-28"
    assert first[0].price == 12 and first[0].change == 20
