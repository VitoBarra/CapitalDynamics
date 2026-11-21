"""Deposit bookkeeping without lending, fiscal policy, or simulation state.

Transfers conserve deposits. Credits create deposits; debits destroy them.
The caller owns the matching reserve, debt, equity, and flow accounting.
Multi-operation transactions must be serialized by the caller.
"""

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
import math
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
        self._append_record(payer, payee, amount, purpose, step=step)

    def _append_record(self, payer: str, payee: str, amount: float, purpose: str, *, step: int) -> None:
        """Append an amount already validated by the enclosing ledger operation."""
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
        if paid == amount and amount >= 0:
            # The requested amount has already passed strict validation.
            self._append_record(payer, payee, paid, purpose, step=step)
        else:
            validate_amount(paid, "Ledger amounts", tolerance=EPS)
            self._append_record(payer, payee, paid, purpose, step=step)
        return paid

    def transfer_proportional(
        self, offers: Mapping[str, float], payee: str, amount: float, budget: float,
        purpose: str, *, step: int,
    ) -> float:
        """Settle a validated pro-rata basket without per-payment wrapper overhead."""
        validate_amount(amount, "Ledger amounts")
        validate_amount(budget, "Ledger amounts")
        if budget <= 0:
            return 0.0
        accounts = self.accounts
        transactions = self.transactions
        destination = accounts[payee]
        total_paid = 0.0
        for payer, offer in offers.items():
            payment = amount * offer / budget
            try:
                valid_payment = math.isfinite(payment) and payment >= 0
            except OverflowError:
                valid_payment = False
            if not valid_payment:
                raise ValueError("Ledger amounts must be finite and non-negative.")
            # Offers and the aggregate allocation were validated by the market;
            # their ratio is bounded by one and cannot create a negative payment.
            balance = accounts[payer]
            paid = payment if payment <= balance else balance
            if payment > balance:
                validate_amount(paid, "Ledger amounts", tolerance=EPS)
            if payer != payee:
                updated = destination + paid
                try:
                    valid_destination = math.isfinite(updated) and updated >= 0
                except OverflowError:
                    valid_destination = False
                if not valid_destination:
                    raise ValueError("Ledger amounts must be finite and non-negative.")
                accounts[payer] = balance - paid
                destination = updated
                accounts[payee] = destination
            if paid > EPS:
                transactions.append({
                    "Step": step, "From": payer, "To": payee,
                    "Amount": float(paid), "Purpose": purpose,
                })
            total_paid += paid
        return total_paid

    def transfer_many(
        self, payer: str, payments: Iterable[tuple[str, float]], purpose: str, *, step: int,
    ) -> list[float]:
        """Settle sequential payments from one source with one ledger call."""
        accounts = self.accounts
        transactions = self.transactions
        source_balance = accounts[payer]
        paid_amounts = []
        for payee, amount in payments:
            if isinstance(amount, (int, float)):
                try:
                    valid_amount = not isinstance(amount, bool) and math.isfinite(amount) and amount >= 0
                except OverflowError:
                    valid_amount = False
                if not valid_amount:
                    raise ValueError("Ledger amounts must be finite and non-negative.")
            else:
                validate_amount(amount, "Ledger amounts")
            destination = accounts[payee]
            paid = min(max(amount, 0), source_balance)
            if payer != payee:
                updated = destination + paid
                try:
                    valid_destination = math.isfinite(updated) and updated >= 0
                except OverflowError:
                    valid_destination = False
                if not valid_destination:
                    raise ValueError("Ledger amounts must be finite and non-negative.")
                source_balance -= paid
                accounts[payer] = source_balance
                accounts[payee] = updated
            if paid > EPS:
                transactions.append({
                    "Step": step, "From": payer, "To": payee,
                    "Amount": float(paid), "Purpose": purpose,
                })
            paid_amounts.append(paid)
        return paid_amounts

    def transfer_many_to(
        self, payments: Sequence[tuple[str, float]], payee: str, purpose: str, *, step: int,
    ) -> list[float]:
        """Settle payments from distinct sources into one destination."""
        accounts = self.accounts
        transactions = self.transactions
        destination = accounts[payee]
        paid_amounts = []
        for payer, amount in payments:
            validate_amount(amount, "Ledger amounts")
            balance = accounts[payer]
            paid = min(max(amount, 0), balance)
            if payer != payee:
                updated = destination + paid
                validate_amount(updated, "Ledger amounts")
                accounts[payer] = balance - paid
                destination = updated
                accounts[payee] = destination
            validate_amount(paid, "Ledger amounts", tolerance=EPS)
            if paid > EPS:
                transactions.append({
                    "Step": step, "From": payer, "To": payee,
                    "Amount": float(paid), "Purpose": purpose,
                })
            paid_amounts.append(paid)
        return paid_amounts

    def credit(self, account: str, amount: float, source: str, purpose: str, *, step: int) -> float:
        """Create deposits; the caller must book the matching liability/equity."""
        validate_amount(amount, "Ledger amounts")
        updated = self.accounts[account] + amount
        validate_amount(updated, "Ledger amounts")
        self.accounts[account] = updated
        self._append_record(source, account, amount, purpose, step=step)
        return amount

    def debit(self, account: str, amount: float, destination: str, purpose: str, *, step: int) -> float:
        """Destroy up to the available deposits, without crediting another account."""
        validate_amount(amount, "Ledger amounts")
        paid = min(self.accounts[account], amount)
        self.accounts[account] -= paid
        if paid == amount and amount >= 0:
            self._append_record(account, destination, paid, purpose, step=step)
        else:
            validate_amount(paid, "Ledger amounts", tolerance=EPS)
            self._append_record(account, destination, paid, purpose, step=step)
        return paid
