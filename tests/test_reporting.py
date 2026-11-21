"""Read-only reporting contracts and compatibility with simulation entry points."""

from copy import deepcopy
from dataclasses import asdict, replace
import pickle
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from capital_dynamics import accounts, reporting
from capital_dynamics.exports import contract_rows, scenario_settings
from capital_dynamics.education import EDUCATION
from capital_dynamics.energy import ENERGY
from capital_dynamics.firms import HOLDING
from capital_dynamics.monetary import BANK, GOV, HEALTH, PRODUCER, Loan, MonetaryConfig, MonetarySimulation


class ReportingTests(unittest.TestCase):
    def economy(self, **changes):
        config = MonetaryConfig(
            pop_size=8, birth_prob_max=0, death_base_prob=0, aging_risk_rate=0,
            lending_enabled=True, business_lending=True, government_borrowing=True,
            monetary_financing=True, issuance_per_step=2,
        )
        return MonetarySimulation(replace(config, **changes))

    def state(self, sim):
        """Include economic state, retained observations, and every random stream."""
        return pickle.dumps({
            "config": asdict(sim.config), "step": sim.step_count, "in_step": sim._in_step,
            "accounts": sim.accounts, "reserves": sim.reserves, "flows": sim.flows,
            "population": [asdict(person) for person in sim.population],
            "loans": sim.loans, "firm_loans": sim.firm_loans, "bonds": sim.bonds,
            "firms": [asdict(firm) for firm in sim.market.firms],
            "price": sim.price, "trade_price": sim.trade_price,
            "public_assets": sim.public_assets, "producer_assets": sim.producer_assets,
            "history": list(sim.history), "transactions": list(sim.transactions),
            "policy_changes": list(sim.policy_changes),
            "technology_events": list(sim.technology_events),
            "sovereign_events": list(sim.sovereign_events),
            "firm_events": sim.market.events, "education_events": list(sim.education.events),
            "energy_events": list(sim.energy.events),
            "rng": sim.rng.get_state(), "technology_rng": sim.technology_rng.getstate(),
            "firm_rng": sim.market.rng.getstate(), "education_rng": sim.education.rng.getstate(),
            "energy_rng": sim.energy.rng.getstate(),
        })

    def test_institutional_account_names_preserve_existing_imports(self):
        self.assertEqual((GOV, PRODUCER, HEALTH, BANK, EDUCATION, ENERGY),
                         (accounts.GOV, accounts.PRODUCER, accounts.HEALTH,
                          accounts.BANK, accounts.EDUCATION, accounts.ENERGY))
        self.assertEqual(HOLDING, accounts.PRODUCER)

    def test_reporting_does_not_mutate_state_or_consume_randomness(self):
        sim = self.economy()
        sim.advance(3)
        original = self.state(sim)
        for report in (
            lambda: reporting.snapshot(sim),
            lambda: reporting.balance_sheets(sim),
            lambda: reporting.person_rows(sim),
            lambda: reporting.living_standards(sim.population, sim.trade_price),
            lambda: contract_rows(sim),
            lambda: scenario_settings(sim),
        ):
            with self.subTest(report=report):
                first = report()
                self.assertEqual(report(), first)
                self.assertEqual(self.state(sim), original)

    def test_aggregated_household_wealth_matches_individual_calculation(self):
        sim = self.economy()
        sim.advance(4)
        self.assertEqual(
            reporting.net_wealth_by_person(sim),
            [sim.net_wealth(person) for person in sim.population],
        )

    def test_extra_reporting_does_not_change_subsequent_simulation(self):
        sim, control = self.economy(), self.economy()
        for _ in range(5):
            reporting.snapshot(sim)
            reporting.balance_sheets(sim)
            reporting.person_rows(sim)
            sim.living_standards()
            sim.advance()
            control.advance()
        self.assertEqual(self.state(sim), self.state(control))

    def test_simulation_methods_delegate_to_reporting(self):
        sim = self.economy()
        for method in ("balance_sheets", "person_rows", "living_standards"):
            with self.subTest(method=method):
                with patch.object(reporting, method, return_value={"Report": method}) as report:
                    self.assertEqual(getattr(sim, method)(), {"Report": method})
                    if method == "living_standards":
                        report.assert_called_once_with(sim.population, sim.trade_price, observed=True)
                    else:
                        report.assert_called_once_with(sim)

    def test_unobserved_income_flag_is_forwarded(self):
        sim = self.economy()
        with patch.object(reporting, "living_standards", return_value={}) as report:
            sim.living_standards(observed=False)
        report.assert_called_once_with(sim.population, sim.trade_price, observed=False)

    def test_record_is_the_explicit_history_write_boundary(self):
        sim = self.economy()
        history = list(sim.history)
        observation = reporting.snapshot(sim)
        self.assertEqual(list(sim.history), history)
        with patch.object(reporting, "snapshot", return_value=observation) as report:
            sim.record()
            report.assert_called_once_with(sim)
        self.assertEqual(list(sim.history), history + [observation])

    def test_record_preserves_history_retention_limit(self):
        sim = MonetarySimulation(history_limit=2)
        sim.advance(3)
        self.assertEqual([row["Step"] for row in sim.history], [2, 3])
        sim.record()
        self.assertEqual([row["Step"] for row in sim.history], [3, 3])

    def test_returned_reports_are_detached_from_state_and_other_reports(self):
        sim = self.economy()
        sim.advance()
        before = self.state(sim)
        observation = reporting.snapshot(sim)
        residents = reporting.person_rows(sim)
        sectors = reporting.balance_sheets(sim)
        observation["Tax revenue"] = -123
        residents[0]["Money"] = -123
        sectors[0]["Assets"] = -123
        self.assertEqual(self.state(sim), before)
        self.assertNotEqual(reporting.snapshot(sim)["Tax revenue"], -123)
        self.assertNotEqual(reporting.person_rows(sim)[0]["Money"], -123)
        self.assertNotEqual(reporting.balance_sheets(sim)[0]["Assets"], -123)

    def test_snapshot_reuses_existing_history_schema_and_values(self):
        sim = self.economy()
        for _ in range(3):
            self.assertEqual(reporting.snapshot(sim), sim.history[-1])
            self.assertEqual(list(reporting.snapshot(sim)), list(sim.history[-1]))
            sim.advance()

    def test_negative_net_wealth_does_not_get_clipped_into_a_gini(self):
        sim = self.economy()
        person = sim.population[0]
        person.assets = 0
        sim.accounts[person.account] = 0
        sim.loans.append(Loan(person.person_id, 1, 1, 0, 0, 1))
        observation = reporting.snapshot(sim)
        self.assertIsNone(observation["Gini"])
        self.assertEqual(reporting.person_rows(sim)[0]["Net wealth"], -1)

    def test_no_sales_or_debt_are_missing_observations_not_fake_ratios(self):
        row = reporting.snapshot(self.economy())
        for metric in ("Market concentration", "Average bond price", "Goods demand coverage"):
            with self.subTest(metric=metric):
                self.assertIsNone(row[metric])

    def test_inactive_firms_remain_in_balance_sheets(self):
        sim = self.economy()
        firm = sim.market.firms[0]
        firm.active = False
        self.assertIn(firm.account, [row["Sector"] for row in reporting.balance_sheets(sim)])
        self.assertEqual(reporting.snapshot(sim)["Active firms"], sim.config.firm_count - 1)

    def test_no_active_firms_have_zero_adopted_productivity(self):
        sim = self.economy()
        for firm in sim.market.firms:
            firm.active = False
        row = reporting.snapshot(sim)
        self.assertEqual(row["Active firms"], 0)
        self.assertEqual(row["Adopted worker productivity"], 0)
        self.assertIsNone(row["Market concentration"])

    def test_empty_population_reports_without_division_by_zero(self):
        sim = self.economy()
        sim.update_policy(death_base_prob=1, mortality_floor_fraction=1,
                          healthcare_choice_mode="Public only")
        sim.advance()
        self.assertFalse(sim.population)
        self.assertEqual(reporting.person_rows(sim), [])
        self.assertEqual(reporting.snapshot(sim)["Population"], 0)
        self.assertEqual(reporting.snapshot(sim)["Gini"], 0)
        self.assertTrue(reporting.balance_sheets(sim))
        self.assertEqual(sim.history[-1]["Income observation population"], 8)
        self.assertEqual(sim.living_standards()["Income observation population"], 0)

    def test_person_export_values_net_wealth_once_per_resident(self):
        sim = self.economy()
        with patch.object(sim, "net_wealth", wraps=sim.net_wealth) as net_wealth:
            rows = reporting.person_rows(sim)
        self.assertEqual(net_wealth.call_count, len(sim.population))
        for row in rows:
            self.assertEqual(row["Real net wealth"], row["Net wealth"] / sim.price)

    def test_sector_net_worth_reconciles_after_reporting_extraction(self):
        sim = self.economy()
        sim.advance(5)
        rows = reporting.balance_sheets(sim)
        self.assertAlmostEqual(sum(row["Net worth"] for row in rows), sim.real_asset_value)
        self.assertEqual(list(rows[0]), ["Sector", "Assets", "Liabilities", "Net worth"])


class LivingStandardsReportTests(unittest.TestCase):
    def person(self, **changes):
        fields = dict(age=30, income_received=10, tax_paid=1, interest_paid=1,
                      income=10, pension_received=0, consumption_paid=4, consumption_units=2)
        return SimpleNamespace(**{**fields, **changes})

    def test_cash_flow_statistics_need_no_simulation(self):
        population = [
            self.person(age=50, income=20),
            self.person(age=70, income_received=6, pension_received=5),
        ]
        before = deepcopy([vars(person) for person in population])
        row = reporting.living_standards(population, 2)
        self.assertEqual(row["Median disposable income"], 6)
        self.assertEqual(row["Median real disposable income"], 3)
        self.assertEqual(row["Consumption per person"], 4)
        self.assertEqual(row["Real consumption per person"], 2)
        self.assertEqual(row["Pension replacement ratio"], .25)
        self.assertEqual([vars(person) for person in population], before)

    def test_unobserved_population_is_not_reported_as_zero_income(self):
        row = reporting.living_standards([self.person()], 1, observed=False)
        self.assertEqual(row["Income observation population"], 0)
        self.assertTrue(all(value is None for key, value in row.items()
                            if key != "Income observation population"))

    def test_empty_population_and_unobserved_population_have_same_schema(self):
        self.assertEqual(reporting.living_standards([], 1),
                         reporting.living_standards([self.person()], 1, observed=False))

    def test_non_positive_median_does_not_produce_low_income_threshold(self):
        row = reporting.living_standards([self.person(income_received=0)], 1)
        self.assertEqual(row["Non-positive income share"], 1)
        self.assertIsNone(row["Low-income threshold"])
        self.assertIsNone(row["Relative low-income share"])
