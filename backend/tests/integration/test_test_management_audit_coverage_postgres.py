"""TM-4 A3 against real PostgreSQL: the writes that used to leave no row in the sealed audit trail.

``tests/regression/test_test_management_writes_are_audited.py`` proves every catalogue write route REACHES
the audit writer. This file proves what the rows hold, through the routes, with real accounts:

1. Requirement link and unlink: one ``test_case`` row each, naming the requirement; a refused link writes none.
2. Suites: created (with its owner), updated (only the fields that changed; an identical PATCH writes none),
   made the default (once), deleted (the name it had); a refused delete writes none.
3. Suite owner: assigned, then cleared; clearing an owner that is not set writes none.
4. A suite's review verdict on a run: from state, to state and the note.
5. A duplicate pair: dismissed (a replay is refused and writes no second row); merged, naming the kept case.
6. Clearing a case's stale mark: once, with the reason it carried.
7. Moving an automated test to another suite: one row for the move; a move to the suite it is in writes none.

Every row carries the account that made the request and the project, and nothing is written for a project
the account cannot reach.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    CanonicalTestCase,
    DuplicateTestCaseCandidate,
    LaunchStatus,
    ManagedTestCase,
    Project,
    ProjectMember,
    TestCaseAuditLog,
    TestRun,
    TestSuite,
    User,
    UserRole,
)
from app.routers import duplicates, rag_generation, suites
from app.routers import test_management as tm_router
from app.services import feature_flags

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TM = "/api/v1/test-management"


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    # The app's own engine is built lazily on whichever loop first touches it; dispose it before and after,
    # or its pooled connections outlive this test's loop and the next module gets "Event loop is closed".
    from app.db import postgres as app_postgres

    dsn = _dsn()
    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(dsn, pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


def _user(token: str, name: str, role: UserRole) -> User:
    return User(id=uuid.uuid4(), email=f"tma-{name}-{token}@example.invalid", username=f"tma-{name}-{token}",
                full_name=f"TMA {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True)


def _case(project_id, title, *, status="approved", stale=None):
    return ManagedTestCase(id=uuid.uuid4(), project_id=project_id, title=title, status=status, version=1,
                           priority="high", severity="major", test_type="functional", is_automated=False,
                           automation_status="not_automated", ai_generated=False,
                           is_stale=stale is not None, stale_reason=stale)


def _pair(project_id, one, two):
    low, high = sorted((one.id, two.id))
    return DuplicateTestCaseCandidate(id=uuid.uuid4(), project_id=project_id, case_a_id=low, case_b_id=high,
                                      band="strong", score=0.91, method="structural", reason="same steps")


@pytest.fixture
async def world(pg_engine, monkeypatch):
    async def _flag(key, **kwargs):
        return True

    monkeypatch.setattr(feature_flags, "is_enabled", _flag)   # requirement traceability on
    token = uuid.uuid4().hex[:10]
    lead, eng, tess, out = (_user(token, n, r) for n, r in (
        ("lead", UserRole.QA_LEAD), ("eng", UserRole.QA_ENGINEER), ("tess", UserRole.TESTER),
        ("out", UserRole.QA_LEAD)))
    a = Project(id=uuid.uuid4(), name=f"TMA A {token}", slug=f"tma-a-{token}")
    b = Project(id=uuid.uuid4(), name=f"TMA B {token}", slug=f"tma-b-{token}")
    one, two, three, four = (_case(a.id, f"Case {n}") for n in ("one", "two", "three", "four"))
    stale = _case(a.id, "Generated, source moved on", stale="source document changed")
    b_case = _case(b.id, "B only")
    default = TestSuite(id=uuid.uuid4(), project_id=a.id, name=f"Default {token}", is_default=True)
    checkout = TestSuite(id=uuid.uuid4(), project_id=a.id, name=f"Checkout {token}", tags=["web"])
    login = TestSuite(id=uuid.uuid4(), project_id=a.id, name=f"Login {token}")
    auto = CanonicalTestCase(id=uuid.uuid4(), project_id=a.id, test_suite_id=checkout.id,
                             test_fingerprint=f"tma-{token}", test_name="test_pay_by_card", status="active",
                             source="execution")
    run = TestRun(id=uuid.uuid4(), project_id=a.id, build_number=f"tma-{token}", jenkins_job="tma",
                  status=LaunchStatus.PASSED, ingestion_source="unknown")
    dismissable, mergeable = _pair(a.id, one, two), _pair(a.id, three, four)
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all([lead, eng, tess, out, a, b])
        await s.flush()
        s.add_all([ProjectMember(user_id=u.id, project_id=a.id, role=u.role.value) for u in (lead, eng, tess)])
        s.add(ProjectMember(user_id=out.id, project_id=b.id, role=out.role.value))
        s.add_all([one, two, three, four, stale, b_case, default, checkout, login, run])
        await s.flush()
        s.add_all([auto, dismissable, mergeable])
        await s.commit()
    try:
        yield SimpleNamespace(factory=factory, a=a, b=b, lead=lead, eng=eng, tess=tess, out=out, one=one, two=two,
                              three=three, four=four, stale=stale, b_case=b_case, default=default,
                              checkout=checkout, login=login, auto=auto, run=run, dismissable=dismissable,
                              mergeable=mergeable, token=token)
    finally:
        async with factory() as s:
            # The trail keeps its rows when a project goes (project_id SET NULL): remove this module's own.
            await s.execute(delete(TestCaseAuditLog).where(TestCaseAuditLog.project_id.in_([a.id, b.id])))
            await s.execute(delete(Project).where(Project.id.in_([a.id, b.id])))
            await s.execute(delete(User).where(User.id.in_([u.id for u in (lead, eng, tess, out)])))
            await s.commit()


def _client(world, user):
    app = FastAPI()
    for router in (tm_router.router, rag_generation.router, suites.router, duplicates.router):
        app.include_router(router)

    async def _db():
        # As the application's get_db: what a handler staged commits when the request ends.
        async with world.factory() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _trail(world, *, entity_type=None, project=None):
    """The audit rows of a project, oldest first, optionally of one entity type."""
    async with world.factory() as s:
        query = select(TestCaseAuditLog).where(TestCaseAuditLog.project_id == (project or world.a).id)
        if entity_type:
            query = query.where(TestCaseAuditLog.entity_type == entity_type)
        return list((await s.execute(query.order_by(TestCaseAuditLog.created_at, TestCaseAuditLog.action))).scalars())


def _shape(row):
    return (row.entity_type, row.entity_id, row.action, row.actor_id)


async def test_a_requirement_link_and_its_removal_are_in_the_trail(world):
    async with _client(world, world.tess) as c:
        made = await c.post(f"{TM}/cases/{world.one.id}/requirements",
                            json={"requirement_key": "REQ-7", "requirement_title": "Pay by card",
                                  "link_type": "verifies"})
        assert made.status_code == 201, made.text
        refused = await c.post(f"{TM}/cases/{world.one.id}/requirements",
                               json={"requirement_key": "REQ-8", "link_type": "sort-of"})
        assert refused.status_code == 422, refused.text
        gone = await c.delete(f"{TM}/cases/{world.one.id}/requirements/{made.json()['id']}")
        assert gone.status_code == 204, gone.text

    linked, unlinked = await _trail(world)
    assert _shape(linked) == ("test_case", world.one.id, "requirement_linked", world.tess.id)
    assert linked.new_values == {"requirement_key": "REQ-7", "link_type": "verifies",
                                 "requirement_title": "Pay by card"}
    assert linked.actor_name == "TMA Tess"
    assert _shape(unlinked) == ("test_case", world.one.id, "requirement_unlinked", world.tess.id)
    assert unlinked.old_values == linked.new_values and unlinked.new_values is None


async def test_another_projects_member_changes_nothing_and_records_nothing(world):
    async with _client(world, world.out) as c:
        link = await c.post(f"{TM}/cases/{world.one.id}/requirements", json={"requirement_key": "REQ-9"})
        suite = await c.post("/api/v1/suites", json={"project_id": str(world.a.id), "name": "Not mine"})
        owner = await c.put(f"{TM}/suite-owners/{world.checkout.name}", params={"project_id": str(world.a.id)},
                            json={"owner_user_id": str(world.out.id)})
        stale = await c.post(f"{TM}/cases/{world.stale.id}/dismiss-stale")
        dismiss = await c.post(
            f"/api/v1/projects/{world.a.id}/duplicate-candidates/{world.dismissable.id}/dismiss")
    assert [r.status_code for r in (link, suite, owner, stale, dismiss)] == [403, 403, 403, 403, 403]
    assert await _trail(world) == [] and await _trail(world, project=world.b) == []


async def test_a_suites_life_is_in_the_trail(world):
    name = f"Payments {world.token}"
    async with _client(world, world.eng) as c:
        created = await c.post("/api/v1/suites", json={"project_id": str(world.a.id), "name": name,
                                                       "tags": ["web"], "owner_user_id": str(world.lead.id)})
        assert created.status_code == 201, created.text
        suite_id = created.json()["id"]
        same = await c.patch(f"/api/v1/suites/{suite_id}", json={"name": name})
        assert same.status_code == 200, same.text
        renamed = await c.patch(f"/api/v1/suites/{suite_id}", json={"name": f"{name} v2", "tags": ["web"]})
        assert renamed.status_code == 200, renamed.text
    async with _client(world, world.lead) as c:
        assert (await c.post(f"/api/v1/suites/{suite_id}/set-default")).status_code == 200
        assert (await c.post(f"/api/v1/suites/{suite_id}/set-default")).status_code == 200   # already the default
        refused = await c.delete(f"/api/v1/suites/{suite_id}")                               # the default stays
        assert refused.status_code >= 400, refused.text
        removed = await c.delete(f"/api/v1/suites/{world.login.id}")
        assert removed.status_code == 204, removed.text

    rows = await _trail(world, entity_type="test_suite")
    assert [(r.action, r.actor_id) for r in rows] == [
        ("created", world.eng.id), ("updated", world.eng.id), ("set_default", world.lead.id),
        ("deleted", world.lead.id),
    ]
    made, updated, default, deleted = rows
    assert made.entity_id == uuid.UUID(suite_id)
    assert made.new_values == {"name": name, "description": None, "tags": ["web"],
                               "owner_user_id": str(world.lead.id)}
    assert updated.old_values == {"name": name} and updated.new_values == {"name": f"{name} v2"}
    assert default.new_values == {"is_default": True, "name": f"{name} v2"}
    assert deleted.entity_id == world.login.id and deleted.old_values["name"] == world.login.name


async def test_a_suites_owner_is_in_the_trail(world):
    url, params = f"{TM}/suite-owners/{world.checkout.name}", {"project_id": str(world.a.id)}
    async with _client(world, world.lead) as c:
        nothing = await c.put(url, params=params, json={"owner_user_id": None})       # none set: nothing to clear
        assert nothing.status_code == 200, nothing.text
        assert await _trail(world, entity_type="suite_owner") == []
        assert (await c.put(url, params=params, json={"owner_user_id": str(world.lead.id)})).status_code == 200
        assert (await c.put(url, params=params, json={"owner_user_id": str(world.lead.id)})).status_code == 200
        assert (await c.put(url, params=params, json={"owner_user_id": None})).status_code == 200

    assigned, cleared = await _trail(world, entity_type="suite_owner")
    assert (assigned.action, assigned.actor_id) == ("assigned", world.lead.id)
    assert assigned.old_values == {"suite_name": world.checkout.name, "owner_user_id": None}
    assert assigned.new_values == {"suite_name": world.checkout.name, "owner_user_id": str(world.lead.id)}
    assert (cleared.action, cleared.entity_id) == ("cleared", assigned.entity_id)
    assert cleared.old_values["owner_user_id"] == str(world.lead.id) and cleared.new_values["owner_user_id"] is None


async def test_a_suite_review_verdict_is_in_the_trail(world):
    url = f"{TM}/suite-reviews/by-run/{world.run.id}/{world.checkout.name}"
    async with _client(world, world.eng) as c:
        first = await c.put(url, json={"state": "review_later", "note": "waiting for the payment team"})
        assert first.status_code == 200, first.text
        second = await c.put(url, json={"state": "confirmed", "note": "real failures, tickets raised"})
        assert second.status_code == 200, second.text

    later, confirmed = await _trail(world, entity_type="suite_review")
    assert (later.action, later.actor_id, later.transition_from, later.transition_to) == (
        "reviewed", world.eng.id, "pending", "review_later")
    assert later.details == "waiting for the payment team"
    assert (confirmed.transition_from, confirmed.transition_to) == ("review_later", "confirmed")
    assert confirmed.entity_id == later.entity_id == uuid.UUID(second.json()["id"])
    assert confirmed.new_values == {"suite_name": world.checkout.name, "test_run_id": str(world.run.id)}


async def test_resolving_a_duplicate_pair_is_in_the_trail(world):
    base = f"/api/v1/projects/{world.a.id}/duplicate-candidates"
    async with _client(world, world.eng) as c:
        dismissed = await c.post(f"{base}/{world.dismissable.id}/dismiss")
        assert dismissed.status_code == 200, dismissed.text
        replay = await c.post(f"{base}/{world.dismissable.id}/dismiss")
        assert replay.status_code == 409, replay.text
        wrong = await c.post(f"{base}/{world.mergeable.id}/merge",
                             json={"candidate_id": str(world.mergeable.id), "keep_case_id": str(world.one.id)})
        assert wrong.status_code == 400, wrong.text                      # not one of the pair's two cases
        merged = await c.post(f"{base}/{world.mergeable.id}/merge",
                              json={"candidate_id": str(world.mergeable.id), "keep_case_id": str(world.three.id)})
        assert merged.status_code == 200, merged.text

    first, second = await _trail(world, entity_type="duplicate_candidate")
    assert _shape(first) == ("duplicate_candidate", world.dismissable.id, "dismissed", world.eng.id)
    assert first.new_values == {"status": "dismissed", "case_a_id": str(world.dismissable.case_a_id),
                                "case_b_id": str(world.dismissable.case_b_id)}
    assert _shape(second) == ("duplicate_candidate", world.mergeable.id, "merged", world.eng.id)
    assert second.new_values == {"status": "merged", "kept_case_id": str(world.three.id),
                                 "other_case_id": str(world.four.id), "deprecated_case_id": None}
    assert await _trail(world, entity_type="test_case") == [], "neither case changed, so neither has a row"


async def test_clearing_a_stale_mark_is_in_the_trail_once(world):
    async with _client(world, world.eng) as c:
        assert (await c.post(f"{TM}/cases/{world.stale.id}/dismiss-stale")).status_code == 204
        assert (await c.post(f"{TM}/cases/{world.stale.id}/dismiss-stale")).status_code == 204   # not marked now
        assert (await c.post(f"{TM}/cases/{world.one.id}/dismiss-stale")).status_code == 204     # never marked

    (row,) = await _trail(world)
    assert _shape(row) == ("test_case", world.stale.id, "dismiss_stale", world.eng.id)
    assert row.old_values == {"is_stale": True, "stale_reason": "source document changed"}
    assert row.new_values == {"is_stale": False}
    async with world.factory() as s:
        assert (await s.get(ManagedTestCase, world.stale.id)).is_stale is False


async def test_moving_an_automated_test_between_suites_is_in_the_trail(world):
    async with _client(world, world.eng) as c:
        stays = await c.post(f"/api/v1/canonical-test-cases/{world.auto.id}/link",
                             json={"test_suite_id": str(world.checkout.id)})
        assert stays.status_code == 200, stays.text
        assert await _trail(world, entity_type="suite_membership") == [], "already there: nothing moved"
        moved = await c.post("/api/v1/canonical-test-cases/bulk-link",
                             json={"target_test_suite_id": str(world.login.id),
                                   "canonical_ids": [str(world.auto.id)]})
        assert moved.status_code == 200, moved.text

    (row,) = await _trail(world, entity_type="suite_membership")
    assert _shape(row) == ("suite_membership", world.login.id, "moved", world.eng.id)
    assert row.old_values == {"suites": [world.checkout.name]}
    assert row.new_values == {"suite": world.login.name, "count": 1, "tests": ["test_pay_by_card"]}
