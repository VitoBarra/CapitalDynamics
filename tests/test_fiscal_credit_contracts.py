"""Fiscal and business-credit services run without an economy coordinator."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
import unittest

from capital_dynamics.accounts import BANK, EDUCATION, GOV, HEALTH, PRODUCER
from capital_dynamics.budget import ALLOCATION_FIELDS
from capital_dynamics.business_credit import BusinessCreditContext, BusinessLoanService, FirmLoan
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.firms import Firm
from capital_dynamics.fiscal import FiscalContext, FiscalPolicy
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.residents import Resident


@dataclass(slots=True)
class FiscalHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    price: float = 2.0
    policy_budget: float = 0.0
    budget_allocations: dict[str, float] = field(default_factory=dict)
    spent: dict[str, float] = field(default_factory=dict)
    public_assets: float = 5.0
    nominal_demand: float = 0.0
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    operations: list[str] = field(default_factory=list)

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    @property
    def shares(self) -> list[float]:
        return [getattr(self.config, name) for name in ALLOCATION_FIELDS]

    def net_wealth(self, person: Resident) -> float:
        return self.accounts[person.account] + person.assets * self.price

    def service_bonds(self) -> None:
        self.operations.append("debt service")
        self.ledger.debit(GOV, 20, BANK, "Debt service", step=1)

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        self.operations.append(purpose)
        return self.ledger.transfer(payer, payee, amount, purpose, step=1)

    def buy_capital(self, account: str, nominal: float) -> tuple[float, float]:
        # A deliberately supply-constrained capital seller.
        paid = self.transfer(account, PRODUCER, min(3, nominal), "Capital purchase")
        units = paid / self.price
        self.flows["Real investment"] += units
        return units, paid


@dataclass(slots=True)
class CreditMarket:
    firms: list[Firm]
    resolve_debt: Callable[[Firm], None]
    failures: list[int] = field(default_factory=list)

    def fail(self, firm: Firm) -> None:
        self.failures.append(firm.firm_id)
        self.resolve_debt(firm)
        firm.active = False


@dataclass(slots=True)
class BusinessHost:
    config: MonetaryConfig
    ledger: DepositLedger
    market: CreditMarket
    step_count: int = 0
    firm_loans: list[FirmLoan] = field(default_factory=list)
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    capacity: float = 10.0

    def credit_room(self) -> float:
        return self.capacity

    def bank_payment(self, account: str, amount: float, purpose: str) -> float:
        return self.ledger.debit(account, amount, BANK, purpose, step=self.step_count + 1)

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None:
        self.ledger.record(payer, payee, amount, purpose, step=self.step_count + 1)


class FiscalCreditContractTests(unittest.TestCase):
    def fiscal_host(self):
        people = [Resident(0, 30, 0), Resident(1, 70, 0)]
        return FiscalHost(
            MonetaryConfig(tau_base=.1, tau_max=.1, pension_per_person=1, index_pensions=True),
            people, DepositLedger({people[0].account: 10, people[1].account: 10,
                                   GOV: 100, HEALTH: 0, EDUCATION: 0, PRODUCER: 0}),
        )

    def test_fiscal_standalone_workflow_preserves_cash_and_budget_constraints(self):
        host = self.fiscal_host()
        context: FiscalContext = host
        policy = FiscalPolicy(context)
        policy.reset_budget()
        policy.collect_taxes()
        self.assertEqual(host.flows["Tax revenue"], 2)
        before_debt_service = host.ledger.broad_money
        policy.prepare_budget()
        self.assertEqual(host.policy_budget, 82)
        self.assertEqual(host.ledger.broad_money, before_debt_service - 20)
        before_payments = host.ledger.broad_money
        policy.pay_policies()
        policy.invest_public()
        self.assertLess(host.operations.index("debt service"), host.operations.index("UBI"))
        self.assertEqual(host.ledger.broad_money, before_payments)
        self.assertAlmostEqual(host.accounts[GOV], host.policy_budget - sum(host.spent.values()))
        self.assertEqual(host.spent["Pensions"], 2)
        self.assertEqual(host.spent["Public investment"], 3)
        self.assertEqual(host.flows["Real investment"], 1.5)
        self.assertAlmostEqual(host.public_assets, 5 + 1.5 * host.config.base_eff)
        self.assertAlmostEqual(host.nominal_demand, host.budget_allocations["Public investment"])
        self.assertTrue(all(value <= host.budget_allocations[name] for name, value in host.spent.items()))
        self.assertFalse(hasattr(host, "market"))
        self.assertFalse(hasattr(host, "rng"))

    def test_fiscal_contract_reads_live_settings_and_population(self):
        host = self.fiscal_host()
        policy = FiscalPolicy(host)
        policy.prepare_budget()
        host.config = replace(host.config, ubi_budget_fraction=.1)
        host.population = []
        policy.prepare_budget()
        self.assertEqual(host.budget_allocations["UBI"], host.policy_budget * .1)
        policy.pay_policies()
        self.assertEqual(host.spent["UBI"], 0)
        self.assertEqual(host.spent["Pensions"], 0)

    def business_host(self):
        firm = Firm(0, last_sales=100, last_profit=50)
        host = BusinessHost(
            MonetaryConfig(business_lending=True, firm_loan_term=1, policy_rate=0, loan_spread=0),
            DepositLedger({firm.account: 0}), CreditMarket([firm], lambda firm: None),
        )
        host.market.resolve_debt = BusinessLoanService(host).resolve_firm_debt
        return host

    def test_business_standalone_host_creates_and_retires_matching_debt_and_deposits(self):
        host = self.business_host()
        context: BusinessCreditContext = host
        service = BusinessLoanService(context)
        firm = host.market.firms[0]
        self.assertEqual(service.originate_firm_loan(firm, 4), 4)
        self.assertEqual(host.ledger.broad_money, 4)
        service.service_firm_loans()
        self.assertEqual(host.firm_loans[0].principal, 4)  # No issuance-year servicing.
        host.step_count = 1
        service.service_firm_loans()
        self.assertFalse(host.firm_loans)
        self.assertEqual(host.ledger.broad_money, 0)
        self.assertEqual(host.flows["Business principal repaid"], 4)
        self.assertFalse(host.market.failures)
        self.assertFalse(hasattr(host, "population"))
        self.assertFalse(hasattr(host.market, "buy"))

    def test_business_resolution_logs_losses_without_destroying_additional_money(self):
        host = self.business_host()
        service = BusinessLoanService(host)
        firm = host.market.firms[0]
        host.firm_loans = [FirmLoan(0, 5, 1, 0, 0, 2, arrears=1)]
        host.ledger.accounts[firm.account] = 3
        service.resolve_firm_debt(firm)
        self.assertEqual(host.flows["Business loan interest paid"], 1)
        self.assertEqual(host.flows["Business principal repaid"], 2)
        self.assertEqual(host.flows["Business principal losses"], 3)
        self.assertEqual(host.ledger.broad_money, 0)
        self.assertFalse(host.firm_loans)
        self.assertEqual(host.ledger.transactions[-1]["Amount"], 3)
        self.assertIn("non-cash", host.ledger.transactions[-1]["Purpose"])

    def test_business_market_failure_resolves_all_snapshot_contracts_once(self):
        host = self.business_host()
        host.firm_loans = [FirmLoan(0, 2, 1, 0, 0, 1), FirmLoan(0, 3, 1, 0, 0, 2)]
        BusinessLoanService(host).service_firm_loans()
        self.assertEqual(host.market.failures, [0])
        self.assertFalse(host.market.firms[0].active)
        self.assertFalse(host.firm_loans)
        self.assertEqual(host.flows["Business principal losses"], 5)
        self.assertEqual(host.ledger.broad_money, 0)
