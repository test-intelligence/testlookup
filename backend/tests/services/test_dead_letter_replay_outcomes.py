"""Replaying a dead letter: what reaches the broker, and what is left behind when a step fails.

The entry is the only copy of the failed work. A replay may therefore lose neither the entry (when
nothing was dispatched) nor the claim (when something was): the first drops work, the second sends it twice.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services import ingestion_dlq as dlq
from tests.worker_task_fakes import LockRedis

ENTRY = "1720000000000-0"
CLAIM = f"testlookup:dlq:replay:{ENTRY}"
ARGUMENTS = {"test_run_id": "run-1", "project_id": "project-1", "rerun_of": None}


def celery_entry(**changes: str) -> dict[str, str]:
    fields = {
        "source": "celery", "task_name": "app.worker.tasks.run_agent_pipeline", "task_id": "old-task",
        "kwargs": json.dumps(ARGUMENTS), "error": "RuntimeError: failed",
    }
    return {**fields, **changes}


class StreamRedis(LockRedis):
    """``LockRedis`` plus a dead-letter stream. ``down`` names the commands that cannot be served."""

    def __init__(self, fields: dict | None = None, down: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.entries = {} if fields is None else {ENTRY: fields}
        self.down = set(down)

    def _serve(self, command: str) -> None:
        if command in self.down:
            raise ConnectionError(f"{command} refused")

    async def set(self, *args, **kwargs):
        self._serve("set")
        return await super().set(*args, **kwargs)

    async def delete(self, *keys):
        self._serve("delete")
        return await super().delete(*keys)

    async def hgetall(self, _key):  # nobody dismissed anything
        return {}

    async def xrange(self, _stream, *, min, max, count):  # noqa: A002 - redis-py's own names
        self._serve("xrange")
        return [(key, value) for key, value in self.entries.items() if min <= key <= max][:count]

    async def xdel(self, _stream, entry_id):
        self._serve("xdel")
        return int(self.entries.pop(entry_id, None) is not None)


@pytest.fixture
def broker(monkeypatch):
    """The tasks Celery accepted, as ``(name, kwargs)``; set ``broker.error`` to refuse them."""
    state = SimpleNamespace(sent=[], error=None)

    def send_task(name, kwargs):
        if state.error is not None:
            raise state.error
        state.sent.append((name, kwargs))
        return SimpleNamespace(id=f"replacement-{len(state.sent)}")

    monkeypatch.setattr("app.worker.celery_app.celery_app", SimpleNamespace(send_task=send_task))
    return state


def use(monkeypatch, redis: StreamRedis) -> StreamRedis:
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    return redis


@pytest.mark.parametrize("as_bytes", [False, True], ids=["text", "bytes"])
async def test_a_replay_sends_the_original_arguments_then_removes_the_entry(monkeypatch, broker, as_bytes):
    fields = celery_entry()
    if as_bytes:  # a client without decode_responses
        fields = {key.encode(): value.encode() for key, value in fields.items()}
    redis = use(monkeypatch, StreamRedis(fields))

    result = await dlq.replay_stream_failure(ENTRY)

    assert broker.sent == [("app.worker.tasks.run_agent_pipeline", ARGUMENTS)]
    assert result == {
        "accepted": True, "entry_id": ENTRY,
        "task_name": "app.worker.tasks.run_agent_pipeline", "task_id": "replacement-1",
    }
    assert redis.entries == {}
    assert redis.data == {}, "the claim outlived a finished replay"


@pytest.mark.parametrize("entry_id", ["", "*", "1720000000000", "1720000000000-", "1-0 ", "1-0\n", "-", "a-0"])
async def test_an_id_that_is_not_a_stream_id_is_not_found(monkeypatch, broker, entry_id):
    """``-``/``+`` are range bounds to Redis: passed on, they would select somebody else's entry."""
    redis = use(monkeypatch, StreamRedis(celery_entry()))

    with pytest.raises(dlq.DLQEntryNotFound):
        await dlq.replay_stream_failure(entry_id)

    assert broker.sent == [] and ENTRY in redis.entries
    assert redis.ttl == {}, "an unchecked id became part of a Redis key"


async def test_an_entry_that_is_gone_is_not_found_and_its_claim_is_released(monkeypatch, broker):
    redis = use(monkeypatch, StreamRedis(None))

    with pytest.raises(dlq.DLQEntryNotFound):
        await dlq.replay_stream_failure(ENTRY)

    assert broker.sent == [] and redis.data == {}


async def test_a_second_operator_is_refused_and_does_not_free_the_first_ones_claim(monkeypatch, broker):
    redis = use(monkeypatch, StreamRedis(celery_entry()))
    redis.data[CLAIM] = "1"

    with pytest.raises(dlq.DLQReplayInProgress):
        await dlq.replay_stream_failure(ENTRY)

    assert broker.sent == []
    assert CLAIM in redis.data, "the refused call released a claim it never held"


@pytest.mark.parametrize(
    "changes",
    [
        {"source": "live_stream"},
        {"task_name": "app.worker.tasks.purge_expired_data"},
        {"task_name": ""},
        {"kwargs": "{not json"},
        {"kwargs": ""},
        {"kwargs": '["run-1"]'},
    ],
    ids=["a live event", "a task off the list", "no task", "broken json", "no arguments", "a json list"],
)
async def test_an_entry_we_cannot_replay_is_refused_and_kept(monkeypatch, broker, changes):
    redis = use(monkeypatch, StreamRedis(celery_entry(**changes)))

    with pytest.raises(dlq.DLQReplayRefused):
        await dlq.replay_stream_failure(ENTRY)

    assert broker.sent == [] and ENTRY in redis.entries
    assert redis.data == {}, "the next attempt would answer 'already in progress' instead of 'refused'"


async def test_a_broker_failure_keeps_the_entry_and_lets_the_operator_try_again(monkeypatch, broker):
    redis = use(monkeypatch, StreamRedis(celery_entry()))
    broker.error = ConnectionError("broker down")
    with pytest.raises(dlq.DLQUnavailable, match="broker down"):
        await dlq.replay_stream_failure(ENTRY)
    assert ENTRY in redis.entries

    broker.error = None
    assert (await dlq.replay_stream_failure(ENTRY))["accepted"] is True
    assert len(broker.sent) == 1


async def test_a_dispatched_task_is_not_sent_twice_when_its_entry_cannot_be_removed(monkeypatch, broker):
    redis = use(monkeypatch, StreamRedis(celery_entry(), down=("xdel",)))

    with pytest.raises(dlq.DLQUnavailable):
        await dlq.replay_stream_failure(ENTRY)
    with pytest.raises(dlq.DLQReplayInProgress):
        await dlq.replay_stream_failure(ENTRY)

    assert len(broker.sent) == 1
    assert redis.ttl[CLAIM] == 60, "the claim must run out by itself, or the entry can never be replayed again"


@pytest.mark.parametrize("command", ["set", "xrange"])
async def test_a_store_we_cannot_reach_is_unavailable_not_missing(monkeypatch, broker, command):
    redis = use(monkeypatch, StreamRedis(celery_entry(), down=(command,)))

    with pytest.raises(dlq.DLQUnavailable):
        await dlq.replay_stream_failure(ENTRY)

    assert broker.sent == [] and redis.data == {}


async def test_an_accepted_replay_is_reported_even_if_the_claim_cannot_be_released(monkeypatch, broker):
    use(monkeypatch, StreamRedis(celery_entry(), down=("delete",)))

    assert (await dlq.replay_stream_failure(ENTRY))["task_id"] == "replacement-1"
