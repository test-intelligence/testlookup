"""``/api/v1/me/assigned-failures``: a person's inbox, handing a failure on, and marking it as looked at."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select

from app.models.postgres import (
    ProjectActivityEvent,
    ServiceOwnershipRule,
    TestCase,
    TestRun,
    TestSuiteOwner,
    UserRole,
)
from app.services import runs_service
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

INBOX = "/api/v1/me/assigned-failures"


@pytest.fixture
async def sessions(monkeypatch):
    # PostgreSQL numbers a suite's runs with functions SQLite lacks; build numbers here have one digit.
    monkeypatch.setattr(runs_service, "natural_build_number_key", lambda *_a: TestRun.build_number)
    async with database(ServiceOwnershipRule, TestCase, TestRun, TestSuiteOwner) as maker:

        @event.listens_for(maker.kw["bind"].sync_engine, "connect")
        def _md5(connection, _record):
            connection.create_function("md5", 1, lambda text: hashlib.md5(text.encode()).hexdigest())

        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Checkout")


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project, full_name="Lee Lead")


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Eve Engineer")


async def _run(sessions, project, build="1"):
    return await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number=build, primary_suite_name="API", status="FAILED"))


async def _failure(sessions, run, assignee, **values):
    return await save(sessions, TestCase(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "test_name": "pay", "test_fingerprint": uuid.uuid4().hex, "suite_name": "API",
        "status": "FAILED", "assigned_to_user_id": assignee.id, "triage_status": "PENDING_REVIEW",
        "created_at": datetime.now(timezone.utc) - timedelta(days=1), **values}))


async def _inbox(client, user, **params):
    listed = await client.get(INBOX, headers=auth(user), params=params)
    counted = await client.get(f"{INBOX}/count", headers=auth(user), params=params)
    assert (listed.status_code, counted.status_code) == (200, 200), listed.text
    assert counted.json() == {"count": listed.json()["total"]}
    return {row["id"] for row in listed.json()["items"]}


async def _reassign(client, user, failure_id, assignee):
    return await client.put(f"{INBOX}/{failure_id}/reassign", headers=auth(user), json={
        "new_assignee_user_id": str(assignee.id)})


async def _triage(client, user, failure_id, status="REVIEWED_APPROVED", notes=None):
    return await client.put(f"{INBOX}/{failure_id}/triage", headers=auth(user), json={"status": status, "notes": notes})


async def _stored(sessions, failure):
    async with sessions() as db:
        row = await db.get(TestCase, failure.id)
    return row.assigned_to_user_id, row.triage_status, row.triage_notes


# -- the inbox --------------------------------------------------------------------


async def test_the_badge_counts_what_the_page_lists_within_the_callers_reach(client, sessions, project, lead, engineer):
    other = await make_project(sessions)
    both = await make_user(sessions, UserRole.QA_ENGINEER, project, other)
    here = await _failure(sessions, await _run(sessions, project), both)
    there = await _failure(sessions, await _run(sessions, other), both)
    theirs = await _failure(sessions, await _run(sessions, project), engineer)
    assert await _inbox(client, both) == {str(here.id), str(there.id)}
    assert await _inbox(client, both, project_id=str(project.id)) == {str(here.id)}
    assert await _inbox(client, both, scope="team") == {str(here.id), str(there.id)}  # only a lead sees the team's
    assert await _inbox(client, lead) == set()
    assert await _inbox(client, lead, scope="team") == {str(here.id), str(theirs.id)}
    for path in (INBOX, f"{INBOX}/count"):
        refused = await client.get(path, headers=auth(lead), params={"project_id": str(other.id)})
        assert refused.status_code == 403


# -- handing a failure on ---------------------------------------------------------


async def test_a_lead_hands_a_failure_to_an_engineer(client, sessions, project, lead, engineer):
    await _run(sessions, project, "1")
    failure = await _failure(sessions, await _run(sessions, project, "2"), lead, error_message="x" * 400)
    owner = await make_user(sessions, UserRole.VIEWER, project, full_name="Olu Owner")
    await save(sessions, TestSuiteOwner(id=uuid.uuid4(), project_id=project.id, suite_name="API", owner_user_id=owner.id))
    options = await client.get(f"{INBOX}/{failure.id}/reassign-options", headers=auth(lead))
    assert options.status_code == 200, options.text
    assert options.json()["suite_owner"]["user_id"] == str(owner.id)
    assert [person["full_name"] for person in options.json()["qa_engineers"]] == ["Eve Engineer"]

    moved = await _reassign(client, lead, failure.id, engineer)
    assert moved.status_code == 200, moved.text
    item = moved.json()
    assert (item["id"], item["project_name"], item["build_number"], item["run_seq"]) == (
        str(failure.id), "Checkout", "2", 2)
    assert item["navigation_url"] == f"/runs/{failure.test_run_id}/tests/{failure.id}"
    assert item["error_message"] == "x" * 277 + "..."
    assert (await _inbox(client, engineer), await _inbox(client, lead)) == ({str(failure.id)}, set())
    async with sessions() as db:
        [entry] = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    assert (entry.event_type, entry.context["from_name"], entry.context["to_name"]) == (
        "failure.reassigned", "Lee Lead", "Eve Engineer")
    assert (await _reassign(client, lead, failure.id, owner)).status_code == 200


async def test_a_failure_is_not_handed_on_without_the_role_or_to_just_anyone(client, sessions, project, lead, engineer):
    run = await _run(sessions, project)
    failure = await _failure(sessions, run, lead)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    for person in (engineer, outsider):
        assert (await _reassign(client, person, failure.id, engineer)).status_code == 403
        options = await client.get(f"{INBOX}/{failure.id}/reassign-options", headers=auth(person))
        assert (options.status_code, "requires QA_LEAD" in options.json()["detail"]) == (403, True)
    for person in (outsider, await make_user(sessions, UserRole.QA_LEAD, project)):
        refused = await _reassign(client, lead, failure.id, person)
        assert (refused.status_code, "New assignee must be" in refused.json()["detail"]) == (422, True)
    for answer in (await _reassign(client, lead, uuid.uuid4(), engineer),
                   await client.get(f"{INBOX}/{uuid.uuid4()}/reassign-options", headers=auth(lead))):
        assert (answer.status_code, answer.json()["detail"]) == (404, "Test case not found")
    passed = await _failure(sessions, run, lead, status="PASSED")
    assert (await _reassign(client, lead, passed.id, engineer)).status_code == 422
    assert await _stored(sessions, failure) == await _stored(sessions, passed) == (lead.id, "PENDING_REVIEW", None)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: the refusal to hand a failure on is not the same for every test (services/failed_test_reassignment_service.py, "
    "reassign_failure); marking a failure as looked at answers alike"))
async def test_a_person_outside_the_project_gets_one_refusal(client, sessions, project, lead, engineer):
    run = await _run(sessions, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    rows = [await _failure(sessions, run, lead, status=status) for status in ("FAILED", "PASSED")]
    marked = [await _triage(client, outsider, row.id) for row in rows]
    if [answer.status_code for answer in marked] != [403, 403]:
        pytest.fail("marking a failure as looked at no longer answers alike")
    assert [(await _reassign(client, outsider, row.id, engineer)).status_code for row in rows] == [403, 403]


# -- looked at --------------------------------------------------------------------


async def test_a_failure_that_was_looked_at_leaves_the_inbox(client, sessions, project, lead, engineer):
    run = await _run(sessions, project)
    failure = await _failure(sessions, run, engineer, error_message="y" * 400)
    marked = await _triage(client, engineer, failure.id, "DEFECT_CREATED", "BUG-7")
    assert marked.status_code == 200, marked.text
    item = marked.json()
    assert (item["id"], item["triage_status"], item["triage_notes"], item["run_seq"]) == (
        str(failure.id), "DEFECT_CREATED", "BUG-7", 1)
    assert item["error_message"] == "y" * 277 + "..."
    assert await _inbox(client, engineer) == set()
    async with sessions() as db:
        row = await db.get(TestCase, failure.id)
    assert (row.triage_updated_by_user_id, row.triage_updated_at is not None) == (engineer.id, True)
    # A lead may put it back for the person it belongs to.
    assert (await _triage(client, lead, failure.id, "PENDING_REVIEW")).status_code == 200
    assert await _inbox(client, engineer) == {str(failure.id)}
    assert await _stored(sessions, failure) == (engineer.id, "PENDING_REVIEW", None)


async def test_only_its_assignee_or_a_lead_marks_a_failure_as_looked_at(client, sessions, project, lead, engineer):
    run = await _run(sessions, project)
    failure, passed = await _failure(sessions, run, engineer), await _failure(sessions, run, engineer, status="PASSED")
    colleague = await make_user(sessions, UserRole.QA_ENGINEER, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    former = await make_user(sessions, UserRole.QA_ENGINEER)  # assigned while a member of the project
    theirs = await _failure(sessions, run, former)
    for person, row in ((colleague, failure), (outsider, failure), (former, theirs)):
        refused = await _triage(client, person, row.id)
        assert (refused.status_code, "Only the assigned user" in refused.json()["detail"]) == (403, True)
    unknown = await _triage(client, lead, uuid.uuid4())
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "Test case not found")
    assert (await _triage(client, engineer, failure.id, "FINE")).status_code == 422
    assert (await _triage(client, engineer, passed.id)).status_code == 422
    assert await _stored(sessions, failure) == await _stored(sessions, passed) == (engineer.id, "PENDING_REVIEW", None)
    assert await _stored(sessions, theirs) == (former.id, "PENDING_REVIEW", None)
