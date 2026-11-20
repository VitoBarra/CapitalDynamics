"""Export schemas and isolation can be tested without loading the dashboard."""

from dataclasses import asdict
import json
import unittest

from capital_dynamics.calibration import RETRIEVED_ON
from capital_dynamics.exports import contract_rows, scenario_settings
from capital_dynamics.monetary import Bond, Loan, MonetaryConfig, MonetarySimulation
from capital_dynamics.firms import FirmLoan


class ExportTests(unittest.TestCase):
    def economy(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=3))
        sim.loans.append(Loan(0, 1, .2, .05, 1, 6))
        sim.bonds.append(Bond(sim.population[0].account, 2, .03, 1, 11))
        sim.firm_loans.append(FirmLoan(0, 3, 1, .05, 1, 4))
        sim.update_policy(tau_max=.4)
        sim.market.event("Entry", sim.market.firms[0], Funding=1)
        return sim

    def test_contract_schema_preserves_dataclass_fields(self):
        sim = self.economy()
        self.assertEqual(contract_rows(sim), {
            "loans": [asdict(sim.loans[0])],
            "bonds": [asdict(sim.bonds[0])],
            "business_loans": [asdict(sim.firm_loans[0])],
        })

    def test_scenario_schema_and_strict_json_serialization(self):
        sim = self.economy()
        payload = scenario_settings(sim)
        expected_keys = {
            "model", "currency", "calibration_status", "reference_snapshot", "seed",
            "initial_parameters", "current_parameters", "policy_changes",
            "sovereign_events", "sovereign_default_pending", "sovereign_reputation_penalty",
            "loans", "bonds", "business_loans", "technology_events", "technology_index",
            "technology_breakthroughs", "firms", "firm_events", "education_events",
            "education_training_demand", "energy_events", "energy_supply_index",
            "energy_shock_pending", "energy_shock_remaining",
        }
        self.assertEqual(set(payload), expected_keys)
        self.assertEqual(payload["model"], "capital-dynamics")
        self.assertEqual(payload["currency"], "EUR")
        self.assertEqual(payload["reference_snapshot"], RETRIEVED_ON)
        self.assertEqual(payload["initial_parameters"], asdict(sim.initial_config))
        self.assertEqual(payload["current_parameters"], asdict(sim.config))
        self.assertEqual(payload["firms"], sim.market.rows())
        self.assertEqual(json.loads(json.dumps(payload, allow_nan=False)), payload)

    def test_nested_exports_are_detached_from_model_and_each_other(self):
        sim = self.economy()
        original = scenario_settings(sim)
        changed = scenario_settings(sim)
        changed["policy_changes"][0]["Changes"]["tau_max"] = 999
        changed["firm_events"][0]["Funding"] = 999
        changed["loans"][0]["principal"] = 999
        changed["firms"][0]["inventory"] = 999
        changed["current_parameters"]["tau_max"] = 999
        self.assertEqual(scenario_settings(sim), original)
        contracts = contract_rows(sim)
        contracts["bonds"][0]["principal"] = 999
        self.assertEqual(sim.bonds[0].principal, 2)

    def test_empty_contracts_and_events_are_lists(self):
        payload = scenario_settings(MonetarySimulation(MonetaryConfig(pop_size=1)))
        for name in ("loans", "bonds", "business_loans", "firm_events",
                     "education_events", "energy_events", "policy_changes"):
            self.assertEqual(payload[name], [])

    def test_firm_event_journal_retains_latest_thousand_in_order(self):
        sim = MonetarySimulation(MonetaryConfig(pop_size=1))
        firm = sim.market.firms[0]
        for sequence in range(1005):
            sim.market.event("Entry", firm, Sequence=sequence)
        events = scenario_settings(sim)["firm_events"]
        self.assertEqual(len(events), 1000)
        self.assertEqual([event["Sequence"] for event in events], list(range(5, 1005)))
