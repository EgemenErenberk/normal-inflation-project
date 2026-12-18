"""Read published-to-demo matched-basket artifacts independently of full CPI."""

from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

import pandas as pd
from pydantic import BaseModel, Field, FiniteFloat

Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


class MissingGroup(BaseModel):
    code: str
    missing_weight_pct: FiniteFloat


class SourceAudit(BaseModel):
    calendar_verified: bool
    sources_at_month_end: int
    early_daily_sources: int
    uncertain_sources: int


class HeadlineLinkEvidence(BaseModel):
    contract_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    observation_start: date
    total_weight: FiniteFloat = Field(gt=0)
    included_weights: dict[str, FiniteFloat]
    checked_monthly_pct: FiniteFloat
    complete_after_days: int = Field(ge=0)


class JevonsComparison(BaseModel):
    method: Literal["jevons"] = "jevons"
    methodology_version: Literal["1"] = "1"
    monthly_pct: FiniteFloat | None = None
    unavailable_reason: Literal["no_common_items", "category_reconciliation_failed"] | None = None
    link_evidence: HeadlineLinkEvidence | None = None


class ResearchWeights(BaseModel):
    year: int
    identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["annual_weights", "previous_year_preview"]


class ProvisionalIngestionRecovery(BaseModel):
    schema_name: str
    failed_run_id: str
    recovery_run_id: str
    provenance: Literal["subsequent_completed_success"]
    coverage_verified: Literal[False] = False
    catalog_completed: Literal[False] = False


class PreliminaryComparison(BaseModel):
    previous: Month
    current: Month
    status: Literal["provisional", "partial_window", "no_comparable_items", "unavailable"]
    monthly_pct: FiniteFloat | None = None
    method: Literal["root_mean_square"] | None = None
    common_coverage_pct: FiniteFloat | None = None
    common_items: int | None = Field(default=None, description="Seven-digit COICOP items with valid links and weights in both months")
    tracked_product_series: int | None = Field(default=None, description="Distinct engine product series retained in the current month's valid common-item links after observation and outlier filters")
    excluded_items: int | None = None
    observed_through: date | None = None
    engine_month_complete: bool | None = None
    source_failures: dict[str, str] = Field(default_factory=dict)
    missing_groups: list[MissingGroup] = Field(default_factory=list)
    source_audit: SourceAudit | None = None
    previous_period_coverage: FiniteFloat | None = None
    annual_pct: FiniteFloat | None = None
    calculated_at: datetime | None = None
    observation_cutoff: date | None = None
    exclusion_reasons: dict[str, int] = Field(default_factory=dict)
    link_evidence: HeadlineLinkEvidence | None = None
    jevons: JevonsComparison | None = None
    research_weights: ResearchWeights | None = None
    provisional_ingestion_recoveries: list[ProvisionalIngestionRecovery] | None = None


def previous_year_preview(row):
    return row.research_weights is not None and row.research_weights.status == "previous_year_preview"


class ComparisonArtifact(PreliminaryComparison):
    common_weight_pct: FiniteFloat
    basket_weight_pct: FiniteFloat

    def comparison(self, *, retain_partial_counts=False) -> PreliminaryComparison:
        current = pd.Period(self.current, freq="M")
        if str(current - 1) != self.previous or not 0 <= self.common_weight_pct <= self.basket_weight_pct or not self.basket_weight_pct:
            raise ValueError("Invalid comparison periods or weights")
        partial = (self.status == "partial_window" or self.observed_through is None
                   or self.observed_through < current.end_time.date() or bool(self.source_failures)
                   or (self.source_audit is not None and not self.source_audit.calendar_verified))
        valid = self.monthly_pct is not None and self.common_weight_pct > 0 and (self.common_items or 0) > 0
        result = self.model_dump()
        result.update(
            status="partial_window" if partial else "provisional" if valid else "no_comparable_items",
            monthly_pct=self.monthly_pct if valid else None,
            tracked_product_series=self.tracked_product_series if valid and (not partial or retain_partial_counts) else None,
            common_coverage_pct=100 * self.common_weight_pct / self.basket_weight_pct,
        )
        return PreliminaryComparison.model_validate(result)


def read_comparisons(path: str, start: date, end: date) -> list[PreliminaryComparison]:
    root = Path(path) if path else None
    artifacts = {}
    first, last = pd.Period(start, freq="M"), pd.Period(end, freq="M")
    if root and root.is_dir():
        direct = root / "summary.json"
        files = [direct] if direct.is_file() else sorted(root.glob("*/summary.json"))
    else:
        files = [root] if root and root.is_file() else []
    for file in files:
        artifact = ComparisonArtifact.model_validate_json(file.read_text(encoding="utf-8"))
        if str(first) <= artifact.previous and artifact.current <= str(last):
            if artifact.current in artifacts:
                raise ValueError("Multiple artifacts for the same comparison")
            artifacts[artifact.current] = artifact.comparison()

    return [
        artifacts.get(str(month)) or PreliminaryComparison(
            previous=str(month - 1), current=str(month), status="unavailable",
        )
        for month in pd.period_range(first, last, freq="M")
    ]
