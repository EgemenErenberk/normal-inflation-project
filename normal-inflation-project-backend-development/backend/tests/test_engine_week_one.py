import csv
from datetime import date
from pathlib import Path
from unittest import TestCase

from pandas.testing import assert_frame_equal

from backend.app.engine.aggregate import weighted_index
from backend.app.engine.io import CsvPriceRepository, QueryPriceRepository
from backend.app.engine.relatives import monthly_relatives

FIXTURES = Path(__file__).parent / "fixtures" / "engine"
OCT = date(2026, 10, 1)
NOV = date(2026, 11, 1)
DEC = date(2026, 12, 1)


class WeekOneTests(TestCase):
    def test_set_a_relatives_and_duplicate(self):
        results, unmatched, report = monthly_relatives(
            CsvPriceRepository(FIXTURES / "set_A.csv"), OCT, NOV
        )
        self.assertTrue(unmatched.empty)
        self.assertEqual(report["duplicates_removed"], 1)
        self.assertEqual(report["matched_series"], 3)
        self.assertEqual(report["input_rows"], 9)
        expected = {"A1": 1.1, "A2": 0.9, "A3": 1.21}
        for key, relative in zip(results.product_key, results.price_relative):
            self.assertAlmostEqual(relative, expected[key], delta=1e-9)

    def test_set_b_invalid_prices_and_missing_matches(self):
        results, unmatched, report = monthly_relatives(
            CsvPriceRepository(FIXTURES / "set_B.csv"), OCT, NOV
        )
        self.assertEqual(results.product_key.tolist(), ["B1"])
        self.assertAlmostEqual(results.price_relative.iloc[0], 1.2, delta=1e-9)
        self.assertEqual(set(unmatched.product_key), {"B2", "B3"})
        self.assertEqual(report["missing_price"], 1)
        self.assertEqual(report["nonpositive_price"], 2)
        self.assertEqual(report["invalid_price"], 1)
        self.assertEqual(report["unsupported_currency"], 1)
        self.assertEqual(report["unknown_unit"], 1)
        self.assertAlmostEqual(report["match_rate"], 1 / 3)

    def test_set_c_three_level_weights_applied_once(self):
        with (FIXTURES / "set_C.csv").open(newline="") as source:
            a, b, c, d = list(csv.DictReader(source))
        subgroup = weighted_index(
            [a["index"], b["index"]],
            [a["weight_within_subgroup"], b["weight_within_subgroup"]],
        )
        first_group = weighted_index(
            [subgroup, float(c["index"])],
            [a["subgroup_weight_within_group"], c["subgroup_weight_within_group"]],
        )
        final = weighted_index([first_group, float(d["index"])], [a["group_weight"], d["group_weight"]])
        self.assertAlmostEqual(subgroup, 100)
        self.assertAlmostEqual(first_group, 105)
        self.assertAlmostEqual(final, 101)

    def test_csv_and_query_repositories_use_the_same_contract(self):
        path = FIXTURES / "set_A.csv"
        def query(start, end, code):
            self.assertEqual((start, end, code), (OCT, DEC, "07"))
            with path.open(newline="") as source:
                return list(csv.DictReader(source))

        assert_frame_equal(
            CsvPriceRepository(path).fetch(OCT, DEC, "07"),
            QueryPriceRepository(query).fetch(OCT, DEC, "07"),
        )

    def test_empty_category(self):
        results, unmatched, report = monthly_relatives(
            CsvPriceRepository(FIXTURES / "set_A.csv"), OCT, NOV, "99"
        )
        self.assertTrue(results.empty and unmatched.empty)
        self.assertIsNone(report["match_rate"])
