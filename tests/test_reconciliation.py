"""Financial identities accept observations, not a mutable simulation."""

from dataclasses import FrozenInstanceError, replace
from types import MappingProxyType
import unittest
from unittest.mock import patch

from capital_dynamics.monetary import MonetaryConfig, MonetarySimulation
from capital_dynamics.reconciliation import FinancialBalances, reconcile_financial_flows


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.opening = FinancialBalances(100, 50, 20, 30, 4)
        # Use the production schema, but no simulation instance or setup.
        self.flows: dict[str, float | None] = dict.fromkeys((
            "Loan interest paid", "Bank bond interest received", "Business loan interest paid",
            "Loan principal losses", "Bank bond principal losses", "Business principal losses",
            "Money issued", "Loans originated", "Bank bond credit", "Bank distributions",
            "Business loans originated", "Loan principal repaid", "Bank bond repayments",
            "Business principal repaid", "Debt service spent", "Tax revenue", "Borrowing proceeds",
            "Estate revenue", "Bond interest accrued", "Estate debt cancellation",
            "Sovereign debt written off",
        ), 0.0)

    def reconcile(self, closing=None, spending=None):
        return reconcile_financial_flows(
            self.opening, self.opening if closing is None else closing,
            MappingProxyType(self.flows),
            MappingProxyType({} if spending is None else spending),
        )

    def test_unchanged_stocks_and_zero_flows_balance(self):
        self.assertTrue(all(value == 0 for value in self.reconcile().values()))

    def test_every_deposit_creation_and_destruction_category_is_included(self):
        for sign, categories in (
            (1, ("Money issued", "Loans originated", "Bank bond credit",
                 "Bank distributions", "Business loans originated")),
            (-1, ("Loan principal repaid", "Loan interest paid", "Bank bond repayments",
                  "Business principal repaid", "Business loan interest paid")),
        ):
            for category in categories:
                with self.subTest(category=category):
                    self.flows[category] = 3
                    result = self.reconcile(replace(self.opening, broad_money=100 + sign * 3))
                    self.assertEqual(result["Money balance error"], 0)
                    self.flows[category] = 0

    def test_only_issuance_changes_base_money(self):
        self.flows["Money issued"] = 7
        self.assertEqual(self.reconcile(replace(self.opening, reserves=57))["Base money balance error"], 0)
        self.assertEqual(self.reconcile()["Base money balance error"], -7)

    def test_treasury_cash_and_contractual_debt_are_distinct(self):
        self.flows.update({
            "Tax revenue": 2, "Borrowing proceeds": 3, "Money issued": 5,
            "Estate revenue": 7, "Debt service spent": 11, "Bond interest accrued": 13,
            "Estate debt cancellation": 17, "Sovereign debt written off": 19,
        })
        result = self.reconcile(
            replace(self.opening, treasury=20 + 2 + 3 + 5 + 7 - 11 - 4,
                    government_debt=30 + 3 + 13 - 11 - 17 - 19),
            {"Healthcare": 1, "UBI": 3},
        )
        self.assertEqual(result["Total government spending"], 15)
        self.assertEqual(result["Government balance error"], 0)
        self.assertEqual(result["Government debt balance error"], 0)

    def test_profit_excludes_unrealized_valuation_changes(self):
        self.flows.update({
            "Loan interest paid": 2, "Bank bond interest received": 3,
            "Business loan interest paid": 5, "Loan principal losses": 7,
            "Bank bond principal losses": 11, "Business principal losses": 13,
        })
        result = self.reconcile(replace(self.opening, bank_bond_valuation_reserve=1))
        self.assertEqual(result["Bank realized profit"], 2 + 3 + 5 - 7 - 11 - 13)
        self.assertEqual(result["Bank bond valuation change"], 3)

    def test_read_only_inputs_and_detached_results(self):
        before = dict(self.flows)
        result = self.reconcile()
        result["Money balance error"] = 999
        self.assertEqual(self.reconcile()["Money balance error"], 0)
        self.assertEqual(self.flows, before)
        with self.assertRaises(FrozenInstanceError):
            self.opening.reserves = 0

    def test_missing_flow_category_is_not_silently_treated_as_zero(self):
        del self.flows["Loans originated"]
        with self.assertRaises(KeyError):
            self.reconcile()

    def test_missing_financial_observation_is_rejected_without_mutation(self):
        self.flows["Loans originated"] = None
        before = dict(self.flows)
        with self.assertRaisesRegex(ValueError, "Loans originated"):
            self.reconcile()
        self.assertEqual(self.flows, before)

    def test_unrelated_missing_observations_do_not_block_financial_reconciliation(self):
        self.flows["Observed mortality"] = None
        self.assertTrue(all(value == 0 for value in self.reconcile().values()))

    def test_unobserved_required_flow_quarantines_the_annual_step(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=4), seed=0)
        demographics = sim.demographics

        def lose_financial_observation():
            demographics()
            sim.flows["Money issued"] = None

        with patch.object(sim, "demographics", side_effect=lose_financial_observation):
            with self.assertRaisesRegex(ValueError, "Money issued"):
                sim.step()
        self.assertTrue(sim.failed)
        self.assertFalse(sim._in_step)
        self.assertEqual(sim.step_count, 0)
        self.assertEqual(len(sim.history), 1)
        with self.assertRaisesRegex(RuntimeError, "failed annual step"):
            sim.advance()

    def test_coordinator_reconciles_after_demographics_before_recording(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=4), seed=0)
        original = sim.demographics
        phases = []

        def demographics():
            phases.append("demographics")
            original()

        def reconcile(*args):
            phases.append("reconcile")
            self.assertTrue(sim._in_step)
            return reconcile_financial_flows(*args)

        original_record = sim.record

        def record():
            phases.append("record")
            self.assertFalse(sim._in_step)
            original_record()

        with patch.object(sim, "demographics", side_effect=demographics):
            with patch("capital_dynamics.monetary.reconcile_financial_flows", side_effect=reconcile):
                with patch.object(sim, "record", side_effect=record):
                    sim.step()
        self.assertEqual(phases, ["demographics", "reconcile", "record"])
        self.assertEqual(sim.history[-1]["Money balance error"], sim.flows["Money balance error"])
