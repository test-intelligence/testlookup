"""The agent action ledger: what may be proposed, found and queued, and how a lost delivery or a lost claim ends.

Proposals, the delivery queue and the relay run on real rows. The executor's edges use the harness of
tests/test_agent_action_executor.py, which holds its main path.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models.postgres import AgentActionDispatchOutbox, AgentActionLedger
from app.services import agent_action_ledger_service as service
from app.services.agent_action_adapters.adapter_base import ActionOutcome
from app.services.agent_action_types import ACTION_TYPES
from tests.integration_world_fakes import add_project, add_run, open_world
from tests.test_agent_action_executor import Harness, _act_config, _audits, _quarantine_payload, _row

LONG_AGO, FAR_AHEAD = (datetime(year, 1, 1, tzinfo=timezone.utc) for year in (2020, 2100))


@pytest.fixture
async def world(monkeypatch):
    """Two projects, and a broker that takes every action except those in ``refused``."""
    refused, published = set(), []

    class Task:
        @staticmethod
        def apply_async(*, args, queue, task_id):
            if args[1] in refused:
                raise ConnectionError("no broker")
            published.append(args)

    monkeypatch.setattr("app.worker.tasks.execute_agent_action", Task)
    async with open_world() as maker:
        monkeypatch.setattr(service, "AsyncSessionLocal", maker)
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")

        async def propose(key="k1", *, project_id=ours, **changed):
            given = {"action_type": "quarantine.apply", "target_type": "test", "target_id": "fp",
                     "request_payload": {"title": "Quarantine"}, **changed}
            async with maker() as db:
                row, created = await service.create_action_proposal(
                    db, project_id=project_id, idempotency_key=key, **given)
                await db.commit()
                return row.id, created

        async def rows(model):
            async with maker() as db:
                return (await db.execute(select(model).order_by(model.idempotency_key))).scalars().all()

        async def change(model, **values):
            async with maker() as db:
                await db.execute(update(model).values(**values))
                await db.commit()

        yield SimpleNamespace(maker=maker, ours=ours, theirs=theirs, propose=propose, rows=rows, change=change,
                              refused=refused, published=published)


# ── Proposals ────────────────────────────────────────────────────────────


async def test_an_action_that_needs_no_approval_is_queued_at_once_and_only_once(world):
    action_id, created = await world.propose(approval_required=False)
    assert created and await world.propose(approval_required=False) == (action_id, False)

    (action,) = await world.rows(AgentActionLedger)
    (queued,) = await world.rows(AgentActionDispatchOutbox)
    assert action.status == "approved"
    assert (queued.action_id, queued.project_id, queued.status) == (action_id, world.ours, "pending")


async def test_an_action_that_needs_approval_is_queued_when_it_is_approved(world):
    action_id, _ = await world.propose()
    async with world.maker() as db:
        action = await service.get_action(db, project_id=world.ours, action_id=action_id)
        with pytest.raises(ValueError, match="action_dispatch_requires_approval"):
            await service.enqueue_action_dispatch(db, action=action)
        await service.transition_action(db, project_id=world.ours, action_id=action_id, to_status="approved")
        first = (await db.execute(select(AgentActionDispatchOutbox))).scalar_one()
        assert await service.enqueue_action_dispatch(db, action=action) is first


@pytest.mark.parametrize("changed, reason", [
    ({"action_type": ""}, "action_identity_invalid"),
    ({"action_type": "x" * 61}, "action_identity_invalid"),
    ({"target_type": ""}, "action_identity_invalid"),
    ({"target_type": "x" * 61}, "action_identity_invalid"),
    ({"key": ""}, "action_idempotency_invalid"),
    ({"key": "k" * 129}, "action_idempotency_invalid"),
])
async def test_a_proposal_that_could_not_be_told_from_another_is_refused(world, changed, reason):
    with pytest.raises(ValueError, match=reason):
        await world.propose(**changed)
    assert await world.rows(AgentActionLedger) == []


async def test_the_longest_names_that_fit_are_accepted(world):
    assert (await world.propose("k" * 128, action_type="x" * 60, target_type="y" * 60))[1]


async def test_an_action_is_read_changed_and_executed_only_inside_its_own_project(world):
    action_id, _ = await world.propose()
    async with world.maker() as db:
        assert (await service.get_action(db, project_id=world.ours, action_id=action_id)).id == action_id
        assert await service.get_action(db, project_id=world.theirs, action_id=action_id) is None
        with pytest.raises(ValueError, match="action_not_found"):
            await service.transition_action(db, project_id=world.theirs, action_id=action_id, to_status="approved")
        with pytest.raises(ValueError, match="action_status_invalid"):
            await service.transition_action(db, project_id=world.ours, action_id=action_id, to_status="done")
    assert await service.execute_agent_action(project_id=world.theirs, action_id=action_id) == {
        "status": "not_found", "action_id": str(action_id)}
    assert [action.status for action in await world.rows(AgentActionLedger)] == ["pending_review"]


async def test_an_undone_action_keeps_what_was_undone(world):
    action_id, _ = await world.propose()
    await world.change(AgentActionLedger, status="executed")
    async with world.maker() as db:
        await service.transition_action(db, project_id=world.ours, action_id=action_id, to_status="rolled_back",
                                        rollback_payload={"quarantine_request_id": "q1"})
        await db.commit()
    (action,) = await world.rows(AgentActionLedger)
    assert (action.status, action.rollback_payload) == ("rolled_back", {"quarantine_request_id": "q1"})


async def test_a_report_action_without_an_identity_is_left_out_and_costs_no_other(world):
    run_id = await add_run(world.maker, world.ours, {})
    proposed = ["text", {"action_id": "a1"}, {"idempotency_key": "k1"},
                {"action_id": "a2", "idempotency_key": "k2", "title": "Hold the release"}]
    async with world.maker() as db:
        assert await service.persist_report_action_proposals(
            db, project_id=world.ours, test_run_id=run_id, pipeline_run_id=None, proposed_actions=proposed) == 1
        await db.commit()
    (action,) = await world.rows(AgentActionLedger)
    assert (action.target_id, action.request_payload["title"], action.status) == ("a2", "Hold the release", "pending_review")


# ── Delivery ─────────────────────────────────────────────────────────────


async def test_an_action_the_broker_did_not_take_is_kept_for_later(world):
    taken, _ = await world.propose("a", approval_required=False)
    refused, _ = await world.propose("b", approval_required=False)
    world.refused.add(str(refused))

    assert await service.relay_action_dispatch_outbox() == {"claimed": 2, "sent": 1, "failed": 1}

    sent, waiting = await world.rows(AgentActionDispatchOutbox)
    assert (sent.status, sent.last_error) == ("sent", None)
    assert (waiting.status, waiting.last_error, waiting.lease_expires_at) == ("pending", "broker_ConnectionError", None)
    assert waiting.next_attempt_at is not None, "it would be tried again at once, for ever"

    world.refused.clear()
    await world.change(AgentActionDispatchOutbox, next_attempt_at=FAR_AHEAD)
    assert (await service.relay_action_dispatch_outbox())["claimed"] == 0
    await world.change(AgentActionDispatchOutbox, next_attempt_at=LONG_AGO)
    assert await service.relay_action_dispatch_outbox() == {"claimed": 1, "sent": 1, "failed": 0}
    assert world.published == [[str(world.ours), str(taken)], [str(world.ours), str(refused)]]


@pytest.mark.parametrize("status", ["pending", "sent", "failed"])
async def test_a_delivery_that_is_no_longer_this_relays_is_left_alone(world, status):
    await world.propose(approval_required=False)
    await world.change(AgentActionDispatchOutbox, status=status)
    (queued,) = await world.rows(AgentActionDispatchOutbox)
    async with world.maker() as db:
        for outbox_id in (queued.id, uuid.uuid4()):
            assert not await service.mark_action_dispatch_sent(db, outbox_id=outbox_id)
            assert not await service.mark_action_dispatch_failed(db, outbox_id=outbox_id, error_code="late")
        await db.commit()
    (after,) = await world.rows(AgentActionDispatchOutbox)
    assert (after.status, after.last_error, after.sent_at) == (status, None, None)


# ── The executor's edges ─────────────────────────────────────────────────


@pytest.fixture
def harness(monkeypatch):
    return Harness(monkeypatch)


@pytest.mark.parametrize("failing", [False, True])
async def test_a_claim_settled_while_the_effect_ran_is_not_overwritten(harness, failing):
    """The reaper gave the action up as "outcome unknown"; the late executor must not call it done, or failed otherwise."""
    action = _row()
    world = harness.world(action, commits_effect=not failing, raises=RuntimeError("late") if failing else None)
    effect = world.adapter.execute

    async def overtaken(db, **given):
        action.status, action.error_code = "failed", "outcome_unknown"
        return await effect(db, **given)

    world.adapter.execute = overtaken

    assert await harness.run(world) == {"status": "claim_lost", "action_id": str(action.id)}
    assert (action.status, action.error_code, action.result_payload) == ("failed", "outcome_unknown", None)
    assert _audits(world) == [] and harness.events == []


async def test_a_payload_grown_past_the_limit_is_refused_as_changed(harness):
    action = _row()
    action.request_payload = {**action.request_payload, "title": "x" * 130_000}
    world = harness.world(action)
    assert (await harness.run(world))["reason"] == "payload_tampered"
    assert world.adapter.calls == []


@pytest.mark.parametrize("own_mode, by_pipeline, reason", [
    ("act", True, None), ("suggest", True, "act_mode_required"), ("suggest", False, None)],
    ids=["may act", "may only suggest", "proposed by a person"])
async def test_another_agent_allowed_an_effect_answers_to_its_own_mode_too(harness, monkeypatch, own_mode, by_pipeline, reason):
    """No type names a second proposer today; the check is there for the day one does."""
    monkeypatch.setitem(ACTION_TYPES, "quarantine.apply", replace(
        ACTION_TYPES["quarantine.apply"], proposers=frozenset({"investigator", "flaky_sentinel"})))

    async def config_of(db, project_id, agent_id):
        return _act_config(mode={"flaky_sentinel": own_mode}[agent_id])

    monkeypatch.setattr(service, "resolve_for_project", config_of)
    action = _row(payload=_quarantine_payload(proposing_agent_id="flaky_sentinel"), pipeline=by_pipeline)
    outcome = await harness.run(harness.world(action))
    assert (outcome["status"], outcome.get("reason")) == ("failed" if reason else "executed", reason)


@pytest.fixture
def promotion(harness):
    """Runs an approved "promote a defect" action whose service answers with ``approval_status``."""
    async def run(approval_status):
        payload = _quarantine_payload(failure_cluster_id="fc1", cluster_id="c1")
        for name in ("test_fingerprint", "test_name", "suite_name"):
            del payload[name]
        harness.config = _act_config(ticked=("defect.promote",))
        world = harness.world(_row(action_type="defect.promote", payload=payload))

        async def promoted(db, **given):
            return ActionOutcome(result_payload={"defect_id": "d1", "approval_status": approval_status})

        world.adapter.execute = promoted
        return (await harness.run(world))["status"]

    return run


@pytest.mark.parametrize("approval_status, told", [("executed", ["d1"]), ("approved", ["d1"]), ("pending_review", [])])
async def test_subscribers_hear_of_a_defect_that_was_promoted(harness, promotion, approval_status, told):
    assert await promotion(approval_status) == "executed"
    assert harness.webhooks == told


async def test_an_action_stays_executed_when_nobody_can_be_told(promotion, monkeypatch):
    async def unreachable(*_args, **_named):
        raise ConnectionError("unreachable")

    monkeypatch.setattr("app.services.defect_promoted_webhook.emit_defect_promoted", unreachable)
    monkeypatch.setattr("app.services.pipeline_event_log.emit_event", unreachable)
    assert await promotion("executed") == "executed"
