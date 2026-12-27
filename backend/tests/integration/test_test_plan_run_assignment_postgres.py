"""TM-5 X5 and X6 against real PostgreSQL: who runs which case, and on which environment.

* a QA lead assigns chosen cases, a suite or the whole run to an active member
  who may record results, or to nobody; the person gets one bell entry per
  assignment, and it opens the run;
* a tester cannot record a result on a case assigned to somebody else, by the
  run's route or the older one; a QA engineer can;
* "my executions" has the cases of open runs that are assigned to the reader;
* a person who is removed from the project no longer has cases to run;
* a plan started on several environments gets one run for each; a deleted
  environment leaves its name on the runs, a renamed one is renamed on them.
"""
from __future__ import annotations

import asyncio
import csv
import io
import uuid

import pytest
from sqlalchemy import delete, select, update

from app.models.postgres import (
    NotificationLog,
    ProjectActivityEvent,
    ProjectMember,
    TestCaseAuditLog as AuditRow,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
    User,
    UserRole,
)
from app.services import test_environment_vocab as environment_vocab
from app.services import test_plan_run_vocab as vocab
from app.services.failed_test_assignment_service import release_work_of_removed_member
from app.services.notification.gate_notifications import app_link
from tests.integration.plan_run_world import (
    BASE,
    add,
    agree,
    call,
    case,
    client,
    counters,
    execute,
    items,
    plan,
    plan_run_world,
    record,
    start,
    user,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        yield made


async def assign(world, run_id, assignee, *, by=None, expect=200, **scope):
    body = {"assignee_id": str(assignee.id) if assignee else None, "scope": "run", **scope}
    return await call(world, "POST", f"/plan-runs/{run_id}/assign", user=by or world.lena, expect=expect, json=body)


async def mine(world, person, **params):
    return await call(world, "GET", "/my-executions", user=person, params=params)


async def environment(world, name, type="test", *, by=None, expect=201, project=None):
    return await call(world, "POST", "/environments", user=by or world.lena, expect=expect, json={
        "project_id": str((project or world.project).id), "name": name, "type": type,
    })


async def bells(world, person):
    async with world.factory() as session:
        return (
            await session.execute(select(NotificationLog).where(NotificationLog.user_id == person.id).order_by(NotificationLog.created_at))
        ).scalars().all()


async def suites_plan(world):
    """A plan with two cases in Checkout, one in Refunds and one without a suite, and a run of it."""
    plan_id, _cases = await plan(world)
    for title, suite in (("Pay by card", "Checkout"), ("Pay by invoice", "Checkout"), ("Refund", "Refunds"), ("Log in", None)):
        await add(world, plan_id, await case(world, title, suite_name=suite))
    run = await start(world, plan_id)
    return plan_id, run


# ── assigning ────────────────────────────────────────────────────────────────


async def test_a_lead_assigns_chosen_cases_a_suite_and_the_rest(world):
    _plan_id, run = await suites_plan(world)
    options = await call(world, "GET", f"/plan-runs/{run['id']}/assign-options", user=world.lena)
    # A viewer cannot record a result, so is not offered.
    assert [person["name"] for person in options["people"]] == ["TM5 Engineer", "TM5 Lead", "TM5 Tester"]
    assert options["suites"] == [
        {"suite_name": "Checkout", "cases": 2, "unassigned": 2}, {"suite_name": "Refunds", "cases": 1, "unassigned": 1},
        {"suite_name": None, "cases": 1, "unassigned": 1},
    ]
    held = await items(world, run["id"])

    assert await assign(world, run["id"], world.tess, scope="suite", suite_name="Checkout") == {
        "assigned": 2, "assignee_id": str(world.tess.id), "assignee_name": "TM5 Tester",
    }
    assert (await assign(world, run["id"], world.enzo, scope="suite", suite_name=None))["assigned"] == 1
    chosen = [held["Pay by card"]["id"], held["Refund"]["id"], held["Refund"]["id"]]
    assert (await assign(world, run["id"], world.enzo, scope="cases", run_item_ids=chosen))["assigned"] == 2
    held = await items(world, run["id"])
    assert {title: item["assigned_to_name"] for title, item in held.items()} == {
        "Pay by card": "TM5 Engineer", "Pay by invoice": "TM5 Tester", "Refund": "TM5 Engineer", "Log in": "TM5 Engineer",
    }
    # Only the case that changes hands counts.
    assert (await assign(world, run["id"], world.enzo))["assigned"] == 1
    assert (await assign(world, run["id"], world.enzo))["assigned"] == 0
    assert await assign(world, run["id"], None, scope="cases", run_item_ids=[held["Refund"]["id"]]) == {
        "assigned": 1, "assignee_id": None, "assignee_name": None,
    }
    assert list(await items(world, run["id"], assigned_to="none")) == ["Refund"]
    assert len(await items(world, run["id"], assigned_to=str(world.enzo.id))) == 3
    async with world.factory() as session:
        gone = (await session.execute(select(RunItemRow).where(RunItemRow.id == uuid.UUID(held["Refund"]["id"])))).scalar_one()
        assert (gone.assigned_to_id, gone.assigned_by_id, gone.assigned_at) == (None, None, None)
        audits = (
            await session.execute(select(AuditRow).where(
                AuditRow.project_id == world.project.id, AuditRow.action == "assigned").order_by(AuditRow.created_at))
        ).scalars().all()
        feed = (
            await session.execute(select(ProjectActivityEvent.summary).where(
                ProjectActivityEvent.project_id == world.project.id,
                ProjectActivityEvent.event_type == "test_plan_run.assigned").order_by(ProjectActivityEvent.occurred_at))
        ).scalars().all()
    assert len(audits) == len(feed) == 5        # the one that changed nothing left no row
    assert (audits[0].entity_type, audits[0].old_values) == ("test_plan_run", {"assigned_to": "nobody (2)"})
    assert audits[0].new_values["suite"] == "Checkout"
    assert audits[2].old_values == {"assigned_to": "TM5 Tester (1), nobody (1)"}
    assert audits[4].details == '1 test case of "Run 1" of plan "Sprint 42" assigned to nobody'
    assert feed[0] == "2 test cases of Run 1 assigned to TM5 Tester"


async def test_an_assignment_is_one_bell_entry_that_opens_the_run(world):
    _plan_id, run = await suites_plan(world)
    await assign(world, run["id"], world.tess)
    await assign(world, run["id"], None)
    await assign(world, run["id"], world.tess)           # told again
    await assign(world, run["id"], world.lena)           # her own doing: no entry
    entries = await bells(world, world.tess)
    assert [entry.title for entry in entries] == ["TM5 Lead assigned you 4 test cases in Run 1"] * 2
    assert entries[0].body == "Sprint 42: Pay by card, Pay by invoice, Refund and 1 more"
    assert (entries[0].channel, entries[0].status, entries[0].is_read) == ("in_app", "sent", False)
    assert app_link(entries[0].delivery_metadata) == f"/test-management?tab=plans&planRun={run['id']}"
    assert await bells(world, world.lena) == []


async def test_only_a_member_who_may_record_results_can_be_assigned(world):
    _plan_id, run = await suites_plan(world)
    for person in (world.vera, world.outsider):
        assert (await assign(world, run["id"], person, expect=422))["detail"] == vocab.NOT_ASSIGNABLE
    async with world.factory() as session:
        await session.execute(update(User).where(User.id == world.enzo.id).values(is_active=False))
        # A lead of the instance who is only a viewer here cannot write here.
        await session.execute(
            update(ProjectMember).where(ProjectMember.user_id == world.lena.id, ProjectMember.project_id == world.project.id)
            .values(role=UserRole.QA_ENGINEER.value)
        )
        await session.commit()
    assert (await assign(world, run["id"], world.enzo, expect=422, by=world.lena))["detail"] == vocab.NOT_ASSIGNABLE


async def test_an_assignment_that_makes_no_sense_is_refused(world):
    plan_id, run = await suites_plan(world)
    other = await start(world, plan_id)
    foreign = next(iter((await items(world, other["id"])).values()))["id"]
    assert (await assign(world, run["id"], world.tess, scope="cases", expect=422))["detail"] == vocab.CHOOSE_CASES
    refused = await assign(world, run["id"], world.tess, scope="cases", run_item_ids=[foreign], expect=409)
    assert refused["detail"] == vocab.CASES_NOT_IN_RUN
    refused = await assign(world, run["id"], world.tess, scope="suite", suite_name="Nothing", expect=409)
    assert refused["detail"] == vocab.SUITE_NOT_IN_RUN
    # Who it is for has to be said, also when it is nobody.
    await call(world, "POST", f"/plan-runs/{run['id']}/assign", user=world.lena, expect=422, json={"scope": "run"})
    for person in (world.tess, world.enzo, world.vera):
        await assign(world, run["id"], world.tess, by=person, expect=403)
        await call(world, "GET", f"/plan-runs/{run['id']}/assign-options", user=person, expect=403)
    await call(world, "POST", f"/plan-runs/{run['id']}/close")
    refused = await assign(world, run["id"], world.tess, expect=409)
    assert refused["detail"] == vocab.CLOSED_NO_ASSIGN.format(name="Run 1")
    refused = await call(world, "GET", f"/plan-runs/{run['id']}/items", params={"assigned_to": "somebody"}, expect=422)
    assert refused["detail"] == vocab.ASSIGNED_FILTER_INVALID


# ── recording on somebody else's case ────────────────────────────────────────


async def test_a_tester_does_not_record_on_a_case_assigned_to_another(world):
    plan_id, cases = await plan(world, "Pay by card", "Refund")
    run = await start(world, plan_id)
    await assign(world, run["id"], world.enzo)
    item = (await items(world, run["id"]))["Pay by card"]
    said = vocab.ASSIGNED_TO_ANOTHER.format(name="TM5 Engineer")
    assert (await record(world, run["id"], item["id"], status="passed", expect=403))["detail"] == said
    refused = await execute(world, plan_id, cases["Pay by card"][1], "passed", expect=403)
    assert refused["detail"] == said
    # Both lists say so beforehand, to a tester only.
    for reader, why in ((world.tess, said), (world.enzo, None), (world.lena, None)):
        opened = await call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}", user=reader)
        listed = await call(world, "GET", f"/plans/{plan_id}/items", user=reader)
        assert opened["record_refusal"] == why and {row["record_refusal"] for row in listed} == {why}
    assert (await counters(world, plan_id)).statuses == ["not_run", "not_run"]
    # The person it is assigned to, and a QA lead, can; an unassigned case is everybody's.
    await record(world, run["id"], item["id"], user=world.enzo, status="failed")
    await record(world, run["id"], item["id"], user=world.lena, status="passed")
    await assign(world, run["id"], None)
    await record(world, run["id"], item["id"], status="blocked")
    # A tester's own case takes a QA engineer's result too.
    await assign(world, run["id"], world.tess)
    await record(world, run["id"], item["id"], user=world.enzo, status="passed")
    await agree(world)


async def test_the_plans_own_list_names_who_has_each_case_in_its_newest_run(world):
    plan_id, first = await suites_plan(world)

    async def listed(user=None):
        rows = await call(world, "GET", f"/plans/{plan_id}/items", user=user or world.vera)
        return {row["test_case_title"]: row["assigned_to_name"] for row in rows}

    nobody = dict.fromkeys(("Pay by card", "Pay by invoice", "Refund", "Log in"))
    assert await listed() == nobody
    await assign(world, first["id"], world.tess, scope="suite", suite_name="Checkout")
    assert await listed() == {**nobody, "Pay by card": "TM5 Tester", "Pay by invoice": "TM5 Tester"}
    # The next run starts with nobody assigned, whoever had the cases before.
    second = await start(world, plan_id)
    assert await listed() == nobody
    await assign(world, second["id"], world.enzo, scope="suite", suite_name="Refunds")
    assert await listed() == {**nobody, "Refund": "TM5 Engineer"}


async def test_with_the_feature_off_an_assignment_holds_no_result_back(world):
    plan_id, cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    await assign(world, run["id"], world.enzo)
    world.flag.on = False
    await execute(world, plan_id, cases["Pay by card"][1], "passed")
    await call(world, "POST", f"/plan-runs/{run['id']}/assign", user=world.lena, expect=404,
               json={"assignee_id": None, "scope": "run"})
    assert (await mine(world, world.enzo)) == {
        "enabled": False, "items": [], "total": 0, "to_do": 0, "page": 1, "size": 25, "pages": 0,
    }


async def test_the_next_case_offered_is_the_readers_own_then_nobodys(world):
    _plan_id, run = await suites_plan(world)
    held = await items(world, run["id"])
    await assign(world, run["id"], world.enzo, scope="cases", run_item_ids=[held["Pay by invoice"]["id"]])
    await assign(world, run["id"], world.tess, scope="cases", run_item_ids=[held["Log in"]["id"]])

    async def following(title, person):
        detail = await call(world, "GET", f"/plan-runs/{run['id']}/items/{held[title]['id']}", user=person)
        return next((name for name, item in held.items() if item["id"] == detail["next_not_run_id"]), None)

    assert await following("Pay by card", world.tess) == "Log in"
    assert await following("Log in", world.tess) == "Pay by card"
    assert await following("Pay by card", world.lena) == "Refund"
    assert await following("Pay by card", world.enzo) == "Pay by invoice"


# ── my executions ────────────────────────────────────────────────────────────


async def test_my_executions_has_the_open_cases_assigned_to_me(world):
    plan_id, run = await suites_plan(world)
    staging = await environment(world, "Staging", "staging")
    second = await start(world, plan_id, environment_ids=[staging["id"]], build="2.4.0", release_id=str(world.release.id))
    held = await items(world, run["id"])
    await assign(world, run["id"], world.tess, scope="suite", suite_name="Checkout")
    await assign(world, second["id"], world.tess, scope="suite", suite_name="Refunds")
    await assign(world, second["id"], world.enzo, scope="suite", suite_name=None)

    answer = await mine(world, world.tess, project_id=str(world.project.id))
    assert (answer["enabled"], answer["total"], answer["to_do"], answer["pages"]) == (True, 3, 3, 1)
    assert [(item["case_title"], item["run_name"]) for item in answer["items"]] == [
        ("Pay by card", "Run 1"), ("Pay by invoice", "Run 1"), ("Refund", "Run 2"),
    ]
    refund = answer["items"][2]
    assert (refund["plan_name"], refund["environment_name"], refund["release_name"], refund["build"]) == (
        "Sprint 42", "Staging", "Release 2.4", "2.4.0",
    )
    assert (refund["assigned_by_name"], refund["project_name"]) == ("TM5 Lead", world.project.name)
    # Over all projects, the same.
    assert (await mine(world, world.tess))["total"] == 3
    await record(world, run["id"], held["Pay by card"]["id"], status="passed")
    answer = await mine(world, world.tess)
    assert (answer["total"], answer["to_do"]) == (2, 2)
    everything = await mine(world, world.tess, to_do="false", size=2, page=2)
    assert (everything["total"], everything["to_do"], everything["pages"], len(everything["items"])) == (3, 2, 2, 1)
    # A closed run has nothing left to run.
    await call(world, "POST", f"/plan-runs/{run['id']}/close")
    assert [item["case_title"] for item in (await mine(world, world.tess))["items"]] == ["Refund"]
    assert (await mine(world, world.lena))["items"] == []
    await call(world, "GET", "/my-executions", user=world.outsider, params={"project_id": str(world.project.id)}, expect=403)
    assert (await mine(world, world.outsider, project_id=str(world.other.id)))["enabled"] is True


async def test_a_removed_member_has_nothing_left_to_run(world):
    plan_id, cases = await plan(world, "Pay by card", "Refund")
    closed = await start(world, plan_id)
    await assign(world, closed["id"], world.tess)
    await call(world, "POST", f"/plan-runs/{closed['id']}/close")
    run = await start(world, plan_id)
    await assign(world, run["id"], world.tess)
    await record(world, run["id"], (await items(world, run["id"]))["Refund"]["id"], status="passed")
    async with world.factory() as session:
        freed = await release_work_of_removed_member(session, world.project.id, world.tess.id)
        await session.execute(delete(ProjectMember).where(ProjectMember.user_id == world.tess.id))
        await session.commit()
    assert freed["run_cases_unassigned"] == 1
    held = await items(world, run["id"])
    assert (held["Pay by card"]["assigned_to_id"], held["Refund"]["assigned_to_name"]) == (None, "TM5 Tester")
    assert (await items(world, closed["id"]))["Pay by card"]["assigned_to_name"] == "TM5 Tester"
    assert (await mine(world, world.tess))["items"] == []


async def test_no_assignment_route_answers_for_another_project(world):
    _plan_id, run = await suites_plan(world)
    await assign(world, run["id"], world.tess, by=world.outsider, expect=403)
    for path in ("assign-options", "report"):
        await call(world, "GET", f"/plan-runs/{run['id']}/{path}", user=world.outsider, expect=403)


# ── environments ─────────────────────────────────────────────────────────────


async def test_a_project_keeps_a_list_of_environments(world):
    staging = await environment(world, "  Staging   EU ", "staging")
    assert (staging["name"], staging["type"], staging["runs"]) == ("Staging EU", "staging", 0)
    chrome = await environment(world, "chrome 126", "browser")
    refused = await environment(world, "STAGING eu", expect=409)
    assert refused["detail"] == environment_vocab.NAME_TAKEN.format(name="Staging EU")
    await environment(world, "Staging EU", project=world.other, by=world.outsider)     # names are per project
    listed = await call(world, "GET", "/environments", user=world.vera, params={"project_id": str(world.project.id)})
    assert [item["name"] for item in listed["items"]] == ["chrome 126", "Staging EU"]

    path = f"/environments/{chrome['id']}"
    refused = await call(world, "PATCH", path, user=world.lena, json={"name": "staging EU"}, expect=409)
    assert refused["detail"] == environment_vocab.NAME_TAKEN.format(name="Staging EU")
    changed = await call(world, "PATCH", path, user=world.lena, json={"name": "Chrome 126"})      # its own name, other capitals
    assert (changed["name"], changed["type"]) == ("Chrome 126", "browser")
    await environment(world, "   ", expect=422)
    await environment(world, "Moon", "moon", expect=422)
    for person in (world.tess, world.enzo, world.vera):
        await environment(world, "Mine", by=person, expect=403)
        await call(world, "PATCH", path, user=person, json={"name": "x"}, expect=403)
        await call(world, "DELETE", path, user=person, expect=403)
    await environment(world, "Theirs", by=world.outsider, expect=403)
    await call(world, "PATCH", path, user=world.outsider, json={"name": "x"}, expect=403)
    await call(world, "GET", "/environments", user=world.outsider, params={"project_id": str(world.project.id)}, expect=403)
    await call(world, "DELETE", path, user=world.lena, expect=204)
    await call(world, "DELETE", path, user=world.lena, expect=404)
    async with world.factory() as session:
        audits = (
            await session.execute(select(AuditRow).where(
                AuditRow.project_id == world.project.id, AuditRow.entity_type == "test_environment").order_by(AuditRow.created_at))
        ).scalars().all()
    assert [row.action for row in audits] == ["created", "created", "updated", "deleted"]
    assert (audits[2].old_values, audits[2].new_values) == ({"name": "chrome 126"}, {"name": "Chrome 126"})
    world.flag.on = False
    refused = await environment(world, "Late", expect=404)
    assert refused["detail"] == vocab.OFF


async def test_two_people_adding_one_name_at_once_get_one_environment(world):
    async with client(world, world.lena) as http:
        body = {"project_id": str(world.project.id), "name": "Staging", "type": "staging"}
        answers = await asyncio.gather(*(http.post(f"{BASE}/environments", json=body) for _ in range(3)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]


async def test_a_plan_on_several_environments_gets_a_run_for_each(world):
    plan_id, _cases = await plan(world, "Pay by card", "Refund")
    names = ("Staging", "Chrome", "Firefox")
    made = {name: await environment(world, name) for name in names}
    ids = [made[name]["id"] for name in names]
    last = await start(world, plan_id, name="Regression", environment_ids=[*ids, ids[0]])       # one of them twice
    listed = (await call(world, "GET", f"/plans/{plan_id}/runs"))["items"]
    assert [(run["number"], run["name"], run["environment_name"], run["current"]) for run in listed] == [
        (3, "Regression", "Firefox", True), (2, "Regression", "Chrome", False), (1, "Regression", "Staging", False),
    ]
    assert last["id"] == listed[0]["id"]
    assert last["started"] == [listed[2]["id"], listed[1]["id"], listed[0]["id"]]
    assert len({run["matrix_id"] for run in listed}) == 1 and listed[0]["matrix_id"]
    assert all(run["counts"]["total"] == 2 for run in listed)
    await agree(world)

    alone = await start(world, plan_id, environment_ids=[ids[0]])
    assert (alone["name"], alone["number"], alone["matrix_id"], alone["environment_name"]) == ("Run 4", 4, None, "Staging")
    without = await start(world, plan_id)
    assert (without["environment_id"], without["environment_name"], without["started"]) == (None, None, [without["id"]])
    foreign = await environment(world, "Theirs", project=world.other, by=world.outsider)
    refused = await start(world, plan_id, environment_ids=[ids[0], foreign["id"]], expect=404)
    assert refused["detail"] == environment_vocab.NOT_IN_PROJECT
    await start(world, plan_id, environment_ids=[str(uuid.uuid4())] * 11, expect=422)
    listed = await call(world, "GET", "/environments", params={"project_id": str(world.project.id)})
    assert {item["name"]: item["runs"] for item in listed["items"]} == {"Chrome": 1, "Firefox": 1, "Staging": 2}


async def test_an_environment_renamed_or_deleted_leaves_the_runs_readable(world):
    plan_id, _cases = await plan(world, "Pay by card")
    staging = await environment(world, "Staging")
    chrome = await environment(world, "Chrome")
    run = await start(world, plan_id, environment_ids=[staging["id"]])
    path = f"/plan-runs/{run['id']}"
    changed = await call(world, "PATCH", f"/environments/{staging['id']}", user=world.lena, json={"name": "Staging EU"})
    assert changed["runs"] == 1
    assert (await call(world, "GET", path))["environment_name"] == "Staging EU"
    assert (await call(world, "PATCH", path, json={"environment_id": chrome["id"]}))["environment_name"] == "Chrome"
    assert (await call(world, "PATCH", path, json={"environment_id": None}))["environment_name"] is None
    await call(world, "PATCH", path, json={"environment_id": staging["id"]})
    await call(world, "DELETE", f"/environments/{staging['id']}", user=world.lena, expect=204)
    read = await call(world, "GET", path)
    assert (read["environment_id"], read["environment_name"]) == (None, "Staging EU")
    # Editing something else does not take the kept name off the run.
    assert (await call(world, "PATCH", path, json={"build": "rc2"}))["environment_name"] == "Staging EU"
    async with world.factory() as session:
        audits = (
            await session.execute(select(AuditRow).where(
                AuditRow.entity_id == uuid.UUID(run["id"]), AuditRow.action == "updated").order_by(AuditRow.created_at))
        ).scalars().all()
    assert audits[0].new_values == {"environment": "Chrome"} and audits[0].old_values == {"environment": "Staging EU"}


async def test_the_results_file_of_one_run_names_the_environment_and_the_person(world):
    plan_id, _cases = await plan(world, "Pay by card", "Refund")
    staging = await environment(world, "Staging")
    first = await start(world, plan_id)
    run = await start(world, plan_id, environment_ids=[staging["id"]])
    held = await items(world, run["id"])
    await assign(world, run["id"], world.tess, scope="cases", run_item_ids=[held["Refund"]["id"]])
    await record(world, run["id"], held["Pay by card"]["id"], status="passed")

    async def rows(**params):
        async with client(world, world.vera) as http:
            answer = await http.get(f"{BASE}/plans/{plan_id}/export/csv", params=params)
        assert answer.status_code == 200, answer.text
        files.append(answer.headers["content-disposition"].split("-", 3)[-1])
        return list(csv.DictReader(io.StringIO(answer.content.decode("utf-8-sig"))))

    files: list[str] = []
    one = await rows(run_id=run["id"])
    assert [(row["Title"], row["Run"], row["Environment"], row["Assigned To"], row["Result"]) for row in one] == [
        ("Pay by card", "Run 2", "Staging", "", "passed"), ("Refund", "Run 2", "Staging", "TM5 Tester", "not_run"),
    ]
    assert list(one[0])[-1] == "Step Results"
    assert {row["Run"] for row in await rows()} == {"Run 1", "Run 2"}
    # The runs of one plan on several environments are saved side by side: each file says which run it holds.
    assert [name.endswith('-run-2.csv"') for name in files] == [True, False]
    other_plan, _ = await plan(world, name="Another")
    await call(world, "GET", f"/plans/{other_plan}/export/csv", params={"run_id": first["id"]}, expect=404)
    world.flag.on = False
    await call(world, "GET", f"/plans/{plan_id}/export/csv", params={"run_id": run["id"]}, expect=404)


async def test_a_person_who_is_deleted_leaves_the_run_unassigned(world):
    plan_id, _cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    ada = user(uuid.uuid4().hex[:8], "ada", UserRole.TESTER)
    async with world.factory() as session:
        session.add(ada)
        await session.flush()
        session.add(ProjectMember(user_id=ada.id, project_id=world.project.id, role=UserRole.TESTER.value))
        await session.commit()
    await assign(world, run["id"], ada)
    async with world.factory() as session:
        await session.execute(delete(User).where(User.id == ada.id))
        await session.commit()
    assert (await items(world, run["id"]))["Pay by card"]["assigned_to_id"] is None
    async with world.factory() as session:
        assert (await session.execute(select(RunRow.state).where(RunRow.id == uuid.UUID(run["id"])))).scalar_one() == "open"
