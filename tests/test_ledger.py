"""Bookkeeping contracts without constructing an economy or dashboard."""

import random
import unittest

from capital_dynamics.ledger import EPS, DepositLedger


class DepositLedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = DepositLedger({"Alice": 10.0, "Bob": 2.0})

    def test_constructor_copies_opening_balances(self):
        balances = {"Alice": 10.0}
        ledger = DepositLedger(balances)
        balances["Alice"] = 0
        self.assertEqual(ledger.accounts["Alice"], 10)

    def test_transfer_conserves_deposits_and_records_actual_payment(self):
        total = self.ledger.broad_money
        paid = self.ledger.transfer("Alice", "Bob", 3.5, "Purchase", step=4)
        self.assertEqual(paid, 3.5)
        self.assertEqual(self.ledger.accounts, {"Alice": 6.5, "Bob": 5.5})
        self.assertEqual(self.ledger.broad_money, total)
        self.assertEqual(list(self.ledger.transactions), [{
            "Step": 4, "From": "Alice", "To": "Bob", "Amount": 3.5, "Purpose": "Purchase",
        }])

    def test_transfer_caps_at_available_balance(self):
        self.assertEqual(self.ledger.transfer("Alice", "Bob", 100, "Purchase", step=1), 10)
        self.assertEqual(self.ledger.accounts, {"Alice": 0, "Bob": 12})
        self.assertEqual(self.ledger.transactions[-1]["Amount"], 10)

    def test_self_transfer_preserves_balance(self):
        self.assertEqual(self.ledger.transfer("Alice", "Alice", 100, "Self", step=1), 10)
        self.assertEqual(self.ledger.accounts, {"Alice": 10, "Bob": 2})
        self.assertEqual(self.ledger.transactions[-1]["Amount"], 10)

    def test_unknown_accounts_do_not_partially_debit_the_payer(self):
        for payer, payee in (("Alice", "Missing"), ("Missing", "Bob")):
            with self.subTest(payer=payer, payee=payee):
                with self.assertRaises(KeyError):
                    self.ledger.transfer(payer, payee, 1, "Purchase", step=1)
                self.assertEqual(self.ledger.accounts, {"Alice": 10, "Bob": 2})
                self.assertFalse(self.ledger.transactions)

    def test_credit_creates_deposits_without_requiring_a_source_account(self):
        total = self.ledger.broad_money
        self.assertEqual(self.ledger.credit("Alice", 4, "Bank", "Loan", step=1), 4)
        self.assertEqual(self.ledger.broad_money, total + 4)
        self.assertNotIn("Bank", self.ledger.accounts)
        self.assertEqual(self.ledger.transactions[-1]["From"], "Bank")

    def test_debit_destroys_only_available_deposits(self):
        self.assertEqual(self.ledger.debit("Alice", 100, "Bank", "Repayment", step=1), 10)
        self.assertEqual(self.ledger.broad_money, 2)
        self.assertNotIn("Bank", self.ledger.accounts)
        self.assertEqual(self.ledger.transactions[-1]["To"], "Bank")

    def test_invalid_amounts_cannot_mutate_balances_or_journal(self):
        for amount in (-1, float("nan"), float("inf"), -float("inf"),
                       None, "1", True, [], {}, 10 ** 1000):
            for operation in ("transfer", "credit", "debit", "record"):
                with self.subTest(amount=amount, operation=operation):
                    with self.assertRaises(ValueError):
                        if operation in ("transfer", "record"):
                            getattr(self.ledger, operation)("Alice", "Bob", amount, "Test", step=1)
                        else:
                            getattr(self.ledger, operation)("Alice", amount, "Bank", "Test", step=1)
                    self.assertEqual(self.ledger.accounts, {"Alice": 10, "Bob": 2})
                    self.assertFalse(self.ledger.transactions)

    def test_invalid_opening_balances_are_rejected(self):
        for amount in (-1, float("nan"), float("inf"), True, None, 10 ** 1000):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    DepositLedger({"Alice": amount})

    def test_unknown_credit_and_debit_accounts_do_not_create_money(self):
        for operation in ("credit", "debit"):
            with self.subTest(operation=operation):
                with self.assertRaises(KeyError):
                    getattr(self.ledger, operation)("Missing", 1, "Bank", "Test", step=1)
                self.assertEqual(self.ledger.broad_money, 12)
                self.assertFalse(self.ledger.transactions)

    def test_zero_operations_do_not_fill_journal(self):
        self.ledger.transfer("Alice", "Bob", 0, "Zero", step=1)
        self.ledger.credit("Alice", 0, "Bank", "Zero", step=1)
        self.ledger.debit("Alice", 0, "Bank", "Zero", step=1)
        self.assertFalse(self.ledger.transactions)
        self.assertEqual(self.ledger.broad_money, 12)

    def test_transfer_tolerates_tiny_negative_rounding_residual(self):
        self.assertEqual(self.ledger.transfer("Alice", "Bob", -EPS / 2, "Rounding", step=1), 0)
        self.assertFalse(self.ledger.transactions)
        self.assertEqual(self.ledger.broad_money, 12)

    def test_non_cash_record_does_not_move_deposits(self):
        self.ledger.record("Alice", "Bank", 3, "Write-off (non-cash)", step=2)
        self.assertEqual(self.ledger.broad_money, 12)
        self.assertEqual(self.ledger.transactions[-1]["Purpose"], "Write-off (non-cash)")

    def test_journal_retains_only_latest_events(self):
        ledger = DepositLedger({"Alice": 10}, journal_limit=2)
        for year in range(4):
            ledger.record("Bank", "Alice", 1, "Event", step=year)
        self.assertEqual([event["Step"] for event in ledger.transactions], [2, 3])

    def test_disabled_journal_does_not_disable_payments(self):
        ledger = DepositLedger({"Alice": 10, "Bob": 0}, journal_limit=0)
        ledger.transfer("Alice", "Bob", 1, "Purchase", step=1)
        self.assertEqual(ledger.accounts, {"Alice": 9, "Bob": 1})
        self.assertFalse(ledger.transactions)

    def test_overflow_does_not_partially_change_balances(self):
        for operation in ("transfer", "credit"):
            ledger = DepositLedger({"Alice": 1e308, "Bob": 1e308})
            with self.subTest(operation=operation):
                with self.assertRaises(ValueError):
                    if operation == "transfer":
                        ledger.transfer("Alice", "Bob", 1e308, "Overflow", step=1)
                    else:
                        ledger.credit("Bob", 1e308, "Bank", "Overflow", step=1)
                self.assertEqual(ledger.accounts, {"Alice": 1e308, "Bob": 1e308})
                self.assertFalse(ledger.transactions)

    def test_random_transfers_preserve_money_and_nonnegative_balances(self):
        rng = random.Random(42)
        ledger = DepositLedger({f"Account {i}": 10.0 for i in range(8)})
        names = list(ledger.accounts)
        for step in range(500):
            payer, payee = rng.sample(names, 2)
            ledger.transfer(payer, payee, rng.uniform(0, 100), "Purchase", step=step)
            self.assertAlmostEqual(ledger.broad_money, 80, places=10)
            self.assertTrue(all(value >= 0 for value in ledger.accounts.values()))
