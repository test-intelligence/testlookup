"""TM-3 V2: every change to a test strategy writes a strategy version.

``record_strategy_version`` is called by hand from each path that changes a
strategy, so this test fails when a new path forgets it. It reads the code that
runs, with the walk of ``test_test_management_writes_are_audited.py`` (the same
way ``test_plan_changes_write_a_version.py`` does for plans):

* every write route under ``/api/v1/test-management/strategies`` must REACH the
  writer, or name the worker task that does;
* every function in ``app/`` that builds a ``TestStrategy`` or assigns one of
  the fields a version holds must reach it too;
* a change to an existing strategy must go through
  ``lock_strategy_for_change``, which writes the baseline of a strategy from
  before strategy history BEFORE the change.

What each version holds is proven against PostgreSQL in
``tests/integration/test_test_strategy_history_postgres.py``.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from app.services.test_strategy_history_service import (
    ensure_strategy_baseline,
    lock_strategy_for_change,
    record_strategy_version,
)
from app.services.test_strategy_history_vocab import VERSIONED_FIELDS
from tests.regression.test_test_management_writes_are_audited import Via, reaches

PREFIX = "/api/v1/test-management/strategies"
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
WRITER = frozenset({record_strategy_version})
LOCK = frozenset({lock_strategy_for_change})
APP = Path(__file__).resolve().parents[2] / "app"

#: Routes whose worker task writes the version.
BY_A_TASK = {f"POST {PREFIX}/ai-generate/async": Via("app.worker.tasks:generate_ai_strategy_task")}
#: Functions that build a new strategy (no existing one to lock, so no baseline to write first).
CREATES_THE_STRATEGY = frozenset({
    "app.services.test_management_ai_service:generate_ai_strategy",
    "app.worker.tasks:generate_ai_strategy_task",
})
#: The history service itself: the writer, and the two that call it or only write a baseline.
THE_WRITER = "app.services.test_strategy_history_service"


def _routes() -> dict[str, Callable[..., Any]]:
    from app.main import app

    found: dict[str, Callable[..., Any]] = {}
    for route in app.routes:
        path, endpoint = getattr(route, "path", ""), getattr(route, "endpoint", None)
        methods: Iterable[str] = getattr(route, "methods", None) or ()
        if endpoint is not None and path.startswith(PREFIX):
            found.update({f"{method} {path}": endpoint for method in sorted(WRITE_METHODS.intersection(methods))})
    return found


def _changes_a_strategy(node: ast.AST) -> bool:
    """Builds a ``TestStrategy``, or sets a field of something called ``strategy``."""
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            name = inner.func.id if isinstance(inner.func, ast.Name) else getattr(inner.func, "attr", None)
            if name == "TestStrategy":
                return True
            if name == "setattr" and inner.args and isinstance(inner.args[0], ast.Name) and inner.args[0].id == "strategy":
                return True
        if isinstance(inner, (ast.Assign, ast.AugAssign)):
            for target in inner.targets if isinstance(inner, ast.Assign) else [inner.target]:
                if (isinstance(target, ast.Attribute) and target.attr in VERSIONED_FIELDS
                        and isinstance(target.value, ast.Name) and target.value.id == "strategy"):
                    return True
    return False


def _builders() -> dict[str, Any]:
    found: dict[str, Any] = {}
    for path in sorted(APP.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "/models/" in path.as_posix() or "TestStrategy" not in source:
            continue
        module_name = "app." + ".".join(path.relative_to(APP).with_suffix("").parts)
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _changes_a_strategy(node):
                found[f"{module_name}:{node.name}"] = getattr(importlib.import_module(module_name), node.name)
    return found


@pytest.fixture(scope="module")
def routes() -> dict[str, Callable[..., Any]]:
    return _routes()


@pytest.fixture(scope="module")
def builders() -> dict[str, Any]:
    return _builders()


def test_the_route_table_and_the_scan_are_the_real_ones(routes, builders):
    assert set(routes) >= {
        f"PUT {PREFIX}/{{strategy_id}}", f"POST {PREFIX}/{{strategy_id}}/restore", f"POST {PREFIX}/ai-generate",
        f"POST {PREFIX}/ai-generate/async",
    }
    assert set(builders) == CREATES_THE_STRATEGY | {
        "app.services.test_management_ai_service:update_strategy", f"{THE_WRITER}:restore_strategy_version",
    }, "a new function changes a strategy: check that it records a version, then add it here"


def test_the_walk_tells_a_change_from_a_read():
    from app.routers.test_management_strategies import get_strategy_history, update_strategy

    assert reaches(update_strategy, WRITER), "through update_strategy_model"
    assert not reaches(get_strategy_history, WRITER)


def test_every_strategy_write_route_writes_a_version(routes):
    silent = sorted(key for key, endpoint in routes.items() if key not in BY_A_TASK and not reaches(endpoint, WRITER))
    assert silent == [], f"these strategy write routes never call record_strategy_version: {silent}"
    for key, via in BY_A_TASK.items():
        module, name = via.task.split(":")
        assert key in routes and not reaches(routes[key], WRITER)
        assert reaches(getattr(importlib.import_module(module), name), WRITER), via.task


def test_every_function_that_changes_a_strategy_writes_a_version(builders):
    silent = sorted(key for key, func in builders.items() if not reaches(func, WRITER))
    assert silent == [], f"these functions change a strategy without calling record_strategy_version: {silent}"


def test_a_change_to_an_existing_strategy_locks_it_and_writes_its_baseline_first(builders):
    assert reaches(lock_strategy_for_change, frozenset({ensure_strategy_baseline}))
    unlocked = sorted(key for key, func in builders.items() if key not in CREATES_THE_STRATEGY and not reaches(func, LOCK))
    assert unlocked == [], f"these functions change an existing strategy without lock_strategy_for_change: {unlocked}"
