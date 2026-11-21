"""A standalone host composes market, energy, and credit without a scheduler."""

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import unittest

from capital_dynamics.accounts import BANK, ENERGY, PRODUCER
from capital_dynamics.business_credit import BusinessLoanService, FirmLoan
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.education import AdoptedTechnology
from capital_dynamics.energy import EnergySystem
from capital_dynamics.firms import Firm, FirmContext, FirmMarket
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


class NeutralSkills:
    def worker_multiplier(self, person: Resident, firm: AdoptedTechnology) -> float:
        return 1.0


@dataclass(slots=True)
class FirmHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    seed: int = 42
    step_count: int = 0
    capacity: float = 40.0
    price: float = 1.0
    trade_price: float = 1.0
    inflation: float = 0.0
    output: float = 0.0
    technology_index: float = 1.0
    technology_breakthroughs: int = 0
    technology_events: deque[dict[str, str | int | float]] = field(default_factory=deque)
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    firm_loans: list[FirmLoan] = field(default_factory=list)
    education: NeutralSkills = field(default_factory=NeutralSkills)
    energy: EnergySystem = field(init=False)
    market: FirmMarket = field(init=False)
    credit: BusinessLoanService = field(init=False)

    def __post_init__(self) -> None:
        self.energy = EnergySystem(self)
        self.market = FirmMarket(self)
        self.credit = BusinessLoanService(self)

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=self.step_count + 1)

    def bank_payment(self, account: str, amount: float, purpose: str) -> float:
        return self.ledger.debit(account, amount, BANK, purpose, step=self.step_count + 1)

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None:
        self.ledger.record(payer, payee, amount, purpose, step=self.step_count + 1)

    def credit_room(self) -> float:
        return 0.0

    def originate_firm_loan(self, firm: Firm, requested: float) -> float:
        return self.credit.originate_firm_loan(firm, requested)

    def service_firm_loans(self) -> None:
        self.credit.service_firm_loans()

    def resolve_firm_debt(self, firm: Firm) -> None:
        self.credit.resolve_firm_debt(firm)


class FirmContractTests(unittest.TestCase):
    def host(self, seed=42):
        config = MonetaryConfig(
            pop_size=2, firm_count=2, initial_capacity=40, initial_money_per_person=10,
            initial_producer_money=100, productivity_growth=0,
            technology_breakthrough_probability=0, research_spending_fraction=0,
            skill_productivity_effect=0, technology_skill_penalty=0, firm_entry_fraction=1,
            energy_shock_probability=0, business_lending=False,
        )
        people = [Resident(i, 30, 20, school_years=12) for i in range(2)]
        return FirmHost(config, people, DepositLedger(
            {p.account: 10 for p in people} | {PRODUCER: 100, ENERGY: 0}), seed=seed)

    def test_standalone_seeded_production_and_closing_match_the_production_host(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                host = self.host(seed)
                context: FirmContext = host
                market = host.market
                self.assertIs(market.sim, context)
                sim = MonetarySimulation(host.config, seed=seed)
                sim.population = deepcopy(host.population)
                before_money = host.ledger.broad_money
                market.innovate()
                sim.market.innovate()
                market.begin_year()
                sim.market.begin_year()
                offers = {p.account: 5.0 for p in host.population}
                purchases = market.buy(offers, "Test consumption")
                self.assertEqual(purchases, sim.market.buy(offers, "Test consumption"))
                host.flows["Real consumption"] = sum(units for _, units in purchases.values())
                sim.flows["Real consumption"] = host.flows["Real consumption"]
                market.close_year()
                sim.market.close_year()
                host.energy.close_year()
                sim.energy.close_year()
                self.assertEqual([asdict(f) for f in market.firms],
                                 [asdict(f) for f in sim.market.firms])
                self.assertEqual(host.population, sim.population)
                self.assertEqual(market.rng.getstate(), sim.market.rng.getstate())
                self.assertEqual(host.price, sim.price)
                for account, balance in host.accounts.items():
                    self.assertAlmostEqual(balance, sim.accounts[account])
                self.assertEqual(host.ledger.broad_money, before_money)
                for metric in ("Inventory balance error", "Energy balance error", "Energy input balance error"):
                    self.assertAlmostEqual(host.flows[metric], 0)
                self.assertFalse(hasattr(host, "step"))
                self.assertFalse(hasattr(host, "fiscal"))

    def test_failure_and_reentry_preserve_capital_deposits_and_firm_identity(self):
        host = self.host()
        failed, rival = host.market.firms
        failed.inventory, rival.inventory = 4, 2
        host.accounts[rival.account] = 4
        before_money = host.ledger.broad_money
        before_capital = sum(p.assets for p in host.population)
        opening_stock = host.market.inventory
        host.market.fail(failed)
        self.assertFalse(failed.active)
        self.assertEqual(failed.inventory, 0)
        self.assertEqual(host.market.inventory + host.flows["Inventory scrapped"], opening_stock)
        self.assertEqual(host.ledger.broad_money, before_money)
        host.market.fail(failed)
        self.assertEqual(host.flows["Firm failures"], 1)
        host.market.enter(host.population)
        self.assertEqual(len(host.market.active), 2)
        self.assertEqual([f.firm_id for f in host.market.firms], [0, 1, 2])
        self.assertEqual(host.flows["Firm entries"], 1)
        self.assertEqual(sum(p.assets for p in host.population), before_capital)
        self.assertEqual(host.ledger.broad_money, before_money)
