"""Read-only audit of daily PostgreSQL price coverage by month and COICOP group."""

import argparse
import csv
from datetime import timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..database import SessionLocal
from .market_data import CATEGORY_SCHEMA_MAP


def survey(start, end, divisions, timeout_seconds, chunk_days):
    reference = Path(__file__).resolve().parents[3] / "data" / "coicop_hierarchy.csv"
    hierarchy = pd.read_csv(reference, dtype=str, keep_default_na=False)
    basket_codes = set(hierarchy.loc[hierarchy.level.eq("7"), "code"])
    for code in divisions:
        schema = CATEGORY_SCHEMA_MAP[code]
        previous = None
        for month in pd.period_range(start - 1, end, freq="M"):
            report = {"group": code, "period": str(month)}
            try:
                with SessionLocal() as db:
                    db.execute(text("SET TRANSACTION READ ONLY"))
                    db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"),
                               {"timeout": f"{timeout_seconds}s"})
                    query = text(f"""
                        WITH daily_totals AS MATERIALIZED (
                            SELECT raw_product_id, count(*) AS observations
                            FROM {schema}.raw_prices
                            WHERE category = :code AND price_date >= :start AND price_date < :end
                              AND price > 0 AND price::text NOT IN ('NaN', 'Infinity')
                            GROUP BY raw_product_id
                        )
                        SELECT p.id, p.source_id, p.coicop_code, r.observations
                        FROM daily_totals r
                        JOIN {schema}.raw_products p
                          ON p.id = r.raw_product_id AND p.category = :code
                    """)
                    start_day = month.start_time.date()
                    end_day = (month + 1).start_time.date()
                    totals = {}
                    while start_day < end_day:
                        cutoff = min(start_day + timedelta(days=chunk_days), end_day) if chunk_days else end_day
                        rows = db.execute(query, {
                            "code": code, "start": start_day, "end": cutoff,
                        }).mappings()
                        for row in rows:
                            key = (row["id"], row["source_id"])
                            record = totals.setdefault(key, dict(row, observations=0))
                            record["observations"] += row["observations"]
                        start_day = cutoff
                    rows = totals.values()
            except SQLAlchemyError as error:
                report["status"] = getattr(error.orig, "sqlstate", None) or "database_unavailable"
                previous = None
            else:
                keys = {(row["id"], row["source_id"]) for row in rows}
                codes = {str(row["coicop_code"] or "") for row in rows}
                matched = len(keys & previous) if previous is not None else None
                report.update(
                    status="ok" if rows else "no_prices",
                    observations=sum(row["observations"] for row in rows),
                    products=len(keys),
                    sources=len({row["source_id"] for row in rows}),
                    item_codes=sum(len(value) == 7 and value.isdigit() for value in codes),
                    weighted_item_codes=len(codes & basket_codes),
                    unmapped_products=sum(row["coicop_code"] not in basket_codes for row in rows),
                    matched_products=matched,
                    previous_products=len(previous) if previous is not None else None,
                    match_pct=100 * matched / len(previous) if previous else None,
                )
                previous = keys
            if month >= start:
                yield report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=lambda value: pd.Period(value, freq="M"))
    parser.add_argument("--end", required=True, type=lambda value: pd.Period(value, freq="M"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--divisions", nargs="+", choices=CATEGORY_SCHEMA_MAP, default=list(CATEGORY_SCHEMA_MAP))
    parser.add_argument("--timeout", type=int, default=45, help="Query timeout in seconds")
    parser.add_argument("--chunk-days", type=int, default=0, help="Split each month into this many days per query")
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end must be on or after --start")
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.chunk_days < 0:
        parser.error("--chunk-days must be nonnegative")
    columns = [
        "group", "period", "status", "observations", "products", "sources",
        "item_codes", "weighted_item_codes", "unmapped_products", "matched_products",
        "previous_products", "match_pct",
    ]
    with args.out.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for row in survey(args.start, args.end, args.divisions, args.timeout, args.chunk_days):
            writer.writerow(row)
            output.flush()


if __name__ == "__main__":
    main()
