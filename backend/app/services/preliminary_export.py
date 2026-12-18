"""Export dashboard-only results from an existing committed engine/archive pair."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import pandas as pd
from pydantic import BaseModel, Field, StringConstraints

from ..engine import category_index, common_basket, publication_stats
from ..engine.publication_metadata import GROUPS, committed_observations, read_json, version_path
from ..engine.publication_stats import ProductStore
from . import observation_archive
from .category_inflation import CategoryPeriodDetail
from .incremental_index import exclusive, sync_dir
from .index_checkpoints import MIB, usage
from .preliminary_inflation import ComparisonArtifact, Month, PreliminaryComparison, ProvisionalIngestionRecovery
from .publish_inflation import WEIGHT_PATH, inputs, read_items


class ExportInfo(BaseModel):
    format: Literal[1]
    engine_version: str
    archive_version: str
    archive_guarantee: Literal["full_reconciliation", "metadata_change_aware_preview"]
    reference_period: Month
    observation_start: date
    observation_cutoff: date
    calculated_at: datetime
    exported_at: datetime
    methodology_version: str | None = None
    weight_version: str | None = None
    weight_year: int | None = None
    provisional_ingestion_recoveries: list[ProvisionalIngestionRecovery] | None = None


Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ValidatedIndex(BaseModel):
    level: float = Field(gt=0, allow_inf_nan=False)
    series: Identifier
    base_period: Month
    methodology: Identifier
    methodology_version: Identifier
    weight_version: Identifier
    validation_id: Identifier
    previous_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    chain_evidence: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class CategoryHistory(BaseModel):
    base_period: Month
    historical_series: list[CategoryPeriodDetail]


class DashboardExport(ExportInfo):
    comparisons: list[PreliminaryComparison]
    categories: dict[str, CategoryHistory]
    validated_indices: dict[Month, dict[str, ValidatedIndex]] = Field(default_factory=dict)


@lru_cache(maxsize=2)
def read_revision(path, revision):
    return DashboardExport.model_validate_json(path.read_bytes())


def read_export(path):
    if not path:
        return None
    file = Path(path)
    try:
        stat = file.stat()
    except FileNotFoundError:
        return None
    return read_revision(file, (stat.st_ino, stat.st_mtime_ns, stat.st_size))


def committed_pair(root, engine_id):
    engine = version_path(root, engine_id)
    state = read_json(engine / "state.json")
    scope = state["coverage"]
    provenance = scope.get("archive", {})
    if (state["format"] != 1 or state["status"] != "complete"
            or scope.get("strategy") != "observation_archive"
            or provenance.get("guarantee") not in {"full_reconciliation", observation_archive.CHANGE_AWARE}):
        raise ValueError("Unsupported preliminary engine provenance")
    archive = version_path(root / "archive", provenance.get("version"))
    marker = observation_archive.validate(archive)
    if (marker["guarantee"] != provenance["guarantee"] or marker["window"] != state["window"]
            or marker["sources"] != scope["sources"] or marker["sources"].keys() != GROUPS):
        raise ValueError("Engine and committed archive provenance disagree")
    # Archive inputs are immutable hardlinks in an archive-backed engine version.
    copied = {p.relative_to(engine / "inputs").as_posix() for p in (engine / "inputs").rglob("*.parquet")}
    if copied != marker["files"].keys() or any(
            not (engine / "inputs" / p).samefile(archive / "inputs" / p) for p in copied):
        raise ValueError("Engine input files do not match the committed archive")
    provisional = marker.get("provisional_ingestion_recoveries", [])
    if provisional:
        provenance = {**provenance, "provisional_ingestion_recoveries": [
            ProvisionalIngestionRecovery(schema_name=entry["schema"], failed_run_id=entry["rows"][0][1][1:],
                                         recovery_run_id=entry["rows"][1][1][1:], provenance=entry["provenance"])
            for entry in provisional
        ]}
    return engine, state, provenance


def preview_references(window, *, weight_year=None, weights_path=None, closing_month=None, complete_after_days=7,
                       previous_year_weights=False):
    first, last = (pd.Timestamp(window[key]) for key in ("from", "until"))
    year = weight_year or 2026
    if (weight_year is None) != (weights_path is None):
        raise ValueError("Provide both an explicit weight year and its weight file")
    if weight_year is None and closing_month is None and (first.year != year or last.year != year):
        raise ValueError("Preview export only supports observation windows inside the 2026 weight year without explicit weights")
    target_year = int((closing_month or window.get("base") or window["until"])[:4])
    if previous_year_weights and (weight_year is None or year != target_year - 1):
        raise ValueError("Previous-year preview requires explicit preceding-year weights")
    if "base" in window and pd.Period(window["base"], freq="M").year != (target_year if previous_year_weights else year):
        raise ValueError("Reference period and weight year differ")
    applicable_year = target_year if previous_year_weights else year
    if first.year != applicable_year and not (first.year == applicable_year - 1 and first.month == 12):
        raise ValueError("Only December input overlap is supported before the weight year")
    if closing_month is not None:
        closing = pd.Period(closing_month, freq="M")
        end = closing.end_time.normalize()
        if (str(closing) != closing_month or closing.year != applicable_year or not first <= end <= last
                or (window.get("base") and closing < pd.Period(window["base"], freq="M"))
                or last > end + pd.Timedelta(days=complete_after_days)):
            raise ValueError("Unexpected closing-month scope or observation cutoff")
    elif last.year != applicable_year:
        raise ValueError("Requested comparisons extend past the configured weight year")
    raw = (weights_path or WEIGHT_PATH).read_bytes()
    hierarchy, weights = inputs(weights_bytes=raw)
    if set(weights["year"]) != {year}:
        raise ValueError(f"Preview export requires the {year} reference weight table")
    return hierarchy, weights, sha256(raw).hexdigest()


def build_export(engine, state, provenance, scratch, scratch_bytes, batch_rows, check_disk, *,
                 weight_year=None, weights_path=None, closing_month=None, comparison_month=None, previous_year_weights=False):
    source, info = committed_observations(engine, state)
    context, settings = category_index.observation_context(source, info)
    calculated = datetime.fromisoformat(info["run_at"])
    if calculated.utcoffset() is None:
        raise ValueError("Engine calculation time requires a timezone")
    hierarchy, weights, weight_version = preview_references(
        state["window"], weight_year=weight_year, weights_path=weights_path,
        closing_month=closing_month, complete_after_days=settings.complete_after_days,
        previous_year_weights=previous_year_weights,
    )
    leaves = common_basket.leaf_weights(hierarchy, weights)
    target = closing_month or comparison_month
    if provenance.get("provisional_ingestion_recoveries") and target is None:
        raise ValueError("Provisional ingestion recovery requires an explicitly scoped comparison or closing month")
    if comparison_month and (closing_month or comparison_month != source["until"][:7]):
        raise ValueError("A current comparison must match the committed cutoff month")
    contract = headline_contract(state["configuration"], hierarchy)
    from . import jevons_headline
    jevons_contract = jevons_headline.contract_digest(contract) if contract else None
    names = hierarchy.set_index("code").name_tr.to_dict()
    items = read_items(engine, settings.reference)
    paths = sorted((engine / "product_prices_month").glob("division=*.parquet"))
    expected = set(state["divisions"])
    if not expected or any({p.stem.partition("=")[2] for p in candidates} != expected for candidates in (
        paths, list((engine / "item_index_month").glob("division=*.parquet")),
    )):
        raise ValueError("Engine monthly artifacts do not match committed divisions")
    if items.empty or not items.period.between(settings.reference, source["until"][:7]).all():
        raise ValueError("Invalid monthly item artifact window")

    comparisons, jevons_inputs = [], {}
    categories = {code: CategoryHistory(base_period=settings.reference, historical_series=[]) for code in sorted(GROUPS)}
    with closing(sqlite3.connect(scratch)) as db:
        store = ProductStore(db, scratch_bytes)
        store.load(paths, first=str(pd.Period(comparison_month, freq="M") - 1) if comparison_month else source["from"][:7],
                   last=target or source["until"][:7],
                   batch_rows=batch_rows, disk_check=check_disk)
        stats = store.statistics()
        months = set(stats.index.get_level_values(0))
        for current in sorted(months):
            previous = str(pd.Period(current, freq="M") - 1)
            if (current < settings.reference or previous not in months
                    or (target and current != target)):
                continue
            report, _, summary = store.comparison(stats, items, leaves, previous, current, settings, source["source_groups"])
            if summary["monthly_pct"] is not None and not summary.get("independent_total_check"):
                raise ValueError("Comparison is missing the independent validation")
            evidence = None
            if contract and summary.get("independent_item_check") and summary.get("independent_total_check"):
                evidence = {
                    "contract_sha256": contract, "observation_start": source["from"],
                    "total_weight": summary["basket_weight_pct"],
                    "included_weights": report.loc[report.included, "weight_pct"].to_dict(),
                    "checked_monthly_pct": summary["independent_total_check"]["monthly_pct"],
                    "complete_after_days": settings.complete_after_days,
                }
            artifact = ComparisonArtifact.model_validate(dict(
                summary, calculated_at=calculated, observation_cutoff=source["until"],
                provisional_ingestion_recoveries=provenance.get("provisional_ingestion_recoveries"),
                research_weights={"year": weight_year or 2026, "identity": weight_version,
                                  "status": "previous_year_preview" if previous_year_weights else "annual_weights"}
                if previous_year_weights or (weight_year is not None and weight_year != 2026) else None,
                exclusion_reasons=dict(Counter(str(reason) for reason in report.loc[~report.included, "reason"])),
                link_evidence=evidence,
            ))
            comparisons.append(artifact.comparison(retain_partial_counts=True))
            included = report.loc[report.included, ["weight_pct", "jevons_relative"]]
            jevons_inputs[current] = (dict(zip(included.index, included.itertuples(index=False, name=None))), evidence)
            check_disk()
        periods = {row.current for row in comparisons}
        for division, row in store.categories(stats, context, settings, leaves.set_index("code"), names):
            if row["current_period"] in periods:
                # October is a link input in this engine version. A zero for
                # standalone previous-period coverage is not independently established.
                if row["current_period"] == settings.reference and row["previous_period_coverage"] == 0:
                    row["previous_period_coverage"] = None
                categories[division].historical_series.append(CategoryPeriodDetail.model_validate(row))
            check_disk()
    if not comparisons or any(len(c.historical_series) != len(comparisons) for c in categories.values()):
        raise ValueError("Incomplete preliminary comparison or category history")
    for index, comparison in enumerate(comparisons):
        included, evidence = jevons_inputs[comparison.current]
        comparison.jevons = jevons_headline.reconcile(
            included, {code: category.historical_series[index] for code, category in categories.items()},
            lambda checked: dict(evidence, contract_sha256=jevons_contract, checked_monthly_pct=checked)
            if evidence and jevons_contract else None,
        )
    return DashboardExport(format=1, engine_version=engine.name, archive_version=provenance["version"],
                           archive_guarantee=provenance["guarantee"], reference_period=settings.reference,
                           observation_start=source["from"], observation_cutoff=source["until"], calculated_at=calculated,
                           exported_at=datetime.now(timezone.utc), comparisons=comparisons, categories=categories,
                           methodology_version=info["version"],
                           weight_version=weight_version, weight_year=weight_year or 2026,
                           provisional_ingestion_recoveries=provenance.get("provisional_ingestion_recoveries"))


def headline_contract(config, hierarchy):
    names = ("product_index.py", "bounded_product_index.py", "unit_normalization_2026_EN.py")
    inputs = config.get("input_contract", {})
    if any(not inputs.get(name) for name in names):
        return None
    definition = {"method": "root_mean_square", "schema": 1, "methodology": config["methodology"],
                  "settings": {key: value for key, value in config["settings"].items() if key != "reference"},
                  "inputs": {name: inputs[name] for name in names},
                  "aggregation": {module.__name__: sha256(Path(module.__file__).read_bytes()).hexdigest()
                                  for module in (publication_stats, common_basket)},
                  "hierarchy": hierarchy.to_dict(orient="records")}
    return sha256(json.dumps(definition, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def export(state, engine_id, output, *, batch_rows=4096, scratch_mib=384, min_free_mib=256,
           weight_year=None, weights_path=None, closing_month=None, comparison_month=None, previous_year_weights=False):
    state, output = state.resolve(), output.resolve()
    if output.is_relative_to(state) or min(batch_rows, scratch_mib) < 1 or min_free_mib < 0:
        raise ValueError("Export outside the source state with positive batch and scratch limits")
    output.parent.mkdir(parents=True, exist_ok=True)
    with exclusive(output.parent):
        previous = read_export(output)
        engine, manifest, provenance = committed_pair(state, engine_id)
        with TemporaryDirectory(prefix=".preliminary-", dir=output.parent) as temp:
            stage = Path(temp)
            floor = min_free_mib * MIB
            budget = min(scratch_mib * MIB, shutil.disk_usage(stage).free - floor)
            if budget < MIB:
                raise OSError("Insufficient filesystem headroom for preliminary export")

            def check_disk():
                if usage((stage,))[stage.name] > budget or shutil.disk_usage(stage).free < floor:
                    raise OSError("Preliminary export scratch budget or filesystem reserve exceeded")

            # Keep SQLite's spill files next to the database, within the monitored
            # scratch directory. This CLI is a dedicated single export process.
            old_tmp = os.environ.get("SQLITE_TMPDIR")
            os.environ["SQLITE_TMPDIR"] = str(stage)
            try:
                scratch = stage / "products.sqlite"
                result = build_export(engine, manifest, provenance, scratch, budget, batch_rows, check_disk,
                                      weight_year=weight_year, weights_path=weights_path, closing_month=closing_month,
                                      comparison_month=comparison_month, previous_year_weights=previous_year_weights)
            finally:
                if old_tmp is None:
                    os.environ.pop("SQLITE_TMPDIR", None)
                else:
                    os.environ["SQLITE_TMPDIR"] = old_tmp
            if previous and (previous.reference_period != result.reference_period
                             or previous.observation_cutoff > result.observation_cutoff
                             or previous.calculated_at > result.calculated_at
                             or {row.current for row in previous.comparisons} - {row.current for row in result.comparisons}):
                raise ValueError("Export would replace fresher results or remove an existing comparison")
            if not (engine / "state.json").is_file():
                raise ValueError("Engine generation disappeared during export")
            scratch.unlink()
            candidate = stage / "dashboard.json"
            with candidate.open("w", encoding="utf-8") as handle:
                handle.write(result.model_dump_json())
                handle.flush()
                os.fsync(handle.fileno())
            check_disk()
            os.replace(candidate, output)
            sync_dir(output.parent)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--engine-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-rows", type=int, default=4096)
    parser.add_argument("--scratch-mib", type=int, default=384)
    parser.add_argument("--min-free-mib", type=int, default=256)
    parser.add_argument("--weight-year", type=int)
    parser.add_argument("--weights-path", type=Path)
    parser.add_argument("--closing-month")
    parser.add_argument("--comparison-month", help="Export only the committed cutoff month's comparison")
    parser.add_argument("--previous-year-weights", action="store_true")
    args = parser.parse_args()
    result = export(args.state, args.engine_version, args.output, batch_rows=args.batch_rows,
                    scratch_mib=args.scratch_mib, min_free_mib=args.min_free_mib, weight_year=args.weight_year,
                    weights_path=args.weights_path, closing_month=args.closing_month, comparison_month=args.comparison_month,
                    previous_year_weights=args.previous_year_weights)
    print(json.dumps(dict(engine_version=result.engine_version, archive_version=result.archive_version,
                          comparisons=[row.current for row in result.comparisons],
                          methods={row.current: {"root_mean_square": row.monthly_pct is not None,
                                                 "jevons": row.jevons.monthly_pct is not None,
                                                 "jevons_unavailable_reason": row.jevons.unavailable_reason}
                                   for row in result.comparisons})))


if __name__ == "__main__":
    main()
