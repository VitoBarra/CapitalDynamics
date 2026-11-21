"""Pure goods-basket allocation, independent of payments and firm workflows."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from types import MappingProxyType


EPS = 1e-9


@dataclass(frozen=True)
class SellerStock:
    firm_id: int
    price: float
    inventory: float


@dataclass(frozen=True)
class GoodsAllocation:
    """Detached, read-only desired units and actual spending by seller."""

    demand: Mapping[int, float]
    spending: Mapping[int, float]
    units: float
    paid: float


def allocate_goods(
    sellers: Sequence[SellerStock], budget: float, price_competition: float,
) -> GoodsAllocation:
    """Reallocate a shared basket as sellers stock out, retaining unmet demand.

    Inputs are trusted model observations: distinct seller IDs, positive prices,
    non-negative stocks, and an already validated positive aggregate cash budget.
    Seller order is retained to preserve floating-point evaluation order.
    No deposits, inventories, resident observations, or random streams change.
    """
    logs = {f.firm_id: -price_competition * math.log(max(f.price, 1e-6)) for f in sellers}
    largest = max(logs.values(), default=0.0)
    weights = {key: math.exp(max(-700, value - largest)) for key, value in logs.items()}
    total_weight = sum(weights.values())
    demand = {f.firm_id: budget * weights[f.firm_id] / total_weight / f.price for f in sellers}
    remaining = budget
    spending = {f.firm_id: 0.0 for f in sellers}
    stocked = [f for f in sellers if f.inventory > EPS]
    while stocked and remaining > EPS:
        total_weight = sum(weights[f.firm_id] for f in stocked)
        allocated = 0.0
        for f in stocked:
            amount = min(remaining * weights[f.firm_id] / total_weight,
                         f.inventory * f.price - spending[f.firm_id])
            spending[f.firm_id] += max(0, amount)
            allocated += max(0, amount)
        remaining = max(0, remaining - allocated)
        stocked = [f for f in stocked if f.inventory * f.price - spending[f.firm_id] > EPS]
        if allocated <= EPS:
            break
    units = sum(spending[f.firm_id] / f.price for f in sellers)
    return GoodsAllocation(MappingProxyType(demand), MappingProxyType(spending),
                           units, sum(spending.values()))
