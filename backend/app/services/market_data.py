"""Read-only database queries backing the Group 1 API endpoints.

The central PostgreSQL server (``185.254.28.195``) holds categories ``01``, ``03``,
and ``04`` locally in ``public`` and links the remaining COICOP categories via FDW
foreign schemas (``s88``, ``s119``, ``s201``). Queries route directly to the
responsible schema and filter by primary-key / partition keys so responses stay
sub-second without full-table scans across FDW links.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..schemas import (
    DataSourceOut,
    PlatformMetaOut,
    PriceObservationOut,
    ProductHistoryOut,
    ProductPriceOut,
    RetailerOut,
)

ALL_SCHEMAS: tuple[str, ...] = ("public", "s88", "s119", "s201")

SERVER_SCHEMA_MAP: dict[str, str] = {
    "185.254.28.195": "public",
    "87.248.157.88": "s88",
    "87.248.157.119": "s119",
    "185.254.28.201": "s201",
}

CATEGORY_SCHEMA_MAP: dict[str, str] = {
    "01": "public",
    "02": "s119",
    "03": "public",
    "04": "public",
    "05": "s201",
    "06": "s119",
    "07": "s88",
    "08": "s88",
    "09": "s119",
    "10": "s119",
    "11": "s119",
    "12": "s119",
    "13": "s201",
}

_YEAR_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_CITY_FOLDER_MARKERS = ("Hepsiemlak/", "Sahibinden/")


def _validate_schema(schema: str) -> str:
    if schema not in ALL_SCHEMAS:
        raise ValueError(f"Unsupported schema: {schema}")
    return schema


def _parse_year_month(value: str) -> date:
    """Parse ``YYYY-MM`` into the first day of that month."""
    match = _YEAR_MONTH_RE.match(value.strip())
    if not match:
        raise HTTPException(status_code=422, detail=f"Geçersiz dönem biçimi: {value}. YYYY-MM bekleniyor.")
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        raise HTTPException(status_code=422, detail=f"Geçersiz ay değeri: {value}")
    return date(year, month, 1)


def _month_end(month_start: date) -> date:
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    return date(month_start.year, month_start.month, last_day)


def _format_unit(pack_qty: object, pack_unit: Optional[str]) -> str:
    if pack_qty is not None and pack_unit:
        qty_float = float(pack_qty)
        qty_str = str(int(qty_float)) if qty_float.is_integer() else f"{qty_float:g}"
        return f"{qty_str} {pack_unit}"
    if pack_unit:
        return pack_unit
    return "1 adet"


def _is_city_folder(folder: Optional[str]) -> bool:
    return bool(folder and any(marker in folder for marker in _CITY_FOLDER_MARKERS))


def _schema_candidates_for_product(product_id: int) -> list[str]:
    """Infer primary schema from ``raw_product_id`` prefix, with fallback order."""
    cat_num = product_id // 10_000_000_000
    cat_code = f"{cat_num:02d}"
    primary = CATEGORY_SCHEMA_MAP.get(cat_code)
    if primary:
        return [primary, *(s for s in ALL_SCHEMAS if s != primary)]
    return list(ALL_SCHEMAS)


def _load_source_lookup(db: Session) -> dict[str, dict]:
    """Return all 513 sources keyed by ``source_id`` with retailer/city metadata."""
    rows = db.execute(
        text(
            """
            SELECT s.id,
                   s.category,
                   s.name,
                   s.folder,
                   s.retailer_id,
                   COALESCE(r.name, s.name) AS retailer_name,
                   s.status,
                   s.server
            FROM public.all_sources s
            LEFT JOIN public.retailers r ON r.id = s.retailer_id
            """
        )
    ).mappings().all()
    lookup: dict[str, dict] = {}
    for row in rows:
        is_city = _is_city_folder(row["folder"])
        lookup[row["id"]] = {
            "id": row["id"],
            "category": row["category"],
            "name": row["name"],
            "folder": row["folder"],
            "retailer_id": row["retailer_id"] or row["id"],
            "retailer_name": row["retailer_name"] or row["name"],
            "city": row["retailer_name"] if is_city else None,
            "status": row["status"],
            "schema": SERVER_SCHEMA_MAP.get(row["server"], "public"),
        }
    return lookup


def get_meta(db: Session) -> PlatformMetaOut:
    """Return available month range and latest successful ingestion timestamp."""
    row = db.execute(
        text(
            """
            SELECT
                (SELECT MIN(period_start) FROM public.period_prices WHERE period_type = 'month') AS first_period,
                (SELECT MAX(period_start) FROM public.period_prices WHERE period_type = 'month') AS last_period,
                (SELECT MAX(COALESCE(finished_at, started_at)) FROM public.all_ingestion_runs WHERE status = 'success') AS last_updated
            """
        )
    ).mappings().one()

    first_period = row["first_period"] or date(2025, 1, 1)
    last_period = row["last_period"] or date.today().replace(day=1)
    last_updated = row["last_updated"]
    if isinstance(last_updated, datetime):
        last_updated_str = last_updated.isoformat()
    elif last_updated is not None:
        last_updated_str = str(last_updated)
    else:
        last_updated_str = datetime.now(timezone.utc).isoformat()

    return PlatformMetaOut(
        lastUpdated=last_updated_str,
        dataThrough=last_period.strftime("%Y-%m"),
        firstPeriod=first_period.strftime("%Y-%m"),
        isDemo=False,
    )


def get_retailers(db: Session) -> list[RetailerOut]:
    """Return distinct retailers and city-level providers sorted by name."""
    rows = db.execute(
        text(
            """
            SELECT id, name
            FROM (
                SELECT r.id, r.name
                FROM public.retailers r
                UNION
                SELECT s.retailer_id AS id, MAX(s.name) AS name
                FROM public.all_sources s
                WHERE s.retailer_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM public.retailers r WHERE r.id = s.retailer_id)
                GROUP BY s.retailer_id
            ) combined
            ORDER BY name
            """
        )
    ).mappings().all()
    return [RetailerOut(id=row["id"], name=row["name"], channel="Mağaza + Çevrim içi") for row in rows]


def get_cities(db: Session) -> list[str]:
    """Return distinct city names covered by regional housing/price sources."""
    rows = db.execute(
        text(
            """
            SELECT DISTINCT COALESCE(r.name, s.name) AS city_name
            FROM public.all_sources s
            LEFT JOIN public.retailers r ON r.id = s.retailer_id
            WHERE s.folder LIKE '%Hepsiemlak/%'
               OR s.folder LIKE '%Sahibinden/%'
            ORDER BY city_name
            """
        )
    ).scalars().all()
    return [city for city in rows if city]


def get_sources(db: Session) -> list[DataSourceOut]:
    """Return all data ingestion sources with per-source counts and freshness."""
    sources = db.execute(
        text(
            """
            SELECT s.id,
                   s.category,
                   s.name,
                   s.retailer_id,
                   COALESCE(r.name, s.name) AS retailer_name,
                   s.status,
                   s.server
            FROM public.all_sources s
            LEFT JOIN public.retailers r ON r.id = s.retailer_id
            ORDER BY s.category, s.name, s.id
            """
        )
    ).mappings().all()

    run_rows = db.execute(
        text(
            """
            SELECT server, MAX(COALESCE(finished_at, started_at)) AS last_run
            FROM public.all_ingestion_runs
            WHERE status = 'success'
            GROUP BY server
            """
        )
    ).mappings().all()
    server_last_run = {row["server"]: row["last_run"] for row in run_rows}

    file_stats: dict[str, dict] = {}
    max_data_date: Optional[date] = None
    for schema in ALL_SCHEMAS:
        safe_schema = _validate_schema(schema)
        agg_rows = db.execute(
            text(
                f"""
                SELECT source_id,
                       COALESCE(SUM(rows_loaded), 0) AS rows_loaded,
                       COALESCE(SUM(rows_rejected), 0) AS rows_rejected,
                       MAX(loaded_at) AS last_loaded_at,
                       MAX(data_date) AS max_data_date
                FROM {safe_schema}.ingestion_files
                GROUP BY source_id
                """
            )
        ).mappings().all()
        for agg in agg_rows:
            d = agg["max_data_date"]
            if d and (max_data_date is None or d > max_data_date):
                max_data_date = d
            file_stats[agg["source_id"]] = dict(agg)

    fallback_dt = datetime.now(timezone.utc)
    result: list[DataSourceOut] = []
    for src in sources:
        stat = file_stats.get(src["id"], {})
        rows_loaded = int(stat.get("rows_loaded") or 0)
        rows_rejected = int(stat.get("rows_rejected") or 0)
        total_checked = rows_loaded + rows_rejected
        coverage = round((rows_loaded / total_checked) * 100, 1) if total_checked > 0 else 0.0

        last_ts = stat.get("last_loaded_at") or server_last_run.get(src["server"]) or fallback_dt
        last_success_iso = last_ts.isoformat() if isinstance(last_ts, datetime) else str(last_ts)

        raw_status = (src["status"] or "active").lower()
        src_date = stat.get("max_data_date")
        if raw_status in {"error", "failed"}:
            mapped_status = "error"
        elif raw_status == "paused" or rows_loaded == 0:
            mapped_status = "paused"
        elif max_data_date and src_date and (max_data_date - src_date) > timedelta(days=7):
            mapped_status = "delayed"
        else:
            mapped_status = "active"

        retailer_label = src["retailer_name"] or src["name"]
        result.append(
            DataSourceOut(
                id=src["id"],
                name=f"{src['category']} · {src['name']}",
                type="Web kazıma",
                retailers=[retailer_label] if retailer_label else [],
                lastSuccess=last_success_iso,
                recordCount=rows_loaded,
                coverage=coverage,
                status=mapped_status,
                frequency="Günlük",
            )
        )
    return result


def get_prices(
    db: Session,
    start: Optional[str] = None,
    end: Optional[str] = None,
    retailer_id: Optional[str] = None,
    category: Optional[str] = None,
    city: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
) -> list[ProductPriceOut]:
    """Return the first and latest raw price observations per matching product."""
    if start and end:
        start_date = _parse_year_month(start)
        end_date = _parse_year_month(end)
    else:
        meta = get_meta(db)
        start_date = _parse_year_month(start or meta.firstPeriod)
        end_date = _parse_year_month(end or meta.dataThrough)

    if start_date > end_date:
        start_date, end_date = end_date, start_date

    source_lookup = _load_source_lookup(db)
    allowed_source_ids: Optional[list[str]] = None
    if retailer_id or city:
        filtered = []
        city_lower = city.strip().lower() if city else None
        for sid, info in source_lookup.items():
            if retailer_id and info["retailer_id"] != retailer_id:
                continue
            if city_lower and (info["city"] or "").lower() != city_lower:
                continue
            filtered.append(sid)
        if not filtered:
            return []
        allowed_source_ids = filtered

    search_term = q.strip() if q and q.strip() else None
    numeric_pid: Optional[int] = int(search_term) if (search_term and search_term.isdigit()) else None

    if category:
        target_schema = CATEGORY_SCHEMA_MAP.get(category)
        if not target_schema:
            return []
        target_schemas = [target_schema]
    elif numeric_pid is not None and numeric_pid >= 10_000_000_000:
        target_schemas = _schema_candidates_for_product(numeric_pid)[:1]
    elif allowed_source_ids is not None:
        seen_schemas = {source_lookup[sid]["schema"] for sid in allowed_source_ids}
        target_schemas = [s for s in ALL_SCHEMAS if s in seen_schemas]
    else:
        target_schemas = list(ALL_SCHEMAS)

    per_schema_cand_limit = min(max(limit, 50), 200)
    items: list[ProductPriceOut] = []

    for schema in target_schemas:
        safe_schema = _validate_schema(schema)
        where_clauses = ["p.last_seen >= :start_date", "p.first_seen <= :end_date"]
        params: dict[str, object] = {
            "start_date": start_date,
            "end_date": _month_end(end_date),
            "cand_limit": per_schema_cand_limit,
        }

        if category:
            where_clauses.append("p.category = :category")
            params["category"] = category

        if allowed_source_ids is not None:
            schema_sources = [sid for sid in allowed_source_ids if source_lookup[sid]["schema"] == safe_schema]
            if not schema_sources:
                continue
            where_clauses.append("p.source_id = ANY(:source_ids)")
            params["source_ids"] = schema_sources

        if search_term:
            coicop_digits = search_term.replace(".", "")
            if numeric_pid is not None:
                where_clauses.append("(p.id = :pid OR p.coicop_code LIKE :coicop_pat OR p.product_name ILIKE :name_pat)")
                params["pid"] = numeric_pid
            else:
                where_clauses.append("(p.coicop_code LIKE :coicop_pat OR p.product_name ILIKE :name_pat)")
            params["coicop_pat"] = f"{coicop_digits}%"
            params["name_pat"] = f"%{search_term}%"

        where_sql = " AND ".join(where_clauses)
        cursor = 0
        while True:
            products = db.execute(
                text(f"""
                    SELECT p.id, p.category, p.source_id, p.product_name, p.pack_qty, p.pack_unit, p.coicop_code
                    FROM {safe_schema}.raw_products p
                    WHERE {where_sql} AND p.id > :cursor
                    ORDER BY p.id
                    LIMIT :cand_limit
                """),
                {**params, "cursor": cursor},
            ).mappings().all()
            if not products:
                break
            cursor = int(products[-1]["id"])

            price_rows = db.execute(
                text(f"""
                    SELECT raw_product_id, price_date, price
                    FROM {safe_schema}.raw_prices
                    WHERE price_date BETWEEN :start_date AND :end_date
                      AND raw_product_id = ANY(:pids)
                      AND category = ANY(:categories)
                      AND price > 0 AND price < 'Infinity'::numeric
                    ORDER BY raw_product_id, price_date
                """),
                {"start_date": start_date, "end_date": params["end_date"],
                 "pids": [int(p["id"]) for p in products],
                 "categories": sorted({p["category"] for p in products})},
            ).mappings()
            first_prices = {}
            last_prices = {}
            for row in price_rows:
                pid = int(row["raw_product_id"])
                first_prices.setdefault(pid, float(row["price"]))
                last_prices[pid] = row

            for prod in products:
                pid = int(prod["id"])
                last = last_prices.get(pid)
                if last is None:
                    continue
                if offset:
                    offset -= 1
                    continue
                first_price = first_prices[pid]
                last_price = float(last["price"])
                src = source_lookup.get(prod["source_id"], {})
                items.append(
                    ProductPriceOut(
                        productId=str(pid),
                        coicopCode=prod["coicop_code"] or prod["category"],
                        categoryCode=prod["category"],
                        retailerId=src.get("retailer_id") or prod["source_id"],
                        retailerName=src.get("retailer_name") or prod["source_id"],
                        city=src.get("city"),
                        displayName=prod["product_name"],
                        unit=_format_unit(prod["pack_qty"], prod["pack_unit"]),
                        date=last["price_date"].isoformat(),
                        price=round(last_price, 2),
                        firstPrice=round(first_price, 2),
                        change=round(100 * (last_price / first_price - 1), 2),
                    )
                )
                if len(items) >= limit:
                    return items
            if len(products) < per_schema_cand_limit:
                break
    return items[:limit]


def get_product_history(
    db: Session,
    product_id: str,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> ProductHistoryOut:
    """Return dated price observations for a single product across schemas."""
    if not product_id.strip().isdigit():
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")
    pid = int(product_id.strip())

    start_date = _parse_year_month(start) if start else None
    end_date = _month_end(_parse_year_month(end)) if end else None

    found_schema: Optional[str] = None
    prod_row = None
    for schema in _schema_candidates_for_product(pid):
        safe_schema = _validate_schema(schema)
        prod_row = db.execute(
            text(
                f"""
                SELECT id, category, source_id, product_name, pack_qty, pack_unit, coicop_code
                FROM {safe_schema}.raw_products
                WHERE id = :pid
                """
            ),
            {"pid": pid},
        ).mappings().first()
        if prod_row is not None:
            found_schema = safe_schema
            break

    if prod_row is None or found_schema is None:
        raise HTTPException(status_code=404, detail="Ürün bulunamadı")

    src_row = db.execute(
        text(
            """
            SELECT s.name, s.folder, COALESCE(r.name, s.name) AS retailer_name
            FROM public.all_sources s
            LEFT JOIN public.retailers r ON r.id = s.retailer_id
            WHERE s.id = :sid
            """
        ),
        {"sid": prod_row["source_id"]},
    ).mappings().first()

    filters: list[str] = []
    params: dict[str, object] = {"pid": pid, "cat": prod_row["category"]}
    if start_date:
        filters.append("AND price_date >= :start_date")
        params["start_date"] = start_date
    if end_date:
        filters.append("AND price_date <= :end_date")
        params["end_date"] = end_date
    date_filter = " ".join(filters)

    raw_obs = db.execute(
        text(
            f"""
            SELECT price_date, price
            FROM {found_schema}.raw_prices
            WHERE raw_product_id = :pid
              AND category = :cat
              {date_filter}
            ORDER BY price_date
            """
        ),
        params,
    ).mappings().all()

    observations = [
        PriceObservationOut(date=r["price_date"].isoformat(), price=round(float(r["price"]), 2))
        for r in raw_obs
    ]

    if not observations:
        period_params: dict[str, object] = {"pid": pid}
        period_filters: list[str] = []
        if start_date:
            period_filters.append("AND period_start >= :start_date")
            period_params["start_date"] = start_date
        if end_date:
            period_filters.append("AND period_start <= :end_date")
            period_params["end_date"] = end_date
        period_filter = " ".join(period_filters)
        period_obs = db.execute(
            text(
                f"""
                SELECT period_start, avg_price
                FROM {found_schema}.period_prices
                WHERE raw_product_id = :pid
                  AND period_type = 'month'
                  {period_filter}
                ORDER BY period_start
                """
            ),
            period_params,
        ).mappings().all()
        observations = [
            PriceObservationOut(date=r["period_start"].isoformat(), price=round(float(r["avg_price"]), 2))
            for r in period_obs
        ]

    retailer_name = src_row["retailer_name"] if src_row else prod_row["source_id"]
    city = retailer_name if (src_row and _is_city_folder(src_row["folder"])) else None

    return ProductHistoryOut(
        productId=str(pid),
        coicopCode=prod_row["coicop_code"] or prod_row["category"],
        retailerName=retailer_name,
        city=city,
        displayName=prod_row["product_name"],
        unit=_format_unit(prod_row["pack_qty"], prod_row["pack_unit"]),
        observations=observations,
    )
