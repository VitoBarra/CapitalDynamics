"""Wealth taxation and execution of the shared public spending budget.

Allocation rules remain pure in ``budget.py``; sovereign financing and mandatory
debt service remain in ``sovereign.py``. This component executes fiscal policy
using the coordinator's live accounts and annual flows, without caching budget
state or creating an independent treasury. Callers serialize sector workflows
using the simulation's batch lock.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from typing import TYPE_CHECKING, Protocol

import numpy as np

from capital_dynamics.accounts import EDUCATION, GOV, HEALTH
from capital_dynamics.budget import allocate
from capital_dynamics.economics import wealth_tax_rates

if TYPE_CHECKING:
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.residents import Resident


class FiscalContext(Protocol):
    """Fiscal observations and execution operations, without annual scheduling.

    Debt service runs before allocation. Transfers conserve deposits; capital
    purchases return (actual units, actual payment), not desired quantities.
    The host serializes workflows and supplies validated policy settings.
    """

    policy_budget: float
    budget_allocations: dict[str, float]
    spent: dict[str, float]
    public_assets: float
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
    def shares(self) -> Sequence[float]: ...

    @property
    def price(self) -> float: ...

    def net_wealth(self, person: Resident) -> float: ...

    def service_bonds(self) -> None: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...

    def buy_capital(self, account: str, nominal: float) -> tuple[float, float]: ...


class FiscalPolicy:
    def __init__(self, sim: FiscalContext):
        self.sim: FiscalContext = sim

    def reset_budget(self) -> None:
        sim = self.sim
        sim.policy_budget = 0.0
        sim.budget_allocations = allocate(0, sim.shares)
        sim.spent = dict.fromkeys(sim.budget_allocations, 0.0)

    def collect_taxes(self) -> None:
        sim = self.sim
        bulk_wealth = getattr(sim, "net_wealth_by_person", None)
        wealth = (bulk_wealth() if bulk_wealth is not None
                  else [sim.net_wealth(person) for person in sim.population])
        taxable = np.array([max(0, value) for value in wealth])
        rates = wealth_tax_rates(taxable, sim.config)
        sim.flows["Minimum applied tax rate"] = float(rates.min()) if len(rates) else 0.0
        sim.flows["Maximum applied tax rate"] = float(rates.max()) if len(rates) else 0.0
        due = sum(taxable * rates)
        payments = [(person.account, wealth * rate)
                    for person, wealth, rate in zip(sim.population, taxable, rates)]
        transfer_many_to = getattr(sim, "transfer_many_to", None)
        if transfer_many_to is None:
            paid_amounts = [sim.transfer(account, GOV, amount, "Net wealth tax")
                            for account, amount in payments]
        else:
            paid_amounts = transfer_many_to(payments, GOV, "Net wealth tax")
        for person, paid in zip(sim.population, paid_amounts):
            person.tax_paid += paid
            sim.flows["Tax revenue"] += paid
        sim.flows["Unpaid wealth tax"] = max(0, due - sim.flows["Tax revenue"])
        sim.flows["Effective wealth tax rate"] = sim.flows["Tax revenue"] / float(taxable.sum()) if taxable.sum() else 0.0

    def prepare_budget(self) -> None:
        """Allocate only the treasury deposits remaining after mandatory service."""
        sim = self.sim
        sim.service_bonds()
        sim.policy_budget = sim.accounts[GOV]
        sim.budget_allocations = allocate(sim.policy_budget, sim.shares)
        sim.spent = {name: 0.0 for name in sim.budget_allocations}

    def pay_policies(self) -> None:
        sim = self.sim
        transfer_many = getattr(sim, "transfer_many", None)
        ubi_payment = sim.budget_allocations["UBI"] / len(sim.population) if sim.population else 0.0
        ubi_requests = [(p.account, ubi_payment) for p in sim.population]
        if transfer_many is None:
            ubi_paid = [sim.transfer(GOV, account, amount, "UBI") for account, amount in ubi_requests]
        else:
            ubi_paid = transfer_many(GOV, ubi_requests, "UBI")
        for p, paid in zip(sim.population, ubi_paid):
            p.ubi_received = paid
            p.income_received += p.ubi_received
            sim.spent["UBI"] += p.ubi_received
        retirees = [p for p in sim.population if p.age >= sim.config.retirement_age]
        sim.flows["Pension eligible"] = len(retirees)
        sim.flows["UBI per person"] = sim.spent["UBI"] / len(sim.population) if sim.population else 0.0
        target = sim.config.pension_per_person * sim.config.initial_money_per_person * (sim.price if sim.config.index_pensions else 1)
        pensions = min(sim.budget_allocations["Pensions"], len(retirees) * target)
        for p in sim.population:
            p.pension_received = 0
        pension_payment = pensions / len(retirees) if retirees else 0.0
        pension_requests = [(p.account, pension_payment) for p in retirees]
        if transfer_many is None:
            pension_paid = [sim.transfer(GOV, account, amount, "Pension")
                            for account, amount in pension_requests]
        else:
            pension_paid = transfer_many(GOV, pension_requests, "Pension")
        for p, paid in zip(retirees, pension_paid):
            p.pension_received = paid
            p.income_received += p.pension_received
        sim.spent["Pensions"] = pensions
        sim.flows["Pension shortfall"] = max(0, len(retirees) * target - pensions)
        sim.spent["Healthcare"] = sim.transfer(GOV, HEALTH, sim.budget_allocations["Healthcare"], "Public healthcare")
        sim.spent["Education"] = sim.transfer(GOV, EDUCATION, sim.budget_allocations["Education"], "Public education")

    def invest_public(self) -> None:
        """Purchase real capital from the public envelope, retaining unused cash."""
        sim = self.sim
        desired = sim.budget_allocations["Public investment"]
        units, paid = sim.buy_capital(GOV, desired)
        sim.public_assets += units * sim.config.base_eff
        sim.flows["Public capital added"] += units * sim.config.base_eff
        sim.spent["Public investment"] = paid
        sim.nominal_demand += desired
