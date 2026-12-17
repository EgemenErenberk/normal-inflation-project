"""Read canonical daily observations for the calculation engine."""

from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..engine.io import QueryPriceRepository
from .market_data import CATEGORY_SCHEMA_MAP, _validate_schema


def _pack_basis(price, quantity, unit):
    # The listing price applies to the whole pack. A missing quantity or unit
    # cannot establish a comparable physical price basis.
    try:
        quantity = Decimal(str(quantity))
        if not quantity.is_finite() or quantity <= 0 or not unit:
            return price, ""
        if price is None:
            return None, unit
        return float(Decimal(str(price)) / quantity), unit
    except (InvalidOperation, ValueError):
        return price, ""


def postgres_price_repository(db: Session) -> QueryPriceRepository:
    def query(start: date, end: date, category: str | None):
        if category not in CATEGORY_SCHEMA_MAP:
            raise ValueError("Supply a supported two-digit COICOP category")
        schema = _validate_schema(CATEGORY_SCHEMA_MAP[category])
        observations = db.execute(
            text(
                f"""
                SELECT p.id, p.source_id, p.product_name, p.coicop_code,
                       p.pack_qty, p.pack_unit, r.price_date, r.price
                FROM {schema}.raw_prices r
                JOIN {schema}.raw_products p
                  ON p.id = r.raw_product_id AND p.category = r.category
                WHERE r.category = :category
                  AND r.price_date >= :start AND r.price_date < :end
                """
            ),
            {"start": start, "end": end, "category": category},
        ).mappings()
        for row in observations:
            price, unit = _pack_basis(row["price"], row["pack_qty"], row["pack_unit"])
            yield {
                "product_key": f"{schema}:{row['id']}",
                "product_name": row["product_name"],
                "coicop_code": str(row["coicop_code"] or category),
                "price": price,
                "obs_date": row["price_date"],
                "source": str(row["source_id"]),
                "unit": unit,
            }

    return QueryPriceRepository(query)
