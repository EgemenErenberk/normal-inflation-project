"""Apply an independently approved headline index policy to validated monthly links."""
from datetime import date, datetime, timedelta
from hashlib import sha256
import math
from pathlib import Path
import re
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, FiniteFloat

from .preliminary_export import Identifier
from .preliminary_history import Revision, closed_relative, enrichment_baseline
from .preliminary_inflation import Month, ProvisionalIngestionRecovery, ResearchWeights, previous_year_preview


class HeadlinePolicy(BaseModel):
    format: Literal[1]
    method: Literal["jevons", "root_mean_square"] = "root_mean_square"
    approval_id: Identifier
    approved_by: Identifier
    methodology_evidence: Identifier
    base_period: Month
    contract_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    weight_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    min_coverage_pct: FiniteFloat = Field(gt=0, le=100)
    min_shared_weight_pct: FiniteFloat = Field(gt=0, le=100)
    min_items: int = Field(ge=1)
    reviewed_closed_revisions: dict[Month, str] = Field(default_factory=dict)


class HeadlineSeriesPoint(BaseModel):
    period: Month
    base_period: Month | None = None
    status: Literal["accepted_closed", "provisional", "unavailable"] = "unavailable"
    level: FiniteFloat | None = None
    reason: str | None = None
    coverage_pct: FiniteFloat | None = None
    observed_through: date | None = None
    observation_cutoff: date | None = None
    recovery_dependencies: list[ProvisionalIngestionRecovery] = Field(default_factory=list)


class HeadlineLevel(HeadlineSeriesPoint):
    revision: Revision | None = None
    policy_sha256: str | None = None
    approval_id: str | None = None


class ResearchIndicator(HeadlineSeriesPoint):
    method: Literal["jevons", "root_mean_square"]
    role: Literal["primary", "alternative"]
    methodology_version: Literal["1"] = "1"
    previous_period: Month
    monthly_pct: FiniteFloat | None = None
    monthly_unavailable_reason: str | None = None
    observation_status: Literal["closed", "open", "unknown"]
    common_items: int | None = None
    effective_weight_pct: FiniteFloat | None = None
    revision_digest: str | None = None
    policy_sha256: str | None = None
    contract_sha256: str | None = None
    weight_sha256: str | None = None
    research_weights: ResearchWeights | None = None
    provisional_ingestion_recoveries: list[ProvisionalIngestionRecovery] | None = None
    published_at: datetime | None = None


class ResearchMonth(BaseModel):
    period: Month
    primary: ResearchIndicator
    alternative: ResearchIndicator


def research_months(history, periods, jevons_policy, rms_policy, *, unreadable=()):
    records = history.months if history is not None else {}
    output = {}
    for method, role, policy in (("jevons", "primary", jevons_policy),
                                 ("root_mean_square", "alternative", rms_policy)):
        incompatible_base = policy[0] is not None and policy[0].base_period != "2026-10"
        if incompatible_base:
            policy = (None, None)
        points = headline_levels(history, periods, *policy)
        for period, point in zip(periods, points, strict=True):
            record = records.get(str(period))
            row = record.headline if record else None
            link = row.jevons if row and method == "jevons" else row
            evidence = link.link_evidence if link else None
            rate = link.monthly_pct if link else None
            fields = point.model_dump(include=set(HeadlineSeriesPoint.model_fields))
            fields["base_period"] = fields["base_period"] or "2026-10"
            if incompatible_base:
                fields["reason"] = "policy_incompatible"
            if method in unreadable:
                fields["reason"] = "policy_unreadable"
            output.setdefault(str(period), {})[role] = ResearchIndicator(
                **fields, method=method, role=role, previous_period=str(period - 1), monthly_pct=rate,
                monthly_unavailable_reason=(None if rate is not None else
                                            getattr(link, "unavailable_reason", None) or
                                            ("missing_method_artifact" if row and not link else "no_comparable_items")),
                observation_status=("closed" if row.engine_month_complete and row.status == "provisional" else "open")
                if row and row.engine_month_complete is not None else "unknown",
                common_items=row.common_items if row else None,
                effective_weight_pct=math.fsum(evidence.included_weights.values()) if evidence else None,
                revision_digest=record.revision.digest if record else None,
                policy_sha256=point.policy_sha256,
                contract_sha256=evidence.contract_sha256 if evidence else None,
                weight_sha256=record.revision.provenance.weight_version if record else None,
                research_weights=row.research_weights if row else None,
                provisional_ingestion_recoveries=row.provisional_ingestion_recoveries if row else None,
                published_at=record.revision.accepted_at if record else None,
            )
    return [ResearchMonth(period=period, **methods) for period, methods in output.items()]


def read_policy(path):
    raw = Path(path).read_bytes()
    return HeadlinePolicy.model_validate_json(raw), sha256(raw).hexdigest()


def eligible(record, policy, previous, *, monthly_only=False, allow_provisional_ingestion=False):
    row = record.headline
    if row.provisional_ingestion_recoveries and not allow_provisional_ingestion:
        return "provisional_ingestion_recovery"
    if previous_year_preview(row) and not monthly_only:
        return "previous_year_weights"
    if policy.method == "jevons":
        if row.jevons is None or row.jevons.monthly_pct is None:
            return "jevons_not_available"
        row = row.model_copy(update={"method": policy.method, "monthly_pct": row.jevons.monthly_pct,
                                     "link_evidence": row.jevons.link_evidence})
    evidence, origin = row.link_evidence, record.revision.provenance
    if evidence is None or origin.export_sha256 is None:
        return "missing_link_evidence"
    if (row.method != policy.method or evidence.contract_sha256 != policy.contract_sha256
            or (not monthly_only and
                (origin.weight_version != policy.weight_sha256 or origin.weight_year != int(row.current[:4])))):
        return "policy_incompatible"
    if (row.monthly_pct is None or row.monthly_pct <= -100 or row.source_failures
            or row.status not in {"provisional", "partial_window"} or row.observed_through is None
            or evidence.observation_start > pd.Period(row.previous, freq="M").start_time.date()
            or row.observed_through > origin.observation_cutoff
            or not math.isclose(row.monthly_pct, evidence.checked_monthly_pct, abs_tol=1e-10)):
        return "invalid_link"
    if (row.engine_month_complete and origin.observation_cutoff
            < pd.Period(row.current, freq="M").end_time.date() + timedelta(days=evidence.complete_after_days)):
        return "invalid_link"
    weights = evidence.included_weights
    coverage = 100 * math.fsum(weights.values()) / evidence.total_weight
    if (len(weights) != row.common_items
            or any(not re.fullmatch(r"[0-9]{7}", code) or value <= 0 for code, value in weights.items())
            or row.common_coverage_pct is None or coverage > 100 + 1e-9
            or not math.isclose(coverage, row.common_coverage_pct, abs_tol=1e-9)):
        return "invalid_link"
    if coverage < policy.min_coverage_pct or len(weights) < policy.min_items:
        return "insufficient_coverage"
    if previous is not None:
        earlier = previous.included_weights
        shared = weights.keys() & earlier.keys()
        if (not math.isclose(previous.total_weight, evidence.total_weight, abs_tol=1e-10)
                or any(not math.isclose(weights[code], earlier[code], abs_tol=1e-12) for code in shared)):
            return "policy_incompatible"
        shared_pct = 100 * math.fsum(weights[code] for code in shared) / evidence.total_weight
        if shared_pct < policy.min_shared_weight_pct:
            return "insufficient_basket_overlap"
    baseline = enrichment_baseline(record)
    superseded = record.superseded[:-1] if baseline else record.superseded
    review_required = any(revision.headline_closed is not False for revision in superseded)
    review_digest = record.revision.digest
    if baseline and policy.method == "root_mean_square":
        review_digest = baseline.digest
    if review_required and policy.reviewed_closed_revisions.get(row.current) != review_digest:
        return "closed_revision_requires_review"
    return None


def chain_steps(records, policy):
    base = pd.Period(policy.base_period, freq="M")
    level, earlier = 100.0, None
    dependencies = {}
    period, blocked = base + 1, None
    while True:
        problem, complete, invalid_level = blocked, False, False
        if problem is None:
            record = records.get(str(period))
            if record is None:
                problem = "missing_link"
            else:
                recoveries = record.headline.provisional_ingestion_recoveries
                problem = eligible(record, policy, earlier, allow_provisional_ingestion=bool(recoveries))
            if problem is None:
                complete = closed_relative(record, "headline") is not None
                row = record.headline
                link = row.jevons if policy.method == "jevons" else row
                level *= 1 + link.monthly_pct / 100
                invalid_level = not math.isfinite(level) or level <= 0
                earlier = link.link_evidence
                if not invalid_level:
                    for recovery in recoveries or ():
                        key = recovery.schema_name, recovery.failed_run_id, recovery.recovery_run_id
                        dependencies[key] = recovery
        if period == base + 1:
            # The normalized base is usable only once its first adjacent link closes.
            base_problem = problem or ("missing_previous_level" if not complete else None)
            if not base_problem and invalid_level:
                base_problem = "invalid_link"
            if dependencies:
                yield base, 100.0, "provisional", None, list(dependencies.values())
            else:
                yield (base, None, "unavailable", base_problem, []) if base_problem else (base, 100.0, "accepted_closed", None, [])
        if problem:
            yield period, None, "unavailable", problem, []
            blocked = "missing_previous_level" if problem == "missing_link" else problem
        elif invalid_level:
            yield period, None, "unavailable", "invalid_link", []
            blocked = "invalid_link" if complete else "missing_previous_level"
        else:
            status = "accepted_closed" if complete and not dependencies else "provisional"
            yield period, level, status, None, list(dependencies.values())
            if not complete and not dependencies:
                blocked = "missing_previous_level"
        period += 1


def headline_levels(history, periods, policy=None, policy_sha256=None):
    """Read requested months in ascending order with one validation per eligible link."""
    records = history.months if history is not None else {}
    base = pd.Period(policy.base_period, freq="M") if policy else None
    steps = chain_steps(records, policy) if policy else None
    step = None
    results = []
    for month in periods:
        period = pd.Period(month, freq="M")
        point = HeadlineLevel(period=str(period), policy_sha256=policy_sha256)
        if (record := records.get(str(period))) is not None:
            point.coverage_pct = record.headline.common_coverage_pct
            point.observed_through = record.headline.observed_through
            point.observation_cutoff = record.revision.provenance.observation_cutoff
            point.revision = record.revision
        if policy is None:
            point.reason = "policy_not_approved"
        else:
            point.base_period, point.approval_id = policy.base_period, policy.approval_id
            if period < base:
                point.reason = "before_base"
            else:
                while step is None or step[0] < period:
                    step = next(steps)
                point.level, point.status, point.reason, point.recovery_dependencies = step[1:]
        results.append(point)
    return results


def headline_level(history, end, policy=None, policy_sha256=None):
    return headline_levels(history, (end,), policy, policy_sha256)[0]
