"""Bank valuation, prudential lending capacity, and dividend distributions.

Loan origination/servicing remain in their credit components; sovereign debt
policy remains in ``sovereign.py``. This component reads live loans, bonds,
reserves, and deposit liabilities instead of caching a second balance sheet.
Dividend credits use the existing ledger. Callers serialize mutations using
the coordinator's batch lock.
"""

import math
from typing import TYPE_CHECKING

from capital_dynamics.accounts import BANK

if TYPE_CHECKING:
    from capital_dynamics.business_credit import FirmLoan
    from capital_dynamics.household_credit import Loan
    from capital_dynamics.monetary import MonetarySimulation

EPS = 1e-9


class BankingSystem:
    def __init__(self, sim: "MonetarySimulation"):
        self.sim = sim

    @property
    def bank_loans(self) -> list["Loan | FirmLoan"]:
        return [*self.sim.loans, *self.sim.firm_loans]

    @property
    def capped_supply(self) -> float:
        sim = self.sim
        return sim.reserves if sim.config.money_cap_type == "Base money" else sim.broad_money

    def money_room(self) -> float:
        sim = self.sim
        if not sim.config.money_cap:
            return math.inf
        return max(0, sim.config.money_cap - self.capped_supply)

    @property
    def bank_equity(self) -> float:
        sim = self.sim
        required_yield = sim.config.bond_rate + sim.sovereign_spread()
        return sim.reserves + sum(x.principal + x.arrears for x in self.bank_loans) + sum(
            sum(sim.bond_values(x, required_yield=required_yield)) for x in sim.bonds if x.holder == BANK) - sim.broad_money

    @property
    def unpaid_interest(self) -> float:
        return sum(loan.arrears for loan in self.bank_loans)

    @property
    def prudential_equity(self) -> float:
        """Exclude uncollected interest and unrealized gains; retain bond losses."""
        sim = self.sim
        required_yield = sim.config.bond_rate + sim.sovereign_spread()
        return (sim.reserves + sum(loan.principal for loan in self.bank_loans)
                + sum(min(b.principal, sim.bond_values(b, required_yield=required_yield)[0])
                      for b in sim.bonds if b.holder == BANK)
                - sim.broad_money)

    @property
    def bank_bond_valuation_reserve(self) -> float:
        sim = self.sim
        required_yield = sim.config.bond_rate + sim.sovereign_spread()
        return sum(max(0, b.principal - sim.bond_values(b, required_yield=required_yield)[0])
                   for b in sim.bonds if b.holder == BANK)

    def credit_room(self) -> float:
        """All loans and bank-held bonds carry 100% risk weight in this model."""
        sim = self.sim
        if self.prudential_equity <= EPS:
            return 0.0
        risk_assets = sum(x.principal + x.arrears for x in self.bank_loans) + sum(
            x.principal for x in sim.bonds if x.holder == BANK)
        capital = self.prudential_equity / sim.config.capital_ratio - risk_assets if sim.config.capital_ratio else math.inf
        liquidity = sim.reserves / sim.config.reserve_ratio - sim.broad_money if sim.config.reserve_ratio else math.inf
        cap = self.money_room() if sim.config.money_cap_type == "Broad money" else math.inf
        return max(0, min(capital, liquidity, cap))

    def distribute_dividends(self) -> None:
        sim = self.sim
        excess = max(0, self.prudential_equity - sim.config.initial_bank_capital)
        dividends = excess * sim.config.bank_dividend_fraction
        # Distributions cannot leave the bank below capital or reserve constraints.
        risk = sum(x.principal + x.arrears for x in self.bank_loans) + sum(b.principal for b in sim.bonds if b.holder == BANK)
        dividends = min(dividends, max(0, self.prudential_equity - risk * sim.config.capital_ratio))
        if sim.config.reserve_ratio:
            dividends = min(dividends, max(0, sim.reserves / sim.config.reserve_ratio - sim.broad_money))
        if sim.config.money_cap_type == "Broad money":
            dividends = min(dividends, self.money_room())
        for person in sim.population:
            sim.ledger.credit(person.account, dividends / len(sim.population), BANK,
                              "Bank distribution creates deposits against bank equity",
                              step=sim.step_count + 1)
            person.income_received += dividends / len(sim.population)
            person.bank_distribution_received += dividends / len(sim.population)
        sim.flows["Bank distributions"] = dividends
