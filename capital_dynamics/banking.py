"""Bank valuation, prudential lending capacity, and dividend distributions.

Loan origination/servicing remain in their credit components; sovereign debt
policy remains in ``sovereign.py``. This component reads live loans, bonds,
reserves, and deposit liabilities instead of caching a second balance sheet.
Dividend credits use the existing ledger. Callers serialize mutations using
the coordinator's batch lock.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from typing import TYPE_CHECKING, Protocol

from capital_dynamics.accounts import BANK
from capital_dynamics.bank_policy import (
    BankLimits, BankPosition, dividend_room, lending_room, money_headroom,
)

if TYPE_CHECKING:
    from capital_dynamics.bonds import Bond
    from capital_dynamics.business_credit import FirmLoan
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.household_credit import Loan
    from capital_dynamics.ledger import DepositLedger
    from capital_dynamics.residents import Resident


class BankingContext(Protocol):
    """Live bank observations and dividend credits, without sector orchestration.

    Valuations are supplied by the host; loan and bond lists must remain live.
    Dividend credits create deposits against equity, never additional reserves.
    The host supplies validated settings and serializes financial workflows.
    """

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def loans(self) -> Sequence[Loan]: ...

    @property
    def firm_loans(self) -> Sequence[FirmLoan]: ...

    @property
    def bonds(self) -> Sequence[Bond]: ...

    @property
    def reserves(self) -> float: ...

    @property
    def broad_money(self) -> float: ...

    @property
    def ledger(self) -> DepositLedger: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def step_count(self) -> int: ...

    def sovereign_spread(self) -> float: ...

    def bond_values(self, bond: Bond, *, required_yield: float) -> tuple[float, float]: ...


class BankingSystem:
    def __init__(self, sim: BankingContext):
        self.sim: BankingContext = sim
        self._credit_batch_position: BankPosition | None = None

    def begin_credit_batch(self) -> None:
        """Snapshot bank capacity for a serial sequence of deposit-creating loans."""
        if self._credit_batch_position is not None:
            raise RuntimeError("A bank credit batch is already active.")
        self._credit_batch_position = self._position()

    def end_credit_batch(self) -> None:
        self._credit_batch_position = None

    def record_credit_created(self, amount: float) -> None:
        """Advance the batch position after a loan creates matching deposits."""
        position = self._credit_batch_position
        if position is None:
            return
        self._credit_batch_position = BankPosition(
            position.prudential_equity,
            position.risk_assets + amount,
            position.reserves,
            position.broad_money + amount,
        )

    @property
    def bank_loans(self) -> list["Loan | FirmLoan"]:
        return [*self.sim.loans, *self.sim.firm_loans]

    @property
    def capped_supply(self) -> float:
        sim = self.sim
        return sim.reserves if sim.config.money_cap_type == "Base money" else sim.broad_money

    def money_room(self) -> float:
        sim = self.sim
        return money_headroom(self.capped_supply, sim.config.money_cap)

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

    def _position(self) -> BankPosition:
        """Collect fresh facts once per decision; never cache live contracts."""
        sim = self.sim
        risk_assets = sum(x.principal + x.arrears for x in self.bank_loans) + sum(
            x.principal for x in sim.bonds if x.holder == BANK)
        return BankPosition(self.prudential_equity, risk_assets, sim.reserves, sim.broad_money)

    def _limits(self) -> BankLimits:
        config = self.sim.config
        return BankLimits(config.capital_ratio, config.reserve_ratio,
                          config.money_cap if config.money_cap_type == "Broad money" else 0)

    def credit_room(self) -> float:
        """All loans and bank-held bonds carry 100% risk weight in this model."""
        position = self._credit_batch_position
        if position is None:
            position = self._position()
        return lending_room(position, self._limits())

    def distribute_dividends(self) -> None:
        sim = self.sim
        dividends = dividend_room(
            self._position(), self._limits(),
            retained_capital=sim.config.initial_bank_capital,
            fraction=sim.config.bank_dividend_fraction,
        )
        for person in sim.population:
            sim.ledger.credit(person.account, dividends / len(sim.population), BANK,
                              "Bank distribution creates deposits against bank equity",
                              step=sim.step_count + 1)
            person.income_received += dividends / len(sim.population)
            person.bank_distribution_received += dividends / len(sim.population)
        sim.flows["Bank distributions"] = dividends
