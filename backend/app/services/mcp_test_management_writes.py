"""TM-8 W2: what an assistant may write in Test Management, once a person approved it.

Three actions of the MCP write approval (``mcp_write_approval_service``):

* ``case.create``: a new test case. It is a Draft, whatever is asked.
* ``case.update``: an edit of a test case at a version the assistant has read.
* ``plan_run.record_result``: a result for one test case of a test plan run.

The values a person reviews are the ones the route's own request model reads:
a proposal that the route could only refuse is refused before anybody is
asked. A field that is not listed in ``FIELDS`` cannot be proposed. Test data
values (``parameters``) are left out on purpose: a masked value would be
stored in the approval, in clear text, until it is decided.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestPlan, TestPlanRun, TestPlanRunItem
from app.models.schemas import (
    ManagedTestCaseCreate,
    ManagedTestCaseUpdate,
    TestPlanRunResultCreate,
    case_field_rules,
)
from app.services import test_plan_run_vocab as run_words

CREATE = "case.create"
UPDATE = "case.update"
RECORD = "plan_run.record_result"
ACTIONS = frozenset({CREATE, UPDATE, RECORD})

_CONTENT = frozenset({
    "title", "description", "objective", "preconditions", "steps", "expected_result", "test_data", "test_type",
    "priority", "severity", "feature_area", "suite_name", "tags", "estimated_duration_minutes",
})
#: action -> what may be proposed.
FIELDS: dict[str, frozenset[str]] = {
    CREATE: _CONTENT | {"project_id"},
    UPDATE: _CONTENT | {"case_id", "expected_version", "change_summary"},
    RECORD: frozenset({"plan_run_id", "run_item_id", "status", "notes", "duration_minutes", "steps"}),
}
#: action -> the ids among them. Those the model does not have are in the route's path.
IDS: dict[str, frozenset[str]] = {
    CREATE: frozenset({"project_id"}),
    UPDATE: frozenset({"case_id"}),
    RECORD: frozenset({"plan_run_id", "run_item_id"}),
}
_MODELS: dict[str, type[BaseModel]] = {
    CREATE: ManagedTestCaseCreate, UPDATE: ManagedTestCaseUpdate, RECORD: TestPlanRunResultCreate,
}
_PATH_IDS = {UPDATE: IDS[UPDATE], RECORD: IDS[RECORD]}


def _refused(code: str, status_code: int, message: str) -> Exception:
    from app.services.mcp_write_approval_service import ApprovalRefused  # noqa: PLC0415 - it imports this module

    return ApprovalRefused(code, status_code, message)


def _reason(error: ValidationError) -> str:
    """The first thing that is wrong, by field; never the value that was sent."""
    first = error.errors(include_url=False, include_context=False, include_input=False)[0]
    where = ".".join(str(part) for part in first["loc"])
    said = str(first["msg"]).removeprefix("Value error, ")
    return f"{where}: {said}" if where else said


def canonical(action: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """The arguments as the route reads them, or a refusal that says what is wrong with them.

    Used on the proposal and on the request that carries the approval, so the
    two compare equal exactly when the same thing would be saved.
    """
    ids = {name: arguments[name] for name in _PATH_IDS.get(action, ()) if name in arguments}
    try:
        read = _MODELS[action].model_validate({name: value for name, value in arguments.items() if name not in ids})
    except ValidationError as error:
        raise _refused("arguments_invalid", 422, _reason(error)) from None
    values = read.model_dump(mode="json", exclude_unset=True)
    if action == UPDATE:
        for field, rule in case_field_rules().items():
            if values.get(field) is not None:
                try:
                    values[field] = rule(values[field])
                except ValueError as error:
                    raise _refused("arguments_invalid", 422, str(error)) from None
        if not set(values) & _CONTENT:
            raise _refused("arguments_invalid", 422, "Name at least one field to change.")
    if action == RECORD and not values.get("status") and not values.get("steps"):
        raise _refused("arguments_invalid", 422, run_words.RESULT_NEEDED)
    return {**ids, **values}


def _id(arguments: dict[str, Any], name: str) -> uuid.UUID:
    from app.services.mcp_write_approval_service import _uuid  # noqa: PLC0415

    return _uuid(arguments, name)


async def lock_target(db: AsyncSession, action: str, arguments: dict[str, Any]) -> None:
    """Lock what the write depends on, in the order the write itself locks it (a plan before its run)."""
    if action == UPDATE:
        await db.execute(
            select(ManagedTestCase.id).where(ManagedTestCase.id == _id(arguments, "case_id")).with_for_update()
        )
    elif action == RECORD:
        run_id = _id(arguments, "plan_run_id")
        plan_of_run = select(TestPlanRun.plan_id).where(TestPlanRun.id == run_id).scalar_subquery()
        await db.execute(select(TestPlan.id).where(TestPlan.id == plan_of_run).with_for_update())
        await db.execute(select(TestPlanRun.id).where(TestPlanRun.id == run_id).with_for_update())


async def _case(db: AsyncSession, arguments: dict[str, Any]) -> Any:
    case = (await db.execute(
        select(ManagedTestCase.project_id, ManagedTestCase.version, ManagedTestCase.status)
        .where(ManagedTestCase.id == _id(arguments, "case_id"))
    )).one_or_none()
    if case is None:
        raise _refused("target_not_found", 404, "There is no test case with this id.")
    return case


async def _run_item(db: AsyncSession, arguments: dict[str, Any]) -> Any:
    row = (await db.execute(
        select(
            TestPlanRun.project_id, TestPlanRun.name, TestPlanRun.state,
            TestPlanRunItem.status, TestPlanRunItem.result_count, TestPlanRunItem.case_version,
        )
        .join(TestPlanRunItem, TestPlanRunItem.run_id == TestPlanRun.id)
        .where(TestPlanRun.id == _id(arguments, "plan_run_id"), TestPlanRunItem.id == _id(arguments, "run_item_id"))
    )).one_or_none()
    if row is None:
        raise _refused("target_not_found", 404, "There is no such test case in this test plan run.")
    return row


async def project_and_state(
    db: AsyncSession, action: str, arguments: dict[str, Any],
) -> tuple[uuid.UUID, list[Any]]:
    """The project that owns the target, and what must not change between the proposal and the write.

    It runs before the caller's role in that project is known, so its refusals say nothing about the target.
    """
    if action == CREATE:
        project_id = _id(arguments, "project_id")
        return project_id, [str(project_id)]
    if action == UPDATE:
        case = await _case(db, arguments)
        return case.project_id, [arguments["case_id"], case.version, case.status]
    row = await _run_item(db, arguments)
    return row.project_id, [
        arguments["plan_run_id"], arguments["run_item_id"], row.state, row.status, row.result_count, row.case_version,
    ]


async def check_can_be_written(
    db: AsyncSession, action: str, arguments: dict[str, Any], project_id: uuid.UUID, user: Any,
) -> None:
    """Refuse a proposal that could not be saved, before a person is asked. The caller may read the project.

    Only on the proposal: a target that changes later no longer matches the state that was reviewed.
    """
    if action == UPDATE:
        from app.services.test_case_lifecycle_service import RETIRED_STATES  # noqa: PLC0415 - it imports the approvals

        case = await _case(db, arguments)
        if case.status in RETIRED_STATES:
            raise _refused("target_closed", 409, f"This test case is {case.status} and cannot be edited.")
        if case.version != arguments["expected_version"]:
            raise _refused(
                "target_changed", 409,
                f"The test case is at version {case.version}, not {arguments['expected_version']}. "
                "Read it again, then propose the edit against that version.",
            )
    elif action == RECORD:
        from app.services.test_plan_run_service import checked_result, require_runs  # noqa: PLC0415

        try:
            await require_runs(db, project_id, user)
            row = await _run_item(db, arguments)
            if row.state == run_words.CLOSED:
                raise _refused("target_closed", 409, run_words.RUN_CLOSED.format(name=row.name))
            item = await db.get_one(TestPlanRunItem, _id(arguments, "run_item_id"))
            await checked_result(
                db, item, project_id, user, status=arguments.get("status"), notes=arguments.get("notes"),
                steps=[(step["step_number"], step["status"], step.get("note")) for step in arguments.get("steps") or []],
            )
        except HTTPException as refusal:
            raise _refused("arguments_invalid", refusal.status_code, str(refusal.detail)) from None


def short_id(case_id: Any) -> str:
    return f"TC-{str(case_id)[:6].upper()}"


async def describe(
    db: AsyncSession, action: str, arguments: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """What the reviewer reads beside the ids: the target in words, and what an edit replaces."""
    if not arguments:
        return None
    if action == CREATE:
        return {"target": "A new test case. It is saved as a draft.", "current": None}
    if action == UPDATE:
        case = await db.get(ManagedTestCase, _id(arguments, "case_id"))
        if case is None:
            return None
        changed = sorted(set(arguments) & _CONTENT)
        return {
            "target": f"{short_id(case.id)} {case.title} (version {case.version}, {case.status})",
            "current": {field: getattr(case, field) for field in changed},
        }
    row = (await db.execute(
        select(TestPlanRunItem, TestPlanRun.name, TestPlan.name)
        .join(TestPlanRun, TestPlanRun.id == TestPlanRunItem.run_id)
        .join(TestPlan, TestPlan.id == TestPlanRun.plan_id)
        .where(TestPlanRunItem.id == _id(arguments, "run_item_id"))
    )).one_or_none()
    if row is None:
        return None
    item, run_name, plan_name = row
    return {
        "target": f"{short_id(item.test_case_id)} {item.case_title} (version {item.case_version}) "
                  f"in {run_name} of {plan_name}",
        "current": {"status": item.status, "results recorded": item.result_count},
    }
