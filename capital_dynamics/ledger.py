"""Deposit bookkeeping without lending, fiscal policy, or simulation state.

Transfers conserve deposits. Credits create deposits; debits destroy them.
The caller owns the matching reserve, debt, equity, and flow accounting.
Multi-operation transactions must be serialized by the caller.
"""

from collections import deque
from collections.abc import Mapping
import math
from numbers import Real
from typing import Any


EPS = 1e-9


class DepositLedger:
    """Own deposit balances and a bounded journal, independently of the model.

    ``accounts`` remains a live mapping for account creation/removal and existing
    model integrations. Use the payment methods for monetary flows.
    """

    def __init__(self, accounts: Mapping[str, float], *, journal_limit: int = 10000):
        for balance in accounts.values():
            self._validate_amount(balance)
        self.accounts = dict(accounts)
        self.transactions: deque[dict[str, Any]] = deque(maxlen=journal_limit)

    @property
    def broad_money(self) -> float:
        return sum(self.accounts.values())

    @staticmethod
    def _validate_amount(amount: float, *, tolerance: float = 0.0) -> None:
        if isinstance(amount, bool) or not isinstance(amount, Real):
            raise ValueError("Ledger amounts must be finite and non-negative.")
        try:
            valid = math.isfinite(amount) and amount >= -tolerance
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("Ledger amounts must be finite and non-negative.")

    def record(self, payer: str, payee: str, amount: float, purpose: str, *, step: int) -> None:
        """Journal a monetary or non-cash event without changing balances."""
        self._validate_amount(amount, tolerance=EPS)
        if amount > EPS:
            self.transactions.append({
                "Step": step, "From": payer, "To": payee,
                "Amount": float(amount), "Purpose": purpose,
            })

    def transfer(self, payer: str, payee: str, amount: float, purpose: str, *, step: int) -> float:
        """Move available deposits, checking both accounts before any mutation."""
        self._validate_amount(amount, tolerance=EPS)
        balance = self.accounts[payer]
        destination = self.accounts[payee]
        paid = min(max(amount, 0), balance)
        if payer != payee:
            updated = destination + paid
            self._validate_amount(updated)
            self.accounts[payer] -= paid
            self.accounts[payee] = updated
        self.record(payer, payee, paid, purpose, step=step)
        return paid

    def credit(self, account: str, amount: float, source: str, purpose: str, *, step: int) -> float:
        """Create deposits; the caller must book the matching liability/equity."""
        self._validate_amount(amount)
        updated = self.accounts[account] + amount
        self._validate_amount(updated)
        self.accounts[account] = updated
        self.record(source, account, amount, purpose, step=step)
        return amount

    def debit(self, account: str, amount: float, destination: str, purpose: str, *, step: int) -> float:
        """Destroy up to the available deposits, without crediting another account."""
        self._validate_amount(amount)
        paid = min(self.accounts[account], amount)
        self.accounts[account] -= paid
        self.record(account, destination, paid, purpose, step=step)
        return paid
