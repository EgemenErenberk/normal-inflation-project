"""Validated, read-only access to materialized category comparisons."""

import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import pandas as pd
from pydantic import BaseModel, Field, FiniteFloat

Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
CategoryCode = Annotated[str, Field(pattern=r"^(0[1-9]|1[0-3])$")]
Status = Literal["complete", "preliminary", "partial_coverage", "insufficient_data", "unavailable"]


class ObservationWindow(BaseModel):
    start: date | None = None
    end: date | None = None


class CategoryPeriod(BaseModel):
    previous_period: Month
    current_period: Month
    monthly_inflation: FiniteFloat | None = None
    annual_inflation: FiniteFloat | None = None
    cumulative_inflation: FiniteFloat | None = None
    price_index: FiniteFloat | None = None
    previous_period_coverage: FiniteFloat | None = None
    current_period_coverage: FiniteFloat | None = None
    common_coverage: FiniteFloat | None = None
    observed_product_count: int | None = None
    comparable_product_count: int | None = None
    comparable_item_count: int | None = None
    excluded_item_count: int | None = None
    excluded_weight: FiniteFloat | None = None
    calculation_status: Status = "unavailable"
    calendar_window: bool = False
    window_complete: bool = False
    last_observation_date: date | None = None
    last_calculated_at: datetime | None = None
    previous_observations: ObservationWindow | None = None
    current_observations: ObservationWindow | None = None
    contribution_pp: FiniteFloat | None = None
    contribution_method: str | None = None
    source_failures: list[str] = Field(default_factory=list)


class CategoryItem(BaseModel):
    code: str
    name: str
    weight: FiniteFloat
    monthly: FiniteFloat | None
    reason: str | None


class Subcategory(BaseModel):
    code: str
    name: str | None = None
    weight: FiniteFloat
    monthly: FiniteFloat | None


class CategoryPeriodDetail(CategoryPeriod):
    items: list[CategoryItem] = Field(default_factory=list)
    subcategories: list[Subcategory] = Field(default_factory=list)


class CategorySummary(BaseModel):
    category_code: CategoryCode
    category_name: str
    category_weight: FiniteFloat
    base_period: Month = "2026-02"
    current: CategoryPeriod
    historical_series: list[CategoryPeriod]


class CategoryDetail(CategorySummary):
    current: CategoryPeriodDetail


@lru_cache(maxsize=2)
def read_artifact(path: Path, revision: int):
    return json.loads(path.read_text(encoding="utf-8"))


def category_rows(path, references, start, end, month, detail=False):
    file = Path(path) if path else None
    data = read_artifact(file, file.stat().st_mtime_ns) if file and file.is_file() else {}
    yield from rows_from_data(data, references, start, end, month, detail)


def rows_from_data(data, references, start, end, month, detail=False, *, latest_first=False):
    calendar = pd.period_range(start, end, freq="M")
    if month is None:
        measured = [row for category in data.values() for row in category["historical_series"]
                    if row["monthly_inflation"] is not None]
        available = {str(p) for p in calendar}
        _, month = max(
            ((False if latest_first else row.get("calendar_window", False), row["current_period"]) for row in measured
             if row["current_period"] in available),
            default=(False, str(calendar[-1])),
        )
    for ref in references:
        artifact = data.get(ref["code"], {})
        by_month = {row["current_period"]: row for row in artifact.get("historical_series", [])}
        history = [by_month.get(str(p), {"previous_period": str(p - 1), "current_period": str(p)})
                   for p in calendar]
        current = next(row for row in history if row["current_period"] == month)
        model = CategoryDetail if detail else CategorySummary
        yield model.model_validate({
            "category_code": ref["code"], "category_name": ref["name"], "category_weight": ref["weight"],
            "base_period": artifact.get("base_period_by_month", {}).get(month, artifact.get("base_period", "2026-02")),
            "current": current, "historical_series": history,
        })

