"""TM-3 V1: every change to a test plan's definition writes a plan version.

A plan's history is only worth reading when it is complete: one path that
changes a plan's fields, its items or an item's pinned version without calling
``record_plan_version`` leaves a change the History tab never shows and a
restore cannot return to. The writer is called by hand from each path, so this
test fails when a new path forgets it.

How it decides (it reads the code that runs, with the walk of
``test_test_management_writes_are_audited.py``):

* every POST / PUT / PATCH / DELETE route under ``/api/v1/test-management/plans``
  must REACH ``record_plan_version``, or be listed in ``NOT_A_PLAN_CHANGE``
  with the worker task that does or the reason it changes nothing a version
  holds;
* every function in ``app/`` that builds a ``TestPlan`` or a ``TestPlanItem``,
  or assigns an item's pin, place or priority, must reach the writer too: a
  plan written by a service nobody routed yet is caught at its source;
* every path that reaches the writer after loading an existing plan must load
  it through ``lock_plan_for_change``, which writes the baseline of a plan from
  before plan history BEFORE the change.

What each version holds is proven against PostgreSQL in
``tests/integration/test_test_plan_history_postgres.py``.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from app.services.test_management_service import lock_plan_for_change
from app.services.test_plan_history_service import record_plan_version
from tests.regression.test_test_management_writes_are_audited import Exempt, Via, reaches

PREFIX = "/api/v1/test-management/plans"
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
WRITER = frozenset({record_plan_version})
LOCK = frozenset({lock_plan_for_change})
APP = Path(__file__).resolve().parents[2] / "app"

#: Plan write routes whose handler writes no plan version itself.
NOT_A_PLAN_CHANGE: dict[str, Any] = {
    f"POST {PREFIX}/ai-create/async": Via("app.worker.tasks:create_ai_test_plan_task"),
    f"PATCH {PREFIX}/{{plan_id}}/items/{{item_id}}/execute": Exempt(
        "records a result: what happened, not what the plan is. A version holds the plan's fields and its "
        "item list (case, pinned version, place, priority), and an execution changes none of them"
    ),
    f"POST {PREFIX}/{{plan_id}}/runs": Exempt(
        "starts a run of the plan as it reads: the run copies the plan's cases and versions and changes none of them"
    ),
    f"DELETE {PREFIX}/{{plan_id}}": Exempt(
        "removes the plan and its history with it: there is no plan left for a version to belong to. The audit "
        "trail records the deletion, with the plan's name, status and version"
    ),
}

#: Functions that build a new plan (no existing plan to lock, so no baseline to write first).
CREATES_THE_PLAN = frozenset({
    "app.services.test_management_service:create_test_plan",
    "app.services.test_management_service:clone_test_plan",
    "app.routers.test_management_plans:ai_create_plan",
    "app.worker.tasks:create_ai_test_plan_task",
})

#: The routes of those functions: the plan a clone is made from is read, never changed.
MAKES_A_NEW_PLAN = frozenset({f"POST {PREFIX}", f"POST {PREFIX}/ai-create", f"POST {PREFIX}/{{plan_id}}/clone"})

PLAN_MODELS = frozenset({"TestPlan", "TestPlanItem"})
ITEM_DEFINITION = frozenset({"pinned_case_version", "order_index", "priority_override"})


def plan_write_routes() -> dict[str, Callable[..., Any]]:
    from app.main import app

    routes: dict[str, Callable[..., Any]] = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        endpoint = getattr(route, "endpoint", None)
        methods: Iterable[str] = getattr(route, "methods", None) or ()
        if endpoint is None or not path.startswith(PREFIX):
            continue
        for method in sorted(WRITE_METHODS.intersection(methods)):
            routes[f"{method} {path}"] = endpoint
    return routes


def _task(reference: str) -> Any:
    module, attribute = reference.split(":")
    return getattr(importlib.import_module(module), attribute)


def _changes_a_plan(node: ast.AST) -> bool:
    """Does this function body build a plan / plan item, or assign an item's definition?"""
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            name = inner.func.id if isinstance(inner.func, ast.Name) else getattr(inner.func, "attr", None)
            if name in PLAN_MODELS:
                return True
        if isinstance(inner, (ast.Assign, ast.AugAssign)):
            targets = inner.targets if isinstance(inner, ast.Assign) else [inner.target]
            for target in targets:
                if (
                    isinstance(target, ast.Attribute) and target.attr in ITEM_DEFINITION
                    and isinstance(target.value, ast.Name) and target.value.id == "item"
                ):
                    return True
    return False


def plan_builders() -> dict[str, Any]:
    """``module:function`` → the function, for every top-level function of ``app/`` that changes a plan."""
    found: dict[str, Any] = {}
    for path in sorted(APP.rglob("*.py")):
        if "/models/" in path.as_posix():
            continue
        source = path.read_text(encoding="utf-8")
        if not any(name in source for name in (*PLAN_MODELS, *ITEM_DEFINITION)):
            continue
        module_name = "app." + ".".join(path.relative_to(APP).with_suffix("").parts)
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _changes_a_plan(node):
                module = importlib.import_module(module_name)
                found[f"{module_name}:{node.name}"] = getattr(module, node.name)
    return found


@pytest.fixture(scope="module")
def routes() -> dict[str, Callable[..., Any]]:
    return plan_write_routes()


@pytest.fixture(scope="module")
def builders() -> dict[str, Any]:
    return plan_builders()


def test_the_route_table_and_the_scan_are_the_real_ones(routes, builders):
    """A walk over an empty table, or a scan that finds nothing, would pass everything."""
    for known in (
        f"POST {PREFIX}", f"PATCH {PREFIX}/{{plan_id}}", f"POST {PREFIX}/{{plan_id}}/items",
        f"POST {PREFIX}/{{plan_id}}/items/bulk", f"POST {PREFIX}/{{plan_id}}/items/pin-latest",
        f"DELETE {PREFIX}/{{plan_id}}/items/{{item_id}}", f"POST {PREFIX}/{{plan_id}}/restore",
        f"POST {PREFIX}/ai-create",
    ):
        assert known in routes, known
    assert len(routes) >= 10
    for known in (
        "app.services.test_management_service:create_test_plan",
        "app.services.test_management_service:add_test_plan_item",
        "app.services.test_plan_change_service:add_test_plan_items",
        "app.services.test_plan_change_service:pin_plan_items_to_latest",
        "app.services.test_plan_change_service:restore_plan_version",
        "app.routers.test_management_plans:ai_create_plan",
        "app.worker.tasks:create_ai_test_plan_task",
    ):
        assert known in builders, known


def test_the_walk_tells_a_plan_change_from_a_read_and_from_an_execution():
    from app.routers.test_management_plans import get_plan_history, record_execution, update_plan
    from app.services.test_management_service import record_test_plan_execution

    assert reaches(update_plan, WRITER), "through update_test_plan"
    assert not reaches(get_plan_history, WRITER), "reading the history is not writing it"
    assert not reaches(record_execution, WRITER) and not reaches(record_test_plan_execution, WRITER)


def test_every_plan_write_route_writes_a_version(routes):
    silent = sorted(
        key for key, endpoint in routes.items()
        if key not in NOT_A_PLAN_CHANGE and not reaches(endpoint, WRITER)
    )
    assert silent == [], (
        "These plan write routes never call record_plan_version, so the change is missing from the plan's "
        "history. End the change with record_plan_version, or list the route in NOT_A_PLAN_CHANGE with the "
        f"task that does or the reason it changes nothing a version holds: {silent}"
    )


def test_every_function_that_builds_or_changes_plan_items_writes_a_version(builders):
    silent = sorted(key for key, func in builders.items() if not reaches(func, WRITER))
    assert silent == [], (
        "These functions build a TestPlan / TestPlanItem or assign an item's pin, place or priority without "
        f"calling record_plan_version: {silent}"
    )


def test_a_change_to_an_existing_plan_locks_it_and_writes_its_baseline_first(routes, builders):
    """``lock_plan_for_change`` is the only caller of ``ensure_plan_baseline`` outside the backfill."""
    from app.services import test_plan_history_service as history_service

    assert reaches(lock_plan_for_change, frozenset({history_service.ensure_plan_baseline}))
    unlocked = sorted(
        key for key, func in builders.items()
        if key not in CREATES_THE_PLAN and not reaches(func, LOCK)
    )
    assert unlocked == [], (
        f"These functions change an existing plan without lock_plan_for_change: {unlocked}. A plan from before "
        "plan history would get its first version AFTER the change, so the history would begin with it."
    )
    for key, endpoint in routes.items():
        if key in NOT_A_PLAN_CHANGE or key in MAKES_A_NEW_PLAN:
            continue
        assert reaches(endpoint, LOCK), key


def test_the_exceptions_are_real_and_current(routes, builders):
    stale = sorted(key for key in (*NOT_A_PLAN_CHANGE, *MAKES_A_NEW_PLAN) if key not in routes)
    assert stale == [], f"listed routes that no longer exist: {stale}"
    for key, entry in NOT_A_PLAN_CHANGE.items():
        assert not reaches(routes[key], WRITER), (
            f"{key} now writes a plan version itself: remove it from NOT_A_PLAN_CHANGE"
        )
        if isinstance(entry, Via):
            assert reaches(_task(entry.task), WRITER), f"{entry.task} (for {key}) writes no plan version"
        else:
            assert isinstance(entry, Exempt) and len(entry.reason) > 20, key
    gone = sorted(key for key in CREATES_THE_PLAN if key not in builders)
    assert gone == [], f"listed plan creators that no longer exist: {gone}"
    for key in CREATES_THE_PLAN:
        assert not reaches(builders[key], LOCK), f"{key} now locks an existing plan: remove it from CREATES_THE_PLAN"
