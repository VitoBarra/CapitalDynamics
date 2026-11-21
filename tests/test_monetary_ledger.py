"""Ensure simulation bookkeeping uses the independent deposit ledger."""

import unittest
from unittest.mock import patch

from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import BANK, GOV, MonetaryConfig, MonetarySimulation


class MonetaryLedgerTests(unittest.TestCase):
    def test_proportional_transfer_matches_individual_ledger_transfers(self):
        offers = {"A": 8.0, "B": 3.0, "C": 5.0}
        bulk = DepositLedger({**dict.fromkeys(offers, 20.0), "Firm": 0.0})
        reference = DepositLedger({**dict.fromkeys(offers, 20.0), "Firm": 0.0})
        paid = bulk.transfer_proportional(offers, "Firm", 7.25, sum(offers.values()),
                                          "Goods", step=4)
        reference_paid = sum(
            reference.transfer(account, "Firm", 7.25 * offer / sum(offers.values()),
                               "Goods", step=4)
            for account, offer in offers.items()
        )
        self.assertEqual(paid, reference_paid)
        self.assertEqual(bulk.accounts, reference.accounts)
        self.assertEqual(list(bulk.transactions), list(reference.transactions))

    def test_proportional_transfer_rejects_overflow_without_partial_payment(self):
        ledger = DepositLedger({"A": 1.0, "B": 1.0, "Firm": 0.0})
        before = dict(ledger.accounts)
        with self.assertRaisesRegex(ValueError, "Ledger amounts"):
            ledger.transfer_proportional(
                {"A": 1e308, "B": 1e308}, "Firm", 1e308, 1e308, "Goods", step=1,
            )
        self.assertEqual(ledger.accounts, before)
        self.assertFalse(ledger.transactions)

    def test_batched_source_transfers_match_scalar_transfers_including_rationing(self):
        payments = [("A", 2.5), ("B", 4.0), ("C", 8.0)]
        bulk = DepositLedger({"Firm": 10.0, "A": 1.0, "B": 2.0, "C": 3.0})
        reference = DepositLedger({"Firm": 10.0, "A": 1.0, "B": 2.0, "C": 3.0})
        paid = bulk.transfer_many("Firm", payments, "Dividends", step=7)
        expected = [reference.transfer("Firm", account, amount, "Dividends", step=7)
                    for account, amount in payments]
        self.assertEqual(paid, expected)
        self.assertEqual(bulk.accounts, reference.accounts)
        self.assertEqual(list(bulk.transactions), list(reference.transactions))

    def test_batched_payments_to_one_account_match_scalar_transfers(self):
        payments = [("A", 2.5), ("B", 4.0), ("C", 8.0)]
        bulk = DepositLedger({"A": 2.0, "B": 7.0, "C": 3.0, "Treasury": 1.0})
        reference = DepositLedger({"A": 2.0, "B": 7.0, "C": 3.0, "Treasury": 1.0})
        paid = bulk.transfer_many_to(payments, "Treasury", "Taxes", step=3)
        expected = [reference.transfer(account, "Treasury", amount, "Taxes", step=3)
                    for account, amount in payments]
        self.assertEqual(paid, expected)
        self.assertEqual(bulk.accounts, reference.accounts)
        self.assertEqual(list(bulk.transactions), list(reference.transactions))

    def test_public_balances_and_journal_are_live_ledger_views(self):
        sim = MonetarySimulation()
        self.assertIs(sim.accounts, sim.ledger.accounts)
        self.assertIs(sim.transactions, sim.ledger.transactions)
        self.assertEqual(sim.transactions.maxlen, 10000)
        self.assertEqual(sim.broad_money, sim.ledger.broad_money)
        sim.accounts["Test account"] = 1
        self.assertEqual(sim.ledger.accounts["Test account"], 1)

    def test_public_transfer_rejects_missing_payee_without_losing_deposits(self):
        sim = MonetarySimulation()
        before = dict(sim.accounts)
        with self.assertRaises(KeyError):
            sim.transfer(sim.population[0].account, "Missing", .5, "Test")
        self.assertEqual(sim.accounts, before)
        self.assertFalse(sim.transactions)

    def test_grant_uses_ledger_and_books_matching_reserves_and_flows(self):
        sim = MonetarySimulation()
        money, reserves = sim.broad_money, sim.reserves
        with patch.object(sim.ledger, "credit", wraps=sim.ledger.credit) as credit:
            self.assertEqual(sim.issue_money(2), 2)
            credit.assert_called_once()
        self.assertEqual(sim.broad_money, money + 2)
        self.assertEqual(sim.reserves, reserves + 2)
        self.assertEqual(sim.flows["Money issued"], 2)
        self.assertEqual(sim.transactions[-1]["To"], GOV)

    def test_household_credit_and_repayment_use_ledger(self):
        sim = MonetarySimulation(MonetaryConfig(lending_enabled=True))
        person = sim.population[0]
        person.age = 30
        person.last_repayment_income = 100
        person.income_observed = True
        with patch.object(sim.ledger, "credit", wraps=sim.ledger.credit) as credit:
            self.assertEqual(sim.originate_loan(person, 1), 1)
            credit.assert_called_once()
        with patch.object(sim.ledger, "debit", wraps=sim.ledger.debit) as debit:
            self.assertEqual(sim.bank_payment(person.account, .5, "Repayment"), .5)
            debit.assert_called_once()
        self.assertEqual(sim.transactions[-1]["To"], BANK)

    def test_bank_bond_purchase_uses_ledger_credit(self):
        sim = MonetarySimulation()
        money = sim.broad_money
        with patch.object(sim.ledger, "credit", wraps=sim.ledger.credit) as credit:
            self.assertEqual(sim.sell_bond(BANK, 2), 2)
            credit.assert_called_once()
        self.assertEqual(sim.broad_money, money + 2)
        self.assertEqual(sim.government_debt, 2)

    def test_business_credit_uses_ledger_and_matching_debt(self):
        sim = MonetarySimulation(MonetaryConfig(business_lending=True))
        firm = sim.market.active[0]
        firm.last_sales = 10
        firm.last_profit = 10
        money = sim.broad_money
        with patch.object(sim.ledger, "credit", wraps=sim.ledger.credit) as credit:
            self.assertEqual(sim.originate_firm_loan(firm, 1), 1)
            credit.assert_called_once()
        self.assertEqual(sim.broad_money, money + 1)
        self.assertEqual(sim.firm_loans[0].principal, 1)
        self.assertEqual(sim.flows["Business loans originated"], 1)

    def test_bank_distributions_use_ledger_for_every_resident(self):
        sim = MonetarySimulation()
        sim.bank_payment(sim.population[0].account, .5, "Realized bank income")
        money = sim.broad_money
        with patch.object(sim.ledger, "credit", wraps=sim.ledger.credit) as credit:
            sim.distribute_income()
            self.assertEqual(credit.call_count, len(sim.population))
        self.assertGreater(sim.flows["Bank distributions"], 0)
        self.assertAlmostEqual(sim.broad_money - money, sim.flows["Bank distributions"])
        self.assertAlmostEqual(sum(p.bank_distribution_received for p in sim.population),
                               sim.flows["Bank distributions"])

    def test_rejected_grant_does_not_change_reserves_or_flows(self):
        sim = MonetarySimulation()
        before = dict(sim.accounts)
        reserves = sim.reserves
        with patch.object(sim.ledger, "credit", side_effect=ValueError("Rejected credit")):
            with self.assertRaises(ValueError):
                sim.issue_money(1)
        self.assertEqual(sim.accounts, before)
        self.assertEqual(sim.reserves, reserves)
        self.assertEqual(sim.flows["Money issued"], 0)
        self.assertFalse(sim.transactions)

    def test_journal_keeps_existing_next_step_convention(self):
        sim = MonetarySimulation()
        sim.advance()
        sim.transfer(sim.population[0].account, GOV, .1, "After year one")
        self.assertEqual(sim.transactions[-1]["Step"], 2)
        sim.log("Estate", BANK, 1, "Non-cash write-off")
        self.assertEqual(sim.transactions[-1]["Step"], 2)

    def test_invalid_bank_payment_cannot_corrupt_accounts(self):
        sim = MonetarySimulation()
        before = dict(sim.accounts)
        for amount in (float("nan"), float("inf"), -1, None, True):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    sim.bank_payment(sim.population[0].account, amount, "Invalid")
                self.assertEqual(sim.accounts, before)
                self.assertFalse(sim.transactions)
