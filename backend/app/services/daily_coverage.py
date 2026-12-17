"""Read-only daily price coverage and source audit for a single month."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..database import SessionLocal
from .market_data import CATEGORY_SCHEMA_MAP


def read_chunk(group, start, end, timeout):
    schema = CATEGORY_SCHEMA_MAP[group]
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": f"{timeout}s"})
        counts = db.execute(text(f"""
            WITH daily AS MATERIALIZED (
                SELECT raw_product_id, price_date::date AS day, count(*) AS observations
                FROM {schema}.raw_prices
                WHERE category = :group AND price_date >= :start AND price_date < :end
                  AND price > 0 AND price::text NOT IN ('NaN', 'Infinity')
                GROUP BY raw_product_id, price_date::date
            )
            SELECT r.day, p.source_id, sum(r.observations) AS observations
            FROM daily r JOIN {schema}.raw_products p
              ON p.id = r.raw_product_id AND p.category = :group
            GROUP BY r.day, p.source_id
        """), {"group": group, "start": start, "end": end}).all()
    return counts


def scan_interval(group, start, end, timeout):
    try:
        rows = read_chunk(group, start, end, timeout)
    except SQLAlchemyError as error:
        state = getattr(getattr(error, "orig", None), "sqlstate", None) or "database_unavailable"
        if state == "57014" and (end - start).days > 1:
            middle = start + (end - start) // 2
            yield from scan_interval(group, start, middle, timeout)
            yield from scan_interval(group, middle, end, timeout)
        else:
            yield start, end, state, []
    else:
        yield start, end, "ok", rows


def summarize(days, end, failed):
    dates = sorted(days)
    if not dates:
        return {"status": "query_failed" if failed else "no_prices"}
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    gap = median(gaps) if len(gaps) >= 2 else None
    cadence = "daily_observed" if gap == 1 else "weekly_observed" if gap and 6 <= gap <= 8 else "unknown"
    days_since = (end - dates[-1]).days - 1
    timing = "month_end" if days_since == 0 else "early_daily" if cadence == "daily_observed" and days_since >= 7 else "uncertain"
    return {
        "status": "partial_query" if failed else "ok",
        "first_day": dates[0], "last_day": dates[-1], "days": len(dates),
        "observations": sum(days.values()), "last_week": days_since < 7,
        "cadence": cadence, "timing": timing,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True, type=lambda value: pd.Period(value, freq="M"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--chunk-days", type=int, default=7)
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    if min(args.chunk_days, args.timeout) < 1:
        parser.error("--chunk-days and --timeout must be positive")
    start, end = args.month.start_time.date(), (args.month + 1).start_time.date()
    args.out.mkdir(parents=True, exist_ok=True)
    registry = defaultdict(set)
    registry_status = "ok"
    try:
        with SessionLocal() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            for group, source in db.execute(text("SELECT DISTINCT category, id FROM public.all_sources")):
                registry[group].add(source)
    except SQLAlchemyError:
        registry_status = "database_unavailable"

    fields = ["group", "source_id", "status", "first_day", "last_day", "days", "observations",
              "last_week", "cadence", "timing"]
    intervals = []
    with (args.out / "daily.csv").open("w", newline="", encoding="utf-8-sig") as d, (
        args.out / "sources.csv"
    ).open("w", newline="", encoding="utf-8-sig") as s:
        daily = csv.writer(d)
        sources = csv.DictWriter(s, fieldnames=fields)
        daily.writerow(["day", "group", "source_id", "observations"])
        sources.writeheader()
        for group in CATEGORY_SCHEMA_MAP:
            observations = defaultdict(Counter)
            failed = False
            cursor = start
            while cursor < end:
                cutoff = min(cursor + timedelta(days=args.chunk_days), end)
                for a, b, status, rows in scan_interval(group, cursor, cutoff, args.timeout):
                    intervals.append(dict(group=group, start=str(a), end_exclusive=str(b), status=status))
                    failed |= status != "ok"
                    for day, source, count in rows:
                        observations[source][day] += count
                cursor = cutoff
            if not observations and not registry[group]:
                sources.writerow(dict(group=group, status="query_failed" if failed else "source_registry_unavailable"))
            for source in sorted(registry[group] | observations.keys(), key=str):
                days = observations[source]
                summary = summarize(days, end, failed)
                if summary["status"] == "no_prices":
                    summary.update(days=0, observations=0, last_week=False)
                sources.writerow(dict(group=group, source_id=source, **summary))
                daily.writerows((day, group, source, days[day]) for day in sorted(days))
            d.flush()
            s.flush()
            print(group, "partial_query" if failed else "ok", sum(map(len, observations.values())), flush=True)
    (args.out / "queries.json").write_text(
        json.dumps({"registry_status": registry_status, "intervals": intervals}, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
