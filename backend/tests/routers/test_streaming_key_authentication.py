"""Credentials at the door: the key a live stream presents, a damaged token, and who may revoke a share link."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core import deps
from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import AccessAuditLog, ApiKey, Project, ProjectMember, ReportShareLink, TestRun, UserRole
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

KEY = "example-stream-key"
INVALID_KEY = (
    "Invalid API key. Check that the whole key was sent in the X-API-Key header. If it was, the key no "
    "longer exists: create a new one under Admin → Account → My API keys."
)


@pytest.fixture
async def sessions():
    async with database(ReportShareLink, TestRun) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def owner(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


async def _key(sessions, owner, project, raw=KEY, **values) -> ApiKey:
    return await save(sessions, ApiKey(**{
        "id": uuid.uuid4(), "user_id": owner.id, "project_id": project.id if project else None, "name": "ci",
        "key_hash": hash_token(raw), "key_hint": raw[:8], "scopes": ["stream:write"], "is_active": True, **values}))


async def _event(sessions, raw=KEY):
    async with sessions() as db:
        return await deps.get_live_event_api_key_context(db, raw)


async def _refusal(sessions, raw=KEY) -> tuple[int, str]:
    with pytest.raises(HTTPException) as caught:
        await _event(sessions, raw)
    return caught.value.status_code, caught.value.detail


async def _last_used(sessions, key_id):
    async with sessions() as db:
        return (await db.get(ApiKey, key_id)).last_used_at


# -- the streaming key ------------------------------------------------------------


@pytest.mark.parametrize("scopes", [["stream:write"], ["project:read", "stream:write"], []])
async def test_a_project_key_names_its_own_project(sessions, project, owner, scopes):
    key = await _key(sessions, owner, project, scopes=scopes)
    context = await _event(sessions)
    assert (context.user.id, context.project_id, context.api_key_id, context.api_key_name) == (
        owner.id, project.id, key.id, "ci")
    assert await _last_used(sessions, key.id) is not None


@pytest.mark.parametrize("values,status,says", [
    ({"is_active": False}, 401, "inactive"),
    ({"expires_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}, 401, "expired"),
    ({"project_id": None}, 403, "project-scoped"),
    ({"scopes": ["project:write"]}, 403, "stream:write"),
])
async def test_an_unusable_key_is_refused_and_not_counted_as_used(sessions, project, owner, values, status, says):
    key = await _key(sessions, owner, project, **values)
    code, detail = await _refusal(sessions)
    assert code == status and says in detail
    assert await _last_used(sessions, key.id) is None


async def test_no_key_an_unknown_key_and_an_archived_project_are_all_401(sessions, owner):
    archived = await make_project(sessions, is_active=False)
    await save(sessions, ProjectMember(user_id=owner.id, project_id=archived.id, role=UserRole.QA_ENGINEER.value))
    await _key(sessions, owner, archived)
    assert (await _refusal(sessions, ""))[0] == 401
    assert await _refusal(sessions, "someone-elses") == (401, INVALID_KEY)
    assert await _refusal(sessions) == (401, INVALID_KEY)
    async with sessions() as db:
        (await db.get(Project, archived.id)).is_active = True
        await db.commit()
    assert (await _event(sessions)).project_id == archived.id


async def test_the_key_of_a_switched_off_owner_stops(sessions, project):
    gone = await make_user(sessions, UserRole.QA_ENGINEER, project, is_active=False)
    await _key(sessions, gone, project)
    code, detail = await _refusal(sessions)
    assert code == 401 and "account that owns this API key" in detail


@pytest.mark.parametrize("instance,in_project", [
    (UserRole.TESTER, UserRole.QA_ENGINEER), (UserRole.QA_LEAD, UserRole.VIEWER),
    (UserRole.RELEASE_MANAGER, UserRole.QA_LEAD), (UserRole.QA_LEAD, None)])
async def test_a_key_sends_events_only_while_its_owner_may_submit_results(sessions, project, instance, in_project):
    """The lower of the owner's two roles decides, as on the upload routes; the key itself did not change."""
    lowered = await make_user(sessions, instance)
    if in_project is not None:
        await save(sessions, ProjectMember(user_id=lowered.id, project_id=project.id, role=in_project.value))
    key = await _key(sessions, lowered, project)
    for read in (deps.get_live_event_api_key_context, deps.get_streaming_api_key_context):
        with pytest.raises(HTTPException) as refused:
            async with sessions() as db:
                await read(db, KEY)
        assert refused.value.status_code == 403 and "QA Engineer role" in refused.value.detail
    assert await _last_used(sessions, key.id) is None


async def test_an_administrators_key_needs_no_membership(sessions, project):
    admin = await make_user(sessions, UserRole.ADMIN)
    await _key(sessions, admin, project)
    assert (await _event(sessions)).project_id == project.id


async def test_a_burst_of_events_moves_the_usage_time_once_a_minute(sessions, project, owner):
    recent = datetime.now(timezone.utc) - timedelta(seconds=5)
    stale = recent - timedelta(hours=1)
    key = await _key(sessions, owner, project, last_used_at=recent)
    await _event(sessions)
    assert await _last_used(sessions, key.id) == recent
    async with sessions() as db:
        (await db.get(ApiKey, key.id)).last_used_at = stale
        await db.commit()
    await _event(sessions)
    assert await _last_used(sessions, key.id) > recent


# -- keys and tokens on ordinary routes -------------------------------------------


@pytest.mark.parametrize("values,says", [
    ({"is_active": False}, "inactive"), ({"expires_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}, "expired")])
async def test_an_unusable_key_reads_nothing(client, sessions, project, owner, values, says):
    await _key(sessions, owner, project, **values)
    response = await client.get("/api/v1/auth/me", headers={"X-API-Key": KEY})
    assert response.status_code == 401 and says in response.text


async def test_the_key_of_a_switched_off_owner_reads_nothing(client, sessions, project):
    gone = await make_user(sessions, UserRole.QA_ENGINEER, project, is_active=False)
    await _key(sessions, gone, project, scopes=[])
    assert (await client.get("/api/v1/auth/me", headers={"X-API-Key": KEY})).status_code == 401


@pytest.mark.parametrize("change", [
    {"sub": None}, {"sub": "not-a-user-id"}, {"type": "refresh"}, {"exp": 1}, {"sub": str(uuid.uuid4())}, "garbage"])
async def test_a_token_that_does_not_name_a_live_session_is_401(client, owner, change):
    good = auth(owner)["Authorization"].removeprefix("Bearer ")
    assert (await client.get("/api/v1/auth/me", headers=auth(owner))).status_code == 200
    if change == "garbage":
        token = good + "x"
    else:
        claims = {k: v for k, v in {**jwt.decode(good, options={"verify_signature": False}), **change}.items() if v is not None}
        token = jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# -- revoking a report share link -------------------------------------------------


async def _link(sessions, project, creator) -> ReportShareLink:
    return await save(sessions, ReportShareLink(
        id=uuid.uuid4(), run_id=uuid.uuid4(), project_id=project.id, token_hash=uuid.uuid4().hex,
        report_layout="executive", created_by_id=creator.id, is_revoked=False, access_count=0,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1)))


async def _revoked(sessions, link) -> bool:
    async with sessions() as db:
        return (await db.get(ReportShareLink, link.id)).is_revoked


async def test_a_link_is_revoked_by_its_creator_or_a_lead_of_its_project(client, sessions, project, owner):
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    colleague = await make_user(sessions, UserRole.QA_ENGINEER, project)
    foreign_lead = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    for actor, status in ((colleague, 403), (foreign_lead, 403), (owner, 204), (lead, 204)):
        link = await _link(sessions, project, owner)
        response = await client.delete(f"/api/v1/reports/share-links/{link.id}", headers=auth(actor))
        assert (response.status_code, await _revoked(sessions, link)) == (status, status == 204)
    assert (await client.delete(f"/api/v1/reports/share-links/{uuid.uuid4()}", headers=auth(lead))).status_code == 404
    assert (await client.delete("/api/v1/reports/share-links/nope", headers=auth(lead))).status_code == 400


async def test_the_list_says_which_links_this_credential_may_revoke(client, sessions, project, owner):
    run = await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED"))
    colleague = await make_user(sessions, UserRole.QA_ENGINEER, project)
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    for creator in (owner, colleague):
        link = await _link(sessions, project, creator)
        async with sessions() as db:
            (await db.get(ReportShareLink, link.id)).run_id = run.id
            (await db.get(ReportShareLink, link.id)).created_by_name = creator.username
            await db.commit()
    await _key(sessions, owner, project, "reads", scopes=["project:read"])

    async def _mine(headers) -> set[str]:
        response = await client.get(f"/api/v1/reports/runs/{run.id}/share-links", headers=headers)
        assert response.status_code == 200, response.text
        assert len(response.json()) == 2 and all(link["token"] is None for link in response.json())
        return {link["created_by_name"] for link in response.json() if link["can_revoke"]}

    assert await _mine(auth(owner)) == {owner.username}
    assert await _mine(auth(lead)) == {owner.username, colleague.username}
    assert await _mine({"X-API-Key": "reads"}) == set()


async def test_a_key_revokes_only_with_write_authority_in_its_own_project(client, sessions, project, owner):
    other = await make_project(sessions)
    await _key(sessions, owner, project, "reads", scopes=["project:read"])
    await _key(sessions, owner, project, "writes", scopes=["project:write"])
    here, there = await _link(sessions, project, owner), await _link(sessions, other, owner)
    for raw, link, status in (("reads", here, 403), ("writes", there, 403), ("writes", here, 204)):
        response = await client.delete(f"/api/v1/reports/share-links/{link.id}", headers={"X-API-Key": raw})
        assert response.status_code == status, (raw, response.text)
        assert await _revoked(sessions, link) is (status == 204)
    async with sessions() as db:
        actions = [r.action for r in (await db.execute(select(AccessAuditLog))).scalars()]
    assert actions == ["report_share_revoked"]
