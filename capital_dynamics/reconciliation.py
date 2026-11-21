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
    flows: Mapping[str, float],
    spending: Mapping[str, float],
) -> dict[str, float]:
    """Return diagnostics without modifying stocks, flows, or spending.

    Required flow categories must be present: a missing category is a schema
    error, not an implicit zero. Observations are trusted model values.
    """
    profit = (flows["Loan interest paid"] + flows["Bank bond interest received"]
              + flows["Business loan interest paid"]
              - flows["Loan principal losses"] - flows["Bank bond principal losses"]
              - flows["Business principal losses"])
    created = (flows["Money issued"] + flows["Loans originated"] + flows["Bank bond credit"]
               + flows["Bank distributions"] + flows["Business loans originated"])
    destroyed = (flows["Loan principal repaid"] + flows["Loan interest paid"] + flows["Bank bond repayments"]
                 + flows["Business principal repaid"] + flows["Business loan interest paid"])
    government_spending = sum(spending.values()) + flows["Debt service spent"]
    return {
        "Bank realized profit": profit,
        "Bank bond valuation change": (
            opening.bank_bond_valuation_reserve - closing.bank_bond_valuation_reserve),
        "Money balance error": closing.broad_money - opening.broad_money - created + destroyed,
        "Base money balance error": closing.reserves - opening.reserves - flows["Money issued"],
        "Total government spending": government_spending,
        "Government balance error": closing.treasury - (
            opening.treasury + flows["Tax revenue"] + flows["Borrowing proceeds"]
            + flows["Money issued"] + flows["Estate revenue"] - government_spending),
        "Government debt balance error": closing.government_debt - (
            opening.government_debt + flows["Borrowing proceeds"] + flows["Bond interest accrued"]
            - flows["Debt service spent"] - flows["Estate debt cancellation"]
            - flows["Sovereign debt written off"]),
    }
