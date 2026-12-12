"""A MinIO notification that is delivered twice is ingested once.

The webhook queued an ingestion for every delivery. MinIO delivers at least
once, and whoever holds the webhook secret could repeat a captured
notification, so one upload could be ingested many times over.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.routers import webhooks
from app.services.minio_sentinel import SENTINEL_NAME

KEY = f"project-a/runs/42/{SENTINEL_NAME}"


class _Redis:
    def __init__(self):
        self.keys: dict[str, int] = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = ex
        return True


def _notification(key: str = KEY, *, etag: str | None = "abc123", sequencer: str | None = "0001") -> dict:
    obj: dict = {"key": key.replace("/", "%2F")}
    if etag is not None:
        obj["eTag"] = etag
    if sequencer is not None:
        obj["sequencer"] = sequencer
    return {"EventName": "s3:ObjectCreated:Put", "Key": f"bucket/{key}", "Records": [{"s3": {"object": obj}}]}


@pytest.fixture
def wired(monkeypatch):
    queued: list[dict] = []

    def delay(**kwargs):
        queued.append(kwargs)
        return SimpleNamespace(id=f"task-{len(queued)}")

    monkeypatch.setattr(webhooks.ingest_test_run, "delay", delay)
    redis = _Redis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    return queued, redis


def _deliver(body: dict) -> dict:
    async def _json():
        return body

    return asyncio.run(webhooks.minio_webhook(SimpleNamespace(json=_json), background_tasks=None))


def test_the_same_delivery_twice_queues_one_ingestion(wired):
    queued, redis = wired

    first, second = _deliver(_notification()), _deliver(_notification())

    assert first["status"] == "queued" and len(queued) == 1
    assert second == {"status": "ignored", "reason": "duplicate_delivery"}
    (ttl,) = redis.keys.values()
    assert ttl == webhooks.REPLAY_WINDOW_SECONDS
    (stored,) = redis.keys
    assert "project-a" not in stored and "abc123" not in stored, "the key holds a digest, not the object name"


def test_a_new_upload_of_the_same_build_is_ingested_again(wired):
    queued, _ = wired
    _deliver(_notification(etag="abc123", sequencer="0001"))
    again = _deliver(_notification(etag="def456", sequencer="0002"))
    assert again["status"] == "queued" and len(queued) == 2


def test_another_run_is_not_mistaken_for_a_replay(wired):
    queued, _ = wired
    _deliver(_notification())
    other = _deliver(_notification(f"project-a/runs/43/{SENTINEL_NAME}"))
    assert other["status"] == "queued" and len(queued) == 2


def test_a_delivery_that_names_no_version_is_always_ingested(wired):
    """Nothing tells a replay from a new upload, so the upload wins."""
    queued, redis = wired
    for _ in range(2):
        assert _deliver(_notification(etag=None, sequencer=None))["status"] == "queued"
    assert len(queued) == 2 and redis.keys == {}


def test_an_unreachable_store_never_loses_an_upload(wired, monkeypatch):
    queued, _ = wired

    def down():
        raise ConnectionError("no redis")

    monkeypatch.setattr("app.db.redis_client.get_redis", down)
    for _ in range(2):
        assert _deliver(_notification())["status"] == "queued"
    assert len(queued) == 2


def test_only_a_sentinel_is_remembered(wired):
    _, redis = wired
    assert _deliver(_notification("project-a/runs/42/results.xml"))["reason"] == "not_sentinel"
    assert redis.keys == {}
