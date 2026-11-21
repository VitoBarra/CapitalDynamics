"""Education uses only purchases, adopted tools, and live learning state."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
import unittest

from capital_dynamics.accounts import EDUCATION
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.education import EducationContext, EducationSystem, TEACHER
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


@dataclass(slots=True)
class Workplace:
    technology: float = 1.5


@dataclass(slots=True)
class MaterialsMarket:
    ledger: DepositLedger
    seller: str
    firms: list[Workplace] = field(default_factory=lambda: [Workplace()])
    inventory: float = 100.0

    def buy(self, offers: dict[str, float], purpose: str) -> dict[str, tuple[float, float]]:
        purchases = {}
        for account, offer in offers.items():
            paid = self.ledger.transfer(account, self.seller, min(offer, self.inventory * 2),
                                        purpose, step=1)
            units = paid / 2
            self.inventory -= units
            purchases[account] = paid, units
        return purchases


@dataclass(slots=True)
class EducationHost:
    config: MonetaryConfig
    population: list[Resident]
    ledger: DepositLedger
    market: MaterialsMarket
    seed: int = 42
    step_count: int = 0
    nominal_demand: float = 0.0
    trade_price: float = 1.0
    technology_index: float = 3.0
    flows: dict[str, float | None] = field(default_factory=lambda: defaultdict(float))

    @property
    def accounts(self) -> dict[str, float]:
        return self.ledger.accounts

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float:
        return self.ledger.transfer(payer, payee, amount, purpose, step=self.step_count + 1)


class EducationContractTests(unittest.TestCase):
    def test_standalone_schooling_matches_seeded_production_service(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                config = MonetaryConfig(pop_size=4, firm_count=1, university_enrollment_fraction=.5,
                                        retraining_participation=.4)
                sim = MonetarySimulation(config, seed=seed)
                people = [Resident(i, age, 0) for i, age in enumerate((17, 30, 18, 40))]
                for person in people:
                    person.school_years = 12 if person.age >= 18 else 11.5
                people[1].skill = 2
                seller = sim.market.firms[0].account
                ledger = DepositLedger({p.account: 10 for p in people} | {EDUCATION: 20, seller: 0})
                host = EducationHost(config, people, ledger, MaterialsMarket(ledger, seller), seed=seed)
                context: EducationContext = host
                education = EducationSystem(context)
                sim.population = deepcopy(people)
                sim.accounts.update(host.accounts)
                sim.technology_index = host.technology_index
                sim.market.firms[0].inventory = 100
                sim.market.firms[0].price = 2
                sim.market.firms[0].technology = 1.5
                before_money = ledger.broad_money
                education.prepare_year()
                sim.education.prepare_year()
                education.deliver()
                sim.education.deliver()
                self.assertEqual(host.population, sim.population)
                self.assertEqual(education.rng.getstate(), sim.education.rng.getstate())
                self.assertEqual(list(education.events), list(sim.education.events))
                for name, value in host.flows.items():
                    self.assertEqual(value, sim.flows[name], name)
                for account, balance in host.accounts.items():
                    self.assertAlmostEqual(balance, sim.accounts[account])
                self.assertEqual(ledger.broad_money, before_money)
                self.assertAlmostEqual(host.market.inventory, sim.market.inventory)
                self.assertFalse(hasattr(host, "energy"))
                self.assertFalse(hasattr(host.market, "fail"))

    def test_learning_uses_workplace_tools_except_for_teachers(self):
        people = [Resident(0, 30, 0, employer=0), Resident(1, 30, 0, employer=TEACHER)]
        ledger = DepositLedger({p.account: 0 for p in people} | {EDUCATION: 0, "Seller": 0})
        host = EducationHost(MonetaryConfig(), people, ledger, MaterialsMarket(ledger, "Seller"))
        education = EducationSystem(host)
        before_rng = education.rng.getstate()
        education.learn_from_work()
        self.assertAlmostEqual(people[0].technology_skill, 1.05)
        self.assertAlmostEqual(people[1].technology_skill, 1.2)
        self.assertEqual([p.work_experience for p in people], [1, 1])
        self.assertEqual(education.rng.getstate(), before_rng)
