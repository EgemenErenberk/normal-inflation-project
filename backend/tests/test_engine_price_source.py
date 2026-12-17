from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest

from backend.app.engine.relatives import monthly_relatives
from backend.app.services.engine_prices import postgres_price_repository

OCTOBER = date(2026, 10, 1)
NOVEMBER = date(2026, 11, 1)
DECEMBER = date(2026, 12, 1)


def test_sql_adapter_produces_daily_price_relatives():
    db = Mock()
    product = dict(id=12, source_id="shop", product_name="Sample", coicop_code="0711",
                   pack_qty=Decimal("500"), pack_unit="g")
    db.execute.return_value.mappings.return_value = [
        dict(product, price_date=OCTOBER, price=Decimal("20")),
        dict(product, price_date=NOVEMBER, price=Decimal("22")),
        dict(product, id=13, price_date=NOVEMBER, price=Decimal("25"), pack_qty=None),
    ]
    results, unmatched, report = monthly_relatives(
        postgres_price_repository(db), OCTOBER, NOVEMBER, "07"
    )
    assert unmatched.empty
    row = results.iloc[0]
    assert row.product_key == "s88:12"
    assert row.coicop_code == "0711"
    assert row.unit == "kg"
    assert row.price_previous == pytest.approx(40)
    assert row.price_current == pytest.approx(44)
    assert row.price_relative == pytest.approx(1.1)
    assert report["unknown_unit"] == 1
    statement, params = db.execute.call_args.args
    assert "s88.raw_prices" in str(statement)
    assert "r.price_date >= :start AND r.price_date < :end" in str(statement)
    assert params == {"start": OCTOBER, "end": DECEMBER, "category": "07"}


def test_sql_adapter_requires_a_known_category():
    db = Mock()
    with pytest.raises(ValueError, match="two-digit COICOP category"):
        postgres_price_repository(db).fetch(OCTOBER, DECEMBER)
    db.execute.assert_not_called()
