"""M16 regressions for stale lifecycle actions and test-plan integrity."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models import schemas
from app.services import test_case_lifecycle_service as lifecycle
from app.services import test_management_service as service
from app.services import test_plan_run_service as runs


@pytest.mark.asyncio
async def test_case_edit_refuses_a_stale_case_version(monkeypatch) -> None:
    case = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        title="Current title",
        status="draft",
        version=8,
    )
    monkeypatch.setattr(
        service,
        "get_test_case_or_404",
        AsyncMock(return_value=case),
    )
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await service.update_managed_test_case(
            db,
            case.id,
            schemas.ManagedTestCaseUpdate(
                expected_version=7,
                title="Stale replacement",
            ),
            SimpleNamespace(id=uuid.uuid4()),
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == {
        "current_version": 8,
        "expected_version": 7,
        "message": "Test case changed; refresh before saving edits",
    }
    assert case.title == "Current title"


@pytest.mark.asyncio
async def test_lifecycle_transition_refuses_a_stale_case_version(monkeypatch) -> None:
    case = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="draft",
        version=8,
        author_id=uuid.uuid4(),
        reviewer_id=None,
    )
    actor = SimpleNamespace(id=case.author_id, role="qa_engineer")
    monkeypatch.setattr(lifecycle, "_lock_case", AsyncMock(return_value=case))
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc:
        await lifecycle.transition(
            db,
            case.id,
            lifecycle.LifecycleAction.REQUEST_REVIEW,
            actor,
            expected_version=7,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == {
        "current_version": 8,
        "expected_version": 7,
        "message": "Test case changed; refresh before applying this action",
    }
    db.add.assert_not_called()
    db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_plan_item_refuses_a_case_from_another_project(monkeypatch) -> None:
    plan = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    foreign_case_id = uuid.uuid4()
    get_plan = AsyncMock(return_value=plan)
    monkeypatch.setattr(service, "get_plan_or_404", get_plan)
    monkeypatch.setattr(service, "ensure_plan_baseline", AsyncMock(return_value=False))
    db = AsyncMock()
    # TM-3 V4: the case is read with its version in one statement, scoped to the
    # plan's project; a case of another project comes back as no row.
    statements: list[str] = []

    async def execute(statement):
        statements.append(str(statement))
        return SimpleNamespace(first=lambda: None)

    db.execute.side_effect = execute

    with pytest.raises(HTTPException) as exc:
        await service.add_test_plan_item(
            db,
            plan.id,
            schemas.TestPlanItemCreate(test_case_id=foreign_case_id),
            SimpleNamespace(id=uuid.uuid4()),
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Test case not found"
    get_plan.assert_awaited_once_with(db, plan.id, for_update=True)
    assert len(statements) == 1 and "managed_test_cases.project_id" in statements[0]
    db.add.assert_not_called()


def test_plan_execution_status_is_a_closed_vocabulary() -> None:
    with pytest.raises(ValidationError):
        schemas.ExecuteTestPlanItemRequest(execution_status="green")


def test_transition_request_requires_expected_version() -> None:
    with pytest.raises(ValidationError):
        schemas.TestCaseTransitionRequest(action="deprecate")


def _actor() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        full_name="Plan Operator",
        username="operator",
    )


@pytest.mark.asyncio
async def test_plan_membership_and_execution_write_audit_rows(monkeypatch) -> None:
    plan = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    case_id = uuid.uuid4()
    item = SimpleNamespace(
        id=uuid.uuid4(),
        plan_id=plan.id,
        test_case_id=case_id,
        execution_status="not_run",
        execution_notes=None,
        actual_duration_minutes=None,
        executed_by_id=None,
        executed_at=None,
        pinned_case_version=None,   # TM-3 V4 (0284): an item from before pinning follows the live case
    )
    actor = _actor()
    db = AsyncMock()

    get_plan = AsyncMock(return_value=plan)
    monkeypatch.setattr(service, "get_plan_or_404", get_plan)
    monkeypatch.setattr(service, "get_plan_item_or_404", AsyncMock(return_value=item))
    monkeypatch.setattr(service, "recompute_plan_counts", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(service, "audit_event", audit)
    # TM-3 V1: removing an item is a new plan version; recording a result is not.
    baseline = AsyncMock(return_value=False)
    version = AsyncMock()
    monkeypatch.setattr(service, "ensure_plan_baseline", baseline)
    monkeypatch.setattr(service, "record_plan_version", version)

    await service.remove_test_plan_item(db, plan.id, item.id, actor)
    baseline.assert_awaited_once_with(db, plan)
    version.assert_awaited_once_with(db, plan, actor, "items_removed")
    baseline.reset_mock()
    version.reset_mock()
    audit.assert_awaited_once_with(
        db,
        "test_plan_item",
        item.id,
        plan.project_id,
        "removed",
        actor,
        old_values={
            "plan_id": str(plan.id),
            "test_case_id": str(case_id),
        },
    )

    # TM-5 X2: the same result goes into the plan's current run, under the audit row written here.
    run = SimpleNamespace(id=uuid.uuid4())
    find_run = AsyncMock(return_value=(run, True))
    add_result = AsyncMock()
    monkeypatch.setattr(runs, "run_for_a_plan_result", find_run)
    monkeypatch.setattr(runs, "add_plan_result", add_result)
    audit.reset_mock()
    db.scalar.return_value = None  # no PR review restriction on this case
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: 3)
    await service.record_test_plan_execution(
        db,
        plan.id,
        item.id,
        "passed",
        "verified",
        3,
        actor,
    )
    audit.assert_awaited_once_with(
        db,
        "test_plan_item",
        item.id,
        plan.project_id,
        "executed",
        actor,
        old_values={
            "execution_status": "not_run",
            "execution_notes": None,
            "actual_duration_minutes": None,
            "executed_by_id": None,
            "executed_at": None,
        },
        new_values={
            "execution_status": "passed",
            "execution_notes": "verified",
            "actual_duration_minutes": 3,
            "executed_by_id": str(actor.id),
            "executed_at": item.executed_at.isoformat(),
        },
    )
    find_run.assert_awaited_once_with(db, plan, actor)
    add_result.assert_awaited_once_with(db, plan, run, item, actor, audit_id=audit.return_value, enabled=True)
    assert get_plan.await_args_list == [
        call(db, plan.id, for_update=True),
        call(db, plan.id, for_update=True),
    ]
    assert item.executed_case_version == 3
    # Recording a result changes what happened, not what the plan is: no version, no baseline.
    version.assert_not_awaited()
    baseline.assert_not_awaited()


@pytest.mark.asyncio
async def test_adding_plan_membership_writes_attributable_audit(monkeypatch) -> None:
    plan = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    case_id = uuid.uuid4()
    actor = _actor()
    db = AsyncMock()
    # TM-3 V4: the case and its current version in one statement, then two
    # scalars: is the case already in the plan (no), the plan's last place (none).
    db.execute.return_value = SimpleNamespace(first=lambda: SimpleNamespace(id=case_id, version=4))
    db.scalar.side_effect = [None, None]
    item_id = uuid.uuid4()

    def add_with_identity(item) -> None:
        item.id = item_id

    db.add = add_with_identity

    get_plan = AsyncMock(return_value=plan)
    monkeypatch.setattr(service, "get_plan_or_404", get_plan)
    monkeypatch.setattr(service, "recompute_plan_counts", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(service, "audit_event", audit)
    baseline = AsyncMock(return_value=False)
    version = AsyncMock()
    monkeypatch.setattr(service, "ensure_plan_baseline", baseline)
    monkeypatch.setattr(service, "record_plan_version", version)
    show = AsyncMock()
    monkeypatch.setattr(runs, "show_the_current_run", show)

    result = await service.add_test_plan_item(
        db,
        plan.id,
        schemas.TestPlanItemCreate(test_case_id=case_id),
        actor,
    )

    assert result.id == item_id
    assert result.pinned_case_version == 4      # planned with the case as it reads now
    assert result.order_index == 0              # an empty plan's first place
    get_plan.assert_awaited_once_with(db, plan.id, for_update=True)
    baseline.assert_awaited_once_with(db, plan)
    version.assert_awaited_once_with(db, plan, actor, "items_added")
    show.assert_awaited_once_with(db, plan, actor)      # TM-5 X2: a case its run already holds shows its result
    audit.assert_awaited_once_with(
        db,
        "test_plan_item",
        item_id,
        plan.project_id,
        "added",
        actor,
        new_values={
            "plan_id": str(plan.id),
            "test_case_id": str(case_id),
            "pinned_case_version": 4,
        },
    )
