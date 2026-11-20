from dataclasses import FrozenInstanceError, asdict, replace
import unittest

from capital_dynamics.config import MonetaryConfig
from capital_dynamics.credit import BorrowerState, loan_quote, risk_score
from capital_dynamics.monetary import MonetarySimulation


class UnderwritingTests(unittest.TestCase):
    def setUp(self):
        self.config = MonetaryConfig(lending_enabled=True)
        self.borrower = BorrowerState(
            age=30, fulltime_student=False, repayment_income=100,
            debt=0, borrowing_room=10, scheduled_service=0,
            default_count=0, last_default_year=None, troubled=False,
        )

    def test_observations_are_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.borrower.debt = 1

    def test_risk_components_have_explicit_weights(self):
        capacity = 100 * (1 - self.config.income_stress_fraction) * self.config.debt_service_limit
        cases = (
            ({}, 0),
            ({"debt": 10, "borrowing_room": 0}, .5),
            ({"scheduled_service": capacity}, .3),
            ({"default_count": 3}, .2),
            ({"debt": 10, "borrowing_room": 0, "scheduled_service": capacity,
              "default_count": 3}, 1),
        )
        for changes, expected in cases:
            with self.subTest(changes=changes):
                self.assertAlmostEqual(risk_score(replace(self.borrower, **changes), self.config), expected)

    def test_no_income_handles_zero_and_positive_commitments(self):
        borrower = replace(self.borrower, repayment_income=0)
        self.assertEqual(risk_score(borrower, self.config), 0)
        self.assertAlmostEqual(risk_score(replace(borrower, scheduled_service=1), self.config), .3)
        self.assertEqual(loan_quote(borrower, self.config, year=1)[0], 0)

    def test_burden_and_default_history_are_capped(self):
        borrower = replace(self.borrower, scheduled_service=1000, default_count=100)
        self.assertAlmostEqual(risk_score(borrower, self.config), .5)

    def test_age_and_student_eligibility_boundaries(self):
        for age, student, eligible in (
            (17, False, False), (18, False, True),
            (self.config.retirement_age - 1, False, True),
            (self.config.retirement_age, False, False), (30, True, False),
        ):
            with self.subTest(age=age, student=student):
                borrower = replace(self.borrower, age=age, fulltime_student=student)
                self.assertEqual(loan_quote(borrower, self.config, year=1)[0] > 0, eligible)

    def test_rejection_does_not_hide_risk_or_rate(self):
        borrower = replace(self.borrower, default_count=2)
        expected = loan_quote(borrower, self.config, year=1)
        for rejected, config in (
            (replace(borrower, troubled=True), self.config),
            (replace(borrower, last_default_year=1), self.config),
            (borrower, replace(self.config, lending_enabled=False)),
        ):
            with self.subTest(borrower=rejected, config=config):
                room, rate, score = loan_quote(rejected, config, year=1)
                self.assertEqual(room, 0)
                self.assertEqual((rate, score), expected[1:])

    def test_cooldown_is_inclusive_and_year_zero_is_not_missing(self):
        borrower = replace(self.borrower, last_default_year=0)
        config = replace(self.config, default_cooldown=3)
        self.assertEqual(loan_quote(borrower, config, year=3)[0], 0)
        self.assertGreater(loan_quote(borrower, config, year=4)[0], 0)

    def test_room_is_limited_by_collateral(self):
        self.assertEqual(loan_quote(self.borrower, self.config, year=1)[0], 10)
        borrower = replace(self.borrower, borrowing_room=0)
        self.assertEqual(loan_quote(borrower, self.config, year=1)[0], 0)

    def test_room_accounts_for_stressed_income_and_existing_service(self):
        borrower = replace(self.borrower, repayment_income=1, borrowing_room=100, scheduled_service=.1)
        room, rate, score = loan_quote(borrower, self.config, year=1)
        capacity = (1 - self.config.income_stress_fraction) * self.config.debt_service_limit - .1
        self.assertAlmostEqual(room, capacity / (1 / self.config.loan_term + rate + self.config.loan_rate_stress))
        self.assertAlmostEqual(rate, self.config.policy_rate + self.config.loan_spread
                               + self.config.borrower_risk_spread * score)
        borrower = replace(borrower, scheduled_service=100)
        self.assertEqual(loan_quote(borrower, self.config, year=1)[0], 0)

    def test_quotes_leave_input_observations_unchanged(self):
        before = asdict(self.borrower), asdict(self.config)
        first = loan_quote(self.borrower, self.config, year=1)
        self.assertEqual(loan_quote(self.borrower, self.config, year=1), first)
        self.assertEqual((asdict(self.borrower), asdict(self.config)), before)


class UnderwritingIntegrationTests(unittest.TestCase):
    def test_bank_limits_remain_separate_from_borrower_underwriting(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=1, lending_enabled=True, initial_bank_capital=0,
        ))
        person = sim.population[0]
        person.age = 30
        person.income = 100
        self.assertGreater(sim.loan_quote(person)[0], 0)
        self.assertEqual(sim.credit_room(), 0)
        before = dict(sim.accounts), list(sim.transactions)
        self.assertEqual(sim.originate_loan(person, 1), 0)
        self.assertEqual((dict(sim.accounts), list(sim.transactions)), before)
        self.assertFalse(sim.loans)

    def test_simulation_collects_income_and_contract_state_without_side_effects(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=2, lending_enabled=True))
        person, other = sim.population
        person.age = other.age = 30
        person.income = other.income = 100
        sim.originate_loan(person, 1)
        rng_before = sim.rng.get_state()
        before = (dict(sim.accounts), list(sim.transactions),
                  [asdict(loan) for loan in sim.loans], asdict(person),
                  sim.technology_rng.getstate())
        first = sim.loan_quote(person)
        self.assertEqual(sim.borrower_risk(person), first[2])
        self.assertEqual(sim.loan_quote(person), first)
        after = (dict(sim.accounts), list(sim.transactions),
                 [asdict(loan) for loan in sim.loans], asdict(person),
                 sim.technology_rng.getstate())
        self.assertEqual(after, before)
        rng_after = sim.rng.get_state()
        self.assertEqual(rng_after[0], rng_before[0])
        self.assertEqual(rng_after[1].tolist(), rng_before[1].tolist())
        self.assertEqual(rng_after[2:], rng_before[2:])

        # Another resident's arrears must not exclude this borrower.
        sim.loans[0].arrears = 1
        self.assertEqual(sim.loan_quote(person)[0], 0)
        self.assertGreater(sim.loan_quote(other)[0], 0)
        sim.loans[0].arrears = 0
        sim.loans[0].missed = 1
        self.assertEqual(sim.loan_quote(person)[0], 0)

    def test_observed_repayment_income_takes_precedence_over_wages(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1, lending_enabled=True))
        person = sim.population[0]
        person.age = 30
        person.income = 100
        self.assertGreater(sim.loan_quote(person)[0], 0)
        person.income_observed = True
        person.last_repayment_income = 0
        self.assertEqual(sim.loan_quote(person)[0], 0)
