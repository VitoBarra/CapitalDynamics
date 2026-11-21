"""Bank balance-sheet valuation, prudential limits, caps, and deposit creation."""

from collections import defaultdict
from dataclasses import asdict, replace
import math
import unittest
from unittest.mock import PropertyMock, patch

from capital_dynamics.accounts import BANK, GOV
from capital_dynamics.banking import BankingContext, BankingSystem
from capital_dynamics.bonds import Bond, bond_values
from capital_dynamics.business_credit import FirmLoan
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.household_credit import Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


class BankContext:
    """Minimal live balance-sheet context; no simulation or sector setup needed."""

    __slots__ = (
        "config", "population", "ledger", "reserves", "loans",
        "firm_loans", "bonds", "flows", "step_count",
    )

    def __init__(self, **changes):
        self.config = replace(MonetaryConfig(
            pop_size=2, initial_bank_capital=5, bank_dividend_fraction=1,
        ), **changes)
        self.population = [Resident(0, 30, 0), Resident(1, 30, 0)]
        self.ledger = DepositLedger({person.account: 10 for person in self.population} | {GOV: 0})
        self.reserves = 30
        self.loans = []
        self.firm_loans = []
        self.bonds = []
        self.flows: dict[str, float | None] = defaultdict(float)
        self.step_count = 0

    @property
    def broad_money(self):
        return self.ledger.broad_money

    def sovereign_spread(self):
        return 0

    def bond_values(self, bond, *, required_yield):
        return bond_values(bond, year=self.step_count, required_yield=required_yield)


class BankingUnitTests(unittest.TestCase):
    def test_standalone_host_substitutes_without_coordinator_or_sector_apis(self):
        standalone = BankContext()
        context: BankingContext = standalone
        banking = BankingSystem(context)
        before_money = standalone.broad_money
        before_equity = banking.bank_equity
        before_reserves = standalone.reserves
        banking.distribute_dividends()
        distributed = standalone.flows["Bank distributions"]
        self.assertEqual(distributed, 5)
        self.assertEqual(standalone.broad_money - before_money, distributed)
        self.assertEqual(before_equity - banking.bank_equity, distributed)
        self.assertEqual(standalone.reserves, before_reserves)
        self.assertFalse(hasattr(standalone, "market"))
        self.assertFalse(hasattr(standalone, "sovereign"))
        self.assertFalse(hasattr(standalone, "advance"))

    def test_book_and_prudential_equity_treat_unpaid_interest_differently(self):
        context = BankContext()
        context.loans = [Loan(0, 4, 1, .1, 0, 5, arrears=1)]
        context.firm_loans = [FirmLoan(0, 6, 1, .1, 0, 5, arrears=2)]
        context.bonds = [Bond(BANK, 10, .03, 0, 1, arrears=3),
                         Bond("Other holder", 999, .03, 0, 1)]
        banking = BankingSystem(context)
        before = ([asdict(loan) for loan in banking.bank_loans],
                  [asdict(bond) for bond in context.bonds], dict(context.ledger.accounts))
        self.assertAlmostEqual(banking.bank_equity, 30 + 13 + 10 + 3 / 1.03 - 20)
        self.assertEqual(banking.prudential_equity, 30)
        self.assertEqual(banking.unpaid_interest, 3)
        self.assertEqual(banking.bank_bond_valuation_reserve, 0)
        self.assertEqual(([asdict(loan) for loan in banking.bank_loans],
                          [asdict(bond) for bond in context.bonds], dict(context.ledger.accounts)), before)
        self.assertFalse(context.ledger.transactions)

    def test_bond_gains_are_excluded_but_losses_reduce_prudential_equity(self):
        context = BankContext(bond_rate=.01)
        context.bonds = [Bond(BANK, 10, .1, 0, 5)]
        banking = BankingSystem(context)
        self.assertGreater(banking.bank_equity, 20)
        self.assertEqual(banking.prudential_equity, 20)
        self.assertEqual(banking.bank_bond_valuation_reserve, 0)
        context.config = replace(context.config, bond_rate=.2)
        self.assertLess(banking.prudential_equity, 20)
        self.assertGreater(banking.bank_bond_valuation_reserve, 0)
        self.assertAlmostEqual(banking.prudential_equity + banking.bank_bond_valuation_reserve, 20)
        self.assertEqual(context.bonds[0].rate, .1)

    def test_loan_aggregation_is_fresh_and_does_not_cache_replaced_lists(self):
        context = BankContext()
        banking = BankingSystem(context)
        self.assertEqual(banking.bank_loans, [])
        loan = Loan(0, 4, 1, .1, 0, 5)
        context.loans = [loan]
        context.firm_loans = [FirmLoan(0, 2, 1, .1, 0, 5)]
        loans = banking.bank_loans
        self.assertEqual(len(loans), 2)
        self.assertIs(loans[0], loan)
        loans.clear()
        self.assertEqual(len(banking.bank_loans), 2)

    def test_capacity_is_bounded_by_capital_liquidity_or_positive_equity(self):
        context = BankContext(capital_ratio=.5)
        banking = BankingSystem(context)
        self.assertEqual(banking.credit_room(), 20)
        context.config = replace(context.config, capital_ratio=0, reserve_ratio=1)
        self.assertEqual(banking.credit_room(), 10)
        context.config = replace(context.config, reserve_ratio=0)
        self.assertEqual(banking.credit_room(), math.inf)
        context.reserves = 20
        self.assertEqual(banking.credit_room(), 0)

    def test_risk_assets_include_loan_arrears_and_bank_bond_face_value(self):
        context = BankContext(capital_ratio=.5, reserve_ratio=0)
        context.loans = [Loan(0, 10, 1, .1, 0, 5, arrears=2)]
        context.bonds = [Bond(BANK, 5, .03, 0, 1)]
        banking = BankingSystem(context)
        self.assertEqual(banking.prudential_equity, 25)
        self.assertEqual(banking.credit_room(), 25 / .5 - (12 + 5))

    def test_base_and_broad_money_caps_have_distinct_lending_effects(self):
        context = BankContext(capital_ratio=0, reserve_ratio=0,
                              money_cap_type="Base money", money_cap=30)
        banking = BankingSystem(context)
        self.assertEqual(banking.capped_supply, 30)
        self.assertEqual(banking.money_room(), 0)
        self.assertEqual(banking.credit_room(), math.inf)
        context.config = replace(context.config, money_cap_type="Broad money", money_cap=20)
        self.assertEqual(banking.capped_supply, 20)
        self.assertEqual(banking.credit_room(), 0)
        context.config = replace(context.config, money_cap=25)
        self.assertEqual(banking.credit_room(), 5)
        context.config = replace(context.config, money_cap=0)
        self.assertEqual(banking.money_room(), math.inf)

    def test_dividends_create_deposits_against_equity_not_reserves(self):
        context = BankContext()
        banking = BankingSystem(context)
        before_money, before_equity, reserves = context.broad_money, banking.bank_equity, context.reserves
        banking.distribute_dividends()
        self.assertEqual(context.flows["Bank distributions"], 5)
        self.assertEqual(context.broad_money, before_money + 5)
        self.assertEqual(banking.bank_equity, before_equity - 5)
        self.assertEqual(banking.prudential_equity, context.config.initial_bank_capital)
        self.assertEqual(context.reserves, reserves)
        self.assertEqual([p.income_received for p in context.population], [2.5, 2.5])
        self.assertEqual([p.bank_distribution_received for p in context.population], [2.5, 2.5])
        self.assertEqual(len(context.ledger.transactions), 2)
        self.assertTrue(all(row["From"] == BANK and row["Step"] == 1
                            for row in context.ledger.transactions))

    def test_unpaid_interest_and_bond_premiums_cannot_fund_dividends(self):
        context = BankContext(bond_rate=.01)
        context.reserves = 15
        context.loans = [Loan(0, 0, 1, .1, 0, 5, arrears=5)]
        context.bonds = [Bond(BANK, 10, .1, 0, 1)]
        banking = BankingSystem(context)
        self.assertGreater(banking.bank_equity, 5)
        self.assertEqual(banking.prudential_equity, 5)
        banking.distribute_dividends()
        self.assertEqual(context.flows["Bank distributions"], 0)
        self.assertFalse(context.ledger.transactions)

    def test_dividends_respect_capital_reserves_and_broad_money_cap(self):
        for constraint in ("capital", "liquidity", "broad cap", "base cap"):
            with self.subTest(constraint=constraint):
                context = BankContext()
                expected = 0
                if constraint == "capital":
                    context.loans = [Loan(0, 10, 1, 0, 0, 5)]
                    context.config = replace(context.config, capital_ratio=1)
                    expected = 10
                elif constraint == "liquidity":
                    context.loans = [Loan(0, 20, 1, 0, 0, 5)]
                    context.reserves = 11
                    context.config = replace(context.config, reserve_ratio=.5)
                    expected = 2
                elif constraint == "broad cap":
                    context.config = replace(context.config, money_cap_type="Broad money", money_cap=22)
                    expected = 2
                else:
                    context.config = replace(context.config, money_cap_type="Base money", money_cap=30)
                    expected = 5
                banking = BankingSystem(context)
                banking.distribute_dividends()
                self.assertEqual(context.flows["Bank distributions"], expected)
                self.assertEqual(context.broad_money, 20 + expected)
                self.assertGreaterEqual(banking.prudential_equity, context.config.initial_bank_capital)


class BankingIntegrationTests(unittest.TestCase):
    def economy(self, seed, cap_type, cap):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=10, initial_capacity=100,
            initial_bank_capital=20, lending_enabled=True, business_lending=True,
            government_borrowing=True, monetary_financing=True, issuance_per_step=2,
            bank_dividend_fraction=1, policy_rate=.1, loan_term=2,
            birth_prob_max=0, death_base_prob=0, aging_risk_rate=0,
            money_cap_type=cap_type, money_cap=cap,
        )
        sim = MonetarySimulation(config, seed=seed)
        for person in sim.population[:3]:
            person.age = 30
            person.last_repayment_income = 100
            person.income_observed = True
            self.assertEqual(sim.originate_loan(person, 2), 2)
        firm = sim.market.firms[0]
        firm.last_sales, firm.last_profit = 20, 10
        self.assertEqual(sim.originate_firm_loan(firm, 2), 2)
        self.assertEqual(sim.sell_bond(BANK, 2), 2)
        return sim

    def test_public_bank_queries_delegate(self):
        sim = self.economy(42, "Broad money", 260)
        for name in ("bank_loans", "bank_equity", "prudential_equity",
                     "unpaid_interest", "bank_bond_valuation_reserve", "capped_supply"):
            with self.subTest(property=name):
                with patch.object(BankingSystem, name, new_callable=PropertyMock,
                                  return_value=123) as delegate:
                    self.assertEqual(getattr(sim, name), 123)
                    delegate.assert_called_once_with()
        for name in ("money_room", "credit_room"):
            with self.subTest(method=name):
                with patch.object(sim.banking, name, return_value=3) as delegate:
                    self.assertEqual(getattr(sim, name)(), 3)
                    delegate.assert_called_once_with()

    def test_income_orchestration_preserves_healthcare_before_bank_distributions(self):
        sim = self.economy(42, "Broad money", 260)
        phases = []
        with patch.object(sim.healthcare, "distribute_income", side_effect=lambda: phases.append("healthcare")):
            with patch.object(sim.banking, "distribute_dividends", side_effect=lambda: phases.append("bank")):
                sim.distribute_income()
        self.assertEqual(phases, ["healthcare", "bank"])

    def test_seeded_cap_regimes_preserve_equity_and_annual_deposit_accounting(self):
        for seed, cap_type, cap in ((0, "Base money", 240),
                                   (42, "Broad money", 260), (123, "Broad money", 0)):
            with self.subTest(seed=seed, cap_type=cap_type, cap=cap):
                sim = self.economy(seed, cap_type, cap)
                for year in range(15):
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    sectors = sim.balance_sheets()
                    bank = next(row for row in sectors if row["Sector"] == BANK)
                    self.assertAlmostEqual(bank["Net worth"], sim.bank_equity)
                    self.assertAlmostEqual(sum(row["Net worth"] for row in sectors),
                                           sim.real_asset_value, places=7)
                    self.assertLessEqual(sim.prudential_equity, sim.bank_equity + 1e-8)
                    if cap:
                        self.assertLessEqual(sim.capped_supply, cap + 1e-8)
                    if cap_type == "Base money" and cap:
                        self.assertEqual(sim.flows["Money issued"], 0)
                    dividends = sum(row["Amount"] for row in sim.transactions
                                    if row["Step"] == sim.step_count
                                    and row["Purpose"] == "Bank distribution creates deposits against bank equity")
                    self.assertAlmostEqual(dividends, sim.flows["Bank distributions"])
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                self.assertGreater(sum(row["Bank distributions"] for row in sim.history), 0)
