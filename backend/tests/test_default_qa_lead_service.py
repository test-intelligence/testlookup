"""Unit tests for the per-project default QA-lead auto-provisioning service.

Covers:
  * ``ensure_default_qa_lead`` creates a synthetic user + ProjectMember +
    stamps ``Project.default_qa_lead_user_id`` when none is configured.
  * Re-running on a project that already has a default lead is a no-op
    (no duplicate User, no duplicate ProjectMember).
  * ``reset_default_qa_lead_password`` rehashes the password and returns
    the value passed back to the caller, defaulting to the documented
    constant when none is supplied.

DB execution is fully mocked — these are pure unit tests against the
existing ``FakeExecuteResult`` helpers plus AsyncMock.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.postgres import UserRole


@pytest.fixture(autouse=True)
def _stub_session_revocation(monkeypatch):
    """Keep these pure unit tests off the network.

    ``reset_default_qa_lead_password`` ends the account's live sessions as
    well as rotating the hash. The access-token half writes to Redis, which
    is not running here — the helper swallows the failure, but only after a
    connect timeout, which added ~4s per reset call to this file. These
    tests are about the password value; the revocation behaviour is guarded
    in ``tests/regression/test_password_change_ends_sessions.py``.

    Ending the assistants connected with the account is recorded instead, as
    ``(user id, reason)``: it reads rows, and the stand-in session has none.
    """
    import app.services.default_qa_lead_service as svc

    async def _noop_access(user_id, db=None):
        return None

    async def _noop_refresh(db, user_id, reason="revoked"):
        return None

    monkeypatch.setattr(svc, "revoke_all_user_tokens", _noop_access)
    monkeypatch.setattr(svc, "_revoke_refresh_family", _noop_refresh)

    ended: list[tuple[uuid.UUID, str]] = []

    async def _record_ended(db, user_id, *, reason, **_kwargs):
        ended.append((user_id, reason))
        return 0

    monkeypatch.setattr(svc.oauth_connections, "end_connections_of_person", _record_ended)
    return ended


def _scalar(value):
    res = MagicMock()
    res.scalar_one_or_none = MagicMock(return_value=value)
    return res


def _project(*, default_qa_lead_user_id=None, slug="demo", name="Demo Project"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        slug=slug,
        name=name,
        default_qa_lead_user_id=default_qa_lead_user_id,
    )


@pytest.mark.asyncio
async def test_ensure_default_qa_lead_creates_user_when_missing():
    from app.services.default_qa_lead_service import ensure_default_qa_lead

    project = _project()
    db = AsyncMock()
    # 1: SELECT existing User by email (none); 2: SELECT existing ProjectMember (none).
    db.execute = AsyncMock(side_effect=[_scalar(None), _scalar(None)])
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.get = AsyncMock()

    user = await ensure_default_qa_lead(db, project)

    # New User + new ProjectMember staged. The ``flush`` ladder is twice
    # for the user/member writes plus once for the FK stamp.
    assert db.add.call_count == 2
    assert db.flush.await_count >= 2
    assert project.default_qa_lead_user_id == user.id
    assert user.role == UserRole.QA_LEAD.value
    assert user.is_active is True
    # E8.1: nobody logs in as this account, so the review gate must be able to
    # refuse it by a column, not by an email domain an admin could type.
    assert user.is_synthetic is True


@pytest.mark.asyncio
async def test_an_existing_synthetic_user_missed_by_the_backfill_is_repaired():
    """Migration 0175 marks synthetic accounts by email domain once; an account
    it missed is flagged the next time the service touches it."""
    from app.services.default_qa_lead_service import ensure_default_qa_lead

    project = _project()
    found = SimpleNamespace(id=uuid.uuid4(), role=UserRole.QA_LEAD.value, is_synthetic=False)
    db = AsyncMock()
    # 1: SELECT existing User by email (found, unflagged); 2: SELECT ProjectMember (none).
    db.execute = AsyncMock(side_effect=[_scalar(found), _scalar(None)])
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.get = AsyncMock()

    user = await ensure_default_qa_lead(db, project)

    assert user is found
    assert found.is_synthetic is True


@pytest.mark.asyncio
async def test_ensure_default_qa_lead_is_idempotent_when_already_set():
    """Re-running the helper on a project with a healthy FK must not
    touch the User or ProjectMember tables."""
    from app.services.default_qa_lead_service import ensure_default_qa_lead

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(id=existing_user_id, role=UserRole.QA_LEAD.value)
    project = _project(default_qa_lead_user_id=existing_user_id)

    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)
    db.execute = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()

    user = await ensure_default_qa_lead(db, project)

    assert user is existing_user
    db.add.assert_not_called()
    db.execute.assert_not_called()  # short-circuited before any SELECT


@pytest.mark.asyncio
async def test_reset_default_qa_lead_password_returns_a_fresh_secret_when_blank(_stub_session_revocation):
    """A blank reset still returns a usable value, but never a shared one.

    This used to assert the returned password equalled a module constant --
    one hard-coded string shared by every synthetic QA-lead account in every
    deployment. Verified live before it was removed: that credential logged in
    as QA_LEAD and could enumerate users, projects and runs.
    """
    from app.services.default_qa_lead_service import (
        reset_default_qa_lead_password,
    )

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(
        id=existing_user_id,
        role=UserRole.QA_LEAD.value,
        hashed_password="legacy-hash",
        is_synthetic=True,  # the shared account the reset is for
        must_change_password=True,
    )
    project = _project(default_qa_lead_user_id=existing_user_id)
    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)
    db.flush = AsyncMock()

    user, password = await reset_default_qa_lead_password(db, project)
    _, second = await reset_default_qa_lead_password(db, project)

    # Still returns something the operator can use...
    assert password and len(password) >= 24
    # ...but a different secret each time, so no value is shared across
    # accounts or deployments.
    assert password != second
    # Each reset also ends the assistants connected with the old password.
    assert _stub_session_revocation == [(existing_user_id, "password_changed")] * 2
    assert user is existing_user
    assert user.hashed_password != "legacy-hash"
    assert user.must_change_password is False


@pytest.mark.asyncio
async def test_reset_default_qa_lead_password_accepts_custom_value():
    from app.services.default_qa_lead_service import reset_default_qa_lead_password

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(
        id=existing_user_id,
        role=UserRole.QA_LEAD.value,
        hashed_password="legacy",
        is_synthetic=True,  # the shared account the reset is for
        must_change_password=False,
    )
    project = _project(default_qa_lead_user_id=existing_user_id)
    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)
    db.flush = AsyncMock()

    user, password = await reset_default_qa_lead_password(db, project, new_password="Hunter2!")

    assert password == "Hunter2!"
    assert user.hashed_password != "legacy"


@pytest.mark.asyncio
async def test_s_d_3_a_reset_re_enables_the_account_archive_turned_off():
    """Restore says the QA lead comes back with a password reset; the reset
    must therefore turn the account back on, or it hands out a password that
    cannot sign in."""
    from app.services.default_qa_lead_service import reset_default_qa_lead_password

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(
        id=existing_user_id,
        role=UserRole.QA_LEAD.value,
        hashed_password="legacy",
        is_synthetic=True,
        must_change_password=False,
        is_active=False,  # what archive left behind
    )
    project = _project(default_qa_lead_user_id=existing_user_id)
    project.is_active = True  # restored
    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)
    db.flush = AsyncMock()

    user, _ = await reset_default_qa_lead_password(db, project, may_reactivate=True)

    assert user.is_active is True


@pytest.mark.asyncio
async def test_a_reset_without_admin_rights_leaves_a_turned_off_account_off():
    """An admin may have turned the account off (PATCH /users/{id}/status is
    ADMIN only); a project QA lead's reset must not undo that or hand out a
    working password."""
    from app.services.default_qa_lead_service import (
        DefaultQaLeadTurnedOff,
        reset_default_qa_lead_password,
    )

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(
        id=existing_user_id, role=UserRole.QA_LEAD.value, hashed_password="legacy",
        is_synthetic=True, must_change_password=False, is_active=False,
    )
    project = _project(default_qa_lead_user_id=existing_user_id)
    project.is_active = True
    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)
    db.flush = AsyncMock()

    with pytest.raises(DefaultQaLeadTurnedOff):
        await reset_default_qa_lead_password(db, project)

    assert existing_user.is_active is False
    assert existing_user.hashed_password == "legacy"


@pytest.mark.asyncio
async def test_s_d_3_a_reset_on_an_archived_project_is_refused_and_changes_nothing():
    from app.services.default_qa_lead_service import (
        DefaultQaLeadProjectArchived,
        reset_default_qa_lead_password,
    )

    existing_user_id = uuid.uuid4()
    existing_user = SimpleNamespace(
        id=existing_user_id, role=UserRole.QA_LEAD.value, hashed_password="legacy",
        is_synthetic=True, must_change_password=False, is_active=False,
    )
    project = _project(default_qa_lead_user_id=existing_user_id)
    project.is_active = False
    db = AsyncMock()
    db.get = AsyncMock(return_value=existing_user)

    with pytest.raises(DefaultQaLeadProjectArchived):
        await reset_default_qa_lead_password(db, project)
    assert existing_user.is_active is False
    assert existing_user.hashed_password == "legacy"
