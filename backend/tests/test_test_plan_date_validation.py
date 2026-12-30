"""TL-13: invalid schedules never become plan changes or audit events."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.schemas import TestPlanCreate as PlanCreate, TestPlanUpdate as PlanUpdate
from app.services import test_management_service as service


@pytest.mark.asyncio
async def test_create_rejects_reversed_dates_before_staging_anything(monkeypatch):
    from app.core import deps

    monkeypatch.setattr(deps, "resolve_project_scope", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(service, "audit_event", audit)
    monkeypatch.setattr(service, "record_plan_version", AsyncMock())
    db = SimpleNamespace(get=AsyncMock(return_value=object()), add=Mock(), flush=AsyncMock())
    payload = PlanCreate(
        project_id=uuid4(), name="Synthetic date validation",
        planned_start_date="2026-12-31", planned_end_date="2026-12-01",
    )
    with pytest.raises(HTTPException) as error:
        await service.create_test_plan(db, payload, SimpleNamespace(id=uuid4()))
    assert error.value.status_code == 422
    assert error.value.detail == "Planned end must be on or after planned start."
    db.add.assert_not_called()
    db.flush.assert_not_awaited()
    audit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"planned_end_date": "2026-12-01"},
    {"planned_start_date": "2027-01-01"},
])
async def test_partial_update_checks_the_persisted_other_boundary(monkeypatch, changes):
    plan = SimpleNamespace(
        id=uuid4(), project_id=uuid4(), version=1, assigned_to_id=None, status="draft",
        planned_start_date=datetime(2026, 12, 15, tzinfo=timezone.utc),
        planned_end_date=datetime(2026, 12, 31, tzinfo=timezone.utc),
    )
    before = vars(plan).copy()
    monkeypatch.setattr(service, "lock_plan_for_change", AsyncMock(return_value=plan))
    audit, version = AsyncMock(), AsyncMock()
    monkeypatch.setattr(service, "audit_event", audit)
    monkeypatch.setattr(service, "record_plan_version", version)
    with pytest.raises(HTTPException) as error:
        await service.update_test_plan(AsyncMock(), plan.id, PlanUpdate(**changes), SimpleNamespace(id=uuid4()))
    assert error.value.status_code == 422
    assert vars(plan) == before
    audit.assert_not_awaited()
    version.assert_not_awaited()


@pytest.mark.parametrize(("start", "end"), [
    (None, "2026-12-01"),
    ("2026-12-31", None),
    ("2026-12-31", "2026-12-31"),
    ("2026-12-01", "2026-12-31T00:00:00+00:00"),
    ("2026-12-01T09:00:00+02:00", "2026-12-01T08:00:00+00:00"),
])
def test_open_equal_and_ordered_schedules_remain_valid(start, end):
    service._validate_planned_dates(
        datetime.fromisoformat(start) if start else None,
        datetime.fromisoformat(end) if end else None,
    )


@pytest.mark.asyncio
async def test_clearing_a_boundary_does_not_reuse_its_old_value(monkeypatch):
    plan = SimpleNamespace(
        id=uuid4(), project_id=uuid4(), version=1, assigned_to_id=None, status="draft",
        planned_start_date=datetime(2026, 12, 31, tzinfo=timezone.utc),
        planned_end_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(service, "lock_plan_for_change", AsyncMock(return_value=plan))
    monkeypatch.setattr(service, "audit_event", AsyncMock())
    monkeypatch.setattr(service, "record_plan_version", AsyncMock())
    result = await service.update_test_plan(
        AsyncMock(), plan.id, PlanUpdate(planned_start_date=None), SimpleNamespace(id=uuid4()),
    )
    assert result.planned_start_date is None


def test_create_endpoint_reports_422_and_does_not_commit(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core import deps
    from app.db.postgres import get_db
    from app.routers import test_management_plans as plans

    monkeypatch.setattr(deps, "resolve_project_scope", AsyncMock())
    monkeypatch.setattr(service, "audit_event", AsyncMock())
    monkeypatch.setattr(service, "record_plan_version", AsyncMock())
    # Keep the pre-fix success path complete: the regression must fail on its
    # HTTP status, not because an unrelated mocked database method is missing.
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(plans, "row", lambda plan, schema: {
        "id": uuid4(), "project_id": plan.project_id, "name": plan.name,
        "status": "draft", "ai_generated": False, "total_cases": 0,
        "executed_cases": 0, "passed_cases": 0, "failed_cases": 0,
        "blocked_cases": 0, "created_at": now, "updated_at": now,
    })
    db = AsyncMock()
    db.get.return_value = object()
    db.add = Mock()
    actor = SimpleNamespace(id=uuid4(), role="QA_LEAD", is_active=True, api_key_project_id=None)
    app = FastAPI()
    app.include_router(plans.router, prefix="/plans-api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[deps.get_current_active_user] = lambda: actor
    response = TestClient(app).post("/plans-api/plans", json={
        "project_id": str(uuid4()), "name": "Synthetic schedule",
        "planned_start_date": "2026-12-31", "planned_end_date": "2026-12-01",
    })
    assert response.status_code == 422
    assert response.json()["detail"] == "Planned end must be on or after planned start."
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
