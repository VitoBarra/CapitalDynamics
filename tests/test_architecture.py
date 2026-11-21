"""Keep economic policy independent of presentation and concrete orchestration."""

import ast
from pathlib import Path
import unittest


PACKAGE = Path(__file__).resolve().parents[1] / "capital_dynamics"
PRESENTATION = {
    "budget_ui", "currency", "dashboard_charts", "help_text",
    "monetary_ui", "ui_components",
}
FRAMEWORKS = {"streamlit", "altair", "pandas"}
POLICY_DEPENDENCIES = {
    "accounts": set(),
    "validation": set(),
    "budget": set(),
    "bonds": set(),
    "config": {"budget"},
    "credit": {"config"},
    "economics": set(),
    "ledger": {"validation"},
    "calibration": set(),
    "sovereign": {"accounts", "bonds", "validation"},
    "household_credit": {"accounts", "credit", "validation"},
    "fiscal": {"accounts", "budget", "economics"},
    "residents": set(),
    "demography": {"accounts", "economics", "residents"},
    "healthcare": {"accounts", "config", "economics", "residents"},
    "business_credit": {"accounts", "validation"},
    "bank_policy": set(),
    "reconciliation": set(),
    "banking": {"accounts", "bank_policy"},
    "households": set(),
    "energy": {"accounts", "validation"},
    "education": {"accounts"},
    "market_clearing": set(),
    "firms": {"accounts", "business_credit", "market_clearing", "validation"},
    "technology": {"config"},
}


def runtime_imports(source: str) -> set[str]:
    """Inspect imports without importing UI frameworks or starting the model."""
    imports = set()

    class Visitor(ast.NodeVisitor):
        def visit_If(self, node):
            type_checking = (
                isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
                or isinstance(node.test, ast.Attribute)
                and isinstance(node.test.value, ast.Name)
                and node.test.value.id == "typing"
                and node.test.attr == "TYPE_CHECKING"
            )
            if type_checking:
                for statement in node.orelse:
                    self.visit(statement)
            else:
                self.generic_visit(node)

        def visit_Import(self, node):
            imports.update(alias.name for alias in node.names)

        def visit_ImportFrom(self, node):
            module = node.module or ""
            if node.level:
                module = f"capital_dynamics.{module}".rstrip(".")
            if module == "capital_dynamics":
                imports.update(f"{module}.{alias.name}" for alias in node.names)
            else:
                imports.add(module)

    Visitor().visit(ast.parse(source))
    return imports


def package_dependencies(imports: set[str]) -> set[str]:
    return {
        module.split(".")[1]
        for module in imports
        if module.startswith("capital_dynamics.")
    }


class ImportInspectionTests(unittest.TestCase):
    def test_type_only_imports_do_not_create_runtime_dependencies(self):
        source = """
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from capital_dynamics.monetary import MonetarySimulation
else:
    from capital_dynamics.config import MonetaryConfig
"""
        self.assertEqual(package_dependencies(runtime_imports(source)), {"config"})

    def test_relative_and_package_imports_are_resolved(self):
        source = """
from . import reporting
from .accounts import BANK
from capital_dynamics import credit
import capital_dynamics.bonds
"""
        self.assertEqual(package_dependencies(runtime_imports(source)),
                         {"reporting", "accounts", "credit", "bonds"})

    def test_imports_inside_functions_are_also_checked(self):
        self.assertIn("streamlit", runtime_imports("def report():\n    import streamlit\n"))


class ArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.imports = {
            path.stem: runtime_imports(path.read_text(encoding="utf-8"))
            for path in PACKAGE.glob("*.py")
            if path.stem != "__init__"
        }
        cls.graph = {name: package_dependencies(imports) for name, imports in cls.imports.items()}

    def test_domain_modules_do_not_depend_on_ui_or_presentation_frameworks(self):
        for name, imports in self.imports.items():
            if name in PRESENTATION:
                continue
            with self.subTest(module=name):
                self.assertFalse(self.graph[name] & PRESENTATION,
                                 f"{name} imports presentation code")
                roots = {module.split(".")[0] for module in imports}
                self.assertFalse(roots & FRAMEWORKS,
                                 f"{name} imports a presentation framework")

    def test_policy_and_accounting_dependencies_remain_narrow(self):
        for name, allowed in POLICY_DEPENDENCIES.items():
            with self.subTest(module=name):
                self.assertLessEqual(self.graph[name], allowed)

    def test_sector_workflow_entry_points_only_delegate(self):
        """Do not let sector policy accumulate in the coordinator again."""
        module = ast.parse((PACKAGE / "monetary.py").read_text(encoding="utf-8"))
        coordinator = next(node for node in module.body
                           if isinstance(node, ast.ClassDef) and node.name == "MonetarySimulation")
        methods = {node.name: node for node in coordinator.body if isinstance(node, ast.FunctionDef)}
        owners = {
            "household_credit": ("debt", "borrowing_room", "verified_income", "scheduled_debt_service",
                                 "borrower_risk", "loan_quote", "originate_loan", "pay_loan",
                                 "liquidate_collateral", "resolve_loan", "service_loans"),
            "business_credit": ("originate_firm_loan", "service_firm_loans", "resolve_firm_debt"),
            "fiscal": ("collect_taxes", "prepare_budget", "pay_policies"),
            "sovereign": ("sell_bond", "fund_government", "service_bonds"),
            "healthcare": ("death_probability", "private_death_probability",
                           "private_premium", "individual_death_probability", "update_health"),
            "demography": ("mortality_observations", "settle_estates"),
            "banking": ("money_room", "credit_room"),
            "households": ("consume",),
        }
        for owner, names in owners.items():
            for name in names:
                with self.subTest(method=name, owner=owner):
                    body = methods[name].body
                    if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                        body = body[1:]
                    self.assertEqual(len(body), 1, f"Keep {name} policy inside {owner}")
                    self.assertIsInstance(body[0], ast.Return)
                    self.assertEqual(ast.unparse(body[0].value.func), f"self.{owner}.{name}")
        self.assertEqual(ast.unparse(methods["advance_technology"].body[-1].value.func),
                         "self.technology.advance")
        self.assertEqual(ast.unparse(methods["demographics"].body[-1].value.func),
                         "self.demography.advance")

    def test_package_has_no_runtime_import_cycles(self):
        visited = set()
        active = []

        def visit(name):
            if name in active:
                self.fail("Runtime import cycle: " + " -> ".join([*active, name]))
            if name in visited:
                return
            active.append(name)
            for dependency in sorted(self.graph.get(name, ())):
                visit(dependency)
            active.pop()
            visited.add(name)

        for name in sorted(self.graph):
            visit(name)

    def test_narrow_sector_contracts_do_not_reference_the_coordinator(self):
        """Type-only concrete dependencies would also widen the sector contract."""
        for module, service, contract in (
            ("technology", "TechnologySystem", "TechnologyContext"),
            ("healthcare", "HealthcareSystem", "HealthcareContext"),
            ("demography", "DemographicSystem", "DemographicContext"),
            ("fiscal", "FiscalPolicy", "FiscalContext"),
            ("business_credit", "BusinessLoanService", "BusinessCreditContext"),
            ("household_credit", "HouseholdLoanService", "HouseholdCreditContext"),
            ("banking", "BankingSystem", "BankingContext"),
            ("sovereign", "SovereignDebtService", "SovereignContext"),
            ("households", "HouseholdSpending", "HouseholdSpendingContext"),
            ("energy", "EnergySystem", "EnergyContext"),
            ("education", "EducationSystem", "EducationContext"),
            ("firms", "FirmMarket", "FirmContext"),
        ):
            with self.subTest(module=module):
                tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotEqual(node.module, "capital_dynamics.monetary")
                    if isinstance(node, ast.Name):
                        self.assertNotEqual(node.id, "MonetarySimulation")
                system = next(node for node in tree.body
                              if isinstance(node, ast.ClassDef) and node.name == service)
                constructor = next(node for node in system.body
                                   if isinstance(node, ast.FunctionDef) and node.name == "__init__")
                self.assertEqual(ast.unparse(constructor.args.args[1].annotation), contract)
