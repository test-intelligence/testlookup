"""A run streamed through ``POST /ws/events`` is persisted like an SDK run (re-audit N14).

The endpoint used to put each event on the shared live stream and nothing else:
no LiveSession, no TestRun, no persistence. A run streamed through it showed on
the live dashboard and then vanished -- it never reached /runs, was never
analysed, never finalised. An event sent with a project-scoped key now goes
through the SDK stream's own ingest path.

These drive the real route against real Postgres and Redis, up to the hand-off
every SDK run reaches when it completes: a completed LiveSession, its TestRun,
and a staged ``persist_live_session`` operation. History and suite tests continue
through the worker's drain and the relevant finalization steps.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and ``REDIS_URL``, with the database
migrated to head.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy import event as sa_event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not configured")
    return value


def _slug() -> str:
    return f"ws-n14-{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def infra(monkeypatch):
    redis_asyncio = pytest.importorskip("redis.asyncio")
    client = redis_asyncio.Redis.from_url(_env("REDIS_URL"), decode_responses=True)
    engine = create_async_engine(
        _env("TESTLOOKUP_POSTGRES_TEST_DSN"), pool_size=2, max_overflow=0
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    for target in (
        "app.db.redis_client.get_redis",
        "app.streams.live_run_state.get_redis",
        "app.services.stream_service.get_redis",
    ):
        monkeypatch.setattr(target, lambda: client, raising=False)
    # Keep the lazy session proxy intact so modules imported by the worker
    # cannot retain this test's event loop after the fixture has closed it.
    monkeypatch.setattr("app.db.postgres.get_session_factory", lambda: sessions)

    archived: list[dict] = []

    class _Coll:
        async def insert_one(self, doc):
            archived.append(dict(doc))
            return None

    monkeypatch.setattr(
        "app.db.mongo.get_mongo_db", lambda: {"live_execution_events": _Coll()}
    )
    from app.core.config import settings

    monkeypatch.setattr(settings, "LIVE_EVENTS_REQUIRE_PROJECT_KEY", True)

    from app.models.postgres import ApiKey, Project, RunDownstreamOutbox, TestRun, User, UserRole

    project_id = uuid.uuid4()
    user_id = uuid.uuid4()
    key_id = uuid.uuid4()
    raw_key = f"qai_test_only_{uuid.uuid4().hex}"
    async with sessions() as db:
        db.add(Project(
            id=project_id, name="n14", slug=f"n14-{project_id.hex}", is_active=True,
        ))
        db.add(User(
            id=user_id, email=f"{user_id.hex}@example.test", username=f"ws_{user_id.hex}",
            full_name="Live stream integration", hashed_password="!unusable",
            role=UserRole.ADMIN.value, is_active=True,
        ))
        await db.flush()
        db.add(ApiKey(
            id=key_id, user_id=user_id, project_id=project_id, is_active=True,
            name="integration", key_hash=hashlib.sha256(raw_key.encode()).hexdigest(),
            key_hint=raw_key[:8], scopes=["stream:write"],
        ))
        await db.commit()

    yield SimpleNamespace(
        client=client,
        engine=engine,
        sessions=sessions,
        project=project_id,
        user=user_id,
        key_id=key_id,
        raw_key=raw_key,
        archived=archived,
    )

    async with sessions() as db:
        runs = select(TestRun.id).where(TestRun.project_id == project_id)
        await db.execute(delete(RunDownstreamOutbox).where(RunDownstreamOutbox.run_id.in_(runs)))
        await db.execute(delete(Project).where(Project.id == project_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()
    await client.aclose()
    await engine.dispose()


async def _post(infra, run_id: str, event: dict) -> dict:
    from app.routers.live import ingest_live_event

    async with infra.sessions() as db:
        result = await ingest_live_event(
            run_id=run_id, event=event, x_api_key=infra.raw_key, x_webhook_secret=None, db=db,
        )
        await db.commit()  # what get_db does when the request ends
    return result


@pytest.fixture
async def pipeline(infra, monkeypatch):
    """Keep aggregates, history, library and assignment real. Skip unrelated side effects."""
    from app.services import ingestion_pipeline, live_session_drainer

    step = ingestion_pipeline._run_isolated_step

    async def run_step(name, operation):
        if name in {"canonical_sync", "assign_failed_tests"}:
            assert await step(name, operation), name
        return False

    monkeypatch.setattr(live_session_drainer, "AsyncSessionLocal", infra.sessions)
    monkeypatch.setattr(live_session_drainer, "get_redis", lambda: infra.client)
    monkeypatch.setattr(ingestion_pipeline, "AsyncSessionLocal", infra.sessions)
    monkeypatch.setattr(ingestion_pipeline, "_run_isolated_step", run_step)
    monkeypatch.setattr("app.worker.downstream_dispatch.publish_staged_now", AsyncMock(return_value="deferred"))
    for operation in (
        "cache_service.bump_analytics_epoch", "cache_service.invalidate_analytics_cache",
        "github_checks_service.post_check_run_for_run", "github_pr_comment_service.post_pr_summary_for_run",
        "gitlab_integration_service.post_mr_note_for_run", "gitlab_integration_service.post_commit_status_for_run",
        "run_downstream_outbox.stage_finalize_operations", "run_downstream_outbox.activate_finalize_operations",
    ):
        monkeypatch.setattr(f"app.services.{operation}", AsyncMock(return_value=None))
    return ingestion_pipeline


async def _stream_and_finish(infra, pipeline, build, *outcomes):
    from app.worker.tasks import _drain_live_evidence_before_finalize

    slug = _slug()
    started = await _post(infra, slug, {"type": "run_start", "build_number": build})
    session_id = started["session_id"]
    for index, status in enumerate(outcomes):
        await _post(infra, slug, {
            "type": "test_result", "test_name": "checkout", "status": status, "duration_ms": 12 + index,
        })
    await _post(infra, slug, {"type": "run_complete"})
    await _drain_live_evidence_before_finalize(
        run_id=session_id, project_id=str(infra.project), build_number=build, suite_name=None,
    )
    await pipeline.finalize_run(session_id, str(infra.project), build, run_ai=False)
    return uuid.UUID(session_id)


async def test_live_history_tracks_final_results_once_and_drives_flaky_detection(infra, pipeline):
    from app.models.postgres import TestCase, TestCaseHistory
    from app.services.analytics_service import flaky_tests

    first = await _stream_and_finish(infra, pipeline, "1", "PASSED")
    second = await _stream_and_finish(infra, pipeline, "2", "FAILED")
    third = await _stream_and_finish(infra, pipeline, "3", "FAILED", "PASSED")
    # Redelivery of a completed run must not add another observation.
    await pipeline.finalize_run(str(third), str(infra.project), "3", run_ai=False)

    async with infra.sessions() as db:
        history = (await db.execute(
            select(TestCaseHistory.test_run_id, TestCaseHistory.status, TestCaseHistory.duration_ms)
            .join(TestCase, TestCase.id == TestCaseHistory.test_case_id)
            .where(TestCase.test_run_id.in_([first, second, third]))
            .order_by(TestCaseHistory.created_at)
        )).all()
        assert history == [(first, "PASSED", 12), (second, "FAILED", 12), (third, "PASSED", 13)]
        result = await flaky_tests(db, str(infra.project), days=7, limit=10)
        assert [(row["test_name"], row["total_runs"]) for row in result["items"]] == [("checkout", 3)]


async def test_finalizing_a_recovered_live_result_refreshes_history_without_redating_it(infra, pipeline):
    from app.models.postgres import TestCase, TestCaseHistory

    run_id = await _stream_and_finish(infra, pipeline, "recovered", "FAILED")
    history = select(TestCaseHistory).where(TestCaseHistory.test_run_id == run_id)
    async with infra.sessions.begin() as db:
        before = (await db.scalars(history)).one()
        result = (await db.scalars(select(TestCase).where(TestCase.test_run_id == run_id))).one()
        result.status, result.duration_ms = "PASSED", 99

    await pipeline.finalize_run(str(run_id), str(infra.project), "recovered", run_ai=False)
    async with infra.sessions() as db:
        after = (await db.scalars(history)).one()
        assert (after.id, after.created_at) == (before.id, before.created_at)
        assert (after.status, after.duration_ms) == ("PASSED", 99)


async def test_batch_then_live_without_suites_share_one_default_and_assign_the_failure(infra, pipeline):
    from app.models.postgres import CanonicalTestCase, Project, TestCase, TestSuite

    async with infra.sessions.begin() as db:
        project = await db.get(Project, infra.project)
        project.default_qa_lead_user_id = infra.user
        run = await pipeline.create_run_from_payload(
            db, project_id=str(infra.project), build_number="batch", ingestion_source="sdk",
        )
        assert await pipeline.ingest_test_results(db, run, [{"test_name": "browse", "status": "PASSED"}]) == 1
    await pipeline.finalize_run(str(run.id), str(infra.project), "batch", run_ai=False)
    live_id = await _stream_and_finish(infra, pipeline, "live", "FAILED")
    async with infra.sessions() as db:
        suite = (await db.scalars(select(TestSuite).where(TestSuite.project_id == infra.project))).one()
        assert suite.is_default
        cases = (await db.execute(
            select(TestCase.test_name, TestCase.assigned_to_user_id, CanonicalTestCase.test_suite_id)
            .join(CanonicalTestCase, CanonicalTestCase.id == TestCase.canonical_test_case_id)
            .where(TestCase.test_run_id.in_([run.id, live_id]))
            .order_by(TestCase.test_name)
        )).all()
        assert cases == [("browse", None, suite.id), ("checkout", infra.user, suite.id)]


async def test_a_ws_events_run_is_persisted_like_an_sdk_run(infra):
    from app.models.postgres import LiveSession, RunDownstreamOutbox, TestRun
    from app.services.ws_event_ingest import session_cache_key
    from app.streams.live_run_state import RedisLiveRunState

    slug = _slug()
    started = await _post(infra, slug, {"type": "run_start", "build_number": "42", "total_tests": 3})
    session_id = started["session_id"]
    await _post(infra, slug, {
        "type": "test_result", "test_name": "checkout", "status": "FAILED", "error_message": "boom",
    })
    # Byte-identical results: two executions of one test, not a retry of one POST.
    for _ in range(2):
        await _post(infra, slug, {"type": "test_result", "test_name": "login", "status": "PASSED"})

    state = await RedisLiveRunState.get(session_id)
    assert state is not None, "the run has no live state under its session"
    assert int(state["failed"]) == 1
    assert int(state["events_received"]) == 4  # start, failure and both executions
    assert int(state["passed"]) == 1  # the same test appears only once in the test list

    done = await _post(infra, slug, {"type": "run_complete"})
    assert done["session_id"] == session_id

    async with infra.sessions() as db:
        session = (await db.execute(
            select(LiveSession).where(
                LiveSession.project_id == infra.project, LiveSession.run_id == slug,
            )
        )).scalar_one()
        run = await db.get(TestRun, session.id)
        staged = (await db.execute(
            select(RunDownstreamOutbox).where(
                RunDownstreamOutbox.run_id == session.id,
                RunDownstreamOutbox.operation == "persist_live_session",
            )
        )).scalars().all()

    assert str(session.id) == session_id
    assert session.status == "completed"
    assert run is not None, "no TestRun: a /ws/events run still vanishes when it completes"
    assert run.project_id == infra.project
    assert run.trigger_source == "live_stream"
    assert len(staged) == 1, "the run's persistence was never staged"
    assert len(infra.archived) == 5
    assert all(
        event["project_id"] == str(infra.project)
        and event["session_id"] == session_id
        and event["retention_scope"] == "project_session"
        for event in infra.archived
    ), "every event type must carry the same server-derived tenant/session identity"
    assert await infra.client.get(session_cache_key(infra.project, slug)) is None, (
        "the session stayed cached after the run completed"
    )


async def test_concurrent_warm_results_release_connections_before_audit(infra, monkeypatch):
    from app.db import mongo
    from app.models.postgres import ApiKey

    slug = _slug()
    await _post(infra, slug, {"type": "run_start", "build_number": "1"})

    async with infra.sessions() as db:
        key = await db.get(ApiKey, infra.key_id)
        assert key is not None
        last_used_at = key.last_used_at
    assert last_used_at is not None

    # More requests than pool slots must all reach Mongo while writes wait.
    concurrent_results = 6
    ready_to_archive = asyncio.Barrier(concurrent_results)
    collection = mongo.get_mongo_db()["live_execution_events"]

    async def _archive(doc):
        await ready_to_archive.wait()
        assert infra.engine.pool.checkedout() == 0
        await collection.insert_one(doc)

    monkeypatch.setattr(
        mongo, "get_mongo_db",
        lambda: {"live_execution_events": SimpleNamespace(insert_one=_archive)},
    )

    seen: list[str] = []

    def _before(_conn, _cursor, statement, *_rest):
        seen.append(statement)

    sa_event.listen(infra.engine.sync_engine, "before_cursor_execute", _before)
    try:
        async with asyncio.timeout(15), asyncio.TaskGroup() as group:
            for result in range(concurrent_results):
                group.create_task(_post(infra, slug, {
                    "type": "test_result", "test_name": f"test_{result}", "status": "PASSED",
                }))
    finally:
        sa_event.remove(infra.engine.sync_engine, "before_cursor_execute", _before)

    async with infra.sessions() as db:
        key = await db.get(ApiKey, infra.key_id)
        assert key is not None and key.last_used_at == last_used_at

    # The key/project and owner are read for every result. Warm ingestion
    # needs no other SQL and repeated usage updates would contend on one row.
    assert len(seen) == 2 * concurrent_results, seen
    assert all(statement.startswith("SELECT") for statement in seen), seen
    assert len(infra.archived) == concurrent_results + 1


async def test_another_projects_key_cannot_append_to_the_run(infra, monkeypatch):
    slug = _slug()
    await _post(infra, slug, {"type": "run_start", "build_number": "1"})

    monkeypatch.setattr(
        "app.routers.live.get_live_event_api_key_context",
        AsyncMock(
            return_value=SimpleNamespace(
                project_id=str(uuid.uuid4()), api_key_name="other-project"
            )
        ),
    )
    with pytest.raises(HTTPException) as exc:
        await _post(infra, slug, {"type": "test_result", "test_name": "t", "status": "PASSED"})
    # Run ids are per project for a project-bound key: the other key's event is
    # looked up under ITS project, never under the run's. That project does not
    # exist here, so the answer is 404; it used to be a 403 that also told the
    # caller the run id was in use by someone else.
    assert exc.value.status_code == 404


async def test_an_event_after_the_run_completed_is_refused_not_lost(infra):
    """A late result is a 409 the producer sees, not a write into a finished run."""
    slug = _slug()
    await _post(infra, slug, {"type": "run_start", "build_number": "1"})
    await _post(infra, slug, {"type": "run_complete"})

    with pytest.raises(HTTPException) as exc:
        await _post(infra, slug, {"type": "test_result", "test_name": "late", "status": "PASSED"})
    assert exc.value.status_code == 409


# ── A run id used again, and retries (code review and QA of N14) ─────────


async def _post_whose_commit_fails(infra, run_id: str, event: dict) -> None:
    """The route stages the event, then its commit fails: the client sees a 500."""
    from app.routers.live import ingest_live_event

    async with infra.sessions() as db:
        async def _fail():
            raise RuntimeError("the commit failed")

        db.commit = _fail
        with pytest.raises(RuntimeError, match="the commit failed"):
            await ingest_live_event(
                run_id=run_id, event=event, x_api_key=infra.raw_key, x_webhook_secret=None, db=db,
            )
        await db.rollback()


async def _sessions_for(infra, slug: str):
    from app.models.postgres import LiveSession

    async with infra.sessions() as db:
        return (await db.execute(
            select(LiveSession)
            .where(LiveSession.project_id == infra.project, LiveSession.run_id == slug)
            .order_by(LiveSession.started_at)
        )).scalars().all()


async def test_a_failed_first_event_commit_leaves_no_audit_or_session(infra):
    """Only a durable server-owned session may authorize the Mongo audit row."""
    slug = _slug()

    await _post_whose_commit_fails(
        infra,
        slug,
        {"type": "run_start", "build_number": "failed-first-attempt"},
    )

    assert infra.archived == [], "Mongo retained an identity whose LiveSession rolled back"
    assert await _sessions_for(infra, slug) == []

    accepted = await _post(
        infra,
        slug,
        {"type": "run_start", "build_number": "successful-retry"},
    )
    assert len(infra.archived) == 1
    assert infra.archived[0]["session_id"] == accepted["session_id"]
    assert infra.archived[0]["project_id"] == str(infra.project)
    assert infra.archived[0]["retention_scope"] == "project_session"


async def test_a_run_start_under_a_finished_run_id_begins_a_new_run(infra):
    """A nightly job that reuses its run id gets a second run: not a 409 for
    two weeks, and then runs accepted with 202 and lost."""
    from app.models.postgres import TestRun

    slug = _slug()
    first = (await _post(infra, slug, {"type": "run_start", "build_number": "night-1"}))["session_id"]
    await _post(infra, slug, {"type": "test_result", "test_name": "a", "status": "PASSED"})
    await _post(infra, slug, {"type": "run_complete"})

    second = (await _post(infra, slug, {"type": "run_start", "build_number": "night-2"}))["session_id"]
    assert second != first, "the second night was admitted into the first night's session"
    await _post(infra, slug, {"type": "test_result", "test_name": "a", "status": "FAILED"})
    await _post(infra, slug, {"type": "run_complete"})

    sessions = await _sessions_for(infra, slug)
    assert [str(s.id) for s in sessions] == [first, second]
    assert [s.status for s in sessions] == ["completed", "completed"]
    async with infra.sessions() as db:
        runs = [await db.get(TestRun, s.id) for s in sessions]
    assert None not in runs, "a night's run was never created"
    assert [(r.passed_tests, r.failed_tests) for r in runs] == [(1, 0), (0, 1)]


async def test_a_stale_session_cache_cannot_send_a_new_run_into_the_old_one(infra):
    """run_start always asks PostgreSQL: a cache entry that outlived its run (a
    failed delete) must not route the next run into the finished session."""
    from app.services.ws_event_ingest import session_cache_key

    slug = _slug()
    first = (await _post(infra, slug, {"type": "run_start", "build_number": "1"}))["session_id"]
    await _post(infra, slug, {"type": "run_complete"})
    await infra.client.set(session_cache_key(infra.project, slug), first)

    second = (await _post(infra, slug, {"type": "run_start", "build_number": "2"}))["session_id"]
    assert second != first


async def test_a_late_event_is_refused_after_the_close_fence_has_expired(infra):
    """PostgreSQL's answer outlives the Redis fence. With the fence gone, the
    event used to be admitted into the finished session with 202 and never
    persisted."""
    from app.streams import LIVE_BATCH_DEDUP_KEY, LIVE_EVIDENCE_STREAM_KEY

    slug = _slug()
    session_id = (await _post(infra, slug, {"type": "run_start", "build_number": "1"}))["session_id"]
    await _post(infra, slug, {"type": "run_complete"})
    ledger = LIVE_BATCH_DEDUP_KEY.format(run_id=session_id)
    # What the closed ledger's 15-day retention leaves behind: nothing.
    await infra.client.delete(ledger, *(
        f"{ledger}:{part}"
        for part in ("pending", "passed", "failed", "skipped", "broken", "unknown", "received")
    ))
    evidence = LIVE_EVIDENCE_STREAM_KEY.format(run_id=session_id)
    before = await infra.client.xlen(evidence)

    with pytest.raises(HTTPException) as exc:
        await _post(infra, slug, {"type": "test_result", "test_name": "late", "status": "PASSED"})
    assert exc.value.status_code == 409
    assert "run_start" in str(exc.value.detail), "the refusal does not say how to start a new run"
    assert await infra.client.xlen(evidence) == before, "the refused event was stored anyway"
    assert await infra.client.exists(ledger) == 0, "the refused event reopened the finished run's ledger"


async def test_a_retried_close_converges_instead_of_409(infra):
    """The client never saw the first answer, and sends run_complete again."""
    slug = _slug()
    session_id = (await _post(infra, slug, {"type": "run_start", "build_number": "1"}))["session_id"]
    await _post(infra, slug, {"type": "run_complete"})

    again = await _post(infra, slug, {"type": "run_complete"})
    assert again["session_id"] == session_id


async def test_a_close_whose_commit_failed_completes_when_retried(infra):
    """The close fence is set before the route commits. With a fresh batch id
    per POST, the retry of a failed close was refused as closed, and the run
    stayed open until the idle reaper found it."""
    from app.models.postgres import RunDownstreamOutbox, TestRun

    slug = _slug()
    session_id = (await _post(infra, slug, {"type": "run_start", "build_number": "1"}))["session_id"]
    await _post(infra, slug, {"type": "test_result", "test_name": "a", "status": "PASSED"})
    await _post_whose_commit_fails(infra, slug, {"type": "run_complete"})

    done = await _post(infra, slug, {"type": "run_complete"})
    assert done["session_id"] == session_id

    [session] = await _sessions_for(infra, slug)
    assert session.status == "completed"
    async with infra.sessions() as db:
        run = await db.get(TestRun, session.id)
        staged = (await db.execute(
            select(RunDownstreamOutbox).where(
                RunDownstreamOutbox.run_id == session.id,
                RunDownstreamOutbox.operation == "persist_live_session",
            )
        )).scalars().all()
    assert run is not None
    assert run.passed_tests == 1
    assert len(staged) == 1


async def test_a_result_retried_with_its_event_id_is_counted_once(infra):
    from app.streams.live_run_state import RedisLiveRunState

    slug = _slug()
    session_id = (await _post(infra, slug, {"type": "run_start", "build_number": "1"}))["session_id"]
    for _ in range(2):  # the client timed out, and sent it again
        await _post(infra, slug, {
            "type": "test_result", "test_name": "t", "status": "PASSED", "event_id": "result-1",
        })
    # A second execution of the same test, sent without an id: a new result.
    await _post(infra, slug, {"type": "test_result", "test_name": "t", "status": "PASSED"})

    state = await RedisLiveRunState.get(session_id)
    assert int(state["events_received"]) == 3  # start and two distinct execution events
    assert int(state["passed"]) == 1


async def test_a_run_start_reusing_last_nights_event_id_is_a_new_run_not_lost(infra):
    """Producers reuse event ids from night to night. A rule that joined the
    finished run on a matching id lost the whole next night: every later event
    was refused as closed (code review round 4)."""
    from app.models.postgres import TestRun

    slug = _slug()
    start = {"type": "run_start", "build_number": "1", "event_id": "start"}
    first = (await _post(infra, slug, start))["session_id"]
    await _post(infra, slug, {"type": "run_complete"})

    for same_content in (True, False):
        night = start if same_content else {**start, "build_number": "2"}
        new = (await _post(infra, slug, night))["session_id"]
        assert new != first, "the next night was put into the finished run"
        await _post(infra, slug, {"type": "test_result", "test_name": "t", "status": "PASSED",
                                  "event_id": "r1"})
        await _post(infra, slug, {"type": "run_complete"})
        async with infra.sessions() as db:
            run = await db.get(TestRun, __import__("uuid").UUID(new))
        assert run is not None and run.passed_tests == 1, "the next night's run was lost"
