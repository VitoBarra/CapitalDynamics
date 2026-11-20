"""Healthcare selection, premium payments, protection, and cohort contracts."""

from collections import defaultdict
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from capital_dynamics.accounts import GOV, HEALTH
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.economics import mortality_probability
from capital_dynamics.healthcare import HealthcareSystem
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.residents import Resident


class HealthcareUnitTests(unittest.TestCase):
    def context(self, **changes):
        config = replace(MonetaryConfig(
            pop_size=2, private_healthcare_premium=.1,
            death_base_prob=.1, aging_risk_rate=0,
            healthcare_effectiveness=2, healthcare_response_rate=.5,
        ), **changes)
        people = [Resident(0, 0, 0), Resident(1, 100, 0)]
        ledger = DepositLedger({people[0].account: 1, people[1].account: 1, HEALTH: 20})
        context = SimpleNamespace(
            config=config, population=people, accounts=ledger.accounts,
            flows=defaultdict(float), spent={"Healthcare": 0}, price=2,
            trade_price=2, mortality_multiplier=1, rng=Mock(),
            transfer=lambda payer, payee, amount, purpose:
                ledger.transfer(payer, payee, amount, purpose, step=1),
        )
        return context, ledger

    def test_public_protection_uses_real_funding_and_adjusts_gradually(self):
        context, _ = self.context(healthcare_choice_mode="Public only")
        context.spent["Healthcare"] = 4
        HealthcareSystem(context).update_health()
        real_funding = 4 / 2 / 2 / 1
        target = .2 + .8 / (1 + 2 * real_funding)
        self.assertAlmostEqual(context.mortality_multiplier, 1 + .5 * (target - 1))
        self.assertFalse(context.rng.mock_calls)

    def test_mortality_queries_respect_public_private_and_explicit_protection(self):
        context, ledger = self.context()
        context.mortality_multiplier = .3
        system = HealthcareSystem(context)
        for funded, risk, protection in ((True, None, .3), (False, None, 1),
                                         (False, .1, .1), (True, 0, 0)):
            with self.subTest(funded=funded, risk=risk):
                self.assertEqual(system.death_probability(80, funded=funded, risk_factor=risk),
                                 mortality_probability(80, context.config, protection))
        person = context.population[0]
        person.healthcare_choice = "Private"
        self.assertEqual(system.individual_death_probability(person),
                         system.private_death_probability(person.age))
        person.healthcare_choice = "Public"
        self.assertEqual(system.individual_death_probability(person),
                         system.death_probability(person.age))
        self.assertFalse(context.rng.mock_calls)
        self.assertFalse(ledger.transactions)

    def test_premium_quote_is_age_loaded_and_selection_indexes_it_by_prices(self):
        context, ledger = self.context(healthcare_choice_mode="Private if affordable")
        system = HealthcareSystem(context)
        self.assertEqual(system.private_premium(0), .1)
        self.assertEqual(system.private_premium(100), .2)
        before = ledger.broad_money
        system.update_health()
        # The young resident can pay exactly the permitted 20% of deposits;
        # the older resident's indexed premium exceeds that cash limit.
        self.assertEqual([p.healthcare_choice for p in context.population], ["Private", "Public"])
        self.assertEqual([p.healthcare_premium for p in context.population], [.2, 0])
        self.assertAlmostEqual(context.accounts[HEALTH], 20.2)
        self.assertEqual(context.flows["Private premiums"], .2)
        self.assertEqual(context.flows["Private healthcare users"], 1)
        self.assertEqual(context.flows["Public healthcare users"], 1)
        self.assertEqual(ledger.broad_money, before)
        self.assertEqual(ledger.transactions[-1]["Purpose"], "Private healthcare premium")

    def test_public_only_resets_previous_private_coverage_without_premium_payment(self):
        context, ledger = self.context(healthcare_choice_mode="Public only")
        for person in context.population:
            person.healthcare_choice = "Private"
            person.healthcare_premium = 99
        HealthcareSystem(context).update_health()
        self.assertEqual([p.healthcare_choice for p in context.population], ["Public", "Public"])
        self.assertEqual([p.healthcare_premium for p in context.population], [0, 0])
        self.assertEqual(context.flows["Public healthcare users"], 2)
        self.assertFalse(ledger.transactions)

    def test_adaptive_selection_uses_preferences_and_actual_risk_reduction(self):
        context, _ = self.context(healthcare_choice_mode="Adaptive")
        for person in context.population:
            person.age = 50
            context.accounts[person.account] = 10
        context.population[0].healthcare_preference = 0
        context.population[1].healthcare_preference = 2
        system = HealthcareSystem(context)
        system.update_health()
        self.assertEqual([p.healthcare_choice for p in context.population], ["Public", "Private"])
        # Better public protection removes the incentive to buy weaker private care.
        context.mortality_multiplier = 0
        context.config = replace(context.config, healthcare_response_rate=0)
        system.update_health()
        self.assertTrue(all(p.healthcare_choice == "Public" for p in context.population))

    def test_provider_income_recycles_a_fixed_opening_pool_and_conserves_deposits(self):
        context, ledger = self.context()
        before = ledger.broad_money
        HealthcareSystem(context).distribute_income()
        self.assertEqual(context.accounts[HEALTH], 10)
        self.assertEqual([p.income_received for p in context.population], [5, 5])
        self.assertEqual([context.accounts[p.account] for p in context.population], [6, 6])
        self.assertEqual(ledger.broad_money, before)
        self.assertTrue(all(row["Purpose"] == "Healthcare income" for row in ledger.transactions))

    def test_empty_population_has_no_premiums_or_income_payments(self):
        context, ledger = self.context(healthcare_choice_mode="Private if affordable")
        context.population = []
        system = HealthcareSystem(context)
        system.update_health()
        system.distribute_income()
        self.assertEqual(context.flows["Public healthcare users"], 0)
        self.assertEqual(context.flows["Private healthcare users"], 0)
        self.assertEqual(context.flows["Private premiums"], 0)
        self.assertEqual(context.accounts[HEALTH], 20)
        self.assertFalse(ledger.transactions)
        self.assertFalse(context.rng.mock_calls)


class HealthcareIntegrationTests(unittest.TestCase):
    def economy(self, seed, mode):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=20, initial_capacity=100,
            lending_enabled=True, government_borrowing=True, monetary_financing=True,
            issuance_per_step=2, birth_prob_max=.08, death_base_prob=.05,
            healthcare_choice_mode=mode, healthcare_effectiveness=2,
            healthcare_response_rate=.4, private_healthcare_premium=.01,
        )
        return MonetarySimulation(config, seed=seed)

    def test_public_simulation_queries_and_workflows_delegate(self):
        sim = self.economy(42, "Adaptive")
        with patch.object(sim.healthcare, "death_probability", return_value=.1) as delegate:
            self.assertEqual(sim.death_probability(50, funded=False, risk_factor=.2), .1)
            delegate.assert_called_once_with(50, funded=False, risk_factor=.2)
        for method in ("private_premium", "private_death_probability"):
            with self.subTest(method=method):
                with patch.object(sim.healthcare, method, return_value=.1) as delegate:
                    self.assertEqual(getattr(sim, method)(50), .1)
                    delegate.assert_called_once_with(50)
        person = sim.population[0]
        with patch.object(sim.healthcare, "individual_death_probability", return_value=.1) as delegate:
            self.assertEqual(sim.individual_death_probability(person), .1)
            delegate.assert_called_once_with(person)
        with patch.object(sim.healthcare, "update_health") as delegate:
            sim.update_health()
            delegate.assert_called_once_with()
        with patch.object(sim.healthcare, "distribute_income") as delegate:
            sim.distribute_income()
            delegate.assert_called_once_with()

    def test_mortality_observations_retain_pre_death_cohort_and_actual_coverage(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=2, death_base_prob=.1, birth_prob_max=0,
            healthcare_choice_mode="Private if affordable",
        ))
        first, second = sim.population
        first.age, second.age = 20, 80
        sim.transfer(first.account, GOV, sim.accounts[first.account], "Remove private affordability")
        sim.update_health()
        self.assertEqual([p.healthcare_choice for p in sim.population], ["Public", "Private"])
        expected = sim.mortality_observations()
        expected_actual = (sim.death_probability(20) + sim.private_death_probability(80)) / 2
        self.assertEqual(expected["Expected mortality"], expected_actual)
        sim.rng = Mock()
        sim.rng.rand.side_effect = [1, 0, 1]  # Old private patient dies; survivor has no birth.
        sim.demographics()
        self.assertEqual(sim.population, [first])
        self.assertEqual(first.age, 21)
        self.assertEqual(sim.flows["Observed mortality"], .5)
        for metric, value in expected.items():
            self.assertEqual(sim.flows[metric], value)
        self.assertEqual(sim.rng.rand.call_count, 3)
        sim.rng.uniform.assert_not_called()

    def test_seeded_coverage_policy_changes_preserve_payments_and_accounting(self):
        for seed, mode in ((0, "Public only"), (42, "Adaptive"), (123, "Private if affordable")):
            with self.subTest(seed=seed, mode=mode):
                sim = self.economy(seed, mode)
                for year in range(15):
                    if year == 5:
                        sim.update_policy(healthcare_spending_fraction=.1,
                                          private_healthcare_premium=.02, healthcare_response_rate=.2)
                    sim.advance()
                    for metric in ("Money balance error", "Base money balance error",
                                   "Government balance error", "Government debt balance error",
                                   "Inventory balance error", "Energy balance error",
                                   "Energy input balance error"):
                        with self.subTest(seed=seed, year=year + 1, metric=metric):
                            self.assertAlmostEqual(sim.flows[metric], 0, places=7)
                    premium_payments = sum(
                        row["Amount"] for row in sim.transactions
                        if row["Step"] == sim.step_count and row["Purpose"] == "Private healthcare premium")
                    self.assertAlmostEqual(premium_payments, sim.flows["Private premiums"])
                    self.assertEqual(
                        sim.flows["Public healthcare users"] + sim.flows["Private healthcare users"],
                        sim.flows["Income observation population"])
                    self.assertAlmostEqual(
                        sum(row["Net worth"] for row in sim.balance_sheets()),
                        sim.real_asset_value, places=7)
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                private_visits = sum(row["Private healthcare users"] for row in sim.history)
                self.assertEqual(private_visits > 0, mode != "Public only")
