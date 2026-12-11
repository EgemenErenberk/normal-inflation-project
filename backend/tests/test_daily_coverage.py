from collections import Counter
from datetime import date
from sqlalchemy.exc import OperationalError

from backend.app.services import daily_coverage
from backend.app.services.daily_coverage import summarize


def test_source_summary_distinguishes_no_data_from_failed_query():
    end = date(2026, 12, 1)
    assert summarize({}, end, False) == {"status": "no_prices"}
    assert summarize({}, end, True) == {"status": "query_failed"}
    weekly = Counter({date(2026, 11, day): 1 for day in (2, 9, 16)})
    result = summarize(weekly, end, False)
    assert result["cadence"] == "weekly_observed"
    assert result["timing"] == "uncertain"
    daily = Counter({date(2026, 11, day): 1 for day in (14, 15, 16)})
    assert summarize(daily, end, True)["status"] == "partial_query"
    assert summarize(daily, end, False)["timing"] == "early_daily"


def test_timeout_retries_smaller_intervals(monkeypatch):
    class QueryCancelled(Exception):
        sqlstate = "57014"

    def read_chunk(group, start, end, timeout):
        if (end - start).days > 1:
            raise OperationalError("test", {}, QueryCancelled())
        return [(start, "source", 1)]

    monkeypatch.setattr(daily_coverage, "read_chunk", read_chunk)
    rows = list(daily_coverage.scan_interval("01", date(2026, 11, 1), date(2026, 11, 5), 45))
    assert [(start.day, end.day, status) for start, end, status, _ in rows] == [
        (1, 2, "ok"), (2, 3, "ok"), (3, 4, "ok"), (4, 5, "ok"),
    ]
