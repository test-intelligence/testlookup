"""The run-detail page's read of undrained live events redacts on a worker thread.

``runs_service._live_buffer_rows`` serves ``GET /runs/{id}/tests`` while a
live run's events are still in Redis. It passes every event through the
ingestion sanitiser, which is regular-expression work over text a CI job
chose, and a run may hold tens of thousands of events. Done inline in the
coroutine, that work held the event loop, so one large run's page delayed
every other request on the same worker. The publish and archive paths already
hand the work to a thread; this read now does too.
"""
from __future__ import annotations

import json
import threading
import uuid
from unittest.mock import AsyncMock, patch

import pytest

import app.services.ingestion_sanitization as sanitization
from app.services.runs_service import _live_buffer_rows

RUN_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


def _event(name: str, **extra) -> dict:
    return {"test_name": name, "class_name": "com.example.Tests", "status": "PASSED", **extra}


def _redis(*, stream=(), legacy=()):
    redis = AsyncMock()
    redis.xrange = AsyncMock(return_value=list(stream))
    redis.lrange = AsyncMock(return_value=list(legacy))
    return redis


def _batch(events: list[dict]) -> tuple[str, dict]:
    return ("1-0", {
        "events_json": json.dumps(events),
        "event_ids_json": json.dumps([f"e{i}" for i in range(len(events))]),
        "event_count": str(len(events)),
    })


async def _rows_and_threads(redis):
    seen: list[int] = []
    real = sanitization.sanitize_test_result_payload

    def recording(payload):
        seen.append(threading.get_ident())
        return real(payload)

    with patch("app.db.redis_client.get_redis", return_value=redis), \
         patch.object(sanitization, "sanitize_test_result_payload", recording):
        rows = await _live_buffer_rows(RUN_ID)
    return rows, seen


@pytest.mark.asyncio
async def test_stream_batches_are_redacted_on_a_worker_thread():
    rows, threads = await _rows_and_threads(_redis(stream=[_batch([_event("a"), _event("b")])]))
    assert sorted(row["test_name"] for row in rows) == ["a", "b"]
    assert len(threads) == 2 and threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_the_older_list_is_redacted_on_a_worker_thread():
    legacy = [json.dumps(_event("a")), "not json", json.dumps(_event("b"))]
    rows, threads = await _rows_and_threads(_redis(legacy=legacy))
    assert sorted(row["test_name"] for row in rows) == ["a", "b"]
    assert len(threads) == 2 and threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_what_the_page_shows_is_still_redacted():
    secret = "AKIAIOSFODNN7EXAMPLE"
    rows, _ = await _rows_and_threads(
        _redis(stream=[_batch([_event("login", status="FAILED", error_message=f"key {secret} rejected")])])
    )
    assert secret not in json.dumps(rows, default=str)


@pytest.mark.asyncio
async def test_an_empty_buffer_still_reads_as_no_buffer():
    rows, threads = await _rows_and_threads(_redis())
    assert rows is None and threads == []
