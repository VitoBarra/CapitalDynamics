"""Household servicing contracts, isolated recovery, and accounting regressions."""

from collections import defaultdict
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from capital_dynamics.accounts import BANK, GOV, PRODUCER
from capital_dynamics.bonds import Bond
from capital_dynamics.household_credit import HouseholdLoanService, Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import Loan as PublicLoan, MonetaryConfig, MonetarySimulation


class HouseholdLoanServiceUnitTests(unittest.TestCase):
    def context(self, *, money=3, producer_money=0, haircut=.5):
        ledger = DepositLedger({"Person": money, PRODUCER: producer_money})
        person = SimpleNamespace(
            person_id=0, account="Person", assets=4, interest_paid=0,
            default_count=0, last_default_year=None,
        )
        context = SimpleNamespace(
            config=SimpleNamespace(collateral_recovery_haircut=haircut, default_after=2),
            step_count=1, population=[person], loans=[], bonds=[],
            accounts=ledger.accounts, flows=defaultdict(float), price=1,
            producer_assets=0,
            transfer=lambda payer, payee, amount, purpose:
                ledger.transfer(payer, payee, amount, purpose, step=2),
            bank_payment=lambda account, amount, purpose:
                ledger.debit(account, amount, BANK, purpose, step=2),
            log=lambda payer, payee, amount, purpose:
                ledger.record(payer, payee, amount, purpose, step=2),
            bond_market_value=lambda bond: bond.principal + bond.arrears,
        )
        return context, person, ledger

    def test_public_loan_import_retains_contract_identity(self):
        self.assertIs(PublicLoan, Loan)

    def test_payment_prioritizes_interest_and_destroys_only_paid_deposits(self):
        context, person, ledger = self.context()
        loan = Loan(0, 4, 2, .1, 1, 3, arrears=1)
        principal = HouseholdLoanService(context).pay_loan(person, loan, 2)
        self.assertEqual(principal, 2)
        self.assertEqual(loan.principal, 2)
        self.assertEqual(loan.arrears, 0)
        self.assertEqual(person.interest_paid, 1)
        self.assertEqual(context.flows["Loan interest paid"], 1)
        self.assertEqual(context.flows["Loan principal repaid"], 2)
        self.assertEqual(ledger.broad_money, 0)

    def test_capital_recovery_preserves_physical_stock_and_total_deposits(self):
        context, person, ledger = self.context(money=0, producer_money=1)
        paid = HouseholdLoanService(context).liquidate_collateral(person, 3)
        self.assertEqual(paid, 1)
        self.assertEqual(person.assets, 2)
        self.assertEqual(context.producer_assets, 2)
        self.assertEqual(person.assets + context.producer_assets, 4)
        self.assertEqual(ledger.broad_money, 1)
        self.assertEqual(context.accounts, {"Person": 1, PRODUCER: 0})

    def test_partial_bond_recovery_transfers_face_and_arrears_without_cancelling_debt(self):
        context, person, ledger = self.context(money=0, producer_money=.5)
        context.bonds.append(Bond(person.account, 4, .1, 1, 5, arrears=1))
        paid = HouseholdLoanService(context).liquidate_collateral(person, .5)
        self.assertEqual(paid, .5)
        self.assertEqual(len(context.bonds), 2)
        original, purchased = context.bonds
        self.assertEqual(purchased.holder, PRODUCER)
        self.assertAlmostEqual(purchased.principal, .8)
        self.assertAlmostEqual(purchased.arrears, .2)
        self.assertAlmostEqual(original.principal, 3.2)
        self.assertAlmostEqual(original.arrears, .8)
        self.assertEqual(sum(b.principal + b.arrears for b in context.bonds), 5)
        self.assertEqual(ledger.broad_money, .5)
        self.assertEqual(person.assets, 4)

    def test_full_recovery_haircut_does_not_sell_assets_or_move_money(self):
        context, person, ledger = self.context(money=0, producer_money=10, haircut=1)
        paid = HouseholdLoanService(context).liquidate_collateral(person, 3)
        self.assertEqual(paid, 0)
        self.assertEqual(person.assets, 4)
        self.assertEqual(context.producer_assets, 0)
        self.assertFalse(ledger.transactions)

    def test_estate_resolution_does_not_record_a_borrower_default(self):
        for borrower_default in (False, True):
            with self.subTest(borrower_default=borrower_default):
                context, person, ledger = self.context(money=1, haircut=1)
                loan = Loan(0, 4, 2, .1, 1, 3, arrears=1)
                context.loans.append(loan)
                HouseholdLoanService(context).resolve_loan(person, loan, borrower_default=borrower_default)
                self.assertFalse(context.loans)
                self.assertEqual(context.flows["Loan recoveries"], 1)
                self.assertEqual(context.flows["Loan defaults"], 4)
                self.assertEqual(context.flows["Loan principal losses"], 4)
                self.assertEqual(person.default_count, int(borrower_default))
                self.assertEqual(person.last_default_year, 2 if borrower_default else None)
                self.assertEqual(context.flows["Defaulted loans"], int(borrower_default))
                self.assertEqual(ledger.broad_money, 0)
                self.assertEqual(ledger.transactions[-1]["Amount"], 4)
                self.assertIn("non-cash", ledger.transactions[-1]["Purpose"])

    def test_new_loans_are_not_serviced_until_the_following_year(self):
        context, person, ledger = self.context(money=10)
        service = HouseholdLoanService(context)
        loan = Loan(0, 4, 2, .1, 2, 3)
        # Replacing a contract list must not leave the service with a stale cache.
        context.loans = [loan]
        service.service_loans()
        self.assertEqual(loan.principal, 4)
        self.assertFalse(ledger.transactions)
        context.step_count = 2
        service.service_loans()
        self.assertFalse(context.loans)
        self.assertAlmostEqual(context.flows["Loan interest accrued"], .4)
        self.assertAlmostEqual(context.flows["Loan interest paid"], .4)
        self.assertEqual(context.flows["Loan principal repaid"], 4)
        self.assertAlmostEqual(ledger.broad_money, 5.6)
        self.assertEqual(person.default_count, 0)

    def test_successful_payment_resets_misses_and_consecutive_misses_trigger_resolution(self):
        context, person, _ = self.context(money=1, haircut=1)
        loan = Loan(0, 4, 1, 0, 1, 10, missed=1)
        context.loans.append(loan)
        service = HouseholdLoanService(context)
        service.service_loans()
        self.assertEqual(loan.missed, 0)
        context.step_count = 2
        service.service_loans()
        self.assertEqual(loan.missed, 1)
        self.assertTrue(context.loans)
        context.step_count = 3
        service.service_loans()
        self.assertFalse(context.loans)
        self.assertEqual(person.default_count, 1)
        self.assertEqual(context.flows["Loan principal losses"], 3)


class HouseholdLoanServiceIntegrationTests(unittest.TestCase):
    def stress_economy(self, seed):
        config = MonetaryConfig(
            pop_size=12, initial_capacity=100, initial_money_per_person=5,
            initial_producer_money=2, initial_bank_capital=20, lending_enabled=True,
            loan_term=1, default_after=1, policy_rate=.15, loan_spread=.02,
            death_base_prob=.05, birth_prob_max=0, wage_fraction=0,
            producer_dividend_fraction=0, energy_income_fraction=0,
            loan_demand=0, private_investment_fraction=0, tau_max=0, delta=0,
            ubi_budget_fraction=0, pension_budget_fraction=0,
            healthcare_spending_fraction=0, investment_budget_fraction=0,
            education_budget_fraction=0,
        )
        sim = MonetarySimulation(config, seed=seed)
        for person in sim.population[:3]:
            person.age = 30
            person.last_repayment_income = 100
            person.income_observed = True
            self.assertEqual(sim.originate_loan(person, 2), 2)
            sim.transfer(person.account, GOV, sim.accounts[person.account], "Seeded repayment stress")
        return sim

    def test_simulation_entry_points_delegate_without_changing_signatures(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        person = sim.population[0]
        loan = Loan(person.person_id, 4, 2, .1, 1, 3)
        with patch.object(sim.household_credit, "pay_loan", return_value=2) as delegate:
            self.assertEqual(sim.pay_loan(person, loan, 2), 2)
            delegate.assert_called_once_with(person, loan, 2)
        with patch.object(sim.household_credit, "liquidate_collateral", return_value=3) as delegate:
            self.assertEqual(sim.liquidate_collateral(person, 3), 3)
            delegate.assert_called_once_with(person, 3)
        with patch.object(sim.household_credit, "resolve_loan") as delegate:
            sim.resolve_loan(person, loan, borrower_default=False)
            delegate.assert_called_once_with(person, loan, borrower_default=False)
        with patch.object(sim.household_credit, "service_loans") as delegate:
            sim.service_loans()
            delegate.assert_called_once_with()

    def test_defaults_and_estates_preserve_accounting_over_multiple_seeded_years(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                sim = self.stress_economy(seed)
                for year in range(15):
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
                self.assertGreater(sum(row["Defaulted loans"] for row in sim.history), 0)
                self.assertGreater(sum(row["Loan recoveries"] for row in sim.history), 0)
                self.assertGreater(sum(row["Loan principal losses"] for row in sim.history), 0)
                self.assertGreater(sum(row["Deaths"] for row in sim.history), 0)
