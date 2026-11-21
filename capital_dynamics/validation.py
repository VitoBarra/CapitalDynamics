"""Shared validation for public simulation and accounting inputs."""

import math
from numbers import Real


def validate_amount(amount: float, name: str = "Amount", *, tolerance: float = 0.0) -> None:
    """Reject non-numeric, non-finite, or negative amounts consistently."""
    # The simulation's hot accounting paths overwhelmingly pass built-in
    # floats. Avoid numbers.Real's ABC machinery for those values, while
    # retaining the broader Real contract for public callers (e.g. NumPy
    # scalar values).
    if isinstance(amount, (int, float)):
        if isinstance(amount, bool):
            raise ValueError(f"{name} must be finite and non-negative.")
        try:
            valid = math.isfinite(amount) and amount >= -tolerance
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"{name} must be finite and non-negative.")
        return
    if isinstance(amount, bool) or not isinstance(amount, Real):
        raise ValueError(f"{name} must be finite and non-negative.")
    try:
        valid = math.isfinite(amount) and amount >= -tolerance
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{name} must be finite and non-negative.")


def validate_count(value: int, name: str, *, maximum: int | None = None) -> None:
    """Validate a non-negative integer count without accepting booleans."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative whole number.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be no greater than {maximum}.")
