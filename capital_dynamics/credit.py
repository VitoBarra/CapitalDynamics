"""Pure household underwriting policy, independent of accounts and simulation.

The coordinator supplies observed borrower facts. Quotes do not create money,
change contracts, or enforce bank-wide capital/liquidity limits.
"""

from dataclasses import dataclass

from capital_dynamics.config import MonetaryConfig


@dataclass(frozen=True)
class BorrowerState:
    """Read-only inputs collected from a single borrower and their contracts."""

    age: int
    fulltime_student: bool
    repayment_income: float
    debt: float
    borrowing_room: float
    scheduled_service: float
    default_count: int
    last_default_year: int | None
    troubled: bool


def risk_score(borrower: BorrowerState, config: MonetaryConfig) -> float:
    """Transparent bounded heuristic, not a fitted probability of default."""
    capacity = borrower.repayment_income * (1 - config.income_stress_fraction) * config.debt_service_limit
    return _risk_score_with_capacity(borrower, config, capacity)


def _risk_score_with_capacity(
    borrower: BorrowerState, config: MonetaryConfig, capacity: float,
) -> float:
    collateral_limit = borrower.borrowing_room + borrower.debt
    leverage = borrower.debt / collateral_limit if collateral_limit else 0.0
    commitments = borrower.scheduled_service
    burden = min(1, commitments / capacity) if capacity else float(commitments > 0)
    history = min(1, borrower.default_count / 3)
    return min(1.0, .5 * leverage + .3 * burden + .2 * history)


def loan_quote(
    borrower: BorrowerState, config: MonetaryConfig, *, year: int,
) -> tuple[float, float, float]:
    """Return borrower room, contractual rate, and score for an issuance year.

    Rejected borrowers still receive a risk/rate quote. Eligibility and default
    cooldown affect available credit, not the pricing of existing contracts.
    Inputs are trusted model observations, not public monetary requests.
    """
    capacity = borrower.repayment_income * (1 - config.income_stress_fraction) * config.debt_service_limit
    score = _risk_score_with_capacity(borrower, config, capacity)
    rate = config.policy_rate + config.loan_spread + config.borrower_risk_spread * score
    excluded = (borrower.last_default_year is not None
                and year - borrower.last_default_year <= config.default_cooldown)
    eligible = (config.lending_enabled and 18 <= borrower.age < config.retirement_age
                and not borrower.fulltime_student)
    affordable_capacity = max(0, capacity - borrower.scheduled_service)
    affordable = affordable_capacity / (1 / config.loan_term + rate + config.loan_rate_stress)
    room = min(borrower.borrowing_room, affordable) if eligible and not borrower.troubled and not excluded else 0.0
    return room, rate, score
