from .matching import SERIES_KEY


def matched_sample(comparison):
    matched = comparison["_merge"].eq("both")
    unmatched = comparison.loc[~matched, [*SERIES_KEY, "_merge"]].copy()
    report = {
        "matched_series": int(matched.sum()),
        "previous_only": int(comparison["_merge"].eq("left_only").sum()),
        "current_only": int(comparison["_merge"].eq("right_only").sum()),
        "match_rate": float(matched.mean()) if len(matched) else None,
    }
    return comparison.loc[matched].drop(columns="_merge").copy(), unmatched, report
