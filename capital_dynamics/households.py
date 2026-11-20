"""Household investment demand, capital formation, and goods consumption.

Purchases use the existing firm market; underwriting and loan creation stay
behind the coordinator's credit entry points. Public investment remains fiscal
policy and is scheduled first by the coordinator. This component reads live
residents/accounts and uses the original simulation RNG without caching state.
Callers serialize workflows using the simulation's batch lock.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from capital_dynamics.monetary import MonetarySimulation


class HouseholdSpending:
    def __init__(self, sim: "MonetarySimulation"):
        self.sim = sim

    def invest(self) -> None:
        """Ration credit/goods pro rata, then apply risk only to newly formed capital."""
        sim = self.sim
        adults = [p for p in sim.population if 18 <= p.age < sim.config.retirement_age]
        own = [sim.accounts[p.account] * sim.config.private_investment_fraction for p in adults]
        credit = [min(sim.loan_quote(p)[0],
                      sim.config.loan_demand * sim.config.initial_money_per_person)
                  if sim.config.lending_enabled else 0.0 for p in adults]
        total_credit = sum(credit)
        credit_scale = min(1, sim.credit_room() / total_credit) if total_credit else 0
        desires = [cash + loan * credit_scale for cash, loan in zip(own, credit)]
        sim.nominal_demand += sum(desires)
        total = sum(desires)
        supply_value = sum(f.inventory * f.price for f in sim.market.active)
        scale = min(1, supply_value / total) if total else 0
        offers = {}
        for person, loan, desire in zip(adults, credit, desires):
            sim.originate_loan(person, loan * credit_scale * scale)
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
