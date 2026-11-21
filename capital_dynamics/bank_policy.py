"""Pure prudential limits, independent of contracts, accounts, and orchestration.

Inputs are trusted observations from a validated economy. A zero ratio or money
cap disables that constraint; non-positive equity always blocks new lending.
"""

from dataclasses import dataclass
import math


EPS = 1e-9


@dataclass(frozen=True)
class BankPosition:
    """Only the balance-sheet facts needed for lending and distributions."""

    prudential_equity: float
    risk_assets: float
    reserves: float
    broad_money: float


@dataclass(frozen=True)
class BankLimits:
    """Policy values, without an entire scenario or mutable simulation."""

    capital_ratio: float
    reserve_ratio: float
    broad_money_cap: float


def money_headroom(supply: float, cap: float) -> float:
    """Remaining issuance capacity; zero means the ceiling is disabled."""
    return max(0, cap - supply) if cap else math.inf


def liquidity_headroom(position: BankPosition, limits: BankLimits) -> float:
    """Additional deposits allowed by the reserve requirement."""
    return (position.reserves / limits.reserve_ratio - position.broad_money
            if limits.reserve_ratio else math.inf)


def lending_room(position: BankPosition, limits: BankLimits) -> float:
    """Maximum additional 100%-risk-weighted deposit-creating credit."""
    if position.prudential_equity <= EPS:
        return 0.0
    capital = (position.prudential_equity / limits.capital_ratio - position.risk_assets
               if limits.capital_ratio else math.inf)
    return max(0, min(capital, liquidity_headroom(position, limits),
                      money_headroom(position.broad_money, limits.broad_money_cap)))


def dividend_room(
    position: BankPosition, limits: BankLimits, *, retained_capital: float, fraction: float,
) -> float:
    """Distributable excess equity while preserving post-payment constraints."""
    desired = max(0, position.prudential_equity - retained_capital) * fraction
    capital = max(0, position.prudential_equity - position.risk_assets * limits.capital_ratio)
    return min(desired, capital, max(0, liquidity_headroom(position, limits)),
               money_headroom(position.broad_money, limits.broad_money_cap))
