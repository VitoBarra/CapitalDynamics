"""Population initialization, mortality cohorts, estate settlement, and births.

The component uses the coordinator's live population, accounts, contracts, and
existing random streams. No extra random generator is introduced during annual
updates, and loans are resolved before distributing an estate.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from dataclasses import replace
import random
from typing import TYPE_CHECKING, Protocol

from capital_dynamics.accounts import GOV
from capital_dynamics.economics import age_dependent_birth_prob
from capital_dynamics.residents import Resident

if TYPE_CHECKING:
    from capital_dynamics.bonds import Bond
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.household_credit import Loan


class DemographicRandom(Protocol):
    """The two scalar draws required, compatible with the existing NumPy stream."""

    def rand(self) -> float: ...

    def uniform(self, low: float, high: float) -> float: ...


class DemographicContext(Protocol):
    """Population and estate operations without a concrete simulation dependency.

    Mortality policy and loan recovery belong to supplied operations, not this
    service. The host owns serialization and retains the original random stream.
    """

    population: list[Resident]
    next_id: int
    public_assets: float

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def accounts(self) -> MutableMapping[str, float]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def loans(self) -> Sequence[Loan]: ...

    @property
    def bonds(self) -> list[Bond]: ...

    @property
    def rng(self) -> DemographicRandom: ...

    def death_probability(self, age: int, *, funded: bool = True) -> float: ...

    def individual_death_probability(self, person: Resident) -> float: ...

    def resolve_loan(self, person: Resident, loan: Loan, *, borrower_default: bool = True) -> None: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...


def initial_population(config: "MonetaryConfig", seed: int) -> list[Resident]:
    """Create the starting cohort using the original independent age/preference streams."""
    ages, preferences = random.Random(seed), random.Random(seed + 1)
    population = [
        Resident(i, ages.randint(1, 50), config.initial_capacity / config.pop_size,
                 healthcare_preference=preferences.uniform(0.5, 1.5))
        for i in range(config.pop_size)
    ]
    for person in population:
        # Synthetic pre-simulation schooling, independent of wealth.
        person.school_years = min(12, max(0, person.age - 6))
    return population


class DemographicSystem:
    def __init__(self, sim: DemographicContext):
        self.sim: DemographicContext = sim

    def mortality_observations(
        self, *, individual_risks: Sequence[float] | None = None,
    ) -> dict[str, float]:
        """Mean age-specific risks for the same cohort, before mortality draws."""
        sim = self.sim
        count = len(sim.population)
        unfunded_by_age: dict[int, float] = {}
        public_by_age: dict[int, float] = {}
        unfunded, public = [], []
        for person in sim.population:
            if person.age not in unfunded_by_age:
                unfunded_by_age[person.age] = sim.death_probability(person.age, funded=False)
                public_by_age[person.age] = sim.death_probability(person.age)
            unfunded.append(unfunded_by_age[person.age])
            public.append(public_by_age[person.age])
        risks = {
            "Unfunded mortality": unfunded,
            "Public care mortality": public,
            "Expected mortality": (list(individual_risks) if individual_risks is not None
                                  else [sim.individual_death_probability(p) for p in sim.population]),
        }
        return {name: sum(values) / count if count else float("nan") for name, values in risks.items()}

    def settle_estates(self, dead_ids: set[int]) -> None:
        sim = self.sim
        survivors = [p for p in sim.population if p.person_id not in dead_ids]
        for person in [p for p in sim.population if p.person_id in dead_ids]:
            for loan in [x for x in sim.loans if x.borrower == person.person_id]:
                sim.resolve_loan(person, loan, borrower_default=False)
            heirs = [p for p in survivors if p.parent_id == person.person_id]
            if heirs:
                money = sim.accounts[person.account]
                for heir in heirs:
                    sim.transfer(person.account, heir.account, money / len(heirs), "Inheritance")
                    heir.assets += person.assets / len(heirs)
                for bond in [b for b in sim.bonds if b.holder == person.account]:
                    for heir in heirs:
                        sim.bonds.append(replace(bond, holder=heir.account, principal=bond.principal / len(heirs),
                                                 arrears=bond.arrears / len(heirs)))
                    sim.bonds.remove(bond)
            else:
                sim.flows["Estate revenue"] += sim.transfer(person.account, GOV, sim.accounts[person.account], "Unclaimed estate")
                sim.public_assets += person.assets
                # Government-held own bonds are cancelled, not counted as revenue.
                for bond in [b for b in sim.bonds if b.holder == person.account]:
                    sim.flows["Estate debt cancellation"] += bond.principal + bond.arrears
                    sim.bonds.remove(bond)
            del sim.accounts[person.account]
        sim.population = survivors

    def advance(self) -> None:
        """Observe the opening cohort, settle deaths, then age survivors and add births."""
        sim = self.sim
        individual_risks = [sim.individual_death_probability(p) for p in sim.population]
        sim.flows.update(self.mortality_observations(individual_risks=individual_risks))
        dead = {p.person_id for p, risk in zip(sim.population, individual_risks)
                if sim.rng.rand() < risk}
        sim.flows["Deaths"] = len(dead)
        sim.flows["Observed mortality"] = len(dead) / len(sim.population) if sim.population else 0.0
        self.settle_estates(dead)
        newborns = []
        for p in sim.population:
            p.age += 1
            if sim.rng.rand() < age_dependent_birth_prob(p.age, sim.config.birth_prob_max):
                child = Resident(sim.next_id, 0, p.assets / 2, parent_id=p.person_id,
                                 healthcare_preference=float(sim.rng.uniform(0.5, 1.5)))
                sim.next_id += 1
                p.assets /= 2
                sim.accounts[child.account] = 0.0
                sim.transfer(p.account, child.account, sim.accounts[p.account] / 2, "Birth endowment")
                newborns.append(child)
        sim.population.extend(newborns)
