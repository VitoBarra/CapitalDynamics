"""Static substitution witnesses; checked by mypy, not executed as unit tests.

Implementation bodies are checked only for explicitly configured source modules.
Other imported member types still participate in protocol compatibility.
"""

from capital_dynamics.banking import BankingContext
from capital_dynamics.business_credit import BusinessCreditContext
from capital_dynamics.demography import DemographicContext
from capital_dynamics.education import AdoptedTechnology, EducationContext, EducationMarket, EducationSystem
from capital_dynamics.energy import EnergyBuyer, EnergyContext, EnergySystem
from capital_dynamics.firms import Firm, FirmContext, FirmMarket, ProductionEnergy, WorkerSkills
from capital_dynamics.fiscal import FiscalContext
from capital_dynamics.healthcare import HealthcareContext
from capital_dynamics.household_credit import HouseholdCreditContext
from capital_dynamics.households import HouseholdGoodsMarket, HouseholdSpendingContext
from capital_dynamics.monetary import MonetarySimulation
from capital_dynamics.reconciliation import FinancialBalances, reconcile_financial_flows
from capital_dynamics.sovereign import SovereignContext
from capital_dynamics.technology import InnovationMarket, TechnologyContext
from test_banking import BankContext
from test_education_contract import EducationHost
from test_firm_contract import FirmHost
from test_fiscal_credit_contracts import BusinessHost, FiscalHost
from test_household_credit_contract import HouseholdCreditHost
from test_population_contracts import DemographicHost, HealthcareHost
from test_sovereign_contract import TreasuryHost
from test_spending_energy_contracts import EnergyHost, SpendingHost
from test_technology_component import StandaloneTechnologyContext


def production_banking(sim: MonetarySimulation) -> BankingContext:
    return sim


def production_business_credit(sim: MonetarySimulation) -> BusinessCreditContext:
    return sim


def production_demographics(sim: MonetarySimulation) -> DemographicContext:
    return sim


def production_education(sim: MonetarySimulation) -> EducationContext:
    return sim


def production_energy(sim: MonetarySimulation) -> EnergyContext:
    return sim


def production_firms(sim: MonetarySimulation) -> FirmContext:
    return sim


def production_fiscal(sim: MonetarySimulation) -> FiscalContext:
    return sim


def production_healthcare(sim: MonetarySimulation) -> HealthcareContext:
    return sim


def production_household_credit(sim: MonetarySimulation) -> HouseholdCreditContext:
    return sim


def production_spending(sim: MonetarySimulation) -> HouseholdSpendingContext:
    return sim


def production_sovereign(sim: MonetarySimulation) -> SovereignContext:
    return sim


def production_technology(sim: MonetarySimulation) -> TechnologyContext:
    return sim


def banking(host: BankContext) -> BankingContext:
    return host


def business_credit(host: BusinessHost) -> BusinessCreditContext:
    return host


def demographics(host: DemographicHost) -> DemographicContext:
    return host


def education(host: EducationHost) -> EducationContext:
    return host


def energy(host: EnergyHost) -> EnergyContext:
    return host


def firms(host: FirmHost) -> FirmContext:
    return host


def fiscal(host: FiscalHost) -> FiscalContext:
    return host


def healthcare(host: HealthcareHost) -> HealthcareContext:
    return host


def household_credit(host: HouseholdCreditHost) -> HouseholdCreditContext:
    return host


def spending(host: SpendingHost) -> HouseholdSpendingContext:
    return host


def sovereign(host: TreasuryHost) -> SovereignContext:
    return host


def technology(host: StandaloneTechnologyContext) -> TechnologyContext:
    return host


def market_collaborators(market: FirmMarket) -> tuple[
    EducationMarket, HouseholdGoodsMarket, InnovationMarket,
]:
    return market, market, market


def energy_collaborator(energy: EnergySystem) -> ProductionEnergy:
    return energy


def skills_collaborator(education: EducationSystem) -> WorkerSkills:
    return education


def firm_observations(firm: Firm) -> tuple[EnergyBuyer, AdoptedTechnology]:
    return firm, firm


def standalone_composition(host: FirmHost) -> tuple[EnergyContext, BusinessCreditContext]:
    return host, host


def production_reconciliation(
    sim: MonetarySimulation, opening: FinancialBalances, closing: FinancialBalances,
) -> dict[str, float]:
    return reconcile_financial_flows(opening, closing, sim.flows, sim.spent)
