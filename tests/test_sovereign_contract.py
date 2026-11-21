"""Standalone treasury workflows conserve deposits and contractual claims."""

from collections import defaultdict, deque
from dataclasses import dataclass, field, replace
import unittest

from capital_dynamics.accounts import BANK, GOV
from capital_dynamics.bonds import Bond, bond_values
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.residents import Resident
from capital_dynamics.sovereign import SovereignContext, SovereignDebtService


@dataclass(slots=True)
class TreasuryHost:
    config: MonetaryConfig
    ledger: DepositLedger
    population: list[Resident]
    bonds: list[Bond] = field(default_factory=list)
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    sovereign_events: deque[dict[str, int | float]] = field(default_factory=lambda: deque(maxlen=2))
    reputation_spread: float = 0.0
    sovereign_default_pending: bool = False
    sovereign_default_count: int = 0
    last_sovereign_default_year: int | None = None
    step_count: int = 0
    reference_nominal_output: float = 100.0
    reserves: float = 30.0
    capacity: float = 10.0

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    @property
    def current_year(self) -> int:
        return self.step_count + 1

    def credit_room(self) -> float:
        return self.capacity

    def issue_money(self, amount: float) -> float:
        issued = self.ledger.credit(GOV, amount, "Authority", "Issuance", step=self.current_year)
        self.reserves += issued
        self.flows["Money issued"] += issued
        return issued

    def bond_values(self, bond: Bond, *, required_yield: float) -> tuple[float, float]:
        return bond_values(bond, year=self.current_year, required_yield=required_yield)

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=self.current_year)

    def bank_payment(self, account: str, amount: float, purpose: str) -> float:
        return self.ledger.debit(account, amount, BANK, purpose, step=self.current_year)

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None:
        self.ledger.record(payer, payee, amount, purpose, step=self.current_year)


class SovereignContractTests(unittest.TestCase):
    def host(self):
        person = Resident(0, 30, 0)
        return TreasuryHost(
            MonetaryConfig(bond_rate=0, sovereign_base_spread=0,
                           sovereign_debt_sensitivity=0, sovereign_arrears_sensitivity=0,
                           bond_term=1, debt_ceiling=10),
            DepositLedger({person.account: 20, GOV: 0}), [person],
        )

    def test_standalone_purchases_and_repayments_distinguish_transfers_from_creation(self):
        host = self.host()
        context: SovereignContext = host
        service = SovereignDebtService(context)
        before_money, reserves = host.ledger.broad_money, host.reserves
        self.assertEqual(service.sell_bond(host.population[0].account, 4), 4)
        self.assertEqual(host.ledger.broad_money, before_money)
        self.assertEqual(service.sell_bond(BANK, 6), 6)
        self.assertEqual(host.ledger.broad_money, before_money + 6)
        self.assertEqual(service.debt, 10)
        host.step_count = 1
        service.service_bonds()
        self.assertEqual(service.debt, 0)
        self.assertEqual(host.ledger.broad_money, before_money)
        self.assertEqual(host.accounts[GOV], 0)
        self.assertEqual(host.reserves, reserves)
        self.assertEqual(host.flows["Bank bond repayments"], 6)
        self.assertFalse(hasattr(host, "market"))
        self.assertFalse(hasattr(host, "banking"))
        self.assertFalse(hasattr(host, "advance"))

    def test_matched_rollover_cannot_spend_above_ceiling_on_other_obligations(self):
        host = self.host()
        person = host.population[0]
        host.bonds = [Bond(person.account, 10, 0, 0, 1)]
        service = SovereignDebtService(host)
        before_money = host.ledger.broad_money
        self.assertEqual(service.sell_bond(BANK, 10, refinance=True), 10)
        self.assertEqual(service.debt, 10)
        self.assertEqual(host.accounts[GOV], 0)
        self.assertEqual(host.flows["Refinanced principal"], 10)
        self.assertEqual(host.ledger.broad_money, before_money + 10)
        self.assertEqual(host.accounts[person.account], 30)
        self.assertEqual([b.holder for b in host.bonds], [BANK])

    def test_queued_default_is_non_cash_and_respects_exclusion_boundary(self):
        host = self.host()
        host.config = replace(host.config, sovereign_exclusion_years=2)
        host.bonds = [Bond(BANK, 4, .1, 0, 3, arrears=1),
                      Bond(host.population[0].account, 6, .1, 0, 3, arrears=2)]
        host.sovereign_default_pending = True
        service = SovereignDebtService(host)
        before = dict(host.accounts)
        service.begin_year()
        self.assertEqual(host.accounts, before)
        self.assertFalse(host.bonds)
        self.assertFalse(host.sovereign_default_pending)
        self.assertEqual(host.sovereign_default_count, 1)
        self.assertEqual(host.flows["Sovereign debt written off"], 13)
        self.assertEqual(host.flows["Bank bond principal losses"], 4)
        self.assertEqual(len(host.sovereign_events), 1)
        self.assertTrue(all("non-cash" in row["Purpose"] for row in host.ledger.transactions))
        host.step_count = 2
        self.assertFalse(service.market_access)
        host.step_count = 3
        self.assertTrue(service.market_access)

    def test_financing_observes_live_settings_and_issuance_operation(self):
        host = self.host()
        service = SovereignDebtService(host)
        host.config = replace(host.config, monetary_financing=True, issuance_per_step=2,
                              government_borrowing=False)
        before_money, before_reserves = host.ledger.broad_money, host.reserves
        service.fund_government()
        self.assertEqual(host.ledger.broad_money, before_money + 2)
        self.assertEqual(host.reserves, before_reserves + 2)
        self.assertEqual(host.accounts[GOV], 2)
        self.assertEqual(service.debt, 0)
