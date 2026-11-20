"""Immutable scenario settings and validation, independent of simulation state.

Construction is intentionally permissive so callers can build candidate settings.
Validate at application boundaries before creating or updating an economy.
"""

from dataclasses import dataclass, fields
import math

from capital_dynamics.budget import ALLOCATION_FIELDS, validate_allocations


@dataclass(frozen=True)
class MonetaryConfig:
    # Monetary amounts are euros; capital and goods have separate real units.
    pop_size: int = 100
    initial_money_per_person: float = 1.0
    initial_capacity: float = 200.0
    tau_base: float = 0.0
    tau_max: float = 0.6
    tau_gamma: float = 2.0
    ubi_budget_fraction: float = 0.25
    pension_budget_fraction: float = 0.2
    healthcare_spending_fraction: float = 0.25
    investment_budget_fraction: float = 0.15
    education_budget_fraction: float = 0.10
    teacher_salary: float = 0.5
    students_per_teacher: float = 15.0
    education_cost_per_student: float = 0.1
    education_materials_fraction: float = 0.3
    school_skill_gain: float = 0.03
    university_enrollment_fraction: float = 0.3
    university_duration: int = 3
    university_skill_gain: float = 0.4
    retraining_participation: float = 0.3
    retraining_duration: int = 2
    retraining_skill_gain: float = 0.15
    skill_depreciation: float = 0.005
    work_skill_gain: float = 0.02
    work_technology_learning: float = 0.10
    skill_ceiling: float = 3.0
    skill_productivity_effect: float = 0.5
    skill_wage_premium: float = 0.4
    technology_skill_penalty: float = 0.2
    energy_supply: float = 30.0
    energy_supply_growth: float = 0.0
    energy_intensity: float = 0.25
    energy_base_price: float = 0.2
    energy_scarcity_response: float = 2.0
    energy_income_fraction: float = 0.8
    energy_shock_probability: float = 0.05
    energy_shock_severity: float = 0.5
    energy_shock_duration: int = 2
    retirement_age: int = 65
    pension_per_person: float = 0.02
    delta: float = 0.0005
    base_eff: float = 0.3
    investment_risk: float = 0.15
    failed_investment_loss: float = 0.1
    birth_prob_max: float = 0.03
    death_base_prob: float = 0.0002
    aging_risk_start: int = 50
    aging_risk_rate: float = 0.003
    mortality_doubling_years: float = 7.0
    healthcare_effectiveness: float = 10.0
    healthcare_response_rate: float = 0.1
    mortality_floor_fraction: float = 0.2
    healthcare_choice_mode: str = "Adaptive"
    private_healthcare_premium: float = 0.008
    private_healthcare_age_loading: float = 1.0
    private_healthcare_mortality_factor: float = 0.5
    private_healthcare_max_wealth_fraction: float = 0.2
    healthcare_choice_priority: float = 4.0
    initial_producer_money: float = 100.0
    initial_bank_capital: float = 20.0
    productivity: float = 2.0
    productivity_growth: float = 0.01
    technology_breakthrough_probability: float = 0.05
    technology_gain_min: float = 0.02
    technology_gain_max: float = 0.10
    firm_count: int = 5
    firm_productivity_dispersion: float = 0.15
    initial_demand_fraction: float = 0.65
    demand_adaptation: float = 0.4
    inventory_target: float = 0.15
    inventory_spoilage: float = 0.1
    price_competition: float = 2.0
    firm_markup: float = 0.1
    wage_inflation_indexation: float = 0.5
    wage_productivity_share: float = 0.5
    wage_bargaining_strength: float = 0.1
    target_unemployment: float = 0.06
    research_spending_fraction: float = 0.03
    research_effectiveness: float = 2.0
    technology_adoption_rate: float = 0.2
    research_adoption_effectiveness: float = 2.0
    firm_entry_fraction: float = 0.02
    firm_failure_years: int = 3
    business_lending: bool = False
    firm_credit_limit: float = 0.5
    firm_loan_term: int = 3
    consumption_fraction: float = 0.35
    wage_fraction: float = 0.5
    producer_dividend_fraction: float = 0.3
    private_investment_fraction: float = 0.05
    inflation_response: float = 0.1
    policy_rate: float = 0.02
    loan_spread: float = 0.03
    lending_enabled: bool = False
    loan_term: int = 10
    loan_demand: float = 0.1
    borrowing_limit: float = 1.0
    debt_service_limit: float = 0.35
    income_stress_fraction: float = 0.2
    loan_rate_stress: float = 0.02
    borrower_risk_spread: float = 0.03
    collateral_recovery_haircut: float = 0.25
    default_cooldown: int = 3
    capital_ratio: float = 0.1
    reserve_ratio: float = 0.1
    default_after: int = 3
    bank_dividend_fraction: float = 0.25
    government_borrowing: bool = False
    borrowing_target: float = 2.0
    debt_ceiling: float = 100.0
    bond_rate: float = 0.03
    bond_term: int = 10
    bond_purchase_fraction: float = 0.05
    bank_bond_fraction: float = 0.25
    sovereign_base_spread: float = 0.005
    sovereign_debt_sensitivity: float = 0.02
    sovereign_arrears_sensitivity: float = 0.1
    sovereign_default_penalty: float = 0.08
    sovereign_reputation_recovery: float = 0.1
    sovereign_risk_aversion: float = 5.0
    sovereign_exclusion_years: int = 3
    monetary_financing: bool = False
    issuance_per_step: float = 0.0
    money_cap: float = 0.0  # Zero disables the cap.
    money_cap_type: str = "Base money"
    index_pensions: bool = False


_FRACTION_FIELDS = frozenset({
    "consumption_fraction", "wage_fraction", "producer_dividend_fraction", "private_investment_fraction",
    "inflation_response", "loan_demand", "capital_ratio", "reserve_ratio", "bank_dividend_fraction",
    "bond_purchase_fraction", "bank_bond_fraction", "delta", "investment_risk",
    "failed_investment_loss", "death_base_prob", "birth_prob_max", "healthcare_response_rate",
    "mortality_floor_fraction", "private_healthcare_mortality_factor", "private_healthcare_max_wealth_fraction",
    "tau_base", "tau_max", "debt_service_limit", "income_stress_fraction", "collateral_recovery_haircut",
    "sovereign_reputation_recovery", "productivity_growth",
    "technology_breakthrough_probability", "technology_gain_min", "technology_gain_max",
    "firm_productivity_dispersion", "initial_demand_fraction", "demand_adaptation",
    "inventory_target", "inventory_spoilage", "wage_inflation_indexation", "wage_productivity_share",
    "wage_bargaining_strength", "target_unemployment", "research_spending_fraction",
    "technology_adoption_rate", "firm_entry_fraction", "education_materials_fraction",
    "school_skill_gain", "university_enrollment_fraction", "retraining_participation",
    "skill_depreciation", "technology_skill_penalty", "work_technology_learning",
    "energy_supply_growth", "energy_income_fraction", "energy_shock_probability", "energy_shock_severity",
})
_POSITIVE_FIELDS = frozenset({
    "pop_size", "loan_term", "bond_term", "default_after", "initial_money_per_person",
    "mortality_doubling_years", "tau_gamma", "firm_count", "firm_failure_years", "firm_loan_term",
    "university_duration", "retraining_duration", "teacher_salary", "students_per_teacher",
    "education_cost_per_student", "energy_base_price", "energy_shock_duration",
})


def validate_config(config: MonetaryConfig) -> None:
    """Reject invalid settings with field-specific errors before state changes."""
    if not isinstance(config, MonetaryConfig):
        raise ValueError("config must be a MonetaryConfig instance.")
    for field in fields(MonetaryConfig):
        name, value = field.name, getattr(config, field.name)
        expected = field.type
        if expected is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{name} must be true or false.")
        elif expected is str:
            if not isinstance(value, str):
                raise ValueError(f"{name} must be text.")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be numeric.")
            # Python integers are finite; avoid overflow converting large ones.
            if (isinstance(value, float) and not math.isfinite(value)) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number.")
            if expected is int and not isinstance(value, int):
                raise ValueError(f"{name} must be a whole number.")
            if name in _FRACTION_FIELDS and value > 1:
                raise ValueError(f"{name} must be between zero and one.")
            if name in _POSITIVE_FIELDS and value <= 0:
                raise ValueError(f"{name} must be positive.")
    if config.tau_base > config.tau_max:
        raise ValueError("The maximum tax rate must be at least the minimum tax rate.")
    if config.technology_gain_min > config.technology_gain_max:
        raise ValueError("The maximum technology gain must be at least the minimum gain.")
    if config.skill_ceiling < 1:
        raise ValueError("The skill ceiling must be at least the baseline skill of one.")
    if config.money_cap_type not in {"Base money", "Broad money"}:
        raise ValueError("Choose a valid money-cap regime.")
    if config.healthcare_choice_mode not in {"Adaptive", "Public only", "Private if affordable"}:
        raise ValueError("Choose a valid healthcare strategy.")
    validate_allocations([getattr(config, name) for name in ALLOCATION_FIELDS])
