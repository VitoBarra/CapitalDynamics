"""Borrower observations and contract creation do not require an annual runner."""

from collections import defaultdict
from dataclasses import asdict, replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from capital_dynamics.config import MonetaryConfig
from capital_dynamics.household_credit import HouseholdLoanService, Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


class HouseholdOriginationTests(unittest.TestCase):
    def context(self):
        person = Resident(0, 30, 10, income=100)
        ledger = DepositLedger({person.account: 10})
        context = SimpleNamespace(
            config=MonetaryConfig(pop_size=1, lending_enabled=True),
            population=[person], loans=[], price=2, step_count=1,
            ledger=ledger, flows=defaultdict(float),
            bond_assets=Mock(return_value=3), credit_room=Mock(return_value=2),
        )
        return context, person

    def test_borrower_facts_include_only_owned_debt_and_observed_income(self):
        context, person = self.context()
        context.loans = [Loan(0, 4, 2, .1, 0, 5, arrears=1),
                         Loan(1, 100, 50, .5, 0, 2)]
        person.income, person.tax_paid = 10, 2
        service = HouseholdLoanService(context)
        before = [asdict(loan) for loan in context.loans]
        state = service.borrower_state(person)
        self.assertEqual(state.debt, 5)
        self.assertEqual(state.borrowing_room, 18)
        self.assertEqual(state.repayment_income, 8)
        self.assertAlmostEqual(state.scheduled_service, 2 + 1 + 4 * (.1 + .02))
        self.assertTrue(state.troubled)
        person.income_observed, person.last_repayment_income = True, 6
        self.assertEqual(service.verified_income(person), 6)
        context.loans[0].maturity = 3
        self.assertAlmostEqual(service.scheduled_debt_service(person), 4 + 1 + 4 * (.1 + .02))
        self.assertEqual([asdict(loan) for loan in context.loans][1], before[1])
        self.assertFalse(context.ledger.transactions)

    def test_origination_applies_bank_limit_and_creates_matching_debt_and_deposits(self):
        context, person = self.context()
        service = HouseholdLoanService(context)
        self.assertEqual(service.originate_loan(person, 5), 2)
        self.assertEqual(context.ledger.broad_money, 12)
        self.assertEqual(service.debt(person), 2)
        self.assertEqual(context.flows["Loans originated"], 2)
        loan = context.loans[0]
        self.assertEqual((loan.issued, loan.maturity), (2, 2 + context.config.loan_term))
        self.assertEqual(loan.installment, 2 / context.config.loan_term)
        self.assertEqual(loan.rate, context.config.policy_rate + context.config.loan_spread)
        self.assertEqual(loan.risk_score, 0)
        self.assertEqual(context.ledger.transactions[-1]["Step"], 2)

    def test_zero_request_skips_bank_capacity_calculation(self):
        context, person = self.context()
        service = HouseholdLoanService(context)
        service._prequoted[person.person_id] = (5, .03, 0)
        self.assertEqual(service.originate_loan(person, 0), 0)
        context.credit_room.assert_not_called()
        self.assertFalse(context.loans)
        self.assertFalse(context.ledger.transactions)

    def test_rejected_deposit_credit_leaves_no_contract_or_flow(self):
        context, person = self.context()
        with patch.object(context.ledger, "credit", side_effect=ValueError("Rejected deposit")):
            with self.assertRaisesRegex(ValueError, "Rejected deposit"):
                HouseholdLoanService(context).originate_loan(person, 1)
        self.assertEqual(context.ledger.broad_money, 10)
        self.assertFalse(context.loans)
        self.assertFalse(context.flows)
        self.assertFalse(context.ledger.transactions)

    def test_invalid_request_is_rejected_before_underwriting(self):
        context, person = self.context()
        for amount in (-1, float("nan"), float("inf"), True, None, "1"):
            with self.subTest(amount=amount):
                with self.assertRaisesRegex(ValueError, "Loan requests"):
                    HouseholdLoanService(context).originate_loan(person, amount)
        context.bond_assets.assert_not_called()
        context.credit_room.assert_not_called()
        self.assertFalse(context.loans)
        self.assertFalse(context.ledger.transactions)

    def test_policy_changes_requote_new_risk_without_mutating_existing_contracts(self):
        context, person = self.context()
        service = HouseholdLoanService(context)
        service.originate_loan(person, 1)
        before = asdict(context.loans[0])
        old_quote = service.loan_quote(person)
        context.config = replace(context.config, policy_rate=.2, borrower_risk_spread=.1)
        new_quote = service.loan_quote(person)
        self.assertGreater(new_quote[1], old_quote[1])
        self.assertEqual(asdict(context.loans[0]), before)

    def test_simulation_observation_and_origination_entry_points_delegate(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        person = sim.population[0]
        for name in ("debt", "borrowing_room", "verified_income",
                     "scheduled_debt_service", "borrower_risk", "loan_quote"):
            with self.subTest(method=name):
                with patch.object(sim.household_credit, name, return_value=123) as delegate:
                    self.assertEqual(getattr(sim, name)(person), 123)
                    delegate.assert_called_once_with(person)
        with patch.object(sim.household_credit, "borrower_state", return_value=123) as delegate:
            self.assertEqual(sim._borrower_state(person), 123)
            delegate.assert_called_once_with(person)
        with patch.object(sim.household_credit, "originate_loan", return_value=2) as delegate:
            self.assertEqual(sim.originate_loan(person, 3), 2)
            delegate.assert_called_once_with(person, 3)
