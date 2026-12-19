"""GATE-06: share-link revocation is an ownership-or-management write.

The list endpoint may expose link metadata to ordinary run readers, but its
``can_revoke`` field and DELETE use one authorization decision:

* creators may clean up their own links after demotion or membership removal;
* non-owners need QA_LEAD in the owning project (or instance ADMIN);
* scoped keys need write authority for their own links and ``project:admin``
  for management, even when the key owner is an instance ADMIN;
* project binding is checked before either privilege; and
* every denial happens before revocation, audit staging, or commit.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytestmark = pytest.mark.regression

PROJECT = uuid.UUID("11111111-1111-4111-8111-111111111111")
OTHER = uuid.UUID("22222222-2222-4222-8222-222222222222")
CREATOR = uuid.UUID("33333333-3333-4333-8333-333333333333")
RUN = uuid.UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)


def _user(
    role: str = "QA_LEAD",
    *,
    user_id: uuid.UUID | None = None,
    bound_to: uuid.UUID | None = None,
    scopes: tuple[str, ...] | None = None,
):
    user = SimpleNamespace(
        id=user_id or uuid.uuid4(), role=role, is_active=True, username="caller"
    )
    if bound_to is not None:
        setattr(user, "_testlookup_api_key_project_id", bound_to)
    if scopes is not None:
        from app.core.deps import ApiKeyGrant

        setattr(
            user,
            "_testlookup_api_key_grant",
            ApiKeyGrant(key_id=uuid.uuid4(), scopes=scopes, expires_at=None),
        )
    return user


def _link(
    *, link_id: uuid.UUID | None = None, creator_id: uuid.UUID | None = CREATOR
):
    return SimpleNamespace(
        id=link_id or uuid.uuid4(),
        project_id=PROJECT,
        run_id=RUN,
        created_by_id=creator_id,
        created_by_name="creator",
        report_layout="executive",
        expires_at=NOW + timedelta(days=7),
        access_count=0,
        is_revoked=False,
        created_at=NOW,
    )


def _scalar(value):
    return MagicMock(scalar_one_or_none=MagicMock(return_value=value))


@pytest.fixture
def world(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core.deps import get_current_active_user
    from app.db.postgres import get_db
    from app.routers import reports

    link = _link()
    state = SimpleNamespace(
        user=_user(),
        member_role=None,
        link=link,
        links=[link],
        manager_queries=0,
    )
    db = MagicMock()
    db.commit = AsyncMock()

    async def _execute(statement, *args, **kwargs):
        text = str(statement).lower()
        if "report_share_links" in text:
            return _scalar(state.link)
        if "test_runs" in text:
            return _scalar(PROJECT)
        if "project_members" in text:
            if "project_members.role" in text:
                state.manager_queries += 1
                return _scalar(state.member_role)
            return _scalar(uuid.uuid4() if state.member_role is not None else None)
        raise AssertionError(f"unexpected query: {text}")

    db.execute = AsyncMock(side_effect=_execute)
    state.list = AsyncMock(side_effect=lambda *_args, **_kwargs: list(state.links))
    monkeypatch.setattr("app.services.share_link_service.list_share_links", state.list)

    async def _db():
        yield db

    app = FastAPI()
    app.include_router(reports.router)
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: state.user
    state.db = db
    state.http = TestClient(app, raise_server_exceptions=False)
    return state


def _revoke(world, link_id=None):
    return world.http.delete(f"/api/v1/reports/share-links/{link_id or world.link.id}")


def _list(world):
    return world.http.get(f"/api/v1/reports/runs/{RUN}/share-links")


def _audit_actions(world):
    return [call.args[0].action for call in world.db.add.call_args_list]


def _assert_denied_without_writes(world, response):
    assert response.status_code == 403, response.text
    assert world.link.is_revoked is False
    assert _audit_actions(world) == []
    world.db.commit.assert_not_awaited()


@pytest.mark.parametrize("role", ["VIEWER", "TESTER", "QA_ENGINEER"])
def test_lower_role_nonowners_are_denied_and_metadata_matches(world, role):
    world.user = _user(role)
    world.member_role = role

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is False

    _assert_denied_without_writes(world, _revoke(world))


@pytest.mark.parametrize(
    ("scopes", "expected"),
    [
        (("project:read", "project:write"), False),
        (("project:admin",), True),
    ],
)
def test_same_project_scoped_admin_needs_project_admin_to_manage(
    world, scopes, expected
):
    world.user = _user("ADMIN", bound_to=PROJECT, scopes=scopes)

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is expected

    revoked = _revoke(world)
    if not expected:
        _assert_denied_without_writes(world, revoked)
        return
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True
    assert _audit_actions(world) == ["report_share_revoked"]
    world.db.commit.assert_awaited_once()


def test_read_only_key_can_list_metadata_but_cannot_revoke(world):
    world.user = _user("ADMIN", bound_to=PROJECT, scopes=("project:read",))

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is False

    _assert_denied_without_writes(world, _revoke(world))


def test_demoted_creator_has_matching_metadata_and_can_revoke(world):
    world.user = _user("VIEWER", user_id=CREATOR)
    world.member_role = "VIEWER"

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is True

    revoked = _revoke(world)
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True


def test_removed_creator_can_still_revoke_without_membership(world):
    world.user = _user("VIEWER", user_id=CREATOR)
    world.member_role = None

    revoked = _revoke(world)
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True


def test_project_write_key_can_revoke_its_principals_own_link(world):
    world.user = _user(
        "ADMIN", user_id=CREATOR, bound_to=PROJECT, scopes=("project:write",)
    )

    revoked = _revoke(world)
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True


@pytest.mark.parametrize(
    ("role", "member_role"),
    [("QA_LEAD", "QA_LEAD"), ("ADMIN", None)],
)
def test_signed_in_qa_lead_and_admin_can_manage_with_matching_metadata(
    world, role, member_role
):
    world.user = _user(role)
    world.member_role = member_role

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is True

    revoked = _revoke(world)
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True


def test_legacy_unscoped_admin_key_keeps_management_access(world):
    world.user = _user("ADMIN", bound_to=PROJECT, scopes=())

    listed = _list(world)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["can_revoke"] is True

    revoked = _revoke(world)
    assert revoked.status_code == 204, revoked.text
    assert world.link.is_revoked is True


def test_cross_project_key_is_confined_before_metadata_or_revocation(world):
    world.user = _user("ADMIN", bound_to=OTHER, scopes=("project:admin",))

    listed = _list(world)
    assert listed.status_code == 404, listed.text
    state_before = world.link.is_revoked
    world.list.assert_not_awaited()

    denied = _revoke(world)
    _assert_denied_without_writes(world, denied)
    assert world.link.is_revoked is state_before


def test_list_evaluates_manager_authorization_once_per_project(world):
    world.user = _user("QA_LEAD")
    world.member_role = "QA_LEAD"
    world.links = [_link(), _link()]

    listed = _list(world)

    assert listed.status_code == 200, listed.text
    assert [row["can_revoke"] for row in listed.json()] == [True, True]
    assert world.manager_queries == 1


def test_an_unknown_link_is_404_and_nothing_is_written(world):
    world.link = None

    response = _revoke(world, link_id=uuid.uuid4())

    assert response.status_code == 404, response.text
    world.db.commit.assert_not_awaited()
