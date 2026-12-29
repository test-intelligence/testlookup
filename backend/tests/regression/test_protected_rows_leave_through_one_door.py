"""TM-4 A6: every removal of a protected row in the application names its purpose.

With the protection on, the database refuses a DELETE on an audit record or a saved version unless the transaction
says which of the application's own removals it is (``audit_protection.removing``). The refusal comes at run time,
and only on an installation that uses the protection, so a new DELETE without a purpose would pass every other
test. This one reads the code: a statement that deletes a protected row, or a row whose deletion takes protected
rows with it (a test case, a plan, a strategy, a project), must stand inside ``removing(...)``.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.models.postgres import Base
from app.services.audit_protection import PROTECTED_TABLES

APP = Path(__file__).resolve().parents[2] / "app"


def _taking_protected_rows() -> set[str]:
    """The protected tables and every table whose rows take theirs along (ON DELETE CASCADE), as model names."""
    tables = set(PROTECTED_TABLES)
    while True:
        more = {
            key.column.table.name
            for name in tables for key in Base.metadata.tables[name].foreign_keys
            if (key.ondelete or "").upper() == "CASCADE"
        } - tables
        if not more:
            break
        tables |= more
    return {mapper.class_.__name__ for mapper in Base.registry.mappers if mapper.local_table.name in tables}


MODELS = _taking_protected_rows()


def _names(node: ast.AST) -> set[str]:
    return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)} | {
        part.attr for part in ast.walk(node) if isinstance(part, ast.Attribute)
    }


def _deletes(tree: ast.AST, models: set[str]) -> list[tuple[int, str, bool]]:
    """(line, model, inside ``removing``) of every ``delete(<model>)`` in ``tree``."""
    found: list[tuple[int, str, bool]] = []

    def visit(node: ast.AST, inside: bool) -> None:
        if isinstance(node, ast.AsyncWith):
            inside = inside or any(
                isinstance(item.context_expr, ast.Call) and "removing" in _names(item.context_expr.func)
                for item in node.items
            )
        if isinstance(node, ast.Call) and node.args:
            called = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if called in {"delete", "sa_delete"}:
                found.extend((node.lineno, name, inside) for name in sorted(_names(node.args[0]) & models))
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(tree, False)
    return found


def _aliased(tree: ast.AST) -> set[str]:
    """The protected models and the names this module imports them under."""
    return MODELS | {
        alias.asname for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        for alias in node.names if alias.asname and alias.name in MODELS
    }


def test_the_models_are_the_ones_the_rules_were_written_for():
    assert {"TestCaseAuditLog", "SettingsAuditLog", "TestCaseVersion", "TestPlanVersion", "TestStrategyVersion",
            "ManagedTestCase", "TestPlan", "TestStrategy", "Project"} <= MODELS
    # Removing a person, a sign-in setup or a release empties a column and never takes a record.
    assert not {"User", "SsoConfiguration", "SSOConfiguration", "Release"} & MODELS


@pytest.mark.parametrize(("code", "expected"), [
    ("async def f(db):\n    await db.execute(delete(TestCaseAuditLog))", False),
    ("async def f(db):\n    async with audit_protection.removing(db, 'retention'):\n"
     "        await db.execute(delete(TestCaseAuditLog))", True),
    ("async def f(db):\n    async with other(db):\n        await db.execute(sa.delete(TestPlan))", False),
])
def test_the_reader_sees_a_delete_and_its_door(code, expected):
    assert [inside for _line, _name, inside in _deletes(ast.parse(code), MODELS)] == [expected]


def test_every_delete_of_a_protected_row_names_its_purpose():
    seen, bare = 0, []
    for path in sorted(APP.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "delete(" not in text:
            continue
        tree = ast.parse(text)
        for line, model, inside in _deletes(tree, _aliased(tree)):
            seen += 1
            where = f"{path.relative_to(APP).as_posix()}:{line} {model}"
            if not inside:
                bare.append(where)
    assert seen >= 5, "the retention purge and the plan deletion are gone, or this test no longer sees them"
    assert not bare, "wrap in audit_protection.removing(db, …): " + ", ".join(bare)
