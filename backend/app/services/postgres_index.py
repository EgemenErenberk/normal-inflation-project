"""Build Task 3.4 monthly item output from bounded read-only PostgreSQL extracts."""

import argparse
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..database import SessionLocal
from ..engine.product_index import Settings, build, normalise_item_code
from .market_data import CATEGORY_SCHEMA_MAP


def extract_foreign_chunk(db, schema, params, product_cache):
    # Date-filter the foreign price table before looking up only the product ids
    # in that slice. Joining the two foreign tables directly can time out.
    prices = pd.read_sql_query(text(f"""
        SELECT raw_product_id, price_date AS date, price
        FROM {schema}.raw_prices
        WHERE category = :code AND price_date >= :start AND price_date < :end
          AND price > 0 AND price::text NOT IN ('NaN', 'Infinity')
    """), db.connection(), params=params)
    if prices.empty:
        return prices
    ids = [int(value) for value in prices.raw_product_id.unique()]
    unseen = [identifier for identifier in ids if identifier not in product_cache]
    for offset in range(0, len(unseen), 5000):
        batch = unseen[offset:offset + 5000]
        rows = db.execute(text(f"""
            SELECT id AS raw_product_id, product_name, source_id::text AS source_id,
                   coicop_code AS sub_category_number
            FROM {schema}.raw_products
            WHERE category = :code AND id = ANY(:ids) AND product_name IS NOT NULL
        """), {"code": params["code"], "ids": batch})
        product_cache.update(dict.fromkeys(batch))
        product_cache.update({row.raw_product_id: tuple(row) for row in rows})
    metadata = pd.DataFrame.from_records(
        (product_cache[identifier] for identifier in ids if product_cache[identifier] is not None),
        columns=["raw_product_id", "product_name", "source_id", "sub_category_number"],
    )
    if metadata.empty:
        return metadata
    result = prices.merge(metadata, on="raw_product_id", validate="many_to_one")
    return result.assign(store=result.source_id, category=params["code"], in_index=True)


def extract_month(db, period, divisions, until, product_cache):
    for code in divisions:
        schema = CATEGORY_SCHEMA_MAP[code]
        start = period.start_time.date()
        end = min((period + 1).start_time.date(), until + timedelta(days=1))
        while start < end:
            chunk_end = end if schema == "public" else min(end, start + timedelta(days=7))
            params = {"code": code, "start": start, "end": chunk_end}
            if schema != "public":
                yield extract_foreign_chunk(db, schema, params, product_cache)
                start = chunk_end
                continue
            yield pd.read_sql_query(text(f"""
            SELECT r.price_date AS date, r.price, p.product_name,
                   p.source_id::text AS store, p.source_id::text AS source_id,
                   p.category AS category, p.coicop_code AS sub_category_number,
                   TRUE AS in_index
            FROM {schema}.raw_prices r
            JOIN {schema}.raw_products p
              ON p.id = r.raw_product_id AND p.category = r.category
            WHERE r.category = :code AND r.price_date >= :start AND r.price_date < :end
              AND r.price > 0 AND r.price::text NOT IN ('NaN', 'Infinity')
              AND p.product_name IS NOT NULL
            """), db.connection(), params=params)
            start = chunk_end


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="2026-02")
    parser.add_argument("--until", required=True, type=date.fromisoformat)
    parser.add_argument("--divisions", nargs="+", required=True, choices=CATEGORY_SCHEMA_MAP)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=60, help="Query timeout in seconds")
    parser.add_argument("--allow-partial", action="store_true", help="Keep successful groups and report failures")
    args = parser.parse_args()
    base = pd.Period(args.base, freq="M")
    if args.until < base.start_time.date():
        parser.error("--until must be within or after the base month")
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("--out must be empty to prevent mixing different runs")
    unit_script = Path(__file__).resolve().parents[1] / "engine" / "unit_normalization_2026_EN.py"
    settings = Settings(reference=str(base), periods=("month",))
    data = Path(__file__).resolve().parents[3] / "data"
    hierarchy = pd.read_csv(data / "coicop_hierarchy.csv", dtype=str, keep_default_na=False)
    item_codes = set(hierarchy.loc[hierarchy.level.eq("7"), "code"])
    sources = {}
    computed = {}
    with TemporaryDirectory(dir=args.out) as directory:
        stage = Path(directory)
        for code in args.divisions:
            source_dir = stage / f"source-{code}"
            last_observed = {}
            first_observed = {}
            try:
                with SessionLocal() as db:
                    db.execute(text("SET TRANSACTION READ ONLY"))
                    db.execute(text("SELECT set_config('statement_timeout', :timeout, true)"),
                               {"timeout": f"{args.timeout}s"})
                    product_cache = {}
                    for period in pd.period_range(base - 1, args.until, freq="M"):
                        for frame in extract_month(db, period, [code], args.until, product_cache):
                            if frame.empty:
                                continue
                            latest = frame["date"].max()
                            earliest = frame["date"].min()
                            first_observed[str(period)] = min(earliest, first_observed.get(str(period), earliest))
                            last_observed[str(period)] = max(latest, last_observed.get(str(period), latest))
                            raw_codes = frame["sub_category_number"].astype(str)
                            mapping = {value: normalise_item_code(value) for value in raw_codes.unique()}
                            canonical = raw_codes.map(mapping)
                            frame = frame.loc[canonical.isin(item_codes)].copy()
                            frame["item_group"] = canonical.str[:2]
                            for (item_group, day), rows in frame.groupby(["item_group", "date"]):
                                path = source_dir / item_group / f"{day.isoformat()}.parquet"
                                path.parent.mkdir(parents=True, exist_ok=True)
                                rows.drop(columns="item_group").to_parquet(path, index=False)
                sources[code] = {"status": "ok" if source_dir.exists() else "no_classified_prices"}
            except (pd.errors.DatabaseError, SQLAlchemyError) as error:
                cause = error.__cause__ if isinstance(error, pd.errors.DatabaseError) else error
                state = getattr(getattr(cause, "orig", None), "sqlstate", None)
                sources[code] = {"status": state or "database_unavailable"}
                if not args.allow_partial:
                    parser.exit(1, f"Extraction failed for source group {code}: {sources[code]['status']}\n")
            sources[code]["last_observed_by_month"] = {
                month: day.isoformat() for month, day in last_observed.items()
            }
            sources[code]["first_observed_by_month"] = {
                month: day.isoformat() for month, day in first_observed.items()
            }
            print("source", code, sources[code], flush=True)

        for item_group in CATEGORY_SCHEMA_MAP:
            by_day = {}
            for source_code, source in sources.items():
                if source["status"] != "ok":
                    continue
                for path in (stage / f"source-{source_code}" / item_group).glob("*.parquet"):
                    by_day.setdefault(path.stem, []).append(path)
            if not by_day:
                continue
            with TemporaryDirectory(dir=stage) as item_directory:
                root = Path(item_directory)
                for day, paths in sorted(by_day.items()):
                    path = root / "prices" / f"date={day}" / "part-0.parquet"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    pd.concat(map(pd.read_parquet, paths), ignore_index=True).to_parquet(path, index=False)
                result = build(root, str(unit_script), settings=settings, out_dir=args.out, divisions=[item_group])
                computed[item_group] = result["info"]["periods"]["month"]
                print("item", item_group, computed[item_group], flush=True)
    report = {"base": str(base), "from": (base - 1).start_time.date().isoformat(),
              "until": str(args.until), "source_groups": sources, "item_groups": computed}
    (args.out / "groups.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
