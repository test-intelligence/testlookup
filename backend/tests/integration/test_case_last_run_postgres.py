"""An authored case's last run is its newest recorded result, against real PostgreSQL.

A case recorded as failed in a test plan run read "—" under Last run and stayed
under "Authored cases never executed": nothing wrote the two columns those read.
The last run is now read from the results (``services/case_last_run_service.py``):

* the newest result wins, whether a person recorded it in a plan or automation
  ran it: in the list, the case, the answers of its writes, the exports and the
  suite's rows;
* a case with a result is not under "never executed", and is again when that
  result is deleted;
* a skipped result is not a run, a blocked one is;
* a result from before plan runs existed counts, and one that is in the plan and
  in its run counts once;
* another project's results never count;
* recording a result leaves the case as it was: same version, same change time.

The results are recorded through the real routes, in a throwaway project.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select, update

from app.models.postgres import (
    CanonicalTestCase,
    ManagedTestCase,
    TestCase as AutomatedResult,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
    TestPlanRunResult as ResultRow,
    TestRun as AutomatedRun,
    TestSuite,
)
from app.services import case_last_run_service
from app.services.case_last_run_service import last_runs
from app.worker import test_case_export_runner as export_runner
from tests.integration.plan_run_world import add, call, case, edit, execute, items, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HOUR = timedelta(hours=1)


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        yield made


# ── what the routes answer ───────────────────────────────────────────────────


async def listed(world, **params):
    """``{title: (last status, last time)}`` of the Cases list."""
    answer = await call(world, "GET", "/cases", user=world.vera, params={"project_id": str(world.project.id), **params})
    return {item["title"]: (item["last_execution_status"], item["last_executed_at"]) for item in answer["items"]}


async def status_of(world, title):
    """How the case last went, the same in the list, in the merged list and on the case."""
    in_list = (await listed(world))[title]
    assert (await listed(world, include_automation=True))[title] == in_list
    async with world.factory() as session:
        case_id = (await session.execute(select(ManagedTestCase.id).where(
            ManagedTestCase.project_id == world.project.id, ManagedTestCase.title == title))).scalar_one()
    opened = await call(world, "GET", f"/cases/{case_id}", user=world.vera)
    assert (opened["last_execution_status"], opened["last_executed_at"]) == in_list
    assert (in_list[0] is None) == (in_list[1] is None)
    return in_list[0]


async def never_executed(world):
    answer = await call(world, "GET", "/cases/evidence-gaps", user=world.vera,
                        params={"project_id": str(world.project.id), "kind": "never_executed"})
    titles = {item["title"] for item in answer["items"]}
    assert answer["total"] == len(answer["items"]) == len(titles)
    return titles


async def exported(world):
    """``{title: last execution status}``: the same in both workbooks' rows, the JSON and the background export."""
    import openpyxl

    scope = {"project_id": str(world.project.id)}
    v2 = await call(world, "GET", "/cases/export/v2", user=world.vera, params={**scope, "format": "json"})
    rows = {row["title"]: row["last_execution_status"] for row in v2["cases"]}

    v1 = await call(world, "GET", "/cases/export/excel", user=world.vera, params=scope)
    sheet = openpyxl.load_workbook(io.BytesIO(v1.content))["Test Cases"]
    head, *body = sheet.iter_rows(values_only=True)
    column = head.index("Last Execution Status")
    assert {row[0]: row[column] or None for row in body} == rows

    in_background = await export_runner._read(
        world.factory, project_id=world.project.id, requester_id=world.vera.id, kind="cases", filters={})
    assert {row["title"]: row["last_execution_status"] for row in in_background} == rows
    return rows


# ── what ran ─────────────────────────────────────────────────────────────────


async def fingerprint(world, case_id):
    async with world.factory() as session:
        value = (await session.execute(
            select(ManagedTestCase.test_fingerprint).where(ManagedTestCase.id == case_id))).scalar_one()
    assert value  # every authored case is given one from its title
    return value


async def automation(world, identity, status, at, *, project=None):
    """One automated result in a run of its own: ``(run id, result id)``."""
    run_id, result_id = uuid.uuid4(), uuid.uuid4()
    async with world.factory() as session:
        session.add(AutomatedRun(
            id=run_id, project_id=(project or world.project).id, build_number=f"b-{run_id.hex[:8]}", status="FAILED",
            created_at=at, start_time=at))
        await session.flush()
        session.add(AutomatedResult(
            id=result_id, test_run_id=run_id, test_fingerprint=identity, test_name="test_pay", status=status))
        await session.commit()
    return run_id, result_id


async def before_runs(world, item_id, status, at):
    """The plan's own result, as it is where the import of the older results has not run."""
    async with world.factory() as session:
        await session.execute(update(PlanItemRow).where(PlanItemRow.id == item_id).values(
            execution_status=status, executed_at=at))
        await session.commit()


def now():
    return datetime.now(timezone.utc)


# ── the last run ─────────────────────────────────────────────────────────────


async def test_two_of_four_cases_recorded_as_failed_are_no_longer_never_executed(world):
    plan_id, _cases = await plan(world, "Pay by card", "Pay by invoice", "Refund", "Log in")
    assert await never_executed(world) == {"Pay by card", "Pay by invoice", "Refund", "Log in"}
    assert set((await listed(world)).values()) == {(None, None)}
    run = await start(world, plan_id)
    held = await items(world, run["id"])

    for title in ("Pay by card", "Refund"):
        await record(world, run["id"], held[title]["id"], status="failed")

    assert await never_executed(world) == {"Pay by invoice", "Log in"}
    shown = await listed(world)
    assert {title: status for title, (status, _at) in shown.items()} == {
        "Pay by card": "FAILED", "Refund": "FAILED", "Pay by invoice": None, "Log in": None}
    assert abs(datetime.fromisoformat(shown["Refund"][1]) - now()) < HOUR
    assert await exported(world) == {title: status for title, (status, _at) in shown.items()}


async def test_a_manual_case_that_failed_then_passed_then_ran_in_automation(world):
    plan_id, cases = await plan(world, "Pay by card")
    case_id, _item_id = cases["Pay by card"]
    identity = await fingerprint(world, case_id)
    run = await start(world, plan_id)
    held = (await items(world, run["id"]))["Pay by card"]["id"]

    await record(world, run["id"], held, status="failed")
    assert await status_of(world, "Pay by card") == "FAILED"
    await record(world, run["id"], held, status="passed")
    assert await status_of(world, "Pay by card") == "PASSED"

    # An automated result from before the manual one: its links are offered, the last run stays the manual one.
    old_run, old_result = await automation(world, identity, "BROKEN", now() - 24 * HOUR)
    opened = await call(world, "GET", f"/cases/{case_id}", user=world.vera)
    assert (opened["latest_run_id"], opened["latest_test_case_id"]) == (str(old_run), str(old_result))
    assert await status_of(world, "Pay by card") == "PASSED"
    assert await exported(world) == {"Pay by card": "PASSED"}

    # A newer one is the last run.
    new_at = now() + HOUR
    new_run, new_result = await automation(world, identity, "FAILED", new_at)
    opened = await call(world, "GET", f"/cases/{case_id}", user=world.vera)
    assert (opened["latest_run_id"], opened["latest_test_case_id"]) == (str(new_run), str(new_result))
    assert datetime.fromisoformat(opened["last_executed_at"]) == new_at
    assert await status_of(world, "Pay by card") == "FAILED"
    assert await exported(world) == {"Pay by card": "FAILED"}


async def test_a_skipped_result_is_not_a_run_and_a_blocked_one_is(world):
    plan_id, cases = await plan(world, "Skipped", "Blocked", "Failed then skipped", "Skipped by automation")
    run = await start(world, plan_id)
    held = await items(world, run["id"])
    await record(world, run["id"], held["Skipped"]["id"], status="skipped")
    await record(world, run["id"], held["Blocked"]["id"], status="blocked", notes="The gateway is down")
    await record(world, run["id"], held["Failed then skipped"]["id"], status="failed")
    await record(world, run["id"], held["Failed then skipped"]["id"], status="skipped")
    identity = await fingerprint(world, cases["Skipped by automation"][0])
    skipped_run, _result = await automation(world, identity, "SKIPPED", now())

    assert await never_executed(world) == {"Skipped", "Skipped by automation"}
    expected = {"Skipped": None, "Blocked": "BLOCKED", "Failed then skipped": "FAILED", "Skipped by automation": None}
    assert {title: await status_of(world, title) for title in expected} == expected
    assert await exported(world) == expected
    # "Open latest automated result" still opens the skipped one: it is the newest result, though not a run.
    opened = await call(world, "GET", f"/cases/{cases['Skipped by automation'][0]}", user=world.vera)
    assert opened["latest_run_id"] == str(skipped_run)

    # An automated run that did happen, however old, is the last run.
    await automation(world, identity, "PASSED", now() - 48 * HOUR)
    assert await status_of(world, "Skipped by automation") == "PASSED"
    assert await never_executed(world) == {"Skipped"}


async def test_a_result_from_before_plan_runs_counts_and_a_mirrored_one_counts_once(world):
    plan_id, cases = await plan(world, "Before runs", "In both", "Skipped before runs")
    recorded_at = now() - 72 * HOUR
    await before_runs(world, cases["Before runs"][1], "failed", recorded_at)
    await before_runs(world, cases["Skipped before runs"][1], "skipped", recorded_at)
    # Recorded by the plan's own route, whether or not the project shows runs.
    world.flag.on = False
    await execute(world, plan_id, cases["In both"][1], "blocked", execution_notes="No card reader")
    await execute(world, plan_id, cases["In both"][1], "passed")
    world.flag.on = True

    shown = await listed(world)
    assert (shown["Before runs"][0], datetime.fromisoformat(shown["Before runs"][1])) == ("FAILED", recorded_at)
    assert (shown["In both"][0], shown["Skipped before runs"]) == ("PASSED", (None, None))
    assert await never_executed(world) == {"Skipped before runs"}
    async with world.factory() as session:
        ran = await last_runs(session, [case_id for case_id, _item in cases.values()])
        in_run = (await session.execute(
            select(ResultRow.recorded_at).join(RunItemRow, RunItemRow.id == ResultRow.run_item_id)
            .where(RunItemRow.test_case_id == cases["In both"][0]).order_by(ResultRow.number))).scalars().all()
    both = ran[cases["In both"][0]]
    assert (both.executions, both.executed_at) == (2, in_run[-1])
    assert ran[cases["Before runs"][0]].executions == 1


async def test_a_case_that_leaves_its_plan_keeps_its_last_run(world):
    plan_id, cases = await plan(world, "Pay by card")
    case_id, item_id = cases["Pay by card"]
    await execute(world, plan_id, item_id, "failed")

    await call(world, "DELETE", f"/plans/{plan_id}/items/{item_id}", expect=204)

    assert await status_of(world, "Pay by card") == "FAILED"
    assert await never_executed(world) == set()


async def test_a_deleted_automated_run_takes_its_result_along(world):
    """Retention deletes old automated runs: the case then reads as its next newest result says."""
    plan_id, cases = await plan(world, "Pay by card", "Log in")
    case_id, item_id = cases["Pay by card"]
    await execute(world, plan_id, item_id, "passed")
    newer, _result = await automation(world, await fingerprint(world, case_id), "FAILED", now() + HOUR)
    only, _result = await automation(world, await fingerprint(world, cases["Log in"][0]), "FAILED", now())
    assert (await status_of(world, "Pay by card"), await status_of(world, "Log in")) == ("FAILED", "FAILED")

    async with world.factory() as session:
        await session.execute(delete(AutomatedRun).where(AutomatedRun.id.in_([newer, only])))
        await session.commit()

    assert (await status_of(world, "Pay by card"), await status_of(world, "Log in")) == ("PASSED", None)
    assert await never_executed(world) == {"Log in"}


async def test_the_linked_automated_test_is_the_one_that_counts(world):
    """A case promoted from an observed test follows that test, not the fingerprint of its own title."""
    case_id = await case(world, "Pay by card")
    own, linked = await fingerprint(world, case_id), f"linked-{uuid.uuid4().hex[:12]}"
    async with world.factory() as session:
        suite = TestSuite(id=uuid.uuid4(), project_id=world.project.id, name="Checkout")
        session.add(suite)
        await session.flush()
        session.add(CanonicalTestCase(
            id=uuid.uuid4(), project_id=world.project.id, test_suite_id=suite.id, test_fingerprint=linked,
            test_name="test_pay", status="active", source="execution", managed_test_case_id=case_id))
        await session.commit()
    await automation(world, own, "FAILED", now())
    await automation(world, linked, "PASSED", now() - 24 * HOUR)

    assert await status_of(world, "Pay by card") == "PASSED"
    assert await exported(world) == {"Pay by card": "PASSED"}


async def test_another_projects_results_never_count(world):
    case_id = await case(world, "Pay by card")
    await automation(world, await fingerprint(world, case_id), "FAILED", now(), project=world.other)
    # Nothing in the database keeps a run item's case id, or a plan's case, to the plan's project.
    async with world.factory() as session:
        foreign = PlanRow(id=uuid.uuid4(), project_id=world.other.id, name="Theirs")
        session.add(foreign)
        await session.flush()
        session.add(PlanItemRow(id=uuid.uuid4(), plan_id=foreign.id, test_case_id=case_id,
                                execution_status="failed", executed_at=now()))
        run = RunRow(id=uuid.uuid4(), project_id=world.other.id, plan_id=foreign.id, number=1, name="Run 1",
                     state="open", source="person")
        session.add(run)
        await session.flush()
        item = RunItemRow(id=uuid.uuid4(), run_id=run.id, test_case_id=case_id, case_version=1,
                          case_title="Pay by card", status="failed", result_count=1, executed_at=now())
        session.add(item)
        await session.flush()
        session.add(ResultRow(id=uuid.uuid4(), run_item_id=item.id, number=1, status="failed", recorded_at=now(),
                              source="person"))
        await session.commit()

    assert await status_of(world, "Pay by card") is None
    assert await never_executed(world) == {"Pay by card"}
    assert await exported(world) == {"Pay by card": None}


# ── around it ────────────────────────────────────────────────────────────────


async def test_recording_a_result_leaves_the_case_as_it_was(world):
    plan_id, cases = await plan(world, "Pay by card")
    case_id, _item_id = cases["Pay by card"]

    async def stored():
        async with world.factory() as session:
            row = await session.get(ManagedTestCase, case_id)
            return row.version, row.updated_at, row.last_executed_at, row.last_execution_status

    before = await stored()
    run = await start(world, plan_id)
    held = (await items(world, run["id"]))["Pay by card"]["id"]
    await record(world, run["id"], held, status="failed")

    assert await status_of(world, "Pay by card") == "FAILED"
    assert await stored() == before == (1, before[1], None, None)


async def test_the_answer_of_a_change_to_the_case_keeps_its_last_run(world):
    """The page shows the answer of a write in place of the open case."""
    plan_id, cases = await plan(world, "Pay by card")
    case_id, item_id = cases["Pay by card"]
    await execute(world, plan_id, item_id, "failed")

    changed = await call(world, "PATCH", f"/cases/{case_id}", json={"priority": "low", "expected_version": 1})
    await edit(world, case_id, title="Pay by any card")
    restored = await call(world, "POST", f"/cases/{case_id}/restore",
                          json={"version": 1, "expected_version": changed["version"] + 1})

    assert (changed["priority"], changed["last_execution_status"]) == ("low", "FAILED")
    assert (restored["title"], restored["last_execution_status"]) == ("Pay by card", "FAILED")


async def test_a_suites_manual_rows_show_the_last_run(world):
    plan_id, _none = await plan(world)
    for title in ("Pay by card", "Pay by invoice"):
        case_id = await case(world, title, suite_name="Checkout")
        _case_id, item_id = await add(world, plan_id, case_id)
        if title == "Pay by card":
            await execute(world, plan_id, item_id, "failed")
            await execute(world, plan_id, item_id, "passed")

    answer = await call(world, "GET", "/suites/Checkout/cases", user=world.vera,
                        params={"project_id": str(world.project.id)})

    rows = {row["test_name"]: row for row in answer["items"]}
    ran, waiting = rows["Pay by card"], rows["Pay by invoice"]
    assert (ran["status"], ran["execution_count"], ran["lifecycle_status"]) == ("PASSED", 2, "draft")
    assert abs(datetime.fromisoformat(ran["last_execution_at"]) - now()) < HOUR
    assert (waiting["status"], waiting["execution_count"], waiting["last_execution_at"]) == ("draft", 0, None)


async def test_a_long_export_asks_in_batches_and_loses_no_case(world, monkeypatch):
    monkeypatch.setattr(case_last_run_service, "CASES_PER_QUERY", 2)
    plan_id, cases = await plan(world, *(f"Case {letter}" for letter in "ABCDE"))
    for letter in "ABCE":
        await execute(world, plan_id, cases[f"Case {letter}"][1], "failed" if letter == "C" else "passed")

    assert await exported(world) == {
        "Case A": "PASSED", "Case B": "PASSED", "Case C": "FAILED", "Case D": None, "Case E": "PASSED"}


async def test_the_other_gap_lists_say_when_their_cases_last_ran(world):
    plan_id, cases = await plan(world, "Pay by card", "Log in")
    await execute(world, plan_id, cases["Pay by card"][1], "failed")
    async with world.factory() as session:
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.project_id == world.project.id).values(
            author_id=None, assignee_id=None))
        await session.commit()

    answer = await call(world, "GET", "/cases/evidence-gaps", user=world.vera,
                        params={"project_id": str(world.project.id), "kind": "no_owner"})

    shown = {item["title"]: item["last_executed_at"] for item in answer["items"]}
    assert set(shown) == {"Pay by card", "Log in"}
    assert shown["Log in"] is None and abs(datetime.fromisoformat(shown["Pay by card"]) - now()) < HOUR
