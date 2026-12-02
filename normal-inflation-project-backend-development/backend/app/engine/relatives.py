from datetime import date

from .cleaning import clean_prices
from .matching import SERIES_KEY, match_periods
from .missing import matched_sample


def monthly_relatives(repository, previous: date, current: date, category=None):
    expected_current = date(previous.year + (previous.month == 12), previous.month % 12 + 1, 1)
    if previous.day != 1 or current != expected_current:
        raise ValueError("Use consecutive month starts for previous and current")
    end = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
    cleaned, cleaning_report = clean_prices(repository.fetch(previous, end, category))
    previous_rows = cleaned.loc[cleaned["obs_date"] < current]
    current_rows = cleaned.loc[cleaned["obs_date"] >= current]
    before = previous_rows.groupby(SERIES_KEY, as_index=False)["price"].mean()
    after = current_rows.groupby(SERIES_KEY, as_index=False)["price"].mean()
    results, unmatched, match_report = matched_sample(match_periods(before, after))
    results["price_relative"] = results["price_current"] / results["price_previous"]
    return results, unmatched, {**cleaning_report, **match_report}
