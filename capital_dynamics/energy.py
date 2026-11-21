"""A domestic primary-energy flow, paid for by goods firms.

Supply is an exogenous annual resource flow, not duplicated productive capital.
Energy is neither stored nor part of goods inventories. Provider receipts stay
in deposits or are recycled as household resource income; none is new money.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Mapping, MutableMapping, Sequence
import random
from typing import TYPE_CHECKING, Protocol

from capital_dynamics.accounts import ENERGY
from capital_dynamics.validation import validate_amount

if TYPE_CHECKING:
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.residents import Resident


class EnergyBuyer(Protocol):
    """Firm identity and energy observations, without production behavior."""

    energy_used: float
    energy_cost: float

    @property
    def firm_id(self) -> int: ...

    @property
    def account(self) -> str: ...


class EnergyContext(Protocol):
    """Energy funding and aggregate observations, without a goods-market API.

    Transfers conserve deposits and cap payment at the payer's available cash.
    Settings and observations remain live; the host serializes workflows.
    """

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def seed(self) -> int: ...

    @property
    def step_count(self) -> int: ...

    @property
    def output(self) -> float: ...

    @property
    def accounts(self) -> Mapping[str, float]: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...


EPS = 1e-9


class EnergySystem:
    def __init__(self, sim: EnergyContext):
        self.sim: EnergyContext = sim
        self.rng = random.Random(sim.seed + 5)
        self.events = deque(maxlen=1000)
        self.supply_index = 1.0
        self.price = sim.config.energy_base_price
        self.available = 0.0
        self.used = 0.0
        self.quotas = {}
        self.shock_remaining = 0
        self.shock_pending = False

    def allocate(self, plans: Mapping[int, float]) -> None:
        """Reserve supply pro rata before recruiting; unused quotas are curtailed."""
        sim, cfg = self.sim, self.sim.config
        for value in plans.values():
            validate_amount(value, "Energy production plans")
        # Check aggregates before consuming a shock or advancing the random stream.
        planned_output = sum(plans.values())
        validate_amount(planned_output, "Total energy production plans")
        demand = planned_output * cfg.energy_intensity
        validate_amount(demand, "Total energy demand")
        supply_index = self.supply_index * (1 + cfg.energy_supply_growth)
        validate_amount(supply_index, "Energy supply index")
        supply = cfg.energy_supply * supply_index
        validate_amount(supply, "Energy supply")
        # Quote the entire allocation before committing sector state. A rejected
        # scarcity quote must not consume a queued shock or a random draw.
        random_state = self.rng.getstate()
        try:
            source = None
            if self.shock_pending:
                source = "Queued scenario shock"
            elif self.shock_remaining == 0 and self.rng.random() < cfg.energy_shock_probability:
                source = "Random supply shock"
            remaining = max(self.shock_remaining, cfg.energy_shock_duration) if source else self.shock_remaining
            active = remaining > 0
            available = supply * (1 - cfg.energy_shock_severity if active else 1)
            # A bounded scarcity rule, not an estimated wholesale market model.
            pressure = min(5, max(0, demand / available - .8)) if available > EPS else (5 if demand > EPS else 0)
            price = cfg.energy_base_price * (1 + cfg.energy_scarcity_response * pressure)
            validate_amount(price, "Energy price")
            scale = min(1, available / demand) if demand > EPS else 1.0
            quotas = {key: units * cfg.energy_intensity * scale for key, units in plans.items()}
            for quota in quotas.values():
                validate_amount(quota, "Energy quotas")
        except (ValueError, OverflowError) as error:
            self.rng.setstate(random_state)
            if isinstance(error, OverflowError):
                raise ValueError("Energy allocation values must remain finite.") from error
            raise

        self.supply_index = supply_index
        self.shock_remaining = remaining - int(active)
        self.shock_pending = False
        self.available = available
        self.price = price
        self.quotas = quotas
        self.used = 0.0
        if source:
            self.events.append({"Year": sim.step_count + 1, "Source": source,
                                "Supply loss fraction": cfg.energy_shock_severity,
                                "Duration": cfg.energy_shock_duration})
        sim.flows["Energy available"] = self.available
        sim.flows["Energy demand"] = demand
        sim.flows["Energy rationing"] = max(0, demand - self.available)
        sim.flows["Energy coverage"] = min(1, self.available / demand) if demand > EPS else None
        sim.flows["Energy shock active"] = active
        sim.flows["Energy-limited planned output"] = planned_output * (1 - scale) if cfg.energy_intensity > 0 else 0.0

    def output_limit(self, firm: EnergyBuyer, planned: float) -> float:
        intensity = self.sim.config.energy_intensity
        return min(planned, self.quotas.get(firm.firm_id, 0) / intensity) if intensity > 0 else planned

    def purchase(self, firm: EnergyBuyer, units: float) -> float:
        sim = self.sim
        validate_amount(units, "Energy purchases")
        request = min(max(0, units), self.quotas.get(firm.firm_id, 0),
                      max(0, self.available - self.used))
        paid = sim.transfer(firm.account, ENERGY, request * self.price, "Production energy")
        delivered = paid / self.price
        self.quotas[firm.firm_id] = max(0, self.quotas.get(firm.firm_id, 0) - delivered)
        self.used += delivered
        firm.energy_used += delivered
        firm.energy_cost += paid
        sim.flows["Energy spending"] += paid
        return delivered

    def close_year(self) -> None:
        sim = self.sim
        sim.flows["Energy used"] = self.used
        sim.flows["Energy unused"] = max(0, self.available - self.used)
        sim.flows["Energy utilization"] = self.used / self.available if self.available > EPS else None
        sim.flows["Energy balance error"] = self.available - self.used - sim.flows["Energy unused"]
        sim.flows["Energy input balance error"] = self.used - sim.output * sim.config.energy_intensity
        # Payments occur after goods purchases, helping next year's demand.
        pool = sim.accounts[ENERGY] * sim.config.energy_income_fraction
        if sim.population:
            requests = [(person.account, pool / len(sim.population)) for person in sim.population]
            transfer_many = getattr(sim, "transfer_many", None)
            if transfer_many is None:
                paid_amounts = [sim.transfer(ENERGY, account, amount, "Energy income")
                                for account, amount in requests]
            else:
                paid_amounts = transfer_many(ENERGY, requests, "Energy income")
            for person, paid in zip(sim.population, paid_amounts):
                person.income_received += paid
        sim.flows["Energy income"] = pool if sim.population else 0.0
