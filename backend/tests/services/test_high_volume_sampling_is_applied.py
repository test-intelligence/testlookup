"""How many test rows of a live run are kept when its project is flagged as high volume.

``docs/operations/configuration.md`` promises one row in ``HIGH_VOLUME_SAMPLE_EVERY_N`` and exact totals. Real: the drainer,
which stores the results of every live session, on the doubles of ``tests/test_live_session_drainer.py``. Who is flagged is
covered by ``tests/test_high_volume_detector.py``.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.config import settings
from app.services.live_session_drainer import drain_run_buffer
from tests.test_live_session_drainer import _FakeRedis, _FakeSession, _make_event, _patch_targets


async def kept(monkeypatch: Any, *, flagged: bool, every: int) -> int:
    """The number of rows stored for a session of twelve tests."""
    async def is_high_volume(_project_id: str) -> bool:
        return flagged

    async def quiet(_project_id: Any) -> None:
        return None

    session = _FakeSession()
    monkeypatch.setattr(settings, "HIGH_VOLUME_SAMPLE_EVERY_N", every)
    monkeypatch.setattr("app.services.high_volume_detector.is_high_volume", is_high_volume)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", quiet)
    _patch_targets(monkeypatch, _FakeRedis(buffer_entries=[_make_event(f"test_{n}") for n in range(12)]), session,
                   state={"passed": 12, "total": 12})
    await drain_run_buffer(run_id="nightly-7", project_id=str(uuid.uuid4()), build_number="b1")
    [run] = session.added
    assert (run.total_tests, run.passed_tests) == (12, 12), "the totals stay exact"
    return sum(len(rows) for kind, rows in session.executes if kind == "insert" and "test_fingerprint" in rows[0])


@pytest.mark.parametrize(("flagged", "every"), [(False, 3), (True, 1)], ids=["not flagged", "sampling switched off"])
async def test_every_result_is_kept_while_sampling_does_not_apply(flagged, every, monkeypatch):
    assert await kept(monkeypatch, flagged=flagged, every=every) == 12


@pytest.mark.xfail(strict=True, reason=(
    "BUG: only persist_live_session samples (tasks.py:1004-1011), and since the drainer stores the results (#1040) it has none left to "
    "sample: a flagged project keeps every row, and HIGH_VOLUME_SAMPLE_EVERY_N and an operator's override do nothing"))
async def test_a_flagged_project_keeps_one_result_in_n(monkeypatch):
    assert await kept(monkeypatch, flagged=True, every=3) == 4
