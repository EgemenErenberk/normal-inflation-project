"""Reconcile the direct Jevons headline against the exported category artifact."""

import argparse
from hashlib import sha256
from inspect import getsource
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .preliminary_inflation import JevonsComparison


def contract_digest(rms_contract):
    return sha256(f"jevons:1:{rms_contract}:{getsource(reconcile)}".encode()).hexdigest()


def reconcile(included, category_rows, evidence):
    if not included:
        return JevonsComparison(unavailable_reason="no_common_items")

    unavailable = JevonsComparison(unavailable_reason="category_reconciliation_failed")
    groups = {}
    seen = set()
    for code, category in category_rows.items():
        selected = [item for item in category.items if item.monthly is not None]
        weights = []
        for item in selected:
            if item.code in seen or not item.code.startswith(code) or item.code not in included:
                return unavailable
            weight, relative = included[item.code]
            if not (math.isfinite(relative) and relative > 0 and weight > 0
                    and math.isclose(item.weight, weight, rel_tol=1e-12)
                    and math.isclose(item.monthly, 100 * (relative - 1), abs_tol=1e-10)):
                return unavailable
            weights.append(weight)
            seen.add(item.code)
        if weights:
            if category.monthly_inflation is None or category.comparable_item_count != len(weights):
                return unavailable
            division_weight = math.fsum(item.weight for item in category.items)
            if (not division_weight or category.common_coverage is None
                    or not math.isclose(category.common_coverage, 100 * math.fsum(weights) / division_weight,
                                        rel_tol=1e-12, abs_tol=1e-10)):
                return unavailable
            groups[code] = math.fsum(weights) * category.monthly_inflation
        elif category.monthly_inflation is not None:
            return unavailable

    if seen != included.keys():
        return unavailable
    total = math.fsum(weight for weight, _ in included.values())
    headline = 100 * math.fsum(weight * (relative - 1) for weight, relative in included.values()) / total
    checked = math.fsum(groups.values()) / total
    # Independent aggregation uses the unrounded item and category values.
    if not math.isclose(headline, checked, rel_tol=1e-12, abs_tol=1e-10):
        return unavailable
    return JevonsComparison(monthly_pct=headline, link_evidence=evidence(checked))


def recover_comparison(comparison, groups):
    evidence = comparison.link_evidence
    if not evidence or comparison.method != "root_mean_square" or comparison.monthly_pct is None:
        return None
    if (comparison.common_items != len(evidence.included_weights)
            or not math.isclose(comparison.monthly_pct, evidence.checked_monthly_pct, abs_tol=1e-10)):
        return None
    weight = math.fsum(evidence.included_weights.values())
    if (comparison.common_coverage_pct is None
            or not math.isclose(comparison.common_coverage_pct, 100 * weight / evidence.total_weight, abs_tol=1e-10)):
        return None
    values = {item.code: item.monthly for group in groups.values() for item in group.items if item.monthly is not None}
    if set(values) != evidence.included_weights.keys():
        return None
    included = {code: (weight, 1 + values[code] / 100) for code, weight in evidence.included_weights.items()}
    result = reconcile(included, groups, lambda checked: evidence.model_copy(update={
        "contract_sha256": contract_digest(evidence.contract_sha256), "checked_monthly_pct": checked,
    }))
    return result if result.monthly_pct is not None else None


def enrich_export(export):
    """Recover links from exact category items and a legacy validated basket membership."""
    groups = {(code, row.current_period): row for code, history in export.categories.items()
              for row in history.historical_series}
    for comparison in export.comparisons:
        if comparison.jevons is None:
            comparison.jevons = recover_comparison(comparison, {
                code: groups[(code, comparison.current)] for code in export.categories
            })
    return export


def main():
    from .preliminary_export import read_export

    parser = argparse.ArgumentParser(description="Stage a Jevons enrichment from an existing validated export")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.source.resolve() == args.output.resolve():
        parser.error("Choose a new output file")
    export = read_export(args.source)
    if export is None:
        parser.error("Source export is missing")
    before = {row.current for row in export.comparisons if row.jevons is not None}
    enrich_export(export)
    enriched = [row.current for row in export.comparisons if row.jevons is not None and row.current not in before]
    if not enriched:
        parser.error("No legacy month has sufficient compatible item-level evidence")
    with TemporaryDirectory(dir=args.output.parent) as tmp:
        candidate = Path(tmp) / "candidate.json"
        with candidate.open("w", encoding="utf-8") as handle:
            handle.write(export.model_dump_json())
            handle.flush()
            os.fsync(handle.fileno())
        os.link(candidate, args.output)
    print("Staged Jevons periods:", ", ".join(enriched))


if __name__ == "__main__":
    main()
