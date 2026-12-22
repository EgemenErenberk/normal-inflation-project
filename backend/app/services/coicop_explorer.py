"""Read-only COICOP rollups from accepted preliminary publication revisions."""

from collections import defaultdict, OrderedDict
import csv
from functools import lru_cache
from hashlib import sha256
import json
import math
from pathlib import Path
from threading import Lock
import unicodedata

from fastapi import HTTPException

from ..database import settings
from ..engine.common_basket import leaf_weights
from .preliminary_history import read_history
from .preliminary_rollover import activation_paths
from .publish_inflation import REPO, WEIGHT_PATH, inputs

ROOT = ""
LEVELS = {2, 3, 4, 5, 7}
_cache = OrderedDict()
_lock = Lock()


def close(left, right):
    return math.isclose(left, right, abs_tol=1e-10, rel_tol=1e-12)


@lru_cache(maxsize=1)
def reference():
    with (REPO / "data/coicop_hierarchy.csv").open(encoding="utf-8", newline="") as file:
        nodes = {row["code"]: row for row in csv.DictReader(file) if int(row["level"]) in LEVELS}
    children, descendants, paths = defaultdict(list), defaultdict(set), {}
    for code, row in nodes.items():
        children[row["parent_code"]].append(code)
        path = [code]
        while nodes[path[-1]]["parent_code"]:
            path.append(nodes[path[-1]]["parent_code"])
        paths[code] = tuple(reversed(path))
        if int(row["level"]) == 7:
            for node in (*path, ROOT):
                descendants[node].add(code)
    return nodes, children, paths, descendants


@lru_cache(maxsize=1)
def reference_weights():
    raw = WEIGHT_PATH.read_bytes()
    hierarchy, weights = inputs(weights_bytes=raw)
    allocated = leaf_weights(hierarchy, weights).set_index("code").weight_pct.to_dict()
    official = weights.set_index("code").weight_pct.to_dict()
    return sha256(raw).hexdigest(), allocated, official


def fold(value):
    return "".join(char for char in unicodedata.normalize("NFKD", value.casefold().replace("ı", "i"))
                   if not unicodedata.combining(char))


def search(query):
    terms = fold(query).split()
    for code, row in reference()[0].items():
        names = fold(f'{code} {row["name_tr"]} {row["name_en"]}')
        if all(term in names for term in terms):
            yield code


def headline_members(record, items, valid_rows, full_weight):
    headline = record.headline.jevons
    if not headline or headline.monthly_pct is None or not headline.link_evidence:
        return None, "missing_jevons_evidence"
    evidence = headline.link_evidence
    members = evidence.included_weights
    if (not valid_rows or not members or any(
        code not in items or items[code].monthly is None or weight <= 0
        or not close(items[code].weight, weight) for code, weight in members.items()
    )):
        return None, "jevons_reconciliation_failed"
    total = math.fsum(members.values())
    checked = math.fsum(items[code].monthly * weight for code, weight in members.items()) / total
    coverage = record.headline.common_coverage_pct
    if (record.headline.common_items != len(members)
            or (total > evidence.total_weight and not close(total, evidence.total_weight))
            or (full_weight is not None and not close(full_weight, evidence.total_weight))
            or (coverage is not None and not close(100 * total / evidence.total_weight, coverage))
            or not close(checked, headline.monthly_pct)
            or not close(checked, evidence.checked_monthly_pct)):
        return None, "jevons_reconciliation_failed"
    return members, None


def collect(record):
    _, _, paths, descendants = reference()
    items, duplicates, valid_rows = {}, set(), True
    for division, category in record.categories.items():
        for item in category.items:
            path = paths.get(item.code)
            if path is None or item.code not in descendants[ROOT] or path[0] != division or item.weight <= 0:
                valid_rows = False
            elif item.code in items or item.code in duplicates:
                items.pop(item.code, None)
                duplicates.add(item.code)
                valid_rows = False
            else:
                items[item.code] = item

    provenance = record.revision.provenance
    digest, reference_allocated, official_weights = reference_weights()
    known_weights = provenance.weight_version == digest and provenance.weight_year in (None, 2026)
    if known_weights and any(not close(item.weight, reference_allocated[code]) for code, item in items.items()):
        valid_rows = False
    allocated = {code: item.weight for code, item in items.items()} if valid_rows else {}
    if known_weights:
        allocated = reference_allocated
    full_weight = math.fsum(allocated.values()) if descendants[ROOT] <= allocated.keys() else None
    members, reason = headline_members(record, items, valid_rows, full_weight)
    total = math.fsum(members.values()) if members else None
    local = {code: item.weight for code, item in items.items() if item.monthly is not None}
    selected = members if members is not None else local

    result = {}
    for code in paths:
        leaves = descendants[code]
        included = sorted(leaves & selected.keys())
        covered = math.fsum(selected[leaf] for leaf in included)
        numerator = math.fsum(items[leaf].monthly * selected[leaf] for leaf in included)
        local_leaves = sorted(leaves & local.keys())
        local_weight = math.fsum(local[leaf] for leaf in local_leaves)
        local_rate = (math.fsum(items[leaf].monthly * local[leaf] for leaf in local_leaves) / local_weight
                      if local_weight else None)
        display_rate = numerator / covered if covered else local_rate
        basis = None
        if display_rate is not None:
            basis = "headline_basket" if members is not None and covered else "published_category_items"
        full = math.fsum(allocated[leaf] for leaf in sorted(leaves)) if leaves and leaves <= allocated.keys() else None
        official = official_weights.get(code) if known_weights else None
        # An empty node has a measured zero coverage if the basket exists, and no observed rate.
        measured = members is not None or (valid_rows and bool(leaves & items.keys()))
        result[code] = {
            "monthly_inflation_pct": display_rate,
            "category_item_inflation_pct": local_rate,
            "rate_basis": basis,
            "contribution_pp": numerator / total if total and included else None,
            "contribution_unavailable_reason": reason if members is None else None if included else "no_comparable_items",
            "official_weight_pct": official,
            "allocated_basket_weight_pct": full,
            "covered_weight_pct": covered if measured else None,
            "normalized_contribution_weight_pct": 100 * covered / total if total else None,
            "weight_source": ("official_reference_and_allocated_basket" if official is not None else
                              ("allocated_leaf_weights" if known_weights else "published_item_weights") if full is not None else None),
            "coverage_pct": 100 * covered / full if measured and full else None,
            "comparable_item_count": len(included) if measured else None,
            "availability": "available" if display_rate is not None else "unavailable",
        }
    return result


_EVIDENCE = {"research_weights", "provisional_ingestion_recoveries"}


def _legacy_object(pairs):
    # Older Pydantic models ignore extra fields before validating the revision digest.
    obj = dict(pairs)
    if len(obj) != len(pairs) or any(obj.get(key) is not None for key in _EVIDENCE):
        raise ValueError("Ambiguous or unsupported publication evidence")
    return obj


def _identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=4)
def _check_legacy_file(path, identity, section):
    # Cache successful checks only, never the raw documents or a digest-only verdict.
    raw = json.loads(path.read_bytes(), object_pairs_hook=_legacy_object)
    if (not isinstance(raw, dict) or raw.get("format") != 1
            or not isinstance(raw.get(section), dict if section == "months" else list)
            or _identity(path) != identity):
        raise ValueError("Invalid or changing publication")


def _publication_evidence(record):
    fields = _EVIDENCE.intersection(type(record.headline).model_fields)
    if fields == _EVIDENCE:
        return record.headline.research_weights, record.headline.provisional_ingestion_recoveries

    try:
        export, history = activation_paths(settings.PRELIMINARY_ROLLOVER_ROOT,
                                           settings.PRELIMINARY_EXPORT_PATH, settings.PRELIMINARY_HISTORY_PATH)
        if fields or not history:
            raise ValueError("Unsupported comparison model or missing history")
        path = Path(history).absolute()
        identity = _identity(path)
        _check_legacy_file(path, identity, "months")
        if export:
            source = Path(export).absolute()
            _check_legacy_file(source, _identity(source), "comparisons")
        # Bind the raw check to the exact digest-validated record served by history_for_api.
        current = read_history(path)
        if current.months.get(record.headline.current) is not record or _identity(path) != identity:
            raise ValueError("Cannot verify the selected legacy revision")
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Yayın kanıtları mevcut geçmiş okuyucusuyla doğrulanamadı.") from exc
    return None, None


def rollups(record):
    _publication_evidence(record)
    return _rollups(record)


def _rollups(record):
    # The history reader verifies the result digest, including the item rows and Jevons evidence.
    key = record.revision.digest
    with _lock:
        if key not in _cache:
            _cache[key] = collect(record)
            if len(_cache) > 4:
                _cache.popitem(last=False)
        _cache.move_to_end(key)
        return _cache[key]


def node(code, period, record, *, identity=True):
    nodes, children, paths, _ = reference()
    row = nodes[code]
    result = {"period": period, "methodology": "jevons_weighted"}
    if identity:
        result.update(code=code, parent_code=row["parent_code"] or None, name_tr=row["name_tr"],
                      name_en=row["name_en"], level=int(row["level"]), has_children=bool(children[code]),
                      breadcrumbs=[{"code": key, "name_tr": nodes[key]["name_tr"], "name_en": nodes[key]["name_en"]}
                                   for key in paths[code]])
    if record is not None:
        weights, recoveries = _publication_evidence(record)
        result.update(_rollups(record)[code])
        revision = record.revision
        result.update(
            revision=revision.number, revision_digest=revision.digest,
            weight_identity=revision.provenance.weight_version,
            weight_year=revision.provenance.weight_year or (weights.year if weights else None),
            weight_status=weights.status if weights else None,
            observation_cutoff=revision.provenance.observation_cutoff,
            publication_status=record.headline.status,
            provisional=revision.headline_closed is not True or bool(recoveries),
            provisional_ingestion_recoveries=recoveries or [],
        )
    else:
        result.update(dict.fromkeys((
            "monthly_inflation_pct", "category_item_inflation_pct", "rate_basis", "contribution_pp", "official_weight_pct",
            "allocated_basket_weight_pct", "covered_weight_pct", "normalized_contribution_weight_pct",
            "weight_source", "coverage_pct", "comparable_item_count", "revision", "revision_digest",
            "weight_identity", "weight_year", "weight_status", "observation_cutoff", "publication_status", "provisional",
        )), availability="unavailable", contribution_unavailable_reason="missing_publication",
            provisional_ingestion_recoveries=[])
    return result
