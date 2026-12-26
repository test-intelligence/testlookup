"""An edit may change a field or leave it out. It may not empty a field that must have a value.

An update schema marks every field Optional, so a null got through to the database: the edit ended in a 500, and a
JSON column even stored it. Every partial update of the app is tried here with every such field of its schema.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import inspect

from app.models import schemas
from app.models.postgres import (
    DigestSubscription, ManagedTestCase, Project, ProjectActivityEvent, ProjectMember, ReleaseGatePolicy, SavedView,
    ServiceOwnershipRule, SSOConfiguration, TestCaseAuditLog, TestCaseVersion, TestPlan, TestPlanItem, TestPlanVersion, TestStrategy,
    TestStrategyVersion, User,
)
from app.routers import digests, ownership, release_gate_policies, saved_views, sso
from app.services import test_management_ai_service as strategies
from app.services import test_management_service as cases
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions


class Edit:
    """One partial update: the row it changes, the schema of its body and the call."""

    def __init__(self, model, schema, call, *, null_keeps=(), body=None, **values):
        self.model, self.schema, self.call, self.values, self.body = model, schema, call, values, body or {}
        columns = inspect(model).columns
        self.required = [
            name for name in schema.model_fields
            if name in columns and not columns[name].nullable and name not in null_keeps and name not in self.body
        ]


EDITS = {
    "digest": Edit(
        DigestSubscription, schemas.DigestSubscriptionUpdate,
        lambda w, row, body: digests.update_subscription(row.id, body, db=w.db, current_user=w.admin),
        name="Weekly", schedule="WEEKLY", channel="email"),
    "ownership rule": Edit(
        ServiceOwnershipRule, schemas.OwnershipRuleUpdate,
        lambda w, row, body: ownership.update_ownership_rule(
            w.project_id, row.id, body, db=w.db, current_user=w.admin, _=w.admin),
        match_type="path", match_pattern="cart/*", service_name="Cart", team_name="Checkout"),
    "release gate": Edit(
        ReleaseGatePolicy, schemas.ReleaseGatePolicyUpdate,
        lambda w, row, body: release_gate_policies.update_policy(row.id, body, current_user=w.admin, db=w.db),
        name="Gate", version=1, rules={}, is_draft=True, is_active=False),
    "saved view": Edit(
        SavedView, schemas.SavedViewUpdate,
        lambda w, row, body: saved_views.update_saved_view(row.id, body, db=w.db, current_user=w.admin),
        name="Mine", page="failures", filters={"days": 7}),
    "sign-in provider": Edit(
        SSOConfiguration, schemas.SSOConfigUpdate,
        lambda w, row, body: sso.update_sso_config(
            row.id, body, SimpleNamespace(client=None), current_user=w.admin, db=w.db),
        null_keeps=("link_existing_accounts_by_email",),
        display_name="Corporate", idp_entity_id="urn:idp", idp_sso_url="https://idp.example.com",
        idp_certificate="x", sp_entity_id="urn:sp", sp_acs_url="https://sp.example.com"),
    "strategy": Edit(
        TestStrategy, schemas.TestStrategyUpdate,
        lambda w, row, body: strategies.update_strategy(w.db, row.id, body, w.admin), name="Checkout"),
    "test case": Edit(
        ManagedTestCase, schemas.ManagedTestCaseUpdate,
        lambda w, row, body: cases.update_managed_test_case(w.db, row.id, body, w.admin),
        body={"expected_version": 1}, title="Pays with a card"),
    "test plan": Edit(
        TestPlan, schemas.TestPlanUpdate,
        lambda w, row, body: cases.update_test_plan(w.db, row.id, body, w.admin),
        null_keeps=("status",), name="Release 4"),
}


@pytest.fixture
async def world(monkeypatch):
    aware_datetimes(monkeypatch)
    async with sqlite_sessions(
        *(edit.model for edit in EDITS.values()), Project, ProjectActivityEvent, ProjectMember, TestCaseAuditLog,
        TestCaseVersion, TestPlanItem, TestPlanVersion, TestStrategyVersion, User,
    ) as maker, maker() as db:
        admin = User(id=uuid.uuid4(), email="ada@example.com", username="ada", hashed_password="x", role="ADMIN",
                     is_active=True)
        project = Project(id=uuid.uuid4(), name="Shop", slug="shop")
        db.add_all([admin, project])
        await db.commit()
        yield SimpleNamespace(db=db, admin=admin, project_id=project.id)


async def _row(world, edit: Edit):
    columns = inspect(edit.model).columns
    owner = {name: world.admin.id for name in ("user_id", "created_by") if name in columns}
    row = edit.model(id=uuid.uuid4(), **{**owner, **edit.values})
    if "project_id" in columns:
        row.project_id = world.project_id
    world.db.add(row)
    await world.db.commit()
    return row


def test_every_edit_has_a_field_that_must_have_a_value():
    assert {name for name, edit in EDITS.items() if not edit.required} == set()


@pytest.mark.parametrize(("name", "field"), [(name, field) for name, edit in EDITS.items() for field in edit.required])
async def test_a_null_for_a_required_value_is_refused_and_changes_nothing(world, name, field):
    edit = EDITS[name]
    row = await _row(world, edit)
    stored = getattr(row, field)
    with pytest.raises(HTTPException) as refused:
        await edit.call(world, row, edit.schema(**edit.body, **{field: None}))
    assert refused.value.status_code == 422
    assert refused.value.detail == f"{field} cannot be empty"
    await world.db.commit()
    await world.db.refresh(row)
    assert stored is not None and getattr(row, field) == stored


@pytest.mark.parametrize(("name", "field"), [("test plan", "status"), ("sign-in provider", "link_existing_accounts_by_email")])
async def test_where_a_null_means_keep_it_the_value_is_kept(world, monkeypatch, name, field):
    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(sso, "log_identity_event", nothing)
    monkeypatch.setattr(sso, "_config_response", nothing, raising=False)
    edit = EDITS[name]
    row = await _row(world, edit)
    stored = getattr(row, field)
    await edit.call(world, row, edit.schema(**{field: None}))
    assert stored is not None and getattr(row, field) == stored
