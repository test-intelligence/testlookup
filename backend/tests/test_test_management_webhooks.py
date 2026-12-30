"""TM-4 A7: what test-management webhooks say, and that nothing changes a case's status without one.

The deliveries themselves are proved on PostgreSQL in
``tests/integration/test_test_management_webhooks_postgres.py``.
"""
from __future__ import annotations

import ast
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import test_management_webhooks as hooks
from app.services.webhook_service import SUPPORTED_EVENTS

APP = Path(__file__).resolve().parents[1] / "app"
NOW = datetime(2026, 12, 27, 9, 30, tzinfo=timezone.utc)
#: Text a person typed, or a person: a payload never carries it.
PRIVATE = "Ada Lovelace asked for this"


def _row(**fields):
    """A row whose free text and people all say ``PRIVATE``."""
    private = dict.fromkeys(
        ("description", "objective", "notes", "reason", "steps", "created_by", "approved_by", "closed_by",
         "assigned_to", "source_label", "build", "release_name", "needs_update_reason"), PRIVATE)
    return SimpleNamespace(**{**private, "id": uuid.uuid4(), "project_id": uuid.uuid4(), **fields})


def _payloads():
    plan = _row(name="Sprint 42", version=3, status="completed")
    case = _row(title="Pay by card", version=4, status="approved")
    change = hooks.case_payload(case, previous_status="under_review", action="approve", changed_at=NOW)
    run = _row(name="Run 1", number=1, release_id=None, environment_name="Staging", closed_at=NOW)
    baseline = _row(name="Release 2.4", source_kind="plan", item_count=2, content_digest="d" * 64,
                    release_id=uuid.uuid4(), supersedes_id=None)
    return {
        "test_case.status_changed": change,
        "test_case.approved": {**change, "approved_at": change["changed_at"]},
        "test_case.imported": hooks.import_payload(uuid.uuid4(), uuid.uuid4(), {"created": 2}, imported_at=NOW),
        "test_case.import_undone": hooks.undo_payload(uuid.uuid4(), uuid.uuid4(), {"deprecated": 2}, undone_at=NOW),
        "test_plan.completed": hooks.plan_payload(plan, completed_at=NOW),
        "test_plan_run.closed": hooks.plan_run_payload(plan, run, {"total": 2, "not_run": 1, "passed": 1}),
        "baseline.created": hooks.baseline_payload(baseline, created_at=NOW),
    }


@pytest.mark.parametrize("event_type", sorted(_payloads()))
def test_a_payload_has_the_fields_its_description_lists_and_nothing_a_person_wrote(event_type):
    payload = _payloads()[event_type]
    listed = SUPPORTED_EVENTS[event_type].split("data:")[1]
    words = set(re.findall(r"[a-z_]+", re.sub(r"\{.*?\}|\(.*?\)", "", listed))) - {"and"}
    assert set(payload) == words
    assert PRIVATE not in str(payload)
    assert payload["deep_link"].startswith(f"{settings.public_base_url}/test-management?")


async def test_offline_no_session_is_touched():
    assert settings.AI_OFFLINE_MODE is True
    nothing = object()  # any use of it raises
    case = _row(title="Pay by card", version=2, status="approved")
    run = _row(name="Run 1", number=1, release_id=None, environment_name=None, closed_at=NOW)
    await hooks.case_status_changed(nothing, case, previous_status="draft", action="approve", changed_at=NOW)
    await hooks.cases_imported(nothing, uuid.uuid4(), {}, import_id=uuid.uuid4())
    await hooks.import_undone(nothing, uuid.uuid4(), {}, import_id=uuid.uuid4(), undo_id=uuid.uuid4())
    await hooks.plan_completed(nothing, case)
    await hooks.plan_run_closed(nothing, case, run, {})
    await hooks.baseline_created(nothing, case)


# ── the class, not the module ────────────────────────────────────────────────


def _functions(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _calls(node) -> set[str]:
    return {
        call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        for call in ast.walk(node) if isinstance(call, ast.Call)
    }


def _case_status_writers() -> dict[str, set[str]]:
    """Every function that assigns ``.status`` on something named like a test case: ``{where: what it calls}``."""
    found: dict[str, set[str]] = {}
    for path in APP.rglob("*.py"):
        for function in _functions(ast.parse(path.read_text(encoding="utf-8"))):
            for node in ast.walk(function):
                targets = node.targets if isinstance(node, ast.Assign) else []
                for target in targets:
                    if (isinstance(target, ast.Attribute) and target.attr == "status"
                            and getattr(target.value, "id", "") in {"test_case", "managed_case", "case", "draft", "tc"}):
                        found[f"{path.relative_to(APP).as_posix()}:{function.name}"] = _calls(function)
    return found


def test_every_writer_of_a_case_status_raises_its_webhook():
    writers = _case_status_writers()
    assert "services/test_case_lifecycle_service.py:_stage_change" in writers  # the scan still sees the writer
    silent = sorted(where for where, calls in writers.items() if "case_status_changed" not in calls)
    assert silent == []


@pytest.mark.parametrize(("path", "function", "raises"), [
    ("services/test_baseline_service.py", "create_baseline", "baseline_created"),
    ("services/test_plan_run_service.py", "close_run", "plan_run_closed"),
    ("services/test_management_service.py", "update_test_plan", "plan_completed"),
    ("services/test_case_import_service.py", "announce", "cases_imported"),
    ("services/test_case_import_undo_service.py", "announce", "import_undone"),
])
def test_each_other_event_is_raised_where_the_change_is_made(path, function, raises):
    tree = ast.parse((APP / path).read_text(encoding="utf-8"))
    [node] = [f for f in _functions(tree) if f.name == function]
    assert raises in _calls(node)
