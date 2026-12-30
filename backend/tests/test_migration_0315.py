"""Migration 0315 drops everything 0307 made, and nothing else: no database.

What 0307 creates is read from the SQL its own ``upgrade()`` sends, so an object
that 0315 forgets fails here. The same steps against real PostgreSQL are in
``tests/integration/test_migration_0315_postgres.py``.
"""
from __future__ import annotations

import importlib.util
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.models.postgres import Base

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


class _Op:
    """Records each statement in order. ``rows`` answers the count of a table; a table not in it does not exist."""

    def __init__(self, rows: dict[str, int] | None = None, as_sql: bool = False) -> None:
        self.sent: list[str] = []
        self.rows = rows or {}
        self.as_sql = as_sql
        self.in_own_transactions = False

    def get_context(self):
        return self

    def get_bind(self):
        assert not self.as_sql, "a generated script has no database to ask"
        return self

    @contextmanager
    def autocommit_block(self):
        self.in_own_transactions = True
        yield
        self.in_own_transactions = False

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.sent.append(sql)
        if sql.startswith("DROP"):
            assert self.in_own_transactions, sql
        if "to_regclass" in sql:
            return _Scalar(params["name"] in self.rows)
        if sql.lower().startswith("select count"):
            return _Scalar(self.rows[sql.rsplit(" ", 1)[1]])
        return None


class _Scalar:
    def __init__(self, value) -> None:
        self.value = value

    def scalar(self):
        return self.value


def _load(prefix: str, op: _Op):
    path = next(VERSIONS.glob(f"{prefix}_*.py"))
    spec = importlib.util.spec_from_file_location(f"m_{prefix}_unit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = op
    return module


def _created() -> dict[str, set]:
    op = _Op()
    _load("0307", op).upgrade()
    sql = "\n".join(op.sent)
    tables = set(re.findall(r"CREATE TABLE (\w+)", sql))
    triggers = set(re.findall(r"CREATE TRIGGER (\w+) (?:BEFORE|AFTER) .*? ON (\w+) ?(?:FOR|WHEN)", sql))
    return {
        "tables": tables,
        "functions": set(re.findall(r"CREATE FUNCTION (\w+)\(\)", sql)),
        "sequences": set(re.findall(r"CREATE SEQUENCE (\w+)", sql)),
        "live_triggers": {(table, name) for name, table in triggers if table not in tables},
        "count": {kind: len(re.findall(f"CREATE {kind} ", sql)) for kind in ("TABLE", "TRIGGER", "FUNCTION")},
        "own_triggers": {(table, name) for name, table in triggers if table in tables},
    }


def _drops(sent: list[str]) -> list[tuple[str, str]]:
    return re.findall(r"^DROP (\w+) IF EXISTS (.+?)(?:\(\))?$", "\n".join(sent), re.M)


def test_everything_0307_made_is_dropped_and_nothing_else():
    made = _created()
    # The reader above saw every statement.
    assert len(made["tables"]) == made["count"]["TABLE"] == 6
    assert len(made["functions"]) == made["count"]["FUNCTION"] == 8
    assert len(made["live_triggers"]) + len(made["own_triggers"]) == made["count"]["TRIGGER"]

    op = _Op()
    _load("0315", op).upgrade()
    dropped: dict[str, set] = {}
    for kind, name in _drops(op.sent):
        dropped.setdefault(kind, set()).add(name)
    assert dropped == {
        "TRIGGER": {f"{name} ON {table}" for table, name in made["live_triggers"]},
        "TABLE": made["tables"],
        "FUNCTION": made["functions"],
        "SEQUENCE": made["sequences"],
    }
    assert len([sql for sql in op.sent if sql.startswith("DROP")]) == len(_drops(op.sent)), "a drop is not repeatable"


def test_nothing_is_dropped_while_something_still_uses_it():
    op = _Op()
    _load("0315", op).upgrade()
    order = [(kind, name) for kind, name in _drops(op.sent)]
    kinds = [kind for kind, _ in order]
    assert kinds == sorted(kinds, key=["TRIGGER", "TABLE", "FUNCTION", "SEQUENCE"].index)

    source = _Op()
    _load("0307", source).upgrade()
    tables = [name for kind, name in order if kind == "TABLE"]
    for sql in source.sent:
        created = re.match(r"CREATE TABLE (\w+)", sql)
        for parent in re.findall(r"REFERENCES (assistant_\w+)", sql) if created else ():
            assert tables.index(created[1]) < tables.index(parent), (created[1], parent)


def test_a_row_stops_it_before_the_first_drop():
    op = _Op(rows={"assistant_identity_link": 1, "assistant_consent": 0, "assistant_disconnect": 2})
    with pytest.raises(RuntimeError) as stopped:
        _load("0315", op).upgrade()
    assert "assistant_disconnect (2), assistant_identity_link (1)" in str(stopped.value)
    assert "assistant_consent" not in str(stopped.value)
    assert not [sql for sql in op.sent if sql.startswith("DROP")]


def test_a_generated_script_drops_without_asking():
    asked, script = _Op(), _Op(as_sql=True)
    _load("0315", asked).upgrade()
    _load("0315", script).upgrade()
    assert script.sent == [sql for sql in asked.sent if sql.startswith("DROP")]


def test_the_downgrade_is_0307s_own_upgrade():
    down, original = _Op(), _Op()
    _load("0315", down).downgrade()
    _load("0307", original).upgrade()
    assert down.sent == original.sent and len(down.sent) > 40


def test_the_application_has_no_model_of_the_dropped_tables():
    assert not [name for name in Base.metadata.tables if name.startswith("assistant_")]
    # The sign-in that is in use keeps its own.
    assert {"oauth_clients", "oauth_grants", "oauth_authorization_codes", "oauth_tokens"} <= set(Base.metadata.tables)
