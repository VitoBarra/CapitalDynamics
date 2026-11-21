"""Government borrowing, debt service, and default accounting.

Like the other sector components, this service operates on the coordinator's
live accounts and contracts. It owns sovereign workflows, not a second copy of
financial state. Callers serialize mutations using the simulation's batch lock.
Pure contract valuation remains in ``bonds.py``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, MutableMapping, Sequence
import math
from typing import TYPE_CHECKING, Protocol

from capital_dynamics.accounts import BANK, GOV
from capital_dynamics.bonds import Bond
from capital_dynamics.validation import validate_amount

if TYPE_CHECKING:
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.ledger import DepositLedger
    from capital_dynamics.residents import Resident

EPS = 1e-9


class SovereignContext(Protocol):
    """Treasury contracts, observations, and financing operations.

    Bank purchases create deposits; household purchases transfer existing ones.
    Bank repayments destroy deposits, while repudiation is strictly non-cash.
    The host supplies valuation, bank capacity, issuance limits, validated
    settings, and serialization; no production or annual-scheduler API is needed.
    """

    bonds: list[Bond]
    reputation_spread: float
    sovereign_default_pending: bool
    sovereign_default_count: int
    last_sovereign_default_year: int | None

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def current_year(self) -> int: ...

    @property
    def step_count(self) -> int: ...

    @property
    def reference_nominal_output(self) -> float: ...

    @property
    def accounts(self) -> Mapping[str, float]: ...

    @property
    def ledger(self) -> DepositLedger: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def sovereign_events(self) -> deque[dict[str, int | float]]: ...

    def credit_room(self) -> float: ...

    def issue_money(self, amount: float) -> float: ...

    def bond_values(self, bond: Bond, *, required_yield: float) -> tuple[float, float]: ...

    def bank_payment(self, account: str, amount: float, purpose: str) -> float: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None: ...


class SovereignDebtService:
    def __init__(self, sim: SovereignContext):
        self.sim: SovereignContext = sim

    @property
    def debt(self) -> float:
        """Contractual principal plus accrued unpaid interest, not market value."""
        return sum(b.principal + b.arrears for b in self.sim.bonds)

    def obligations(self, year: int) -> float:
        return sum(b.arrears + (b.principal if b.maturity <= year else 0) for b in self.sim.bonds)

    @property
    def market_debt(self) -> float:
        sim = self.sim
        required_yield = sim.config.bond_rate + self.spread()
        return sum(sum(sim.bond_values(b, required_yield=required_yield)) for b in sim.bonds)

    @property
    def market_access(self) -> bool:
        sim = self.sim
        return (sim.last_sovereign_default_year is None
                or sim.current_year - sim.last_sovereign_default_year > sim.config.sovereign_exclusion_years)

    def spread(self, additional_debt: float = 0.0) -> float:
        """Illustrative risk premium, capped at 50 percentage points, not a PD."""
        sim = self.sim
        # Explicit output state avoids history writes changing market prices.
        debt = self.debt + additional_debt
        ratio = min(10, debt / max(sim.reference_nominal_output, EPS))
        arrears_share = self.obligations(sim.current_year) / debt if debt > EPS else 0.0
        return min(.5, sim.config.sovereign_base_spread + sim.config.sovereign_debt_sensitivity * ratio
                   + sim.config.sovereign_arrears_sensitivity * arrears_share + sim.reputation_spread)

    def begin_year(self) -> None:
        sim = self.sim
        sim.reputation_spread *= 1 - sim.config.sovereign_reputation_recovery
        if sim.sovereign_default_pending:
            self.execute_default()

    def sell_bond(self, holder: str, requested: float, *, refinance: bool = False) -> float:
        sim = self.sim
        validate_amount(requested, "Bond purchases")
        if not self.market_access:
            return 0.0
        year = sim.step_count + 1
        headroom = max(0, sim.config.debt_ceiling - self.debt)
        rollover = sum(b.principal for b in sim.bonds if b.maturity <= year) if refinance else 0.0
        amount = min(requested, headroom + rollover, sim.credit_room() if holder == BANK else sim.accounts[holder])
        if amount <= EPS:
            return 0.0
        if holder == BANK:
            sim.ledger.credit(GOV, amount, BANK,
                              "Bank bond purchase creates treasury deposit", step=year)
            sim.flows["Bank bond credit"] += amount
        else:
            sim.transfer(holder, GOV, amount, "Government bond purchase")
        matched = max(0, amount - headroom)
        coupon = sim.config.bond_rate + self.spread(additional_debt=amount - matched)
        sim.bonds.append(Bond(holder, amount, coupon, year, year + sim.config.bond_term,
                              last_coupon_year=year))
        sim.flows["Borrowing proceeds"] += amount
        # Above-ceiling funding is earmarked for matched redemption, never
        # available for coupons or discretionary spending.
        if matched:
            matured = [b for b in sim.bonds if b.maturity <= year and b.issued < year]
            self.pay_bonds(matured, principal=True, limit=matched)
            sim.flows["Refinanced principal"] += matched
        return amount

    def fund_government(self) -> None:
        sim = self.sim
        if sim.config.monetary_financing:
            sim.issue_money(sim.config.issuance_per_step)
        self.service_bonds()
        if not sim.config.government_borrowing or not self.market_access:
            return
        target = sim.config.borrowing_target + self.obligations(sim.step_count + 1)
        bank_target = target * sim.config.bank_bond_fraction
        household_target = target - bank_target
        confidence = 1 / (1 + sim.config.sovereign_risk_aversion * self.spread())
        offers = [(p, sim.accounts[p.account] * sim.config.bond_purchase_fraction * confidence)
                  for p in sim.population if p.age >= 18]
        total = sum(amount for _, amount in offers)
        for person, offer in offers:
            raised = self.sell_bond(person.account, min(household_target, total) * offer / total if total else 0, refinance=True)
            if raised and sim.flows["Debt service shortfall"] > EPS:
                self.service_bonds()
        self.sell_bond(BANK, bank_target * confidence, refinance=True)
        self.service_bonds()

    def pay_bonds(self, bonds: "Sequence[Bond]", *, principal: bool, limit: float = math.inf) -> None:
        sim = self.sim
        due = sum(b.principal if principal else b.arrears for b in bonds)
        available = min(limit, sim.accounts[GOV], due)
        if available <= EPS:
            return
        category = "Bond principal repaid" if principal else "Bond interest paid"
        people = {p.account: p for p in sim.population}
        for bond in bonds:
            obligation = bond.principal if principal else bond.arrears
            amount = available * obligation / due if due else 0.0
            if bond.holder == BANK:
                paid = sim.bank_payment(GOV, amount, category)
                sim.flows["Bank bond repayments"] += paid
                if not principal:
                    sim.flows["Bank bond interest received"] += paid
            else:
                paid = sim.transfer(GOV, bond.holder, amount, category)
                if not principal and bond.holder in people:
                    people[bond.holder].income_received += paid
            if principal:
                bond.principal = max(0, bond.principal - paid)
            else:
                bond.arrears = max(0, bond.arrears - paid)
            sim.flows[category] += paid
            sim.flows["Debt service spent"] += paid
        sim.bonds = [b for b in sim.bonds if b.principal + b.arrears > EPS]

    def service_bonds(self) -> None:
        """Mandatory debt service; repeated calls do not double-accrue coupons."""
        sim = self.sim
        year = sim.step_count + 1
        existing = [b for b in sim.bonds if b.issued < year]
        for bond in existing:
            elapsed = max(0, year - max(bond.issued, bond.last_coupon_year))
            interest = bond.principal * bond.rate * elapsed
            bond.arrears += interest
            bond.last_coupon_year = year
            sim.flows["Bond interest accrued"] += interest
        due = self.obligations(year)
        sim.flows["Debt service due"] = max(sim.flows["Debt service due"], due + sim.flows["Debt service spent"])
        self.pay_bonds(existing, principal=False)
        matured = [b for b in sim.bonds if b.issued < year and b.maturity <= year]
        self.pay_bonds(matured, principal=True)
        sim.flows["Debt service shortfall"] = self.obligations(year)

    def execute_default(self) -> None:
        sim = self.sim
        sim.sovereign_default_pending = False
        if not sim.bonds:
            return
        principal = sum(b.principal for b in sim.bonds)
        interest = sum(b.arrears for b in sim.bonds)
        market_loss = self.market_debt
        bank_loss = sum(b.principal for b in sim.bonds if b.holder == BANK)
        for bond in sim.bonds:
            sim.log(GOV, bond.holder, bond.principal + bond.arrears, "Sovereign debt repudiation (non-cash)")
        sim.bonds.clear()
        sim.flows["Sovereign debt written off"] += principal + interest
        sim.flows["Sovereign market losses"] += market_loss
        sim.flows["Bank bond principal losses"] += bank_loss
        sim.flows["Sovereign default event"] = 1
        sim.sovereign_default_count += 1
        sim.last_sovereign_default_year = sim.step_count + 1
        sim.reputation_spread += sim.config.sovereign_default_penalty
        sim.sovereign_events.append({"Year": sim.step_count + 1, "Principal cancelled": principal,
                                    "Interest cancelled": interest, "Creditor market loss": market_loss,
                                    "Bank principal loss": bank_loss})
