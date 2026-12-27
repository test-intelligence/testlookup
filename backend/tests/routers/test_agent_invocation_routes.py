"""One agent invocation over HTTP: asked for, read by its project, followed live, retried and cancelled."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import workflow
from app.core.config import settings
from app.db import redis_client
from app.models.postgres import (
    AgentConfig,
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    AppSetting,
    FeatureFlag,
    ReviewRequest,
    TestRun as RunRow,
    UserRole,
)
from app.routers import agent_invoke
from app.services import analysis_router
from app.services.ai_config_resolver import get_effective_ai_config
from app.services.pipeline_ai_scope import build_ai_config_snapshot
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

AGENT = "agent.summary.v1"
URL = "/api/v1/agents/invocations"


class _Tickets:
    """The app's Redis with the calls a stream ticket makes: set-if-absent, and read-and-delete."""

    def __init__(self, redis):
        self._redis, self.live = redis, {}

    def __getattr__(self, name):
        return getattr(self._redis, name)

    async def set(self, key, value, ex=None, nx=False):
        if not nx:
            return await self._redis.set(key, value, ex=ex)
        assert ex, "a ticket does not live for ever"
        return None if key in self.live else self.live.update({key: value}) or True

    async def getdel(self, key):
        return self.live.pop(key, None)


@pytest.fixture
async def sessions():
    async with database(AgentInvocation, AgentPipelineRun, AgentStageResult, ReviewRequest, RunRow, AgentConfig,
                        FeatureFlag) as maker:
        yield maker


@pytest.fixture
def on_record(monkeypatch) -> list[str]:
    """The activity events, in order. They are written in a session of their own, which SQLite refuses mid-request."""
    events: list[str] = []

    async def _record(_db, *, event_type, **_details):
        events.append(event_type)

    monkeypatch.setattr(agent_invoke, "record_activity", _record)
    return events


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis, on_record):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture(autouse=True)
def dispatched(monkeypatch):
    """What reached the workers, in order; no model server is asked whether it is up."""
    sent: list[tuple] = []
    for name in ("run_agent_invocation", "resume_agent_pipeline"):
        monkeypatch.setattr(tasks, name, SimpleNamespace(
            apply_async=lambda *, kwargs, queue, name=name: sent.append((name, kwargs))))
    monkeypatch.setattr(analysis_router, "refresh_analysis_mode_from_cache", AsyncMock())
    return sent


@pytest.fixture
async def team(sessions):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    run = RunRow(id=uuid.uuid4(), project_id=ours.id, build_number="7", status="FAILED",
                 created_at=datetime.now(timezone.utc))
    await save(sessions, run)
    return SimpleNamespace(
        ours=ours, run=run, engineer=await make_user(sessions, UserRole.QA_ENGINEER, ours),
        viewer=await make_user(sessions, UserRole.VIEWER, ours), admin=await make_user(sessions, UserRole.ADMIN),
        outsider=await make_user(sessions, UserRole.QA_LEAD, theirs))


async def _invoke(client, team, person=None):
    return await client.post(f"/api/v1/agents/{AGENT}/invoke", headers=auth(person or team.engineer), json={
        "project_id": str(team.ours.id), "input": {"agent_id": AGENT, "payload": {"test_run_id": str(team.run.id)}}})


async def _asked(client, team) -> dict:
    response = await _invoke(client, team)
    assert response.status_code == 202, response.text
    return response.json()


async def _ran(sessions, invocation: dict, status: str = "failed", **values) -> None:
    """The worker started the run under the live configuration, and it ended."""
    async with sessions() as db:
        mode = await workflow._resolve_analysis_mode_snapshot(db)
        ai = dict(build_ai_config_snapshot(await get_effective_ai_config(db=db, fresh=True)))
    await save(sessions, AgentPipelineRun(
        id=uuid.UUID(invocation["pipeline_run_id"]), test_run_id=uuid.UUID(invocation["test_run_id"]), attempt=1,
        max_attempts=5, workflow_type="offline", status=status, review_policy="required", cancel_requested=False,
        spawn_depth=0, execution_metadata={"initial_workflow_plan": {"stages": []}, "analysis_mode_resolution": mode,
                                           "ai_config_snapshot": ai}, **{"error": "boom", **values}))


# -- reading it --------------------------------------------------------------------------------------------------


async def test_the_project_reads_an_invocation_with_its_output_and_nobody_else_learns_it_exists(client, sessions, team):
    asked = await _asked(client, team)
    await _ran(sessions, asked, "completed", error=None)
    await save(sessions, AgentStageResult(
        id=uuid.uuid4(), pipeline_run_id=uuid.UUID(asked["pipeline_run_id"]), stage_name="summary", status="completed",
        attempt=1, result_data={"headline": "3 failed"}))

    for person in (team.viewer, team.admin):
        body = (await client.get(f"{URL}/{asked['id']}", headers=auth(person))).json()
        assert (body["status"], body["output"], body["error"]) == ("completed", {"headline": "3 failed"}, None)
        assert body["review"]["state"] == "pending_review"  # a draft until a person accepted it
    unknown = [await client.get(f"{URL}/{i}", headers=auth(team.viewer)) for i in (uuid.uuid4(), "42")]
    hidden = await client.get(f"{URL}/{asked['id']}", headers=auth(team.outsider))
    assert {(r.status_code, r.text) for r in (*unknown, hidden)} == {(404, hidden.text)}


async def test_an_invocation_no_worker_picked_up_reads_failed_and_can_be_sent_again(client, sessions, team, dispatched):
    asked = await _asked(client, team)
    again = (await _invoke(client, team)).json()
    assert (asked["status"], again["id"]) == ("in_progress", asked["id"])
    refused = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))
    assert refused.status_code == 409 and "not started" in refused.json()["detail"]["message"]

    async with sessions() as db:
        (await db.get(AgentInvocation, uuid.UUID(asked["id"]))).dispatched_at -= timedelta(minutes=11)
        await db.commit()
    lost = (await client.get(f"{URL}/{asked['id']}", headers=auth(team.viewer))).json()
    assert lost["status"] == "failed" and "invocation_not_started" in lost["error"]
    sent_again = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))

    assert (sent_again.status_code, sent_again.json()["status"]) == (202, "in_progress")
    assert dispatched == [("run_agent_invocation", {"invocation_id": asked["id"]})] * 2


async def test_a_run_that_is_over_no_longer_answers_for_a_new_request(client, sessions, team, dispatched):
    first = await _asked(client, team)
    await _ran(sessions, first)
    second = await _asked(client, team)
    assert second["id"] != first["id"] and len(dispatched) == 2


@pytest.mark.parametrize("agent,payload,reason", [
    (AGENT, {"text": "summarise this"}, "Field required"),
    ("agent.report_refinement.v1", {}, "Only a stored subject can be invoked")], ids=["not an input", "an inline input"])
async def test_an_input_that_is_not_a_stored_run_is_refused(client, team, dispatched, agent, payload, reason):
    response = await client.post(f"/api/v1/agents/{agent}/invoke", headers=auth(team.engineer), json={
        "project_id": str(team.ours.id), "input": {"agent_id": agent, "payload": payload}})
    assert response.status_code == 422 and reason in response.text and dispatched == []


# -- retrying and cancelling ---------------------------------------------------------------------------------------


async def test_a_retry_continues_the_same_run_while_its_configuration_still_holds(
    client, sessions, team, dispatched, on_record,
):
    asked = await _asked(client, team)
    await _ran(sessions, asked)
    url = f"{URL}/{asked['id']}/retry"

    assert (await client.post(url, headers=auth(team.viewer))).status_code == 403
    retried = await client.post(url, headers=auth(team.engineer))
    twice = await client.post(url, headers=auth(team.engineer))

    assert (retried.status_code, retried.json()["status"], twice.status_code) == (202, "in_progress", 409)
    assert dispatched[1:] == [("resume_agent_pipeline", {
        "pipeline_run_id": asked["pipeline_run_id"], "build_number": "manual-retry", "expected_attempt": 2})]
    assert on_record == ["agent.invoked", "analysis.retried"]


async def test_a_run_that_finished_with_failed_steps_can_be_retried(client, sessions, team, dispatched):
    """The step from 'completed' to waiting was not allowed: the retry ended in an error 500."""
    asked = await _asked(client, team)
    await _ran(sessions, asked, "completed", error=None)
    async with sessions() as db:
        run = await db.get(AgentPipelineRun, uuid.UUID(asked["pipeline_run_id"]))
        run.execution_metadata = {**run.execution_metadata, "stage_quality": "degraded"}
        await db.commit()
    retried = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))
    assert (retried.status_code, retried.json()["status"]) == (202, "in_progress")
    assert [kwargs.get("expected_attempt") for _, kwargs in dispatched[1:]] == [2]


async def test_a_retry_accepted_while_the_queue_is_down_waits_for_the_sweep(client, sessions, team, monkeypatch):
    """It answered with an error 500 and left the run 'in progress', with nothing that would ever run it."""
    asked = await _asked(client, team)
    await _ran(sessions, asked)
    monkeypatch.setattr(tasks, "resume_agent_pipeline", SimpleNamespace(apply_async=_broker_down))
    retried = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))
    assert (retried.status_code, retried.json()["status"]) == (202, "in_progress")
    async with sessions() as db:
        run = await db.get(AgentPipelineRun, uuid.UUID(asked["pipeline_run_id"]))
        assert (run.status, run.attempt) == ("retry_wait", 1)
        assert run.next_retry_at is not None, "the reaper queues overdue retries again"


async def test_a_lost_invocation_may_be_retried_as_soon_as_the_queue_is_back(client, sessions, team, dispatched, monkeypatch):
    asked = await _asked(client, team)
    async with sessions() as db:
        (await db.get(AgentInvocation, uuid.UUID(asked["id"]))).dispatched_at -= timedelta(minutes=11)
        await db.commit()
    with monkeypatch.context() as broken:
        broken.setattr(tasks, "run_agent_invocation", SimpleNamespace(apply_async=_broker_down))
        refused = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))
    assert refused.status_code == 503 and "queue is unavailable" in refused.json()["detail"]["message"]
    assert (await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))).status_code == 202
    assert [kwargs for _, kwargs in dispatched] == [{"invocation_id": asked["id"]}] * 2


def _broker_down(**_message):
    raise ConnectionError("broker unavailable")


async def _project_config(sessions, team, version=1):
    await save(sessions, AgentConfig(id=uuid.uuid4(), project_id=team.ours.id, agent_id=AGENT, enabled=True, mode="shadow",
                                     config={"timeout_seconds": 50}, config_version=version,
                                     updated_at=datetime.now(timezone.utc)))


@pytest.mark.parametrize("change", ["project", "deployment", "ceiling", "unknown", "unreadable"])
async def test_a_retry_never_continues_under_a_configuration_that_changed(
    client, sessions, team, dispatched, monkeypatch, change,
):
    if change == "ceiling":
        await _project_config(sessions, team)
    asked = await _asked(client, team)
    await _ran(sessions, asked)
    if change == "project":
        await _project_config(sessions, team)
    elif change == "deployment":
        await save(sessions, AppSetting(key="ai_config", value={"ai_confidence_threshold": 97}, is_secret_backed=False))
    elif change == "ceiling":
        monkeypatch.setattr(settings, "AGENT_MAX_TIMEOUT_CEILING", 20)
    else:
        async with sessions() as db:
            (await db.get(AgentInvocation, uuid.UUID(asked["id"]))).resolved_config_snapshot = (
                None if change == "unknown" else {"agent_id": AGENT, "config_version": 0})
            await db.commit()

    response = await client.post(f"{URL}/{asked['id']}/retry", headers=auth(team.engineer))

    detail = response.json()["detail"]
    assert response.status_code == 409 and "configuration changed" in detail["message"]
    assert detail["reason"] == ("config_changed" if change == "deployment" else "agent_config_changed")
    assert detail["links"] == {"rerun": f"/api/v1/agents/{AGENT}/invoke"}
    assert len(dispatched) == 1
    view = (await client.get(f"{URL}/{asked['id']}", headers=auth(team.viewer))).json()
    assert (view["status"], view["error"]) == ("failed", "boom")


async def test_an_invocation_is_cancelled_once_before_it_starts_and_stays_cancelled(
    client, team, dispatched, on_record,
):
    asked = await _asked(client, team)
    url = f"{URL}/{asked['id']}"
    assert (await client.post(f"{url}/cancel", headers=auth(team.viewer))).status_code == 403
    cancelled = await client.post(f"{url}/cancel", headers=auth(team.engineer))
    again = await client.post(f"{url}/cancel", headers=auth(team.engineer))
    retried = await client.post(f"{url}/retry", headers=auth(team.engineer))

    assert (cancelled.status_code, cancelled.json()["status"]) == (202, "failed")
    assert (again.status_code, retried.status_code, retried.json()["detail"]["reason"]) == (409, 409, "cancelled")
    assert "already been cancelled" in again.json()["detail"]["message"] and len(dispatched) == 1
    assert on_record == ["agent.invoked", "analysis.cancelled"]


# -- following it live --------------------------------------------------------------------------------------------------


@pytest.fixture
def tickets(client, monkeypatch, fake_redis):
    from app.services import invocation_stream

    store = _Tickets(fake_redis)
    monkeypatch.setattr(redis_client, "get_redis", lambda: store)
    monkeypatch.setattr(invocation_stream, "get_redis", lambda: store)
    return store


async def test_a_ticket_opens_the_progress_of_one_invocation_once(client, sessions, team, tickets):
    asked = await _asked(client, team)
    await _ran(sessions, asked)
    ticket_url = f"{URL}/{asked['id']}/events/ticket"
    assert (await client.post(ticket_url, headers=auth(team.outsider))).status_code == 404
    issued = (await client.post(ticket_url, headers=auth(team.viewer))).json()
    assert issued["ticket"] not in str(tickets.live) and issued["expires_in"] >= 5

    opened = await client.get(issued["links"]["events"])
    reused = await client.get(issued["links"]["events"])

    assert opened.headers["content-type"].startswith("text/event-stream")
    (event,) = opened.text.strip().split("\n\n")
    assert event.startswith("event: invocation\ndata: ")
    assert json.loads(event.split("data: ")[1])["status"] == "failed"
    assert reused.status_code == 401
    ticket = (await client.post(ticket_url, headers=auth(team.viewer))).json()["ticket"]
    for elsewhere in (uuid.uuid4(), "42"):
        assert (await client.get(f"{URL}/{elsewhere}/events", params={"ticket": ticket})).status_code == 401


async def _follow(invocation_id, **limits) -> list[str]:
    """Every event of a stream whose reader never leaves, on a clock that only the stream's own waits move."""
    now = SimpleNamespace(at=0.0)

    async def _sleep(seconds):
        now.at += seconds

    stream = agent_invoke.invocation_event_stream(
        uuid.UUID(str(invocation_id)), SimpleNamespace(is_disconnected=AsyncMock(return_value=False)),
        viewer_id=uuid.uuid4(), sleep=_sleep, clock=lambda: now.at, **limits)
    return [event async for event in stream]


async def test_a_quiet_stream_stays_alive_then_says_where_to_look(client, team):
    asked = await _asked(client, team)
    events = await _follow(asked["id"], poll_interval=5, heartbeat_every=15, max_seconds=40)

    assert [e.split("\n")[0] for e in events] == ["event: invocation", ": heartbeat", ": heartbeat", "event: timeout"]
    assert json.loads(events[-1].split("data: ")[1]) == {"invocation_id": asked["id"], "poll": f"{URL}/{asked['id']}"}


async def test_a_stream_whose_invocation_was_deleted_ends(client, team):
    (event,) = await _follow(uuid.uuid4())
    assert event.startswith("event: gone")
