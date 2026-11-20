"""Invalid budget input must never produce non-finite allocations."""

import unittest

from capital_dynamics.budget import POLICIES, allocate, allocation_rows, validate_allocations


class BudgetValidationTests(unittest.TestCase):
    def test_invalid_share_types_and_ranges_raise_value_error(self):
        for value in (None, "0.1", True, False, [], {}, -0.1, 1.1,
                      float("nan"), float("inf"), 10 ** 1000):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_allocations([value] + [0] * (len(POLICIES) - 1))

    def test_wrong_number_of_shares_is_rejected(self):
        for size in (0, len(POLICIES) - 1, len(POLICIES) + 1):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    validate_allocations([0] * size)

    def test_invalid_budget_totals_raise_value_error(self):
        for total in (None, "100", True, [], {}, float("nan"), float("inf"), -float("inf")):
            with self.subTest(total=total):
                with self.assertRaises(ValueError):
                    allocate(total, [0] * len(POLICIES))

    def test_negative_budget_is_consistently_clamped_to_zero(self):
        shares = [.1] * len(POLICIES)
        self.assertTrue(all(value == 0 for value in allocate(-10, shares).values()))
        for row in allocation_rows(-10, shares, {}):
            self.assertEqual(row["Allocated"], 0)
            self.assertEqual(row["Unused"], 0)

    def test_allocations_and_retained_budget_reconcile(self):
        shares = [.1] * len(POLICIES)
        rows = allocation_rows(100, shares, {"UBI": 5})
        self.assertAlmostEqual(sum(row["Allocated"] for row in rows), 100)
        self.assertEqual(rows[0]["Unused"], 5)
        self.assertEqual(rows[-1]["Policy"], "Unallocated")
