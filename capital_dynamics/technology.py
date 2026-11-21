"""Technology frontier growth and innovation, independent of annual orchestration."""

from collections import deque
from collections.abc import MutableMapping
import random
from typing import Protocol

from capital_dynamics.config import MonetaryConfig


class InnovationMarket(Protocol):
    """Only the goods-market operation frontier advancement needs."""

    def innovate(self) -> None: ...


class TechnologyContext(Protocol):
    """Live technology state supplied by a host, not a concrete coordinator.

    Settings and collaborators are read-only references, not cached copies.
    Only frontier state, flow entries, and the event journal are mutated here.
    Hosts retain responsibility for serialization and annual failure handling.
    """

    technology_index: float
    technology_breakthroughs: int

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def technology_rng(self) -> random.Random: ...

    @property
    def technology_events(self) -> deque[dict[str, str | int | float]]: ...

    @property
    def step_count(self) -> int: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def market(self) -> InnovationMarket: ...


class TechnologySystem:
    def __init__(self, sim: TechnologyContext):
        self.sim: TechnologyContext = sim

    @property
    def effective_productivity(self) -> float:
        """Frontier productivity; firm adoption is managed by the goods market."""
        return self.sim.config.productivity * self.sim.technology_index

    def advance(self) -> None:
        """Compound trend/frontier discoveries before firm research and adoption."""
        sim = self.sim
        opening_index = sim.technology_index
        gain = 0.0
        if (sim.config.technology_breakthrough_probability > 0
                and sim.technology_rng.random() < sim.config.technology_breakthrough_probability):
            gain = sim.technology_rng.uniform(sim.config.technology_gain_min, sim.config.technology_gain_max)
            sim.technology_breakthroughs += 1
            sim.technology_events.append({"Year": sim.step_count + 1, "Source": "Frontier",
                                         "Technology productivity gain": gain})
            sim.flows["Technology breakthrough event"] = 1
        factor = (1 + sim.config.productivity_growth) * (1 + gain)
        sim.technology_index *= factor
        sim.flows["Technology productivity gain"] = gain
        sim.flows["Productivity growth realized"] = factor - 1
        sim.market.innovate()
        sim.flows["Productivity growth realized"] = sim.technology_index / opening_index - 1
        if sim.flows["Research breakthroughs"]:
            sim.flows["Technology breakthrough event"] = 1
