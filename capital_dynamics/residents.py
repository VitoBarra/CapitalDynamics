"""Resident state shared by demographic, economic, and reporting components."""

from dataclasses import dataclass


@dataclass
class Resident:
    person_id: int
    age: int
    assets: float
    parent_id: int | None = None
    healthcare_preference: float = 1.0
    healthcare_choice: str = "Public"
    healthcare_premium: float = 0.0
    ubi_received: float = 0.0
    pension_received: float = 0.0
    income: float = 0.0
    income_received: float = 0.0
    tax_paid: float = 0.0
    interest_paid: float = 0.0
    consumption_paid: float = 0.0
    consumption_units: float = 0.0
    last_disposable_income: float = 0.0
    last_repayment_income: float = 0.0
    bank_distribution_received: float = 0.0
    income_observed: bool = False
    default_count: int = 0
    last_default_year: int | None = None
    employer: int | None = None
    skill: float = 1.0
    work_experience: int = 0
    technology_skill: float = 1.0
    school_years: float = 0.0
    university_progress: float = 0.0
    university_enrolled: bool = False
    university_decided: bool = False
    university_completed: bool = False
    university_stalled: int = 0
    training_progress: float = 0.0
    education_teacher: bool = False
    fulltime_student: bool = False
    education_track: str = "None"

    @property
    def account(self) -> str:
        return f"Person {self.person_id}"
