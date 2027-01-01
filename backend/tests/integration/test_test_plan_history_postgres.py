"""TM-3 V1 / V4 against real PostgreSQL: plan history, restore and version pinning.

Through the real plan router and real sessions (the app's own session
settings):

* a plan's creation is its version 1, and every change to its definition (an
  edit, an added or removed item, an item moved to the latest case version, a
  restore) is exactly one more version that names what it changed;
* an item is pinned to its case's version when it is added, an execution
  records the pinned version, and recording a result is NOT a plan version;
* a bulk add is one version however many cases it adds, counts what it left
  out, and never names a case of another project;
* a stale edit and a stale restore answer 409 with the current version, also
  when the request waited on the plan's row lock for the change that made it
  stale;
* a restore brings back the plan's fields and its item list as a new version,
  writes the audit rows and one activity row, and skips a case that is gone;
* a plan from before plan history reads an empty history without being
  written to, gets its baseline just before its first change, and the backfill
  writes the same row for every such plan, once, on a 1 + 1 pool.

Self-owned, project-scoped fixtures in the configured database; the module
skips only when the explicit opt-in DSN is absent.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    DataBackfill,
    ManagedTestCase,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    TestCaseAuditLog as AuditRow,
    TestPlan as PlanRow,
    TestPlanItem as ItemRow,
    TestPlanVersion as PlanVersionRow,
    User,
    UserRole,
)
from app.models.schemas import (
    ManagedTestCaseCreate,
    ManagedTestCaseUpdate,
    TestPlanUpdate as PlanUpdate,
)
from app.routers import test_management as tm_router
from app.services import test_plan_history_service as history
from app.services import test_plan_history_vocab as vocab
from app.worker.test_plan_backfill_runner import run_baseline_backfill
from app.services.test_management_service import (
    create_managed_test_case,
    lock_plan_for_change,
    update_managed_test_case,
    update_test_plan,
)

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    from app.db.postgres import dispose_engine_for_loop

    await dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await dispose_engine_for_loop()


def _user(token: str, name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"tm3-{name}-{token}@example.invalid",
        username=f"tm3-{name}-{token}",
        full_name=f"TM3 {name.title()}",
        hashed_password="not-a-real-password",
        role=role,
        is_active=True,
    )


@pytest.fixture
async def world(pg_engine):
    token = uuid.uuid4().hex[:12]
    tess = _user(token, "tester", UserRole.TESTER)
    vera = _user(token, "viewer", UserRole.VIEWER)
    outsider = _user(token, "outsider", UserRole.TESTER)
    project = Project(id=uuid.uuid4(), name=f"TM3 plans {token}", slug=f"tm3-plans-{token}")
    other = Project(id=uuid.uuid4(), name=f"TM3 other {token}", slug=f"tm3-other-{token}")
    # The app's own session settings (app.db.postgres.get_session_factory).
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([tess, vera, outsider, project, other])
        await session.flush()
        session.add_all([
            ProjectMember(user_id=tess.id, project_id=project.id, role=UserRole.TESTER.value),
            ProjectMember(user_id=vera.id, project_id=project.id, role=UserRole.VIEWER.value),
            ProjectMember(user_id=outsider.id, project_id=other.id, role=UserRole.TESTER.value),
        ])
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tess=tess, vera=vera, outsider=outsider, project=project, other=other, token=token,
        )
    finally:
        async with factory() as session:
            await session.execute(delete(DataBackfill).where(DataBackfill.name == "test_plan_history"))
            await session.execute(delete(AuditRow).where(AuditRow.project_id.in_([project.id, other.id])))
            await session.execute(delete(Project).where(Project.id.in_([project.id, other.id])))
            await session.execute(delete(User).where(User.id.in_([tess.id, vera.id, outsider.id])))
            await session.commit()


def _client(world, user):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _cases(world, titles, project=None, author=None):
    """Authored cases at v1, through the real create (each with its v1 snapshot)."""
    ids = []
    async with world.factory() as session:
        tess = await session.get(User, (author or world.tess).id)
        for title in titles:
            case = await create_managed_test_case(
                session, ManagedTestCaseCreate(project_id=(project or world.project).id, title=title), tess,
            )
            ids.append(case.id)
        await session.commit()
    return ids


async def _edit_case(world, case_id, title):
    """One edit of a case: its version moves on by one."""
    async with world.factory() as session:
        tess = await session.get(User, world.tess.id)
        current = await session.scalar(select(ManagedTestCase.version).where(ManagedTestCase.id == case_id))
        case = await update_managed_test_case(
            session, case_id, ManagedTestCaseUpdate(expected_version=current, title=title), tess,
        )
        await session.commit()
        return case.version


async def _new_plan(world, name="Release 4.2 regression", **fields):
    async with _client(world, world.tess) as client:
        created = await client.post(f"{BASE}/plans", json={"project_id": str(world.project.id), "name": name, **fields})
    assert created.status_code == 201, created.text
    return created.json()


async def _legacy_plan(world, name, case_ids=()):
    """A plan as a deployment from before 0284 holds it: no version row, items unpinned."""
    async with world.factory() as session:
        plan = PlanRow(project_id=world.project.id, name=name, created_by_id=world.tess.id, total_cases=len(case_ids))
        session.add(plan)
        await session.flush()
        for index, case_id in enumerate(case_ids):
            session.add(ItemRow(plan_id=plan.id, test_case_id=case_id, order_index=index))
        await session.commit()
        return plan.id


async def _versions(world, plan_id):
    async with world.factory() as session:
        return list((
            await session.execute(
                select(PlanVersionRow).where(PlanVersionRow.plan_id == plan_id).order_by(PlanVersionRow.version)
            )
        ).scalars().all())


async def _plan_row(world, plan_id):
    async with world.factory() as session:
        return await session.get(PlanRow, plan_id)


async def _items(world, plan_id):
    async with _client(world, world.tess) as client:
        answer = await client.get(f"{BASE}/plans/{plan_id}/items")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _audit(world, entity_type, action):
    async with world.factory() as session:
        return list((
            await session.execute(
                select(AuditRow).where(
                    AuditRow.project_id == world.project.id, AuditRow.entity_type == entity_type,
                    AuditRow.action == action,
                ).order_by(AuditRow.created_at)
            )
        ).scalars().all())


# ── creation, pinning, one version per change ────────────────────────────────


async def test_a_plan_is_created_at_version_1_and_each_change_is_one_more_version(world):
    login, refund, void = await _cases(world, ["Log in", "Refund a payment", "Void a payment"])
    plan = await _new_plan(world, objective="Payments regression")
    plan_id = plan["id"]
    assert plan["version"] == 1
    first = await _versions(world, plan_id)
    assert [(v.version, v.change_type, v.item_count, v.source, v.changed_by_id) for v in first] == [
        (1, "created", 0, "person", world.tess.id),
    ]
    assert (first[0].name, first[0].objective, first[0].status, first[0].items) == (
        "Release 4.2 regression", "Payments regression", "draft", [],
    )
    assert first[0].changed_fields is None and first[0].item_changes is None

    # the case moves to v2 BEFORE it is planned: the item is pinned to what the case reads now
    assert await _edit_case(world, refund, "Refund a card payment") == 2
    async with _client(world, world.tess) as client:
        added = await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(refund)})
        second = await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(login)})
    assert added.status_code == 201 and second.status_code == 201, (added.text, second.text)
    assert (added.json()["pinned_case_version"], added.json()["order_index"]) == (2, 0)
    assert (second.json()["pinned_case_version"], second.json()["order_index"]) == (1, 1)   # after the last item

    versions = await _versions(world, plan_id)
    assert [(v.version, v.change_type, v.item_count) for v in versions] == [
        (1, "created", 0), (2, "items_added", 1), (3, "items_added", 2),
    ]
    assert versions[2].items == [
        {"test_case_id": str(refund), "pinned_case_version": 2, "order_index": 0, "priority_override": None},
        {"test_case_id": str(login), "pinned_case_version": 1, "order_index": 1, "priority_override": None},
    ]
    assert versions[2].item_changes == {
        "added": {"count": 1, "items": [{"test_case_id": str(login), "pinned_case_version": 1}]},
    }
    assert (await _plan_row(world, plan_id)).version == 3
    assert [row.new_values["pinned_case_version"] for row in await _audit(world, "test_plan_item", "added")] == [2, 1]

    # the case is edited again: the item stays where it was planned, the list says both
    assert await _edit_case(world, refund, "Refund a card payment in full") == 3
    items = {item["test_case_id"]: item for item in await _items(world, plan_id)}
    assert (items[str(refund)]["pinned_case_version"], items[str(refund)]["case_version"]) == (2, 3)
    assert [item["test_case_id"] for item in await _items(world, plan_id)] == [str(refund), str(login)]

    # an execution records the pinned version and is NOT a plan version
    async with _client(world, world.tess) as client:
        ran = await client.patch(
            f"{BASE}/plans/{plan_id}/items/{items[str(refund)]['id']}/execute", json={"execution_status": "passed"},
        )
    assert ran.status_code == 200, ran.text
    assert ran.json()["executed_case_version"] == 2
    assert len(await _versions(world, plan_id)) == 3 and (await _plan_row(world, plan_id)).version == 3

    # removing an item is a version that names the case it removed
    async with _client(world, world.tess) as client:
        removed = await client.delete(f"{BASE}/plans/{plan_id}/items/{items[str(login)]['id']}")
    assert removed.status_code == 204, removed.text
    newest = (await _versions(world, plan_id))[-1]
    assert (newest.version, newest.change_type, newest.item_count) == (4, "items_removed", 1)
    assert newest.item_changes == {
        "removed": {"count": 1, "items": [{"test_case_id": str(login), "pinned_case_version": 1}]},
    }
    assert void not in {uuid.UUID(entry["test_case_id"]) for entry in newest.items}


async def test_update_to_latest_moves_the_pin_once_and_is_audited(world):
    (refund, login) = await _cases(world, ["Refund a payment", "Log in"])
    plan_id = (await _new_plan(world))["id"]
    async with _client(world, world.tess) as client:
        await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(refund)})
        await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(login)})
    await _edit_case(world, refund, "Refund a card payment")
    await _edit_case(world, refund, "Refund a card payment in full")           # the case is at v3, the pin at v1
    items = {item["test_case_id"]: item for item in await _items(world, plan_id)}
    before = (await _plan_row(world, plan_id)).version

    async with _client(world, world.tess) as client:
        one = await client.post(
            f"{BASE}/plans/{plan_id}/items/pin-latest", json={"item_ids": [items[str(refund)]["id"]]},
        )
        again = await client.post(f"{BASE}/plans/{plan_id}/items/pin-latest", json={})     # every item
        missing = await client.post(
            f"{BASE}/plans/{plan_id}/items/pin-latest", json={"item_ids": [str(uuid.uuid4())]},
        )
    assert one.status_code == 200, one.text
    assert one.json() == {"updated": 1, "already_current": 0, "plan_version": before + 1}
    # nothing left to move: no version, no audit row
    assert again.json() == {"updated": 0, "already_current": 2, "plan_version": before + 1}
    assert (missing.status_code, missing.json()["detail"]) == (404, "Item not found")

    newest = (await _versions(world, plan_id))[-1]
    assert (newest.version, newest.change_type) == (before + 1, "repinned")
    assert newest.item_changes == {
        "repinned": {"count": 1, "items": [{"test_case_id": str(refund), "from_version": 1, "to_version": 3}]},
    }
    rows = await _audit(world, "test_plan_item", "repinned")
    assert [(row.old_values, row.new_values["pinned_case_version"], row.actor_id) for row in rows] == [
        ({"pinned_case_version": 1}, 3, world.tess.id),
    ]
    items = {item["test_case_id"]: item for item in await _items(world, plan_id)}
    assert (items[str(refund)]["pinned_case_version"], items[str(refund)]["case_version"]) == (3, 3)


async def test_a_bulk_add_is_one_version_and_never_names_another_projects_case(world):
    ids = await _cases(world, [f"Checkout step {n}" for n in range(6)])
    (foreign,) = await _cases(world, ["Another project's case"], project=world.other, author=world.outsider)
    plan_id = (await _new_plan(world))["id"]
    async with _client(world, world.tess) as client:
        await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(ids[0])})
        bulk = await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={
            "test_case_ids": [str(v) for v in (ids[3], ids[0], ids[1], foreign, ids[2], ids[3], uuid.uuid4())],
        })
        too_many = await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={
            "test_case_ids": [str(uuid.uuid4()) for _ in range(501)],
        })
        empty = await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": []})
    assert bulk.status_code == 200, bulk.text
    assert bulk.json() == {"added": 3, "already_in_plan": 1, "not_found": 2, "plan_version": 3}
    assert (too_many.status_code, empty.status_code) == (422, 422)

    versions = await _versions(world, plan_id)
    assert [(v.version, v.change_type, v.item_count) for v in versions] == [
        (1, "created", 0), (2, "items_added", 1), (3, "items_added", 4),
    ]
    # the request's order, after the plan's last item
    assert [(entry["test_case_id"], entry["order_index"]) for entry in versions[2].items] == [
        (str(ids[0]), 0), (str(ids[3]), 1), (str(ids[1]), 2), (str(ids[2]), 3),
    ]
    assert versions[2].item_changes["added"]["count"] == 3
    assert str(foreign) not in str(versions[2].items) and str(foreign) not in bulk.text
    plan = await _plan_row(world, plan_id)
    assert (plan.total_cases, plan.version) == (4, 3)
    assert len(await _audit(world, "test_plan_item", "added")) == 4            # one row per item, single or bulk

    # a bulk add that adds nothing is not a version
    async with _client(world, world.tess) as client:
        nothing = await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": [str(ids[1])]})
    assert nothing.json() == {"added": 0, "already_in_plan": 1, "not_found": 0, "plan_version": 3}
    assert len(await _versions(world, plan_id)) == 3


# ── edits and the stale check ────────────────────────────────────────────────


async def test_an_edit_is_a_version_a_stale_one_is_refused_and_an_unchanged_one_writes_nothing(world):
    plan_id = (await _new_plan(world))["id"]
    async with _client(world, world.tess) as client:
        edited = await client.patch(f"{BASE}/plans/{plan_id}", json={
            "name": "Release 4.2 full regression", "status": "active", "tags": ["payments"],
            "expected_version": 1, "change_summary": "Scope widened after the audit",
        })
        stale = await client.patch(f"{BASE}/plans/{plan_id}", json={"name": "Overwrite", "expected_version": 1})
        same = await client.patch(f"{BASE}/plans/{plan_id}", json={"name": "Release 4.2 full regression"})
        unversioned = await client.patch(f"{BASE}/plans/{plan_id}", json={"objective": "Card payments"})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["version"], edited.json()["status"]) == (2, "active")
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"current_version": 2, "expected_version": 1, "message": vocab.STALE_PLAN}
    # the stored values sent again: 200, and no version
    assert (same.status_code, same.json()["version"]) == (200, 2)
    # an edit that names no version is applied as before (existing clients)
    assert (unversioned.status_code, unversioned.json()["version"]) == (200, 3)

    versions = await _versions(world, plan_id)
    assert [(v.version, v.change_type, v.changed_fields, v.change_summary) for v in versions] == [
        (1, "created", None, None),
        (2, "updated", ["name", "status", "tags"], "Scope widened after the audit"),
        (3, "updated", ["objective"], None),
    ]
    assert (versions[1].name, versions[1].status, versions[1].tags) == (
        "Release 4.2 full regression", "active", ["payments"],
    )
    assert (await _plan_row(world, plan_id)).name == "Release 4.2 full regression"


async def test_an_edit_that_waited_for_another_change_is_checked_against_that_change(world):
    """The route's access guard has loaded the plan on the request's session before the edit locks it."""
    plan_id = uuid.UUID((await _new_plan(world))["id"])
    async with world.factory() as first, world.factory() as second:
        tess = await first.get(User, world.tess.id)
        plan = await lock_plan_for_change(first, plan_id)                 # the first request holds the row
        plan.name = "Renamed by the first request"
        await history.record_plan_version(first, plan, tess, vocab.UPDATED)

        # What require_plan_access leaves, HELD as the route holds it (``plan=Depends(...)``): the session's
        # identity map is weak, so a plan nobody holds is simply read again and the stale object never shows.
        guarded = await second.get(PlanRow, plan_id)
        assert guarded.version == 1
        waiting = asyncio.create_task(update_test_plan(
            second, plan_id, PlanUpdate(objective="Written on v1", expected_version=1),
            await second.get(User, world.tess.id),
        ))
        await asyncio.sleep(0.3)
        assert not waiting.done()                                         # it waits on the plan's row lock
        await first.commit()
        with pytest.raises(HTTPException) as refused:
            await waiting
        assert guarded.version == 2 and guarded.name == "Renamed by the first request"   # re-read under the lock
        await second.rollback()
    assert refused.value.status_code == 409
    assert refused.value.detail == {"current_version": 2, "expected_version": 1, "message": vocab.STALE_PLAN}
    plan = await _plan_row(world, plan_id)
    assert (plan.name, plan.objective, plan.version) == ("Renamed by the first request", None, 2)


# ── history and restore ──────────────────────────────────────────────────────


async def test_history_names_who_changed_what_and_a_restore_is_a_new_version(world):
    refund, login, void = await _cases(world, ["Refund a payment", "Log in", "Void a payment"])
    plan_id = (await _new_plan(world, objective="Payments regression"))["id"]
    async with _client(world, world.tess) as client:
        await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": [str(refund), str(login)]})
        # v2: Refund v1, Log in v1 ── the version the restore goes back to
        await client.patch(f"{BASE}/plans/{plan_id}", json={
            "name": "Renamed plan", "objective": "Something else", "status": "in_progress",
        })                                                                                     # v3
    await _edit_case(world, refund, "Refund a card payment")
    items = {item["test_case_id"]: item for item in await _items(world, plan_id)}
    async with _client(world, world.tess) as client:
        await client.post(f"{BASE}/plans/{plan_id}/items/pin-latest", json={})                 # v4: Refund → v2
        await client.delete(f"{BASE}/plans/{plan_id}/items/{items[str(login)]['id']}")         # v5
        await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(void)})   # v6
        listed = await client.get(f"{BASE}/plans/{plan_id}/history")
        newest_two = await client.get(f"{BASE}/plans/{plan_id}/history", params={"limit": 2})
        out_of_range = [
            (await client.get(f"{BASE}/plans/{plan_id}/history", params={"limit": limit})).status_code
            for limit in (0, vocab.HISTORY_LIMIT + 1)
        ]
        detail = await client.get(f"{BASE}/plans/{plan_id}/history/2")
        unknown = await client.get(f"{BASE}/plans/{plan_id}/history/99")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    # ``limit`` keeps the newest versions; the list is bounded at 100 whatever is asked.
    assert [row["version"] for row in newest_two.json()] == [6, 5]
    assert out_of_range == [422, 422]
    assert [(row["version"], row["change_type"], row["item_count"]) for row in rows] == [
        (6, "items_added", 2), (5, "items_removed", 1), (4, "repinned", 2), (3, "updated", 2),
        (2, "items_added", 2), (1, "created", 0),
    ]
    assert {row["changed_by_name"] for row in rows} == {"TM3 Tester"} and {row["source"] for row in rows} == {"person"}
    assert rows[3]["changed_fields"] == ["name", "objective", "status"]
    assert rows[2]["item_changes"]["repinned"] == {"count": 1, "items": [{
        "test_case_id": str(refund), "test_case_title": "Refund a card payment", "pinned_case_version": None,
        "from_version": 1, "to_version": 2,
    }]}
    assert rows[1]["item_changes"]["removed"]["items"][0]["test_case_title"] == "Log in"
    assert "items" not in rows[0]                                       # the list carries no item lists
    assert detail.status_code == 200, detail.text
    assert [(i["test_case_title"], i["pinned_case_version"], i["case_version"]) for i in detail.json()["items"]] == [
        ("Refund a card payment", 1, 2), ("Log in", 1, 1),
    ]
    assert (unknown.status_code, unknown.json()["detail"]) == (404, vocab.VERSION_NOT_FOUND)

    async with _client(world, world.tess) as client:
        stale = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 2, "expected_version": 5})
        missing = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 99, "expected_version": 6})
        restored = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 2, "expected_version": 6})
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"current_version": 6, "expected_version": 5, "message": vocab.STALE_PLAN}
    assert (missing.status_code, missing.json()["detail"]) == (404, vocab.VERSION_NOT_FOUND)
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert (body["restored"], body["from_version"], body["items_added"], body["items_removed"],
            body["items_skipped"]) == (True, 2, 1, 1, 0)
    # the plan's own fields come back; how far it has got (its status) stays
    assert (body["plan"]["name"], body["plan"]["objective"], body["plan"]["status"], body["plan"]["version"]) == (
        "Release 4.2 regression", "Payments regression", "in_progress", 7,
    )
    assert body["plan"]["total_cases"] == 2
    now = [(i["test_case_title"], i["pinned_case_version"], i["case_version"]) for i in await _items(world, plan_id)]
    assert now == [("Refund a card payment", 1, 2), ("Log in", 1, 1)]   # pinned as v2 had them

    newest = (await _versions(world, plan_id))[-1]
    assert (newest.version, newest.change_type, newest.change_summary) == (7, "restored", "Restored from v2")
    assert newest.changed_fields == ["name", "objective"]
    assert newest.items == (await _versions(world, plan_id))[1].items
    assert set(newest.item_changes) == {"added", "removed", "repinned"}
    # the trail: the plan row, and the items the restore added and removed
    (plan_audit,) = await _audit(world, "test_plan", "restored")
    assert (plan_audit.old_values, plan_audit.new_values) == ({"version": 6}, {"from_version": 2, "version": 7})
    assert [row.details for row in await _audit(world, "test_plan_item", "removed")][-1] == "Plan restored from v2"
    async with world.factory() as session:
        events = list((await session.execute(
            select(ProjectActivityEvent).where(
                ProjectActivityEvent.project_id == world.project.id,
                ProjectActivityEvent.event_type == "test_plan.restored",
            )
        )).scalars().all())
    assert [(e.entity_id, e.context["from_version"], e.context["to_version"]) for e in events] == [
        (str(plan_id), 2, 7),
    ]

    # restoring what the plan already reads writes nothing
    async with _client(world, world.tess) as client:
        again = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 2, "expected_version": 7})
    assert (again.status_code, again.json()["restored"], again.json()["plan"]["version"]) == (200, False, 7)
    assert len(await _versions(world, plan_id)) == 7
    assert len(await _audit(world, "test_plan", "restored")) == 1


async def test_a_restore_skips_a_case_the_project_no_longer_has(world):
    refund, login = await _cases(world, ["Refund a payment", "Log in"])
    plan_id = (await _new_plan(world))["id"]
    async with _client(world, world.tess) as client:
        await client.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": [str(refund), str(login)]})
        items = {item["test_case_id"]: item for item in (await client.get(f"{BASE}/plans/{plan_id}/items")).json()}
        await client.delete(f"{BASE}/plans/{plan_id}/items/{items[str(login)]['id']}")           # v3: Refund only
        await client.delete(f"{BASE}/plans/{plan_id}/items/{items[str(refund)]['id']}")          # v4: empty
    async with world.factory() as session:                    # the case is gone for good (a project reset, say)
        await session.execute(delete(ManagedTestCase).where(ManagedTestCase.id == login))
        await session.commit()

    async with _client(world, world.tess) as client:
        restored = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 2, "expected_version": 4})
        detail = await client.get(f"{BASE}/plans/{plan_id}/history/2")
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert (body["restored"], body["items_added"], body["items_removed"], body["items_skipped"]) == (True, 1, 0, 1)
    assert [i["test_case_title"] for i in await _items(world, plan_id)] == ["Refund a payment"]
    # the old version still lists the case, without a title
    assert [(i["test_case_id"], i["test_case_title"]) for i in detail.json()["items"]] == [
        (str(refund), "Refund a payment"), (str(login), None),
    ]


async def test_a_restore_puts_back_an_owner_who_can_still_own_the_plan_and_keeps_the_current_one_otherwise(world):
    """main's rule for create and edit: a plan is owned only by someone who can be assigned it today."""
    plan_id = (await _new_plan(world, assigned_to_id=str(world.vera.id)))["id"]                    # v1: Vera
    async with _client(world, world.tess) as client:
        moved = await client.patch(
            f"{BASE}/plans/{plan_id}", json={"assigned_to_id": str(world.tess.id), "expected_version": 1},
        )                                                                                          # v2: Tess
        assert moved.status_code == 200, moved.text
        back = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 1, "expected_version": 2})
    assert back.status_code == 200, back.text
    assert (back.json()["restored"], back.json()["owner_kept"]) == (True, False)                   # v3: Vera again
    assert (await _plan_row(world, plan_id)).assigned_to_id == world.vera.id

    async with _client(world, world.tess) as client:
        await client.patch(
            f"{BASE}/plans/{plan_id}",
            json={"assigned_to_id": str(world.tess.id), "name": "Renamed", "expected_version": 3},
        )                                                                                          # v4: Tess, renamed
    async with world.factory() as session:                                                         # Vera leaves
        await session.execute(delete(ProjectMember).where(
            ProjectMember.project_id == world.project.id, ProjectMember.user_id == world.vera.id,
        ))
        await session.commit()
    async with _client(world, world.tess) as client:
        kept = await client.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 3, "expected_version": 4})
    assert kept.status_code == 200, kept.text
    body = kept.json()
    assert (body["restored"], body["owner_kept"], body["plan"]["version"]) == (True, True, 5)
    plan = await _plan_row(world, plan_id)
    assert (plan.name, plan.assigned_to_id) == ("Release 4.2 regression", world.tess.id)           # the rest came back
    assert (await _versions(world, plan_id))[-1].assigned_to_id == world.tess.id


# ── who may do what ──────────────────────────────────────────────────────────


async def test_a_viewer_reads_the_history_and_changes_nothing_and_an_outsider_reads_nothing(world):
    (refund,) = await _cases(world, ["Refund a payment"])
    plan_id = (await _new_plan(world))["id"]
    async with _client(world, world.vera) as viewer:
        read = await viewer.get(f"{BASE}/plans/{plan_id}/history")
        one = await viewer.get(f"{BASE}/plans/{plan_id}/history/1")
        writes = [
            await viewer.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": [str(refund)]}),
            await viewer.post(f"{BASE}/plans/{plan_id}/items/pin-latest", json={}),
            await viewer.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 1, "expected_version": 1}),
        ]
    assert (read.status_code, one.status_code) == (200, 200)
    assert [w.status_code for w in writes] == [403, 403, 403]
    assert all("Tester" in w.json()["detail"] for w in writes)

    async with _client(world, world.outsider) as outsider:
        answers = [
            await outsider.get(f"{BASE}/plans/{plan_id}/history"),
            await outsider.get(f"{BASE}/plans/{plan_id}/history/1"),
            await outsider.post(f"{BASE}/plans/{plan_id}/items/bulk", json={"test_case_ids": [str(refund)]}),
            await outsider.post(f"{BASE}/plans/{plan_id}/items/pin-latest", json={}),
            await outsider.post(f"{BASE}/plans/{plan_id}/restore", json={"version": 1, "expected_version": 1}),
        ]
    assert {a.status_code for a in answers} == {403}
    assert len(await _versions(world, plan_id)) == 1 and (await _plan_row(world, plan_id)).total_cases == 0


# ── plans from before plan history ───────────────────────────────────────────


async def test_a_plan_from_before_history_gets_its_baseline_just_before_its_first_change(world):
    refund, login = await _cases(world, ["Refund a payment", "Log in"])
    plan_id = await _legacy_plan(world, "Plan from the last release", [refund])

    async with _client(world, world.vera) as viewer:
        read = await viewer.get(f"{BASE}/plans/{plan_id}/history")
        plan = await viewer.get(f"{BASE}/plans/{plan_id}")
    assert (read.status_code, read.json()) == (200, [])
    assert plan.json()["version"] == 1
    assert await _versions(world, plan_id) == []                        # a read never writes

    # its unpinned item follows the live case, as before
    await _edit_case(world, refund, "Refund a card payment")
    (item,) = await _items(world, plan_id)
    assert (item["pinned_case_version"], item["case_version"]) == (None, 2)
    async with _client(world, world.tess) as client:
        ran = await client.patch(f"{BASE}/plans/{plan_id}/items/{item['id']}/execute", json={"execution_status": "passed"})
    assert ran.json()["executed_case_version"] == 2
    assert await _versions(world, plan_id) == []                        # an execution is no change to the plan

    async with _client(world, world.tess) as client:
        added = await client.post(f"{BASE}/plans/{plan_id}/items", json={"test_case_id": str(login)})
    assert added.status_code == 201, added.text
    versions = await _versions(world, plan_id)
    assert [(v.version, v.change_type, v.source, v.changed_by_id, v.item_count) for v in versions] == [
        (1, "baseline", "system", None, 1),                             # the plan as it stood
        (2, "items_added", "person", world.tess.id, 2),
    ]
    assert versions[0].change_summary == vocab.BASELINE_SUMMARY
    assert versions[0].items == [
        {"test_case_id": str(refund), "pinned_case_version": None, "order_index": 0, "priority_override": None},
    ]
    assert versions[1].item_changes == {
        "added": {"count": 1, "items": [{"test_case_id": str(login), "pinned_case_version": 1}]},
    }

    # Update to latest pins the old item too
    async with _client(world, world.tess) as client:
        pinned = await client.post(f"{BASE}/plans/{plan_id}/items/pin-latest", json={})
    assert pinned.json() == {"updated": 1, "already_current": 1, "plan_version": 3}
    assert (await _versions(world, plan_id))[-1].item_changes == {
        "repinned": {"count": 1, "items": [{"test_case_id": str(refund), "from_version": None, "to_version": 2}]},
    }


async def test_the_backfill_writes_one_baseline_per_plan_once_on_a_one_plus_one_pool(world):
    (refund,) = await _cases(world, ["Refund a payment"])
    legacy = [await _legacy_plan(world, f"Old plan {n}", [refund] if n else []) for n in range(3)]
    current = uuid.UUID((await _new_plan(world))["id"])                 # has its version 1 already

    # the production worker pool: one connection and one overflow
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        async with factory() as session:
            before = await history.plans_without_history(session)
        assert before["without_history"] >= 3

        # a plan a request is changing right now is left to that request
        async with world.factory() as busy:
            await busy.execute(select(PlanRow).where(PlanRow.id == legacy[0]).with_for_update())
            first = await run_baseline_backfill(factory, batch_size=2)
            await busy.rollback()
        assert first["written"] == before["without_history"] - 1 and first["waiting"] == 1
        assert first["batches"] >= 1 and first["waiting_before"] == before["without_history"]
        assert await _versions(world, legacy[0]) == []

        second = await run_baseline_backfill(factory, batch_size=2)
        third = await run_baseline_backfill(factory, batch_size=2)
    finally:
        await engine.dispose()
    assert (second["written"], second["waiting"]) == (1, 0)
    assert (third["written"], third["batches"], third["waiting"]) == (0, 0, 0)       # safe to run again

    for plan_id, items in zip(legacy, (0, 1, 1)):
        (only,) = await _versions(world, plan_id)
        assert (only.version, only.change_type, only.source, only.changed_by_id, only.item_count) == (
            1, "baseline", "system", None, items,
        )
    assert [(v.version, v.change_type) for v in await _versions(world, current)] == [(1, "created")]
    async with world.factory() as session:
        duplicates = await session.scalar(
            select(func.count()).select_from(
                select(PlanVersionRow.plan_id).group_by(PlanVersionRow.plan_id, PlanVersionRow.version)
                .having(func.count() > 1).subquery()
            )
        )
    assert duplicates == 0
