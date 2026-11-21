"""Goods allocation policy needs neither an economy nor deposit accounts."""

from dataclasses import FrozenInstanceError
import random
import unittest

from capital_dynamics.market_clearing import SellerStock, allocate_goods


class MarketClearingTests(unittest.TestCase):
    def test_stockouts_preserve_desired_demand_but_limit_actual_purchases(self):
        result = allocate_goods([SellerStock(0, 1, 1), SellerStock(1, 2, 2)], 10, 0)
        self.assertEqual(dict(result.demand), {0: 5, 1: 2.5})
        self.assertEqual(dict(result.spending), {0: 1, 1: 4})
        self.assertEqual(result.paid, 5)
        self.assertEqual(result.units, 3)

    def test_remaining_budget_is_reallocated_after_the_cheap_seller_stocks_out(self):
        result = allocate_goods([SellerStock(0, 1, 1), SellerStock(1, 2, 10)], 2, 2)
        self.assertAlmostEqual(result.spending[0], 1)
        self.assertAlmostEqual(result.spending[1], 1)
        self.assertAlmostEqual(result.units, 1.5)
        self.assertAlmostEqual(result.paid, 2)
        self.assertAlmostEqual(result.demand[0], 1.6)
        self.assertAlmostEqual(result.demand[1], .2)

    def test_no_sellers_or_no_stock_has_no_payment(self):
        for stocks in ([], [SellerStock(0, 1, 0)]):
            result = allocate_goods(stocks, 10, 2)
            self.assertEqual(result.paid, 0)
            self.assertEqual(result.units, 0)
        self.assertEqual(allocate_goods([SellerStock(0, 1, 0)], 10, 2).demand[0], 10)

    def test_quotes_and_observations_cannot_be_mutated(self):
        stock = SellerStock(0, 2, 3)
        stocks = [stock]
        result = allocate_goods(stocks, 4, 2)
        with self.assertRaises(FrozenInstanceError):
            stock.inventory = 0
        with self.assertRaises(TypeError):
            result.spending[0] = 0
        with self.assertRaises(TypeError):
            result.demand[0] = 0
        stocks.clear()
        self.assertEqual(result.spending[0], 4)

    def test_seeded_baskets_respect_cash_inventory_and_unit_identities(self):
        rng = random.Random(42)
        for _ in range(100):
            stocks = [SellerStock(i, rng.uniform(.1, 10), rng.uniform(0, 10)) for i in range(5)]
            budget = rng.uniform(.1, 200)
            result = allocate_goods(stocks, budget, rng.uniform(0, 10))
            self.assertLessEqual(result.paid, budget + 1e-9)
            self.assertAlmostEqual(result.paid, sum(result.spending.values()))
            self.assertAlmostEqual(result.units, sum(result.spending[f.firm_id] / f.price for f in stocks))
            for stock in stocks:
                self.assertGreaterEqual(result.spending[stock.firm_id], 0)
                self.assertLessEqual(result.spending[stock.firm_id], stock.price * stock.inventory + 1e-9)
