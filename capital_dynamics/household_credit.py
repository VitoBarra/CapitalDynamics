"""Household loan contracts, repayment, collateral recovery, and write-offs.

Underwriting remains pure policy in ``credit.py``. This component owns servicing
existing loans using live contracts and the coordinator's deposit operations.
It neither duplicates account balances nor decides bank-wide lending capacity.
Callers serialize these workflows using the simulation's existing batch lock.
"""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from capital_dynamics.accounts import BANK, PRODUCER

if TYPE_CHECKING:
    from capital_dynamics.monetary import MonetarySimulation, Resident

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


class HouseholdLoanService:
    def __init__(self, sim: "MonetarySimulation"):
        self.sim = sim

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
