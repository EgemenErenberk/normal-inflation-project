"""Main API router for the Inflation Research backend.
It aggregates sub-routers and provides versioned endpoints under ``/api/v1``.
"""

from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import get_db, settings
from ..services.publication_paths import artifact as publication_artifact
from ..schemas import (
    DataSourceOut,
    PlatformMetaOut,
    ProductHistoryOut,
    ProductPriceOut,
    RetailerOut,
)
from ..services import (
    category_inflation, coicop_explorer, market_data, preliminary_export, preliminary_history, preliminary_inflation,
)
from ..services.preliminary_index_policy import (
    HeadlineLevel, HeadlineSeriesPoint, ResearchMonth, headline_level, headline_levels, read_policy, research_months,
)
from ..services.preliminary_rollover import activation_paths

router = APIRouter()
DATA_DIR = Path(__file__).resolve().parents[3] / "data"
REPO_ROOT = DATA_DIR.parent


@router.get("/category-reference", tags=["reference"])
def read_category_reference(parent: str | None = None):
    weights = pd.read_csv(DATA_DIR / "weights" / "2026_weights.csv", dtype={"code": str})
    selected = weights.level.eq(2) if parent is None else weights.code.str.startswith(parent) & weights.level.gt(2)
    return weights.loc[selected, ["code", "name_tr", "weight_pct"]].rename(
        columns={"name_tr": "name", "weight_pct": "weight"}
    ).to_dict(orient="records")


@router.get("/inflation/coverage", tags=["inflation"])
def read_inflation_coverage():
    path = REPO_ROOT / "docs" / "coverage-2026.csv"
    if not path.is_file():
        return []
    audit = pd.read_csv(path, dtype={"group": str, "status": str})
    return audit.astype(object).where(audit.notna(), None).to_dict(orient="records")


@router.get("/inflation/preliminary", tags=["inflation"],
            response_model=list[preliminary_inflation.PreliminaryComparison])
def read_preliminary_inflation(start: str, end: str):
    start_month = market_data._parse_year_month(start)
    end_month = market_data._parse_year_month(end)
    if start_month > end_month:
        raise HTTPException(422, "Başlangıç dönemi bitiş döneminden sonra olamaz")
    try:
        return preliminary_inflation.read_comparisons(publication_artifact(settings, "PRELIMINARY_BASKET_PATH"), start_month, end_month)
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Öncü hesaplama çıktısı okunamadı.") from error


def category_time_window(start: str, end: str, month: str | None):
    try:
        first, last = market_data._parse_year_month(start), market_data._parse_year_month(end)
        selected = market_data._parse_year_month(month) if month else None
    except ValueError as error:
        raise HTTPException(422, "Geçersiz kategori tarihi") from error
    if first > last or (selected and not first <= selected <= last):
        raise HTTPException(422, "Geçersiz kategori tarih aralığı")
    return first, last, selected.strftime("%Y-%m") if selected else None


def dashboard_export():
    try:
        path, _ = activation_paths(settings.PRELIMINARY_ROLLOVER_ROOT, settings.PRELIMINARY_EXPORT_PATH)
        data = preliminary_export.read_export(path)
        if data is None and settings.PRELIMINARY_ROLLOVER_ROOT:
            raise FileNotFoundError("Activated dashboard is missing")
        return data
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Öncü pano çıktısı okunamadı.") from error


def dashboard_history(response):
    try:
        _, path = activation_paths(settings.PRELIMINARY_ROLLOVER_ROOT, history_path=settings.PRELIMINARY_HISTORY_PATH)
        history, status = preliminary_history.history_for_api(path)
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Öncü hesaplama geçmişi okunamadı.") from error
    response.headers["X-Inflation-History-Status"] = status
    return history, status


def explorer_record(period, response):
    category_time_window(period, period, None)
    history, _ = dashboard_history(response)
    return history.months.get(period) if history else None


def require_coicop(code):
    if code not in coicop_explorer.reference()[0]:
        raise HTTPException(404, "COICOP kodu bulunamadı.")


@router.get("/preview/coicop", tags=["preview"])
def read_coicop_roots(period: preliminary_inflation.Month, response: Response):
    record = explorer_record(period, response)
    return [coicop_explorer.node(code, period, record) for code in coicop_explorer.reference()[1][""]]


@router.get("/preview/coicop/search", tags=["preview"])
def search_coicop(period: preliminary_inflation.Month, response: Response,
                  q: str = Query(min_length=1, max_length=120), limit: int = Query(30, ge=1, le=100)):
    record = explorer_record(period, response)
    if not q.strip():
        raise HTTPException(422, "Arama metni boş olamaz.")
    codes = sorted(coicop_explorer.search(q), key=lambda code: (code != q.strip(), code))
    return [coicop_explorer.node(code, period, record) for code in codes[:limit]]


@router.get("/preview/coicop/contributions", tags=["preview"])
def read_coicop_contributions(period: preliminary_inflation.Month, response: Response,
                             level: int = Query(7), limit: int = Query(10, ge=1, le=50)):
    if level not in coicop_explorer.LEVELS:
        raise HTTPException(422, "Geçersiz COICOP seviyesi.")
    record = explorer_record(period, response)
    if record is None:
        return {"period": period, "positive": [], "negative": [],
                "contribution_unavailable_reason": "missing_publication"}
    rollups = coicop_explorer.rollups(record)
    values = [(code, row["contribution_pp"]) for code, row in rollups.items()
              if len(code) == level and row["contribution_pp"] is not None]
    positive = sorted(((code, value) for code, value in values if value > 0), key=lambda pair: (-pair[1], pair[0]))
    negative = sorted(((code, value) for code, value in values if value < 0), key=lambda pair: (pair[1], pair[0]))
    return {"period": period,
            "positive": [coicop_explorer.node(code, period, record) for code, _ in positive[:limit]],
            "negative": [coicop_explorer.node(code, period, record) for code, _ in negative[:limit]],
            "contribution_unavailable_reason": None if values else rollups["01"]["contribution_unavailable_reason"]}


@router.get("/preview/coicop/{code}", tags=["preview"])
def read_coicop_node(code: str, period: preliminary_inflation.Month, response: Response):
    require_coicop(code)
    record = explorer_record(period, response)
    return {"node": coicop_explorer.node(code, period, record),
            "children": [coicop_explorer.node(child, period, record)
                         for child in coicop_explorer.reference()[1].get(code, ())]}


@router.get("/preview/coicop/{code}/history", tags=["preview"])
def read_coicop_history(code: str, start: preliminary_inflation.Month, end: preliminary_inflation.Month,
                        response: Response):
    require_coicop(code)
    first, last, _ = category_time_window(start, end, None)
    if (last.year - first.year) * 12 + last.month - first.month >= 36:
        raise HTTPException(422, "En fazla 36 aylık geçmiş sorgulanabilir.")
    history, _ = dashboard_history(response)
    records = history.months if history else {}
    periods = pd.period_range(first, last, freq="M").astype(str)
    return [coicop_explorer.node(code, period, records.get(period), identity=False) for period in periods]


@router.get("/preview/history/meta", tags=["preview"])
def read_history_meta(response: Response):
    history, status = dashboard_history(response)
    if history is None:
        return None
    months = sorted(history.months)
    latest = next((history.months[month].headline for month in reversed(months)
                   if history.months[month].headline.monthly_pct is not None), None)
    return {"first": months[0] if months else None, "last": months[-1] if months else None, "available_months": months,
            "latest_monthly": latest, "history_status": status}


@router.get("/preview/history/revisions", tags=["preview"])
def read_history_revisions(start: str, end: str, response: Response):
    first, last, _ = category_time_window(start, end, None)
    history, _ = dashboard_history(response)
    if not history:
        return []
    return [{"period": month, "headline_method": row.revision.provenance.headline_method,
             "category_method": row.revision.provenance.category_method,
             "revision": row.revision, "superseded": row.superseded}
            for month, row in sorted(history.months.items())
            if str(first)[:7] <= month <= str(last)[:7]]


def approved_headline_policy(method="root_mean_square"):
    path = (settings.PRELIMINARY_JEVONS_POLICY_PATH if method == "jevons"
            else settings.PRELIMINARY_HEADLINE_POLICY_PATH)
    if not path:
        return None, None
    try:
        policy, digest = read_policy(path)
        if policy.method != method:
            raise ValueError("Headline policy method differs from the configured series")
        return policy, digest
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Onaylı öncü endeks yöntemi okunamadı.") from error


@router.get("/preview/history/headline-level", response_model=HeadlineLevel, tags=["preview"])
def read_headline_level(end: str, response: Response):
    _, last, _ = category_time_window(end, end, None)
    history, _ = dashboard_history(response)
    return headline_level(history, last, *approved_headline_policy())


@router.get("/preview/history/headline-series", response_model=list[HeadlineSeriesPoint], tags=["preview"])
def read_headline_series(start: str, end: str, response: Response):
    first, last, _ = category_time_window(start, end, None)
    history, _ = dashboard_history(response)
    policy = approved_headline_policy()
    return headline_levels(history, pd.period_range(first, last, freq="M"), *policy)


@router.get("/preview/history/research-series", response_model=list[ResearchMonth], tags=["preview"])
def read_research_series(start: str, end: str, response: Response):
    """Read independently validated Jevons and RMS monthly results and index levels."""
    first, last, _ = category_time_window(start, end, None)
    history, _ = dashboard_history(response)
    policies, unreadable = [], []
    for method in ("jevons", "root_mean_square"):
        try:
            policies.append(approved_headline_policy(method))
        except HTTPException:
            policies.append((None, None))
            unreadable.append(method)
    return research_months(history, pd.period_range(first, last, freq="M"), *policies, unreadable=unreadable)


@router.get("/preview/history/period", response_model=preliminary_history.PeriodResult, tags=["preview"])
def read_history_period(end: str, response: Response, months: int = 1,
                        series: str = Query(default="headline", pattern=r"^(headline|0[1-9]|1[0-3])$"),
                        method: str = Query(default="root_mean_square", pattern=r"^(jevons|root_mean_square)$")):
    _, last, _ = category_time_window(end, end, None)
    if months not in preliminary_history.WINDOWS:
        raise HTTPException(422, "Desteklenmeyen dönem uzunluğu.")
    history, status = dashboard_history(response)
    if status == "unconfigured" and (result := dashboard_export()) is not None:
        try:
            history = preliminary_history.History(months={
                row.headline.current: row for row in preliminary_history.imported_records(result)
            })
        except ValueError as error:
            raise HTTPException(503, "Öncü pano çıktısı dönem hesabı için doğrulanamadı.") from error
    result = preliminary_history.period_result(history, last, months, series)
    if method == "jevons" and series == "headline":
        if months == 1:
            record = history.months.get(result.end) if history else None
            rate = record.headline.jevons.monthly_pct if record and record.headline.jevons else None
            return result.model_copy(update={"monthly_or_cumulative_pct": rate,
                                             "status": result.status if rate is not None else "unavailable",
                                             "reason": None if rate is not None else "no_comparable_items"})
        start, finish = headline_levels(history, (result.start, result.end), *approved_headline_policy("jevons"))
        if start.status == finish.status == "accepted_closed":
            return result.model_copy(update={"monthly_or_cumulative_pct": 100 * (finish.level / start.level - 1),
                                             "status": "provisional", "reason": None, "missing_months": []})
        return result.model_copy(update={"monthly_or_cumulative_pct": None,
                                         "status": "partial_window" if finish.status == "provisional" else "unavailable",
                                         "reason": "partial_window" if finish.status == "provisional" else "no_validated_index"})
    if series == "headline" and months > 1 and settings.PRELIMINARY_HEADLINE_POLICY_PATH:
        policy = approved_headline_policy()
        start, finish = headline_levels(history, (result.start, result.end), *policy)
        if start.status == finish.status == "accepted_closed":
            return result.model_copy(update={"monthly_or_cumulative_pct": 100 * (finish.level / start.level - 1),
                                             "status": "provisional", "reason": None, "missing_months": []})
        partial = finish.status == "provisional"
        return result.model_copy(update={"monthly_or_cumulative_pct": None,
                                         "status": "partial_window" if partial else "unavailable",
                                         "reason": "partial_window" if partial else "no_validated_index"})
    return result


@router.get("/preview/meta", response_model=preliminary_export.ExportInfo | None, tags=["preview"])
def read_preview_meta():
    result = dashboard_export()
    return preliminary_export.ExportInfo.model_validate(result, from_attributes=True) if result else None


@router.get("/preview/comparisons", response_model=list[preliminary_inflation.PreliminaryComparison], tags=["preview"])
def read_preview_comparisons(start: str, end: str, response: Response):
    first, last, _ = category_time_window(start, end, None)
    history, _ = dashboard_history(response)
    if history is not None:
        known = {month: record.headline for month, record in history.months.items()}
    else:
        result = dashboard_export()
        known = {row.current: row for row in result.comparisons} if result else {}
    return [known.get(str(month)) or preliminary_inflation.PreliminaryComparison(
        previous=str(month - 1), current=str(month), status="unavailable",
    ) for month in pd.period_range(first, last, freq="M")]


def preview_categories(references, start, end, month, response, detail=False):
    window = category_time_window(start, end, month)
    history, _ = dashboard_history(response)
    if history is not None:
        first, last, _ = window
        records = [(period, record) for period, record in sorted(history.months.items())
                   if str(first)[:7] <= period <= str(last)[:7]]
        bases = {period: record.revision.provenance.reference_period for period, record in records}
        data = {ref["code"]: {
            "base_period_by_month": bases,
            "historical_series": [record.categories[ref["code"]].model_dump() for _, record in records],
        } for ref in references}
    else:
        result = dashboard_export()
        data = {code: history.model_dump() for code, history in result.categories.items()} if result else {}
    return category_inflation.rows_from_data(data, references, *window, detail=detail, latest_first=True)


@router.get("/preview/categories", response_model=list[category_inflation.CategorySummary], tags=["preview"])
def read_preview_categories(start: str, end: str, response: Response, month: str | None = None):
    return list(preview_categories(read_category_reference(), start, end, month, response))


@router.get("/preview/categories/{code}", response_model=category_inflation.CategoryDetail, tags=["preview"])
def read_preview_category(code: str, start: str, end: str, response: Response, month: str | None = None):
    references = [ref for ref in read_category_reference() if ref["code"] == code]
    if not references:
        raise HTTPException(404, "Kategori bulunamadı.")
    return next(preview_categories(references, start, end, month, response, detail=True))


@router.get("/inflation/categories", response_model=list[category_inflation.CategorySummary], tags=["inflation"])
def read_category_inflation(start: str, end: str, month: str | None = None):
    window = category_time_window(start, end, month)
    try:
        return list(category_inflation.category_rows(publication_artifact(settings, "CATEGORY_INDEX_PATH"), read_category_reference(), *window))
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Kategori hesaplama çıktısı okunamadı.") from error


@router.get("/inflation/categories/{code}", response_model=category_inflation.CategoryDetail, tags=["inflation"])
def read_category_inflation_detail(code: str, start: str, end: str, month: str | None = None):
    refs = [ref for ref in read_category_reference() if ref["code"] == code]
    if not refs:
        raise HTTPException(404, "Kategori bulunamadı.")
    window = category_time_window(start, end, month)
    try:
        return next(category_inflation.category_rows(publication_artifact(settings, "CATEGORY_INDEX_PATH"), refs, *window, detail=True))
    except (OSError, ValueError) as error:
        raise HTTPException(503, "Kategori hesaplama çıktısı okunamadı.") from error


@router.get("/inflation", tags=["inflation"])
def read_inflation(
    start: str,
    end: str,
    category: str = Query(default="headline", pattern=r"^(headline|(?:0[1-9]|1[0-3])\d{0,3})$"),
):
    start_month = market_data._parse_year_month(start)
    end_month = market_data._parse_year_month(end)
    if start_month > end_month:
        raise HTTPException(422, "Başlangıç dönemi bitiş döneminden sonra olamaz")
    start, end = start_month.strftime("%Y-%m"), end_month.strftime("%Y-%m")
    path = publication_artifact(settings, "BASKET_INDEX_PATH")
    if not path or not Path(path).is_file():
        return {"basePeriod": None, "status": "unavailable", "series": []}
    basket = pd.read_parquet(path)
    rows = basket.loc[
        basket.code.eq(category) & basket.period.between(start, end)
    ].sort_values("period").copy()
    group_codes = {group["code"] for group in read_category_reference()}
    available = basket.loc[basket.code.isin(group_codes) & basket["index"].notna()]
    by_period = available.groupby("period")["code"].agg(set).to_dict()
    rows["missing_groups"] = rows["period"].map(
        lambda period: sorted(group_codes - by_period.get(period, set()))
    )
    rows["status"] = rows["index"].notna().map({True: "provisional", False: "incomplete"})
    return {
        "basePeriod": basket["base_period"].iloc[0] if len(basket) else None,
        "status": "provisional",
        "itemWeightRule": "equal_within_subclass",
        "requiresFullCoverage": True,
        "inputGroups": basket["input_groups"].iloc[0].split(",") if len(basket) and "input_groups" in basket else [],
        "series": rows.astype(object).where(rows.notna(), None).to_dict(orient="records"),
    }


@router.get("/reference/coicop", tags=["reference"])
async def get_coicop_hierarchy():
    """Return the TÜİK COICOP classification hierarchy from CSV."""
    repo_root = Path(__file__).resolve().parents[3]
    csv_path = repo_root / "data" / "coicop_hierarchy.csv"
    if not csv_path.is_file():
        raise HTTPException(status_code=500, detail="CSV file not found")
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False, na_filter=False)
    return df.to_dict(orient="records")


@router.get("/reference/weights", tags=["reference"])
async def get_weights():
    """Return 2026 TÜİK CPI expenditure weights from CSV."""
    repo_root = Path(__file__).resolve().parents[3]
    csv_path = repo_root / "data" / "weights" / "2026_weights.csv"
    if not csv_path.is_file():
        raise HTTPException(status_code=500, detail="CSV file not found")
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False, na_filter=False)
    return df.to_dict(orient="records")


@router.get("/meta", response_model=PlatformMetaOut, tags=["market"])
def read_meta(db: Session = Depends(get_db)):
    """Return available dataset date range and latest ingestion timestamp."""
    return market_data.get_meta(db)


@router.get("/retailers", response_model=list[RetailerOut], tags=["market"])
def read_retailers(db: Session = Depends(get_db)):
    """Return retailers and city-level price providers."""
    return market_data.get_retailers(db)


@router.get("/cities", response_model=list[str], tags=["market"])
def read_cities(db: Session = Depends(get_db)):
    """Return covered city names."""
    return market_data.get_cities(db)


@router.get("/sources", response_model=list[DataSourceOut], tags=["market"])
def read_sources(db: Session = Depends(get_db)):
    """Return ingestion source statuses, record counts, and freshness."""
    try:
        return market_data.get_sources(db)
    except SQLAlchemyError as error:
        raise HTTPException(503, "Kaynak istatistikleri veritabanından okunamadı.") from error


@router.get("/prices", response_model=list[ProductPriceOut], tags=["market"])
def read_prices(
    start: Optional[str] = Query(default=None, description="Start period YYYY-MM"),
    end: Optional[str] = Query(default=None, description="End period YYYY-MM"),
    retailer_id: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=10000),
    db: Session = Depends(get_db),
):
    """Return product-level prices and period changes matching optional filters."""
    return market_data.get_prices(
        db=db,
        start=start,
        end=end,
        retailer_id=retailer_id,
        category=category,
        city=city,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/products/{product_id}/history", response_model=ProductHistoryOut, tags=["market"])
def read_product_history(
    product_id: str,
    start: Optional[str] = Query(default=None, description="Start period YYYY-MM"),
    end: Optional[str] = Query(default=None, description="End period YYYY-MM"),
    db: Session = Depends(get_db),
):
    """Return dated price observations for a single product."""
    return market_data.get_product_history(db=db, product_id=product_id, start=start, end=end)


api_router = router
