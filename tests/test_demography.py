"""Demographic draw order, inheritance, debt resolution, and accounting."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict
import math
import random
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from capital_dynamics.accounts import BANK, GOV, PRODUCER
from capital_dynamics.bonds import Bond
from capital_dynamics.config import MonetaryConfig
from capital_dynamics.demography import DemographicSystem, initial_population
from capital_dynamics.household_credit import HouseholdLoanService, Loan
from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import MonetarySimulation, Resident as PublicResident
from capital_dynamics.residents import Resident


class ScriptedRng:
    def __init__(self, draws=(), preferences=()):
        self.draws = iter(draws)
        self.preferences = iter(preferences)
        self.calls = []

    def rand(self):
        self.calls.append("rand")
        return next(self.draws)

    def uniform(self, low, high):
        self.calls.append(("uniform", low, high))
        return next(self.preferences)


class DemographicUnitTests(unittest.TestCase):
    def context(self):
        parent = Resident(0, 20, 8)
        first = Resident(1, 30, 2, parent_id=0)
        second = Resident(2, 70, 4, parent_id=0)
        ledger = DepositLedger({parent.account: 6, first.account: 0, second.account: 0,
                                GOV: 0, PRODUCER: 0})
        context = SimpleNamespace(
            population=[parent, first, second], next_id=3, accounts=ledger.accounts,
            flows=defaultdict(float), loans=[], bonds=[], public_assets=0,
            producer_assets=0, price=1, step_count=0,
            config=SimpleNamespace(birth_prob_max=1, collateral_recovery_haircut=1),
            rng=ScriptedRng(),
            death_probability=lambda age, funded=True: age / (2000 if funded else 1000),
            individual_death_probability=lambda person: .5 if person.person_id == 1 else 0,
            transfer=lambda payer, payee, amount, purpose:
                ledger.transfer(payer, payee, amount, purpose, step=1),
            bank_payment=lambda account, amount, purpose:
                ledger.debit(account, amount, BANK, purpose, step=1),
            log=lambda payer, payee, amount, purpose:
                ledger.record(payer, payee, amount, purpose, step=1),
        )
        context.resolve_loan = Mock(wraps=HouseholdLoanService(context).resolve_loan)
        return context, ledger

    def test_public_resident_import_retains_identity(self):
        self.assertIs(PublicResident, Resident)

    def test_initial_cohort_is_reproducible_detached_and_uses_independent_streams(self):
        config = MonetaryConfig(pop_size=3, initial_capacity=12)
        global_state = random.getstate()
        first = initial_population(config, 42)
        second = initial_population(config, 42)
        self.assertEqual(first, second)
        self.assertIsNot(first[0], second[0])
        self.assertEqual(first[0].age, random.Random(42).randint(1, 50))
        self.assertEqual(first[0].healthcare_preference, random.Random(43).uniform(.5, 1.5))
        self.assertEqual(first[0].school_years, min(12, max(0, first[0].age - 6)))
        self.assertEqual(sum(person.assets for person in first), 12)
        self.assertEqual(random.getstate(), global_state)

    def test_mortality_observations_do_not_mutate_cohort_or_draw_randomness(self):
        context, _ = self.context()
        before = deepcopy([asdict(person) for person in context.population])
        values = DemographicSystem(context).mortality_observations()
        self.assertAlmostEqual(values["Unfunded mortality"], .04)
        self.assertAlmostEqual(values["Public care mortality"], .02)
        self.assertAlmostEqual(values["Expected mortality"], .5 / 3)
        self.assertEqual([asdict(person) for person in context.population], before)
        self.assertFalse(context.rng.calls)

    def test_draw_order_is_deaths_then_survivor_births_with_preferences_only_for_newborns(self):
        context, ledger = self.context()
        # The middle resident dies. Only the first survivor gives birth.
        context.rng = ScriptedRng([.9, .1, .9, 0, .9], [1.25])
        parent = context.population[0]
        parent.skill = 5
        parent.work_experience = 10
        before_money = ledger.broad_money
        before_capital = sum(person.assets for person in context.population)
        DemographicSystem(context).advance()
        self.assertEqual(context.rng.calls, [
            "rand", "rand", "rand", "rand", ("uniform", .5, 1.5), "rand",
        ])
        self.assertEqual([person.person_id for person in context.population], [0, 2, 3])
        self.assertEqual([person.age for person in context.population], [21, 71, 0])
        self.assertEqual(context.flows["Deaths"], 1)
        self.assertEqual(context.flows["Observed mortality"], 1 / 3)
        self.assertAlmostEqual(context.flows["Expected mortality"], .5 / 3)
        child = context.population[-1]
        self.assertEqual(child.parent_id, parent.person_id)
        self.assertEqual(child.healthcare_preference, 1.25)
        self.assertEqual(child.skill, 1)
        self.assertEqual(child.work_experience, 0)
        self.assertEqual(child.assets, 4)
        self.assertEqual(context.accounts[child.account], 3)
        self.assertEqual(context.next_id, 4)
        self.assertEqual(ledger.broad_money, before_money)
        self.assertEqual(sum(person.assets for person in context.population) + context.public_assets,
                         before_capital)

    def test_debt_is_resolved_before_equal_division_of_cash_capital_and_bond_claims(self):
        context, ledger = self.context()
        parent, first, second = context.population
        loan = Loan(parent.person_id, 2, 1, 0, 0, 2)
        context.loans.append(loan)
        context.bonds.append(Bond(parent.account, 6, .03, 0, 5, arrears=3))
        DemographicSystem(context).settle_estates({parent.person_id})
        context.resolve_loan.assert_called_once_with(parent, loan, borrower_default=False)
        self.assertFalse(context.loans)
        self.assertNotIn(parent.account, context.accounts)
        self.assertEqual(context.accounts[first.account], 2)
        self.assertEqual(context.accounts[second.account], 2)
        self.assertEqual((first.assets, second.assets), (6, 8))
        self.assertEqual([(b.holder, b.principal, b.arrears) for b in context.bonds],
                         [(first.account, 3, 1.5), (second.account, 3, 1.5)])
        self.assertEqual(sum(b.principal + b.arrears for b in context.bonds), 9)
        self.assertEqual(ledger.broad_money, 4)
        self.assertEqual(parent.default_count, 0)
        self.assertEqual(context.flows["Defaulted loans"], 0)
        self.assertIn("principal repayment", ledger.transactions[0]["Purpose"])
        self.assertFalse(context.rng.calls)

    def test_simultaneous_deaths_do_not_leave_claims_with_a_deceased_heir(self):
        context, _ = self.context()
        parent, first, second = context.population
        context.bonds.append(Bond(parent.account, 6, .03, 0, 5, arrears=3))
        DemographicSystem(context).settle_estates({parent.person_id, first.person_id})
        self.assertEqual(context.population, [second])
        self.assertEqual(context.accounts[second.account], 6)
        self.assertEqual(second.assets, 12)
        self.assertEqual(context.public_assets, 2)
        self.assertEqual([(b.holder, b.principal, b.arrears) for b in context.bonds],
                         [(second.account, 6, 3)])

    def test_unclaimed_cash_and_capital_go_to_treasury_but_own_bonds_are_cancelled(self):
        context, ledger = self.context()
        parent, first, second = context.population
        first.parent_id = second.parent_id = None
        context.bonds.append(Bond(parent.account, 6, .03, 0, 5, arrears=3))
        DemographicSystem(context).settle_estates({parent.person_id})
        self.assertEqual(context.accounts[GOV], 6)
        self.assertEqual(context.public_assets, 8)
        self.assertEqual(context.flows["Estate revenue"], 6)
        self.assertEqual(context.flows["Estate debt cancellation"], 9)
        self.assertFalse(context.bonds)
        self.assertEqual(ledger.broad_money, 6)
        self.assertNotIn(parent.account, context.accounts)

    def test_extinction_draws_no_births_and_empty_cohort_does_not_draw_again(self):
        context, ledger = self.context()
        context.rng = ScriptedRng([0, 0, 0])
        context.individual_death_probability = lambda person: 1
        system = DemographicSystem(context)
        system.advance()
        self.assertFalse(context.population)
        self.assertEqual(context.flows["Observed mortality"], 1)
        self.assertEqual(context.public_assets, 14)
        self.assertEqual(ledger.broad_money, 6)
        self.assertEqual(context.rng.calls, ["rand"] * 3)
        system.advance()
        self.assertEqual(context.flows["Observed mortality"], 0)
        self.assertTrue(math.isnan(context.flows["Expected mortality"]))
        self.assertEqual(context.rng.calls, ["rand"] * 3)


class DemographicIntegrationTests(unittest.TestCase):
    def economy(self, seed):
        config = MonetaryConfig(
            pop_size=12, initial_money_per_person=20, initial_capacity=100,
            initial_bank_capital=20, lending_enabled=True, government_borrowing=True,
            monetary_financing=True, issuance_per_step=2,
            birth_prob_max=.2, death_base_prob=.08,
        )
        sim = MonetarySimulation(config, seed=seed)
        parent, first, second = sim.population[:3]
        parent.age = 40
        first.parent_id = second.parent_id = parent.person_id
        parent.last_repayment_income = 100
        parent.income_observed = True
        self.assertEqual(sim.originate_loan(parent, 2), 2)
        self.assertEqual(sim.sell_bond(parent.account, 3), 3)
        return sim

    def test_simulation_demographic_entry_points_delegate(self):
        sim = self.economy(42)
        with patch.object(sim.demography, "mortality_observations", return_value={"Risk": .1}) as delegate:
            self.assertEqual(sim.mortality_observations(), {"Risk": .1})
            delegate.assert_called_once_with()
        with patch.object(sim.demography, "settle_estates") as delegate:
            sim.settle_estates({0})
            delegate.assert_called_once_with({0})
        with patch.object(sim.demography, "advance") as delegate:
            sim.demographics()
            delegate.assert_called_once_with()

    def test_births_deaths_debt_and_inheritance_preserve_accounting_over_seeded_years(self):
        for seed in (0, 42, 123):
            with self.subTest(seed=seed):
                sim = self.economy(seed)
                for year in range(15):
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
                    self.assertEqual(
                        {person.account for person in sim.population},
                        {account for account in sim.accounts if account.startswith("Person ")})
                    ids = [person.person_id for person in sim.population]
                    self.assertEqual(len(ids), len(set(ids)))
                    self.assertTrue(all(balance >= -1e-8 for balance in sim.accounts.values()))
                self.assertGreater(sim.next_id, sim.config.pop_size)
                self.assertGreater(sum(row["Deaths"] for row in sim.history), 0)
