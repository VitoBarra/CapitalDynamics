"""Read-only projections of economic state for history, dashboards, and exports.

Reports return fresh dictionaries; only the simulation decides when to persist
an observation. Callers must serialize reads with simulation updates.
"""

from typing import Any, TYPE_CHECKING

import numpy as np

from capital_dynamics.accounts import BANK, EDUCATION, ENERGY, GOV, HEALTH, PRODUCER
from capital_dynamics.calibration import RELATIVE_LOW_INCOME_FRACTION
from capital_dynamics.economics import gini_coefficient

if TYPE_CHECKING:
    from collections.abc import Sequence

    from capital_dynamics.monetary import MonetarySimulation, Resident


EPS = 1e-9


def living_standards(
    population: "Sequence[Resident]", trade_price: float, *, observed: bool = True,
) -> dict[str, Any]:
    """Annual personal cash-flow proxies, evaluated before deaths and births.

    Loans, principal repayments, asset sales, inheritances and revaluations
    are not income. There is no household pooling/equivalence scale.
    """
    names = ("Median disposable income", "Median real disposable income",
             "Relative low-income share", "Low-income threshold", "Non-positive income share",
             "Consumption per person", "Real consumption per person", "Pension replacement ratio")
    if not observed or not population:
        return {**dict.fromkeys(names, None), "Income observation population": 0}
    incomes = [p.income_received - p.tax_paid - p.interest_paid for p in population]
    median = float(np.median(incomes))
    threshold = RELATIVE_LOW_INCOME_FRACTION * median if median > 0 else None
    pension_cohort = [p.pension_received for p in population if 65 <= p.age <= 74]
    wage_cohort = [p.income for p in population if 50 <= p.age <= 59 and p.income > 0]
    replacement = float(np.median(pension_cohort) / np.median(wage_cohort)) if pension_cohort and wage_cohort else None
    count = len(population)
    consumption = sum(p.consumption_paid for p in population) / count
    return {
        "Median disposable income": median,
        "Median real disposable income": median / trade_price,
        "Relative low-income share": sum(income < threshold for income in incomes) / count if threshold is not None else None,
        "Low-income threshold": threshold,
        "Non-positive income share": sum(income <= 0 for income in incomes) / count,
        "Consumption per person": consumption,
        "Real consumption per person": sum(p.consumption_units for p in population) / count,
        "Pension replacement ratio": replacement,
        "Income observation population": count,
    }


def balance_sheets(sim: "MonetarySimulation") -> list[dict[str, Any]]:
    """Value real and financial assets without modifying contracts or balances."""
    household_assets = sum(sim.accounts[p.account] + p.assets * sim.price + sim.bond_assets(p) for p in sim.population)
    household_debt = sum(sim.debt(p) for p in sim.population)
    required_yield = sim.config.bond_rate + sim.sovereign_spread()
    producer_bonds = sum(sum(sim.bond_values(b, required_yield=required_yield))
                         for b in sim.bonds if b.holder == PRODUCER)
    bank_assets = sim.reserves + sum(x.principal + x.arrears for x in sim.bank_loans) + sum(
        sum(sim.bond_values(b, required_yield=required_yield)) for b in sim.bonds if b.holder == BANK)
    rows = [
        ("Households", household_assets, household_debt),
        (GOV, sim.accounts[GOV] + sim.public_assets * sim.price, sim.government_market_debt),
        (PRODUCER, sim.accounts[PRODUCER] + producer_bonds + sim.producer_assets * sim.price, 0),
        (HEALTH, sim.accounts[HEALTH], 0),
        (EDUCATION, sim.accounts[EDUCATION], 0),
        (ENERGY, sim.accounts[ENERGY], 0),
        (BANK, bank_assets, sim.broad_money),
        ("Monetary authority", 0, sim.reserves),
    ]
    rows.extend((f.account, sim.accounts[f.account] + f.inventory * f.price,
                 sum(x.principal + x.arrears for x in sim.firm_loans if x.borrower == f.firm_id))
                for f in sim.market.firms)
    return [{"Sector": name, "Assets": assets, "Liabilities": liabilities, "Net worth": assets - liabilities}
            for name, assets, liabilities in rows]


def _person_row(sim: "MonetarySimulation", person: "Resident") -> dict[str, Any]:
    net_wealth = sim.net_wealth(person)
    return {
        "Person": person.person_id, "Age": person.age, "Parent": person.parent_id,
        "Employer": person.employer, "Employed": person.employer is not None,
        "Goods consumed": person.consumption_units,
        "Skill": person.skill, "Technology familiarity": person.technology_skill, "School years": person.school_years,
        "Work experience": person.work_experience,
        "Education track": person.education_track, "University progress": person.university_progress,
        "University completed": person.university_completed, "Training progress": person.training_progress,
        "Employment sector": "Education" if person.education_teacher else ("Goods" if person.employer is not None else "None"),
        "Money": sim.accounts[person.account], "Real productive assets": person.assets,
        "Bonds": sim.bond_assets(person), "Debt": sim.debt(person), "Net wealth": net_wealth,
        "Bond face value": sum(b.principal for b in sim.bonds if b.holder == person.account),
        "Bond interest arrears": sum(b.arrears for b in sim.bonds if b.holder == person.account),
        "Real net wealth": net_wealth / sim.price,
        "UBI": person.ubi_received, "Pension": person.pension_received, "Healthcare": person.healthcare_choice,
        "Wages": person.income, "Health preference": person.healthcare_preference,
        "Disposable income": person.last_disposable_income if person.income_observed else None,
        "Income received": person.income_received, "Wealth tax paid": person.tax_paid, "Loan interest paid": person.interest_paid,
        "Consumption": person.consumption_paid, "Verified repayment income": sim.verified_income(person),
        "Borrower risk score": sim.borrower_risk(person), "Default count": person.default_count,
        "Private premium": person.healthcare_premium, "Death probability": sim.individual_death_probability(person),
    }


def person_rows(sim: "MonetarySimulation") -> list[dict[str, Any]]:
    """Return resident export rows in population order."""
    return [_person_row(sim, person) for person in sim.population]


def net_wealth_by_person(sim: "MonetarySimulation") -> list[float]:
    """Value all households with one pass over live loans and bonds."""
    debt_by_person: dict[int, float] = {}
    for loan in sim.loans:
        amount = loan.principal + loan.arrears
        debt_by_person[loan.borrower] = debt_by_person.get(loan.borrower, 0.0) + amount
    required_yield = sim.config.bond_rate + sim.sovereign_spread()
    bonds_by_holder: dict[str, float] = {}
    for bond in sim.bonds:
        value = sum(sim.bond_values(bond, required_yield=required_yield))
        bonds_by_holder[bond.holder] = bonds_by_holder.get(bond.holder, 0.0) + value
    wealth = [
        sim.accounts[person.account] + person.assets * sim.price
        + bonds_by_holder.get(person.account, 0.0) - debt_by_person.get(person.person_id, 0.0)
        for person in sim.population
    ]
    return wealth


def snapshot(sim: "MonetarySimulation") -> dict[str, Any]:
    """Build an observation without appending it to history or drawing randomness."""
    wealth = net_wealth_by_person(sim)
    total_wealth = sum(wealth)
    output_value = sim.reference_nominal_output if sim.step_count else 0.0
    supply_value = sim.flows["Goods supply value"]
    active = sim.market.active
    total_sales = sum(f.sales for f in active)
    concentration = sum((f.sales / total_sales) ** 2 for f in active) if total_sales > EPS else None
    # Conventional Gini is not bounded with negative net wealth; report it
    # only for non-negative distributions rather than silently clipping debt.
    gini = gini_coefficient(wealth) if all(x >= 0 for x in wealth) else None
    government_debt = sim.government_debt
    government_market_debt = sim.government_market_debt
    spread = sim.sovereign_spread()
    return {
        "Step": sim.step_count, "Population": len(sim.population), "Net wealth": total_wealth,
        "Real net wealth": total_wealth / sim.price, "Productive capacity": sim.capacity, "Output": sim.output,
        "Worker productivity": sim.effective_productivity, "Technology index": sim.technology_index,
        "Technology breakthroughs": sim.technology_breakthroughs,
        "Active firms": len(active), "Inventory value": sim.market.inventory_value,
        "Market concentration": concentration,
        "Adopted worker productivity": (sum(sim.config.productivity * f.productivity_factor * f.technology
                                           for f in active) / len(active) if active else 0.0),
        "Price level": sim.price, "Inflation": sim.inflation, "Base money": sim.reserves, "Broad money": sim.broad_money,
        "Desired goods spending": sim.nominal_demand, "Output at trade prices": output_value,
        "Goods demand coverage": sim.nominal_demand / supply_value if supply_value > EPS else None,
        "Unsold goods": sim.goods_remaining,
        "Government money": sim.accounts[GOV], "Government debt": government_debt,
        "Education sector money": sim.accounts[EDUCATION],
        "Energy sector money": sim.accounts[ENERGY], "Energy price": sim.energy.price,
        "Government market debt": government_market_debt, "Government arrears": sim.government_arrears,
        "Sovereign spread": spread, "New bond yield": sim.config.bond_rate + spread,
        "Sovereign defaults": sim.sovereign_default_count, "Sovereign market access": sim.sovereign_market_access,
        "Sovereign reputation penalty": sim.reputation_spread,
        "Average bond price": government_market_debt / government_debt if government_debt > EPS else None,
        "Bank equity": sim.bank_equity, "Prudential bank equity": sim.prudential_equity,
        "Unpaid loan interest": sim.unpaid_interest,
        "Outstanding loans": sum(x.principal + x.arrears for x in sim.loans),
        "Business loans": sum(x.principal + x.arrears for x in sim.firm_loans),
        "Gini": gini, "Policy budget": sim.policy_budget, "Healthcare sector money": sim.accounts[HEALTH],
        **{f"{k} spent": v for k, v in sim.spent.items()},
        **{f"{name} allocation fraction": share for name, share in zip(sim.budget_allocations, sim.shares)},
        **{f"{k} allocated": v for k, v in sim.budget_allocations.items()}, **sim.flows,
    }
