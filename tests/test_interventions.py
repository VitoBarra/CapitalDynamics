"""Interventions share batch synchronization and failed-run quarantine."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event
import unittest
from unittest.mock import patch

from capital_dynamics.monetary import MonetaryConfig, MonetarySimulation


class InterventionTests(unittest.TestCase):
    def economy(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=3, initial_money_per_person=10))
        sim.sell_bond(sim.population[0].account, 1)
        return sim

    def test_queue_and_cancel_are_idempotent_and_do_not_consume_randomness(self):
        sim = self.economy()
        before = (dict(sim.accounts), list(sim.history), list(sim.transactions), sim.energy.rng.getstate())
        for _ in range(2):
            sim.request_government_default()
            sim.request_energy_shock()
            self.assertTrue(sim.sovereign_default_pending)
            self.assertTrue(sim.energy.shock_pending)
        for _ in range(2):
            sim.cancel_government_default()
            sim.cancel_energy_shock()
            self.assertFalse(sim.sovereign_default_pending)
            self.assertFalse(sim.energy.shock_pending)
        self.assertEqual((dict(sim.accounts), list(sim.history), list(sim.transactions),
                          sim.energy.rng.getstate()), before)

    def test_cancelling_queued_energy_does_not_end_an_active_shock(self):
        sim = self.economy()
        sim.energy.shock_remaining = 2
        sim.request_energy_shock()
        sim.cancel_energy_shock()
        self.assertEqual(sim.energy.shock_remaining, 2)

    def test_failed_economy_rejects_all_interventions(self):
        sim = self.economy()
        with patch.object(sim, "invest", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                sim.step()
        for method in (sim.request_government_default, sim.cancel_government_default,
                       sim.request_energy_shock, sim.cancel_energy_shock):
            with self.subTest(method=method.__name__):
                before = sim.sovereign_default_pending, sim.energy.shock_pending
                with self.assertRaisesRegex(RuntimeError, "Reset the scenario"):
                    method()
                self.assertEqual((sim.sovereign_default_pending, sim.energy.shock_pending), before)

    def test_interventions_wait_for_complete_batch(self):
        for method in ("request_government_default", "cancel_government_default",
                       "request_energy_shock", "cancel_energy_shock"):
            with self.subTest(method=method):
                sim = self.economy()
                started, release = Event(), Event()
                original = sim.invest

                def blocked_investment(original=original, started=started, release=release):
                    started.set()
                    if not release.wait(10):
                        raise RuntimeError("Test did not release investment")
                    original()

                with ThreadPoolExecutor(2) as pool:
                    with patch.object(sim, "invest", side_effect=blocked_investment):
                        batch = pool.submit(sim.advance, 2)
                        try:
                            self.assertTrue(started.wait(10))
                            intervention = pool.submit(getattr(sim, method))
                            with self.assertRaises(TimeoutError):
                                intervention.result(timeout=.1)
                        finally:
                            release.set()
                        batch.result(timeout=30)
                        intervention.result(timeout=30)
                self.assertEqual(sim.step_count, 2)
                self.assertEqual(sim.sovereign_default_pending, method == "request_government_default")
                self.assertEqual(sim.energy.shock_pending, method == "request_energy_shock")
