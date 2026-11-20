"""Detached export projections, without dashboard or serialization dependencies.

Call between simulation mutations, just like other read-only reports. Scenario
settings document a run; they are not a resumable save-state checkpoint.
"""

from copy import deepcopy
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from capital_dynamics.calibration import RETRIEVED_ON

if TYPE_CHECKING:
    from capital_dynamics.monetary import MonetarySimulation


def contract_rows(sim: "MonetarySimulation") -> dict[str, list[dict[str, Any]]]:
    """Return fresh contract dictionaries, preserving their existing schema."""
    return {
        "loans": [asdict(loan) for loan in sim.loans],
        "bonds": [asdict(bond) for bond in sim.bonds],
        "business_loans": [asdict(loan) for loan in sim.firm_loans],
    }


def scenario_settings(sim: "MonetarySimulation") -> dict[str, Any]:
    """Build the documented scenario JSON payload without touching model state."""
    return deepcopy({
        "model": "capital-dynamics", "currency": "EUR",
        "calibration_status": "Illustrative, not fitted",
        "reference_snapshot": RETRIEVED_ON,
        "seed": sim.seed,
        "initial_parameters": asdict(sim.initial_config),
        "current_parameters": asdict(sim.config),
        "policy_changes": list(sim.policy_changes),
        "sovereign_events": list(sim.sovereign_events),
        "sovereign_default_pending": sim.sovereign_default_pending,
        "sovereign_reputation_penalty": sim.reputation_spread,
        **contract_rows(sim),
        "technology_events": list(sim.technology_events),
        "technology_index": sim.technology_index,
        "technology_breakthroughs": sim.technology_breakthroughs,
        "firms": sim.market.rows(),
        "firm_events": list(sim.market.events),
        "education_events": list(sim.education.events),
        "education_training_demand": sim.education.training_demand,
        "energy_events": list(sim.energy.events),
        "energy_supply_index": sim.energy.supply_index,
        "energy_shock_pending": sim.energy.shock_pending,
        "energy_shock_remaining": sim.energy.shock_remaining,
    })
