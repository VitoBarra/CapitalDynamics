"""Sovereign workflows are independently testable, with compatible entry points."""

from collections import defaultdict
from types import SimpleNamespace
import unittest
from unittest.mock import PropertyMock, patch

from capital_dynamics.accounts import BANK, GOV
from capital_dynamics.bonds import Bond
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetaryConfig, MonetarySimulation
from capital_dynamics.sovereign import SovereignDebtService


class SovereignServiceUnitTests(unittest.TestCase):
    def test_pro_rata_service_needs_only_contracts_accounts_and_payment_operations(self):
        ledger = DepositLedger({GOV: 11, "Person": 0})
        person = SimpleNamespace(account="Person", income_received=0)
        context = SimpleNamespace(
            step_count=1,
            bonds=[Bond("Person", 10, .1, 1, 2), Bond(BANK, 10, .1, 1, 2)],
            accounts=ledger.accounts,
            population=[person],
            flows=defaultdict(float),
            transfer=lambda payer, payee, amount, purpose:
                ledger.transfer(payer, payee, amount, purpose, step=2),
            bank_payment=lambda account, amount, purpose:
                ledger.debit(account, amount, BANK, purpose, step=2),
        )
        service = SovereignDebtService(context)
        service.service_bonds()
        self.assertEqual(context.accounts, {GOV: 0, "Person": 5.5})
        self.assertEqual(person.income_received, 1)
        self.assertEqual([bond.principal for bond in context.bonds], [5.5, 5.5])
        self.assertEqual(service.debt, 11)
        self.assertEqual(context.flows["Bond interest accrued"], 2)
        self.assertEqual(context.flows["Bond interest paid"], 2)
        self.assertEqual(context.flows["Bond principal repaid"], 9)
        self.assertEqual(context.flows["Bank bond repayments"], 5.5)
        self.assertEqual(context.flows["Bank bond interest received"], 1)
        self.assertEqual(context.flows["Debt service spent"], 11)
        self.assertEqual(context.flows["Debt service shortfall"], 11)
        self.assertEqual(ledger.broad_money, 11 - context.flows["Bank bond repayments"])
        service.service_bonds()
        self.assertEqual(context.flows["Bond interest accrued"], 2)
        self.assertEqual(context.flows["Debt service spent"], 11)

    def test_component_observes_replaced_contract_list_instead_of_caching_it(self):
        context = SimpleNamespace(bonds=[])
        service = SovereignDebtService(context)
        self.assertEqual(service.debt, 0)
        context.bonds = [Bond("Holder", 10, .1, 1, 3, arrears=2)]
        self.assertEqual(service.debt, 12)
        self.assertEqual(service.obligations(2), 2)
        self.assertEqual(service.obligations(3), 12)


class SovereignServiceIntegrationTests(unittest.TestCase):
    def economy(self, *, seed=42, **changes):
        return MonetarySimulation(MonetaryConfig(pop_size=12, birth_prob_max=0,
            death_base_prob=0, aging_risk_rate=0, initial_money_per_person=20,
            initial_bank_capital=20, lending_enabled=True, government_borrowing=True,
            monetary_financing=True, issuance_per_step=1, bond_term=2,
            debt_ceiling=40, borrowing_target=5, **changes), seed=seed)

    def test_simulation_retains_workflow_entry_points_as_delegates(self):
        sim = self.economy()
        for method in ("fund_government", "service_bonds"):
            with self.subTest(method=method):
                with patch.object(sim.sovereign, method) as delegate:
                    getattr(sim, method)()
                    delegate.assert_called_once_with()
        with patch.object(sim.sovereign, "sell_bond", return_value=2) as delegate:
            self.assertEqual(sim.sell_bond(BANK, 3, refinance=True), 2)
            delegate.assert_called_once_with(BANK, 3, refinance=True)
        with patch.object(sim.sovereign, "pay_bonds") as delegate:
            sim._pay_bonds([], principal=True, limit=2)
            delegate.assert_called_once_with([], principal=True, limit=2)
        with patch.object(sim.sovereign, "execute_default") as delegate:
            sim._execute_government_default()
            delegate.assert_called_once_with()

    def test_simulation_retains_debt_queries_as_delegates(self):
        sim = self.economy()
        for public, internal in (
            ("government_debt", "debt"),
            ("government_market_debt", "market_debt"),
            ("sovereign_market_access", "market_access"),
        ):
            with self.subTest(property=public):
                with patch.object(SovereignDebtService, internal, new_callable=PropertyMock,
                                  return_value=123) as delegate:
                    self.assertEqual(getattr(sim, public), 123)
                    delegate.assert_called_once_with()
        with patch.object(sim.sovereign, "spread", return_value=.1) as delegate:
            self.assertEqual(sim.sovereign_spread(2), .1)
            delegate.assert_called_once_with(2)
        with patch.object(sim.sovereign, "obligations", return_value=5) as delegate:
            self.assertEqual(sim.bond_obligations(3), 5)
            delegate.assert_called_once_with(3)

    def test_annual_step_calls_sovereign_lifecycle_once(self):
        sim = self.economy()
        with patch.object(sim.sovereign, "begin_year", wraps=sim.sovereign.begin_year) as begin:
            sim.advance()
            begin.assert_called_once_with()

    def test_multiple_years_with_default_preserve_all_accounting_identities(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                sim = self.economy(seed=seed)
                for year in range(15):
                    if year == 3:
                        self.assertTrue(sim.bonds)
                        sim.request_government_default()
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    self.assertAlmostEqual(
                        sum(row["Net worth"] for row in sim.balance_sheets()),
                        sim.real_asset_value, places=7)
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                self.assertEqual(sim.sovereign_default_count, 1)
