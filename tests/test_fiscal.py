"""Fiscal execution is independent of dashboard and annual orchestration."""

from collections import defaultdict
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from capital_dynamics.accounts import BANK, EDUCATION, GOV, HEALTH, PRODUCER
from capital_dynamics.budget import allocate
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.fiscal import FiscalPolicy
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation


class FiscalPolicyUnitTests(unittest.TestCase):
    def context(self, **changes):
        config = MonetaryConfig(pop_size=2, **changes)
        people = [
            SimpleNamespace(account="Adult", age=30, tax_paid=0, income_received=0,
                            ubi_received=0, pension_received=99),
            SimpleNamespace(account="Retiree", age=70, tax_paid=0, income_received=0,
                            ubi_received=0, pension_received=99),
        ]
        ledger = DepositLedger({GOV: 100, HEALTH: 0, EDUCATION: 0, PRODUCER: 0,
                                "Adult": 10, "Retiree": 10})
        context = SimpleNamespace(
            config=config, population=people, accounts=ledger.accounts,
            flows=defaultdict(float), price=2, public_assets=5, nominal_demand=0,
            shares=[.25, .2, .25, .15, .1], service_bonds=Mock(),
            transfer=lambda payer, payee, amount, purpose:
                ledger.transfer(payer, payee, amount, purpose, step=1),
            net_wealth=lambda person: 10,
        )
        return context, ledger

    def test_tax_assessment_clips_negative_wealth_and_collection_is_cash_limited(self):
        context, ledger = self.context(tau_base=.1, tau_max=.3)
        context.net_wealth = lambda person: -10 if person.account == "Adult" else 100
        context.accounts["Retiree"] = 3
        before = ledger.broad_money
        FiscalPolicy(context).collect_taxes()
        self.assertEqual(context.accounts["Adult"], 10)
        self.assertEqual(context.accounts["Retiree"], 0)
        self.assertEqual(context.flows["Tax revenue"], 3)
        self.assertEqual(context.flows["Unpaid wealth tax"], 27)
        self.assertAlmostEqual(context.flows["Effective wealth tax rate"], .03)
        self.assertEqual(context.flows["Minimum applied tax rate"], .1)
        self.assertEqual(context.flows["Maximum applied tax rate"], .3)
        self.assertEqual(context.population[1].tax_paid, 3)
        self.assertEqual(ledger.broad_money, before)

    def test_equal_wealth_pays_the_minimum_tax_rate(self):
        context, ledger = self.context(tau_base=.1, tau_max=.3)
        FiscalPolicy(context).collect_taxes()
        self.assertEqual(context.flows["Tax revenue"], 2)
        self.assertEqual(context.flows["Unpaid wealth tax"], 0)
        self.assertEqual(context.flows["Minimum applied tax rate"], .1)
        self.assertEqual(context.flows["Maximum applied tax rate"], .1)
        self.assertEqual(context.accounts[GOV], 102)
        self.assertEqual(ledger.broad_money, 120)

    def test_mandatory_debt_service_precedes_budget_allocation(self):
        context, ledger = self.context()
        context.service_bonds.side_effect = lambda: ledger.debit(GOV, 20, BANK, "Debt service", step=1)
        policy = FiscalPolicy(context)
        policy.prepare_budget()
        context.service_bonds.assert_called_once_with()
        self.assertEqual(context.policy_budget, 80)
        self.assertEqual(context.budget_allocations, allocate(80, context.shares))
        self.assertTrue(all(spent == 0 for spent in context.spent.values()))
        self.assertEqual(ledger.transactions[0]["Purpose"], "Debt service")

    def test_payouts_use_separate_envelopes_and_retain_unused_pension_money(self):
        context, ledger = self.context(pension_per_person=1, index_pensions=True)
        policy = FiscalPolicy(context)
        policy.prepare_budget()
        before = ledger.broad_money
        policy.pay_policies()
        self.assertEqual(context.spent, {
            "UBI": 25, "Pensions": 2, "Healthcare": 25,
            "Public investment": 0, "Education": 10,
        })
        adult, retiree = context.population
        self.assertEqual(adult.ubi_received, 12.5)
        self.assertEqual(retiree.ubi_received, 12.5)
        self.assertEqual(adult.pension_received, 0)
        self.assertEqual(retiree.pension_received, 2)
        self.assertEqual(adult.income_received, 12.5)
        self.assertEqual(retiree.income_received, 14.5)
        self.assertEqual(context.flows["Pension eligible"], 1)
        self.assertEqual(context.flows["Pension shortfall"], 0)
        self.assertEqual(context.accounts[GOV], 38)
        self.assertEqual(ledger.broad_money, before)

    def test_pension_shortfall_is_shared_equally_across_eligible_residents(self):
        context, _ = self.context(pension_per_person=100)
        for person in context.population:
            person.age = context.config.retirement_age
        policy = FiscalPolicy(context)
        policy.prepare_budget()
        policy.pay_policies()
        self.assertEqual([p.pension_received for p in context.population], [10, 10])
        self.assertEqual(context.flows["Pension shortfall"], 180)
        self.assertEqual(context.spent["Pensions"], 20)

    def test_empty_population_keeps_household_envelopes_unspent(self):
        context, _ = self.context(tau_base=.1, tau_max=.3)
        context.population = []
        policy = FiscalPolicy(context)
        policy.collect_taxes()
        policy.prepare_budget()
        policy.pay_policies()
        self.assertEqual(context.flows["Tax revenue"], 0)
        self.assertEqual(context.flows["Effective wealth tax rate"], 0)
        self.assertEqual(context.flows["UBI per person"], 0)
        self.assertEqual(context.flows["Pension eligible"], 0)
        self.assertEqual(context.spent["UBI"], 0)
        self.assertEqual(context.spent["Pensions"], 0)
        self.assertEqual(context.accounts[GOV], 65)

    def test_public_investment_books_actual_goods_and_keeps_unmet_nominal_demand(self):
        context, ledger = self.context(base_eff=2)
        policy = FiscalPolicy(context)
        policy.prepare_budget()
        context.buy_capital = Mock(return_value=(2, 3))
        policy.invest_public()
        context.buy_capital.assert_called_once_with(GOV, 15)
        self.assertEqual(context.public_assets, 9)
        self.assertEqual(context.flows["Public capital added"], 4)
        self.assertEqual(context.spent["Public investment"], 3)
        self.assertEqual(context.nominal_demand, 15)
        # The component leaves payment/physical-goods accounting to buy_capital.
        self.assertFalse(ledger.transactions)

    def test_budget_reset_and_preparation_read_current_shares_without_a_cache(self):
        context, _ = self.context()
        policy = FiscalPolicy(context)
        policy.prepare_budget()
        context.spent["UBI"] = 5
        context.shares = [.1] * 5
        policy.reset_budget()
        self.assertEqual(context.policy_budget, 0)
        self.assertTrue(all(amount == 0 for amount in context.budget_allocations.values()))
        self.assertTrue(all(amount == 0 for amount in context.spent.values()))
        policy.prepare_budget()
        self.assertEqual(context.budget_allocations, allocate(100, context.shares))


class FiscalPolicyIntegrationTests(unittest.TestCase):
    def economy(self, seed=42):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=20, initial_capacity=100,
            initial_bank_capital=20, lending_enabled=True, business_lending=True,
            government_borrowing=True, monetary_financing=True, issuance_per_step=2,
            borrowing_target=5, bond_term=2, debt_ceiling=40, retirement_age=40,
            birth_prob_max=0, death_base_prob=0, aging_risk_rate=0,
            healthcare_choice_mode="Public only", tau_base=.1, tau_max=.3,
            ubi_budget_fraction=.25, pension_budget_fraction=.15,
            healthcare_spending_fraction=.25, investment_budget_fraction=.15,
            education_budget_fraction=.1,
        )
        return MonetarySimulation(config, seed=seed)

    def test_existing_fiscal_entry_points_delegate(self):
        sim = self.economy()
        for name in ("collect_taxes", "prepare_budget", "pay_policies"):
            with self.subTest(method=name):
                with patch.object(sim.fiscal, name) as delegate:
                    getattr(sim, name)()
                    delegate.assert_called_once_with()
        with patch.object(sim.fiscal, "reset_budget", wraps=sim.fiscal.reset_budget) as delegate:
            sim.reset_flows()
            delegate.assert_called_once_with()
        with patch.object(sim.fiscal, "invest_public") as delegate:
            sim.invest()
            delegate.assert_called_once_with()

    def test_seeded_policy_changes_preserve_spending_limits_and_accounting(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                sim = self.economy(seed)
                for year in range(15):
                    if year == 5:
                        sim.update_policy(tau_max=.4, index_pensions=True,
                                          pension_per_person=2, investment_budget_fraction=.1)
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    for policy, spent in sim.spent.items():
                        self.assertLessEqual(spent, sim.budget_allocations[policy] + 1e-8)
                    self.assertLessEqual(sum(sim.budget_allocations.values()), sim.policy_budget + 1e-8)
                    self.assertAlmostEqual(
                        sum(row["Net worth"] for row in sim.balance_sheets()),
                        sim.real_asset_value, places=7)
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                for metric in ("Tax revenue", "Pensions spent", "Healthcare spent",
                               "Education spent", "Public capital added"):
                    self.assertGreater(sum(row[metric] for row in sim.history), 0)
