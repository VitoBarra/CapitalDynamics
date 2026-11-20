"""Deposit bookkeeping without lending, fiscal policy, or simulation state.

Transfers conserve deposits. Credits create deposits; debits destroy them.
The caller owns the matching reserve, debt, equity, and flow accounting.
Multi-operation transactions must be serialized by the caller.
"""

from collections import deque
from collections.abc import Mapping
from typing import Any

from capital_dynamics.validation import validate_amount, validate_count

EPS = 1e-9


class DepositLedger:
    """Own deposit balances and a bounded journal, independently of the model.

    ``accounts`` remains a live mapping for account creation/removal and existing
    model integrations. Use the payment methods for monetary flows.
    """

    def __init__(self, accounts: Mapping[str, float], *, journal_limit: int | None = 10000):
        if journal_limit is not None:
            validate_count(journal_limit, "journal_limit")
        for balance in accounts.values():
            validate_amount(balance, "Ledger amounts")
        self.accounts = dict(accounts)
        self.transactions: deque[dict[str, Any]] = deque(maxlen=journal_limit)

    @property
    def broad_money(self) -> float:
        return sum(self.accounts.values())

    def record(self, payer: str, payee: str, amount: float, purpose: str, *, step: int) -> None:
        """Journal a monetary or non-cash event without changing balances."""
        validate_amount(amount, "Ledger amounts", tolerance=EPS)
        if amount > EPS:
            self.transactions.append({
                "Step": step, "From": payer, "To": payee,
                "Amount": float(amount), "Purpose": purpose,
            })

    def transfer(self, payer: str, payee: str, amount: float, purpose: str, *, step: int) -> float:
        """Move available deposits, checking both accounts before any mutation."""
        validate_amount(amount, "Ledger amounts", tolerance=EPS)
        balance = self.accounts[payer]
        destination = self.accounts[payee]
        paid = min(max(amount, 0), balance)
        if payer != payee:
            updated = destination + paid
            validate_amount(updated, "Ledger amounts")
            self.accounts[payer] -= paid
            self.accounts[payee] = updated
        self.record(payer, payee, paid, purpose, step=step)
        return paid

    def credit(self, account: str, amount: float, source: str, purpose: str, *, step: int) -> float:
        """Create deposits; the caller must book the matching liability/equity."""
        validate_amount(amount, "Ledger amounts")
        updated = self.accounts[account] + amount
        validate_amount(updated, "Ledger amounts")
        self.accounts[account] = updated
        self.record(source, account, amount, purpose, step=step)
        return amount

    def debit(self, account: str, amount: float, destination: str, purpose: str, *, step: int) -> float:
        """Destroy up to the available deposits, without crediting another account."""
        validate_amount(amount, "Ledger amounts")
        paid = min(self.accounts[account], amount)
        self.accounts[account] -= paid
        self.record(account, destination, paid, purpose, step=step)
        return paid
