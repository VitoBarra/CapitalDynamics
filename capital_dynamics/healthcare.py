"""Healthcare coverage, premiums, provider income, and mortality protection.

This component uses live resident/account state and existing transfer operations.
Fiscal appropriations stay in ``fiscal.py``; cohort measurement and mortality
draws stay in ``demography.py``. Healthcare choices themselves consume no random
draws. Sector workflows require the caller's simulation batch lock.
"""

from collections.abc import Mapping, MutableMapping, Sequence
from typing import Protocol

from capital_dynamics.accounts import HEALTH
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.economics import mortality_probability
from capital_dynamics.residents import Resident


class HealthcareContext(Protocol):
    """Live coverage inputs and payments; no RNG, credit, or scheduling API.

    Only public protection, resident observations, and flow entries are mutated.
    Payments must cap transfers at available deposits and conserve total money.
    The host serializes workflows and supplies already validated settings.
    """

    mortality_multiplier: float

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def accounts(self) -> Mapping[str, float]: ...

    @property
    def spent(self) -> Mapping[str, float]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def price(self) -> float: ...

    @property
    def trade_price(self) -> float: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...

EPS = 1e-9


class HealthcareSystem:
    def __init__(self, sim: HealthcareContext):
        self.sim: HealthcareContext = sim

    def death_probability(self, age: int, *, funded: bool = True, risk_factor: float | None = None) -> float:
        sim = self.sim
        protection = (sim.mortality_multiplier if funded else 1.0) if risk_factor is None else risk_factor
        return mortality_probability(age, sim.config, protection)

    def private_death_probability(self, age: int) -> float:
        sim = self.sim
        return mortality_probability(age, sim.config, sim.config.private_healthcare_mortality_factor)

    def private_premium(self, age: int) -> float:
        """Quote the age-loaded base premium; coverage selection adds price indexation."""
        config = self.sim.config
        return config.initial_money_per_person * config.private_healthcare_premium * (
            1 + config.private_healthcare_age_loading * age / 100)

    def individual_death_probability(self, person: "Resident") -> float:
        return (self.private_death_probability(person.age) if person.healthcare_choice == "Private"
                else self.death_probability(person.age))

    def distribute_income(self) -> None:
        """Recycle a fixed share of provider deposits as resident healthcare income."""
        sim = self.sim
        health_pay = sim.accounts[HEALTH] * sim.config.wage_fraction
        if not sim.population:
            return
        requests = [(person.account, health_pay / len(sim.population)) for person in sim.population]
        transfer_many = getattr(sim, "transfer_many", None)
        if transfer_many is None:
            paid_amounts = [sim.transfer(HEALTH, account, amount, "Healthcare income")
                            for account, amount in requests]
        else:
            paid_amounts = transfer_many(HEALTH, requests, "Healthcare income")
        for person, paid in zip(sim.population, paid_amounts):
            person.income_received += paid

    def update_health(self) -> None:
        """Adjust public protection, select coverage, and pay affordable premiums."""
        sim = self.sim
        sim.flows["Public healthcare users"] = 0
        sim.flows["Private healthcare users"] = 0
        real_funding = sim.spent["Healthcare"] / sim.trade_price / max(len(sim.population), 1) / sim.config.initial_money_per_person
        target = sim.config.mortality_floor_fraction + (1 - sim.config.mortality_floor_fraction) / (
            1 + sim.config.healthcare_effectiveness * real_funding)
        sim.mortality_multiplier += sim.config.healthcare_response_rate * (target - sim.mortality_multiplier)
        for person in sim.population:
            person.healthcare_choice, person.healthcare_premium = "Public", 0.0
            # Private premium is indexed to prices; affordability uses liquid money.
            premium = self.private_premium(person.age) * sim.price
            money = sim.accounts[person.account]
            gain = self.death_probability(person.age) - self.private_death_probability(person.age)
            wants = sim.config.healthcare_choice_mode == "Private if affordable" or (
                sim.config.healthcare_choice_mode == "Adaptive" and
                gain * sim.config.healthcare_choice_priority * person.healthcare_preference > premium / max(money, EPS))
            if wants and premium <= money * sim.config.private_healthcare_max_wealth_fraction:
                person.healthcare_premium = sim.transfer(person.account, HEALTH, premium, "Private healthcare premium")
                person.healthcare_choice = "Private"
                sim.flows["Private premiums"] += person.healthcare_premium
                sim.flows["Private healthcare users"] += 1
            else:
                sim.flows["Public healthcare users"] += 1
