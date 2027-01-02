"""Live sessions: who sees them, which batches are accepted, and what a deleted or damaged run leaves behind.

The live path joins three sources (Redis, sessions, runs) and writes durable evidence. So the cases are: a member never
sees another project's session, a batch the server cannot verify is refused and stays pending, a deleted run does not
come back, and a cache outage costs speed and never an event.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from redis.exceptions import ResponseError
from sqlalchemy import select

from app.core.security import hash_token
from app.models.postgres import ApiKey, LaunchStatus, LiveSession, Project, RunCommitRange, RunTombstone
from app.models.postgres import TestRun as RunRow
from app.services import live_session_drainer as drainer
from app.services import stream_service, ws_event_ingest
from app.services.live_persistence_scrub import (
    migrate_redis_list_to_evidence_stream,
    remove_drained_legacy_redis_list,
)
from app.services.run_deletion_service import live_session_ids_for_run
from app.streams.live_run_state import RedisLiveRunState
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions
from tests.regression.test_live_protocol_cutover import _MemoryRedis
from tests.session_factory_fakes import use_sessions

HOUR = timedelta(hours=1)


@pytest.fixture
async def factory():
    async with sqlite_sessions(ApiKey, LiveSession, Project, RunCommitRange, RunRow, RunTombstone) as maker:
        yield maker


@pytest.fixture
async def db(factory, monkeypatch):
    aware_datetimes(monkeypatch)
    async with factory() as session:
        yield session


async def _project(db, active=True) -> Project:
    row = Project(id=uuid.uuid4(), name="Shop", slug=uuid.uuid4().hex, is_active=active)
    db.add(row)
    await db.flush()
    return row


async def _session(db, project_id, run_id="nightly-7", **values) -> LiveSession:
    row = LiveSession(**{
        "id": uuid.uuid4(), "project_id": project_id, "run_id": run_id, "client_name": "ci",
        "session_token_hash": uuid.uuid4().hex, "status": "active", "started_at": datetime.now(timezone.utc) - HOUR,
        **values,
    })
    db.add(row)
    await db.flush()
    return row


async def _run(db, project_id, **values) -> RunRow:
    row = RunRow(**{
        "id": uuid.uuid4(), "project_id": project_id, "build_number": "1", "trigger_source": "live_stream",
        "status": LaunchStatus.PASSED, "start_time": datetime.now(timezone.utc) - HOUR, **values,
    })
    db.add(row)
    await db.flush()
    return row


# ── the Live page: three sources, one tenant ─────────────────────────────────


@pytest.fixture
def in_redis(monkeypatch):
    """The active runs Redis holds. Every listed run gets number 7: numbering itself is PostgreSQL-only SQL."""
    states: list[dict] = []
    monkeypatch.setattr(RedisLiveRunState, "get_all_active", AsyncMock(side_effect=lambda: list(states)))

    async def numbers(_db, run_ids):
        return {str(run_id): 7 for run_id in run_ids}

    monkeypatch.setattr("app.services.runs_service.fetch_run_seq_map", numbers)
    return states


async def _one_run_in_each_source(db, in_redis, project, age=HOUR):
    now = datetime.now(timezone.utc)
    in_redis.append({"run_id": f"live-{project.id}", "project_id": str(project.id)})
    await _session(db, project.id, "closed", status="completed", completed_at=now - age)
    await _run(db, project.id, start_time=now - age)


def _per_project(response) -> Counter:
    return Counter(session.project_id for session in response.sessions)


async def test_a_member_sees_only_the_live_sessions_of_their_own_projects(db, in_redis):
    mine, other, deleted = await _project(db), await _project(db), await _project(db, active=False)
    for project in (mine, other, deleted):
        await _one_run_in_each_source(db, in_redis, project)

    member = await stream_service.list_active_sessions(db, allowed_project_ids={mine.id})
    nobody = await stream_service.list_active_sessions(db, allowed_project_ids=set())
    pinned = await stream_service.list_active_sessions(db, project_id=str(other.id))
    admin = await stream_service.list_active_sessions(db)

    assert _per_project(member) == {str(mine.id): 3} and member.count == 3
    assert (nobody.sessions, nobody.count) == ([], 0)
    assert _per_project(pinned) == {str(other.id): 3}
    assert _per_project(admin) == {str(mine.id): 3, str(other.id): 3}


async def test_one_run_is_listed_once_whichever_sources_hold_it_and_carries_its_number(db, in_redis):
    project, now = await _project(db), datetime.now(timezone.utc)
    closing = await _session(db, project.id, "nightly-1", status="completed", completed_at=now - HOUR)
    closed = await _session(db, project.id, "nightly-2", status="completed", completed_at=now - 2 * HOUR)
    for session in (closing, closed):
        await _run(db, project.id, id=session.id)
    # Redis still holds the first one: it is shown as running, not a second time as completed.
    in_redis.append({"run_id": str(closing.id), "display_run_id": "nightly-1", "project_id": str(project.id)})

    listed = (await stream_service.list_active_sessions(db)).sessions

    assert [(s.run_id, s.status, s.test_run_id, s.run_seq) for s in listed] == [
        ("nightly-1", "running", str(closing.id), 7),
        ("nightly-2", "completed", str(closed.id), 7),
    ]


async def test_finished_runs_leave_the_page_after_the_window_and_zero_days_shows_all(db, in_redis):
    project = await _project(db)
    await _one_run_in_each_source(db, in_redis, project, age=timedelta(days=8))

    week = await stream_service.list_active_sessions(db, project_id=str(project.id), days=7)
    everything = await stream_service.list_active_sessions(db, project_id=str(project.id), days=0)

    assert [s.run_id for s in week.sessions] == [f"live-{project.id}"]
    assert everything.count == 3


# ── closing a session ────────────────────────────────────────────────────────


async def test_a_deleted_run_does_not_come_back_when_its_session_closes(db):
    project = await _project(db)
    deleted, kept = await _session(db, project.id, "deleted"), await _session(db, project.id, "kept")
    db.add(RunTombstone(run_id=deleted.id, project_id=project.id))
    await db.flush()

    for session in (deleted, kept):
        await stream_service.upsert_test_run(db, session, {"passed": 3, "total": 3})
    await db.commit()

    assert (await db.execute(select(RunRow.id, RunRow.passed_tests))).all() == [(kept.id, 3)]


async def test_closing_adds_missing_ci_details_and_keeps_the_ones_the_run_already_has(db):
    project = await _project(db)
    session = await _session(db, project.id, extra_metadata={"ci_context": {
        "ci_provider": "github", "ci_repo": "acme/shop", "pr_number": 12, "ci_actor": None,
    }})
    await _run(db, project.id, id=session.id, ci_provider="jenkins")

    await stream_service.upsert_test_run(db, session, {"passed": 1})
    await db.commit()

    run = (await db.execute(select(RunRow))).scalar_one()
    assert (run.ci_provider, run.ci_repo, run.pr_number, run.ci_actor) == ("jenkins", "acme/shop", 12, None)


async def test_the_commit_list_sent_at_session_start_is_stored_with_the_closed_run(db, monkeypatch):
    monkeypatch.setattr("app.services.commit_author_pseudonym.enabled_for", AsyncMock(return_value=False))
    project = await _project(db)
    supplied = {"base": "a" * 40, "commits": [{"sha": "b" * 40, "author": "Ada", "message": "fix the cart"}]}
    session = await _session(db, project.id, extra_metadata={"commit_range": supplied})

    await stream_service.upsert_test_run(db, session, {"failed": 1})
    await db.commit()

    stored = (await db.execute(select(RunCommitRange))).scalar_one()
    assert (stored.run_id, stored.project_id, stored.source) == (session.id, project.id, "supplied")
    assert (stored.base_commit, stored.head_commit) == ("a" * 40, "b" * 40)
    assert [(c["sha"], c["author"]) for c in stored.commits] == [("b" * 40, "Ada")]


async def test_a_commit_list_that_cannot_be_stored_never_costs_the_run(db, monkeypatch):
    monkeypatch.setattr(
        "app.services.commit_attribution_service.store_supplied_range", AsyncMock(side_effect=RuntimeError("no table")),
    )
    project = await _project(db)
    session = await _session(db, project.id, extra_metadata={"commit_range": [{"sha": "b" * 40}]})

    await stream_service.upsert_test_run(db, session, {"passed": 2, "failed": 1})
    await db.commit()

    run = (await db.execute(select(RunRow))).scalar_one()
    assert (run.id, run.status, run.total_tests) == (session.id, LaunchStatus.FAILED, 3)


# ── POST /stream/events/batch ────────────────────────────────────────────────


@pytest.fixture
def admitted(factory, fake_redis, monkeypatch):
    """The batch endpoint over real session rows; ``admitted`` lists what reached the evidence store."""
    batches: list[str] = []

    async def persist(*, session_id, run_id, events, batch_id, project_id, session_closed):
        batches.append(run_id)
        return len(events)

    monkeypatch.setattr(stream_service, "get_redis", lambda: fake_redis)
    monkeypatch.setattr(stream_service, "_persist_event_batch", persist)
    use_sessions(monkeypatch, factory)
    return batches


async def _token(redis, session_id) -> str:
    await redis.setex(stream_service.session_token_key("ci-token"), 60, str(session_id))
    return "ci-token"


def _batch(session_id, run_id="nightly-7"):
    return SimpleNamespace(session_id=str(session_id), run_id=run_id, events=[{"event_type": "test_result"}], batch_id="b1")


async def _stored_session(factory, **values) -> uuid.UUID:
    async with factory() as db:
        session = await _session(db, (await _project(db)).id, **values)
        await db.commit()
        return session.id


@pytest.mark.parametrize(
    ("session_id", "run_id", "status"),
    [
        ("5f0c\n", "nightly-7", 422),  # a control character would end up in a Redis key
        (str(uuid.UUID(int=5)), "nightly\x007", 422),
        ("not-a-uuid", "nightly-7", 422),
        (str(uuid.UUID(int=5)), "nightly-7", 404),  # the session's row is gone
    ],
)
async def test_a_batch_for_no_real_session_is_refused_and_stores_nothing(admitted, fake_redis, session_id, run_id, status):
    token = await _token(fake_redis, session_id)

    with pytest.raises(HTTPException) as refused:
        await stream_service.ingest_event_batch(_batch(session_id, run_id), token)

    assert refused.value.status_code == status
    assert admitted == []


async def test_a_batch_naming_another_run_is_a_conflict(admitted, factory, fake_redis):
    session_id = await _stored_session(factory)
    token = await _token(fake_redis, session_id)

    with pytest.raises(stream_service.LiveBatchConflictError):
        await stream_service.ingest_event_batch(_batch(session_id, "someone-elses-run"), token)

    assert admitted == []


async def test_a_start_time_read_without_a_zone_is_read_as_utc(admitted, factory, fake_redis):
    """23 hours old in UTC, so still open. Without a zone its age cannot be worked out at all."""
    session_id = await _stored_session(factory, started_at=datetime.now(timezone.utc) - 23 * HOUR)
    token = await _token(fake_redis, session_id)

    accepted = await stream_service.ingest_event_batch(_batch(session_id), token)

    assert (accepted.accepted, admitted) == (1, [str(session_id)])
    assert await fake_redis.get(stream_service.session_token_key(token))


async def test_an_expired_session_is_refused_even_when_its_token_cannot_be_deleted(
    admitted, factory, fake_redis, monkeypatch,
):
    session_id = await _stored_session(factory, started_at=datetime.now(timezone.utc) - 25 * HOUR)
    token = await _token(fake_redis, session_id)
    monkeypatch.setattr(fake_redis, "delete", AsyncMock(side_effect=ConnectionError("redis is down")))

    with pytest.raises(HTTPException) as refused:
        await stream_service.ingest_event_batch(_batch(session_id), token)

    assert refused.value.status_code == 401 and "24 hours" in refused.value.detail
    assert admitted == []


async def test_a_session_whose_start_time_cannot_be_read_counts_as_expired(admitted, fake_redis, monkeypatch):
    session_id = uuid.uuid4()
    token = await _token(fake_redis, session_id)

    class Lookup:
        async def __aenter__(self):
            return SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(id=session_id, project_id=uuid.uuid4(), run_id="nightly-7")))

        async def __aexit__(self, *_exc):
            return False

    use_sessions(monkeypatch, Lookup)

    with pytest.raises(HTTPException) as refused:
        await stream_service.ingest_event_batch(_batch(session_id), token)

    assert refused.value.status_code == 401
    assert admitted == []


# ── evidence read back from the stream ───────────────────────────────────────


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _event_id(index, session_id="s1", batch_id="b1") -> str:
    return hashlib.sha256(f"{session_id}\0{batch_id}\0{index}".encode()).hexdigest()


def _event(name, **values) -> dict:
    """One event in the form the writer stores: sanitized before it is hashed."""
    return drainer.sanitize_test_result_payload({"event_type": "test_result", "test_name": name, **values})


def _digest(*events) -> str:
    return hashlib.sha256(_canonical(list(events)).encode()).hexdigest()


def _manifest(*events, **tampered) -> dict:
    """A batch record as the writer appends it, then changed by ``tampered``."""
    return {
        "events_json": _canonical([{**event, "run_id": "r1"} for event in events]),
        "event_ids_json": _canonical([_event_id(i) for i in range(len(events))]),
        "event_count": str(len(events)),
        "batch_digest": _digest(*events),
        "session_id": "s1", "batch_id": "b1", "run_id": "r1", "trim_legacy": "1", **tampered,
    }


PAID, REFUNDED = _event("pays", status="PASSED"), _event("refunds", status="FAILED")


def test_a_batch_is_read_back_in_order_with_its_identities():
    record = {key.encode(): value.encode() for key, value in _manifest(PAID, REFUNDED).items()}

    decoded = drainer._decode_stream_entries([("7-0", record)])

    assert [(e["event_index"], e["event_id"], e["payload"]["test_name"]) for e in decoded] == [
        (0, _event_id(0), "pays"), (1, _event_id(1), "refunds"),
    ]
    assert {(e["stream_id"], e["session_id"], e["batch_event_count"], e["legacy_stream_record"]) for e in decoded} == {
        ("7-0", "s1", 2, False),
    }


@pytest.mark.parametrize(
    ("tampered", "reason"),
    [
        ({"events_json": "[{"}, "malformed"),
        ({"event_count": "two"}, "malformed"),
        ({"event_count": "3"}, "count"),
        ({"events_json": "[]", "event_ids_json": "[]", "event_count": "0"}, "count"),
        ({"events_json": '{"a": 1, "b": 2}'}, "count"),
        ({"event_ids_json": _canonical([_event_id(0)])}, "count"),
        # one of the two events is missing and the digest agrees with what is left
        ({"events_json": _canonical([PAID]), "batch_digest": _digest(PAID)}, "count"),
        ({"events_json": '["pays", "refunds"]'}, "object"),
        ({"events_json": _canonical([PAID, {**REFUNDED, "status": "PASSED"}])}, "digest"),
        ({"event_ids_json": _canonical([_event_id(1), _event_id(0)])}, "identity"),
        ({"session_id": "s2"}, "identity"),
    ],
)
def test_a_changed_batch_is_refused_and_never_read_as_results(tampered, reason):
    with pytest.raises(RuntimeError, match=reason):
        drainer._decode_stream_entries([("7-0", _manifest(PAID, REFUNDED, **tampered))])


def _single(**changed) -> dict:
    """One record of the older format: one event per stream entry."""
    return {
        "event_id": _event_id(2), "batch_id": "b1", "session_id": "s1", "event_index": "2", "batch_event_count": "5",
        "event_type": "test_result",
        "payload": json.dumps({"test_name": "pays", "error_message": "password=hunter2"}), **changed,
    }


def test_an_older_one_event_record_is_still_read_and_cleaned():
    [event] = drainer._decode_stream_entries([("9-0", _single())])

    assert (event["event_index"], event["batch_event_count"], event["legacy_stream_record"]) == (2, 5, True)
    assert event["payload"]["test_name"] == "pays"
    assert "hunter2" not in json.dumps(event)


@pytest.mark.parametrize(
    ("changed", "reason"),
    [({"payload": "{"}, "malformed"), ({"event_index": "x"}, "malformed"), ({"event_index": "3"}, "identity")],
)
def test_an_older_record_that_does_not_check_out_is_refused(changed, reason):
    with pytest.raises(RuntimeError, match=reason):
        drainer._decode_stream_entries([("9-0", _single(**changed))])


async def test_a_refused_batch_stays_in_the_stream_and_frees_the_run_for_the_next_try(monkeypatch):
    calls: list[tuple] = []

    class Redis:
        async def set(self, *_a, **_kw):
            return True

        async def exists(self, _key):
            return 1

        async def xgroup_create(self, *_a, **_kw):
            raise ResponseError("BUSYGROUP Consumer Group name already exists")

        async def xautoclaim(self, *_a, **_kw):
            return ["0-0", [("7-0", _manifest(PAID, batch_digest="0" * 64))], []]

        async def xreadgroup(self, *_a, **_kw):
            raise AssertionError("the pending entry must be retried before a newer one is read")

        async def eval(self, script, *_a):
            calls.append(("release",) if script is drainer._LOCK_RELEASE_LUA else ("other", script))

    monkeypatch.setattr(drainer, "get_redis", Redis)

    with pytest.raises(RuntimeError, match="digest"):
        await drainer.drain_run_buffer("r1", str(uuid.uuid4()))

    assert calls == [("release",)]  # no acknowledgement, no delete


# ── POST /ws/events: the per-run session cache ───────────────────────────────


@pytest.fixture
def full_path(monkeypatch):
    """Which way an event went: appended to a known session, or through the path that opens one."""
    went = SimpleNamespace(cached=[], opened=[])

    async def persist(**kw):
        went.cached.append((kw["session_id"], kw["project_id"], kw["events"][0].test_name))

    async def ingest(*, db, project_id, api_key_name, request):
        went.opened.append((project_id, api_key_name, request.events[0].test_name))
        return SimpleNamespace(session_id="session-new")

    monkeypatch.setattr(stream_service, "_persist_event_batch", persist)
    monkeypatch.setattr(stream_service, "ingest_via_api_key", ingest)
    return went


async def _send(db, project_id, **kw):
    return await ws_event_ingest.ingest_one(
        db, project_id=project_id, api_key_name=None, run_id="nightly",
        event={"type": "test_result", "test_name": "pays", "status": "PASSED"}, **kw,
    )


async def test_a_result_of_a_known_run_goes_straight_to_its_session(db, fake_redis, full_path, monkeypatch):
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake_redis)
    mine, other = uuid.uuid4(), uuid.uuid4()
    await fake_redis.set(ws_event_ingest.session_cache_key(mine, "nightly"), "session-1")

    outcome = await _send(db, mine)
    await _send(db, other)  # the same run id in another project is another run

    assert (outcome.session_id, outcome.staged) == ("session-1", False)
    assert full_path.cached == [("session-1", str(mine), "pays")]
    assert [project_id for project_id, *_ in full_path.opened] == [other]


async def test_with_the_cache_down_an_event_takes_the_full_path_under_its_keys_own_name(db, full_path, monkeypatch):
    def down():
        raise ConnectionError("redis is down")

    monkeypatch.setattr("app.db.redis_client.get_redis", down)
    project_id = uuid.uuid4()
    db.add(ApiKey(user_id=uuid.uuid4(), name="nightly pipeline", key_hash=hash_token("sent-by-ci"), key_hint="sent"))
    await db.flush()

    outcome = await _send(db, project_id, api_key="sent-by-ci")
    await _send(db, project_id, api_key="unknown-to-us")
    await _send(db, project_id)

    assert (outcome.session_id, outcome.staged) == ("session-new", True)
    assert full_path.cached == []
    assert full_path.opened == [
        (project_id, "nightly pipeline", "pays"), (project_id, "ws-events", "pays"), (project_id, "ws-events", "pays"),
    ]


# ── removing the old result list after it was moved ──────────────────────────

LIST, STREAM, GROUP = "testlookup:live:testcases:r1", "testlookup:live:evidence:r1", "live-persistence-v1"
PENDING = "testlookup:live:batch_state:r1:pending"


async def _moved(redis=None):
    """A list copied to the evidence stream, delivered to and acknowledged by the consumer: safe to delete."""
    redis = redis or _MemoryRedis(LIST, [json.dumps({"test_name": "pays"})])
    await migrate_redis_list_to_evidence_stream(redis, LIST, STREAM, run_id="r1")
    redis.groups[STREAM] = [{"name": GROUP, "pending": 0, "lag": 0}]
    redis.sets[PENDING] = set()
    return redis


def _remove(redis):
    return remove_drained_legacy_redis_list(redis, LIST, STREAM, group_name=GROUP)


async def _grown(redis):
    redis.lists[LIST].append(json.dumps({"test_name": "arrived late"}))


async def _no_consumer(redis):
    redis.groups[STREAM] = [{"name": "someone-else", "pending": 0, "lag": 0}]


async def _not_delivered(redis):
    redis.groups[STREAM][0]["lag"] = 1


async def _delivery_unknown(redis):
    redis.groups[STREAM][0]["lag"] = None


async def _not_stored(redis):
    redis.sets[PENDING] = {"event-1"}


async def _changed_meanwhile(redis):
    redis.fail_execute_number = redis.execute_count + 1


@pytest.mark.parametrize(
    ("happens", "reason"),
    [
        (_grown, "incomplete"),
        (_no_consumer, "group is missing"),
        (_not_delivered, "fully delivered"),
        (_delivery_unknown, "fully delivered"),
        (_not_stored, "outstanding"),
        (_changed_meanwhile, "changed during"),
    ],
)
async def test_the_old_list_is_kept_while_any_result_in_it_may_not_be_stored(happens, reason):
    redis = await _moved()
    await happens(redis)
    before = list(redis.lists[LIST])

    with pytest.raises(RuntimeError, match=reason):
        await _remove(redis)

    assert redis.lists[LIST] == before


async def test_a_list_that_is_already_gone_only_drops_its_leftover_checkpoint():
    redis = await _moved()
    del redis.lists[LIST]
    assert len(redis.values) == 1

    assert await _remove(redis) == 0

    assert redis.values == {}
    assert STREAM in redis.streams


# ── deleting a run: whose live events go with it ─────────────────────────────


async def test_deleting_a_run_names_every_session_that_produced_it_and_no_other_projects(db):
    mine, other = await _project(db), await _project(db)
    run_id = stream_service.canonical_test_run_uuid("nightly-7")
    older = await _session(db, mine.id, "nightly-7")
    named_by_uuid = await _session(db, mine.id, str(run_id), status="completed")
    await _session(db, mine.id, "nightly-8")
    await _session(db, mine.id, "", status="completed")
    await _session(db, other.id, "nightly-7")

    found = await live_session_ids_for_run(db, project_id=mine.id, run_id=run_id)
    modern = await live_session_ids_for_run(db, project_id=mine.id, run_id=older.id)

    assert found == sorted({str(run_id), str(older.id), str(named_by_uuid.id)})
    assert modern == [str(older.id)]
