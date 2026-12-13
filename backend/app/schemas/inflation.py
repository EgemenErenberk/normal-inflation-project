"""Pydantic models matching the frontend domain types in ``frontend/src/types/index.ts``."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class PlatformMetaOut(BaseModel):
    """Top-level dataset range and freshness metadata."""

    lastUpdated: str
    lastSuccessfulIngestion: str | None = None
    dataThrough: str
    firstPeriod: str
    isDemo: bool = False


class RetailerOut(BaseModel):
    """Retailer or city-level price provider exposed to filters."""

    id: str
    name: str
    channel: Literal["Mağaza", "Çevrim içi", "Mağaza + Çevrim içi"] = "Mağaza + Çevrim içi"


class DataSourceOut(BaseModel):
    """Data ingestion source status and record statistics."""

    id: str
    name: str
    sourceName: str | None = None
    categoryCode: str | None = None
    retailerId: str | None = None
    type: Literal["Web kazıma", "API", "Resmi istatistik", "Dosya aktarımı"] | None
    retailers: list[str]
    lastSuccess: str | None
    recordCount: int | None
    coverage: float | None
    status: Literal["active", "delayed", "error", "paused", "unknown"]
    frequency: str | None


class ProductPriceOut(BaseModel):
    """Product-level price observation summary over a requested date range."""

    productId: str
    coicopCode: str
    categoryCode: str
    retailerId: str
    retailerName: str
    city: Optional[str] = None
    displayName: Optional[str] = None
    unit: str
    date: str
    price: float
    firstPrice: float
    change: float


class PriceObservationOut(BaseModel):
    """Single dated price point in a product's price history."""

    date: str
    price: float


class ProductHistoryOut(BaseModel):
    """Full price series and metadata for a single product."""

    productId: str
    coicopCode: str
    retailerName: str
    city: Optional[str] = None
    displayName: Optional[str] = None
    unit: str
    observations: list[PriceObservationOut]
