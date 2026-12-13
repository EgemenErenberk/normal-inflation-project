"""Prepare reviewed preview chain levels without activating or approving an export."""
from argparse import ArgumentParser
from hashlib import sha256
import math
from pathlib import Path

import pandas as pd
from pydantic import BaseModel, Field

from .preliminary_export import DashboardExport, Identifier, ValidatedIndex
from .preliminary_history import closed_relative, imported_records, index_identity, link_token, read_history, verified_chain
from .preliminary_inflation import Month


class ReviewedLink(BaseModel):
    relative: float = Field(gt=0, allow_inf_nan=False)
    evidence: Identifier


class LinkReview(BaseModel):
    export_sha256: str
    reviewer: Identifier
    coverage_basis: Identifier
    series: Identifier
    base_period: Month
    links: dict[Month, ReviewedLink] = Field(default_factory=dict)


def draft_chain(raw, review_raw, history=None):
    source = DashboardExport.model_validate_json(raw)
    review = LinkReview.model_validate_json(review_raw)
    if (sha256(raw).hexdigest() != review.export_sha256 or source.validated_indices
            or not source.methodology_version or not source.weight_version):
        raise ValueError("Chain review must identify the exact index-free export and its methodology/weights")
    evidence = sha256(review_raw).hexdigest()
    series = review.series
    candidate = {row.headline.current: row for row in imported_records(source)}
    committed = history.months if history is not None else {}
    keys = sorted(candidate)
    if series not in {"headline", *candidate[keys[0]].categories}:
        raise ValueError("Unknown chain series")
    if set(review.links) != set(keys) - {review.base_period}:
        raise ValueError("Every non-anchor comparison needs one reviewed adjacent link")
    results = {}
    for month in keys:
        record = candidate[month]
        relative = closed_relative(record, series)
        if relative is None or month < review.base_period:
            raise ValueError(f"Chain requires an eligible closed comparison: {month}")
        previous = str(pd.Period(month, freq="M") - 1)
        prior = candidate.get(previous) or committed.get(previous)
        point = ValidatedIndex(
            level=100, series=series, base_period=review.base_period,
            methodology=(record.revision.provenance.headline_method if series == "headline"
                         else record.revision.provenance.category_method),
            methodology_version=source.methodology_version, weight_version=source.weight_version,
            validation_id=review.links[month].evidence if month != review.base_period else review.coverage_basis,
            chain_evidence=evidence,
        )
        if month != review.base_period:
            if (previous not in results and not verified_chain(committed, previous, series)) or not prior:
                raise ValueError(f"Missing or invalid chain predecessor for {month}")
            former = prior.indices[series]
            if index_identity(former) != index_identity(point):
                raise ValueError(f"Incompatible method, weights or index basis for {month}")
            if not math.isclose(review.links[month].relative, relative, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(f"Reviewed relative disagrees with the selected calculation for {month}")
            point = ValidatedIndex.model_validate(dict(point.model_dump(), level=former.level * relative,
                                                      previous_token=link_token(prior, series)))
        record.indices[series] = point
        results[month] = {series: point}
    # This draft has no Phase 5.1 IndexReview. Import still needs its own review
    # of the exact new bytes and the declared chain basis.
    return source.model_copy(update={"validated_indices": results})


def draft_chains(raw, reviews, accepted_history=None):
    if not 1 <= len(reviews) <= 14:
        raise ValueError("Provide one review per selected headline or category series")
    combined = {}
    for review in reviews:
        draft = draft_chain(raw, review, accepted_history)
        for month, points in draft.validated_indices.items():
            selected = combined.setdefault(month, {})
            if selected.keys() & points.keys():
                raise ValueError("Duplicate reviewed series")
            selected.update(points)
    return draft.model_copy(update={"validated_indices": combined})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--link-review", type=Path, action="append", required=True)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = draft_chains(args.export.read_bytes(), [path.read_bytes() for path in args.link_review],
                          read_history(args.history))
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(result.model_dump_json())


if __name__ == "__main__":
    main()
