"""Sampling of a busy project: an operator overrules the detector, and a lost cache never stops ingestion."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.services import high_volume_detector as detector


class Cache:
    """Values that expire on a clock the test moves; ``down`` makes every call fail."""

    def __init__(self) -> None:
        self.values, self.seconds, self.down = {}, 0, False

    async def get(self, key):
        if self.down:
            raise ConnectionError("the cache is down")
        value, ends = self.values.get(key, (None, 0))
        return value if self.seconds < ends else None

    async def setex(self, key, lifetime, value):
        self.values[key] = (value, self.seconds + lifetime)

    async def delete(self, key):
        self.values.pop(key, None)

    async def incrby(self, key, count):
        raise ConnectionError("the cache is down")


@pytest.fixture
async def cache(monkeypatch):
    """The detector has flagged the project "busy" and nothing else."""
    held = Cache()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: held)
    monkeypatch.setattr(settings, "HIGH_VOLUME_AUTO_DETECT_ENABLED", True)
    await held.setex(detector._FLAG_KEY.format(project_id="busy"), 10_000, "1")
    return held


async def sampled(*projects) -> list[bool]:
    return [await detector.is_high_volume(project) for project in projects]


async def test_the_operator_wins_over_the_detector_until_the_override_is_cleared(cache):
    assert await sampled("busy", "quiet", "other") == [True, False, False]

    await detector.set_operator_override("busy", force_on=False)
    await detector.set_operator_override("quiet", force_on=True)
    assert await sampled("busy", "quiet", "other") == [False, True, False]

    for project in ("busy", "quiet"):
        await detector.set_operator_override(project, force_on=None)
    assert await sampled("busy", "quiet", "other") == [True, False, False]


async def test_a_forgotten_override_ends_after_ten_minutes(cache):
    await detector.set_operator_override("busy", force_on=False)
    cache.seconds = 599
    assert await sampled("busy") == [False]
    cache.seconds = 600
    assert await sampled("busy") == [True]


async def test_nothing_is_sampled_while_the_feature_is_off(cache, monkeypatch):
    await detector.set_operator_override("quiet", force_on=True)
    monkeypatch.setattr(settings, "HIGH_VOLUME_AUTO_DETECT_ENABLED", False)
    assert await sampled("busy", "quiet") == [False, False]


async def test_events_are_accepted_when_they_cannot_be_counted(cache):
    cache.down = True
    await detector.record_test_events("busy", 50)
    assert await sampled("busy") == [False], "results are kept whole while nobody can tell"
