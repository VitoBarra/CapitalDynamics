"""A standalone credit host supports origination, servicing, and recovery."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
import unittest

from capital_dynamics.accounts import BANK, PRODUCER
from capital_dynamics.bonds import Bond
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.household_credit import HouseholdCreditContext, HouseholdLoanService, Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.residents import Resident


@dataclass(slots=True)
class HouseholdCreditHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    loans: list[Loan] = field(default_factory=list)
    bonds: list[Bond] = field(default_factory=list)
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    price: float = 1.0
    step_count: int = 0
    producer_assets: float = 0.0
    capacity: float = 10.0

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def bond_market_value(self, bond: Bond) -> float:
        # An alternative valuation provider: contractual claims trade at par.
        return bond.principal + bond.arrears

    def bond_assets(self, person: Resident) -> float:
        return sum(self.bond_market_value(b) for b in self.bonds if b.holder == person.account)

    def credit_room(self) -> float:
        return self.capacity

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=self.step_count + 1)

    def bank_payment(self, account: str, amount: float, purpose: str) -> float:
        return self.ledger.debit(account, amount, BANK, purpose, step=self.step_count + 1)

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None:
        self.ledger.record(payer, payee, amount, purpose, step=self.step_count + 1)


class HouseholdCreditContractTests(unittest.TestCase):
    def host(self, *, cash=0, producer_cash=0):
        person = Resident(0, 30, 20, income_observed=True, last_repayment_income=100)
        return HouseholdCreditHost(
            MonetaryConfig(lending_enabled=True, loan_term=1, policy_rate=0,
                           loan_spread=0, borrower_risk_spread=0,
                           collateral_recovery_haircut=.5),
            [person], DepositLedger({person.account: cash, PRODUCER: producer_cash}),
        )

    def test_standalone_origination_and_servicing_balance_debt_and_deposits(self):
        host = self.host()
        context: HouseholdCreditContext = host
        service = HouseholdLoanService(context)
        person = host.population[0]
        host.capacity = 3
        self.assertEqual(service.originate_loan(person, 4), 3)
        self.assertEqual(host.ledger.broad_money, 3)
        self.assertEqual(sum(loan.principal for loan in host.loans), 3)
        service.service_loans()
        self.assertEqual(host.flows["Loan principal repaid"], 0)
        host.step_count = 1
        service.service_loans()
        self.assertFalse(host.loans)
        self.assertEqual(host.ledger.broad_money, 0)
        self.assertEqual(host.flows["Loans originated"] - host.flows["Loan principal repaid"], 0)
        self.assertEqual(person.default_count, 0)
        self.assertFalse(hasattr(host, "market"))
        self.assertFalse(hasattr(host, "rng"))
        self.assertFalse(hasattr(host, "sovereign"))

    def test_partial_bond_recovery_conserves_debt_capital_and_deposits(self):
        host = self.host(producer_cash=.5)
        person = host.population[0]
        host.bonds = [Bond(person.account, 4, .1, 0, 5, arrears=1)]
        service = HouseholdLoanService(host)
        before_money = host.ledger.broad_money
        before_capital = person.assets + host.producer_assets
        self.assertEqual(service.liquidate_collateral(person, 3), .5)
        self.assertEqual(host.ledger.broad_money, before_money)
        self.assertEqual(person.assets + host.producer_assets, before_capital)
        self.assertAlmostEqual(sum(b.principal + b.arrears for b in host.bonds), 5)
        bought = next(b for b in host.bonds if b.holder == PRODUCER)
        self.assertAlmostEqual(bought.principal, .8)
        self.assertAlmostEqual(bought.arrears, .2)

    def test_resolution_sells_capital_then_destroys_only_actual_repayments(self):
        for borrower_default in (False, True):
            with self.subTest(borrower_default=borrower_default):
                host = self.host(cash=1, producer_cash=2)
                person = host.population[0]
                loan = Loan(0, 5, 1, 0, 0, 3, arrears=1)
                host.loans.append(loan)
                before_money = host.ledger.broad_money
                before_capital = person.assets + host.producer_assets
                HouseholdLoanService(host).resolve_loan(
                    person, loan, borrower_default=borrower_default)
                self.assertFalse(host.loans)
                self.assertEqual(host.flows["Loan interest paid"], 1)
                self.assertEqual(host.flows["Loan principal repaid"], 2)
                self.assertEqual(host.flows["Loan recoveries"], 3)
                self.assertEqual(host.flows["Loan principal losses"], 3)
                self.assertEqual(host.ledger.broad_money, before_money - 3)
                self.assertEqual(person.assets + host.producer_assets, before_capital)
                self.assertEqual(host.producer_assets, 4)
                self.assertEqual(person.default_count, int(borrower_default))
                self.assertEqual(person.last_default_year, 1 if borrower_default else None)
                self.assertEqual(host.ledger.transactions[-1]["Amount"], 3)
                self.assertIn("non-cash", host.ledger.transactions[-1]["Purpose"])

    def test_live_policy_population_and_contract_replacement_are_not_cached(self):
        host = self.host(cash=10)
        service = HouseholdLoanService(host)
        person = host.population[0]
        host.config = replace(host.config, lending_enabled=False)
        self.assertEqual(service.originate_loan(person, 2), 0)
        replacement = Resident(1, 40, 0)
        host.population = [replacement]
        host.ledger.accounts[replacement.account] = 3
        host.loans = [Loan(1, 2, 1, 0, 0, 5)]
        service.service_loans()
        self.assertEqual(host.loans[0].principal, 1)
        self.assertEqual(host.accounts[replacement.account], 2)
