"""What an operator reads and starts: health dashboards, maintenance triggers, dead letters, deleted projects' storage.

These answers are read while something is already wrong. A failed probe must say which dependency failed, a task the
broker refused must never read as queued, and each repair must leave an audit row that names who started it.
"""
from __future__ import annotations

import asyncio
import fnmatch
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    AccessAuditLog,
    BitbucketIntegration,
    ChangeRequestSettings,
    GitHubIntegration,
    GitLabIntegration,
    InstanceRetentionPolicy,
    IntegrationHealthCheck,
    IntegrationProbeResult,
    ProjectLlmUsage,
    ProjectRetentionPolicy,
    RunDownstreamOutbox,
    SettingsAuditLog,
    SuiteMembershipParityRun,
    TestRun as RunRow,
    UserRole,
    WebhookSubscription,
)
from app.routers import admin_dlq, debug, health
from app.services import (
    ingestion_dlq,
    ingestion_rate_limit as limiter,
    integration_probe_service as probes,
    storage_accounting_service as accounting,
)
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

MAINTENANCE = "/api/v1/admin/maintenance"
REQUEUE = f"{MAINTENANCE}/outbox/requeue"
NOW = datetime(2026, 5, 4, 12, 0, tzinfo=timezone.utc)


class _Redis:
    """The shared fake with the commands the health routes use; its rate counters are named by the real limiter."""

    def __init__(self, fake):
        self._fake = fake
        self.used, self.limit, self.failed, self.rejected = 0, 0, 0, None
        self.ingests: dict[str, object] = {}
        self.live: list[str] = []
        self.down: Exception | None = None

    def __getattr__(self, name):
        return getattr(self._fake, name)

    async def ping(self):
        if self.down:
            raise self.down
        return True

    async def info(self, section):
        assert section == "memory"
        return {"used_memory": self.used, "maxmemory": self.limit}

    async def hgetall(self, _key):
        return {}

    async def llen(self, _key):
        return self.failed

    def _counters(self, minute):
        datetime.strptime(minute, "%Y%m%dT%H%M")  # the limiter's minute; any other format reads no counter
        return {limiter._KEY_PREFIX.format(project_id=p, minute_bucket=minute): n for p, n in self.ingests.items()}

    async def scan_iter(self, match, count):
        assert count > 0
        keys = [f"testlookup:live:state:{run}" for run in self.live]
        if not match.endswith("*"):
            keys += self._counters(match.rsplit(":", 1)[1])
        for key in keys:
            if fnmatch.fnmatch(key, match):
                yield key

    async def get(self, key):
        minute = key.rsplit(":", 1)[-1]
        if key.startswith("testlookup:rate:"):
            if key == limiter._REJECT_KEY_PREFIX.format(minute_bucket=minute):
                return self.rejected
            value = self._counters(minute)[key]
            if isinstance(value, Exception):
                raise value
            return value
        return await self._fake.get(key)


class _Broker:
    """A Celery task of which only the hand-over to the broker is replaced."""

    def __init__(self, error=None):
        self.error, self.calls = error, []

    def apply_async(self, kwargs=None, **options):
        self.calls.append(kwargs or {})
        if self.error:
            raise self.error
        return SimpleNamespace(id="task-77")


@pytest.fixture
async def sessions():
    async with database(
        RunRow, RunDownstreamOutbox, SuiteMembershipParityRun, ProjectRetentionPolicy, InstanceRetentionPolicy,
        IntegrationHealthCheck, IntegrationProbeResult, GitHubIntegration, GitLabIntegration, WebhookSubscription,
        BitbucketIntegration, ChangeRequestSettings, ProjectLlmUsage,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def redis(client, fake_redis, monkeypatch):
    fake = _Redis(fake_redis)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    return fake


@pytest.fixture
async def admin_user(sessions):
    return await make_user(sessions, UserRole.ADMIN)


@pytest.fixture
def admin(admin_user):
    return auth(admin_user)


@pytest.fixture
async def viewer(sessions):
    return auth(await make_user(sessions, UserRole.VIEWER))


async def _rows(sessions, model):
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


# ── /health: which dependency is down ────────────────────────────────────────


@pytest.fixture
def world(client, redis, monkeypatch):
    """Mongo, the object store, ChromaDB and Ollama as the probes see them; every one of them answers."""
    state = SimpleNamespace(down=None, http={}, hang=None)

    class _Mongo:
        async def command(self, name):
            assert name == "ping"
            if state.down:
                raise state.down
            return {"ok": 1.0}

    class _Http:
        async def get(self, url, timeout):
            if state.hang and state.hang in url:
                await asyncio.Event().wait()
            return httpx.Response(next((code for part, code in state.http.items() if part in url), 200))

    async def _storage_config(use_cache=True):
        return {"minio_endpoint": "store:9000", "minio_use_ssl": False, "chroma_host": "vectors", "chroma_port": 8000}

    async def _ollama(_url, timeout):
        return {"reachable": True, "models": ["small"], "error": None}

    monkeypatch.setattr("app.db.mongo.get_mongo_db", _Mongo)
    monkeypatch.setattr("app.core.http_client.get_http_client", _Http)
    monkeypatch.setattr("app.services.storage_config_service.get_effective_storage_config", _storage_config)
    monkeypatch.setattr("app.services.model_status_service.probe_ollama", _ollama)
    return state


@pytest.mark.parametrize("store", ["mongo", "redis"])
async def test_the_pod_is_ready_when_its_three_stores_answer_and_names_the_one_that_does_not(client, world, redis, store):
    up = await client.get("/health/ready")
    (redis if store == "redis" else world).down = ConnectionError("store://user@host refused")
    down = await client.get("/health/ready")

    ok = {"status": "ok"}
    assert (up.status_code, up.json()["status"]) == (200, "ready")
    assert up.json()["checks"] == {"postgres": ok, "mongo": ok, "redis": ok}
    assert (down.status_code, down.json()["status"]) == (503, "not_ready")
    checks = down.json()["checks"]
    assert checks.pop(store)["status"] == "error" and list(checks.values()) == [ok, ok]
    assert "store://" not in down.text


async def test_a_failing_optional_store_is_degraded_and_does_not_fail_the_whole_report(client, world, viewer):
    world.http = {"vectors:8000": 500}

    report = (await client.get("/health/details", headers=viewer)).json()

    assert report["checks"]["chromadb"] == {"status": "degraded", "detail": "HTTP 500"}
    assert (report["checks"]["minio"], report["status"]) == ({"status": "ok"}, "healthy")


async def test_an_optional_store_that_never_answers_is_reported_as_timed_out(client, world, viewer, monkeypatch):
    monkeypatch.setattr(health, "_PROBE_BUDGET_SECONDS", -0.25)  # the wait is this plus half a second
    world.hang = "vectors:8000"

    checks = (await client.get("/health/details", headers=viewer)).json()["checks"]

    assert checks["chromadb"] == {"status": "degraded", "detail": "chromadb probe timed out after 0.25s"}
    assert (checks["minio"], checks["redis"]) == ({"status": "ok"}, {"status": "ok"})


# ── /health/ingestion ────────────────────────────────────────────────────────


@pytest.fixture
def ingestion(client, redis, monkeypatch):
    async def _depths():
        return {"ingestion": 3}

    monkeypatch.setattr("app.services.celery_queue_metrics.read_celery_queue_depths", _depths)
    monkeypatch.setattr(settings, "INGEST_REDIS_MEMORY_THRESHOLD_PCT", 75.0)
    monkeypatch.setattr(settings, "INGEST_REDIS_MEMORY_ABSOLUTE_BYTES", 0)
    return redis


async def test_the_ingestion_report_adds_up_this_minutes_batches_live_runs_and_backlogs(
    client, ingestion, sessions, viewer
):
    project = await make_project(sessions)
    await save(sessions, *[
        RunDownstreamOutbox(run_id=uuid.uuid4(), project_id=project.id, operation="agent_pipeline",
                            input_version="1", payload={}, status=status)
        for status in ("pending", "pending", "failed", "completed")
    ])
    ingestion.ingests = {"a": b"4", "b": b"38", "c": ConnectionError("evicted")}
    ingestion.live, ingestion.failed, ingestion.used, ingestion.limit = ["r1", "r2"], 2, 700, 1000

    report = (await client.get("/health/ingestion", headers=viewer)).json()

    assert (report["status"], report["redis_reachable"]) == ("ok", True)
    assert report["redis"] == {"used_bytes": 700, "max_bytes": 1000, "used_pct": 70.0}
    # The project whose counter could not be read is still active; its batches are the only ones missing.
    assert report["recent"] == {
        "ingest_count_this_minute": 42, "reject_count_this_minute": 0, "active_projects_this_minute": 3,
    }
    assert (report["queues"], report["live_sessions"]) == ({"ingestion": 3}, {"active": 2})
    assert (report["ai_pipeline"], report["dlq"]["persist_live_session"]) == ({"pending_dispatches": 2}, 2)


@pytest.mark.parametrize(
    ("used", "limit", "absolute", "rejected", "status"),
    [
        (749, 1000, 0, None, "ok"),
        (750, 1000, 0, None, "overload"),  # exactly the threshold already refuses batches
        (750, 1000, 0, b"9", "overload"),
        (10, 1000, 0, b"9", "degraded"),
        (499, 0, 500, None, "ok"),
        (500, 0, 500, None, "overload"),  # no maxmemory: the byte ceiling decides
        (10**12, 0, 0, None, "ok"),
    ],
)
async def test_the_ingestion_status_says_what_the_admission_gate_is_doing(
    client, ingestion, viewer, monkeypatch, used, limit, absolute, rejected, status
):
    monkeypatch.setattr(settings, "INGEST_REDIS_MEMORY_ABSOLUTE_BYTES", absolute)
    ingestion.used, ingestion.limit, ingestion.rejected = used, limit, rejected

    report = (await client.get("/health/ingestion", headers=viewer)).json()

    assert (report["status"], report["recent"]["reject_count_this_minute"]) == (status, int(rejected or 0))


async def test_a_switched_off_memory_gate_is_not_reported_as_overload(client, ingestion, viewer, monkeypatch):
    """A threshold of 0 switches the gate off; compared with it, any use of memory read as overload."""
    from app.services.ingestion_backpressure import enforce_redis_memory_backpressure

    monkeypatch.setattr(settings, "INGEST_REDIS_MEMORY_THRESHOLD_PCT", 0.0)
    ingestion.used, ingestion.limit = 10, 1000

    await enforce_redis_memory_backpressure()  # the gate lets the batch in
    assert (await client.get("/health/ingestion", headers=viewer)).json()["status"] == "ok"


# ── maintenance triggers ─────────────────────────────────────────────────────

TRIGGERS = [
    ("/backfill-placeholder-test-cases?max_runs_per_project=7", "backfill_placeholder_test_cases",
     {"max_runs_per_project": 7}),
    ("/backfill-unassigned-failures?max_runs_per_project=7", "backfill_unassigned_failures",
     {"max_runs_per_project": 7}),
    ("/drain-active-live-sessions", "drain_active_live_sessions", {}),
]


@pytest.mark.parametrize(("path", "task", "arguments"), TRIGGERS)
async def test_starting_a_maintenance_task_hands_it_over_and_records_who_did(
    client, sessions, admin_user, admin, monkeypatch, path, task, arguments
):
    broker = _Broker()
    monkeypatch.setattr(tasks, task, broker)

    answer = await client.post(MAINTENANCE + path, headers=admin)

    assert answer.status_code == 200, answer.text
    assert (answer.json()["queued"], answer.json()["task_id"], answer.json()["task_name"]) == (True, "task-77", task)
    assert broker.calls == [arguments]
    [audit] = await _rows(sessions, AccessAuditLog)
    assert (audit.action, audit.actor_user_id) == ("admin.maintenance_trigger", admin_user.id)
    assert audit.after_value == {"task_name": task, "task_id": "task-77", **arguments}


@pytest.mark.parametrize(("path", "task", "arguments"), TRIGGERS)
async def test_a_task_the_broker_refuses_is_a_503_that_shows_no_broker_address(
    client, sessions, admin, viewer, monkeypatch, path, task, arguments
):
    broker = _Broker(ConnectionError("redis://broker:6379 refused"))
    monkeypatch.setattr(tasks, task, broker)

    refused = await client.post(MAINTENANCE + path, headers=viewer)
    assert (refused.status_code, broker.calls) == (403, [])
    answer = await client.post(MAINTENANCE + path, headers=admin)

    assert answer.status_code == 503
    assert "was not queued" in answer.json()["detail"] and "broker:6379" not in answer.text
    assert await _rows(sessions, AccessAuditLog) == []


# ── the outbox requeue ───────────────────────────────────────────────────────


@pytest.fixture
async def outbox(sessions):
    """Two runs with failed AI-pipeline work, one of them failed for another reason."""
    mine, other = [await make_project(sessions) for _ in range(2)]
    runs = [await save(sessions, RunRow(id=uuid.uuid4(), project_id=p.id, build_number="1")) for p in (mine, other)]

    def intent(run, operation, error, age):
        return RunDownstreamOutbox(
            id=uuid.uuid4(), run_id=run.id, project_id=run.project_id, operation=operation, input_version=error,
            payload={}, status="failed", attempts=8, dispatch_failures=8, last_error=error,
            created_at=NOW - timedelta(hours=age),
        )

    world = SimpleNamespace(
        run=runs[0], project=mine,
        young=intent(runs[0], "agent_pipeline", "broker_TypeError", 1),
        old=intent(runs[1], "agent_pipeline", "broker_TypeError", 5),
        other_error=intent(runs[0], "agent_pipeline", "lease_lost", 9),
        other_work=intent(runs[0], "run_notifications", "broker_TypeError", 9),
    )
    await save(sessions, world.young, world.old, world.other_error, world.other_work)
    return world


async def _waiting(sessions):
    return {row.id for row in await _rows(sessions, RunDownstreamOutbox) if row.status == "pending"}


async def test_a_requeue_puts_back_only_the_work_that_failed_with_that_error(client, sessions, admin, outbox):
    body = {"operation": "agent_pipeline", "last_error": "broker_TypeError"}

    listed = (await client.post(REQUEUE, headers=admin, json=body)).json()
    untouched = await _waiting(sessions)
    done = (await client.post(REQUEUE, headers=admin, json={**body, "limit": 1, "dry_run": False})).json()

    assert (listed["dry_run"], listed["matched"], listed["requeued"], untouched) == (True, 2, 0, set())
    assert [row["id"] for row in listed["rows"]] == [str(outbox.old.id), str(outbox.young.id)]
    assert (done["dry_run"], done["matched"], done["requeued"]) == (False, 1, 1)
    assert await _waiting(sessions) == {outbox.old.id}  # the oldest first
    [row] = [r for r in await _rows(sessions, RunDownstreamOutbox) if r.id == outbox.old.id]
    assert (row.attempts, row.dispatch_failures, row.last_error) == (0, 0, None)
    audits = {a.after_value["dry_run"]: a for a in await _rows(sessions, AccessAuditLog)}
    assert {a.action for a in audits.values()} == {"admin.outbox_requeue"}
    assert (audits[True].after_value["requeued"], audits[False].after_value["requeued"]) == (0, 1)
    assert audits[False].after_value["outbox_ids"] == [str(outbox.old.id)]


async def test_a_requeue_for_one_run_is_filed_under_that_runs_project(client, sessions, admin, outbox):
    answer = await client.post(REQUEUE, headers=admin, json={
        "operation": "agent_pipeline", "last_error": "broker_TypeError", "run_id": str(outbox.run.id), "dry_run": False,
    })

    assert (answer.status_code, answer.json()["requeued"]) == (200, 1)
    assert await _waiting(sessions) == {outbox.young.id}
    [audit] = await _rows(sessions, AccessAuditLog)
    assert (audit.project_id, audit.after_value["run_id"]) == (outbox.project.id, str(outbox.run.id))


@pytest.mark.parametrize(
    ("change", "status", "detail"),
    [
        ({"run_id": str(uuid.UUID(int=7))}, 404, "Test run not found"),
        ({"operation": "make_coffee"}, 422, "unknown downstream operation: 'make_coffee'"),
    ],
)
async def test_a_requeue_of_something_that_does_not_exist_changes_and_records_nothing(
    client, sessions, admin, outbox, change, status, detail
):
    body = {"operation": "agent_pipeline", "last_error": "broker_TypeError", "dry_run": False, **change}

    answer = await client.post(REQUEUE, headers=admin, json=body)

    assert (answer.status_code, answer.json()["detail"]) == (status, detail)
    assert (await _waiting(sessions), await _rows(sessions, AccessAuditLog)) == (set(), [])


async def test_a_comparison_with_unreadable_project_ids_still_shows_its_readable_lines(client, sessions, admin):
    project = await make_project(sessions, name="Checkout")
    broken = {"project_id": "not-a-project", "blocking": 9, "expected": 9}
    run = await save(sessions, SuiteMembershipParityRun(
        id=uuid.uuid4(), trigger="beat", status="completed", started_at=NOW, window_runs=30, counts={},
        projects_checked=2, keys_compared=5, blocking_diffs=1, expected_divergences=0,
        per_project=[broken, {"project_id": str(project.id), "blocking": 1, "expected": 0}], sample=[broken],
    ))

    answer = await client.get(f"{MAINTENANCE}/suite-membership-parity/{run.id}", headers=admin)

    assert answer.status_code == 200, answer.text
    assert answer.json()["per_project"] == [
        {"project_id": str(project.id), "project_name": "Checkout", "blocking": 1, "expected": 0},
    ]
    assert answer.json()["sample"] == []


# ── dead letters ─────────────────────────────────────────────────────────────


async def test_unreadable_dead_letters_are_a_503_and_never_an_empty_list(client, admin, viewer, monkeypatch):
    async def _down(*_a, **_k):
        raise ingestion_dlq.DLQUnavailable("redis://queue refused")

    monkeypatch.setattr(admin_dlq, "list_recent_stream_failures", _down)
    monkeypatch.setattr(admin_dlq, "list_recent_failures", lambda *_a, **_k: asyncio.sleep(0, []))

    answer = await client.get("/api/v1/admin/dlq", headers=admin)

    assert (answer.status_code, answer.json()["detail"]) == (503, "Dead-letter storage is unavailable.")
    assert (await client.get("/api/v1/admin/dlq", headers=viewer)).status_code == 403


async def test_a_dead_letter_another_operator_is_replaying_is_a_conflict_without_an_audit_row(
    client, sessions, admin, monkeypatch
):
    async def _claimed(entry_id):
        raise ingestion_dlq.DLQReplayInProgress(entry_id)

    monkeypatch.setattr(admin_dlq, "replay_stream_failure", _claimed)

    answer = await client.post("/api/v1/admin/dlq/1700000000000-0/replay", headers=admin)

    assert (answer.status_code, answer.json()["detail"]) == (409, "Dead-letter replay already in progress.")
    assert await _rows(sessions, SettingsAuditLog) == []


# ── what deleted projects still cost ─────────────────────────────────────────


async def test_deleted_projects_storage_names_the_ones_no_retention_will_ever_reach(
    client, sessions, admin, viewer, monkeypatch
):
    url = "/api/v1/admin/storage/deleted-projects"
    await make_project(sessions, name="Alive")
    swept, stranded = [await make_project(sessions, name=n, is_active=False) for n in ("A swept", "B stranded")]
    await save(sessions, ProjectRetentionPolicy(project_id=swept.id, enabled=True))
    sizes = {swept.id: 100, stranded.id: 40}

    async def _footprint(_db, project_id, *, mongo, storage, now):
        store = accounting.StoreFootprint(store="objects", measured=True, exact=True, bytes_=sizes[project_id])
        return accounting.ProjectStorageFootprint(project_id=str(project_id), computed_at=now, stores=[store])

    monkeypatch.setattr(accounting, "project_storage_footprint", _footprint)

    full = (await client.get(url, headers=admin)).json()
    first = (await client.get(f"{url}?limit=1", headers=admin)).json()

    assert [(p["name"], p["reachable_by_retention"], p["footprint"]["total_bytes"]) for p in full["projects"]] == [
        ("A swept", True, 100), ("B stranded", False, 40),
    ]
    assert (full["total_bytes"], full["unreachable_by_retention"], full["truncated"]) == (140, 1, False)
    # A capped scan says so; its total is not the whole cost.
    assert (first["projects_total"], first["projects_measured"], first["truncated"]) == (2, 1, True)
    assert (await client.get(url, headers=viewer)).status_code == 403
    assert [(await client.get(f"{url}?limit={n}", headers=admin)).status_code for n in (0, 201)] == [422, 422]


# ── integration health ───────────────────────────────────────────────────────


async def test_the_full_integration_list_shows_a_lead_only_what_their_projects_have(client, sessions):
    url = "/api/v1/integration-health/status?scope=all"
    mine, empty, foreign = [await make_project(sessions) for _ in range(3)]

    def paused(project, name, target):
        return WebhookSubscription(
            project_id=project.id, name=name, target_url=target, events=[], enabled=False,
            disabled_reason="circuit_open", disabled_at=NOW, consecutive_failures=10,
        )

    await save(
        sessions,
        IntegrationHealthCheck(provider="jira", scope_key="", status="healthy", consecutive_failures=0),
        paused(mine, "Broken address", "http://[half-an-address/hook"),
        paused(mine, "Chat", "https://bot:hook-word@chat.example.test/hook?room=1"),
        paused(foreign, "Not theirs", "https://other.example.test/hook"),
    )
    leads = [auth(await make_user(sessions, UserRole.QA_LEAD, *p)) for p in ([mine], [empty], [])]

    full, no_integrations, no_projects = [(await client.get(url, headers=lead)).json() for lead in leads]

    assert [(r["kind"], r.get("label"), r.get("target")) for r in full] == [
        ("global", None, None), ("webhook", "Broken address", None), ("webhook", "Chat", "chat.example.test"),
    ]
    assert [r["provider"] for r in no_integrations] == [r["provider"] for r in no_projects] == ["jira"]


async def test_pr_poll_health_is_shown_only_for_the_selected_host_and_accessible_project(client, sessions):
    mine, foreign = await make_project(sessions), await make_project(sessions)
    lead = await make_user(sessions, UserRole.QA_LEAD, mine)
    await save(sessions, GitHubIntegration(project_id=mine.id, enabled=True, repo_owner="org", repo_name="repo"))
    for project in (mine, foreign):
        await save(
            sessions,
            BitbucketIntegration(project_id=project.id, provider="bitbucket_cloud", api_base="https://api.bitbucket.org",
                                 repository="org/repo", token_ciphertext="unused"),
            ChangeRequestSettings(project_id=project.id, enabled=True, git_provider="bitbucket_cloud",
                                  last_poll_at=NOW, poll_error="rate_limited"),
        )

    answer = await client.get("/api/v1/integration-health/status?scope=all", headers=auth(lead))
    assert answer.status_code == 200, answer.text
    rows = [r for r in answer.json() if r["kind"] == "project"]
    assert len(rows) == 2 and {r["project_id"] for r in rows} == {str(mine.id)}
    by_host = {r["provider"]: r for r in rows}
    github, bitbucket = by_host["github"], by_host["bitbucket_cloud"]
    assert (github["pr_poll_enabled"], github["last_pr_poll_at"], github["pr_poll_error"]) == (False, None, None)
    assert bitbucket["pr_poll_enabled"] is True and bitbucket["last_pr_poll_at"] == NOW.isoformat()
    assert (bitbucket["status"], bitbucket["pr_poll_error"]) == ("unhealthy", "rate_limited")


async def test_an_administrator_can_probe_an_integration_that_has_no_saved_settings(
    client, sessions, admin, monkeypatch
):
    async def _smtp():
        return probes.ProbeResult("smtp", "down", 0, "Connection refused")

    monkeypatch.setitem(probes.ALL_PROBES, "smtp", _smtp)

    answer = await client.post("/api/v1/integration-health/probe?provider=smtp", headers=admin)

    assert answer.status_code == 200, answer.text
    assert [(r["provider"], r["status"], r["message"]) for r in answer.json()] == [
        ("smtp", "down", "Connection refused"),
    ]
    [state] = await _rows(sessions, IntegrationHealthCheck)
    assert (state.provider, state.scope_key, state.status, state.consecutive_failures) == ("smtp", "", "down", 1)


# ── the AI cost history ──────────────────────────────────────────────────────


async def test_the_ai_cost_history_is_newest_first_bounded_and_the_projects_own(client, sessions):
    mine, foreign = [await make_project(sessions) for _ in range(2)]
    member, stranger = [auth(await make_user(sessions, UserRole.VIEWER, p)) for p in (mine, foreign)]

    def month(project, number):
        start = datetime(2020 + number // 12, number % 12 + 1, 1, tzinfo=timezone.utc)
        return ProjectLlmUsage(
            project_id=project.id, period_start=start, period_end=start + timedelta(days=30),
            total_cost_usd=number + 0.5, total_llm_calls=number, cap_hits=1,
        )

    # 62 months, not stored in the order of time, and a later one of another project.
    await save(sessions, *[month(mine, n) for n in (1, 0, *range(2, 62))], month(foreign, 70))
    url = f"/api/v1/projects/{mine.id}/llm-usage/history"

    year = (await client.get(url, headers=member)).json()
    # A limit below one still answers the newest period, and no limit reads more than five years.
    one, two, most = [(await client.get(f"{url}?limit={n}", headers=member)).json() for n in (0, 2, 1000)]

    assert [r["total_llm_calls"] for r in most] == list(range(61, 1, -1))
    assert (year[0]["total_cost_usd"], year[0]["cap_hits"], year[0]["period_start"][:7]) == (61.5, 1, "2025-02")
    assert (one, two, year) == (most[:1], most[:2], most[:12])
    assert (await client.get(url, headers=stranger)).status_code == 403


# ── the development-only synthetic run ───────────────────────────────────────


@pytest.fixture
def lab(client, monkeypatch):
    """The debug route in development, with a store and a queue that keep what they are given."""
    world = SimpleNamespace(files={}, queued=[], full=False)

    async def put_object(*, key, content, content_type):
        if world.full:
            raise OSError("no space left")
        world.files[key] = content_type

    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(debug, "get_storage_provider", lambda: SimpleNamespace(put_object=put_object))
    monkeypatch.setattr(debug, "ingest_test_run", SimpleNamespace(delay=lambda *args: world.queued.append(args)))
    return world


@pytest.mark.parametrize(
    ("report_type", "kinds"),
    [
        ("testng", ["application/xml"]),
        ("allure", ["application/json"] * 3),
        ("both", ["application/json"] * 3 + ["application/xml"]),
    ],
)
async def test_a_synthetic_run_is_stored_under_its_build_and_handed_to_ingestion(
    client, sessions, admin, lab, report_type, kinds
):
    project = await make_project(sessions)

    answer = await client.post(
        "/api/v1/debug/generate-test-run", headers=admin,
        params={"project_id": str(project.id), "num_tests": 3, "report_type": report_type},
    )

    assert (answer.status_code, answer.json()["files_uploaded"]) == (202, len(kinds)), answer.text
    prefix = f"{project.id}/builds/{answer.json()['build_number']}/"
    assert sorted(lab.files.values()) == kinds and all(key.startswith(prefix) for key in lab.files)
    [(sentinel, queued_prefix)] = lab.queued
    assert (queued_prefix, sentinel["project_id"]) == (prefix, str(project.id))
    assert sentinel["build_number"] == answer.json()["build_number"]


async def test_a_synthetic_run_that_cannot_be_stored_is_not_handed_to_ingestion(client, sessions, admin, lab):
    lab.full = True
    project = await make_project(sessions)

    answer = await client.post(
        "/api/v1/debug/generate-test-run", headers=admin, params={"project_id": str(project.id), "num_tests": 1},
    )

    assert (answer.status_code, lab.queued) == (500, [])
