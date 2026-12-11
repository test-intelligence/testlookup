"""Live-event redaction does not run on the event loop.

Redaction is regular-expression work over text the uploader controls. Run on
the loop, one slow payload holds up every other request the process is
serving. The upload route already moved it to a worker thread; the stream
producer and the session-close archive had not.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.schemas import LIVE_EVENT_TEXT_MAX_CHARS, LiveEvent
from app.streams import producer


class _Pipe:
    def __init__(self):
        self.added = []

    def xadd(self, *args, **kwargs):
        self.added.append((args, kwargs))

    async def execute(self):
        return ["1-0"] * len(self.added)


def _recording_sanitiser(monkeypatch, seen: list[int]):
    real = producer.sanitize_test_result_payload

    def _spy(payload):
        seen.append(threading.get_ident())
        return real(payload)

    monkeypatch.setattr(producer, "sanitize_test_result_payload", _spy)


@pytest.mark.asyncio
async def test_a_single_published_event_is_redacted_on_a_worker_thread(monkeypatch):
    seen: list[int] = []
    _recording_sanitiser(monkeypatch, seen)
    redis = SimpleNamespace(xadd=AsyncMock(return_value="1-0"))
    monkeypatch.setattr(producer, "get_redis", lambda: redis)

    await producer.publish_live_event("run-1", {"type": "test_result", "test_name": "t"})

    assert seen and all(ident != threading.get_ident() for ident in seen)
    redis.xadd.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_published_batch_is_redacted_on_a_worker_thread_in_order(monkeypatch):
    seen: list[int] = []
    _recording_sanitiser(monkeypatch, seen)
    pipe = _Pipe()
    redis = SimpleNamespace(pipeline=lambda: pipe, xlen=AsyncMock(return_value=0))
    monkeypatch.setattr(producer, "get_redis", lambda: redis)

    events = [{"event_type": "test_result", "test_name": f"t{index}"} for index in range(3)]
    accepted = await producer.publish_event_batch("session-1", "run-1", events)

    assert accepted == 3
    assert len(seen) == 3 and all(ident != threading.get_ident() for ident in seen)
    assert [f"t{index}" in added[0][1]["payload"] for index, added in enumerate(pipe.added)] == [True] * 3


def test_an_over_long_failure_text_keeps_its_start():
    head = "AssertionError: expected 200, got 500\n"
    event = LiveEvent(
        event_type="test_result", test_name="t", status="FAILED",
        error_message=head + "x" * (LIVE_EVENT_TEXT_MAX_CHARS * 2), stack_trace="short",
    )
    assert len(event.error_message) == LIVE_EVENT_TEXT_MAX_CHARS
    assert event.error_message.startswith(head)
    assert event.stack_trace == "short"
