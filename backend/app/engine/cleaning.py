from collections import Counter
import math

import pandas as pd

from .unit_normalization_2026_EN import FACTORS, parse_price

OBSERVATION_KEY = ["product_key", "obs_date", "source"]


def deduplicate(frame):
    # Exact duplicates are harmless. Conflicting observations require review.
    unique = frame.drop_duplicates(OBSERVATION_KEY + ["price", "unit", "coicop_code"])
    conflicts = unique.duplicated(OBSERVATION_KEY, keep=False)
    return unique.loc[~conflicts].copy(), {
        "duplicates_removed": len(frame) - len(unique),
        "conflicting_records_removed": int(conflicts.sum()),
    }


def clean_prices(frame):
    counts = Counter({key: 0 for key in (
        "missing_price", "invalid_price", "nonpositive_price",
        "unsupported_currency", "unknown_unit",
    )})
    valid = []
    for record in frame.to_dict("records"):
        raw = record["price"]
        if raw is None or pd.isna(raw) or not str(raw).strip():
            counts["missing_price"] += 1
            continue
        currency = str(record["currency"]).upper()
        if currency not in {"TRY", "TL", "₺"}:
            counts["unsupported_currency"] += 1
            continue
        unit = FACTORS.get(record["unit"].casefold())
        if unit is None:
            counts["unknown_unit"] += 1
            continue
        raw_text = str(raw).strip()
        if not isinstance(raw, str):
            price = float(raw)
        else:
            try:
                price = float(raw_text)
            except ValueError:
                parsed = parse_price(raw_text)
                price = float(parsed) if parsed is not None else math.nan
        if not math.isfinite(price):
            counts["invalid_price"] += 1
            continue
        if price <= 0:
            counts["nonpositive_price"] += 1
            continue
        normalized_price = price / float(unit[1])
        if not math.isfinite(normalized_price):
            counts["invalid_price"] += 1
            continue
        valid.append(dict(record, price=normalized_price, unit=unit[0], currency="TRY"))
    cleaned, duplicate_counts = deduplicate(pd.DataFrame(valid, columns=frame.columns))
    return cleaned, {
        "input_rows": len(frame), "valid_rows": len(cleaned),
        **counts, **duplicate_counts,
    }
