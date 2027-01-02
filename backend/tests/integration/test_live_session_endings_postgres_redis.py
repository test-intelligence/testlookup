"""Session and API-key streams must agree with their durable results and final frames.

Use real PostgreSQL, Redis, route handlers and the same drain/finalization path the outbox invokes.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.deps import get_api_key_context, get_current_active_user
from app.db.postgres import get_db
from app.models import postgres as pg
from app.routers import execution_metrics, live, runs, stream
from app.services import stream_service
from tests.integration.test_ws_events_persist_postgres_redis import infra as infra, pipeline as pipeline

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def api(infra, pipeline, monkeypatch):
    app = FastAPI()
    source_stream = f"live-session-test:{infra.project}"
    monkeypatch.setattr("app.streams.LIVE_EVENTS_STREAM", source_stream)
    for router in (stream.router, runs.router, execution_metrics.router, live.router):
        app.include_router(router)

    async def connection():
        async with infra.sessions() as db:
            yield db
            await db.commit()

    async with infra.sessions() as db:
        user = await db.get(pg.User, infra.user)
    app.dependency_overrides[get_db] = connection
    app.dependency_overrides[get_current_active_user] = lambda: user
    app.dependency_overrides[get_api_key_context] = lambda: (user, None)
    monkeypatch.setattr(stream, "record_activity", AsyncMock())
    monkeypatch.setattr("app.streams.live_fanout.get_redis", lambda: infra.client)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1/") as client:
            yield client
    finally:
        await infra.client.delete(source_stream)


async def _open(api, infra, **values):
    result = await api.post("stream/sessions", json={
        "client_name": "integration", "project_id": str(infra.project), **values,
    })
    assert result.status_code == 201, result.text
    return result.json()


def _test(name, status="PASSED", **kw):
    return {"event_type": "test_result", "test_name": name, "status": status, **kw}


async def _send(api, opened, *events, expected=202):
    result = await api.post("stream/events/batch", json={
        "session_id": opened["session_id"], "run_id": opened["run_id"], "events": events,
    }, headers={"X-Session-Token": opened["session_token"]})
    assert result.status_code == expected, result.text


async def _finish(api, opened, ending):
    if ending == "event":
        await _send(api, opened, {"event_type": "run_complete"})
    else:
        response = await api.delete(f"stream/sessions/{opened['session_id']}")
        assert response.status_code == 204, response.text


async def _persist(infra, pipeline, opened):
    from app.worker.tasks import _drain_live_evidence_before_finalize

    session_id = opened["session_id"]
    run_id = uuid.UUID(session_id)
    async with infra.sessions() as db:
        session = await db.get(pg.LiveSession, run_id)
        assert session.status == "completed"
        assert await db.scalar(select(pg.RunDownstreamOutbox.id).where(
            pg.RunDownstreamOutbox.run_id == run_id,
            pg.RunDownstreamOutbox.operation == "persist_live_session",
        ))
    await _drain_live_evidence_before_finalize(
        run_id=session_id, project_id=str(infra.project), build_number="sdk", suite_name=session.suite_name,
    )
    await pipeline.finalize_run(session_id, str(infra.project), "sdk", run_ai=False)
    return run_id


async def test_redacted_failure_is_projected_and_readable(infra, api, pipeline):
    token = "ghp_" + "a1" * 18
    opened = await _open(api, infra)
    await _send(api, opened, _test("checkout", "FAILED", error_message=token + " is refused"))
    await _finish(api, opened, "close")
    run_id = await _persist(infra, pipeline, opened)
    async with infra.sessions() as db:
        run = await db.get(pg.TestRun, run_id)
        case = await db.scalar(select(pg.TestCase).where(pg.TestCase.test_run_id == run_id))
        assert run.failed_tests == 1 and case.status == "FAILED"
        assert token not in json.dumps(run.event_archive) and token not in case.error_message
        assert "[REDACTED]" in case.error_message
        assert (await api.get(f"runs/{run_id}/tests/{case.id}")).status_code == 200


async def test_run_complete_closes_a_session_and_refuses_late_results(infra, api, pipeline):
    opened = await _open(api, infra)
    await _send(api, opened, _test("a"), _test("b", "FAILED"), {"event_type": "run_complete"})
    # Retry the original batch after losing its response.
    await _send(api, opened, _test("a"), _test("b", "FAILED"), {"event_type": "run_complete"})
    await _send(api, opened, _test("too late"), expected=409)
    run_id = await _persist(infra, pipeline, opened)
    response = await api.get(f"runs/{run_id}/tests")
    assert response.status_code == 200, response.text
    rows = response.json()["items"]
    assert {row["test_name"] for row in rows} == {"a", "b"}
    for row in rows:
        assert (await api.get(f"runs/{run_id}/tests/{row['id']}")).status_code == 200


@pytest.mark.parametrize("ending", ["event", "close"])
async def test_terminal_total_drops_unreported_tests(infra, api, pipeline, ending):
    opened = await _open(api, infra, total_tests=10)
    await _send(api, opened, _test("a"), _test("b"), _test("c"))
    await _finish(api, opened, ending)
    run_id = uuid.UUID(opened["session_id"])
    async with infra.sessions() as db:
        session = await db.get(pg.LiveSession, run_id)
        assert session.total_tests == 3
        assert session.events_received == (4 if ending == "event" else 3)
        run = await db.get(pg.TestRun, run_id)
        assert (run.total_tests, run.passed_tests, run.status) == (3, 3, "PASSED")
    await _persist(infra, pipeline, opened)
    async with infra.sessions() as db:
        run = await db.get(pg.TestRun, run_id)
        stored_cases = await db.scalars(select(pg.TestCase.id).where(pg.TestCase.test_run_id == run_id))
        assert run.total_tests == len(stored_cases.all()) == 3


@pytest.mark.parametrize("ending", ["event", "close"])
@pytest.mark.parametrize("first,last", [("FAILED", "PASSED"), ("PASSED", "FAILED")])
async def test_terminal_counts_match_the_last_result_per_test(infra, api, pipeline, ending, first, last):
    from app.streams.live_run_state import RedisLiveRunState

    opened = await _open(api, infra, total_tests=10)
    await _send(api, opened, _test("twice", first))
    await _send(api, opened, _test("twice", last), _test("once"))
    await _finish(api, opened, ending)
    state = await RedisLiveRunState.get(opened["session_id"])
    failed = int(last == "FAILED")
    assert (state["total"], state["passed"], state["failed"]) == (2, 2 - failed, failed)
    run_id = await _persist(infra, pipeline, opened)
    async with infra.sessions() as db:
        run = await db.get(pg.TestRun, run_id)
        assert (run.total_tests, run.passed_tests, run.failed_tests, run.status) == (2, 2 - failed, failed, last)
        rows = await db.execute(select(pg.TestCase.test_name, pg.TestCase.status).where(pg.TestCase.test_run_id == run_id))
        assert dict(rows.all()) == {"once": "PASSED", "twice": last}


async def test_active_session_shows_test_start_through_heartbeat(infra, api):
    opened = await _open(api, infra)
    await _send(api, opened, {"event_type": "test_start", "test_name": "running now", "class_name": "C"})
    for _ in range(2):
        result = await api.get("stream/active", params={"project_id": str(infra.project)})
        assert result.status_code == 200, result.text
        assert result.json()["sessions"][0]["current_test"] == "running now"
        await _send(api, opened, {"event_type": "live_heartbeat"})
    await _finish(api, opened, "close")


async def test_api_key_run_is_listed_before_completion(infra, api):
    response = await api.post("stream/ingest", headers={"X-API-Key": infra.raw_key},
                              json={"run_id": "checkout", "meta": {"total_tests": 50}, "events": [_test("first")]})
    assert response.status_code == 202, response.text
    result = await api.get("runs", params={"project_id": str(infra.project)})
    assert result.status_code == 200, result.text
    [run] = result.json()["items"]
    assert run["status"] == "IN_PROGRESS" and run["id"] == response.json()["session_id"]
    await _progress(api, infra, response.json(), (1, 0, 0, 0, 0), plan=50)
    await _finish(api, response.json(), "close")


async def test_archive_refuses_new_sessions_and_open_tokens_until_restored(infra, api):
    opened = await _open(api, infra)
    headers = {"X-API-Key": infra.raw_key}
    key_batch = {"run_id": "keyed", "events": [_test("keyed")]}
    ws = {"type": "test_result", "test_name": "before", "status": "PASSED"}
    # Warm the key/session cache before archival.
    assert (await api.post("http://test/ws/events/warm", headers=headers, json=ws)).is_success
    for active in (False, True):
        async with infra.sessions() as db:
            (await db.get(pg.Project, infra.project)).is_active = active
            await db.commit()
        await _send(api, opened, _test("token"), expected=202 if active else 409)
        create = await api.post("stream/sessions", json={"client_name": "sdk", "project_id": str(infra.project)})
        assert create.status_code == (201 if active else 409), create.text
        keyed = await api.post("stream/ingest", headers=headers, json=key_batch)
        ws_event = await api.post("http://test/ws/events/warm", headers=headers, json={**ws, "test_name": "after"})
        for result in (keyed, ws_event):
            if active:
                assert result.is_success, result.text
            else:
                assert result.status_code in {401, 409}, result.text


async def test_batch_and_live_share_suite_timing_history_and_quarantine(infra, api, pipeline, monkeypatch):
    from app.services.ingestion import make_test_fingerprint

    # The common fixture limits finalization to the library and history. Include the two
    # additional real steps exercised here, leaving the rest of the background work off.
    from app.db.postgres import AsyncSessionLocal

    async def steps(name, operation):
        if name in {"suite_executions", "quarantine_tagging", "canonical_sync"}:
            async with AsyncSessionLocal() as db:
                await operation(db)
                await db.commit()
            return True
        return False

    monkeypatch.setattr(pipeline, "_run_isolated_step", steps)
    monkeypatch.setattr("app.services.flaky_quarantine_service._feature_enabled", AsyncMock(return_value=True))
    results = [_test(name, class_name="C", suite_name=suite) for name, suite in (
        ("a", "Cart"), ("b", "Cart"), ("c", "Login"),
    )]
    async with infra.sessions.begin() as db:
        db.add(pg.FlakyQuarantineRequest(
            project_id=infra.project, test_fingerprint=make_test_fingerprint("c", "C"), status="QUARANTINED",
        ))
        batch = await pipeline.create_run_from_payload(
            db, project_id=str(infra.project), build_number="json", ingestion_source="sdk",
        )
        assert await pipeline.ingest_test_results(db, batch, [dict(result) for result in results]) == 3
    await pipeline.finalize_run(str(batch.id), str(infra.project), "json", run_ai=False)
    opened = await _open(api, infra)
    await _send(api, opened, *results)
    await _finish(api, opened, "close")
    live_id = await _persist(infra, pipeline, opened)
    for run_id in (batch.id, live_id):
        timing = await api.get(f"runs/{run_id}/timing")
        assert timing.status_code == 200, timing.text
        assert {row["suite_name"]: row["test_count"] for row in timing.json()["suites"]["items"]} == {
            "Cart": 2, "Login": 1,
        }
        async with infra.sessions() as db:
            cases = (await db.execute(select(pg.TestCase, pg.TestCaseHistory.test_fingerprint)
                .join(pg.TestCaseHistory, pg.TestCaseHistory.test_case_id == pg.TestCase.id)
                .where(pg.TestCase.test_run_id == run_id))).all()
            assert len(cases) == 3
            for case, fingerprint in cases:
                assert case.test_fingerprint == fingerprint == make_test_fingerprint(case.test_name, "C")
                assert ("quarantined" in (case.tags or [])) == (case.test_name == "c")


async def _idle_close(infra, monkeypatch, session_id, *, expired=False):
    from sqlalchemy import event
    from app.streams import LIVE_STATE_KEY
    from app.worker import tasks

    old = datetime.now(timezone.utc) - timedelta(hours=1)
    state_key = LIVE_STATE_KEY.format(run_id=session_id)
    if expired:
        async with infra.sessions.begin() as db:
            (await db.get(pg.LiveSession, uuid.UUID(session_id))).started_at = old
        await infra.client.delete(state_key)
    else:
        await infra.client.hset(state_key, "last_event_at", old.isoformat())

    def sweep_session():
        db = infra.sessions()

        @event.listens_for(db.sync_session, "do_orm_execute")
        def only_this_project(execution):
            # Scope the real idle sweep to this test's project even on a shared database.
            if execution.is_select and execution.bind_mapper is pg.LiveSession.__mapper__:
                execution.statement = execution.statement.where(pg.LiveSession.project_id == infra.project)

        return db

    with monkeypatch.context() as patch:
        patch.setattr("app.db.postgres.AsyncSessionLocal", sweep_session)
        patch.setattr("app.services.cache_service.bump_analytics_epochs", AsyncMock())
        patch.setattr(tasks, "_run_async", lambda operation: operation)
        result = await tasks.close_stale_live_sessions.run()
        assert result["closed"] == 1, result


@pytest.mark.parametrize("ending", ["close", "event", "idle", "idle_expired", "delayed"])
async def test_sse_gets_one_committed_completion_with_final_totals(infra, api, monkeypatch, ending):
    from app.streams import LIVE_EVENTS_STREAM, LIVE_FANOUT_PROJECT_STREAM_KEY, LIVE_STATE_KEY, live_fanout
    from app.streams.live_consumer import LiveEventStreamConsumer

    project = str(infra.project)
    monkeypatch.setattr(stream, "_authorize_sse_viewer", AsyncMock(
        return_value=(SimpleNamespace(id=infra.user), time.time() + 60),
    ))
    request = SimpleNamespace(headers={}, is_disconnected=AsyncMock(return_value=False))
    reader = (await stream.sse_stream(project, request, token="test")).body_iterator
    try:
        assert "initial_state" in await anext(reader)
        opened = await _open(api, infra, total_tests=10)
        await _send(api, opened, _test("a", "FAILED"), _test("a"), _test("b"))
        if ending in {"idle", "idle_expired"}:
            await _idle_close(infra, monkeypatch, opened["session_id"], expired=ending == "idle_expired")
        else:
            await _finish(api, opened, ending)
        if ending == "delayed":
            await infra.client.delete(LIVE_STATE_KEY.format(run_id=opened["session_id"]))
        # A retried close and the worker also run the post-commit step.
        await stream_service.finalize_closed_session_redis(opened["session_id"])
        consumer = LiveEventStreamConsumer()
        monkeypatch.setattr(consumer, "_ack", AsyncMock())
        for source_id, fields in await infra.client.xrange(LIVE_EVENTS_STREAM):
            if fields["run_id"] == opened["session_id"]:
                assert await consumer._handle_message(source_id, fields)
        notifications = await infra.client.xrange(LIVE_FANOUT_PROJECT_STREAM_KEY.format(project_id=project))
        frames = []
        for sequence, fields in notifications:
            payload = {**json.loads(fields["payload"]), "sequence_id": sequence}
            await live_fanout._deliver_locally(project, payload)
            frames.append(json.loads((await anext(reader)).split("data: ")[1]))
        assert [frame["type"] for frame in frames].count("live_run_complete") == 1
        end = frames[-1]
        assert (end["project_id"], end["run_id"]) == (project, opened["session_id"])
        assert (end["type"], end["status"], end["total"], end["passed"], end["failed"]) == (
            "live_run_complete", "completed", 2, 2, 0,
        )
    finally:
        await reader.aclose()


async def test_stale_session_cannot_close_again_after_another_request(infra, api):
    from app.streams import LIVE_EVENTS_STREAM

    opened = await _open(api, infra)
    run_id = uuid.UUID(opened["session_id"])
    await _send(api, opened, _test("a"))
    async with infra.sessions() as db:
        # Another closer (e.g. the idle sweep) may have loaded an active session already.
        stale_session = await db.get(pg.LiveSession, run_id)
        await _finish(api, opened, "event")
        assert stale_session.status == "active"
        closed = await stream_service.close_session(db, str(run_id), bound_project_id=infra.project)
        await db.commit()
        await stream_service.finalize_closed_session_redis(str(run_id))
    frames = await infra.client.xrange(LIVE_EVENTS_STREAM)
    assert [fields["event_type"] for _, fields in frames].count("run_complete") == 1
    assert closed is None


async def test_close_cannot_overtake_a_result_awaiting_its_admission_response(infra, api, monkeypatch):
    from app.streams import LIVE_EVENTS_STREAM

    opened = await _open(api, infra)
    original = infra.client.eval

    async def close_before_reply(script, *args):
        result = await original(script, *args)
        if script == stream_service._ADMIT_LIVE_BATCH_LUA:
            # Admission ran in Redis. The sender has not yet received its reply.
            await _finish(api, opened, "close")
        return result

    monkeypatch.setattr(infra.client, "eval", close_before_reply)
    await _send(api, opened, _test("checkout"))
    frames = await infra.client.xrange(LIVE_EVENTS_STREAM)
    assert [row["event_type"] for _, row in frames] == ["test_result", "run_complete"]


async def test_completion_is_last_for_an_entire_mixed_batch(infra, api, pipeline):
    from app.streams import LIVE_EVENTS_STREAM

    opened = await _open(api, infra)
    await _send(api, opened, _test("one"), {"event_type": "run_complete"}, _test("two", "FAILED"))
    await _send(api, opened, _test("late"), expected=409)
    frames = await infra.client.xrange(LIVE_EVENTS_STREAM)
    assert [row["event_type"] for _, row in frames] == ["test_result", "test_result", "run_complete"]
    run_id = await _persist(infra, pipeline, opened)
    async with infra.sessions() as db:
        run = await db.get(pg.TestRun, run_id)
        assert (run.total_tests, run.passed_tests, run.failed_tests, run.status) == (2, 1, 1, "FAILED")


async def test_dispatch_failure_does_not_lose_or_repeat_admission(infra, api, pipeline, monkeypatch):
    opened = await _open(api, infra)
    with monkeypatch.context() as patch:
        # Fail the derived stream's XADD without affecting the durable evidence stream.
        patch.setattr("app.streams.LIVE_STREAM_MAXLEN", -1)
        await _send(api, opened, _test("checkout"))
    await _send(api, opened, _test("checkout"))
    await _finish(api, opened, "close")
    run_id = await _persist(infra, pipeline, opened)
    async with infra.sessions() as db:
        assert (await db.get(pg.LiveSession, run_id)).events_received == 1
        assert (await db.get(pg.TestRun, run_id)).passed_tests == 1


async def _progress(api, infra, opened, counts, *, plan=None, completed=False):
    run_id = opened["session_id"]
    query = {"project_id": str(infra.project)}
    detail = await api.get(f"runs/{run_id}")
    listing = await api.get("runs", params=query)
    active = await api.get("stream/active", params=query)
    session_read = await api.get(f"stream/sessions/{run_id}")
    for response in (detail, listing, active, session_read):
        assert response.status_code == 200, response.text
    assert session_read.json()["total_tests"] == sum(counts)
    assert session_read.json().get("planned_tests") == plan
    session = next(s for s in active.json()["sessions"] if s["test_run_id"] == run_id)
    summary = next(r for r in listing.json()["items"] if r["id"] == run_id)
    buckets = ("passed", "failed", "broken", "skipped", "unknown")
    for run in (detail.json(), summary):
        assert (run["status"] != "IN_PROGRESS") == completed
        assert tuple(run[key + "_tests"] for key in buckets) == counts
        assert run["total_tests"] == sum(counts)
        assert run.get("planned_tests") == plan
        assert run["pass_rate"] == session["pass_rate"]
    assert session["status"] == ("completed" if completed else "running")
    assert session["total"] == sum(counts)
    assert session.get("planned_tests") == plan
    assert tuple(session[key] for key in buckets) == counts


@pytest.mark.parametrize("plan", [None, 1, 2, 50])
async def test_live_progress_matches_both_run_routes_after_each_batch(infra, api, pipeline, plan):
    opened = await _open(api, infra, total_tests=plan)
    await _progress(api, infra, opened, (0, 0, 0, 0, 0), plan=plan)
    await _send(api, opened, _test("one"))
    await _progress(api, infra, opened, (1, 0, 0, 0, 0), plan=plan)
    await _send(api, opened, _test("two", "FAILED"))
    await _progress(api, infra, opened, (1, 1, 0, 0, 0), plan=plan)
    await _send(api, opened, _test("two"), _test("three", "SKIPPED"), _test("four", "BROKEN"), _test("five", "other"))
    await _progress(api, infra, opened, (2, 0, 1, 1, 1), plan=plan)
    # Reads do not publish speculative counts to the SQL row.
    async with infra.sessions() as db:
        run_id = uuid.UUID(opened["session_id"])
        session = await db.get(pg.LiveSession, run_id)
        assert session.total_tests == (plan or 0)
        stub = await db.get(pg.TestRun, run_id)
        assert (stub.total_tests, stub.passed_tests) == (0, 0)
    await _finish(api, opened, "close")
    await _persist(infra, pipeline, opened)
    await _progress(api, infra, opened, (2, 0, 1, 1, 1), completed=True)


async def test_live_progress_survives_cache_loss_without_counting_the_plan(infra, api, monkeypatch):
    from app.services.live_session_drainer import drain_run_buffer
    from app.streams import LIVE_STATE_KEY

    opened = await _open(api, infra, total_tests=50)
    await _send(api, opened, _test("a"), _test("b", "FAILED"))
    await drain_run_buffer(opened["session_id"], str(infra.project))
    await _send(api, opened, _test("c"))
    await _progress(api, infra, opened, (2, 1, 0, 0, 0), plan=50)

    def unavailable():
        raise ConnectionError("cache unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("app.streams.live_run_state.get_redis", unavailable)
        await _progress(api, infra, opened, (1, 1, 0, 0, 0), plan=50)
    # A hash for a different tenant must not be used for this run, either.
    key = LIVE_STATE_KEY.format(run_id=opened["session_id"])
    await infra.client.hset(key, mapping={"project_id": str(uuid.uuid4()), "passed": 999})
    await _progress(api, infra, opened, (1, 1, 0, 0, 0), plan=50)
    await infra.client.delete(key)
    await _progress(api, infra, opened, (1, 1, 0, 0, 0), plan=50)
    await _finish(api, opened, "close")


async def test_run_page_reads_active_counts_in_bulk_and_preserves_history(infra, api, monkeypatch):
    from app.streams import LIVE_STATE_KEY
    from app.streams.live_run_state import RedisLiveRunState

    old = await _open(api, infra, total_tests=20)
    await _send(api, old, _test("finished", "FAILED"))
    await _finish(api, old, "close")
    # A late cache write cannot change SQL history.
    await infra.client.hset(LIVE_STATE_KEY.format(run_id=old["session_id"]), "passed", 999)
    first = await _open(api, infra, total_tests=50)
    second = await _open(api, infra, total_tests=2)
    await _send(api, first, _test("a"))
    await _send(api, second, _test("b", "FAILED"), _test("c", "SKIPPED"))
    fetch = AsyncMock(wraps=RedisLiveRunState.for_runs)
    monkeypatch.setattr(RedisLiveRunState, "for_runs", fetch)
    response = await api.get("runs", params={"project_id": str(infra.project)})
    assert response.status_code == 200, response.text
    listing = {row["id"]: row for row in response.json()["items"]}
    fetch.assert_awaited_once()
    assert set(fetch.await_args.args[0]) == {first["session_id"], second["session_id"]}
    assert listing[first["session_id"]]["passed_tests"] == 1
    assert listing[second["session_id"]]["total_tests"] == 2
    historic = (await api.get("runs/" + old["session_id"])).json()
    for record in (historic, listing[old["session_id"]]):
        assert (record["passed_tests"], record["failed_tests"], record["total_tests"]) == (0, 1, 1)
        assert record.get("planned_tests") is None
    fetch.assert_awaited_once()
    for opened in (first, second):
        await _finish(api, opened, "close")
