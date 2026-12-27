"""TM-4 A7 against real PostgreSQL: test management reports to outgoing webhooks.

The deliveries are written by the real routes and services in the change's own transaction. The flag answers "on"
for one project, and the hand-over to the queue is recorded instead of sent. What only a database shows: one row per
subscription per change, none for a change that was rolled back, and a change that stands when its webhook fails.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, event, select

from app.core.config import settings
from app.models.postgres import ManagedTestCase, WebhookDelivery, WebhookSubscription
from app.services import feature_flags, webhook_outbox, webhook_service
from app.services import test_baseline_vocab as baseline_vocab
from app.services.test_case_lifecycle_service import LifecycleAction, transition
from tests.integration.plan_run_world import call, case, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

EVENTS = [
    "test_case.approved", "test_case.status_changed", "test_case.imported", "test_plan.completed",
    "test_plan_run.closed", "baseline.created",
]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        real = feature_flags.is_enabled
        made.webhooks_on, made.asked, made.queued = True, [], []

        async def _is_enabled(key, **kwargs):
            if key == "outbound_webhooks":
                made.asked.append(kwargs["project_id"])
                return made.webhooks_on and kwargs["project_id"] == made.project.id
            return True if key == baseline_vocab.FLAG else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
        monkeypatch.setattr(webhook_outbox, "_queue", made.queued.extend)
        made.all, made.approvals = await subscribe(made, EVENTS), await subscribe(made, ["test_case.approved"])
        made.off = await subscribe(made, EVENTS, enabled=False)
        made.foreign = await subscribe(made, EVENTS, project_id=made.other.id)
        yield made


async def subscribe(world, events, *, project_id=None, enabled=True):
    async with world.factory() as session:
        row = WebhookSubscription(
            id=uuid.uuid4(), project_id=project_id or world.project.id, name="receiver",
            target_url="https://hooks.example.test/tm", events=events, enabled=enabled,
        )
        session.add(row)
        await session.commit()
        return row.id


async def deliveries(world, subscription_id=None):
    async with world.factory() as session:
        return (await session.execute(
            select(WebhookDelivery).where(WebhookDelivery.subscription_id == (subscription_id or world.all))
            .order_by(WebhookDelivery.created_at, WebhookDelivery.event_type.desc())
        )).scalars().all()


async def sent(world, event_type, subscription_id=None):
    return [row.event_payload for row in await deliveries(world, subscription_id) if row.event_type == event_type]


async def move(world, case_id, action, *, user=None, expect=200, **body):
    async with world.factory() as session:
        version = await session.scalar(select(ManagedTestCase.version).where(ManagedTestCase.id == case_id))
    return await call(world, "POST", f"/cases/{case_id}/transition", user=user, expect=expect,
                      json={"action": action, "expected_version": version, **body})


async def approve(world, case_id):
    await move(world, case_id, "request_review")
    await move(world, case_id, "claim_review", user=world.lena)
    await move(world, case_id, "approve", user=world.lena)


async def test_every_status_change_is_reported_once_and_an_approval_twice(world):
    case_id = await case(world, "Pay by card")
    assert await deliveries(world) == []  # writing a case is not a status change
    await approve(world, case_id)
    changes = await sent(world, "test_case.status_changed")
    assert [(c["previous_status"], c["status"], c["action"]) for c in changes] == [
        ("draft", "review_requested", "request_review"), ("review_requested", "under_review", "claim_review"),
        ("under_review", "approved", "approve"),
    ]
    [approved] = await sent(world, "test_case.approved")
    moment = approved.pop("approved_at")
    assert approved == changes[-1] == {
        "case_id": str(case_id), "project_id": str(world.project.id), "title": "Pay by card",
        "version": 4, "status": "approved", "previous_status": "under_review", "action": "approve",
        "deep_link": f"{settings.public_base_url}/test-management?case={case_id}", "changed_at": moment,
    }
    assert datetime.now(timezone.utc) - datetime.fromisoformat(moment) < timedelta(minutes=5)
    # The other subscriptions: only what they asked for, nothing while paused, nothing of another project.
    assert [row.event_type for row in await deliveries(world, world.approvals)] == ["test_case.approved"]
    assert await deliveries(world, world.off) == await deliveries(world, world.foreign) == []


async def test_deliveries_are_queued_once_the_change_is_committed(world):
    case_id = await case(world, "Pay by card")
    async with world.factory() as session:
        await transition(session, case_id, LifecycleAction.REQUEST_REVIEW, world.tess)
        assert world.queued == [] and await deliveries(world) == []  # another session cannot see it yet
        await session.commit()
    [row] = await deliveries(world)
    assert (row.status, row.attempt_count, row.run_id) == ("PENDING", 0, None)
    await settled(world, 1)
    assert world.queued == [row.id]


async def settled(world, count):
    for _ in range(100):
        if len(world.queued) >= count:
            return
        await asyncio.sleep(0.02)


async def test_a_change_that_is_rolled_back_is_not_reported(world):
    case_id = await case(world, "Pay by card")
    async with world.factory() as session:
        await transition(session, case_id, LifecycleAction.REQUEST_REVIEW, world.tess)
        await session.rollback()
        await session.commit()
        assert await deliveries(world) == [] and world.queued == []
        # The session is usable afterwards, and reports its next change.
        await transition(session, case_id, LifecycleAction.REQUEST_REVIEW, world.tess)
        await session.commit()
    assert len(await deliveries(world)) == 1
    await settled(world, 1)
    assert len(world.queued) == 1


async def test_a_change_stands_when_its_webhook_cannot_be_saved(world, monkeypatch):
    case_id = await case(world, "Pay by card")

    async def _broken(_db, _project_id):
        await _db.execute(select(WebhookSubscription).where(WebhookSubscription.id == "not an id"))

    monkeypatch.setattr(webhook_outbox, "_targets", _broken)
    assert (await move(world, case_id, "request_review"))["status"] == "review_requested"
    assert await deliveries(world) == []


async def test_nothing_is_read_or_saved_offline_or_with_the_flag_off(world, monkeypatch):
    case_id = await case(world, "Pay by card")
    world.webhooks_on = False
    await move(world, case_id, "request_review")
    assert world.asked == [world.project.id]
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    await move(world, case_id, "claim_review", user=world.lena)
    assert world.asked == [world.project.id]
    assert await deliveries(world) == []


async def test_a_bulk_action_reports_every_case_and_asks_for_the_subscriptions_once(world):
    ids = [await case(world, f"Case {number}") for number in range(5)]
    world.asked.clear()
    reads = []
    engine = world.factory.kw["bind"].sync_engine

    def _count(_conn, _cursor, statement, *_rest):
        if "FROM webhook_subscriptions" in statement:
            reads.append(statement)

    event.listen(engine, "before_cursor_execute", _count)
    try:
        await call(world, "POST", "/cases/bulk", user=world.lena, json={
            "project_id": str(world.project.id), "case_ids": [str(i) for i in ids], "action": "transition",
            "transition": "deprecate", "reason": "Replaced by the new checkout",
        })
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    changes = await sent(world, "test_case.status_changed")
    assert {c["case_id"] for c in changes} == {str(i) for i in ids} and len(changes) == 5
    assert {c["status"] for c in changes} == {"deprecated"}
    assert "Replaced" not in str(changes)  # the reason is a person's words
    assert (len(reads), world.asked) == (1, [world.project.id])


async def test_the_same_occurrence_never_gives_a_second_delivery(world):
    payload = {"case_id": "x"}
    for expected in (2, 0):  # two subscriptions want it
        async with world.factory() as session:
            assert await webhook_outbox.stage_event(
                "test_case.approved", session, project_id=world.project.id, payload=payload, scope="once",
            ) == expected
            await session.commit()
    async with world.factory() as session:
        with pytest.raises(ValueError, match="unknown webhook event"):
            await webhook_outbox.stage_event(
                "test_case.aproved", session, project_id=world.project.id, payload=payload, scope="once",
            )


async def test_a_deleted_subscription_does_not_silence_the_others(world):
    """Its row goes between the read and the write: that event is lost, the next one is not."""
    one, two = await case(world, "Pay by card"), await case(world, "Pay by invoice")
    async with world.factory() as session:
        await webhook_outbox._targets(session, world.project.id)
        async with world.factory() as other:
            await other.execute(delete(WebhookSubscription).where(WebhookSubscription.id == world.approvals))
            await other.commit()
        session.sync_session.info[webhook_outbox._TARGETS_KEY][world.project.id].append(
            (world.approvals, ["test_case.status_changed"]))
        await transition(session, one, LifecycleAction.REQUEST_REVIEW, world.tess)
        await transition(session, two, LifecycleAction.REQUEST_REVIEW, world.tess)
        await session.commit()
    assert [c["case_id"] for c in await sent(world, "test_case.status_changed")] == [str(two)]


async def test_a_session_that_lives_on_reads_the_subscriptions_again_after_its_commit(world):
    """A job keeps one session for many projects and commits in between."""
    one, two = await case(world, "Pay by card"), await case(world, "Pay by invoice")
    async with world.factory() as session:
        await transition(session, one, LifecycleAction.REQUEST_REVIEW, world.tess)
        await session.commit()
        later = await subscribe(world, ["test_case.status_changed"])
        await transition(session, two, LifecycleAction.REQUEST_REVIEW, world.tess)
        await session.commit()
    assert [c["case_id"] for c in await sent(world, "test_case.status_changed", later)] == [str(two)]


async def test_an_import_reports_its_counts_and_a_check_reports_nothing(world):
    file = {"file": ("Q3 list of Ada.csv", b"Title,Steps\nPay by card,Open\nPay by card,Open\nPay by invoice,Open\n")}
    params = {"project_id": str(world.project.id)}
    await call(world, "POST", "/cases/import", params={**params, "dry_run": "true"}, files=file)
    assert await deliveries(world) == []
    await call(world, "POST", "/cases/import", params={**params, "dry_run": "false"}, files=file)
    [row] = await deliveries(world)
    assert row.event_type == "test_case.imported"
    payload = dict(row.event_payload)
    import_id, imported_at = payload.pop("import_id"), payload.pop("imported_at")
    assert uuid.UUID(import_id) and datetime.fromisoformat(imported_at)
    assert payload == {
        "project_id": str(world.project.id), "created": 2, "updated": 0, "duplicate": 1, "invalid": 0,
        "deep_link": f"{settings.public_base_url}/test-management?tab=cases",
    }
    # Nothing new in the file: nothing was imported.
    await call(world, "POST", "/cases/import", params={**params, "dry_run": "false"}, files=file)
    assert len(await deliveries(world)) == 1


async def test_a_plan_is_reported_when_its_status_becomes_completed(world):
    plan_id, _cases = await plan(world, "Pay by card")
    await call(world, "PATCH", f"/plans/{plan_id}", json={"status": "in_progress"})
    assert await deliveries(world) == []
    await call(world, "PATCH", f"/plans/{plan_id}", json={"status": "completed"})
    await call(world, "PATCH", f"/plans/{plan_id}", json={"name": "Sprint 43"})  # still completed: not again
    [completed] = await sent(world, "test_plan.completed")
    assert (completed["plan_id"], completed["name"], completed["status"]) == (str(plan_id), "Sprint 42", "completed")
    await call(world, "PATCH", f"/plans/{plan_id}", json={"status": "active"})
    await call(world, "PATCH", f"/plans/{plan_id}", json={"status": "completed"})
    assert [c["name"] for c in await sent(world, "test_plan.completed")] == ["Sprint 42", "Sprint 43"]


async def test_a_run_is_reported_each_time_it_is_closed(world):
    plan_id, _cases = await plan(world, "Pay by card", "Pay by invoice")
    run = await start(world, plan_id, release_id=str(world.release.id))
    items = {i["case_title"]: i for i in (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]}
    await record(world, run["id"], items["Pay by card"]["id"], status="failed", notes="Ada saw a white page")
    await call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.enzo)
    [closed] = await sent(world, "test_plan_run.closed")
    assert (closed["plan_run_id"], closed["plan_name"], closed["number"]) == (run["id"], "Sprint 42", 1)
    assert closed["release_id"] == str(world.release.id)
    assert {k: closed["counts"][k] for k in ("total", "not_run", "failed", "passed")} == {
        "total": 2, "not_run": 1, "failed": 1, "passed": 0,
    }
    assert closed["deep_link"].endswith(f"/test-management?tab=plans&planRun={run['id']}")
    assert "Ada" not in str(closed)
    await call(world, "POST", f"/plan-runs/{run['id']}/reopen", user=world.lena, json={"reason": "One more case"})
    await record(world, run["id"], items["Pay by invoice"]["id"], status="passed")
    await call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.enzo)
    assert [c["counts"]["not_run"] for c in await sent(world, "test_plan_run.closed")] == [1, 0]


async def test_a_baseline_is_reported_with_its_digest(world):
    await case(world, "Pay by card")
    made = await call(world, "POST", "/baselines", user=world.enzo, expect=201, json={
        "project_id": str(world.project.id), "name": "Release 2.4 cases", "description": "For the auditor",
        "source": {"kind": "filter"},
    })
    [payload] = await sent(world, "baseline.created")
    assert (payload["baseline_id"], payload["item_count"]) == (made["id"], 1)
    assert payload["content_digest"] == made["content_digest"]
    assert payload["deep_link"].endswith(f"/test-management?tab=baselines&baseline={made['id']}")
    assert "auditor" not in str(payload)


async def test_the_relay_finds_what_was_never_queued(world):
    """The request's process died after its commit: the row waits, and the beat task takes it."""
    await move(world, await case(world, "Pay by card"), "request_review")
    [row] = await deliveries(world)
    async with world.factory() as session:
        claimed = {found.id for found in await webhook_service.claim_pending_webhook_dispatches(session, limit=500)}
        await session.rollback()  # the other rows of this shared database stay as they were
    assert row.id in claimed
