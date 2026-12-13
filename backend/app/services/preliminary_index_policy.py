"""Apply an independently approved headline index policy to validated monthly links."""
from datetime import date, timedelta
from hashlib import sha256
import math
from pathlib import Path
import re
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, FiniteFloat

from .preliminary_export import Identifier
from .preliminary_history import Revision, closed_relative
from .preliminary_inflation import Month


class HeadlinePolicy(BaseModel):
    format: Literal[1]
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


class HeadlineLevel(BaseModel):
    period: Month
    base_period: Month | None = None
    status: Literal["accepted_closed", "provisional", "unavailable"] = "unavailable"
    level: FiniteFloat | None = None
    reason: str | None = None
    coverage_pct: FiniteFloat | None = None
    observed_through: date | None = None
    observation_cutoff: date | None = None
    revision: Revision | None = None
    policy_sha256: str | None = None
    approval_id: str | None = None


def read_policy(path):
    raw = Path(path).read_bytes()
    return HeadlinePolicy.model_validate_json(raw), sha256(raw).hexdigest()


def eligible(record, policy, previous):
    row = record.headline
    evidence, origin = row.link_evidence, record.revision.provenance
    if evidence is None or origin.export_sha256 is None:
        return "missing_link_evidence"
    if (row.method != "root_mean_square" or evidence.contract_sha256 != policy.contract_sha256
            or origin.weight_version != policy.weight_sha256 or origin.weight_year != int(row.current[:4])):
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
    if (any(revision.headline_closed is not False for revision in record.superseded)
            and policy.reviewed_closed_revisions.get(row.current) != record.revision.digest):
        return "closed_revision_requires_review"
    return None


def headline_level(history, end, policy=None, policy_sha256=None):
    target = pd.Period(end, freq="M")
    result = HeadlineLevel(period=str(target), policy_sha256=policy_sha256)
    records = history.months if history is not None else {}
    if (selected := records.get(str(target))) is not None:
        result.coverage_pct = selected.headline.common_coverage_pct
        result.observed_through = selected.headline.observed_through
        result.observation_cutoff = selected.revision.provenance.observation_cutoff
        result.revision = selected.revision
    if policy is None:
        return result.model_copy(update={"reason": "policy_not_approved"})
    result.base_period, result.approval_id = policy.base_period, policy.approval_id
    base = pd.Period(policy.base_period, freq="M")
    if target < base:
        return result.model_copy(update={"reason": "before_base"})
    level, earlier = 100.0, None
    # The normalized base is usable only once its first adjacent link closes.
    final = max(target, base + 1)
    for period in pd.period_range(base + 1, final, freq="M"):
        record = records.get(str(period))
        if record is None:
            return result.model_copy(update={"reason": "missing_previous_level" if period < target else "missing_link"})
        if (problem := eligible(record, policy, earlier)) is not None:
            return result.model_copy(update={"reason": problem})
        complete = closed_relative(record, "headline")
        if complete is None and (period != target or target == base):
            return result.model_copy(update={"reason": "missing_previous_level"})
        level *= 1 + record.headline.monthly_pct / 100
        if not math.isfinite(level) or level <= 0:
            return result.model_copy(update={"reason": "invalid_link"})
        earlier = record.headline.link_evidence
    return result.model_copy(update={
        "level": 100.0 if target == base else level,
        "status": "accepted_closed" if complete is not None else "provisional",
    })
