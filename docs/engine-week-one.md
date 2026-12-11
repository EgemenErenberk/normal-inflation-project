# Week 1 calculation engine

Run from the repository root after installing `requirements.txt`:

```sh
python -m pytest backend/tests/test_engine_calculation.py backend/tests/test_engine_week_one.py backend/tests/test_engine_price_source.py
```

`backend.app.engine.relatives.monthly_relatives` compares consecutive month starts and returns matched price relatives, unmatched series and a quality report. The included A/B/C fixtures use synthetic inputs, with hand-derived expectations in `tests/fixtures/engine/expected.xlsx`.

For PostgreSQL, pass a session into `backend.app.services.engine_prices.postgres_price_repository` and call `monthly_relatives(repository, previous_month, current_month, "07")`. Category-level coverage, pack metadata and the daily raw price basis require verification against the actual database. The independent check of the expected fixture results is pending.
