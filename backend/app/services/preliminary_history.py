"""Small atomic history store for already validated preview results."""
from argparse import ArgumentParser
from collections import OrderedDict
from datetime import date, datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, model_validator

from ..engine.publication_metadata import GROUPS
from .jevons_headline import recover_comparison
from .category_inflation import CategoryPeriodDetail
from .incremental_index import exclusive, sync_dir
from .preliminary_export import DashboardExport, Identifier, ValidatedIndex
from .preliminary_inflation import Month, PreliminaryComparison, previous_year_preview

WINDOWS = {1, 3, 6, 12, 24, 36}
CATEGORY_METHOD = "jevons_weighted"
GUARANTEE_RANK = {"metadata_change_aware_preview": 0, "full_reconciliation": 1}
_last_good = OrderedDict()
_reader_lock = Lock()
logger = logging.getLogger(__name__)


class Provenance(BaseModel):
    engine_version: str
    archive_version: str
    archive_guarantee: Literal["full_reconciliation", "metadata_change_aware_preview"]
    reference_period: Month
    observation_cutoff: date
    calculated_at: datetime
    methodology_version: str | None = None
    weight_version: str | None = None
    weight_year: int | None = None
    headline_method: str | None = None
    category_method: str = CATEGORY_METHOD
    export_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class IndexReview(BaseModel):
    export_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: Identifier
    basis_evidence: Identifier
    chain_bases: dict[str, Month] = Field(default_factory=dict)


class Revision(BaseModel):
    number: int = Field(ge=1)
    accepted_at: datetime
    digest: str
    provenance: Provenance
    index_review: IndexReview | None = None
    headline_closed: bool | None = None


class MonthRecord(BaseModel):
    headline: PreliminaryComparison
    categories: dict[str, CategoryPeriodDetail]
    indices: dict[str, ValidatedIndex] = Field(default_factory=dict)
    revision: Revision
    superseded: list[Revision] = Field(default_factory=list)

    def index_matches_provenance(self, key, index):
        provenance = self.revision.provenance
        method = provenance.headline_method if key == "headline" else provenance.category_method
        review = self.revision.index_review
        basis = (review.chain_bases.get(key) if review and index.chain_evidence
                 else provenance.reference_period)
        return (review is not None and index.series == key
                and index.methodology == method and index.base_period == basis
                and index.methodology_version == provenance.methodology_version
                and index.weight_version == provenance.weight_version
                and (not index.previous_token or index.chain_evidence is not None))

    @model_validator(mode="after")
    def aligned(self):
        current = pd.Period(self.headline.current, freq="M")
        if (str(current - 1) != self.headline.previous or set(self.categories) != GROUPS
                or set(self.indices) - (GROUPS | {"headline"})
                or any((row.previous_period, row.current_period) != (self.headline.previous, self.headline.current)
                       for row in self.categories.values())):
            raise ValueError("Misaligned headline, category or index history")
        if any(not self.index_matches_provenance(key, index) for key, index in self.indices.items()):
            raise ValueError("Index identity, review or calculation provenance does not match")
        return self


class History(BaseModel):
    format: Literal[1] = 1
    months: dict[Month, MonthRecord] = Field(default_factory=dict)

    @model_validator(mode="after")
    def aligned(self):
        if any(period != row.headline.current for period, row in self.months.items()):
            raise ValueError("Invalid month key")
        return self


class PeriodResult(BaseModel):
    start: Month
    end: Month
    months: int
    monthly_or_cumulative_pct: float | None = None
    status: Literal["complete", "provisional", "partial_window", "unavailable"] = "unavailable"
    reason: Literal["missing_months", "no_validated_index", "incompatible_index",
                    "partial_window", "no_comparable_items", "invalid_chain"] | None = None
    missing_months: list[Month] = Field(default_factory=list)
    incomplete_window: bool = False


def result_digest(headline, categories, indices, provenance, review):
    payload = {"headline": headline.model_dump(
                   mode="json", exclude={name for name in ("link_evidence", "jevons", "research_weights",
                                                           "provisional_ingestion_recoveries")
                                         if getattr(headline, name) is None}),
               "categories": {code: row.model_dump(mode="json") for code, row in categories.items()},
               "indices": {code: row.model_dump(mode="json", exclude_none=True) for code, row in indices.items()},
               "provenance": provenance.model_dump(
                   mode="json", exclude={"export_sha256"} | (
                       {"weight_year"} if provenance.weight_year is None else set()))}
    if review is not None:
        payload["index_review"] = review.model_dump(
            mode="json", exclude={"chain_bases"} if not review.chain_bases else None)
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enrichment_baseline(record):
    if record.headline.jevons is None or not record.superseded:
        return None
    revision = record.revision
    original = record.superseded[-1]
    if original.provenance.calculated_at != revision.provenance.calculated_at:
        return None
    projected = result_digest(record.headline.model_copy(update={"jevons": None}), record.categories,
                              record.indices, revision.provenance, revision.index_review)
    return original if original.digest == projected else None


@lru_cache(maxsize=2)
def read_revision(path, identity):
    history = History.model_validate_json(path.read_bytes())
    for record in history.months.values():
        revision = record.revision
        if revision.digest != result_digest(record.headline, record.categories, record.indices,
                                            revision.provenance, revision.index_review):
            raise ValueError("Preliminary history result checksum mismatch")
    return history


def read_history(path):
    if not path:
        return None
    file = Path(path)
    info = file.stat()
    return read_revision(file, (info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size))


def history_for_api(path):
    if not path:
        return None, "unconfigured"
    key = Path(os.path.abspath(path))
    with _reader_lock:
        try:
            history = read_history(key)
        except (OSError, ValueError):
            if key not in _last_good:
                raise
            logger.warning("Serving last-good preliminary history after a read failure", exc_info=True)
            return _last_good[key], "stale"
        _last_good[key] = history
        _last_good.move_to_end(key)
        if len(_last_good) > 2:
            _last_good.popitem(last=False)
        return history, "current"


def imported_records(source: DashboardExport, index_review=None, *, export_sha256=None):
    periods = {row.current for row in source.comparisons}
    if (not periods or len(periods) != len(source.comparisons) or set(source.categories) != GROUPS
            or source.calculated_at.utcoffset() is None or set(source.validated_indices) - periods):
        raise ValueError("Invalid export periods, provenance or category scope")
    if source.validated_indices and index_review is None:
        raise ValueError("Validated indices require a separate reviewed basis attestation")
    categories = {code: {row.current_period: row for row in history.historical_series}
                  for code, history in source.categories.items()}
    for code, rows in categories.items():
        history = source.categories[code]
        if (set(rows) != periods or len(rows) != len(history.historical_series)
                or history.base_period != source.reference_period):
            raise ValueError(f"Invalid category history for {code}")
    provenance_fields = source.model_dump(exclude={"comparisons", "categories", "validated_indices"})
    for headline in source.comparisons:
        month = pd.Period(headline.current, freq="M")
        if (headline.provisional_ingestion_recoveries != source.provisional_ingestion_recoveries
                or (headline.provisional_ingestion_recoveries and source.validated_indices.get(headline.current))):
            raise ValueError(f"Invalid provisional ingestion provenance for {month}")
        weights = headline.research_weights
        if weights and ((weights.year, weights.identity) != (source.weight_year, source.weight_version)
                        or weights.year != month.year - int(previous_year_preview(headline))
                        or (previous_year_preview(headline) and source.validated_indices.get(headline.current))):
            raise ValueError(f"Invalid research weight provenance for {month}")
        if (headline.status == "unavailable" or month < pd.Period(source.reference_period, freq="M")
                or month.start_time.date() > source.observation_cutoff
                or (headline.observed_through is not None
                    and not month.start_time.date() <= headline.observed_through <= min(
                        month.end_time.date(), source.observation_cutoff))
                or (headline.status == "provisional" and (
                    headline.observed_through != month.end_time.date() or headline.source_failures))
                or (headline.monthly_pct is not None and (
                    headline.method != "root_mean_square" or headline.monthly_pct <= -100
                    or not headline.common_items or not 0 < (headline.common_coverage_pct or 0) <= 100 + 1e-9))):
            raise ValueError(f"Invalid comparison for {month}")
        inputs = dict(headline=headline, categories={code: rows[headline.current] for code, rows in categories.items()},
                      indices=source.validated_indices.get(headline.current, {}))
        if headline.jevons and headline.jevons.monthly_pct is not None and headline.link_evidence is not None:
            verified = recover_comparison(headline, inputs["categories"])
            if (verified is None or not math.isclose(headline.jevons.monthly_pct, verified.monthly_pct, abs_tol=1e-10)
                    or headline.jevons.link_evidence != verified.link_evidence):
                raise ValueError(f"Jevons comparison fails category or link reconciliation for {month}")
        provenance = Provenance.model_validate(dict(
            provenance_fields, headline_method=headline.method,
            export_sha256=export_sha256 if headline.link_evidence else None,
        ))
        review = index_review if inputs["indices"] else None
        digest = result_digest(**inputs, provenance=provenance, review=review)
        yield MonthRecord(**inputs, revision=Revision(number=1, accepted_at=datetime.now(timezone.utc),
                                                      digest=digest, provenance=provenance, index_review=review,
                                                      headline_closed=headline.status == "provisional"
                                                      and headline.engine_month_complete is True
                                                      and not previous_year_preview(headline)
                                                      and not headline.provisional_ingestion_recoveries))


def category_regressed(old, new):
    measures = ("monthly_inflation", "annual_inflation", "cumulative_inflation", "price_index",
                "previous_period_coverage", "current_period_coverage", "common_coverage",
                "observed_product_count", "comparable_product_count", "comparable_item_count")
    measured_items = {item.code for item in old.items if item.monthly is not None}
    return (any(getattr(old, field) is not None and getattr(new, field) is None for field in measures)
            or (old.calendar_window and not new.calendar_window)
            or (old.window_complete and not new.window_complete)
            or (old.last_observation_date is not None and (
                new.last_observation_date is None or new.last_observation_date < old.last_observation_date))
            or bool(measured_items - {item.code for item in new.items if item.monthly is not None}))


def index_identity(index):
    return (index.series, index.base_period, index.methodology, index.methodology_version,
            index.weight_version, bool(index.chain_evidence))


def link_token(record, series):
    row = record.headline if series == "headline" else record.categories[series]
    payload = [row.model_dump(mode="json", exclude={"jevons", "research_weights", "provisional_ingestion_recoveries"} | (
                              {"link_evidence"} if series == "headline" and row.link_evidence is None else set())),
               record.revision.provenance.model_dump(mode="json", exclude={"export_sha256"}),
               record.indices[series].model_dump(mode="json")]
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def closed_relative(record, series):
    if previous_year_preview(record.headline) or record.headline.provisional_ingestion_recoveries:
        return None
    if record.headline.status != "provisional":
        return None
    if series == "headline":
        rate = record.headline.monthly_pct if record.headline.engine_month_complete else None
    else:
        row = record.categories[series]
        rate = row.monthly_inflation if row.window_complete else None
    return 1 + rate / 100 if rate is not None and rate > -100 else None


def verified_chain(records, end, series):
    month = pd.Period(end, freq="M")
    record = records.get(str(month))
    last = record.indices.get(series) if record else None
    if not last or not last.chain_evidence:
        return False
    base = pd.Period(last.base_period, freq="M")
    if base > month:
        return False
    while month >= base:
        if not record or (point := record.indices.get(series)) is None:
            return False
        if (index_identity(point) != index_identity(last) or not record.index_matches_provenance(series, point)
                or (relative := closed_relative(record, series)) is None):
            return False
        if month == base:
            return point.previous_token is None and point.level == 100
        previous = records.get(str(month - 1))
        prior_point = previous.indices.get(series) if previous else None
        if (not prior_point or point.previous_token != link_token(previous, series)
                or not math.isclose(point.level, prior_point.level * relative, rel_tol=1e-12)):
            return False
        month -= 1
        record = previous
    return False


def import_export(source_path, history_path, *, review_path=None, initialize=False, enrich_jevons=False):
    source_path, history_path = source_path.resolve(), history_path.resolve()
    if source_path == history_path:
        raise ValueError("History must be separate from the dashboard export")
    raw = source_path.read_bytes()
    export_sha256 = sha256(raw).hexdigest()
    source = DashboardExport.model_validate_json(raw)
    review = IndexReview.model_validate_json(review_path.read_bytes()) if review_path else None
    if review and review.export_sha256 != export_sha256:
        raise ValueError("Index review does not attest this exact export")
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with exclusive(history_path.parent):
        try:
            history = read_history(history_path)
        except FileNotFoundError:
            if not initialize:
                raise FileNotFoundError("History is missing; restore it or explicitly authorize first initialization")
            history = History()
        months = history.months.copy()
        changed = 0
        for record in imported_records(source, review, export_sha256=export_sha256):
            month = record.headline.current
            previous = months.get(month)
            if previous is not None:
                if previous.revision.digest == record.revision.digest:
                    continue
                if record.headline.provisional_ingestion_recoveries and previous.revision.headline_closed is not False:
                    raise ValueError(f"Provisional recovery cannot replace a closed or unclassified result for {month}")
                old, new = previous.revision.provenance, record.revision.provenance
                enrichment = (enrich_jevons and previous.headline.jevons is None and record.headline.jevons is not None
                              and record.headline.jevons.monthly_pct is not None
                              and result_digest(record.headline.model_copy(update={"jevons": None}), record.categories,
                                                record.indices, new, record.revision.index_review) == previous.revision.digest)
                if enrichment and recover_comparison(previous.headline, previous.categories) != record.headline.jevons:
                    raise ValueError(f"Jevons enrichment does not match accepted source evidence for {month}")
                weight_promotion = (previous_year_preview(previous.headline) and not previous_year_preview(record.headline)
                                    and new.weight_year == int(month[:4]) and new.engine_version == old.engine_version
                                    and new.archive_version == old.archive_version and new.calculated_at == old.calculated_at)
                if not enrichment and ((new.calculated_at <= old.calculated_at and not weight_promotion)
                        or new.observation_cutoff < old.observation_cutoff
                        or (previous.headline.observed_through and (
                            not record.headline.observed_through
                            or record.headline.observed_through < previous.headline.observed_through))
                        or previous.headline.status == "provisional" and record.headline.status == "partial_window"
                        or previous.headline.monthly_pct is not None and record.headline.monthly_pct is None
                        or (previous.headline.jevons and previous.headline.jevons.monthly_pct is not None
                            and (not record.headline.jevons or record.headline.jevons.monthly_pct is None))):
                    raise ValueError(f"Stale, conflicting or weaker revision for {month}")
                if (GUARANTEE_RANK[new.archive_guarantee] < GUARANTEE_RANK[old.archive_guarantee]
                        or previous.indices.keys() - record.indices.keys()
                        or any(index_identity(previous.indices[key]) != index_identity(record.indices[key])
                               for key in previous.indices.keys() & record.indices.keys())
                        or any(category_regressed(previous.categories[code], record.categories[code]) for code in GROUPS)):
                    raise ValueError(f"Revision removes accepted category results, indices or reconciliation for {month}")
                record.revision.number = previous.revision.number + 1
                record.superseded = [*previous.superseded, previous.revision]
            months[month] = record
            changed += 1
        size = history_path.stat().st_size if not changed else None
        durability_warning = False
        if changed:
            with TemporaryDirectory(prefix=".history-", dir=history_path.parent) as stage:
                candidate = Path(stage) / "history.json"
                with candidate.open("w", encoding="utf-8") as handle:
                    handle.write(History(months=months).model_dump_json())
                    handle.flush()
                    os.fsync(handle.fileno())
                size = candidate.stat().st_size
                sync_dir(stage)
                os.replace(candidate, history_path)
                try:
                    sync_dir(history_path.parent)
                except OSError:
                    # The atomic rename is the commit point. Report the pending
                    # durability warning without misreporting a failed import.
                    logger.warning("Preliminary history committed but directory sync failed", exc_info=True)
                    durability_warning = True
        return {"changed": changed, "months": len(months), "bytes": size, "durability_warning": durability_warning}


def period_result(history, end, months, series="headline"):
    if months not in WINDOWS or series not in GROUPS | {"headline"}:
        raise ValueError("Unsupported period or series")
    last = pd.Period(end, freq="M")
    periods = [str(last - n) for n in range(months, -1, -1)]
    result = PeriodResult(start=periods[0], end=str(last), months=months)
    records = history.months if history is not None else {}
    if months == 1:
        record = records.get(str(last))
        if record is None:
            return result.model_copy(update={"reason": "missing_months", "missing_months": [str(last)]})
        row = record.headline if series == "headline" else record.categories[series]
        value = row.monthly_pct if series == "headline" else row.monthly_inflation
        partial = record.headline.status == "partial_window" or (
            series != "headline" and not row.calendar_window)
        status = ("partial_window" if partial else "complete" if series != "headline"
                  and row.calculation_status == "complete"
                  and record.revision.provenance.archive_guarantee == "full_reconciliation" else "provisional")
        return result.model_copy(update={"monthly_or_cumulative_pct": value,
                                         "status": status if value is not None or partial else "unavailable",
                                         "incomplete_window": partial,
                                         "reason": "no_comparable_items" if value is None else None})

    result.incomplete_window = any(
        record.headline.status == "partial_window" or (
            series != "headline" and not record.categories[series].calendar_window)
        for month in periods if (record := records.get(month)) is not None
    )
    missing = [month for month in periods if month not in records]
    if missing:
        return result.model_copy(update={"reason": "missing_months", "missing_months": missing})
    selected = [records[month] for month in periods]
    indices = [record.indices.get(series) for record in selected]
    if not all(indices):
        return result.model_copy(update={"reason": "no_validated_index"})
    signatures = {index_identity(index) for index in indices}
    if len(signatures) != 1 or any(not record.index_matches_provenance(series, index)
                                   for record, index in zip(selected, indices)):
        return result.model_copy(update={"reason": "incompatible_index"})
    if result.incomplete_window:
        return result.model_copy(update={"reason": "partial_window", "status": "partial_window"})
    if indices[-1].chain_evidence and not verified_chain(records, str(last), series):
        return result.model_copy(update={"reason": "invalid_chain"})
    value = 100 * (indices[-1].level / indices[0].level - 1)
    if not math.isfinite(value):
        return result.model_copy(update={"reason": "incompatible_index"})
    complete = (series != "headline" and all(record.categories[series].calculation_status == "complete"
                                            and record.revision.provenance.archive_guarantee == "full_reconciliation"
                                            for record in selected))
    return result.model_copy(update={"monthly_or_cumulative_pct": value,
                                     "status": "complete" if complete else "provisional"})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--index-review", type=Path)
    parser.add_argument("--initialize", action="store_true", help="Allow first creation of a missing history file")
    parser.add_argument("--enrich-jevons", action="store_true", help="Allow verified Jevons-only enrichment at the same calculation time")
    args = parser.parse_args()
    print(json.dumps(import_export(args.export, args.history, review_path=args.index_review, initialize=args.initialize,
                                   enrich_jevons=args.enrich_jevons)))


if __name__ == "__main__":
    main()
