"""``POST /ws/events/{run_id}`` refuses a typing mistake, as the JSON batch does (issue 1018)."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.db.postgres import get_db
from app.models.schemas import IngestTestResult, LiveEvent
from app.routers import live
from app.services import ws_event_ingest

pytestmark = pytest.mark.regression
PROJECT = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def send(monkeypatch):
    """The route with its stores replaced; ``admitted`` is what reached the ingest path."""
    admitted: list[dict] = []

    async def nothing(*_args, **_kwargs):
        return None

    async def project_key(*_args, **_kwargs):
        return SimpleNamespace(project_id=PROJECT, api_key_name="ci")

    async def owner(*_args, **_kwargs):
        return PROJECT

    async def ingest(_db, *, event, **_kwargs):
        admitted.append(event)
        return ws_event_ingest.WsIngestOutcome(session_id="s-1")

    class Audit:
        def __getitem__(self, _name):
            return SimpleNamespace(insert_one=nothing)

    async def database():
        yield SimpleNamespace(commit=nothing)

    monkeypatch.setattr("app.services.ingestion_backpressure.enforce_redis_memory_backpressure", nothing)
    monkeypatch.setattr("app.services.ingestion_rate_limit.enforce_live_event_rate_limit", nothing)
    monkeypatch.setattr("app.services.live_event_authz.remember_run_project", owner)
    monkeypatch.setattr("app.services.live_event_authz.resolve_run_project", owner)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", Audit)
    monkeypatch.setattr(ws_event_ingest, "ingest_one", ingest)
    monkeypatch.setattr(live, "get_live_event_api_key_context", project_key)
    app = FastAPI()
    app.include_router(live.router)
    app.dependency_overrides[get_db] = database
    client = TestClient(app)
    path = next(route.path for route in live.router.routes if route.path.endswith("/events/{run_id}"))
    return SimpleNamespace(
        admitted=admitted, post=lambda event: client.post(path.format(run_id="r-1"), json=event, headers={"X-API-Key": "k"}))


@pytest.mark.parametrize("event", [
    {"type": "test_result", "test_name": "t", "status": "EXPLODED", "duration_ms": 1},
    {"type": "test_result", "test_name": "t", "status": "UNKNOWN"},
    {"type": "test_result", "test_name": "t"},
    {"test_name": "t", "status": "FAIL"},
])
def test_a_result_without_a_known_status_is_refused_and_told_which_exist(send, event):
    answer = send.post(event)
    assert answer.status_code == 422 and not send.admitted
    assert "PASSED, FAILED, SKIPPED, BROKEN" in answer.json()["detail"]
    assert "EXPLODED" not in answer.text  # the caller's text is not echoed


@pytest.mark.parametrize("kind", ["nonsense", "TEST_RESULT", 7, ["test_result"]])
def test_an_event_of_an_unknown_type_is_refused(send, kind):
    answer = send.post({"type": kind, "status": "PASSED"})
    assert answer.status_code == 422 and not send.admitted
    assert "run_start" in answer.json()["detail"]


@pytest.mark.parametrize("event", [
    {"type": "run_start", "build_number": "1"}, {"type": "run_complete"}, {"type": "live_heartbeat"},
    {"type": "test_start", "test_name": "t"}, {"type": "log"}, {"type": "metric"},
    *({"type": "test_result", "test_name": "t", "status": status} for status in ("PASSED", "failed", "Skipped", "BROKEN")),
    {"test_name": "t", "status": "PASSED"},
])
def test_the_documented_events_are_still_accepted(send, event):
    assert send.post(event).status_code == 202
    assert len(send.admitted) == 1


def test_the_rules_are_the_ones_of_the_other_two_ways_in():
    pattern = IngestTestResult.model_json_schema()["properties"]["status"]["pattern"]
    assert pattern == f"^({'|'.join(live.LIVE_RESULT_STATUSES)})$"
    described = LiveEvent.model_fields["event_type"].description or ""
    assert described.split(".")[0].split(" | ") == list(live.LIVE_EVENT_TYPES)
