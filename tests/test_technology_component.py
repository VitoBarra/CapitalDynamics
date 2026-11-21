"""Frontier innovation is separate from phase scheduling and demographic RNG."""

from collections import defaultdict, deque
from dataclasses import dataclass, field, replace
import random
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from capital_dynamics.config import MonetaryConfig
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.technology import InnovationMarket, TechnologyContext, TechnologySystem


@dataclass(slots=True)
class StandaloneTechnologyContext:
    """An alternative host with only the declared sector dependencies."""

    config: MonetaryConfig
    market: InnovationMarket
    technology_index: float = 1.0
    technology_breakthroughs: int = 0
    step_count: int = 0
    technology_rng: random.Random = field(default_factory=lambda: random.Random(42))
    technology_events: deque[dict[str, str | int | float]] = field(
        default_factory=lambda: deque(maxlen=2))
    flows: dict[str, float | None] = field(default_factory=lambda: {"Research breakthroughs": 0})


class StandaloneInnovationMarket:
    """No production, credit, or coordinator interface is necessary."""

    def __init__(self):
        self.calls = 0

    def innovate(self) -> None:
        self.calls += 1


class TechnologyComponentTests(unittest.TestCase):
    def test_standalone_host_substitutes_for_the_full_simulation(self):
        market = StandaloneInnovationMarket()
        standalone = StandaloneTechnologyContext(
            MonetaryConfig(productivity_growth=.02, technology_breakthrough_probability=1,
                           technology_gain_min=.1, technology_gain_max=.1),
            market,
        )
        # This assignment also documents the structural contract for type checkers.
        context: TechnologyContext = standalone
        system = TechnologySystem(context)
        for _ in range(3):
            system.advance()
            standalone.step_count += 1
        self.assertAlmostEqual(standalone.technology_index, (1.02 * 1.1) ** 3)
        self.assertEqual(standalone.technology_breakthroughs, 3)
        self.assertEqual(market.calls, 3)
        self.assertEqual([event["Year"] for event in standalone.technology_events], [2, 3])
        self.assertAlmostEqual(standalone.flows["Productivity growth realized"], .122)
        self.assertAlmostEqual(system.effective_productivity,
                               standalone.config.productivity * standalone.technology_index)
        self.assertFalse(hasattr(standalone, "population"))
        self.assertFalse(hasattr(standalone, "accounts"))
        self.assertFalse(hasattr(standalone, "step"))

    def test_standalone_host_observes_replaced_policy_without_reconstruction(self):
        standalone = StandaloneTechnologyContext(
            MonetaryConfig(productivity_growth=.02, technology_breakthrough_probability=0),
            StandaloneInnovationMarket(),
        )
        system = TechnologySystem(standalone)
        before_rng = standalone.technology_rng.getstate()
        system.advance()
        standalone.config = replace(standalone.config, productivity_growth=.1)
        system.advance()
        self.assertAlmostEqual(standalone.technology_index, 1.02 * 1.1)
        self.assertEqual(standalone.technology_rng.getstate(), before_rng)
        self.assertFalse(standalone.technology_events)

    def context(self, **changes):
        config = replace(MonetaryConfig(productivity_growth=.02,
                                        technology_breakthrough_probability=0), **changes)
        context = SimpleNamespace(
            config=config, technology_index=2, technology_breakthroughs=0,
            technology_events=deque(maxlen=2), step_count=3, flows=defaultdict(float),
            technology_rng=Mock(), rng=Mock(), market=SimpleNamespace(innovate=Mock()),
        )
        context.technology_rng.random.return_value = .2
        context.technology_rng.uniform.return_value = .1
        return context

    def test_disabled_discoveries_apply_trend_without_consuming_frontier_draws(self):
        context = self.context()
        system = TechnologySystem(context)
        system.advance()
        self.assertAlmostEqual(context.technology_index, 2 * 1.02)
        self.assertAlmostEqual(system.effective_productivity, context.config.productivity * 2 * 1.02)
        self.assertFalse(context.technology_rng.mock_calls)
        self.assertFalse(context.rng.mock_calls)
        context.market.innovate.assert_called_once_with()
        self.assertFalse(context.technology_events)

    def test_frontier_discovery_compounds_before_market_innovation(self):
        context = self.context(technology_breakthrough_probability=1)
        expected_frontier = 2 * 1.02 * 1.1
        context.market.innovate.side_effect = lambda: self.assertAlmostEqual(
            context.technology_index, expected_frontier)
        TechnologySystem(context).advance()
        self.assertAlmostEqual(context.technology_index, expected_frontier)
        self.assertEqual(context.technology_breakthroughs, 1)
        self.assertEqual(list(context.technology_events), [
            {"Year": 4, "Source": "Frontier", "Technology productivity gain": .1},
        ])
        self.assertEqual(context.flows["Technology breakthrough event"], 1)
        context.technology_rng.uniform.assert_called_once_with(
            context.config.technology_gain_min, context.config.technology_gain_max)
        self.assertFalse(context.rng.mock_calls)

    def test_market_research_contributes_to_reported_total_growth(self):
        context = self.context()

        def research():
            context.technology_index *= 1.2
            context.flows["Research breakthroughs"] = 1

        context.market.innovate.side_effect = research
        TechnologySystem(context).advance()
        self.assertAlmostEqual(context.flows["Productivity growth realized"], 1.02 * 1.2 - 1)
        self.assertEqual(context.flows["Technology breakthrough event"], 1)
        self.assertEqual(context.flows["Technology productivity gain"], 0)

    def test_live_policy_and_event_retention_are_observed_without_caching(self):
        context = self.context(technology_breakthrough_probability=1)
        system = TechnologySystem(context)
        for _ in range(3):
            system.advance()
            context.step_count += 1
        self.assertEqual([event["Year"] for event in context.technology_events], [5, 6])
        self.assertEqual(context.technology_breakthroughs, 3)
        context.config = replace(context.config, productivity_growth=0,
                                 technology_breakthrough_probability=0)
        before = context.technology_index
        draws = list(context.technology_rng.mock_calls)
        system.advance()
        self.assertEqual(context.technology_index, before)
        self.assertEqual(context.technology_rng.mock_calls, draws)

    def test_simulation_entry_points_delegate(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        with patch.object(sim.technology, "advance") as delegate:
            sim.advance_technology()
            delegate.assert_called_once_with()
        with patch.object(TechnologySystem, "effective_productivity",
                          new_callable=PropertyMock, return_value=3) as delegate:
            self.assertEqual(sim.effective_productivity, 3)
            delegate.assert_called_once_with()

    def test_innovation_failure_retains_annual_quarantine(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        with patch.object(sim.market, "innovate", side_effect=RuntimeError("Innovation failure")):
            with self.assertRaisesRegex(RuntimeError, "Innovation failure"):
                sim.step()
        self.assertTrue(sim.failed)
        self.assertFalse(sim._in_step)
