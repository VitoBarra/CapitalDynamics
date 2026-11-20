"""Interrupted years must not be treated as successfully closed accounts."""

from dataclasses import asdict
from functools import partial
import unittest
from unittest.mock import patch

from capital_dynamics.monetary import MonetaryConfig, MonetarySimulation


class SimulationFailureTests(unittest.TestCase):
    def economy(self):
        return MonetarySimulation(MonetaryConfig(pop_size=3))

    def test_failures_clear_in_step_and_block_resumption_and_policy_changes(self):
        for phase in ("advance_technology", "invest", "demographics", "record"):
            with self.subTest(phase=phase):
                sim = self.economy()
                error = RuntimeError("Injected annual failure")
                with patch.object(sim, phase, side_effect=error):
                    with self.assertRaises(RuntimeError) as raised:
                        sim.advance(2)
                self.assertIs(raised.exception, error)
                self.assertTrue(sim.failed)
                self.assertFalse(sim._in_step)
                self.assertEqual(sim.current_year, sim.step_count)
                before = dict(sim.accounts), asdict(sim.config), list(sim.history)
                for action in (sim.step, sim.advance, partial(sim.advance, 0),
                               partial(sim.update_policy, tau_max=.4)):
                    with self.assertRaisesRegex(RuntimeError, "Reset the scenario"):
                        action()
                    self.assertEqual((dict(sim.accounts), asdict(sim.config), list(sim.history)), before)

    def test_interruptions_also_quarantine_partial_updates(self):
        sim = self.economy()
        with patch.object(sim, "invest", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                sim.step()
        self.assertTrue(sim.failed)
        self.assertFalse(sim._in_step)

    def test_invalid_batch_input_does_not_quarantine_a_healthy_economy(self):
        sim = self.economy()
        with self.assertRaises(ValueError):
            sim.advance(-1)
        self.assertFalse(sim.failed)
        self.assertTrue(sim.step())
        self.assertFalse(sim.failed)

    def test_new_scenario_remains_usable_after_old_scenario_fails(self):
        old = self.economy()
        with patch.object(old, "invest", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                old.step()
        new = MonetarySimulation(old.config, seed=old.seed)
        self.assertFalse(new.failed)
        self.assertTrue(new.step())

    def test_extinction_is_not_a_failed_step(self):
        sim = self.economy()
        sim.population.clear()
        self.assertFalse(sim.step())
        self.assertFalse(sim.failed)
        self.assertFalse(sim._in_step)
