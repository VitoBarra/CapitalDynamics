"""Configuration contracts, independent validation and policy atomicity."""

from dataclasses import FrozenInstanceError, fields, replace
import unittest

from capital_dynamics.config import MonetaryConfig, validate_config
from capital_dynamics.monetary import MonetaryConfig as LegacyMonetaryConfig
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.monetary import validate_config as legacy_validate_config


class ConfigTests(unittest.TestCase):
    def test_existing_imports_remain_compatible(self):
        self.assertIs(LegacyMonetaryConfig, MonetaryConfig)
        self.assertIs(legacy_validate_config, validate_config)

    def test_default_config_is_valid_and_immutable(self):
        config = MonetaryConfig()
        validate_config(config)
        with self.assertRaises(FrozenInstanceError):
            config.pop_size = 10

    def test_every_field_rejects_invalid_types(self):
        config = MonetaryConfig()
        for field in fields(config):
            invalid = ([0, 1, None, "false"] if field.type is bool else
                       [0, False, None, [], {}] if field.type is str else
                       [True, False, None, "1", [], {}])
            for value in invalid:
                with self.subTest(field=field.name, value=value):
                    with self.assertRaisesRegex(ValueError, field.name):
                        validate_config(replace(config, **{field.name: value}))

    def test_numeric_fields_reject_negative_and_nonfinite_values(self):
        config = MonetaryConfig()
        for field in fields(config):
            if field.type not in (int, float):
                continue
            for value in (-1, float("nan"), float("inf"), -float("inf")):
                with self.subTest(field=field.name, value=value):
                    with self.assertRaisesRegex(ValueError, field.name):
                        validate_config(replace(config, **{field.name: value}))

    def test_integer_fields_reject_fractional_and_integral_floats(self):
        config = MonetaryConfig()
        for field in fields(config):
            if field.type is int:
                for value in (1.5, 2.0):
                    with self.subTest(field=field.name, value=value):
                        with self.assertRaisesRegex(ValueError, field.name):
                            validate_config(replace(config, **{field.name: value}))

    def test_constraints_between_fields(self):
        for changes in (
            {"tau_base": .5, "tau_max": .4},
            {"technology_gain_min": .5, "technology_gain_max": .4},
            {"skill_ceiling": .5},
            {"ubi_budget_fraction": 1},
            {"money_cap_type": "invalid"},
            {"healthcare_choice_mode": "invalid"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    validate_config(replace(MonetaryConfig(), **changes))

    def test_invalid_config_objects_are_rejected_including_falsey_ones(self):
        for value in ({}, [], False, 0, "invalid"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "MonetaryConfig"):
                    validate_config(value)
                with self.assertRaisesRegex(ValueError, "MonetaryConfig"):
                    MonetarySimulation(value)

    def test_rejected_policy_preserves_configuration_and_state(self):
        sim = MonetarySimulation()
        original = sim.config
        accounts = dict(sim.accounts)
        wages = [firm.wage for firm in sim.market.firms]
        for changes in (
            {"policy_rate": float("nan")},
            {"money_cap": .01, "wage_fraction": .1},
            {"money_cap_type": []},
            {"pop_size": 10},
            {"unknown": 1},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    sim.update_policy(**changes)
                self.assertIs(sim.config, original)
                self.assertEqual(sim.accounts, accounts)
                self.assertEqual([firm.wage for firm in sim.market.firms], wages)
                self.assertFalse(sim.policy_changes)

    def test_cap_validation_uses_candidate_regime(self):
        sim = MonetarySimulation()
        cap = (sim.reserves + sim.broad_money) / 2
        self.assertTrue(sim.update_policy(money_cap=cap, money_cap_type="Broad money"))
        original = sim.config
        with self.assertRaises(ValueError):
            sim.update_policy(money_cap_type="Base money")
        self.assertIs(sim.config, original)

    def test_noop_policy_does_not_record_change(self):
        sim = MonetarySimulation()
        self.assertFalse(sim.update_policy(policy_rate=sim.config.policy_rate))
        self.assertFalse(sim.policy_changes)
