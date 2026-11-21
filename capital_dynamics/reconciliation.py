"""Read-only annual financial reconciliation, separate from year scheduling."""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class FinancialBalances:
    """Observed stocks at one boundary of an annual accounting interval."""

    broad_money: float
    reserves: float
    treasury: float
    government_debt: float
    bank_bond_valuation_reserve: float


def reconcile_financial_flows(
    opening: FinancialBalances,
    closing: FinancialBalances,
    flows: Mapping[str, float | None],
    spending: Mapping[str, float],
) -> dict[str, float]:
    """Return diagnostics without modifying stocks, flows, or spending.

    Required flow categories must be present and observed: missing/None financial
    entries are schema errors, not implicit zeros. Unrelated missing ratios are
    allowed. Other observations are trusted model values.
    """
    def amount(name: str) -> float:
        value = flows[name]
        if value is None:
            raise ValueError(f"Financial flow {name!r} must have an observed amount.")
        return value

    profit = (amount("Loan interest paid") + amount("Bank bond interest received")
              + amount("Business loan interest paid")
              - amount("Loan principal losses") - amount("Bank bond principal losses")
              - amount("Business principal losses"))
    created = (amount("Money issued") + amount("Loans originated") + amount("Bank bond credit")
               + amount("Bank distributions") + amount("Business loans originated"))
    destroyed = (amount("Loan principal repaid") + amount("Loan interest paid") + amount("Bank bond repayments")
                 + amount("Business principal repaid") + amount("Business loan interest paid"))
    government_spending = sum(spending.values()) + amount("Debt service spent")
    return {
        "Bank realized profit": profit,
        "Bank bond valuation change": (
            opening.bank_bond_valuation_reserve - closing.bank_bond_valuation_reserve),
        "Money balance error": closing.broad_money - opening.broad_money - created + destroyed,
        "Base money balance error": closing.reserves - opening.reserves - amount("Money issued"),
        "Total government spending": government_spending,
        "Government balance error": closing.treasury - (
            opening.treasury + amount("Tax revenue") + amount("Borrowing proceeds")
            + amount("Money issued") + amount("Estate revenue") - government_spending),
        "Government debt balance error": closing.government_debt - (
            opening.government_debt + amount("Borrowing proceeds") + amount("Bond interest accrued")
            - amount("Debt service spent") - amount("Estate debt cancellation")
            - amount("Sovereign debt written off")),
    }
