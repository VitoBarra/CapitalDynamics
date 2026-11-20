"""Business lending, coordinated firm liquidation, and accounting contracts."""

from collections import defaultdict
from dataclasses import asdict, fields, replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from capital_dynamics.accounts import BANK, PRODUCER
from capital_dynamics.business_credit import BusinessLoanService, FirmLoan
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.firms import Firm, FirmLoan as PublicFirmLoan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import FirmLoan as SimulationFirmLoan, MonetarySimulation


class BusinessLoanUnitTests(unittest.TestCase):
    def context(self, *, money=0, **changes):
        config = replace(MonetaryConfig(business_lending=True), **changes)
        firm = Firm(0, last_sales=100, last_profit=50)
        other = Firm(1)
        ledger = DepositLedger({firm.account: money, other.account: 0})
        context = SimpleNamespace(
            config=config, ledger=ledger, firm_loans=[], step_count=0,
            flows=defaultdict(float), credit_room=Mock(return_value=10),
            market=SimpleNamespace(firms=[firm, other], fail=Mock()),
            bank_payment=lambda account, amount, purpose:
                ledger.debit(account, amount, BANK, purpose, step=1),
            log=lambda payer, payee, amount, purpose:
                ledger.record(payer, payee, amount, purpose, step=1),
        )
        return context, firm

    def test_existing_contract_imports_and_field_order_remain_compatible(self):
        self.assertIs(FirmLoan, PublicFirmLoan)
        self.assertIs(FirmLoan, SimulationFirmLoan)
        self.assertEqual([field.name for field in fields(FirmLoan)],
                         ["borrower", "principal", "installment", "rate", "issued",
                          "maturity", "arrears", "missed"])

    def test_invalid_requests_are_rejected_before_eligibility_or_mutation(self):
        context, firm = self.context(business_lending=False)
        service = BusinessLoanService(context)
        for requested in (-1, float("nan"), float("inf"), True, None, "1"):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(ValueError, "Business loan requests"):
                    service.originate_firm_loan(firm, requested)
                self.assertEqual(context.ledger.accounts[firm.account], 0)
                self.assertFalse(context.firm_loans)
                self.assertFalse(context.ledger.transactions)
        context.credit_room.assert_not_called()

    def test_ineligible_or_troubled_firms_do_not_create_deposits(self):
        for reason in ("disabled", "inactive", "unprofitable", "missed", "arrears"):
            with self.subTest(reason=reason):
                context, firm = self.context()
                if reason == "disabled":
                    context.config = replace(context.config, business_lending=False)
                elif reason == "inactive":
                    firm.active = False
                elif reason == "unprofitable":
                    firm.last_profit = 0
                else:
                    context.firm_loans.append(FirmLoan(
                        firm.firm_id, 1, 1, 0, 0, 2,
                        arrears=1 if reason == "arrears" else 0,
                        missed=1 if reason == "missed" else 0,
                    ))
                before = [asdict(loan) for loan in context.firm_loans]
                self.assertEqual(BusinessLoanService(context).originate_firm_loan(firm, 4), 0)
                self.assertEqual([asdict(loan) for loan in context.firm_loans], before)
                self.assertFalse(context.ledger.transactions)
                context.credit_room.assert_not_called()

    def test_existing_exposure_and_bank_capacity_limit_origination(self):
        context, firm = self.context()
        firm.last_sales = 20
        context.firm_loans.append(FirmLoan(firm.firm_id, 8, 2, .05, 0, 5))
        service = BusinessLoanService(context)
        self.assertEqual(service.originate_firm_loan(firm, 5), 2)
        loan = context.firm_loans[-1]
        self.assertEqual(loan.principal, 2)
        self.assertEqual(loan.installment, 2 / context.config.firm_loan_term)
        self.assertEqual(loan.rate, context.config.policy_rate + context.config.loan_spread)
        self.assertEqual((loan.issued, loan.maturity), (1, 1 + context.config.firm_loan_term))
        self.assertEqual(context.ledger.broad_money, 2)
        self.assertEqual(context.flows["Business loans originated"], 2)
        # Exhausted collateral/sales room does not create another contract.
        self.assertEqual(service.originate_firm_loan(firm, 1), 0)
        separate, other = self.context()
        separate.credit_room.return_value = .5
        self.assertEqual(BusinessLoanService(separate).originate_firm_loan(other, 5), .5)

    def test_stressed_profit_limits_affordability(self):
        context, firm = self.context()
        firm.last_profit = 1
        rate = context.config.policy_rate + context.config.loan_spread
        affordable = (1 - context.config.income_stress_fraction) / (
            1 / context.config.firm_loan_term + rate + context.config.loan_rate_stress)
        self.assertAlmostEqual(BusinessLoanService(context).originate_firm_loan(firm, 10), affordable)

    def test_issuance_year_is_skipped_and_maturity_repayment_destroys_created_deposits(self):
        context, firm = self.context(firm_loan_term=1, policy_rate=0, loan_spread=0)
        service = BusinessLoanService(context)
        self.assertEqual(service.originate_firm_loan(firm, 4), 4)
        before = list(context.ledger.transactions)
        service.service_firm_loans()
        self.assertEqual(list(context.ledger.transactions), before)
        context.step_count = 1
        service.service_firm_loans()
        self.assertFalse(context.firm_loans)
        self.assertEqual(context.ledger.broad_money, 0)
        self.assertEqual(context.flows["Business principal repaid"], 4)
        self.assertTrue(firm.active)
        context.market.fail.assert_not_called()

    def test_servicing_prioritizes_interest_and_tracks_missed_principal(self):
        context, firm = self.context(money=3)
        service = BusinessLoanService(context)
        # Replace the list after component construction to guard against stale caches.
        loan = FirmLoan(firm.firm_id, 4, 2, .25, 0, 5, arrears=1)
        context.firm_loans = [loan]
        service.service_firm_loans()
        self.assertEqual((loan.principal, loan.arrears, loan.missed), (3, 0, 1))
        self.assertEqual(firm.interest, 2)
        self.assertEqual(context.flows["Business loan interest accrued"], 1)
        self.assertEqual(context.flows["Business loan interest paid"], 2)
        self.assertEqual(context.flows["Business principal repaid"], 1)
        self.assertEqual(context.ledger.broad_money, 0)
        context.market.fail.assert_not_called()

    def test_resolution_pays_cash_then_writes_off_residuals_only_for_the_failed_firm(self):
        context, firm = self.context(money=3)
        other = FirmLoan(1, 7, 1, 0, 0, 5)
        context.firm_loans = [
            FirmLoan(0, 4, 2, .1, 0, 5, arrears=1),
            FirmLoan(0, 2, 1, .1, 0, 5, arrears=.5),
            other,
        ]
        BusinessLoanService(context).resolve_firm_debt(firm)
        self.assertEqual(context.firm_loans, [other])
        self.assertEqual(context.flows["Business loan interest paid"], 1)
        self.assertEqual(context.flows["Business principal repaid"], 2)
        self.assertEqual(context.flows["Business principal losses"], 4)
        self.assertEqual(context.flows["Business loan defaults"], 4.5)
        self.assertEqual(context.ledger.broad_money, 0)
        losses = [row for row in context.ledger.transactions if "non-cash" in row["Purpose"]]
        self.assertEqual(sum(row["Amount"] for row in losses), 4.5)

    def test_failure_resolves_multiple_snapshot_loans_once(self):
        context, firm = self.context()
        service = BusinessLoanService(context)
        context.firm_loans = [FirmLoan(0, 2, 1, .1, 0, 1), FirmLoan(0, 3, 1, .1, 0, 5)]

        def fail(failed):
            service.resolve_firm_debt(failed)
            failed.active = False

        context.market.fail.side_effect = fail
        service.service_firm_loans()
        context.market.fail.assert_called_once_with(firm)
        self.assertFalse(context.firm_loans)
        self.assertFalse(firm.active)
        self.assertEqual(context.flows["Business principal losses"], 5)
        self.assertAlmostEqual(context.flows["Business loan defaults"], 5.2)
        # The second loan was resolved by failure, not serviced twice from the snapshot.
        self.assertEqual(context.flows["Business loan interest accrued"], .2)


class BusinessLoanIntegrationTests(unittest.TestCase):
    def economy(self, seed):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=10, initial_capacity=100,
            initial_producer_money=5, initial_bank_capital=20, business_lending=True,
            firm_loan_term=1, default_after=1, policy_rate=.1, government_borrowing=True,
            monetary_financing=True, issuance_per_step=2, birth_prob_max=0,
            death_base_prob=0, aging_risk_rate=0, consumption_fraction=0,
            private_investment_fraction=0, investment_budget_fraction=0,
            education_materials_fraction=0,
        )
        sim = MonetarySimulation(config, seed=seed)
        firm = sim.market.firms[0]
        firm.last_sales, firm.last_profit, firm.inventory = 100, 50, 3
        self.assertEqual(sim.originate_firm_loan(firm, 2), 2)
        self.assertEqual(sim.originate_firm_loan(firm, 2), 2)
        sim.transfer(firm.account, PRODUCER, sim.accounts[firm.account], "Seeded business repayment stress")
        return sim

    def test_public_simulation_methods_delegate(self):
        sim = self.economy(42)
        firm = sim.market.firms[0]
        with patch.object(sim.business_credit, "originate_firm_loan", return_value=2) as delegate:
            self.assertEqual(sim.originate_firm_loan(firm, 3), 2)
            delegate.assert_called_once_with(firm, 3)
        with patch.object(sim.business_credit, "service_firm_loans") as delegate:
            sim.service_firm_loans()
            delegate.assert_called_once_with()
        with patch.object(sim.business_credit, "resolve_firm_debt") as delegate:
            sim.resolve_firm_debt(firm)
            delegate.assert_called_once_with(firm)

    def test_inventory_liquidation_precedes_repayment_and_non_cash_losses(self):
        sim = self.economy(42)
        firm = sim.market.firms[0]
        for rival in sim.market.firms[1:]:
            sim.transfer(PRODUCER, rival.account, .5, "Rival liquidation funds")
        before_money, before_equity, before_capital = sim.broad_money, sim.bank_equity, sim.capacity
        opening_inventory = sim.market.inventory
        journal_start = len(sim.transactions)
        sim.market.fail(firm)
        self.assertFalse(firm.active)
        self.assertFalse(sim.firm_loans)
        self.assertEqual(sim.flows["Firm failures"], 1)
        self.assertGreater(sim.flows["Business principal repaid"], 0)
        self.assertGreater(sim.flows["Business principal losses"], 0)
        self.assertAlmostEqual(sim.broad_money, before_money - sim.flows["Business principal repaid"])
        self.assertAlmostEqual(sim.bank_equity, before_equity - sim.flows["Business principal losses"])
        self.assertAlmostEqual(sim.capacity, before_capital)
        self.assertAlmostEqual(sim.market.inventory, opening_inventory - sim.flows["Inventory scrapped"])
        purposes = [row["Purpose"] for row in list(sim.transactions)[journal_start:]]
        self.assertLess(purposes.index("Failed firm inventory liquidation"),
                        purposes.index("Business liquidation principal"))
        self.assertAlmostEqual(sum(row["Net worth"] for row in sim.balance_sheets()), sim.real_asset_value)
        closed = dict(sim.accounts), list(sim.transactions), list(sim.market.events)
        sim.market.fail(firm)
        self.assertEqual((dict(sim.accounts), list(sim.transactions), list(sim.market.events)), closed)

    def test_seeded_failures_and_recovery_preserve_annual_accounting(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                sim = self.economy(seed)
                for year in range(15):
                    if year == 5:
                        sim.update_policy(consumption_fraction=.35,
                                          private_investment_fraction=.05, investment_budget_fraction=.15)
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    self.assertAlmostEqual(
                        sum(row["Net worth"] for row in sim.balance_sheets()),
                        sim.real_asset_value, places=7)
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                self.assertFalse(sim.market.firms[0].active)
                self.assertFalse(any(loan.borrower == 0 for loan in sim.firm_loans))
                self.assertGreater(sum(row["Firm failures"] for row in sim.history), 0)
                self.assertGreater(sum(row["Business principal losses"] for row in sim.history), 0)
