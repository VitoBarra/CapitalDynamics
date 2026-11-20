"""Household goods demand, pro-rata credit, capital formation, and draw order."""

from collections import defaultdict
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from capital_dynamics.accounts import BANK
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.household_credit import Loan
from capital_dynamics.households import HouseholdSpending
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


class HouseholdSpendingUnitTests(unittest.TestCase):
    def context(self, **changes):
        config = replace(MonetaryConfig(
            pop_size=4, initial_money_per_person=2, lending_enabled=True, loan_demand=1,
            private_investment_fraction=.5, base_eff=.5,
            investment_risk=.5, failed_investment_loss=.5,
        ), **changes)
        people = [Resident(i, age, 10) for i, age in enumerate((17, 18, 64, 65))]
        ledger = DepositLedger({person.account: 10 for person in people} | {"Seller": 0})
        seller = SimpleNamespace(inventory=3, price=2)
        context = SimpleNamespace(
            config=config, population=people, accounts=ledger.accounts,
            flows=defaultdict(float), nominal_demand=0, loans=[],
            loan_quote=Mock(return_value=(4, .1, 0)), credit_room=Mock(return_value=2),
            rng=Mock(), market=SimpleNamespace(active=[seller]),
        )
        context.rng.rand.side_effect = [.2, .8]

        def originate(person, amount):
            if amount > 0:
                ledger.credit(person.account, amount, BANK, "Test loan", step=1)
                context.loans.append(Loan(person.person_id, amount, amount, .1, 1, 2))
                context.flows["Loans originated"] += amount
            return amount

        def buy(offers, purpose):
            # A one-seller clearing stub: test policy separately from market pricing.
            budget = sum(offers.values())
            scale = min(1, seller.inventory * seller.price / budget) if budget else 0
            purchases = {}
            for account, offer in offers.items():
                paid = ledger.transfer(account, "Seller", offer * scale, purpose, step=1)
                units = paid / seller.price
                seller.inventory = max(0, seller.inventory - units)
                purchases[account] = paid, units
            return purchases

        context.originate_loan = Mock(side_effect=originate)
        context.market.buy = Mock(side_effect=buy)
        return context, ledger

    def test_investment_rations_bank_credit_and_goods_before_originating_loans(self):
        context, ledger = self.context()
        before_money = ledger.broad_money
        HouseholdSpending(context).invest()
        first, second = context.population[1:3]
        context.originate_loan.assert_has_calls([call(first, .5), call(second, .5)])
        context.market.buy.assert_called_once_with(
            {first.account: 6, second.account: 6}, "Private capital goods purchase")
        self.assertEqual(context.nominal_demand, 12)
        self.assertEqual([loan.principal for loan in context.loans], [.5, .5])
        self.assertEqual(context.flows["Real investment"], 3)
        self.assertEqual(context.flows["Private capital added"], 1.125)
        self.assertEqual(context.flows["Private capital shortfall"], .375)
        self.assertEqual(context.flows["Failed private investments"], 1)
        self.assertEqual([person.assets for person in context.population], [10, 10.375, 10.75, 10])
        self.assertEqual(context.rng.rand.call_count, 2)
        self.assertEqual(context.market.active[0].inventory, 0)
        self.assertEqual(ledger.broad_money, before_money + 1)

    def test_zero_goods_preserves_draws_and_unmet_demand_without_creating_loans(self):
        context, ledger = self.context()
        context.market.active[0].inventory = 0
        before_money = ledger.broad_money
        HouseholdSpending(context).invest()
        self.assertEqual(context.nominal_demand, 12)
        self.assertFalse(context.loans)
        self.assertEqual(context.flows["Real investment"], 0)
        self.assertEqual(context.flows["Private capital added"], 0)
        self.assertEqual(context.flows["Failed private investments"], 0)
        self.assertEqual(context.rng.rand.call_count, 2)
        self.assertEqual([person.assets for person in context.population], [10] * 4)
        self.assertEqual(ledger.broad_money, before_money)
        self.assertTrue(all(args.args[1] == 0 for args in context.originate_loan.call_args_list))

    def test_disabled_credit_uses_cash_without_underwriting_queries(self):
        context, ledger = self.context(lending_enabled=False)
        before = ledger.broad_money
        HouseholdSpending(context).invest()
        context.loan_quote.assert_not_called()
        context.credit_room.assert_not_called()
        self.assertFalse(context.loans)
        self.assertEqual(ledger.broad_money, before)
        self.assertEqual(context.flows["Real investment"], 3)

    def test_reversing_population_does_not_change_pro_rata_allocations(self):
        first, _ = self.context(investment_risk=0)
        second, _ = self.context(investment_risk=0)
        second.population.reverse()
        HouseholdSpending(first).invest()
        HouseholdSpending(second).invest()
        self.assertEqual(
            {person.person_id: person.assets for person in first.population},
            {person.person_id: person.assets for person in second.population})
        self.assertEqual(first.accounts, second.accounts)
        self.assertEqual(first.flows, second.flows)
        self.assertEqual(first.rng.rand.call_count, 2)
        self.assertEqual(second.rng.rand.call_count, 2)

    def test_no_working_age_residents_draws_no_investment_risk(self):
        context, ledger = self.context()
        for person in context.population:
            person.age = 10
        HouseholdSpending(context).invest()
        context.market.buy.assert_called_once_with({}, "Private capital goods purchase")
        context.rng.rand.assert_not_called()
        context.originate_loan.assert_not_called()
        self.assertFalse(ledger.transactions)

    def test_consumption_includes_children_and_retirees_and_uses_rate_adjusted_cash(self):
        context, ledger = self.context(consumption_fraction=.8, policy_rate=1)
        before = ledger.broad_money
        HouseholdSpending(context).consume()
        context.market.buy.assert_called_once_with(
            {person.account: 4 for person in context.population}, "Consumption")
        self.assertEqual(context.nominal_demand, 16)
        self.assertEqual(context.flows["Consumption"], 6)
        self.assertEqual(context.flows["Real consumption"], 3)
        self.assertEqual([p.consumption_paid for p in context.population], [1.5] * 4)
        self.assertEqual([p.consumption_units for p in context.population], [.75] * 4)
        self.assertEqual(ledger.broad_money, before)
        context.rng.rand.assert_not_called()
        context.originate_loan.assert_not_called()

    def test_empty_cohort_has_no_consumption_or_random_draws(self):
        context, ledger = self.context()
        context.population = []
        HouseholdSpending(context).consume()
        context.market.buy.assert_called_once_with({}, "Consumption")
        self.assertEqual(context.flows["Real consumption"], 0)
        self.assertEqual(context.flows["Consumption"], 0)
        self.assertFalse(ledger.transactions)
        context.rng.rand.assert_not_called()


class HouseholdSpendingIntegrationTests(unittest.TestCase):
    def economy(self, seed, supply):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=10, initial_capacity=40,
            initial_producer_money=10, initial_bank_capital=20, lending_enabled=True,
            loan_demand=.3, private_investment_fraction=.3, consumption_fraction=.8,
            investment_risk=.6, failed_investment_loss=.7, policy_rate=.1,
            government_borrowing=True, monetary_financing=True, issuance_per_step=2,
            energy_supply=supply, energy_shock_probability=0, birth_prob_max=0,
            death_base_prob=0, aging_risk_rate=0,
        )
        sim = MonetarySimulation(config, seed=seed)
        for i, person in enumerate(sim.population):
            person.age = 17 if i == 0 else 65 if i == 1 else 30
            person.last_repayment_income = 10
            person.income_observed = True
        sim.goods_remaining = 8
        return sim

    def test_simulation_preserves_public_before_private_investment_and_consumption_entry_point(self):
        sim = self.economy(42, 30)
        phases = []
        with patch.object(sim.fiscal, "invest_public", side_effect=lambda: phases.append("public")):
            with patch.object(sim.households, "invest", side_effect=lambda: phases.append("household")):
                sim.invest()
        self.assertEqual(phases, ["public", "household"])
        with patch.object(sim.households, "consume") as delegate:
            sim.consume()
            delegate.assert_called_once_with()

    def test_investment_failures_lose_only_new_capital_not_deposits_or_existing_capital(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=2, initial_money_per_person=10, initial_capacity=20,
            firm_count=2, private_investment_fraction=1,
            investment_risk=1, failed_investment_loss=1,
        ))
        for person in sim.population:
            person.age = 30
        cheap, expensive = sim.market.firms
        cheap.price, expensive.price = 1, 2
        cheap.inventory = expensive.inventory = 1
        money, capital = sim.broad_money, sim.capacity
        sim.households.invest()
        self.assertEqual(sim.flows["Real investment"], 2)
        self.assertEqual(sim.flows["Private capital added"], 0)
        self.assertAlmostEqual(sim.flows["Private capital shortfall"], 2 * sim.config.base_eff)
        self.assertEqual(sim.flows["Failed private investments"], 2)
        self.assertEqual(sim.capacity, capital)
        self.assertEqual(sim.broad_money, money)
        self.assertEqual(sim.market.inventory, 0)
        self.assertAlmostEqual(sum(row["Net worth"] for row in sim.balance_sheets()), sim.real_asset_value)

    def test_consumption_uses_actual_multi_price_goods_not_the_aggregate_price_index(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=2, initial_money_per_person=10, firm_count=2,
            consumption_fraction=1, policy_rate=0,
        ))
        sim.population[0].age, sim.population[1].age = 17, 65
        cheap, expensive = sim.market.firms
        cheap.price, expensive.price = 1, 2
        cheap.inventory = expensive.inventory = 1
        money = sim.broad_money
        sim.consume()
        self.assertEqual(sim.flows["Consumption"], 3)
        self.assertEqual(sim.flows["Real consumption"], 2)
        self.assertEqual([p.consumption_paid for p in sim.population], [1.5, 1.5])
        self.assertEqual([p.consumption_units for p in sim.population], [1, 1])
        self.assertNotEqual(sim.flows["Consumption"] / sim.price, sim.flows["Real consumption"])
        self.assertEqual(sim.broad_money, money)

    def test_seeded_scarcity_and_policy_changes_preserve_capital_and_deposit_accounting(self):
        for seed, supply in ((0, 3), (42, 30), (123, 0)):
            with self.subTest(seed=seed, supply=supply):
                sim = self.economy(seed, supply)
                for year in range(15):
                    if year == 5:
                        sim.update_policy(investment_risk=.2, private_investment_fraction=.1,
                                          consumption_fraction=.4)
                    opening_capital = sim.capacity
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    self.assertAlmostEqual(
                        sim.capacity, opening_capital * (1 - sim.config.delta)
                        + sim.flows["Private capital added"] + sim.flows["Public capital added"])
                    self.assertAlmostEqual(
                        sim.flows["Private capital added"] + sim.flows["Private capital shortfall"]
                        + sim.flows["Public capital added"],
                        sim.flows["Real investment"] * sim.config.base_eff)
                    self.assertAlmostEqual(
                        sum(row["Net worth"] for row in sim.balance_sheets()),
                        sim.real_asset_value, places=7)
                    consumption = sum(row["Amount"] for row in sim.transactions
                                      if row["Step"] == sim.step_count and row["Purpose"] == "Consumption")
                    self.assertAlmostEqual(consumption, sim.flows["Consumption"])
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                self.assertGreater(sum(row["Private capital shortfall"] for row in sim.history), 0)
