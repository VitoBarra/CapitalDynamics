"""Slotted standalone hosts exercise the exact population-service contracts."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
import unittest

from capital_dynamics.accounts import BANK, GOV, HEALTH
from capital_dynamics.bonds import Bond
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.demography import DemographicContext, DemographicRandom, DemographicSystem
from capital_dynamics.healthcare import HealthcareContext, HealthcareSystem
from capital_dynamics.household_credit import Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


@dataclass(slots=True)
class HealthcareHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    mortality_multiplier: float = 1.0
    price: float = 2.0
    trade_price: float = 2.0
    spent: dict[str, float] = field(default_factory=lambda: {"Healthcare": 4.0})
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=1)


@dataclass(slots=True)
class ScalarRandom:
    draws: tuple[float, ...]
    position: int = 0
    calls: list[str] = field(default_factory=list)

    def rand(self) -> float:
        self.calls.append("rand")
        value = self.draws[self.position]
        self.position += 1
        return value

    def uniform(self, low: float, high: float) -> float:
        self.calls.append("uniform")
        return (low + high) / 2


@dataclass(slots=True)
class DemographicHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    rng: DemographicRandom
    next_id: int = 2
    public_assets: float = 0.0
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))
    loans: list[Loan] = field(default_factory=list)
    bonds: list[Bond] = field(default_factory=list)
    resolutions: list[tuple[int, bool]] = field(default_factory=list)

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=1)

    def death_probability(self, age: int, *, funded: bool = True) -> float:
        return .25 if funded else .5

    def individual_death_probability(self, person: Resident) -> float:
        return self.death_probability(person.age)

    def resolve_loan(self, person: Resident, loan: Loan, *, borrower_default: bool = True) -> None:
        # A supplied recovery operation, not a requirement to implement banking.
        self.resolutions.append((person.person_id, borrower_default))
        self.ledger.debit(person.account, loan.principal, BANK, "Test recovery", step=1)
        self.loans.remove(loan)


class PopulationContractTests(unittest.TestCase):
    def healthcare_host(self, config):
        people = [Resident(0, 20, 0), Resident(1, 80, 0)]
        return HealthcareHost(config, people, DepositLedger(
            {people[0].account: 10, people[1].account: 10, HEALTH: 20}))

    def test_healthcare_standalone_host_preserves_coordinator_behavior_in_all_modes(self):
        for mode in ("Public only", "Adaptive", "Private if affordable"):
            with self.subTest(mode=mode):
                config = MonetaryConfig(
                    pop_size=2, healthcare_choice_mode=mode,
                    private_healthcare_premium=.1, death_base_prob=.1,
                    healthcare_effectiveness=2, healthcare_response_rate=.5,
                )
                host = self.healthcare_host(config)
                context: HealthcareContext = host
                standalone = HealthcareSystem(context)
                sim = MonetarySimulation(config)
                sim.population = [Resident(0, 20, 0), Resident(1, 80, 0)]
                sim.accounts.update(host.accounts)
                sim.price, sim.trade_price = host.price, host.trade_price
                sim.spent["Healthcare"] = host.spent["Healthcare"]
                rng_state = sim.rng.get_state()
                before = host.ledger.broad_money
                standalone.distribute_income()
                standalone.update_health()
                sim.healthcare.distribute_income()
                sim.update_health()
                self.assertEqual(host.population, sim.population)
                self.assertEqual(host.mortality_multiplier, sim.mortality_multiplier)
                self.assertEqual(host.accounts[HEALTH], sim.accounts[HEALTH])
                for name in ("Public healthcare users", "Private healthcare users", "Private premiums"):
                    self.assertEqual(host.flows[name], sim.flows[name])
                self.assertEqual(host.ledger.broad_money, before)
                self.assertEqual(sim.rng.get_state()[0], rng_state[0])
                self.assertTrue((sim.rng.get_state()[1] == rng_state[1]).all())
                self.assertEqual(sim.rng.get_state()[2:], rng_state[2:])
                self.assertFalse(hasattr(host, "rng"))
                self.assertFalse(hasattr(host, "market"))

    def test_healthcare_observes_replaced_population_and_policy(self):
        host = self.healthcare_host(MonetaryConfig(healthcare_choice_mode="Public only"))
        system = HealthcareSystem(host)
        system.update_health()
        host.population = [host.population[0]]
        host.config = replace(host.config, healthcare_choice_mode="Private if affordable")
        system.update_health()
        self.assertEqual(host.flows["Private healthcare users"], 1)
        self.assertEqual(host.flows["Public healthcare users"], 0)

    def demographic_host(self, draws):
        people = [Resident(0, 20, 8), Resident(1, 30, 2, parent_id=0)]
        return DemographicHost(
            MonetaryConfig(birth_prob_max=1), people,
            DepositLedger({people[0].account: 6, people[1].account: 0, GOV: 0}),
            ScalarRandom(tuple(draws)),
        )

    def test_demographic_host_preserves_death_birth_order_and_endowments(self):
        host = self.demographic_host((.9, 0, 0))
        context: DemographicContext = host
        before_money = host.ledger.broad_money
        DemographicSystem(context).advance()
        self.assertEqual(host.rng.calls, ["rand", "rand", "rand", "uniform"])
        self.assertEqual([(p.person_id, p.age) for p in host.population], [(0, 21), (2, 0)])
        self.assertEqual([p.assets for p in host.population], [4, 4])
        self.assertEqual(host.public_assets, 2)
        self.assertEqual(host.accounts[host.population[-1].account], 3)
        self.assertEqual(host.flows["Expected mortality"], .25)
        self.assertEqual(host.flows["Observed mortality"], .5)
        self.assertEqual(host.ledger.broad_money, before_money)
        self.assertFalse(hasattr(host, "healthcare"))
        self.assertFalse(hasattr(host, "market"))
        self.assertFalse(hasattr(host, "bank_payment"))

    def test_demographic_host_delegates_recovery_before_distributing_estate(self):
        host = self.demographic_host(())
        parent, heir = host.population
        host.loans.append(Loan(0, 2, 1, 0, 0, 2))
        host.bonds.append(Bond(parent.account, 6, .03, 0, 5, arrears=3))
        DemographicSystem(host).settle_estates({0})
        self.assertEqual(host.resolutions, [(0, False)])
        self.assertFalse(host.loans)
        self.assertEqual(host.population, [heir])
        self.assertEqual(host.accounts[heir.account], 4)
        self.assertEqual(heir.assets, 10)
        self.assertEqual([(b.holder, b.principal, b.arrears) for b in host.bonds],
                         [(heir.account, 6, 3)])
        self.assertNotIn(parent.account, host.accounts)
        self.assertFalse(host.rng.calls)
