"""TM-5 X8 against real PostgreSQL: a run's report, and a release's runs in its gate.

* the report's parts all add up to the run's counts, and read what is recorded;
* the burndown falls with a case's first result and not with a repeat;
* the release gate shows the newest run per plan and environment and changes
  no verdict, until the project's gate policy says the runs block.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.postgres import (
    ReleaseGateDecision,
    ReleaseGatePolicy,
    TestPlanRun as RunRow,
    TestPlanRunResult as ResultRow,
)
from app.services import release_gate_service, release_manual_run_service as manual
from app.services import test_plan_run_report_service as reports, test_plan_run_vocab as vocab
from tests.integration.plan_run_world import add, call, case, items, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        yield made


async def environment(world, name):
    return (await call(world, "POST", "/environments", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": name, "type": "test",
    }))["id"]


async def report(world, run_id, **params):
    return await call(world, "GET", f"/plan-runs/{run_id}/report", user=world.vera, params=params)


async def fill(world, run_id, **results):
    """Record a result per case: ``fill(world, run, Refund="passed")``; ``_`` in a name is a space."""
    held = await items(world, run_id)
    for title, status in results.items():
        await record(world, run_id, held[title.replace("_", " ")]["id"], user=world.enzo, status=status, notes=f"{status}!")


# ── the report ───────────────────────────────────────────────────────────────


async def test_the_report_splits_the_run_by_suite_person_and_environment(world):
    plan_id, _cases = await plan(world)
    for title, suite in (("Pay by card", "Checkout"), ("Pay by invoice", "Checkout"), ("Refund", "Refunds"), ("Log in", None)):
        await add(world, plan_id, await case(world, title, suite_name=suite))
    ids = [await environment(world, name) for name in ("Staging", "Chrome")]
    chrome = await start(world, plan_id, environment_ids=ids)
    staging_id = chrome["started"][0]
    await call(world, "POST", f"/plan-runs/{chrome['id']}/assign", user=world.lena,
               json={"assignee_id": str(world.tess.id), "scope": "suite", "suite_name": "Checkout"})
    held = await items(world, chrome["id"])
    await record(world, chrome["id"], held["Pay by card"]["id"], status="failed", notes="No receipt",
                 steps=[{"step_number": 2, "status": "failed"}])
    await fill(world, chrome["id"], Refund="blocked", Log_in="passed")
    await fill(world, staging_id, Refund="passed")

    read = await report(world, chrome["id"])
    counts = {"total": 4, "not_run": 1, "passed": 1, "failed": 1, "blocked": 1, "skipped": 0}
    assert (read["run"]["id"], read["run"]["counts"]) == (chrome["id"], counts)
    assert [(row["suite_name"], row["counts"]["total"], row["counts"]["not_run"]) for row in read["suites"]] == [
        ("Checkout", 2, 1), ("Refunds", 1, 0), (None, 1, 0),
    ]
    assert read["suites_total"] == 3
    for part in ("not_run", "passed", "failed", "blocked", "skipped", "total"):
        assert sum(row["counts"][part] for row in read["suites"]) == counts[part]
    engineer, tester = read["people"]
    assert (engineer["name"], engineer["recorded"], engineer["blocked"], engineer["passed"], engineer["assigned"]) == ("TM5 Engineer", 2, 1, 1, 0)
    assert (tester["name"], tester["recorded"], tester["failed"], tester["assigned"], tester["to_do"]) == ("TM5 Tester", 1, 1, 2, 1)
    assert read["unassigned_to_do"] == 0
    assert [(row["environment_name"], row["run_id"], row["counts"]["passed"]) for row in read["environments"]] == [
        ("Staging", staging_id, 1), ("Chrome", chrome["id"], 1),
    ]
    assert [(row["case_title"], row["status"], row["failed_steps"], row["notes"]) for row in read["problems"]] == [
        ("Pay by card", "failed", 1, "No receipt"), ("Refund", "blocked", 0, "blocked!"),
    ]
    assert read["problems_total"] == 2
    assert (read["burndown"][0]["remaining"], read["burndown"][-1]["remaining"]) == (4, 1)

    alone = await report(world, (await start(world, plan_id))["id"])
    assert [row["environment_name"] for row in alone["environments"]] == [None]
    assert (alone["people"], alone["problems"], alone["unassigned_to_do"]) == ([], [], 4)
    assert [point["remaining"] for point in alone["burndown"]] == [4, 4]


async def test_the_lists_are_cut_and_say_how_many_there_are(world, monkeypatch):
    monkeypatch.setattr(vocab, "REPORT_CASES", 1)
    monkeypatch.setattr(vocab, "REPORT_SUITES", 1)
    plan_id, _cases = await plan(world, "Log in")
    await add(world, plan_id, await case(world, "Refund", suite_name="Refunds"))
    run = await start(world, plan_id)
    await fill(world, run["id"], Refund="failed", Log_in="blocked")
    read = await report(world, run["id"])
    assert ([row["case_title"] for row in read["problems"]], read["problems_total"]) == (["Refund"], 2)
    assert ([row["suite_name"] for row in read["suites"]], read["suites_total"]) == (["Refunds"], 2)


async def test_the_burndown_falls_with_first_results_only(world):
    plan_id, _cases = await plan(world, "Pay by card", "Refund", "Log in")
    run = await start(world, plan_id)
    await fill(world, run["id"], Pay_by_card="failed", Refund="passed")
    await fill(world, run["id"], Pay_by_card="passed")
    held = await items(world, run["id"])
    async with world.factory() as session:
        row = await session.get(RunRow, uuid.UUID(run["id"]))
        row.created_at = NOW - timedelta(days=5, hours=3)
        for title, number, at in (("Pay by card", 1, timedelta(days=4)), ("Refund", 1, timedelta(days=2)), ("Pay by card", 2, timedelta(hours=1))):
            await session.execute(update(ResultRow).where(
                ResultRow.run_item_id == uuid.UUID(held[title]["id"]), ResultRow.number == number,
            ).values(recorded_at=NOW - at))
        await session.commit()
        read = await reports.run_report(session, row, now=NOW)
    assert [(point["at"].strftime("%d %H"), point["remaining"]) for point in read["burndown"]] == [
        ("02 12", 3), ("03 00", 3), ("04 00", 2), ("05 00", 2), ("06 00", 1), ("07 00", 1), ("07 15", 1),
    ]


# ── the release gate ─────────────────────────────────────────────────────────


async def evidence(world):
    async with world.factory() as session:
        return await manual.manual_run_evidence(session, world.release.id, world.project.id)


async def gate(world, *, record=False):
    async with world.factory() as session:
        answer = await release_gate_service.evaluate_release(session, world.release.id, record=record, created_by_id=world.lena.id)
        await session.commit()
    return answer


async def policy(world, **rules):
    async with world.factory() as session:
        await session.execute(update(ReleaseGatePolicy).where(ReleaseGatePolicy.project_id == world.project.id).values(is_active=False))
        version = len((await session.execute(select(ReleaseGatePolicy.id).where(ReleaseGatePolicy.project_id == world.project.id))).all()) + 1
        row = ReleaseGatePolicy(
            id=uuid.uuid4(), project_id=world.project.id, version=version, name="Gate", rules=rules, is_active=True,
            is_draft=False, created_by=world.lena.id,
        )
        session.add(row)
        await session.commit()
        return str(row.id)


async def test_the_newest_run_per_plan_and_environment_speaks_for_the_release(world):
    plan_id, _cases = await plan(world, "Refund")
    other_id, _cases = await plan(world, "Log in", name="Accounts")
    ids = [await environment(world, name) for name in ("Staging", "Chrome")]
    release = {"release_id": str(world.release.id)}
    first = await start(world, plan_id, environment_ids=ids, **release)
    second = await start(world, plan_id, environment_ids=ids[:1], **release)
    without = await start(world, plan_id, **release)
    accounts = await start(world, other_id, **release)
    await start(world, other_id)                                        # not of the release
    read = await evidence(world)
    assert (read["blocking"], read["truncated"], read["policy_id"]) == (False, False, None)
    assert [(run["plan_name"], run["environment_name"], run["run_id"]) for run in read["runs"]] == [
        ("Accounts", None, accounts["id"]), ("Sprint 42", None, without["id"]),
        ("Sprint 42", "Chrome", first["id"]), ("Sprint 42", "Staging", second["id"]),
    ]
    world.flag.on = False
    assert await evidence(world) is None


async def test_the_runs_change_no_verdict_until_the_policy_says_so(world):
    before = await gate(world)
    plan_id, _cases = await plan(world, "Refund", "Log in")
    run = await start(world, plan_id, release_id=str(world.release.id))
    await fill(world, run["id"], Refund="failed", Log_in="blocked")
    await call(world, "POST", f"/plan-runs/{run['id']}/close")
    advisory = await gate(world)
    assert (advisory["verdict"], advisory["blocking_reasons"]) == (before["verdict"], before["blocking_reasons"])
    assert (advisory["manual_runs"]["blocking"], advisory["manual_runs"]["runs"][0]["counts"]["failed"]) == (False, 1)
    # A policy from before the field, and one that says no, are the same.
    for rules in ({}, {"manual_runs": {"blocking": False}}, {"manual_runs": {"blocking": "yes"}}):
        await policy(world, **rules)
        assert (await gate(world))["verdict"] == before["verdict"]

    policy_id = await policy(world, manual_runs={"blocking": True})
    blocked = await gate(world, record=True)
    said = 'test plan "Sprint 42" (Run 1): 1 failed and 1 blocked'
    assert (blocked["verdict"], blocked["blocking_reasons"]) == ("NO_GO", [*before["blocking_reasons"], said])
    async with world.factory() as session:
        kept = await session.get(ReleaseGateDecision, uuid.UUID(blocked["decision_id"]))
        assert str(kept.policy_id) == policy_id and kept.blocking_reasons[-1] == said
        # beside the evidence of pull request drafts, which every decision keeps
        assert kept.policy_snapshot == {"manual_runs": {"blocking": True}, "pr_drafts": blocked["pr_drafts"]}
    world.flag.on = False
    assert (await gate(world))["verdict"] == before["verdict"]


async def test_a_policy_can_ask_for_plan_runs_and_pull_request_drafts(world):
    plan_id, _cases = await plan(world, "Refund")
    run = await start(world, plan_id, release_id=str(world.release.id))
    await fill(world, run["id"], Refund="failed")
    await call(world, "POST", f"/plan-runs/{run['id']}/close")
    drafts, runs = {"rules": [{"type": "pr_draft_review", "enabled": True}]}, {"manual_runs": {"blocking": True}}
    on_runs, on_drafts = 'test plan "Sprint 42" (Run 1): 1 failed', "PR test evidence is incomplete."
    for rules, reasons, kept_runs in ((drafts, {on_drafts}, False), (runs, {on_runs}, True), ({**drafts, **runs}, {on_drafts, on_runs}, True)):
        policy_id = await policy(world, **rules)
        answer = await gate(world, record=True)
        assert set(answer["blocking_reasons"]) & {on_drafts, on_runs} == reasons
        async with world.factory() as session:
            kept = await session.get(ReleaseGateDecision, uuid.UUID(answer["decision_id"]))
            assert str(kept.policy_id) == policy_id
            assert kept.policy_snapshot["pr_drafts"] == answer["pr_drafts"]
            assert kept.policy_snapshot.get("manual_runs") == ({"blocking": True} if kept_runs else None)


async def test_a_later_round_without_failures_clears_the_reason(world):
    await policy(world, manual_runs={"blocking": True})
    before = await gate(world)                          # a release without a run is judged as before
    plan_id, _cases = await plan(world, "Refund", "Log in")
    run = await start(world, plan_id, release_id=str(world.release.id))
    await fill(world, run["id"], Refund="failed")
    assert (await gate(world))["blocking_reasons"][-1] == 'test plan "Sprint 42" (Run 1) is still open'
    await call(world, "POST", f"/plan-runs/{run['id']}/close")
    assert (await gate(world))["verdict"] == "NO_GO"
    again = await start(world, plan_id, release_id=str(world.release.id), environment_ids=[])
    await fill(world, again["id"], Refund="passed")
    await call(world, "POST", f"/plan-runs/{again['id']}/close")
    unfinished = await gate(world)
    assert (unfinished["verdict"], unfinished["blocking_reasons"][-1]) == ("NOT_EVALUATED", 'test plan "Sprint 42" (Run 2): 1 not run')
    last = await start(world, plan_id, release_id=str(world.release.id))
    await fill(world, last["id"], Refund="passed", Log_in="skipped")
    await call(world, "POST", f"/plan-runs/{last['id']}/close")
    assert (await gate(world))["blocking_reasons"] == before["blocking_reasons"]
