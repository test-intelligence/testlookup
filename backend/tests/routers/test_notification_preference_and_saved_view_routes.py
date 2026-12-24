"""``/api/v1/notifications`` and ``/api/v1/saved-views``: what one person keeps, and who else may read or change it."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, MultipleResultsFound
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import (
    EmailReportPreference,
    EmailReportRolePolicy,
    NotificationLog,
    NotificationPreference,
    ProjectActivityEvent,
    ProjectMember,
    Release,
    SavedView,
    UserRole,
)
from app.routers import notifications
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

NOTIFICATIONS = "/api/v1/notifications"
PREFERENCES = f"{NOTIFICATIONS}/preferences"
VIEWS = "/api/v1/saved-views"
DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(EmailReportPreference, EmailReportRolePolicy, NotificationLog, NotificationPreference, Release,
                        SavedView) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def member(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


async def _rows(sessions, model):
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


async def _feed(sessions):
    return {(entry.project_id, entry.summary) for entry in await _rows(sessions, ProjectActivityEvent)}


# -- subscriptions ----------------------------------------------------------------


async def _subscribe(client, user, project=None, **values):
    return await client.post(PREFERENCES, headers=auth(user), json={
        "channel": "email", "project_id": str(project.id) if project else None, "events": ["run_failed"], **values})


async def _listed(client, user):
    return (await client.get(PREFERENCES, headers=auth(user))).json()


async def test_a_subscription_is_kept_once_per_project_and_channel(client, sessions, project, member):
    first = await _subscribe(client, member, project, email_override="team@example.com")
    assert (first.status_code, first.json()["email_override"]) == (201, "team@example.com"), first.text
    again = await _subscribe(client, member, project, enabled=False, events=["run_failed", "test.recovered"])
    assert (again.json()["id"], again.json()["enabled"]) == (first.json()["id"], False)
    assert (again.json()["events"], again.json()["email_override"]) == (["run_failed", "test.recovered"], None)
    everywhere = await _subscribe(client, member)
    assert (everywhere.status_code, everywhere.json()["project_id"]) == (201, None)
    assert {row["id"] for row in await _listed(client, member)} == {first.json()["id"], everywhere.json()["id"]}
    # A subscription to every project belongs in no project's feed.
    assert await _feed(sessions) == {
        (project.id, "Notification preferences changed: email on, 1 event types"),
        (project.id, "Notification preferences changed: email off, 2 event types")}


@pytest.mark.xfail(strict=True, raises=MultipleResultsFound, reason=(
    "BUG: uq_notif_pref does not hold for a subscription to every project (its project_id is NULL, and NULLs are "
    "distinct), so two first saves at once store two rows and every save after them is a 500"))
async def test_two_first_saves_at_once_leave_one_subscription(client, sessions, member):
    elsewhere = async_sessionmaker(sessions.kw["bind"], expire_on_commit=False)
    other_tab = [NotificationPreference(id=uuid.uuid4(), user_id=member.id, channel="email", enabled=True, events=[])]

    class _OtherTabSavesFirst(AsyncSession):
        async def execute(self, statement, *args, **kwargs):
            result = await super().execute(statement, *args, **kwargs)
            if other_tab and "FROM notification_preferences" in str(statement):
                await self.commit()  # this request has looked and found nothing
                await save(elsewhere, other_tab.pop())
            return result

    sessions.class_ = _OtherTabSavesFirst
    await _subscribe(client, member)
    assert other_tab == []
    later = await _subscribe(client, member, enabled=False)
    assert later.status_code == 201
    assert [row.enabled for row in await _rows(sessions, NotificationPreference)] == [False]


async def test_a_subscription_to_a_project_one_cannot_read_is_refused(client, sessions, project):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await _subscribe(client, outsider, project)).status_code == 403
    assert (await _subscribe(client, outsider, events=["everything"])).status_code == 422
    unknown = await client.post(PREFERENCES, headers=auth(await make_user(sessions, UserRole.ADMIN)), json={
        "channel": "email", "project_id": str(uuid.uuid4())})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "Project not found")
    assert await _rows(sessions, NotificationPreference) == []


async def test_only_its_owner_changes_or_removes_a_subscription(client, sessions, project, member):
    saved = (await _subscribe(client, member, project)).json()
    path = f"{PREFERENCES}/{saved['id']}"
    off = {"channel": "email", "enabled": False, "events": []}
    for person in (await make_user(sessions, UserRole.QA_LEAD, project), await make_user(sessions, UserRole.ADMIN)):
        for refused in (await client.put(path, headers=auth(person), json=off),
                        await client.delete(path, headers=auth(person))):
            assert (refused.status_code, refused.json()["detail"]) == (404, "Preference not found")
    assert await _listed(client, member) == [saved]

    changed = await client.put(path, headers=auth(member), json=off)
    assert (changed.status_code, changed.json()["enabled"], changed.json()["events"]) == (200, False, [])
    assert (await _listed(client, member))[0]["enabled"] is False
    assert (await client.delete(path, headers=auth(member))).status_code == 204
    assert await _listed(client, member) == []
    assert (await client.delete(path, headers=auth(member))).status_code == 404
    assert await _feed(sessions) == {(project.id, f"Notification preferences changed: {what}") for what in (
        "email on, 1 event types", "email off, 0 event types", "email removed")}


# -- the inbox --------------------------------------------------------------------


async def _message(sessions, user, project, title, days=0):
    return await save(sessions, NotificationLog(
        id=uuid.uuid4(), user_id=user.id, project_id=project.id, channel="email", event_type="run_failed", title=title,
        body="-", status="sent", delivery_attempts=1, created_at=DAY + timedelta(days=days)))


async def test_reading_messages_changes_only_the_readers_own_visible_ones(client, sessions, project, member):
    left = await make_project(sessions)
    colleague = await make_user(sessions, UserRole.VIEWER, project)
    first = await _message(sessions, member, project, "first")
    await _message(sessions, member, project, "second", days=1)
    hidden = await _message(sessions, member, left, "from a project the reader left")
    theirs = await _message(sessions, colleague, project, "a colleague's")

    async def unread(user):
        rows = await client.get(f"{NOTIFICATIONS}/history", headers=auth(user), params={"unread_only": True})
        count = await client.get(f"{NOTIFICATIONS}/history/unread-count", headers=auth(user))
        assert count.json() == {"unread": len(rows.json())}
        return [row["title"] for row in rows.json()]

    async def read(path, user=member):
        assert (await client.post(f"{NOTIFICATIONS}/history/{path}", headers=auth(user))).status_code == 204

    assert await unread(member) == ["second", "first"]
    await read(f"{first.id}/read", colleague)
    await read(f"{theirs.id}/read")
    assert (await unread(member), await unread(colleague)) == (["second", "first"], ["a colleague's"])
    await read(f"{first.id}/read")
    assert await unread(member) == ["second"]
    await read("read-all")
    assert (await unread(member), await unread(colleague)) == ([], ["a colleague's"])
    async with sessions() as db:
        assert (await db.get(NotificationLog, hidden.id)).is_read is False


async def test_a_test_message_goes_to_the_senders_own_address(client, sessions, project, member, monkeypatch):
    sent = AsyncMock(return_value=("sent", None))
    monkeypatch.setattr(notifications, "send_test_notification", sent)
    saved = (await _subscribe(client, member, project, email_override="team@example.com")).json()
    colleague = await make_user(sessions, UserRole.VIEWER, project)
    for person, address in ((member, "team@example.com"), (colleague, None)):
        answer = await client.post(f"{NOTIFICATIONS}/test", headers=auth(person), json={
            "channel": "email", "preference_id": saved["id"]})
        assert (answer.status_code, answer.json()) == (200, {"status": "sent", "channel": "email"}), answer.text
        assert (sent.await_args.kwargs["user_id"], sent.await_args.kwargs["email_override"]) == (person.id, address)


# -- what an email report may show ------------------------------------------------


async def test_report_sections_are_for_people_with_access_and_leads_see_the_roles(client, sessions, project, member):
    path = f"{NOTIFICATIONS}/projects/{project.id}"
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    mine = await client.get(f"{path}/email-report-content", headers=auth(member))
    assert (mine.status_code, mine.json()["available_sections"], mine.json()["can_manage_roles"]) == (
        200, ["project", "results", "trends"], False), mine.text
    robot = await make_user(sessions, UserRole.VIEWER, project, is_service_account=True)
    refused = await client.get(f"{path}/email-report-content", headers=auth(robot))
    assert (refused.status_code, "personal account" in refused.json()["detail"]) == (403, True)

    roles = await client.get(f"{path}/email-report-roles", headers=auth(lead))
    allowed = {row["role"]: row["allowed_sections"] for row in roles.json()["roles"]}
    assert allowed["VIEWER"] == ["project", "results", "trends"]
    assert "failures" in allowed["TESTER"]
    assert (await client.get(f"{path}/email-report-roles", headers=auth(member))).status_code == 403
    unknown = await client.get(f"{NOTIFICATIONS}/projects/{uuid.uuid4()}/email-report-roles",
                               headers=auth(await make_user(sessions, UserRole.ADMIN)))
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "Project not found")


# -- saved views ------------------------------------------------------------------


async def _view(client, user, project=None, **values):
    created = await client.post(VIEWS, headers=auth(user), json={
        "name": "Nightly", "project_id": str(project.id) if project else None, "page": "trends", **values})
    assert created.status_code == 201, created.text
    return created.json()


async def _open(client, user, view, **params):
    answer = await client.get(f"{VIEWS}/{view['id']}", headers=auth(user), params=params)
    return answer.status_code, answer.json()


async def test_a_shared_view_opens_for_project_members_only(client, sessions, project, member):
    release = await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="R1", status="planning"))
    colleague = await make_user(sessions, UserRole.VIEWER, project)
    other = await make_project(sessions)
    outsider = await make_user(sessions, UserRole.QA_LEAD, other)
    shared = await _view(client, member, project, is_shared=True, filters={"release_id": str(release.id)})
    private = await _view(client, member, project)

    status, shown = await _open(client, colleague, shared, active_project_id=str(project.id))
    assert (status, shown["name"], shown["release"]) == (200, "Nightly", {
        "release_id": str(release.id), "applied": True, "reason": None})
    _status, shown = await _open(client, colleague, shared)
    assert shown["release"] == {"release_id": None, "applied": False, "reason": "saved for a different project"}
    assert (await _open(client, member, private))[0] == 200
    assert await _open(client, colleague, private) == (403, {"detail": "Access denied"})
    assert (await _open(client, outsider, shared))[0] == 403
    assert (await _open(client, colleague, shared, active_project_id=str(other.id)))[0] == 403
    assert await _open(client, member, {"id": uuid.uuid4()}) == (404, {"detail": "View not found"})


async def test_only_its_owner_changes_or_deletes_a_view(client, sessions, project, member):
    shared, personal = await _view(client, member, project, is_shared=True), await _view(client, member)
    colleague, admin = await make_user(sessions, UserRole.QA_LEAD, project), await make_user(sessions, UserRole.ADMIN)
    before = await _feed(sessions)

    async def attempts(person, view_id):
        changed = await client.patch(f"{VIEWS}/{view_id}", headers=auth(person), json={"name": "Mine now"})
        deleted = await client.delete(f"{VIEWS}/{view_id}", headers=auth(person))
        return [(answer.status_code, answer.json()["detail"]) for answer in (changed, deleted)]

    for person in (colleague, admin):
        assert await attempts(person, shared["id"]) == [
            (403, "Only the owner can edit"), (403, "Only the owner can delete")]
        assert await attempts(person, personal["id"]) == [(403, "Access denied")] * 2
    assert await attempts(member, uuid.uuid4()) == [(404, "View not found")] * 2
    assert {view.name for view in await _rows(sessions, SavedView)} == {"Nightly"}
    assert await _feed(sessions) == before

    for view in (shared, personal):
        assert (await client.delete(f"{VIEWS}/{view['id']}", headers=auth(member))).status_code == 204
    assert await _rows(sessions, SavedView) == []
    # A view that belongs to no project is in no project's feed.
    assert await _feed(sessions) - before == {(project.id, "Saved view Nightly was deleted")}


async def test_a_person_who_left_the_project_loses_the_views_kept_in_it(client, sessions, project, member):
    view = await _view(client, member, project)
    async with sessions() as db:
        await db.delete(await db.get(ProjectMember, (await _rows(sessions, ProjectMember))[0].id))
        await db.commit()
    assert (await _open(client, member, view))[0] == 403
    assert (await client.patch(f"{VIEWS}/{view['id']}", headers=auth(member), json={"name": "Again"})).status_code == 403
    assert (await client.delete(f"{VIEWS}/{view['id']}", headers=auth(member))).status_code == 403
    assert [view.name for view in await _rows(sessions, SavedView)] == ["Nightly"]


@pytest.mark.xfail(strict=True, raises=(IntegrityError, TypeError), reason=(
    "BUG: PATCH of a saved view with a null name, filters, is_shared or is_default answers 500 instead of refusing "
    "the value (routers/saved_views.py, update_saved_view)"))
@pytest.mark.parametrize("field", ["name", "filters", "is_shared", "is_default"])
async def test_a_view_refuses_null_where_a_value_is_required(client, sessions, project, member, field):
    view = await _view(client, member, project)
    answer = await client.patch(f"{VIEWS}/{view['id']}", headers=auth(member), json={field: None})
    if answer.status_code >= 500:
        pytest.fail(answer.text)
    assert field and (await _open(client, member, view))[1][field] is not None
