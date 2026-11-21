"""Household investment demand, capital formation, and goods consumption.

Purchases use the existing firm market; underwriting and loan creation stay
behind the coordinator's credit entry points. Public investment remains fiscal
policy and is scheduled first by the coordinator. This component reads live
residents/accounts and uses the original simulation RNG without caching state.
Callers serialize workflows using the simulation's batch lock.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.residents import Resident


class GoodsOffer(Protocol):
    """Only inventory and price are needed to size household credit demand."""

    @property
    def inventory(self) -> float: ...

    @property
    def price(self) -> float: ...


class HouseholdGoodsMarket(Protocol):
    @property
    def active(self) -> Sequence[GoodsOffer]: ...

    def buy(self, offers: dict[str, float], purpose: str) -> dict[str, tuple[float, float]]: ...


class InvestmentRandom(Protocol):
    def rand(self) -> float: ...


class HouseholdSpendingContext(Protocol):
    """Demand, purchases, and credit operations; no production or fiscal API.

    Purchases return actual (payment, units) for every offered account.
    The host supplies the existing investment RNG and serializes workflows.
    """

    nominal_demand: float

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def accounts(self) -> Mapping[str, float]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def market(self) -> HouseholdGoodsMarket: ...

    @property
    def rng(self) -> InvestmentRandom: ...

    def loan_quote(self, person: Resident) -> tuple[float, float, float]: ...

    def credit_room(self) -> float: ...

    def originate_loan(self, person: Resident, requested: float) -> float: ...


class HouseholdSpending:
    def __init__(self, sim: HouseholdSpendingContext):
        self.sim: HouseholdSpendingContext = sim

    def invest(self) -> None:
        """Ration credit/goods pro rata, then apply risk only to newly formed capital."""
        sim = self.sim
        adults = [p for p in sim.population if 18 <= p.age < sim.config.retirement_age]
        own = [sim.accounts[p.account] * sim.config.private_investment_fraction for p in adults]
        bulk_quotes = getattr(sim, "loan_quotes", None)
        if sim.config.lending_enabled:
            quotes = (bulk_quotes(adults) if bulk_quotes is not None
                      else [sim.loan_quote(p) for p in adults])
        else:
            quotes = [(0.0, 0.0, 0.0) for _ in adults]
        credit = [min(quote[0],
                      sim.config.loan_demand * sim.config.initial_money_per_person)
                  for quote in quotes]
        total_credit = sum(credit)
        credit_scale = min(1, sim.credit_room() / total_credit) if total_credit else 0
        desires = [cash + loan * credit_scale for cash, loan in zip(own, credit)]
        sim.nominal_demand += sum(desires)
        total = sum(desires)
        supply_value = sum(f.inventory * f.price for f in sim.market.active)
        scale = min(1, supply_value / total) if total else 0
        offers = {}
        originate_quoted = getattr(sim, "originate_loan_with_quote", None)
        requests = [(person, loan * credit_scale * scale, quote)
                    for person, loan, quote in zip(adults, credit, quotes)]
        batch_originate = getattr(sim, "originate_loans_with_quotes", None)
        if batch_originate is not None:
            batch_originate(requests)
        else:
            for person, requested, quote in requests:
                if originate_quoted is None:
                    sim.originate_loan(person, requested)
                else:
                    originate_quoted(person, requested, quote)
        for person, desire in zip(adults, desires):
            # Full funded cash offers reveal unmet demand, while loan creation
            # remains limited to the purchases that available goods can support.
            offers[person.account] = min(desire, sim.accounts[person.account])
        purchases = sim.market.buy(offers, "Private capital goods purchase")
        for person in adults:
            _, units = purchases[person.account]
            sim.flows["Real investment"] += units
            efficiency = sim.config.base_eff
            # Preserve one draw per eligible adult, including zero-unit purchases.
            failed = sim.rng.rand() < sim.config.investment_risk
            if failed:
                efficiency *= 1 - sim.config.failed_investment_loss
            if units > 0:
                sim.flows["Failed private investments"] += int(failed)
                sim.flows["Private capital shortfall"] += units * (sim.config.base_eff - efficiency)
                sim.flows["Private capital added"] += units * efficiency
            person.assets += units * efficiency

    def consume(self) -> None:
        """Allocate rate-adjusted household cash offers using actual purchased units."""
        sim = self.sim
        fraction = sim.config.consumption_fraction / (1 + sim.config.policy_rate)
        offers = [sim.accounts[p.account] * fraction for p in sim.population]
        sim.nominal_demand += sum(offers)
        purchases = sim.market.buy({p.account: offer for p, offer in zip(sim.population, offers)}, "Consumption")
        units = 0.0
        for person in sim.population:
            paid, bought = purchases[person.account]
            person.consumption_paid += paid
            person.consumption_units += bought
            sim.flows["Consumption"] += paid
            units += bought
        sim.flows["Real consumption"] = units
