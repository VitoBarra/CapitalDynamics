from dataclasses import asdict, replace
import unittest

from capital_dynamics.bonds import Bond, bond_values
from capital_dynamics.monetary import Bond as PublicBond, MonetaryConfig, MonetarySimulation


class BondValuationTests(unittest.TestCase):
    def setUp(self):
        self.bond = Bond("Holder", 100, .05, 1, 6, arrears=2, last_coupon_year=1)

    def test_existing_import_path_preserves_contract_identity(self):
        self.assertIs(PublicBond, Bond)

    def test_par_coupon_matches_market_yield(self):
        principal, arrears = bond_values(self.bond, year=1, required_yield=.05)
        self.assertEqual(principal, 100)
        self.assertAlmostEqual(arrears, 2 / 1.05)

    def test_value_matches_explicit_discounted_cash_flows(self):
        for year in (0, 1, 3, 6, 10):
            for rate in (0, .01, .1):
                with self.subTest(year=year, rate=rate):
                    periods = max(1, self.bond.maturity - max(year, self.bond.issued))
                    expected = sum(5 / (1 + rate) ** n for n in range(1, periods + 1))
                    expected += 100 / (1 + rate) ** periods
                    principal, arrears = bond_values(self.bond, year=year, required_yield=rate)
                    self.assertAlmostEqual(principal, expected)
                    self.assertAlmostEqual(arrears, 2 / (1 + rate))

    def test_zero_coupon_and_zero_principal(self):
        principal, arrears = bond_values(replace(self.bond, rate=0), year=1, required_yield=.1)
        self.assertAlmostEqual(principal, 100 / 1.1 ** 5)
        self.assertAlmostEqual(arrears, 2 / 1.1)
        self.assertEqual(bond_values(replace(self.bond, principal=0), year=1, required_yield=0), (0, 2))

    def test_market_yield_changes_value_not_contract(self):
        before = asdict(self.bond)
        lower = bond_values(self.bond, year=1, required_yield=.01)
        higher = bond_values(self.bond, year=1, required_yield=.1)
        self.assertGreater(lower[0], 100)
        self.assertLess(higher[0], 100)
        self.assertEqual(asdict(self.bond), before)

    def test_simulation_supplies_current_year_and_default_or_explicit_yield(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        sim.step_count = 3
        for in_step in (False, True):
            sim._in_step = in_step
            for rate in (None, 0, .1):
                with self.subTest(in_step=in_step, rate=rate):
                    expected_rate = sim.config.bond_rate + sim.sovereign_spread() if rate is None else rate
                    expected = bond_values(self.bond, year=sim.current_year, required_yield=expected_rate)
                    self.assertEqual(sim.bond_values(self.bond, required_yield=rate), expected)
