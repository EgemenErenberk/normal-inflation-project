"""Acceptance checks ported from AI201 Task 4.3."""

import math
import unittest
from backend.app.engine import aggregate


class CalculationEngineTests(unittest.TestCase):
    def assertNumericResult(self, actual, expected):
        self.assertTrue(
            math.isclose(float(actual), expected, rel_tol=0, abs_tol=1e-6),
            f"Expected {expected}, got {actual}",
        )

    def test_product_index_at_base(self):
        self.assertNumericResult(aggregate.product_index(40, 40), 100)

    def test_product_index_increase(self):
        self.assertNumericResult(aggregate.product_index(44, 40), 110)

    def test_product_index_decrease(self):
        self.assertNumericResult(aggregate.product_index(36, 40), 90)

    def test_jevons_item_index(self):
        # Each pair is (current price, reference price).
        self.assertNumericResult(aggregate.jevons_index([(110, 100), (242, 200)]), 115.368973)

    def test_weighted_aggregation(self):
        # Housing and insurance. Other 2026 category indices are set to 100.
        indices = [100, 100, 100, 110, 100, 100, 100, 100, 100, 100, 100, 95, 100]
        weights = [0.244444, 0.027549, 0.079038, 0.114020, 0.079201, 0.027923,
                   0.166169, 0.031035, 0.043382, 0.020215, 0.111349, 0.010740, 0.044935]
        self.assertNumericResult(aggregate.weighted_index(indices, weights), 101.0865)

    def test_weighted_aggregation_at_base(self):
        self.assertNumericResult(aggregate.weighted_index([100, 100], [0.6, 0.4]), 100)

    def test_chain_link(self):
        self.assertNumericResult(aggregate.chain_link(120, 102), 122.4)

    def test_comparable_period_change(self):
        self.assertNumericResult(aggregate.period_change(105, 103), 1.941748)


if __name__ == "__main__":
    unittest.main()
