"""TM-5 X1 to X3 against real PostgreSQL: test plan runs through the real test-management router.

* a run holds the plan's cases, each at the version the plan runs it at, and
  what it holds does not change when the cases or the plan do;
* the plan shows its newest run: starting one resets its items and counters,
  and the runs before keep their results;
* a result is appended, by the new route or the older one, never written over;
  two at once both count; the plan's counters always equal its current run's;
* a step can fail on its own, and a failed step fails the case unless the
  tester says in the notes why it does not;
* a closed run takes no results and no edits, on either route; reopening it is
  a QA lead's and needs a reason; only a run without results can be deleted;
* the flag off is a 404 on every new route, the older route still answers as it
  did, and its results are in the runs when the flag comes on;
* no route answers for another project; every write is audited and in the feed.

Self-owned, project-scoped fixtures in the configured database; the module
skips only when the explicit opt-in DSN is absent.
"""
from __future__ import annotations

import asyncio
import csv
import io
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    Release,
    SettingsAuditLog,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as CaseVersionRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
    TestPlanRunResult as ResultRow,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseCreate, ManagedTestCaseUpdate
from app.models.schemas import TestPlanCreate as PlanCreate, TestPlanItemCreate as PlanItemCreate
from app.routers import test_management as tm_router
from app.services import feature_flags
from app.services import test_plan_run_service as service, test_plan_run_vocab as vocab
from app.services.test_management_service import (
    add_test_plan_item,
    create_managed_test_case,
    create_test_plan,
    update_managed_test_case,
)
from app.services.test_plan_run_import_service import parity_report

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"
STEPS = [
    {"step_number": 1, "action": "Open the basket", "expected_result": "The basket opens"},
    {"step_number": 2, "action": "Pay by card", "expected_result": "The payment is taken"},
    {"step_number": 3, "action": "Read the receipt", "expected_result": "It names the card"},
]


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


@pytest.fixture
def flag(monkeypatch):
    """The ``test_plan_runs`` answer for this test; every other flag keeps its own."""
    answer = SimpleNamespace(on=True, asked=[])
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        if key != vocab.FLAG:
            return await real(key, **kwargs)
        answer.asked.append(kwargs.get("project_id"))
        return answer.on

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    return answer


def _user(token: str, name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(), email=f"tm5-{name}-{token}@example.invalid", username=f"tm5-{name}-{token}",
        full_name=f"TM5 {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True,
    )


@pytest.fixture
async def world(pg_engine, flag):
    token = uuid.uuid4().hex[:12]
    tess = _user(token, "tester", UserRole.TESTER)
    enzo = _user(token, "engineer", UserRole.QA_ENGINEER)
    lena = _user(token, "lead", UserRole.QA_LEAD)
    vera = _user(token, "viewer", UserRole.VIEWER)
    outsider = _user(token, "outsider", UserRole.QA_LEAD)
    people = [tess, enzo, lena, vera, outsider]
    project = Project(id=uuid.uuid4(), name=f"TM5 runs {token}", slug=f"tm5-runs-{token}")
    other = Project(id=uuid.uuid4(), name=f"TM5 runs other {token}", slug=f"tm5-runs-other-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([*people, project, other])
        await session.flush()
        session.add_all([
            ProjectMember(user_id=person.id, project_id=project.id, role=person.role.value)
            for person in (tess, enzo, lena, vera)
        ])
        session.add(ProjectMember(user_id=outsider.id, project_id=other.id, role=UserRole.QA_LEAD.value))
        release = Release(project_id=project.id, name="Release 2.4")
        foreign_release = Release(project_id=other.id, name="Release 9")
        session.add_all([release, foreign_release])
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tess=tess, enzo=enzo, lena=lena, vera=vera, outsider=outsider,
            project=project, other=other, release=release, foreign_release=foreign_release, flag=flag,
        )
    finally:
        ids = [project.id, other.id]
        async with factory() as session:
            await session.execute(delete(AuditRow).where(AuditRow.project_id.in_(ids)))
            await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_id.in_([p.id for p in people])))
            await session.execute(delete(Project).where(Project.id.in_(ids)))
            await session.execute(delete(User).where(User.id.in_([person.id for person in people])))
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


async def _call(world, method, path, *, user=None, expect=200, **kwargs):
    async with _client(world, user or world.tess) as client:
        response = await client.request(method, f"{BASE}{path}", **kwargs)
    assert response.status_code == expect, response.text
    if expect == 204:
        return None
    return response.json() if "json" in response.headers.get("content-type", "") else response


async def _case(world, title, *, steps=None, **fields):
    async with world.factory() as session:
        made = await create_managed_test_case(session, ManagedTestCaseCreate(
            project_id=world.project.id, title=title, steps=STEPS if steps is None else steps, **fields,
        ), world.tess)
        await session.commit()
        return made.id


async def _edit(world, case_id, **fields):
    async with world.factory() as session:
        case = await session.get(ManagedTestCase, case_id)
        await update_managed_test_case(
            session, case_id, ManagedTestCaseUpdate(expected_version=case.version, **fields), world.tess,
        )
        await session.commit()


async def _plan(world, *titles, name="Sprint 42"):
    """A plan with a case per title: ``(plan id, {title: (case id, plan item id)})``."""
    async with world.factory() as session:
        plan = await create_test_plan(session, PlanCreate(project_id=world.project.id, name=name), world.tess)
        await session.commit()
    cases = {}
    for title in titles:
        cases[title] = await _add(world, plan.id, await _case(world, title))
    return plan.id, cases


async def _add(world, plan_id, case_id):
    async with world.factory() as session:
        item = await add_test_plan_item(session, plan_id, PlanItemCreate(test_case_id=case_id), world.tess)
        await session.commit()
        return case_id, item.id


async def _start(world, plan_id, *, user=None, expect=201, **body):
    return await _call(world, "POST", f"/plans/{plan_id}/runs", user=user, expect=expect, json=body)


async def _items(world, run_id, **params):
    answer = await _call(world, "GET", f"/plan-runs/{run_id}/items", user=world.vera, params=params)
    return {item["case_title"]: item for item in answer["items"]}


async def _record(world, run_id, item_id, *, user=None, expect=201, **body):
    return await _call(
        world, "POST", f"/plan-runs/{run_id}/items/{item_id}/results", user=user, expect=expect, json=body,
    )


async def _execute(world, plan_id, item_id, status, *, expect=200, user=None, **body):
    return await _call(
        world, "PATCH", f"/plans/{plan_id}/items/{item_id}/execute", expect=expect, user=user,
        json={"execution_status": status, **body},
    )


async def _runs(world, plan_id):
    return await _call(world, "GET", f"/plans/{plan_id}/runs", user=world.vera)


async def _counters(world, plan_id):
    """What the plan itself shows, with the older readers' columns."""
    async with world.factory() as session:
        plan = await session.get(PlanRow, plan_id)
        items = (
            await session.execute(select(PlanItemRow).where(PlanItemRow.plan_id == plan_id).order_by(PlanItemRow.order_index))
        ).scalars().all()
        return SimpleNamespace(
            total=plan.total_cases, executed=plan.executed_cases, passed=plan.passed_cases,
            failed=plan.failed_cases, blocked=plan.blocked_cases,
            statuses=[item.execution_status or "not_run" for item in items], items=items,
        )


async def _agree(world):
    """No plan of this database shows something its current run does not hold."""
    async with world.factory() as session:
        report = await parity_report(session)
    assert (report["drift"], report["sample"]) == (0, []), report


# ── a run and its cases ──────────────────────────────────────────────────────


async def test_a_run_holds_the_plans_cases_at_the_versions_the_plan_runs(world):
    plan_id, cases = await _plan(world, "Pay by card", "Pay by invoice")
    # The case moves on; the plan item stays pinned to version 1.
    await _edit(world, cases["Pay by card"][0], title="Pay by card or phone", steps=STEPS[:1])

    run = await _start(world, plan_id, release_id=str(world.release.id), build="  2.4.0-rc1  ")
    assert (run["name"], run["number"], run["state"], run["source"], run["current"]) == ("Run 1", 1, "open", "person", True)
    assert (run["release_name"], run["build"], run["created_by_name"]) == ("Release 2.4", "2.4.0-rc1", "TM5 Tester")
    assert run["counts"] == {"total": 2, "not_run": 2, "passed": 0, "failed": 0, "blocked": 0, "skipped": 0}
    assert (run["new_cases"], run["result_count"], run["plan_name"]) == (0, 0, "Sprint 42")

    items = await _items(world, run["id"])
    assert list(items) == ["Pay by card", "Pay by invoice"]
    card = items["Pay by card"]
    assert (card["case_version"], card["current_version"], card["status"], card["result_count"]) == (1, 2, "not_run", 0)
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}/items/{card['id']}", user=world.vera)
    assert detail["recorded"] is True
    assert [step["action"] for step in detail["steps"]] == ["Open the basket", "Pay by card", "Read the receipt"]
    assert detail["next_not_run_id"] == items["Pay by invoice"]["id"]

    # Nothing done to the case or the plan afterwards changes what the run holds.
    await _call(world, "DELETE", f"/plans/{plan_id}/items/{cases['Pay by invoice'][1]}", expect=204)
    items = await _items(world, run["id"])
    assert (items["Pay by invoice"]["plan_item_id"], items["Pay by invoice"]["case_title"]) == (None, "Pay by invoice")


async def test_a_plan_with_nothing_to_run_starts_no_run(world):
    plan_id, _cases = await _plan(world)
    refused = await _start(world, plan_id, expect=422)
    assert refused["detail"] == vocab.PLAN_EMPTY
    assert (await _runs(world, plan_id))["total"] == 0


async def test_a_release_of_another_project_is_refused(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    await _start(world, plan_id, release_id=str(world.foreign_release.id), expect=403)
    await _start(world, plan_id, name="x" * 201, expect=422)


async def test_a_case_from_before_version_history_gets_the_text_the_run_reads(world):
    plan_id, cases = await _plan(world, "Pay by card")
    async with world.factory() as session:
        await session.execute(delete(CaseVersionRow).where(CaseVersionRow.test_case_id == cases["Pay by card"][0]))
        await session.execute(update(PlanItemRow).where(PlanItemRow.plan_id == plan_id).values(pinned_case_version=None))
        await session.commit()
    run = await _start(world, plan_id)
    await _edit(world, cases["Pay by card"][0], steps=STEPS[:1])
    item = (await _items(world, run["id"]))["Pay by card"]
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}")
    assert (detail["recorded"], len(detail["steps"])) == (True, 3)


# ── the plan shows its newest run ────────────────────────────────────────────


async def test_starting_a_run_resets_the_plan_and_keeps_the_earlier_results(world):
    plan_id, _cases = await _plan(world, "Pay by card", "Pay by invoice")
    first = await _start(world, plan_id, name="Smoke")
    items = await _items(world, first["id"])
    await _record(world, first["id"], items["Pay by card"]["id"], status="passed", notes="fine", duration_minutes=4)
    await _record(world, first["id"], items["Pay by invoice"]["id"], status="failed", notes="no total")
    shown = await _counters(world, plan_id)
    assert (shown.total, shown.executed, shown.passed, shown.failed) == (2, 2, 1, 1)
    assert (shown.items[0].execution_notes, shown.items[0].actual_duration_minutes) == ("fine", 4)
    assert shown.items[0].executed_by_id == world.tess.id
    await _agree(world)

    second = await _start(world, plan_id)
    assert (second["name"], second["number"]) == ("Run 2", 2)
    shown = await _counters(world, plan_id)
    assert (shown.executed, shown.statuses) == (0, ["not_run", "not_run"])
    assert (shown.items[0].execution_notes, shown.items[0].executed_at) == (None, None)
    listed = (await _runs(world, plan_id))["items"]
    assert [(run["name"], run["current"], run["counts"]["passed"]) for run in listed] == [("Run 2", True, 0), ("Smoke", False, 1)]
    await _agree(world)

    # A late result in the first run is kept there and does not touch the plan.
    await _record(world, first["id"], items["Pay by invoice"]["id"], status="passed")
    assert (await _counters(world, plan_id)).statuses == ["not_run", "not_run"]
    assert (await _items(world, first["id"]))["Pay by invoice"]["status"] == "passed"
    await _agree(world)


async def test_a_case_put_back_into_the_plan_shows_the_current_runs_result(world):
    plan_id, cases = await _plan(world, "Pay by card", "Pay by invoice")
    run = await _start(world, plan_id)
    items = await _items(world, run["id"])
    await _record(world, run["id"], items["Pay by card"]["id"], status="passed")
    await _call(world, "DELETE", f"/plans/{plan_id}/items/{cases['Pay by card'][1]}", expect=204)
    # With the case out of the plan its result can still be recorded in the run.
    await _record(world, run["id"], items["Pay by card"]["id"], status="failed")
    _case_id, item_id = await _add(world, plan_id, cases["Pay by card"][0])
    shown = await _counters(world, plan_id)
    assert (sorted(shown.statuses), shown.failed) == (["failed", "not_run"], 1)
    assert (await _items(world, run["id"]))["Pay by card"]["plan_item_id"] == str(item_id)
    await _agree(world)


async def test_cases_added_to_the_plan_later_are_offered_to_the_run(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    late = await _case(world, "Pay by voucher")
    await _add(world, plan_id, late)
    assert (await _call(world, "GET", f"/plan-runs/{run['id']}"))["new_cases"] == 1
    assert await _call(world, "POST", f"/plan-runs/{run['id']}/add-new-cases") == {"added": 1}
    assert await _call(world, "POST", f"/plan-runs/{run['id']}/add-new-cases") == {"added": 0}
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}")
    assert (detail["new_cases"], detail["counts"]["total"]) == (0, 2)
    await _agree(world)


# ── results ──────────────────────────────────────────────────────────────────


async def test_every_result_is_kept_whichever_route_recorded_it(world):
    plan_id, cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    await _record(world, run["id"], item["id"], status="failed", notes="no receipt")
    # The older route writes to the same run.
    v1 = await _execute(world, plan_id, cases["Pay by card"][1], "passed", execution_notes="after the fix", user=world.enzo)
    assert (v1["execution_status"], v1["execution_notes"]) == ("passed", "after the fix")
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}")
    assert [(r["number"], r["status"], r["notes"], r["recorded_by_name"]) for r in detail["results"]] == [
        (2, "passed", "after the fix", "TM5 Engineer"), (1, "failed", "no receipt", "TM5 Tester"),
    ]
    assert (detail["status"], detail["result_count"], detail["notes"], detail["executed_by_name"]) == (
        "passed", 2, "after the fix", "TM5 Engineer")
    assert [r["case_version"] for r in detail["results"]] == [1, 1]
    shown = await _counters(world, plan_id)
    assert (shown.passed, shown.failed) == (1, 0)
    await _agree(world)

    async with world.factory() as session:
        audited = (
            await session.execute(
                select(AuditRow).where(AuditRow.project_id == world.project.id, AuditRow.action == "executed")
                .order_by(AuditRow.created_at)
            )
        ).scalars().all()
        linked = set((await session.execute(select(ResultRow.audit_log_id))).scalars().all())
    assert len(audited) == 2 and {row.id for row in audited} <= linked
    assert [row.new_values["execution_status"] for row in audited] == ["failed", "passed"]
    assert audited[1].old_values["execution_status"] == "failed"


async def test_two_results_at_once_are_both_kept(world):
    plan_id, cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    await asyncio.gather(
        _record(world, run["id"], item["id"], status="failed", user=world.tess),
        _record(world, run["id"], item["id"], status="passed", user=world.enzo),
        _execute(world, plan_id, cases["Pay by card"][1], "blocked"),
    )
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}")
    assert [r["number"] for r in detail["results"]] == [3, 2, 1]
    assert {r["status"] for r in detail["results"]} == {"passed", "failed", "blocked"}
    assert detail["status"] == detail["results"][0]["status"] == (await _counters(world, plan_id)).statuses[0]
    await _agree(world)


async def test_a_result_and_a_close_at_once_leave_no_result_in_a_closed_run(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    async with _client(world, world.tess) as client:
        answers = await asyncio.gather(
            client.post(f"{BASE}/plan-runs/{run['id']}/close"),
            client.post(f"{BASE}/plan-runs/{run['id']}/items/{item['id']}/results", json={"status": "passed"}),
        )
    assert answers[0].status_code == 200 and answers[1].status_code in (201, 409)
    async with world.factory() as session:
        closed = await session.get(RunRow, uuid.UUID(run["id"]))
        late = await session.scalar(
            select(func.count()).select_from(ResultRow).join(RunItemRow, RunItemRow.id == ResultRow.run_item_id)
            .where(RunItemRow.run_id == closed.id, ResultRow.recorded_at > closed.closed_at)
        )
    assert late == 0


async def test_a_result_that_waited_for_a_close_is_refused(world):
    # The request reads the run while it is open and then waits for the plan's row; what it read is out of date by then.
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    async with world.factory() as closing, world.factory() as watching:
        await service.close_run(closing, await closing.get(RunRow, uuid.UUID(run["id"])), world.tess)
        late = asyncio.create_task(_record(world, run["id"], item["id"], status="passed", expect=409))
        for _ in range(200):
            blocked = await watching.scalar(text("SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                                                 "WHERE NOT l.granted AND a.datname = current_database()"))
            if blocked:
                break
            await asyncio.sleep(0.02)
        assert blocked and not late.done()
        await closing.commit()
    assert (await late)["detail"] == vocab.RUN_CLOSED.format(name=run["name"])
    assert (await _items(world, run["id"]))["Pay by card"]["status"] == "not_run"


# ── step by step ─────────────────────────────────────────────────────────────


async def test_a_failed_step_fails_the_case_unless_the_notes_say_why_not(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    steps = [
        {"step_number": 3, "status": "failed", "note": "The receipt names no card"},
        {"step_number": 1, "status": "passed"}, {"step_number": 2, "status": "passed"},
    ]
    detail = await _record(world, run["id"], item["id"], steps=steps)
    assert (detail["status"], detail["failed_steps"]) == ("failed", 1)
    assert [(s["step_number"], s["status"], s["note"]) for s in detail["results"][0]["steps"]] == [
        (1, "passed", None), (2, "passed", None), (3, "failed", "The receipt names no card"),
    ]
    refused = await _record(world, run["id"], item["id"], status="passed", steps=steps, expect=422)
    assert refused["detail"] == vocab.FAILED_STEP_NEEDS_NOTE
    detail = await _record(world, run["id"], item["id"], status="passed", steps=steps, notes="Known, see PAY-7")
    assert (detail["status"], detail["result_count"]) == ("passed", 2)

    all_passed = [{"step_number": n, "status": "passed"} for n in (1, 2, 3)]
    assert (await _record(world, run["id"], item["id"], steps=all_passed))["status"] == "passed"


@pytest.mark.parametrize("body, said", [
    ({}, vocab.RESULT_NEEDED),
    ({"steps": [{"step_number": 4, "status": "passed"}]}, vocab.STEP_UNKNOWN.format(number=4, version=1)),
    ({"steps": [{"step_number": 1, "status": "passed"}, {"step_number": 1, "status": "failed"}]},
     vocab.STEP_TWICE.format(number=1)),
])
async def test_a_result_that_makes_no_sense_is_refused(world, body, said):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    assert (await _record(world, run["id"], item["id"], expect=422, **body))["detail"] == said
    assert (await _items(world, run["id"]))["Pay by card"]["result_count"] == 0


# ── closed runs ──────────────────────────────────────────────────────────────


async def test_a_closed_run_takes_nothing_until_a_lead_reopens_it(world):
    plan_id, cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id, name="Smoke")
    item = (await _items(world, run["id"]))["Pay by card"]
    closed = await _call(world, "POST", f"/plan-runs/{run['id']}/close")
    assert (closed["state"], closed["closed_by_name"]) == ("closed", "TM5 Tester")

    said = vocab.RUN_CLOSED.format(name="Smoke")
    assert (await _record(world, run["id"], item["id"], status="passed", expect=409))["detail"] == said
    assert (await _execute(world, plan_id, cases["Pay by card"][1], "passed", expect=409))["detail"] == said
    assert (await _counters(world, plan_id)).statuses == ["not_run"]
    no_edit = vocab.CLOSED_NO_EDIT.format(name="Smoke")
    assert (await _call(world, "PATCH", f"/plan-runs/{run['id']}", expect=409, json={"name": "x"}))["detail"] == no_edit
    assert (await _call(world, "POST", f"/plan-runs/{run['id']}/add-new-cases", expect=409))["detail"] == no_edit
    again = await _call(world, "POST", f"/plan-runs/{run['id']}/close", expect=409)
    assert again["detail"] == vocab.ALREADY_CLOSED.format(name="Smoke")

    reopen = f"/plan-runs/{run['id']}/reopen"
    await _call(world, "POST", reopen, user=world.enzo, expect=403, json={"reason": "One more case"})
    await _call(world, "POST", reopen, user=world.lena, expect=422, json={"reason": "  "})
    opened = await _call(world, "POST", reopen, user=world.lena, json={"reason": "One more case"})
    assert (opened["state"], opened["closed_at"], opened["closed_by_name"]) == ("open", None, None)
    refused = await _call(world, "POST", reopen, user=world.lena, expect=409, json={"reason": "One more case"})
    assert refused["detail"] == vocab.NOT_CLOSED.format(name="Smoke")
    await _record(world, run["id"], item["id"], status="passed")

    async with world.factory() as session:
        audited = (
            await session.execute(
                select(AuditRow.action, AuditRow.reason)
                .where(AuditRow.entity_type == "test_plan_run", AuditRow.entity_id == uuid.UUID(run["id"]))
                .order_by(AuditRow.created_at)
            )
        ).all()
        feed = (
            await session.execute(
                select(ProjectActivityEvent.event_type)
                .where(ProjectActivityEvent.project_id == world.project.id,
                       ProjectActivityEvent.event_type.like("test_plan_run.%"))
                .order_by(ProjectActivityEvent.occurred_at)
            )
        ).scalars().all()
    assert [tuple(row) for row in audited] == [("created", None), ("closed", None), ("reopened", "One more case")]
    assert feed == [
        "test_plan_run.created", "test_plan_run.closed", "test_plan_run.reopened", "test_plan_run.result_recorded",
    ]


async def test_an_open_run_can_be_edited(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id, release_id=str(world.release.id), build="rc1")
    path = f"/plan-runs/{run['id']}"
    changed = await _call(world, "PATCH", path, json={"name": "Final", "release_id": None})
    assert (changed["name"], changed["release_name"], changed["build"]) == ("Final", None, "rc1")
    await _call(world, "PATCH", path, json={"name": "  "}, expect=422)
    await _call(world, "PATCH", path, json={"release_id": str(world.foreign_release.id)}, expect=403)
    async with world.factory() as session:
        row = (await session.execute(select(AuditRow).where(AuditRow.action == "updated", AuditRow.entity_id == uuid.UUID(run["id"])))).scalar_one()
    assert (row.old_values, row.new_values) == (
        {"name": "Run 1", "release": "Release 2.4"}, {"name": "Final", "release": None})


async def test_only_a_run_without_results_can_be_deleted(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    first = await _start(world, plan_id)
    item = (await _items(world, first["id"]))["Pay by card"]
    await _record(world, first["id"], item["id"], status="passed")
    second = await _start(world, plan_id)
    assert (await _counters(world, plan_id)).statuses == ["not_run"]
    refused = await _call(world, "DELETE", f"/plan-runs/{first['id']}", expect=409)
    assert refused["detail"] == vocab.HAS_RESULTS.format(name="Run 1")
    await _call(world, "DELETE", f"/plan-runs/{second['id']}", expect=204)
    # The plan shows the run before it again.
    assert (await _counters(world, plan_id)).statuses == ["passed"]
    await _call(world, "GET", f"/plan-runs/{second['id']}", expect=404)
    await _agree(world)


# ── the feature off, other projects, roles ───────────────────────────────────


async def test_with_the_feature_off_the_older_route_keeps_the_runs_up_to_date(world):
    plan_id, cases = await _plan(world, "Pay by card", "Pay by invoice")
    world.flag.on = False
    answer = await _execute(world, plan_id, cases["Pay by card"][1], "failed", execution_notes="no receipt")
    assert answer["execution_status"] == "failed"
    await _execute(world, plan_id, cases["Pay by card"][1], "passed")
    for method, path, body in (
        ("GET", f"/plans/{plan_id}/runs", None), ("POST", f"/plans/{plan_id}/runs", {}),
    ):
        refused = await _call(world, method, path, expect=404, json=body)
        assert refused["detail"] == vocab.OFF
    async with world.factory() as session:
        run_id = await session.scalar(select(RunRow.id).where(RunRow.plan_id == plan_id))
        feed = await session.scalar(
            select(func.count()).select_from(ProjectActivityEvent)
            .where(ProjectActivityEvent.project_id == world.project.id, ProjectActivityEvent.event_type.like("test_plan_run.%"))
        )
    assert feed == 0
    refused = await _call(world, "GET", f"/plan-runs/{run_id}", expect=404)
    assert refused["detail"] == vocab.OFF

    world.flag.on = True
    runs = await _runs(world, plan_id)
    assert (runs["older_results"], [(r["name"], r["source"], r["counts"]["passed"]) for r in runs["items"]]) == (
        False, [("Run 1", "result", 1)])
    item = (await _items(world, run_id))["Pay by card"]
    detail = await _call(world, "GET", f"/plan-runs/{run_id}/items/{item['id']}")
    assert [r["status"] for r in detail["results"]] == ["passed", "failed"]
    await _agree(world)


async def test_a_result_with_the_feature_off_opens_a_closed_run_again(world):
    plan_id, cases = await _plan(world, "Pay by card", "Pay by invoice")
    run = await _start(world, plan_id)
    await _execute(world, plan_id, cases["Pay by card"][1], "passed")
    await _call(world, "POST", f"/plan-runs/{run['id']}/close")
    world.flag.on = False
    await _execute(world, plan_id, cases["Pay by invoice"][1], "failed")
    shown = await _counters(world, plan_id)
    assert (shown.passed, shown.failed) == (1, 1)
    world.flag.on = True
    detail = await _call(world, "GET", f"/plan-runs/{run['id']}")
    assert (detail["state"], detail["result_count"]) == ("open", 2)
    async with world.factory() as session:
        reason = await session.scalar(select(AuditRow.reason).where(AuditRow.action == "reopened", AuditRow.entity_id == uuid.UUID(run["id"])))
    assert reason == vocab.OPENED_BY_A_RESULT
    await _agree(world)


async def test_no_route_answers_for_another_project(world):
    plan_id, _cases = await _plan(world, "Pay by card")
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    asked = len(world.flag.asked)
    for method, path in (
        ("GET", f"/plans/{plan_id}/runs"), ("POST", f"/plans/{plan_id}/runs"), ("GET", f"/plan-runs/{run['id']}"),
        ("PATCH", f"/plan-runs/{run['id']}"), ("DELETE", f"/plan-runs/{run['id']}"),
        ("POST", f"/plan-runs/{run['id']}/close"), ("POST", f"/plan-runs/{run['id']}/reopen"),
        ("POST", f"/plan-runs/{run['id']}/add-new-cases"), ("GET", f"/plan-runs/{run['id']}/items"),
        ("GET", f"/plan-runs/{run['id']}/items/{item['id']}"),
        ("POST", f"/plan-runs/{run['id']}/items/{item['id']}/results"),
    ):
        body = {"reason": "Because", "status": "passed"} if method in ("POST", "PATCH") else None
        async with _client(world, world.outsider) as client:
            response = await client.request(method, f"{BASE}{path}", json=body)
        assert response.status_code in (403, 404), (method, path, response.text)
    assert len(world.flag.asked) == asked
    # A case of another run is not a case of this one.
    other_plan, _ = await _plan(world, "Pay by voucher", name="Other plan")
    other_run = await _start(world, other_plan)
    refused = await _record(world, other_run["id"], item["id"], status="passed", expect=404)
    assert refused["detail"] == vocab.ITEM_NOT_FOUND


async def test_a_viewer_reads_and_does_not_write(world):
    plan_id, cases = await _plan(world, "Pay by card")
    await _start(world, plan_id, user=world.vera, expect=403)
    run = await _start(world, plan_id)
    item = (await _items(world, run["id"]))["Pay by card"]
    await _record(world, run["id"], item["id"], user=world.vera, status="passed", expect=403)
    await _call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.vera, expect=403)
    await _call(world, "DELETE", f"/plan-runs/{run['id']}", user=world.vera, expect=403)
    assert (await _call(world, "GET", f"/plan-runs/{run['id']}", user=world.vera))["counts"]["total"] == 1


# ── the readers of plan results ──────────────────────────────────────────────


async def test_the_list_filters_and_pages(world):
    plan_id, _cases = await _plan(world, "Pay by card", "Pay 100% later", "Refund")
    run = await _start(world, plan_id)
    items = await _items(world, run["id"])
    await _record(world, run["id"], items["Refund"]["id"], status="failed")
    assert list(await _items(world, run["id"], status="failed")) == ["Refund"]
    assert list(await _items(world, run["id"], search="100%")) == ["Pay 100% later"]
    assert list(await _items(world, run["id"], page=2, size=2)) == ["Refund"]
    refused = await _call(world, "GET", f"/plan-runs/{run['id']}/items", params={"status": "done"}, expect=422)
    assert refused["detail"] == vocab.STATUS_INVALID


async def test_the_timeline_the_history_and_the_export_name_the_run(world):
    plan_id, cases = await _plan(world, "Pay by card", "Refund")
    case_id, item_id = cases["Pay by card"]
    first = await _start(world, plan_id, name="Smoke", build="rc1")
    await _execute(world, plan_id, item_id, "failed", execution_notes="no receipt")
    await _execute(world, plan_id, item_id, "passed")
    second = await _start(world, plan_id, name="Full")
    await _execute(world, plan_id, item_id, "blocked")

    timeline = await _call(world, "GET", f"/cases/{case_id}/timeline", params={"kinds": "plan_execution"})
    assert [entry["title"] for entry in timeline["items"]] == [
        "Executed in plan Sprint 42, Full · BLOCKED (v1)", "Executed in plan Sprint 42, Smoke · PASSED (v1)",
        "Executed in plan Sprint 42, Smoke · FAILED (v1)",
    ]
    assert timeline["items"][0]["link"]["plan_run_id"] == second["id"]
    history = await _call(world, "GET", f"/cases/{case_id}/history")
    assert [(e["plan_run_name"], e["execution_status"]) for e in history[0]["executions"]] == [("Full", "blocked"), ("Smoke", "passed")]

    async with _client(world, world.tess) as client:
        export = await client.get(f"{BASE}/plans/{plan_id}/export/csv")
    rows = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert [(r["Run"], r["Title"], r["Result"], r["Result Number"], r["Build"]) for r in rows] == [
        ("Smoke", "Pay by card", "failed", "1", "rc1"), ("Smoke", "Pay by card", "passed", "2", "rc1"),
        ("Smoke", "Refund", "not_run", "", "rc1"), ("Full", "Pay by card", "blocked", "1", ""),
        ("Full", "Refund", "not_run", "", ""),
    ]

    # With the feature off each reads as it did before runs: the plan's items and the audit trail.
    world.flag.on = False
    timeline = await _call(world, "GET", f"/cases/{case_id}/timeline", params={"kinds": "plan_execution"})
    assert [entry["title"].split(" · ")[0] for entry in timeline["items"]] == ["Executed in plan Sprint 42"] * 3
    history = await _call(world, "GET", f"/cases/{case_id}/history")
    assert [(e["plan_run_name"], e["execution_status"]) for e in history[0]["executions"]] == [(None, "blocked")]
    async with _client(world, world.tess) as client:
        export = await client.get(f"{BASE}/plans/{plan_id}/export/csv")
    header = export.content.decode("utf-8-sig").splitlines()[0]
    assert "Run" not in header.replace("Version Run", "") and first["id"]


async def test_the_results_file_has_what_was_recorded_for_each_step(world):
    plan_id, _cases = await _plan(world, "Pay by card", "Refund")
    run = await _start(world, plan_id)
    items = await _items(world, run["id"])
    await _record(world, run["id"], items["Pay by card"]["id"], steps=[
        {"step_number": 2, "status": "failed", "note": "No card is offered"}, {"step_number": 1, "status": "passed"},
    ])
    await _record(world, run["id"], items["Refund"]["id"], status="passed")
    other_plan, _others = await _plan(world, "Pay by voucher")
    other = await _start(world, other_plan)
    await _record(world, other["id"], (await _items(world, other["id"]))["Pay by voucher"]["id"],
                  steps=[{"step_number": 1, "status": "passed"}])
    async with _client(world, world.tess) as client:
        export = await client.get(f"{BASE}/plans/{plan_id}/export/csv")
    rows = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert [(r["Title"], r["Result"], r["Step Results"]) for r in rows] == [
        ("Pay by card", "failed", "1 passed; 2 failed: No card is offered"), ("Refund", "passed", ""),
    ]


async def test_restoring_the_plan_keeps_what_the_current_run_holds(world):
    plan_id, cases = await _plan(world, "Pay by card", "Refund")
    run = await _start(world, plan_id)
    await _execute(world, plan_id, cases["Refund"][1], "passed")
    async with world.factory() as session:
        version = (await session.get(PlanRow, plan_id)).version
    await _call(world, "DELETE", f"/plans/{plan_id}/items/{cases['Refund'][1]}", expect=204)
    async with world.factory() as session:
        now = (await session.get(PlanRow, plan_id)).version
    await _call(world, "POST", f"/plans/{plan_id}/restore", user=world.lena, json={"version": version, "expected_version": now})
    shown = await _counters(world, plan_id)
    assert (sorted(shown.statuses), shown.passed) == (["not_run", "passed"], 1)
    assert (await _items(world, run["id"]))["Refund"]["plan_item_id"] is not None
    await _agree(world)
