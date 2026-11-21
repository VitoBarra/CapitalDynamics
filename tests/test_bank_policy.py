"""Prudential rules can be exercised without constructing any economy."""

from dataclasses import FrozenInstanceError, replace
from itertools import product
import math
import unittest

from capital_dynamics.bank_policy import (
    BankLimits, BankPosition, dividend_room, lending_room, money_headroom,
)


class BankPolicyTests(unittest.TestCase):
    def setUp(self):
        self.position = BankPosition(10, 12, 30, 20)
        self.limits = BankLimits(.5, 1, 25)

    def test_each_lending_constraint_can_bind(self):
        cases = [
            (self.limits, 5),
            (replace(self.limits, broad_money_cap=0), 8),
            (BankLimits(0, 1, 0), 10),
            (BankLimits(0, 0, 0), math.inf),
            (replace(self.limits, broad_money_cap=19), 0),
        ]
        for limits, expected in cases:
            with self.subTest(limits=limits):
                self.assertEqual(lending_room(self.position, limits), expected)

    def test_non_positive_and_rounding_equity_block_unconstrained_lending(self):
        for equity in (-1, 0, 1e-9):
            with self.subTest(equity=equity):
                self.assertEqual(lending_room(
                    replace(self.position, prudential_equity=equity), BankLimits(0, 0, 0),
                ), 0)

    def test_money_ceiling_disabled_reached_and_exceeded(self):
        for supply, cap, expected in ((20, 0, math.inf), (20, 25, 5),
                                      (20, 20, 0), (21, 20, 0)):
            self.assertEqual(money_headroom(supply, cap), expected)

    def test_dividends_respect_each_post_distribution_constraint(self):
        cases = [
            (self.position, BankLimits(0, 0, 0), 5),
            (self.position, BankLimits(.5, 0, 0), 4),
            (replace(self.position, reserves=22), BankLimits(0, 1, 0), 2),
            (self.position, BankLimits(0, 0, 21), 1),
            (self.position, BankLimits(0, 0, 19), 0),
            (replace(self.position, prudential_equity=-1), self.limits, 0),
        ]
        for position, limits, expected in cases:
            with self.subTest(position=position, limits=limits):
                self.assertEqual(dividend_room(
                    position, limits, retained_capital=5, fraction=1,
                ), expected)

    def test_fraction_applies_to_excess_not_total_equity(self):
        self.assertEqual(dividend_room(
            self.position, BankLimits(0, 0, 0), retained_capital=5, fraction=.5,
        ), 2.5)

    def test_observations_are_immutable_and_decisions_have_no_side_effects(self):
        before = (replace(self.position), replace(self.limits))
        for _ in range(2):
            lending_room(self.position, self.limits)
            dividend_room(self.position, self.limits, retained_capital=5, fraction=1)
        self.assertEqual((self.position, self.limits), before)
        with self.assertRaises(FrozenInstanceError):
            self.position.reserves = 0
        with self.assertRaises(FrozenInstanceError):
            self.limits.capital_ratio = 0

    def test_decisions_preserve_original_rules_across_constraint_combinations(self):
        """Characterize the pre-extraction formulas, including disabled limits."""
        for equity, risk, reserves, capital_ratio, reserve_ratio, cap in product(
            (-1, 0, 1e-9, 5, 20), (0, 12), (0, 30),
            (0, .5, 1), (0, .5, 1), (0, 19, 25),
        ):
            position = BankPosition(equity, risk, reserves, 20)
            limits = BankLimits(capital_ratio, reserve_ratio, cap)
            capital = equity / capital_ratio - risk if capital_ratio else math.inf
            liquidity = reserves / reserve_ratio - 20 if reserve_ratio else math.inf
            headroom = max(0, cap - 20) if cap else math.inf
            expected_credit = max(0, min(capital, liquidity, headroom)) if equity > 1e-9 else 0
            expected_dividend = min(
                max(0, equity - 5) * .75,
                max(0, equity - risk * capital_ratio),
                max(0, liquidity), headroom,
            )
            with self.subTest(position=position, limits=limits):
                self.assertEqual(lending_room(position, limits), expected_credit)
                self.assertEqual(dividend_room(
                    position, limits, retained_capital=5, fraction=.75,
                ), expected_dividend)
