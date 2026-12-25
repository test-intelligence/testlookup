"""One suite under ``/api/v1/test-management``: who is in it, what changed, who owns it and who reviewed it."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select

from app.models.postgres import (
    CanonicalTestCase,
    FeatureFlag,
    Project,
    ProjectMember,
    SuiteMembership,
    SuiteMembershipEvent,
    SuiteRunReview,
    TestCase,
    TestCaseAuditLog,
    TestRun,
    TestSuite,
    TestSuiteOwner,
    UserRole,
)
from app.services.suite_membership_cutover import FEATURE_FLAG
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

BASE = "/api/v1/test-management"
DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    # TestCaseAuditLog: naming a suite's owner and giving a verdict on a suite's run each write an audit row.
    async with database(SuiteMembership, SuiteMembershipEvent, CanonicalTestCase, TestSuite, TestRun, TestCase,
                        FeatureFlag, TestSuiteOwner, SuiteRunReview, TestCaseAuditLog) as maker:
        @event.listens_for(maker.kw["bind"].sync_engine, "connect")
        def _connected(connection, _record):
            connection.create_function("LEAST", 2, min)  # the analytics envelope counts with it

        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


async def _run(sessions, project, **values):
    return await save(sessions, TestRun(**{
        "id": uuid.uuid4(), "project_id": project.id, "build_number": uuid.uuid4().hex[:6], "status": "PASSED",
        "created_at": DAY, **values}))


async def _get(client, user, path, project=None, **params):
    if project is not None:
        params["project_id"] = str(getattr(project, "id", project))
    return await client.get(f"{BASE}{path}", headers=auth(user), params=params)


# -- membership, changes and removals ---------------------------------------------


async def _legacy(sessions, project, name, suite="api", **values):
    return await save(sessions, SuiteMembership(**{
        "id": uuid.uuid4(), "project_id": project.id, "suite_name": suite, "test_name": name,
        "test_fingerprint": uuid.uuid4().hex, "status": "active", "source": "execution", **values}))


async def _legacy_on(sessions):
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key=FEATURE_FLAG, enabled_global=True, rollout_percent=100))


async def test_the_members_of_a_suite_are_listed_by_name_and_status(client, sessions, project, viewer):
    await _legacy_on(sessions)
    run = await _run(sessions, project)
    await _legacy(sessions, project, "pays", last_seen_run_id=run.id, first_seen_run_id=run.id, class_name="Pay")
    await _legacy(sessions, project, "adds")
    await _legacy(sessions, project, "gone", status="deleted")
    await _legacy(sessions, project, "other suite", suite="ui")
    await _legacy(sessions, await make_project(sessions), "foreign")

    listed = (await _get(client, viewer, "/suites/api/membership", project)).json()
    assert [m["test_name"] for m in listed] == ["adds", "pays"]
    assert (listed[1]["class_name"], listed[1]["last_seen_run_id"], listed[1]["first_seen_run_id"]) == (
        "Pay", str(run.id), str(run.id))
    gone = (await _get(client, viewer, "/suites/api/membership", project, status="deleted")).json()
    assert [(m["test_name"], m["status"]) for m in gone] == [("gone", "deleted")]
    assert (await _get(client, viewer, "/suites/api/membership", project, status="lost")).status_code == 422


async def test_changes_and_removals_come_newest_first(client, sessions, project, viewer):
    await _legacy_on(sessions)
    old, new = await _run(sessions, project), await _run(sessions, project)
    for hours, name, kind, run in ((1, "adds", "added", old), (3, "pays", "deleted", new), (2, "pays", "added", old)):
        await save(sessions, SuiteMembershipEvent(
            id=uuid.uuid4(), project_id=project.id, suite_name="api", test_fingerprint="f", test_name=name,
            event_type=kind, run_id=run.id, new_values={"status": kind}, created_at=DAY + timedelta(hours=hours)))
    await save(sessions, SuiteMembershipEvent(
        id=uuid.uuid4(), project_id=(await make_project(sessions)).id, suite_name="api", test_fingerprint="f",
        test_name="foreign", event_type="added", created_at=DAY))

    async def _changes(**params):
        answer = await _get(client, viewer, "/suites/api/changes", project, **params)
        assert answer.status_code == 200, answer.text
        return [(e["test_name"], e["event_type"], e["run_id"]) for e in answer.json()]

    expected = [("pays", "deleted", str(new.id)), ("pays", "added", str(old.id)), ("adds", "added", str(old.id))]
    assert await _changes() == expected
    assert await _changes(limit=1) == expected[:1]
    assert await _changes(run_id=str(old.id)) == expected[1:]
    assert (await _get(client, viewer, "/suites/api/changes", project, limit=201)).status_code == 422

    for hours, name in ((1, "earlier"), (2, "later")):
        await _legacy(sessions, project, name, suite="api-deleted", status="needs_review", deleted_at_run_id=new.id,
                      review_tag="gone", updated_at=DAY + timedelta(hours=hours))
    await _legacy(sessions, project, "still here")
    removed = (await _get(client, viewer, "/suites/api/deleted", project)).json()
    assert [(m["test_name"], m["original_suite"], m["deleted_at_run_id"], m["review_tag"]) for m in removed] == [
        ("later", "api", str(new.id), "gone"), ("earlier", "api", str(new.id), "gone")]


async def test_after_the_cutover_the_catalog_answers(client, sessions, project, viewer):
    suite = await save(sessions, TestSuite(id=uuid.uuid4(), project_id=project.id, name="api", is_default=False))
    run = await _run(sessions, project)
    for name, status in (("kept", "active"), ("lost", "deleted")):
        await save(sessions, CanonicalTestCase(
            id=uuid.uuid4(), project_id=project.id, test_suite_id=suite.id, test_fingerprint=uuid.uuid4().hex,
            test_name=name, status=status, source="execution", first_seen_run_id=run.id,
            deleted_at_run_id=run.id if status == "deleted" else None,
            deleted_observed_at=DAY + timedelta(days=1) if status == "deleted" else None))
    await _legacy(sessions, project, "stale")

    async def _names(path, **params):
        return [m["test_name"] for m in (await _get(client, viewer, path, project, **params)).json()]

    assert await _names("/suites/api/membership") == ["kept"]
    assert await _names("/suites/api/membership", status="needs_review") == ["lost"]
    assert await _names("/suites/api/deleted") == ["lost"]
    changes = (await _get(client, viewer, "/suites/api/changes", project, limit=2, run_id=str(run.id))).json()
    assert (changes[0]["test_name"], changes[0]["event_type"], len(changes)) == ("lost", "deleted", 2)


@pytest.mark.parametrize("path,row", [("membership", "api"), ("deleted", "api-deleted"), ("changes", "api")])
async def test_a_suite_name_two_projects_share_shows_only_the_callers(client, sessions, project, viewer, path, row):
    await _legacy_on(sessions)
    foreign = await make_project(sessions)
    for owner in (project, foreign):
        await _legacy(sessions, owner, "t", suite=row)
        await save(sessions, SuiteMembershipEvent(
            id=uuid.uuid4(), project_id=owner.id, suite_name="api", test_fingerprint="f", test_name="t",
            event_type="added", created_at=DAY))
    url = f"/suites/api/{path}"
    assert len((await _get(client, viewer, url, project)).json()) == 1
    assert (await _get(client, viewer, url, foreign)).status_code == 403
    assert (await _get(client, viewer, url)).json() == []  # no project named: nothing, not everyone's
    admin = await make_user(sessions, UserRole.ADMIN)
    assert len((await _get(client, admin, url)).json()) == 2
    assert (await client.get(f"{BASE}{url}")).status_code == 401


async def test_without_a_project_the_suite_pages_are_empty_and_say_why(client, sessions, project, viewer):
    suites = await _get(client, viewer, "/suites")
    assert (suites.status_code, suites.json()) == (200, [])
    trend = (await _get(client, viewer, "/suites/api/trend", days=7, suite_name="ui")).json()
    assert (trend["suite_name"], trend["points"], trend["meta"]["measured"]) == ("api", [], False)
    assert "select a project" in trend["meta"]["reason"]
    # The suite is the one in the path; the query parameter is reported, not applied.
    assert any("suite named in the path" in f["reason"] for f in trend["meta"]["ignored_filters"])
    cases = await _get(client, viewer, "/suites/api/cases", limit=7)
    assert cases.json() == {"items": [], "total": 0, "page": 1, "pages": 0, "size": 7}
    foreign = await make_project(sessions)
    for path in ("/suites", "/suites/api/trend", "/suites/api/cases"):
        assert (await _get(client, viewer, path, foreign)).status_code == 403


# -- owners -----------------------------------------------------------------------


async def _own(client, user, project, owner, suite="api"):
    return await client.put(f"{BASE}/suite-owners/{suite}", headers=auth(user), params={"project_id": str(project.id)},
                            json={"owner_user_id": str(owner.id) if owner else None})


async def _owners(client, user, project, **params):
    answer = await _get(client, user, "/suite-owners", project, **params)
    assert answer.status_code == 200, answer.text
    return [(o["suite_name"], o["owner_user_id"], o["owner_email"], o["is_fallback"]) for o in answer.json()]


async def test_a_suite_has_its_own_owner_or_the_projects(client, sessions, project, viewer):
    lead, manager = await make_user(sessions, UserRole.QA_LEAD, project), await make_user(sessions, UserRole.VIEWER)
    assert await _owners(client, viewer, project, suite_name="api") == [("api", None, None, False)]

    assigned = await _own(client, lead, project, lead)
    assert (assigned.status_code, assigned.json()["owner_user_id"], assigned.json()["is_fallback"]) == (
        200, str(lead.id), False)
    explicit = [("api", str(lead.id), lead.email, False)]
    assert await _owners(client, viewer, project) == explicit
    assert await _owners(client, viewer, project, suite_name="api") == explicit
    admin = await make_user(sessions, UserRole.ADMIN)
    assert (await _own(client, lead, project, admin)).json()["owner_user_id"] == str(admin.id)

    async with sessions() as db:
        (await db.get(Project, project.id)).manager_user_id = manager.id
        await db.commit()
    cleared = await _own(client, lead, project, None)
    assert (cleared.json()["owner_user_id"], cleared.json()["is_fallback"]) == (str(manager.id), True)
    assert await _owners(client, viewer, project, suite_name="api") == [("api", str(manager.id), manager.email, True)]
    assert await _owners(client, viewer, project) == []


async def test_who_may_own_a_suite_and_who_may_say_so(client, sessions, project, viewer):
    lead, elsewhere = await make_user(sessions, UserRole.QA_LEAD, project), await make_project(sessions)
    outsider = await make_user(sessions, UserRole.QA_LEAD, elsewhere)
    guest = await make_user(sessions, UserRole.QA_LEAD)
    await save(sessions, ProjectMember(user_id=guest.id, project_id=project.id, role="VIEWER"))
    assert (await _own(client, lead, project, lead)).status_code == 200
    for candidate in (viewer, outsider, type("Unknown", (), {"id": uuid.uuid4()})):
        assert (await _own(client, lead, project, candidate)).status_code == 400
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    for caller in (viewer, engineer, outsider, guest):
        assert (await _own(client, caller, project, None)).status_code == 403
    for url in ("/suite-owners", "/suite-reviews"):
        assert (await _get(client, outsider, url, project)).status_code == 403
        assert (await _get(client, viewer, url)).status_code == 422
    assert await _owners(client, viewer, project) == [("api", str(lead.id), lead.email, False)]


# -- reviews ----------------------------------------------------------------------


async def _review(client, user, run, suite="api", **body):
    return await client.put(f"{BASE}/suite-reviews/by-run/{getattr(run, 'id', run)}/{suite}", headers=auth(user), json=body)


async def test_a_verdict_is_kept_per_run_and_suite_and_can_be_filtered(client, sessions, project, viewer):
    engineer, other = [await make_user(sessions, UserRole.QA_ENGINEER, project) for _ in range(2)]
    first, second = await _run(sessions, project), await _run(sessions, project)
    given = await _review(client, engineer, first, state="confirmed", note="real failure")
    assert given.status_code == 200, given.text
    assert (given.json()["state"], given.json()["reviewer_email"], given.json()["project_id"]) == (
        "confirmed", engineer.email, str(project.id))
    assert given.json()["reviewed_at"] is not None
    await _review(client, other, first, suite="ui", state="review_later")
    await _review(client, other, second, state="acknowledged")

    async def _listed(path="/suite-reviews", **params):
        answer = await _get(client, viewer, path, project, **params)
        assert answer.status_code == 200, answer.text
        return {(r["test_run_id"], r["suite_name"], r["state"], r["reviewer_email"]) for r in answer.json()}

    one = (str(first.id), "api", "confirmed", engineer.email)
    two = (str(first.id), "ui", "review_later", other.email)
    three = (str(second.id), "api", "acknowledged", other.email)
    assert await _listed() == {one, two, three}
    assert await _listed(suite_name="api") == {one, three}
    assert await _listed(state="review_later") == {two}
    assert await _listed(test_run_id=str(first.id)) == {one, two}
    assert await _listed(reviewer_user_id=str(other.id), suite_name="api") == {three}
    assert await _listed(f"/suite-reviews/by-run/{first.id}") == {one, two}
    assert (await _get(client, viewer, "/suite-reviews", project, state="maybe")).status_code == 422

    # A second verdict replaces the first; back to pending clears the review date.
    again = await _review(client, other, first, state="pending")
    assert (again.json()["id"], again.json()["note"], again.json()["reviewed_at"]) == (given.json()["id"], None, None)
    async with sessions() as db:
        assert len((await db.execute(select(SuiteRunReview))).scalars().all()) == 3


async def test_reviews_of_a_run_are_for_its_project(client, sessions, project, viewer):
    run = await _run(sessions, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    assert (await _get(client, outsider, f"/suite-reviews/by-run/{run.id}")).status_code == 403
    assert (await _get(client, viewer, f"/suite-reviews/by-run/{uuid.uuid4()}")).status_code == 404
    for user, target, body, status in (
        (outsider, run, {"state": "confirmed"}, 403), (viewer, run, {"state": "confirmed"}, 403),
        (engineer, uuid.uuid4(), {"state": "confirmed"}, 404), (engineer, run, {"state": "maybe"}, 422),
    ):
        assert (await _review(client, user, target, **body)).status_code == status
    async with sessions() as db:
        assert (await db.execute(select(SuiteRunReview))).scalars().all() == []
