"""Business loan contracts, working-capital lending, servicing, and write-offs.

Firm production and inventory liquidation remain in ``firms.py``. This service
uses live contracts, bank capacity, and deposit operations supplied by the
coordinator. It does not keep parallel balances or decide how to liquidate a
firm's physical inventory. Callers serialize workflows with the batch lock.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from capital_dynamics.accounts import BANK
from capital_dynamics.validation import validate_amount

if TYPE_CHECKING:
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.firms import Firm
    from capital_dynamics.ledger import DepositLedger

EPS = 1e-9


@dataclass
class FirmLoan:
    borrower: int
    principal: float
    installment: float
    rate: float
    issued: int
    maturity: int
    arrears: float = 0.0
    missed: int = 0


class BusinessCreditMarket(Protocol):
    """Firm lookup and physical failure; no hiring, pricing, or goods-buying API."""

    @property
    def firms(self) -> Sequence[Firm]: ...

    def fail(self, firm: Firm) -> None: ...


class BusinessCreditContext(Protocol):
    """Live contracts and deposit operations required for business lending.

    Bank capacity is supplied, not recalculated here. Failure must resolve all
    contracts for the firm, including those in an active servicing snapshot.
    Payments destroy deposits; write-off logs must not change balances.
    The host supplies validated settings and serializes mutations.
    """

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def ledger(self) -> DepositLedger: ...

    @property
    def firm_loans(self) -> list[FirmLoan]: ...

    @property
    def step_count(self) -> int: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def market(self) -> BusinessCreditMarket: ...

    def credit_room(self) -> float: ...

    def bank_payment(self, account: str, amount: float, purpose: str) -> float: ...

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None: ...


class BusinessLoanService:
    def __init__(self, sim: BusinessCreditContext):
        self.sim: BusinessCreditContext = sim

    def originate_firm_loan(self, firm: "Firm", requested: float) -> float:
        """Working capital needs past sales and positive operating margin."""
        sim = self.sim
        validate_amount(requested, "Business loan requests")
        loans = [x for x in sim.firm_loans if x.borrower == firm.firm_id]
        if (not sim.config.business_lending or not firm.active or firm.last_profit <= 0
                or any(x.missed or x.arrears > EPS for x in loans)):
            return 0.0
        outstanding = sum(x.principal + x.arrears for x in loans)
        room = max(0, firm.last_sales * sim.config.firm_credit_limit - outstanding)
        rate = sim.config.policy_rate + sim.config.loan_spread
        affordable = firm.last_profit * (1 - sim.config.income_stress_fraction) / (
            1 / sim.config.firm_loan_term + rate + sim.config.loan_rate_stress)
        amount = min(requested, room, max(0, affordable - outstanding), sim.credit_room())
        if amount <= EPS:
            return 0.0
        term = sim.config.firm_loan_term
        sim.ledger.credit(firm.account, amount, BANK,
                          "Business loan creates deposit and debt", step=sim.step_count + 1)
        sim.firm_loans.append(FirmLoan(firm.firm_id, amount, amount / term, rate,
                                       sim.step_count + 1, sim.step_count + 1 + term))
        sim.flows["Business loans originated"] += amount
        return amount

    def service_firm_loans(self) -> None:
        sim = self.sim
        year = sim.step_count + 1
        for loan in list(sim.firm_loans):
            if loan not in sim.firm_loans:
                continue
            if loan.issued >= year:
                continue
            firm = sim.market.firms[loan.borrower]
            interest = loan.principal * loan.rate
            loan.arrears += interest
            sim.flows["Business loan interest accrued"] += interest
            paid = sim.bank_payment(firm.account, loan.arrears, "Business loan interest")
            loan.arrears -= paid
            firm.interest += paid
            sim.flows["Business loan interest paid"] += paid
            due = loan.principal if loan.maturity <= year else min(loan.installment, loan.principal)
            principal = sim.bank_payment(firm.account, due, "Business principal destroys deposits")
            loan.principal -= principal
            sim.flows["Business principal repaid"] += principal
            missed = loan.arrears > EPS or principal + EPS < due
            loan.missed = loan.missed + 1 if missed else 0
            if loan.principal + loan.arrears <= EPS:
                sim.firm_loans.remove(loan)
            elif loan.missed >= sim.config.default_after or loan.maturity <= year:
                sim.market.fail(firm)
                # Failure resolves all this firm's loans in one operation.

    def resolve_firm_debt(self, firm: "Firm") -> None:
        """Pay available interest/principal, then journal residual non-cash losses."""
        sim = self.sim
        for loan in [x for x in sim.firm_loans if x.borrower == firm.firm_id]:
            paid = sim.bank_payment(firm.account, loan.arrears, "Business liquidation interest")
            loan.arrears -= paid
            firm.interest += paid
            sim.flows["Business loan interest paid"] += paid
            paid = sim.bank_payment(firm.account, loan.principal, "Business liquidation principal")
            loan.principal -= paid
            sim.flows["Business principal repaid"] += paid
            sim.flows["Business principal losses"] += loan.principal
            sim.flows["Business loan defaults"] += loan.principal + loan.arrears
            sim.log(firm.account, BANK, loan.principal + loan.arrears, "Business residual debt write-off (non-cash)")
            sim.firm_loans.remove(loan)
