"""Read publication metadata from legacy runs and immutable incremental versions."""
from dataclasses import fields
from datetime import date
import json
from pathlib import Path
import re

import pandas as pd

from .product_index import Settings

GROUPS = {f"{i:02d}" for i in range(1, 14)}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_version(root):
    return version_path(root, read_json(root / "current.json")["version"])


def version_path(root, version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{32}", version):
        raise ValueError("Invalid generation identifier")
    return root / "versions" / version


def metadata(path):
    manifest = path / "state.json"
    if not manifest.is_file():
        groups = read_json(path / "groups.json")
        info = read_json(path / "index_run_info.json")
        groups.setdefault("from", info.get("first_day"))
        groups.setdefault("until", info.get("last_day"))
        return groups, info
    state = read_json(manifest)
    if state["format"] != 1 or state["status"] != "complete":
        raise ValueError("Incomplete or unsupported engine manifest")
    window, scope = state["window"], state["coverage"]
    archive = scope.get("archive")
    if archive and archive.get("guarantee") != "full_reconciliation":
        raise ValueError("Provisional observation archives are ineligible for publication")
    return committed_observations(path, state)


def committed_observations(path, state):
    """Decode observation dates from an already provenance-checked engine version."""
    window, scope = state["window"], state["coverage"]
    archive = scope.get("archive")
    base = window["base"]
    first, last = map(date.fromisoformat, (window["from"], window["until"]))
    reference = pd.Period(base, freq="M")
    if str(reference) != base or first != (reference - 1).start_time.date() or last < reference.start_time.date():
        raise ValueError("Invalid engine window")
    config = state["configuration"]
    method = config.get("methodology")
    settings = config["settings"]
    required = {"reference", "periods", "complete_after_days", "link_share", "link_base", "band"}
    if not method or required - settings.keys() or settings["reference"] != base or "month" not in settings["periods"]:
        raise ValueError("Invalid engine calculation settings")
    sources = scope["sources"]
    if not sources or sources.keys() - GROUPS or scope["scope"] != (
        "all_source_groups" if sources.keys() == GROUPS else "source_subset"
    ):
        raise ValueError("Invalid source scope")
    parts = list((path / "inputs").glob("source-*/*/*/*.parquet"))
    for source in sources.values():
        source["classified_first_by_month"] = {}
        source["classified_last_by_month"] = {}
    canonical_dates = {}
    for part in parts:
        source, division, day, _ = part.relative_to(path / "inputs").parts
        code = source.removeprefix("source-")
        observed = date.fromisoformat(day)
        if code not in sources or division not in GROUPS or not first <= observed <= last:
            raise ValueError("Cached observations outside manifest scope")
        month = day[:7]
        for field, choose in (("classified_first_by_month", min), ("classified_last_by_month", max)):
            dates = sources[code][field]
            dates[month] = choose(dates.get(month, day), day)
            canonical = canonical_dates.setdefault(division, {}).setdefault(field, {})
            canonical[month] = choose(canonical.get(month, day), day)
    for source in sources.values():
        source["first_observed_by_month"] = source["classified_first_by_month"]
        source["last_observed_by_month"] = source["classified_last_by_month"]
    observations = {division: {"first_observed_by_month": ranges["classified_first_by_month"],
                               "last_observed_by_month": ranges["classified_last_by_month"]}
                    for division, ranges in canonical_dates.items()}
    return dict(window, source_groups=sources, canonical_observations=observations), {
        "settings": settings, "run_at": state.get("calculated_at"), "version": method, "archive": archive,
        "first_day": window["from"], "last_day": window["until"],
    }


def category_settings(info):
    values = info["settings"]
    return Settings(**{field.name: values[field.name] for field in fields(Settings) if field.name in values})
