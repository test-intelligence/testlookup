"""Operator pages (speed budgets, slow statements, secret providers, ML training) and a project's value rates."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db import redis_client
from app.models.postgres import SecretRef, UserRole, ValueMetricAssumptions
from app.services import observed_performance
from app.services.ml import training_job
from app.services.performance_budgets import LATENCY_BUDGETS
from app.worker import tasks
from tests.conftest import FakeRedis
from tests.regression.test_observed_performance import FakeRedis as HashRedis
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

PERFORMANCE = "/api/v1/performance"
RETRAIN = "/api/v1/settings/ai/ml/retrain"


@pytest.fixture
async def sessions():
    async with database(ValueMetricAssumptions) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


# ── speed budgets and slow statements ────────────────────────────────────────


class _TimingRedis(FakeRedis, HashRedis):
    """The sign-in check reads plain keys, the measurements are hashes and a sorted set."""

    def __init__(self):
        FakeRedis.__init__(self)
        self.h, self.z = {}, {}

    pipeline = HashRedis.pipeline
    expire = HashRedis.expire


@pytest.fixture
def timings(client, monkeypatch):
    """The store every API pod adds its measurements to."""
    observed_performance._drain()  # what other tests timed in this process
    redis = _TimingRedis()
    monkeypatch.setattr(redis_client, "get_redis", lambda: redis)
    return redis


async def test_a_lead_sees_which_budgeted_route_is_too_slow(client, engineer, lead, timings):
    budget = next(b for b in LATENCY_BUDGETS if b.http_handler)
    observed_performance.record_latency(budget.operation, 60_000)
    await observed_performance.flush(timings)

    budgets = await client.get(f"{PERFORMANCE}/budgets", headers=auth(lead))
    seen = await client.get(f"{PERFORMANCE}/observed?window=15m", headers=auth(lead))

    assert {b["operation"]: b["p95_ms"] for b in budgets.json()["latency_budgets"]} == {
        b.operation: b.p95_ms for b in LATENCY_BUDGETS}
    assert (seen.json()["window"], seen.json()["source"]) == ("15m", "in_app")
    assert [(row["operation"], row["count"]) for row in seen.json()["budgets"] if row["breach"]] == [
        (budget.operation, 1)]
    assert (await client.get(f"{PERFORMANCE}/observed?window=2h", headers=auth(lead))).status_code == 422
    assert [(await client.get(f"{PERFORMANCE}/{page}", headers=auth(engineer))).status_code
            for page in ("budgets", "observed")] == [403, 403]


async def test_slow_statements_are_shown_to_an_administrator_without_their_values(client, lead, admin, timings):
    for name, elapsed in (("fast@example.com", 900.0), ("slow@example.com", 4000.0)):
        observed_performance.record_slow_query(f"SELECT id FROM users WHERE email = '{name}'", elapsed)
    observed_performance.record_slow_query("SELECT 1 FROM projects", 6000.0)
    await observed_performance.flush(timings)

    shown = await client.get(f"{PERFORMANCE}/slow-queries", headers=auth(admin))
    first = await client.get(f"{PERFORMANCE}/slow-queries?limit=1", headers=auth(admin))

    assert [(row["sql"], row["count"], row["max_ms"]) for row in shown.json()["items"]] == [
        ("SELECT ? FROM projects", 1, 6000.0), ("SELECT id FROM users WHERE email = ?", 2, 4000.0)]
    assert (len(first.json()["items"]), first.json()["total"]) == (1, 2)
    assert (await client.get(f"{PERFORMANCE}/slow-queries", headers=auth(lead))).status_code == 403


# ── secret providers ─────────────────────────────────────────────────────────


async def test_secret_providers_count_the_references_still_in_use(client, sessions, lead, admin, monkeypatch):
    monkeypatch.setattr(settings, "SECRET_PROVIDER_VAULT_ADDR", "")
    for number, (provider, rotation) in enumerate(
            (("vault", "active"), ("vault", "rotating"), ("vault", "expired"), ("db", "active"))):
        await save(sessions, SecretRef(
            id=uuid.uuid4(), scope="smtp", key_name=f"key-{number}", provider=provider, rotation_status=rotation))

    answer = await client.get("/api/v1/settings/secret-providers", headers=auth(admin))

    (vault,) = answer.json()["providers"]
    assert (vault["name"], vault["configured"], vault["healthy"], vault["references"]) == ("vault", False, False, 2)
    assert (await client.get("/api/v1/settings/secret-providers", headers=auth(lead))).status_code == 403


# ── "Train now" ──────────────────────────────────────────────────────────────


class _Lock(FakeRedis):
    """The training lock, taken by somebody else between our look and our SET NX."""

    def __init__(self, *reads, taken=True):
        super().__init__()
        self.reads, self.taken = list(reads), taken

    async def get(self, key):
        return self.reads.pop(0) if key == training_job.LOCK_KEY else await super().get(key)

    async def set(self, key, *args, **kwargs):
        if key != training_job.LOCK_KEY:
            return await super().set(key, *args, **kwargs)
        return None if self.taken else True

    async def eval(self, *_args):
        raise ConnectionError("redis went away")


@pytest.fixture
def queued(monkeypatch):
    async def _enough_samples(_db):
        return None

    presses = []
    monkeypatch.setattr(training_job, "retrain_refusal", _enough_samples)
    monkeypatch.setattr(tasks.train_ml_classifier, "apply_async", lambda **kwargs: presses.append(kwargs))
    return presses


async def test_the_press_that_loses_the_race_joins_the_winners_training(client, admin, queued, monkeypatch):
    winner = json.dumps({"task_id": "job-1", "queued_at": "2026-11-03T09:00:00+00:00", "triggered_by": "user:ann"})
    monkeypatch.setattr(redis_client, "get_redis", lambda: lock)

    lock = _Lock(None, winner)
    joined = await client.post(RETRAIN, headers=auth(admin))
    lock = _Lock(None, None)  # taken, and already free again: nobody can say which job runs
    unknown = await client.post(RETRAIN, headers=auth(admin))

    assert (joined.status_code, joined.json()) == (
        202, {"task_id": "job-1", "state": "queued", "already_running": True})
    assert (unknown.status_code, unknown.json()["detail"]) == (503, "Training queue unavailable")
    assert queued == []


async def test_training_is_503_when_neither_the_queue_nor_the_lock_store_answers(client, admin, queued, monkeypatch):
    def _broker_down(**_kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(redis_client, "get_redis", lambda: _Lock(None, taken=False))
    monkeypatch.setattr(tasks.train_ml_classifier, "apply_async", _broker_down)

    answer = await client.post(RETRAIN, headers=auth(admin))

    assert (answer.status_code, answer.json()["detail"]) == (503, "Training queue unavailable")


# ── the rates behind "hours saved" ───────────────────────────────────────────


def _rates(project):
    return f"/api/v1/projects/{project.id}/value-metrics/assumptions"


async def _stored(sessions):
    async with sessions() as db:
        return [(row.triage_minutes_per_failure, row.blocked_run_wait_minutes, row.updated_by_user_id)
                for row in (await db.execute(select(ValueMetricAssumptions))).scalars()]


async def test_a_lead_sets_one_rate_and_the_others_keep_their_value(client, sessions, project, viewer, lead):
    method = (await client.get("/api/v1/value-metrics/methodology", headers=auth(viewer))).json()
    before = (await client.get(_rates(project), headers=auth(viewer))).json()

    first = await client.put(_rates(project), json={"triage_minutes_per_failure": 12.5}, headers=auth(lead))
    second = await client.put(_rates(project), json={"blocked_run_wait_minutes": 45}, headers=auth(lead))
    after = (await client.get(_rates(project), headers=auth(viewer))).json()

    assert before == {**method["defaults"], "source": "default"}
    assert first.json() == {**method["defaults"], "triage_minutes_per_failure": 12.5, "source": "custom"}
    assert after == second.json() == {**first.json(), "blocked_run_wait_minutes": 45}
    assert await _stored(sessions) == [(12.5, 45, lead.id)]


async def test_rates_are_set_within_bounds_by_a_lead_of_the_project(client, sessions, project, engineer, lead):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    body = {"triage_minutes_per_failure": 5}

    refused = [(await client.put(_rates(project), json=body, headers=auth(person))).status_code
               for person in (engineer, outsider)]
    out_of_bounds = [(await client.put(_rates(project), json={"defect_filing_minutes": minutes},
                                       headers=auth(lead))).status_code for minutes in (0, 480.5)]

    assert (refused, out_of_bounds) == ([403, 403], [422, 422])
    assert (await client.get(_rates(project), headers=auth(outsider))).status_code == 403
    assert await _stored(sessions) == []
