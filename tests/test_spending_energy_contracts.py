"""Standalone spending and energy hosts preserve randomness and real stocks."""

from collections import defaultdict
from dataclasses import dataclass, field
import unittest

import numpy as np

from capital_dynamics.accounts import ENERGY
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.energy import EnergyContext, EnergySystem
from capital_dynamics.households import HouseholdSpending, HouseholdSpendingContext
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


@dataclass(slots=True)
class GoodsStock:
    inventory: float = 3.0
    price: float = 2.0


@dataclass(slots=True)
class StandaloneGoodsMarket:
    ledger: DepositLedger
    active: list[GoodsStock] = field(default_factory=lambda: [GoodsStock()])

    def buy(self, offers: dict[str, float], purpose: str) -> dict[str, tuple[float, float]]:
        stock = self.active[0]
        total = sum(offers.values())
        scale = min(1, stock.inventory * stock.price / total) if total else 0
        purchases = {}
        for account, offer in offers.items():
            paid = self.ledger.transfer(account, "Seller", offer * scale, purpose, step=1)
            units = paid / stock.price
            stock.inventory = max(0, stock.inventory - units)
            purchases[account] = paid, units
        return purchases


@dataclass(slots=True)
class SpendingHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    market: StandaloneGoodsMarket
    rng: np.random.RandomState
    nominal_demand: float = 0.0
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def loan_quote(self, person: Resident) -> tuple[float, float, float]:
        raise AssertionError("Disabled credit must not request quotes")

    def credit_room(self) -> float:
        raise AssertionError("Disabled credit must not query capacity")

    def originate_loan(self, person: Resident, requested: float) -> float:
        assert requested == 0
        return 0.0


@dataclass(slots=True)
class EnergyCustomer:
    firm_id: int
    account: str
    energy_used: float = 0.0
    energy_cost: float = 0.0


@dataclass(slots=True)
class EnergyHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    seed: int = 42
    step_count: int = 0
    output: float = 0.0
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=self.step_count + 1)


class SpendingEnergyContractTests(unittest.TestCase):
    def test_standalone_investment_preserves_one_draw_per_adult_even_without_goods(self):
        for inventory in (0, 3):
            with self.subTest(inventory=inventory):
                people = [Resident(i, age, 10) for i, age in enumerate((17, 18, 64, 65))]
                ledger = DepositLedger({p.account: 10 for p in people} | {"Seller": 0})
                host = SpendingHost(
                    MonetaryConfig(lending_enabled=False, private_investment_fraction=.5,
                                   base_eff=.5, investment_risk=.5, failed_investment_loss=.5),
                    people, ledger, StandaloneGoodsMarket(ledger, [GoodsStock(inventory)]),
                    np.random.RandomState(42),
                )
                context: HouseholdSpendingContext = host
                expected_rng = np.random.RandomState(42)
                expected_added = sum(
                    inventory / 2 * .5 * (.5 if expected_rng.rand() < .5 else 1)
                    for _ in range(2)
                )
                before_money = ledger.broad_money
                service = HouseholdSpending(context)
                service.invest()
                self.assertAlmostEqual(sum(p.assets for p in people), 40 + expected_added)
                self.assertAlmostEqual(host.flows["Real investment"], inventory)
                self.assertEqual(host.market.active[0].inventory, 0)
                self.assertEqual(ledger.broad_money, before_money)
                np.testing.assert_equal(host.rng.get_state(), expected_rng.get_state())
                # Consumption observes empty inventory and never draws randomness.
                service.consume()
                np.testing.assert_equal(host.rng.get_state(), expected_rng.get_state())
                self.assertEqual(host.flows["Real consumption"], 0)
                self.assertFalse(hasattr(host.market, "firms"))
                self.assertFalse(hasattr(host, "fiscal"))

    def test_standalone_energy_matches_production_seeded_shock_quotes(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                config = MonetaryConfig(pop_size=1, energy_supply=5, energy_intensity=.5,
                                        energy_shock_probability=.5, energy_shock_duration=2)
                person = Resident(0, 30, 0)
                host = EnergyHost(config, [person], DepositLedger(
                    {person.account: 0, ENERGY: 0, "Buyer": 100}), seed=seed)
                context: EnergyContext = host
                standalone = EnergySystem(context)
                sim = MonetarySimulation(config, seed=seed)
                for year in range(6):
                    host.step_count = sim.step_count = year
                    if year == 2:
                        standalone.shock_pending = sim.energy.shock_pending = True
                    standalone.allocate({0: 12})
                    sim.energy.allocate({0: 12})
                    self.assertEqual(standalone.available, sim.energy.available)
                    self.assertEqual(standalone.price, sim.energy.price)
                    self.assertEqual(standalone.quotas, sim.energy.quotas)
                    self.assertEqual(list(standalone.events), list(sim.energy.events))
                    self.assertEqual(standalone.rng.getstate(), sim.energy.rng.getstate())
                self.assertFalse(hasattr(host, "market"))

    def test_standalone_energy_payments_conserve_deposits_and_physical_input(self):
        person = Resident(0, 30, 0)
        host = EnergyHost(
            MonetaryConfig(energy_supply=5, energy_intensity=.5,
                           energy_shock_probability=0, energy_income_fraction=.5),
            [person], DepositLedger({person.account: 0, ENERGY: 0, "Buyer": 100}),
        )
        customer = EnergyCustomer(0, "Buyer")
        service = EnergySystem(host)
        before_money = host.ledger.broad_money
        service.allocate({0: 12})
        limit = service.output_limit(customer, 12)
        delivered = service.purchase(customer, limit * host.config.energy_intensity)
        host.output = delivered / host.config.energy_intensity
        service.close_year()
        self.assertEqual(host.flows["Energy balance error"], 0)
        self.assertEqual(host.flows["Energy input balance error"], 0)
        self.assertEqual(host.ledger.broad_money, before_money)
        self.assertEqual(customer.energy_used, delivered)
        self.assertEqual(person.income_received, customer.energy_cost * .5)
