"""An override of a release decision can be made to need other people's approval.

One QA lead, administrator or project key could turn a No-Go into a Go in a
single request. The reason was recorded, but nobody else had to agree. With
``RELEASE_OVERRIDE_REQUIRED_APPROVALS`` (or a gate policy's
``override_rules.required_approvals``) above zero, the override is requested
first. The decision does not change until that many other people, signed in,
have approved it. One rejection settles the request, its requester can
withdraw it, and one left unfinished expires.

With the default of zero nothing changes: the override applies at once.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import deps
from app.core.config import settings
from app.models.postgres import Base, ReleaseOverrideApproval, ReleaseOverrideRequest, UserRole
from app.models.schemas import ReleaseCouncilOverrideRequest, ReleaseOverrideAnswer
from app.routers import release_readiness as routes
from app.services import release_override_requests as service

RUN, PROJECT = uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def _person(name: str):
    return SimpleNamespace(id=uuid.uuid4(), username=name, full_name=name.title(), role=UserRole.QA_LEAD.value,
                           is_active=True)


@pytest.fixture
async def db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[ReleaseOverrideRequest.__table__, ReleaseOverrideApproval.__table__],
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def _open(db, requester, *, required=2, run=RUN, now=NOW):
    return await service.open_request(
        db, run_id=run, project_id=PROJECT, from_recommendation="NO_GO", to_recommendation="GO",
        reason="The failing suite is a known environment outage.", requester=requester, required=required, now=now,
    )


def _policy(**params):
    return SimpleNamespace(rules={"rules": [{"type": "override_rules", "enabled": True, "params": params}]})


# ── how many approvals ───────────────────────────────────────────────────────


def test_by_default_no_approval_is_required(monkeypatch):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", 0)
    assert service.required_approvals_for(None) == 0
    assert service.required_approvals_for(_policy(require_reason_min_length=20)) == 0


@pytest.mark.parametrize(("configured", "policy", "expected"), [
    (2, None, 2),                                   # the deployment's setting
    (2, _policy(required_approvals=1), 1),          # a project's policy takes precedence
    (2, _policy(required_approvals=0), 0),          # including an explicit "none"
    (0, _policy(required_approvals=3), 3),
    (0, _policy(required_approvals=99), 5),         # never more than five
    (1, _policy(required_approvals="many"), 1),     # an unreadable value falls back to the setting
    (1, SimpleNamespace(rules={"rules": [{"type": "override_rules", "enabled": False,
                                          "params": {"required_approvals": 4}}]}), 1),   # a disabled rule is ignored
])
def test_the_policy_takes_precedence_over_the_setting(monkeypatch, configured, policy, expected):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", configured)
    assert service.required_approvals_for(policy) == expected


# ── the request ──────────────────────────────────────────────────────────────


async def test_a_request_waits_and_fixes_how_many_approvals_it_needs(db, monkeypatch):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUEST_TTL_HOURS", 72)
    ada = _person("ada")
    request = await _open(db, ada, required=2)
    assert (request.status, request.required_approvals) == ("pending", 2)
    assert request.expires_at == NOW + timedelta(hours=72)
    shown = service.public(request, [])
    assert shown["approvals"] == 0 and shown["requested_by_user_id"] == str(ada.id) and shown["answers"] == []


async def test_only_one_request_can_be_open_for_a_run(db):
    await _open(db, _person("ada"))
    with pytest.raises(service.OverrideRequestError) as refused:
        await _open(db, _person("bob"))
    assert refused.value.status_code == 409
    await _open(db, _person("bob"), run=uuid.uuid4())   # another run is unaffected


async def test_it_is_applied_only_when_enough_other_people_approve(db):
    ada, bob, cy = _person("ada"), _person("bob"), _person("cy")
    request = await _open(db, ada, required=2)
    assert await service.answer(db, request, approver=bob, decision="approved", note="Agreed.", now=NOW) is False
    assert request.status == "pending"
    assert await service.answer(db, request, approver=cy, decision="approved", note=None, now=NOW) is True
    await service.mark_applied(db, request, now=NOW)
    shown = service.public(request, await service.approvals_of(db, request.id))
    assert (shown["status"], shown["approvals"]) == ("applied", 2)
    assert {a["approver_user_id"] for a in shown["answers"]} == {str(bob.id), str(cy.id)}


async def test_the_requester_cannot_approve_their_own_request(db):
    ada = _person("ada")
    request = await _open(db, ada, required=1)
    with pytest.raises(service.OverrideRequestError) as refused:
        await service.answer(db, request, approver=ada, decision="approved", note=None)
    assert refused.value.status_code == 403 and request.status == "pending"


async def test_a_person_answers_once(db):
    bob = _person("bob")
    request = await _open(db, _person("ada"), required=2)
    await service.answer(db, request, approver=bob, decision="approved", note=None)
    with pytest.raises(service.OverrideRequestError):
        await service.answer(db, request, approver=bob, decision="approved", note=None)
    assert len(await service.approvals_of(db, request.id)) == 1


async def test_one_rejection_settles_it(db):
    bob, cy = _person("bob"), _person("cy")
    request = await _open(db, _person("ada"), required=2)
    await service.answer(db, request, approver=bob, decision="approved", note=None)
    assert await service.answer(db, request, approver=cy, decision="rejected", note="Not an outage.", now=NOW) is False
    assert request.status == "rejected"
    with pytest.raises(service.OverrideRequestError):
        await service.answer(db, request, approver=_person("dee"), decision="approved", note=None)


async def test_only_the_requester_withdraws_and_only_while_it_waits(db):
    ada = _person("ada")
    request = await _open(db, ada)
    with pytest.raises(service.OverrideRequestError) as refused:
        await service.withdraw(db, request, requester=_person("bob"))
    assert refused.value.status_code == 403
    await service.withdraw(db, request, requester=ada, now=NOW)
    assert request.status == "withdrawn"
    with pytest.raises(service.OverrideRequestError):
        await service.withdraw(db, request, requester=ada)
    await _open(db, ada)   # the run can be asked about again


async def test_an_unfinished_request_expires_and_cannot_be_approved(db, monkeypatch):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUEST_TTL_HOURS", 24)
    request = await _open(db, _person("ada"), required=1, now=NOW)
    assert await service.expire_stale(db, now=NOW + timedelta(hours=23)) == 0
    assert await service.expire_stale(db, now=NOW + timedelta(hours=25)) == 1
    await db.refresh(request)
    assert request.status == "expired"
    with pytest.raises(service.OverrideRequestError):
        await service.answer(db, request, approver=_person("bob"), decision="approved", note=None)


async def test_an_unknown_answer_is_refused(db):
    request = await _open(db, _person("ada"))
    with pytest.raises(service.OverrideRequestError) as refused:
        await service.answer(db, request, approver=_person("bob"), decision="maybe", note=None)
    assert refused.value.status_code == 422


# ── the routes ───────────────────────────────────────────────────────────────


async def _needs(count: int):
    async def required(_db, _run_id):
        return count
    return required


async def test_the_immediate_override_is_refused_where_approvals_are_required(monkeypatch):
    monkeypatch.setattr(routes, "_required_approvals", await _needs(2))
    applied = []
    monkeypatch.setattr(routes, "_apply_override_and_announce", lambda *a, **k: applied.append(k))
    body = ReleaseCouncilOverrideRequest(override_recommendation="GO", reason="Known outage.")
    with pytest.raises(HTTPException) as refused:
        await routes.override_release_decision(RUN, body, current_user=_person("ada"), _=None, db=None)
    assert refused.value.status_code == 409 and "2 other people" in refused.value.detail
    assert "/override-requests" in refused.value.detail and applied == []


async def test_the_immediate_override_still_applies_where_none_are_required(monkeypatch):
    monkeypatch.setattr(routes, "_required_approvals", await _needs(0))
    seen = {}

    async def applied(db, **kwargs):
        seen.update(kwargs)
        return "council"

    monkeypatch.setattr(routes, "_apply_override_and_announce", applied)
    ada = _person("ada")
    body = ReleaseCouncilOverrideRequest(override_recommendation="GO", reason="  Known outage.  ")
    assert await routes.override_release_decision(RUN, body, current_user=ada, _=None, db=None) == "council"
    assert (seen["recommendation"], seen["reason"], seen["actor"]) == ("GO", "Known outage.", ada)
    assert seen.get("approval") is None


async def test_a_request_is_refused_where_no_approval_is_required(monkeypatch):
    monkeypatch.setattr(routes, "_required_approvals", await _needs(0))
    body = ReleaseCouncilOverrideRequest(override_recommendation="GO", reason="Known outage.")
    with pytest.raises(HTTPException) as refused:
        await routes.request_release_override(RUN, body, current_user=_person("ada"), _=None, db=None)
    assert refused.value.status_code == 409


async def test_an_api_key_cannot_answer_a_request():
    key_user = deps._bind_api_key_grant(
        _person("ci"), deps.ApiKeyGrant(key_id=uuid.uuid4(), scopes=("project:admin",), expires_at=None),
    )
    with pytest.raises(HTTPException) as refused:
        await routes.approve_release_override(
            RUN, uuid.uuid4(), ReleaseOverrideAnswer(), current_user=key_user, _=None, db=None,
        )
    assert refused.value.status_code == 403 and "signed-in person" in refused.value.detail


async def test_the_last_approval_applies_the_override_as_the_requester_and_names_the_approvers(db, monkeypatch):
    monkeypatch.setattr(service, "_now", lambda: NOW)
    ada, bob = _person("ada"), _person("bob")
    # The route reads the real clock, so a request opened at the fixed NOW has expired 72 hours later.
    request = await _open(db, ada, required=1, now=datetime.now(timezone.utc))
    await db.commit()
    seen = {}

    async def applied(session, **kwargs):
        seen.update(kwargs)
        await kwargs["settle"]()
        await session.commit()

    async def no_activity(*_a, **_k):
        return None

    async def label(_db, _run_id):
        return PROJECT, "build-41"

    class _Users:
        def scalar_one_or_none(self):
            return ada

    real_execute = db.execute

    async def execute(statement, *a, **k):
        if "FROM users" in str(statement):
            return _Users()
        return await real_execute(statement, *a, **k)

    monkeypatch.setattr(db, "execute", execute)
    monkeypatch.setattr(routes, "_apply_override_and_announce", applied)
    monkeypatch.setattr(routes, "record_activity", no_activity)
    monkeypatch.setattr(routes, "_run_label", label)

    shown = await routes.approve_release_override(
        RUN, request.id, ReleaseOverrideAnswer(note="Confirmed with the platform team."), current_user=bob, _=None, db=db,
    )

    assert seen["actor"] is ada and seen["recommendation"] == "GO" and seen["reason"] == request.reason
    assert seen["approval"] == {"approval_request_id": str(request.id), "approved_by": [str(bob.id)]}
    assert shown["status"] == "applied"
    stored = (await real_execute(select(ReleaseOverrideRequest))).scalar_one()
    assert stored.status == "applied"


async def test_a_request_for_another_run_reads_as_not_found(db):
    request = await _open(db, _person("ada"))
    await db.commit()
    with pytest.raises(HTTPException) as refused:
        await routes._request_for_run(db, uuid.uuid4(), request.id)
    assert refused.value.status_code == 404
