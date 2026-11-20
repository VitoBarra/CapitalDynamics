"""Overlapping runners must never mutate the same annual state."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from configparser import ConfigParser
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

from capital_dynamics.monetary import MonetaryConfig, MonetarySimulation


class SimulationConcurrencyTests(unittest.TestCase):
    def test_streamlit_serializes_session_callbacks_and_dashboard_reads(self):
        # This boolean section also uses valid INI syntax; no TOML dependency
        # is needed on Python 3.10.
        path = Path(__file__).resolve().parents[1] / ".streamlit" / "config.toml"
        options = ConfigParser(interpolation=None)
        options.read(path, encoding="utf-8")
        self.assertFalse(options.getboolean("runner", "fastReruns"))

    def test_overlapping_step_and_batch_match_a_sequential_run(self):
        cfg = MonetaryConfig(pop_size=60, death_base_prob=.1, lending_enabled=True,
                             business_lending=True, government_borrowing=True)
        sim = MonetarySimulation(cfg)
        expected = MonetarySimulation(cfg)
        expected.advance(21)
        in_investment, release = Event(), Event()
        original = sim.invest

        def blocked_investment():
            if not in_investment.is_set():
                in_investment.set()
                if not release.wait(10):
                    raise RuntimeError("Test did not release investment")
            original()

        with ThreadPoolExecutor(2) as pool:
            with patch.object(sim, "invest", side_effect=blocked_investment):
                batch = pool.submit(sim.advance, 20)
                try:
                    self.assertTrue(in_investment.wait(10))
                    single = pool.submit(sim.step)
                    # Without synchronization this step races through mortality
                    # while the first run still holds references to residents.
                    with self.assertRaises(TimeoutError):
                        single.result(timeout=.1)
                finally:
                    release.set()
                batch.result(timeout=30)
                self.assertTrue(single.result(timeout=30))

        self.assertEqual(list(sim.history), list(expected.history))
        self.assertEqual(sim.accounts, expected.accounts)
        self.assertEqual(sim.person_rows(), expected.person_rows())

    def test_policy_change_waits_for_a_complete_batch(self):
        sim = MonetarySimulation()
        started, release = Event(), Event()
        original = sim.invest

        def blocked_investment():
            started.set()
            if not release.wait(10):
                raise RuntimeError("Test did not release investment")
            original()

        with ThreadPoolExecutor(2) as pool:
            with patch.object(sim, "invest", side_effect=blocked_investment):
                batch = pool.submit(sim.advance, 2)
                try:
                    self.assertTrue(started.wait(10))
                    change = pool.submit(sim.update_policy, tau_max=.4)
                    with self.assertRaises(TimeoutError):
                        change.result(timeout=.1)
                    self.assertEqual(sim.config.tau_max, .6)
                finally:
                    release.set()
                batch.result(timeout=30)
                self.assertTrue(change.result(timeout=30))

        self.assertEqual(sim.policy_changes[-1]["Effective step"], 3)

    def test_mortality_cannot_remove_accounts_during_another_runs_investment(self):
        sim = MonetarySimulation(MonetaryConfig(
            death_base_prob=1, mortality_floor_fraction=1,
            healthcare_choice_mode="Public only", birth_prob_max=0))
        investing, release = Event(), Event()
        original = sim.originate_loan

        def blocked_origination(person, requested):
            # invest() has already captured its adult residents at this point.
            if not investing.is_set():
                investing.set()
                if not release.wait(10):
                    raise RuntimeError("Test did not release loan origination")
            return original(person, requested)

        with ThreadPoolExecutor(2) as pool:
            with patch.object(sim, "originate_loan", side_effect=blocked_origination):
                first = pool.submit(sim.step)
                try:
                    self.assertTrue(investing.wait(10))
                    second = pool.submit(sim.step)
                    with self.assertRaises(TimeoutError):
                        second.result(timeout=.1)
                finally:
                    release.set()
                self.assertTrue(first.result(timeout=30))
                self.assertFalse(second.result(timeout=30))

        self.assertFalse(sim.population)
        self.assertFalse(any(account.startswith("Person ") for account in sim.accounts))
        self.assertEqual(sim.step_count, 1)
        self.assertAlmostEqual(sim.flows["Money balance error"], 0)
