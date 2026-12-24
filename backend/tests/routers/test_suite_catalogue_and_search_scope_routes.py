"""The suite catalogue and search: who sees a suite, a catalogued test or a search count, and who changes them."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    CanonicalTestCase,
    Defect,
    FlakyQuarantineRequest,
    ManagedTestCase,
    ProjectMember,
    Release,
    TestCase,
    TestCaseAuditLog,
    TestRun,
    TestStatus,
    TestSuite,
    TestSuiteOwner,
    UserRole,
)
from app.routers import search as search_router
from app.services import semantic_search as semantic
from app.worker import tasks
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

SUITES = "/api/v1/suites"
CATALOGUE = "/api/v1/canonical-test-cases"
SEARCH = "/api/v1/search"
DAY = datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(
        CanonicalTestCase, Defect, FlakyQuarantineRequest, ManagedTestCase, Release, TestCase, TestCaseAuditLog,
        TestRun, TestSuite, TestSuiteOwner,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def elsewhere(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


@pytest.fixture
async def outsider(sessions, elsewhere):
    return await make_user(sessions, UserRole.QA_LEAD, elsewhere)


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


async def _suite(sessions, project, name="Payments", **values):
    return await save(sessions, TestSuite(**{"id": uuid.uuid4(), "project_id": project.id, "name": name, **values}))


async def _test(sessions, suite, name, **values):
    """One test of the catalogue."""
    return await save(sessions, CanonicalTestCase(**{
        "id": uuid.uuid4(), "project_id": suite.project_id, "test_suite_id": suite.id, "test_name": name,
        "test_fingerprint": uuid.uuid4().hex, "status": "active", "source": "execution", **values}))


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _reload(sessions, row):
    async with sessions() as db:
        return await db.get(type(row), row.id)


# ── suites ───────────────────────────────────────────────────────────────────


async def test_a_suite_is_read_with_its_size_by_members_and_administrators(
        client, sessions, project, viewer, outsider, admin):
    suite, other = await _suite(sessions, project, description="Money"), await _suite(sessions, project, "Login")
    for name in ("refund", "charge"):
        await _test(sessions, suite, name)
    await _test(sessions, other, "sign in")

    async def read(person, suite_id=suite.id):
        return await client.get(f"{SUITES}/{suite_id}", headers=auth(person))

    mine = await read(viewer)
    assert (mine.status_code, mine.json()["name"], mine.json()["description"], mine.json()["test_case_count"]) == (
        200, "Payments", "Money", 2)
    assert (await read(admin)).json()["test_case_count"] == 2
    assert ((await read(outsider)).status_code, (await read(viewer, uuid.uuid4())).status_code) == (403, 404)


async def test_a_suite_of_an_archived_project_is_not_found(client, sessions, admin):
    suite = await _suite(sessions, await make_project(sessions, is_active=False))

    assert (await client.get(f"{SUITES}/{suite.id}", headers=auth(admin))).status_code == 404


async def test_a_new_suite_may_name_a_lead_of_the_project_as_its_owner(
        client, sessions, project, viewer, engineer, outsider):
    lead = await make_user(sessions, UserRole.QA_LEAD, project)

    async def create(person, owner):
        return await client.post(SUITES, headers=auth(person), json={
            "project_id": str(project.id), "name": " Payments ", "owner_user_id": str(owner.id)})

    refused = [(await create(person, owner)).status_code for person, owner in (
        (engineer, engineer), (engineer, outsider), (viewer, lead), (outsider, outsider))]
    assert refused == [400, 400, 403, 403]
    assert await _rows(sessions, TestSuite) == [] and await _rows(sessions, TestSuiteOwner) == []

    created = await create(engineer, lead)

    assert (created.status_code, created.json()["name"], created.json()["test_case_count"]) == (201, "Payments", 0)
    (suite,), (owner,) = await _rows(sessions, TestSuite), await _rows(sessions, TestSuiteOwner)
    assert (suite.project_id, suite.is_default) == (project.id, False)
    assert (owner.project_id, owner.suite_name, owner.owner_user_id) == (project.id, "Payments", lead.id)


@pytest.mark.xfail(strict=True, reason=(
    "BUG: a suite name of blanks is accepted and stored as an empty name (create and rename trim it after the length "
    "check)"))
@pytest.mark.parametrize("write", ["create", "rename"])
async def test_a_suite_needs_a_name(client, sessions, project, engineer, write):
    suite = await _suite(sessions, project)
    if write == "create":
        answer = await client.post(SUITES, json={"project_id": str(project.id), "name": "  "}, headers=auth(engineer))
    else:
        answer = await client.patch(f"{SUITES}/{suite.id}", json={"name": "  "}, headers=auth(engineer))
    if answer.status_code >= 500 or answer.status_code in (401, 403, 404):
        raise RuntimeError(f"answered {answer.status_code}")

    assert answer.status_code == 422
    assert [row.name for row in await _rows(sessions, TestSuite)] == ["Payments"]


# ── the catalogue ────────────────────────────────────────────────────────────


async def test_the_catalogue_is_kept_to_the_readers_projects(
        client, sessions, project, elsewhere, viewer, outsider, admin):
    payments, login = await _suite(sessions, project), await _suite(sessions, project, "Login")
    theirs = await _suite(sessions, elsewhere, "Theirs")
    await _test(sessions, payments, "b refund")
    await _test(sessions, payments, "c charge", status="deleted")
    await _test(sessions, login, "a sign in")
    await _test(sessions, theirs, "d theirs")

    async def names(person, **params):
        answer = (await client.get(CATALOGUE, params=params, headers=auth(person))).json()
        return [item["test_name"] for item in answer["items"]], answer["total"]

    assert await names(viewer) == (["a sign in", "b refund", "c charge"], 3)
    assert await names(viewer, project_id=str(project.id), size=2, page=2) == (["c charge"], 3)
    assert await names(viewer, suite_id=str(payments.id), status="active") == (["b refund"], 1)
    assert await names(outsider) == (["d theirs"], 1)
    assert (await names(admin))[1] == 4
    assert await names(await make_user(sessions, UserRole.VIEWER)) == ([], 0)
    refused = await client.get(CATALOGUE, params={"project_id": str(project.id)}, headers=auth(outsider))
    assert refused.status_code == 403


async def test_tests_that_vanished_wait_for_a_decision_in_the_readers_projects(
        client, sessions, project, elsewhere, viewer, admin):
    suite, theirs = await _suite(sessions, project), await _suite(sessions, elsewhere)
    await _test(sessions, suite, "still there")
    await _test(sessions, suite, "vanished later", status="deleted", deleted_observed_at=DAY + timedelta(days=1))
    await _test(sessions, suite, "vanished first", status="deleted", deleted_observed_at=DAY)
    await _test(sessions, suite, "retired", status="deleted", deleted_observed_at=DAY, retirement_confirmed_at=DAY)
    await _test(sessions, theirs, "theirs", status="deleted", deleted_observed_at=DAY + timedelta(days=2))

    async def names(person):
        answer = (await client.get(f"{CATALOGUE}/orphaned", headers=auth(person))).json()
        return [item["test_name"] for item in answer["items"]]

    assert await names(viewer) == ["vanished first", "vanished later"]
    assert await names(admin) == ["vanished first", "vanished later", "theirs"]


async def test_one_test_of_the_catalogue_is_for_members_of_its_project(
        client, sessions, project, viewer, outsider):
    test = await _test(sessions, await _suite(sessions, project), "refund", class_name="pay.Refund", tags=["slow"])

    shown = await client.get(f"{CATALOGUE}/{test.id}", headers=auth(viewer))

    assert (shown.status_code, shown.json()["test_name"], shown.json()["class_name"], shown.json()["tags"]) == (
        200, "refund", "pay.Refund", ["slow"])
    assert (await client.get(f"{CATALOGUE}/{test.id}", headers=auth(outsider))).status_code == 403
    assert (await client.get(f"{CATALOGUE}/{uuid.uuid4()}", headers=auth(viewer))).status_code == 404


async def test_a_test_is_unlinked_from_its_authored_case_with_a_reason(
        client, sessions, project, viewer, engineer, outsider):
    case = await save(sessions, ManagedTestCase(id=uuid.uuid4(), project_id=project.id, title="Refund a card"))
    test = await _test(sessions, await _suite(sessions, project), "refund", source="linked",
                       managed_test_case_id=case.id)

    async def unlink(person, reason="Two different tests", test_id=test.id):
        return await client.request(
            "DELETE", f"{CATALOGUE}/{test_id}/managed-link", json={"reason": reason}, headers=auth(person))

    refused = [(await unlink(viewer)).status_code, (await unlink(outsider)).status_code,
               (await unlink(engineer, "  ")).status_code, (await unlink(engineer, test_id=uuid.uuid4())).status_code]
    assert refused == [403, 403, 422, 404]
    assert (await _reload(sessions, test)).managed_test_case_id == case.id

    answer = await unlink(engineer)

    assert (answer.status_code, answer.json()["managed_test_case_id"], answer.json()["source"]) == (
        200, None, "execution")
    stored = await _reload(sessions, test)
    assert (stored.managed_test_case_id, stored.source) == (None, "execution")
    (entry,) = await _rows(sessions, TestCaseAuditLog)
    assert (entry.action, entry.reason, entry.actor_id) == ("unlink_managed_case", "Two different tests", engineer.id)
    assert entry.old_values["managed_test_case_id"] == str(case.id)
    assert (await unlink(engineer)).status_code == 409


# ── search ───────────────────────────────────────────────────────────────────


async def _run(sessions, project, *names):
    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="7", status="FAILED", created_at=DAY))
    return [await save(sessions, TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_name=name, full_name=name, test_fingerprint=uuid.uuid4().hex,
        status=TestStatus.FAILED)) for name in names]


async def test_the_search_counts_cover_the_projects_a_person_belongs_to(
        client, sessions, project, elsewhere, admin):
    third = await make_project(sessions)
    member_of_two = await make_user(sessions, UserRole.VIEWER, project, elsewhere)
    await _run(sessions, project, "refund", "charge")
    await _run(sessions, elsewhere, "sign in")
    await _run(sessions, third, "theirs")
    await _suite(sessions, project)
    await _suite(sessions, third)

    async def counts(person):
        answer = (await client.get(f"{SEARCH}/entity-counts", headers=auth(person))).json()
        return answer["test_run"], answer["test_case"], answer["suite"]

    assert await counts(member_of_two) == (2, 3, 1)
    assert await counts(admin) == (3, 4, 2)
    assert await counts(await make_user(sessions, UserRole.VIEWER)) == (0, 0, 0)


async def test_a_reindex_needs_the_lead_role_in_that_very_project(client, sessions, project, monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.reindex_search, "apply_async",
                        lambda *, kwargs: queued.append(kwargs) or SimpleNamespace(id="task-1"))
    lead_who_only_reads_here = await make_user(sessions, UserRole.QA_LEAD)
    await save(sessions, ProjectMember(
        user_id=lead_who_only_reads_here.id, project_id=project.id, role=UserRole.VIEWER.value))
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    url = f"{SEARCH}/reindex"

    refused = await client.post(url, params={"project_id": str(project.id)}, headers=auth(lead_who_only_reads_here))
    assert (refused.status_code, queued) == (403, [])
    asked = await client.post(url, params={"project_id": str(project.id), "full": True}, headers=auth(lead))

    assert (asked.status_code, asked.json()["task_id"], asked.json()["mode"]) == (200, "task-1", "full")
    assert queued == [{"project_id": str(project.id), "full": True}]


async def test_a_test_without_words_has_no_similar_failures(client, sessions, project, viewer, monkeypatch):
    asked = []

    async def _index(_db, *, q, **_kwargs):
        asked.append(q)
        return [], 0, 0

    monkeypatch.setattr(semantic, "semantic_search", _index)
    wordless, named = await _run(sessions, project, " ", "refund")

    for test_id in (uuid.uuid4(), wordless.id):
        answer = await client.get(f"{SEARCH}/similar/{test_id}", headers=auth(viewer))
        assert (answer.status_code, answer.json()["items"], answer.json()["query"]) == (200, [], str(test_id))
    assert asked == []
    assert (await client.get(f"{SEARCH}/similar/{named.id}", headers=auth(viewer))).json()["query"] == "refund"
    assert asked == ["refund"]


async def test_a_release_outside_the_readers_projects_reads_like_an_unknown_one(client, sessions, project):
    await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="Autumn", version="4.2"))
    belongs_nowhere = await make_user(sessions, UserRole.VIEWER)

    answer = await client.get(f"{SEARCH}/global", params={"q": "release:4.2 refund"}, headers=auth(belongs_nowhere))

    assert (answer.status_code, answer.json()["items"], answer.json()["parsed"]["release_unresolved"]) == (
        200, [], "4.2")


async def test_a_recent_search_of_a_project_the_person_lost_is_left_out(client, project, elsewhere, viewer, monkeypatch):
    def _entry(q, project_id):
        return {"q": q, "scope": "all", "mode": "keyword", "project_id": project_id, "result_count": 1,
                "counts_exact": True, "ts": DAY.isoformat()}

    asked = []

    async def _stored(user_id):
        asked.append(user_id)
        return [_entry("everywhere", None), _entry("mine", str(project.id)), _entry("lost", str(elsewhere.id)),
                _entry("damaged", "not-an-id")]

    monkeypatch.setattr(search_router, "read_recents", _stored)

    answer = await client.get(f"{SEARCH}/recent", headers=auth(viewer))

    assert answer.status_code == 200 and asked == [str(viewer.id)]
    assert [item["q"] for item in answer.json()["items"]] == ["everywhere", "mine"]
