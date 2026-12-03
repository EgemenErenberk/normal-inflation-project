import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, Mapping, Protocol

import pandas as pd
from pydantic import ValidationError

from .schema import PRICE_FIELDS, PriceRecord


class PriceRepository(Protocol):
    def fetch(
        self, start: date, end: date, coicop_code: str | None = None
    ) -> pd.DataFrame:
        """Fetch records in [start, end) for an optional COICOP prefix."""
        ...


def _frame(rows, start, end, coicop_code):
    records = []
    for number, row in enumerate(rows, start=1):
        try:
            record = PriceRecord.model_validate(row)
        except ValidationError as error:
            fields = ", ".join(str(item["loc"][0]) for item in error.errors())
            raise ValueError(f"Invalid price record {number}: {fields}") from error
        if start <= record.obs_date < end and (
            coicop_code is None or record.coicop_code.startswith(coicop_code)
        ):
            records.append(record.model_dump())
    return pd.DataFrame.from_records(records, columns=[*PRICE_FIELDS, "currency"])


@dataclass(frozen=True)
class CsvPriceRepository:
    path: Path

    def fetch(self, start, end, coicop_code=None):
        if start >= end:
            raise ValueError("start must precede end")
        with self.path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            missing = set(PRICE_FIELDS).difference(reader.fieldnames or [])
            if missing:
                raise ValueError(f"Missing CSV columns: {', '.join(sorted(missing))}")
            return _frame(reader, start, end, coicop_code)


@dataclass(frozen=True)
class QueryPriceRepository:
    """Adapt a backend query that accepts date bounds and an optional category."""

    query: Callable[[date, date, str | None], Iterable[Mapping[str, object]]]

    def fetch(self, start, end, coicop_code=None):
        if start >= end:
            raise ValueError("start must precede end")
        return _frame(self.query(start, end, coicop_code), start, end, coicop_code)
