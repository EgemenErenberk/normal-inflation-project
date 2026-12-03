"""Main API router for the Inflation Research backend.
It aggregates sub-routers and provides versioned endpoints under ``/api/v1``.
"""

from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import (
    DataSourceOut,
    PlatformMetaOut,
    ProductHistoryOut,
    ProductPriceOut,
    RetailerOut,
)
from ..services import market_data

router = APIRouter()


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
    return market_data.get_sources(db)


@router.get("/prices", response_model=list[ProductPriceOut], tags=["market"])
def read_prices(
    start: Optional[str] = Query(default=None, description="Start period YYYY-MM"),
    end: Optional[str] = Query(default=None, description="End period YYYY-MM"),
    retailer_id: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    city: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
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