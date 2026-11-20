"""Government bond contracts and pure valuation, independent of fiscal policy."""

from dataclasses import dataclass
import math


@dataclass
class Bond:
    holder: str
    principal: float
    rate: float
    issued: int
    maturity: int
    arrears: float = 0.0
    last_coupon_year: int = 0


def bond_values(bond: Bond, *, year: int, required_yield: float) -> tuple[float, float]:
    """Value remaining principal/coupons and separately carried coupon arrears.

    The caller supplies the valuation year and market yield. At or beyond
    maturity, the model retains its one-period discount convention until debt
    is paid or written off. Inputs are trusted model observations; this function
    neither accrues coupons nor changes the contract.
    """
    years = max(1, bond.maturity - max(year, bond.issued))
    discount = math.exp(-years * math.log1p(required_yield))
    if abs(bond.rate - required_yield) < 1e-12:
        principal_value = bond.principal
    elif required_yield > 0:
        principal_value = bond.principal * (bond.rate * (1 - discount) / required_yield + discount)
    else:
        principal_value = bond.principal * (1 + bond.rate * years)
    return principal_value, bond.arrears / (1 + required_yield)
