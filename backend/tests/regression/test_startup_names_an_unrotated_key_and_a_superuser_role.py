"""Two things an operator is told at start, because nothing else would say so.

* A "previous" secret that equals the current one: the rotation it was set up
  for did not happen, and everything is still under the old key.
* The application connecting to PostgreSQL as a superuser: one SQL injection
  anywhere would then be control of the database server.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import security_posture as posture
from app.db import postgres
from tests.regression.test_security_posture_report import _settings

SECRET = "a" * 48


def _check(settings, check_id: str):
    return next((c for c in posture.evaluate(settings) if c.id == check_id), None)


@pytest.mark.parametrize("name", ["APP_SECRET_KEY", "JWT_SECRET_KEY"])
def test_a_previous_key_equal_to_the_current_one_is_a_warning(name):
    check_id = f"secrets.{name.lower()}_previous"

    same = _check(_settings(**{name: SECRET, f"{name}_PREVIOUS": f" {SECRET} "}), check_id)
    assert same.level == "warn" and "was not rotated" in same.summary
    assert SECRET not in same.summary and SECRET not in same.remediation
    assert same.strict is False, "an unrotated key is reported, never a reason to refuse to start"

    rotated = _check(_settings(**{name: SECRET, f"{name}_PREVIOUS": "b" * 48}), check_id)
    assert rotated.level == "pass"


@pytest.mark.parametrize("previous", [None, "", "   "])
def test_no_previous_key_is_not_reported_at_all(previous):
    settings = _settings(APP_SECRET_KEY=SECRET, APP_SECRET_KEY_PREVIOUS=previous, JWT_SECRET_KEY=SECRET)
    assert _check(settings, "secrets.app_secret_key_previous") is None
    assert _check(settings, "secrets.jwt_secret_key_previous") is None
    assert {c.level for c in posture.evaluate(settings)} == {"pass"}


class _Connection:
    def __init__(self, value):
        self._value = value
        self.statements: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def execute(self, statement):
        self.statements.append(str(statement))
        return SimpleNamespace(scalar_one_or_none=lambda: self._value)


@pytest.mark.parametrize(("stored", "expected"), [(True, True), (False, False), (None, False)])
async def test_the_role_is_read_from_the_server(monkeypatch, stored, expected):
    connection = _Connection(stored)
    monkeypatch.setattr(postgres, "get_engine", lambda: SimpleNamespace(connect=lambda: connection))

    assert await postgres.runtime_role_is_superuser() is expected
    assert connection.statements == ["SELECT rolsuper FROM pg_roles WHERE rolname = current_user"]


def test_production_start_warns_and_a_failed_lookup_does_not_stop_it():
    source = Path(postgres.__file__).parents[1].joinpath("main.py").read_text()
    start = source.index("capacity = await verify_server_connection_budget()")
    block = source[start:source.index("ensure_mongo_indexes", start)]
    assert "if await runtime_role_is_superuser():" in block
    assert 'logger.warning(\n                    "postgres_runtime_role_is_superuser"' in block
    assert "except Exception as exc:" in block and "raise" not in block
