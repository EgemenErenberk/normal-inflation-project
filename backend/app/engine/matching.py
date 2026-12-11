SERIES_KEY = ["product_key", "source", "unit", "coicop_code"]


def match_periods(previous, current):
    return previous.merge(
        current, on=SERIES_KEY, how="outer", indicator=True,
        suffixes=("_previous", "_current"), validate="one_to_one",
    )
