"""Household credit observations, origination, servicing, and default recovery.

Underwriting remains pure policy in ``credit.py``. This component collects its
inputs and owns contracts using the coordinator's live deposit operations.
It neither duplicates account balances nor decides bank-wide lending capacity.
Callers serialize these workflows using the simulation's existing batch lock.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol, cast

from capital_dynamics.accounts import BANK, PRODUCER
from capital_dynamics import credit
from capital_dynamics.validation import validate_amount

if TYPE_CHECKING:
    from capital_dynamics.bonds import Bond
    from capital_dynamics.config import MonetaryConfig
    from capital_dynamics.ledger import DepositLedger
    from capital_dynamics.residents import Resident

EPS = 1e-9


@dataclass
class Loan:
    borrower: int
    principal: float
    installment: float
    rate: float
    issued: int
    maturity: int
    missed: int = 0
    arrears: float = 0.0
    risk_score: float = 0.0


class HouseholdCreditContext(Protocol):
    """Household contracts and financial operations, not an economy coordinator.

    The host supplies live valuations and bank-wide capacity. Transfers conserve
    deposits; bank payments destroy only paid deposits; non-cash logs change no
    balances. Collateral capital changes ownership through producer_assets.
    The host retains serialization and annual failure handling.
    """

    producer_assets: float

    @property
    def config(self) -> MonetaryConfig: ...

    @property
    def population(self) -> Sequence[Resident]: ...

    @property
    def loans(self) -> list[Loan]: ...

    @property
    def bonds(self) -> list[Bond]: ...

    @property
    def accounts(self) -> Mapping[str, float]: ...

    @property
    def ledger(self) -> DepositLedger: ...

    @property
    def flows(self) -> MutableMapping[str, float | None]: ...

    @property
    def price(self) -> float: ...

    @property
    def step_count(self) -> int: ...

    def bond_assets(self, person: Resident) -> float: ...

    def bond_market_value(self, bond: Bond) -> float: ...

    def credit_room(self) -> float: ...

    def transfer(self, payer: str, payee: str, amount: float, purpose: str) -> float: ...

    def bank_payment(self, account: str, amount: float, purpose: str) -> float: ...

    def log(self, payer: str, payee: str, amount: float, purpose: str) -> None: ...


class HouseholdLoanService:
    def __init__(self, sim: HouseholdCreditContext):
        self.sim: HouseholdCreditContext = sim
        self._prequoted: dict[int, tuple[float, float, float]] = {}
        self._loan_index: dict[int, list[Loan]] | None = None

    def _borrower_loans(self, person: "Resident") -> Sequence[Loan]:
        if self._loan_index is not None:
            return self._loan_index.get(person.person_id, ())
        return [loan for loan in self.sim.loans if loan.borrower == person.person_id]

    def loan_quotes(self, people: Sequence["Resident"]) -> list[tuple[float, float, float]]:
        """Quote a cohort after indexing contracts once instead of rescanning per person."""
        previous = self._loan_index
        index: dict[int, list[Loan]] = {}
        for loan in self.sim.loans:
            index.setdefault(loan.borrower, []).append(loan)
        self._loan_index = index
        try:
            return [self.loan_quote(person) for person in people]
        finally:
            self._loan_index = previous

    def debt(self, person: "Resident") -> float:
        return sum(loan.principal + loan.arrears for loan in self._borrower_loans(person))

    def borrowing_room(self, person: "Resident") -> float:
        sim = self.sim
        collateral = max(0, person.assets * sim.price + sim.bond_assets(person))
        return max(0, collateral * sim.config.borrowing_limit - self.debt(person))

    def verified_income(self, person: "Resident") -> float:
        # Deposits, loans, and hoped-for returns are not recurring income.
        return max(0, person.last_repayment_income if person.income_observed
                   else person.income - person.tax_paid)

    def scheduled_debt_service(self, person: "Resident") -> float:
        sim = self.sim
        next_year = sim.step_count + 2
        return sum((loan.principal if loan.maturity <= next_year else min(loan.installment, loan.principal))
                   + loan.arrears + loan.principal * (loan.rate + sim.config.loan_rate_stress)
                   for loan in self._borrower_loans(person))

    def borrower_state(self, person: "Resident") -> credit.BorrowerState:
        """Collect observed facts without giving pure underwriting mutable state."""
        sim = self.sim
        debt, scheduled_service, troubled = 0, 0, False
        next_year = sim.step_count + 2
        rate_stress = sim.config.loan_rate_stress
        for loan in self._borrower_loans(person):
            debt += loan.principal + loan.arrears
            scheduled_service += (
                (loan.principal if loan.maturity <= next_year else min(loan.installment, loan.principal))
                + loan.arrears + loan.principal * (loan.rate + rate_stress)
            )
            troubled = troubled or bool(loan.missed) or loan.arrears > EPS
        collateral = max(0, person.assets * sim.price + sim.bond_assets(person))
        borrowing_room = max(0, collateral * sim.config.borrowing_limit - debt)
        return credit.BorrowerState(
            age=person.age,
            fulltime_student=person.fulltime_student,
            repayment_income=self.verified_income(person),
            debt=debt,
            borrowing_room=borrowing_room,
            scheduled_service=scheduled_service,
            default_count=person.default_count,
            last_default_year=person.last_default_year,
            troubled=troubled,
        )

    def borrower_risk(self, person: "Resident") -> float:
        return credit.risk_score(self.borrower_state(person), self.sim.config)

    def loan_quote(self, person: "Resident") -> tuple[float, float, float]:
        sim = self.sim
        return credit.loan_quote(self.borrower_state(person), sim.config, year=sim.step_count + 1)

    def originate_loan(self, person: "Resident", requested: float) -> float:
        validate_amount(requested, "Loan requests")
        quote = self._prequoted.get(person.person_id)
        if quote is not None:
            return self._originate_loan_with_quote(person, requested, quote)
        return self._originate_loan_with_quote(person, requested, self.loan_quote(person))

    def originate_loan_with_quote(
        self, person: "Resident", requested: float, quote: tuple[float, float, float],
    ) -> float:
        """Use an existing quote through the regular, observable entry point."""
        originate = getattr(self.sim, "originate_loan", None)
        if originate is None:
            validate_amount(requested, "Loan requests")
            return self._originate_loan_with_quote(person, requested, quote)
        self._prequoted[person.person_id] = quote
        try:
            return originate(person, requested)
        finally:
            self._prequoted.pop(person.person_id, None)

    def originate_loans_with_quotes(
        self, requests: Sequence[tuple["Resident", float, tuple[float, float, float]]],
    ) -> list[float]:
        """Originate serial loans while reusing one bank-position snapshot."""
        banking = cast(Any, self.sim).banking
        banking.begin_credit_batch()
        try:
            originate = getattr(self.sim, "originate_loan_with_quote", None)
            if originate is None:
                return [self.originate_loan_with_quote(person, requested, quote)
                        for person, requested, quote in requests]
            return [originate(person, requested, quote) for person, requested, quote in requests]
        finally:
            banking.end_credit_batch()

    def _originate_loan_with_quote(
        self, person: "Resident", requested: float, quote: tuple[float, float, float],
    ) -> float:
        sim = self.sim
        room, rate, score = quote
        if requested <= EPS:
            return 0.0
        amount = min(requested, room, sim.credit_room())
        if amount <= EPS:
            return 0.0
        term = sim.config.loan_term
        sim.ledger.credit(person.account, amount, BANK,
                          "Loan creates deposit and matching debt", step=sim.step_count + 1)
        sim.loans.append(Loan(person.person_id, amount, amount / term,
                              rate, sim.step_count + 1, sim.step_count + 1 + term, risk_score=score))
        banking = getattr(sim, "banking", None)
        if banking is not None:
            banking.record_credit_created(amount)
        sim.flows["Loans originated"] += amount
        return amount

    def pay_loan(self, person: "Resident", loan: Loan, principal_due: float) -> float:
        """Pay interest first, then destroy deposits against principal repayment."""
        sim = self.sim
        interest = sim.bank_payment(person.account, loan.arrears, "Loan interest")
        loan.arrears -= interest
        person.interest_paid += interest
        principal = sim.bank_payment(person.account, min(loan.principal, principal_due), "Loan principal repayment destroys deposits")
        loan.principal -= principal
        sim.flows["Loan interest paid"] += interest
        sim.flows["Loan principal repaid"] += principal
        return principal

    def liquidate_collateral(self, person: "Resident", needed: float) -> float:
        """Liquidity-constrained sale, not destruction of capital or money."""
        sim = self.sim
        proceeds = 0.0
        recovery = 1 - sim.config.collateral_recovery_haircut
        if recovery <= 0:
            return proceeds
        for bond in [bond for bond in sim.bonds if bond.holder == person.account]:
            if needed - proceeds <= EPS:
                break
            liquidation_value = sim.bond_market_value(bond) * recovery
            paid = sim.transfer(PRODUCER, person.account, min(needed - proceeds, liquidation_value),
                                "Collateral bond liquidation")
            if paid:
                fraction = min(1, paid / liquidation_value)
                face, arrears = bond.principal * fraction, bond.arrears * fraction
                sim.bonds.append(replace(bond, holder=PRODUCER, principal=face, arrears=arrears))
                bond.principal = max(0, bond.principal - face)
                bond.arrears = max(0, bond.arrears - arrears)
                if bond.principal + bond.arrears <= EPS:
                    sim.bonds.remove(bond)
                proceeds += paid
        paid = sim.transfer(PRODUCER, person.account,
                            min(max(0, needed - proceeds), person.assets * sim.price * recovery),
                            "Collateral capital liquidation")
        units = min(person.assets, paid / (sim.price * recovery))
        person.assets -= units
        sim.producer_assets += units
        return proceeds + paid

    def resolve_loan(self, person: "Resident", loan: Loan, *, borrower_default: bool = True) -> None:
        """Collect cash and collateral before writing off residual principal/interest."""
        sim = self.sim
        exposure = loan.principal + loan.arrears
        needed = max(0, exposure - sim.accounts[person.account])
        self.liquidate_collateral(person, needed)
        before = sim.accounts[person.account]
        self.pay_loan(person, loan, loan.principal)
        recovered = before - sim.accounts[person.account]
        sim.flows["Loan recoveries"] += recovered
        loss = loan.principal + loan.arrears
        sim.flows["Loan defaults"] += loss
        sim.flows["Loan principal losses"] += loan.principal
        sim.log(person.account, BANK, loss, "Residual debt written off after recovery (non-cash)")
        sim.loans.remove(loan)
        if borrower_default:
            person.default_count += 1
            person.last_default_year = sim.step_count + 1
            sim.flows["Defaulted loans"] += 1

    def service_loans(self) -> None:
        sim = self.sim
        people = {p.person_id: p for p in sim.population}
        for loan in list(sim.loans):
            if loan.issued >= sim.step_count + 1:
                continue
            person = people[loan.borrower]
            interest = loan.principal * loan.rate
            # Accrued unpaid interest is a bank asset and borrower liability.
            loan.arrears += interest
            sim.flows["Loan interest accrued"] += interest
            matured = sim.step_count + 1 >= loan.maturity
            due = loan.principal if matured else min(loan.principal, loan.installment)
            repaid = self.pay_loan(person, loan, due)
            missed = repaid + EPS < due or loan.arrears > EPS
            loan.missed = loan.missed + 1 if missed else 0
            if (matured and missed) or loan.missed >= sim.config.default_after:
                self.resolve_loan(person, loan)
            elif loan.principal + loan.arrears <= EPS:
                sim.loans.remove(loan)
