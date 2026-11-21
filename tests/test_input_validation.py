"""Reject invalid public requests before economic or random state changes."""

from copy import deepcopy
from dataclasses import asdict
import unittest
from unittest.mock import patch

import numpy as np

from capital_dynamics.ledger import DepositLedger
from capital_dynamics.monetary import BANK, MonetaryConfig, MonetarySimulation
from capital_dynamics.validation import validate_amount, validate_count


INVALID_AMOUNTS = (-1, float("nan"), float("inf"), -float("inf"),
                   None, "1", True, False, [], {}, 10 ** 1000)
INVALID_COUNTS = (-1, 1.5, 2.0, None, "1", True, False, [], {}, float("nan"), float("inf"))


class ValidationTests(unittest.TestCase):
    def test_amounts_accept_real_numbers_including_numpy_scalars(self):
        for amount in (0, 1, .5, np.float64(.5), np.int64(1)):
            with self.subTest(amount=amount):
                validate_amount(amount)

    def test_huge_integer_amount_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Amount"):
            validate_amount(10 ** 1000)

    def test_invalid_amounts_raise_field_specific_value_error(self):
        for amount in INVALID_AMOUNTS:
            with self.subTest(amount=amount):
                with self.assertRaisesRegex(ValueError, "Requested amount"):
                    validate_amount(amount, "Requested amount")

    def test_rounding_tolerance_is_opt_in(self):
        with self.assertRaises(ValueError):
            validate_amount(-1e-10)
        validate_amount(-1e-10, tolerance=1e-9)
        with self.assertRaises(ValueError):
            validate_amount(-1e-8, tolerance=1e-9)

    def test_non_negative_counts_include_zero(self):
        for count in (0, 1, 10000):
            validate_count(count, "Count")

    def test_invalid_counts_raise_field_specific_value_error(self):
        for count in INVALID_COUNTS:
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "Count"):
                    validate_count(count, "Count")

    def test_maximum_count_is_inclusive(self):
        validate_count(10, "Count", maximum=10)
        with self.assertRaisesRegex(ValueError, "Count"):
            validate_count(11, "Count", maximum=10)


class SimulationControlValidationTests(unittest.TestCase):
    def test_invalid_seeds_are_rejected_before_random_initialization(self):
        for seed in (*INVALID_COUNTS, 2**32, 10 ** 1000):
            with self.subTest(seed=seed):
                with patch("capital_dynamics.monetary.np.random.RandomState") as random_state:
                    with self.assertRaisesRegex(ValueError, "seed"):
                        MonetarySimulation(seed=seed)
                    random_state.assert_not_called()

    def test_seed_boundaries_remain_supported(self):
        for seed in (0, 2**32 - 1):
            with self.subTest(seed=seed):
                first, second = MonetarySimulation(seed=seed), MonetarySimulation(seed=seed)
                first.advance(2)
                second.advance(2)
                self.assertEqual(list(first.history), list(second.history))

    def test_invalid_history_limits_are_rejected_before_random_initialization(self):
        for limit in (value for value in INVALID_COUNTS if value is not None):
            with self.subTest(limit=limit):
                with patch("capital_dynamics.monetary.np.random.RandomState") as random_state:
                    with self.assertRaisesRegex(ValueError, "history_limit"):
                        MonetarySimulation(history_limit=limit)
                    random_state.assert_not_called()

    def test_invalid_batch_sizes_do_not_advance_the_economy(self):
        sim = MonetarySimulation()
        for count in INVALID_COUNTS:
            with self.subTest(count=count):
                with patch.object(sim, "step") as step:
                    with self.assertRaisesRegex(ValueError, "steps"):
                        sim.advance(count)
                    step.assert_not_called()
        self.assertEqual(sim.step_count, 0)

    def test_zero_batch_size_is_a_noop(self):
        sim = MonetarySimulation()
        with patch.object(sim, "step") as step:
            self.assertIsNone(sim.advance(0))
            step.assert_not_called()
        self.assertEqual(len(sim.history), 1)

    def test_zero_history_limit_does_not_disable_simulation(self):
        sim = MonetarySimulation(history_limit=0)
        sim.advance(3)
        self.assertEqual(sim.step_count, 3)
        self.assertFalse(sim.history)
        self.assertFalse(sim.technology_events)

    def test_unbounded_history_remains_an_explicit_option(self):
        sim = MonetarySimulation(history_limit=None)
        sim.advance(3)
        self.assertEqual([row["Step"] for row in sim.history], [0, 1, 2, 3])
        self.assertIsNone(sim.history.maxlen)

    def test_journal_limits_reject_invalid_counts(self):
        for limit in (value for value in INVALID_COUNTS if value is not None):
            with self.subTest(limit=limit):
                with self.assertRaisesRegex(ValueError, "journal_limit"):
                    DepositLedger({"Person": 1}, journal_limit=limit)

    def test_unbounded_journal_remains_supported(self):
        ledger = DepositLedger({"Person": 1}, journal_limit=None)
        self.assertIsNone(ledger.transactions.maxlen)


class RequestValidationTests(unittest.TestCase):
    def economy(self):
        return MonetarySimulation(MonetaryConfig(pop_size=3, initial_money_per_person=10))

    def state(self, sim):
        return deepcopy({
            "accounts": sim.accounts, "reserves": sim.reserves, "flows": sim.flows,
            "transactions": list(sim.transactions), "history": list(sim.history),
            "loans": sim.loans, "firm_loans": sim.firm_loans, "bonds": sim.bonds,
            "firms": [asdict(firm) for firm in sim.market.firms],
            "energy": {
                key: value for key, value in vars(sim.energy).items()
                if key not in {"sim", "rng"}
            },
            "energy_rng": sim.energy.rng.getstate(),
        })

    def test_invalid_financial_requests_leave_state_unchanged(self):
        sim = self.economy()
        before = self.state(sim)
        operations = (
            lambda amount: sim.issue_money(amount),
            lambda amount: sim.originate_loan(sim.population[0], amount),
            lambda amount: sim.originate_firm_loan(sim.market.firms[0], amount),
            lambda amount: sim.sell_bond(BANK, amount),
        )
        for operation in operations:
            for amount in INVALID_AMOUNTS:
                with self.subTest(operation=operation, amount=amount):
                    with self.assertRaises(ValueError):
                        operation(amount)
                    self.assertEqual(self.state(sim), before)

    def test_invalid_purchase_offers_leave_market_and_ledger_unchanged(self):
        sim = self.economy()
        sim.goods_remaining = 10
        before = self.state(sim)
        first, second = sim.population[:2]
        for amount in INVALID_AMOUNTS:
            with self.subTest(amount=amount):
                with self.assertRaisesRegex(ValueError, "Goods purchase offers"):
                    sim.market.buy({first.account: 1, second.account: amount}, "Invalid purchase")
                self.assertEqual(self.state(sim), before)

    def test_unknown_purchase_account_is_rejected_before_market_mutation(self):
        sim = self.economy()
        sim.goods_remaining = 10
        before = self.state(sim)
        with self.assertRaises(KeyError):
            sim.market.buy({sim.population[0].account: 1, "Missing": 1}, "Invalid purchase")
        self.assertEqual(self.state(sim), before)

    def test_invalid_energy_plans_do_not_start_a_year_or_consume_a_shock(self):
        sim = self.economy()
        sim.energy.shock_pending = True
        before = self.state(sim)
        for amount in INVALID_AMOUNTS:
            with self.subTest(amount=amount):
                with self.assertRaisesRegex(ValueError, "Energy production plans"):
                    sim.energy.allocate({0: 1, 1: amount})
                self.assertEqual(self.state(sim), before)

    def test_invalid_energy_purchases_do_not_use_quotas_or_deposits(self):
        sim = self.economy()
        sim.energy.allocate({0: 10})
        before = self.state(sim)
        for amount in INVALID_AMOUNTS:
            with self.subTest(amount=amount):
                with self.assertRaisesRegex(ValueError, "Energy purchases"):
                    sim.energy.purchase(sim.market.firms[0], amount)
                    self.assertEqual(self.state(sim), before)

    def test_overflowing_energy_aggregates_are_rejected_before_mutation(self):
        for changes, plans in (
            ({}, {0: 1e308, 1: 1e308}),
            ({"energy_intensity": 10}, {0: 1e308}),
            ({"energy_supply": 1e308, "energy_supply_growth": 1}, {0: 1}),
        ):
            with self.subTest(changes=changes):
                sim = MonetarySimulation(MonetaryConfig(pop_size=3, **changes))
                sim.energy.shock_pending = True
                before = self.state(sim)
                with self.assertRaises(ValueError):
                    sim.energy.allocate(plans)
                self.assertEqual(self.state(sim), before)

    def test_overflowing_energy_supply_index_does_not_advance_randomness(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=3, energy_supply_growth=1))
        sim.energy.supply_index = 1e308
        before = self.state(sim)
        with self.assertRaisesRegex(ValueError, "Energy supply index"):
            sim.energy.allocate({0: 1})
        self.assertEqual(self.state(sim), before)

    def test_overflowing_energy_quotes_preserve_queued_random_and_active_shocks(self):
        for source in ("queued", "random", "active"):
            with self.subTest(source=source):
                config = MonetaryConfig(
                    pop_size=3, energy_base_price=1e308, energy_supply=20,
                    energy_supply_growth=.1, energy_shock_probability=1,
                )
                sim, control = MonetarySimulation(config), MonetarySimulation(config)
                for economy in (sim, control):
                    economy.energy.shock_pending = source == "queued"
                    economy.energy.shock_remaining = 2 if source == "active" else 0
                before = self.state(sim)
                with self.assertRaisesRegex(ValueError, "Energy price"):
                    sim.energy.allocate({0: 1000, 1: 2})
                self.assertEqual(self.state(sim), before)
                self.assertFalse(sim.failed)

                # A corrected retry must match an economy that never attempted
                # the rejected quote, including its next random shock draw.
                for economy in (sim, control):
                    economy.update_policy(energy_base_price=.2)
                    economy.energy.allocate({0: 1000, 1: 2})
                self.assertEqual(self.state(sim), self.state(control))

    def test_energy_quote_arithmetic_overflow_becomes_value_error_without_mutation(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=3, energy_scarcity_response=10 ** 1000,
            energy_shock_probability=1,
        ))
        before = self.state(sim)
        with self.assertRaisesRegex(ValueError, "Energy allocation values"):
            sim.energy.allocate({0: 1000})
        self.assertEqual(self.state(sim), before)

    def test_large_finite_energy_quote_is_not_rejected_when_scarcity_is_zero(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=3, energy_base_price=1e308))
        sim.energy.allocate({0: 1})
        self.assertEqual(sim.energy.price, 1e308)
        self.assertEqual(sim.energy.quotas[0], .25)

    def test_overflowing_energy_bill_does_not_deliver_energy_or_mutate_accounts(self):
        sim = MonetarySimulation(MonetaryConfig(
            pop_size=3, energy_supply=10, energy_intensity=1,
            energy_base_price=1e308, energy_scarcity_response=0,
        ))
        sim.energy.allocate({0: 3})
        before = self.state(sim)
        with self.assertRaises(ValueError):
            sim.energy.purchase(sim.market.firms[0], 3)
        self.assertEqual(self.state(sim), before)

    def test_overflowing_total_offers_are_rejected_before_market_mutation(self):
        sim = self.economy()
        first, second = sim.population[:2]
        sim.accounts[first.account] = sim.accounts[second.account] = 1e308
        sim.goods_remaining = 10
        before = self.state(sim)
        with self.assertRaisesRegex(ValueError, "Total goods purchase offers"):
            sim.market.buy({first.account: 1e308, second.account: 1e308}, "Overflow")
        self.assertEqual(self.state(sim), before)
