"""What ``post_check_run_for_run`` sends to GitHub, and what it leaves on the integration row.

Real rows in SQLite, real payload builder, GitHub played by an in-process transport.
"""
from __future__ import annotations

import contextlib
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.models.postgres import GitHubIntegration
from app.services import github_checks_service as svc
from app.services import resilience, secret_service
from tests.integration_world_fakes import Wire, add_project, add_run, open_world

SHA = "0123456789abcdef0123456789abcdef01234567"
TOKEN = "stored-pat-for-tests"
API = "https://api.github.example"


@pytest.fixture
async def maker(monkeypatch):
    async with open_world() as sessions:
        monkeypatch.setattr(svc, "AsyncSessionLocal", sessions)
        yield sessions


@pytest.fixture
def online(monkeypatch):
    """Offline mode off, the flag on for everyone, public DNS, no real backoff."""
    state = {"projects": None, "block": None}

    async def is_enabled(key, *, db=None, project_id=None, user=None, any_scope=False):
        assert key == "github_checks"
        return any_scope or state["projects"] is None or project_id in state["projects"]

    async def no_sleep(_seconds):
        return None

    async def egress(_url, *, scope=None):
        return state["block"]

    monkeypatch.setattr(svc.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(svc.settings, "PUBLIC_BASE_URL", "https://tl.example")
    monkeypatch.setattr("app.services.feature_flags.is_enabled", is_enabled)
    monkeypatch.setattr(svc, "_ssrf_block_reason", egress)
    monkeypatch.setattr(resilience.asyncio, "sleep", no_sleep)
    return state


def _wire(monkeypatch, handler) -> Wire:
    wire = Wire(handler)
    monkeypatch.setattr(svc, "create_integration_http_client", wire.client)
    return wire


async def _connect(maker, project_id, *, token: str | None = TOKEN, repo="webapp", **fields) -> None:
    async with maker() as db:
        values = dict(
            id=uuid.uuid4(), project_id=project_id, enabled=True, repo_owner="acme", repo_name=repo,
            api_base_url=API + "/", has_pat=bool(token), auth_kind="pat",
        )
        values.update(fields)
        db.add(GitHubIntegration(**values))
        if token:
            await secret_service.store_secret(db, svc.SECRET_SCOPE, svc._secret_key(project_id), token)
        await db.commit()


async def _row(maker, project_id) -> GitHubIntegration:
    async with maker() as db:
        return (
            await db.execute(select(GitHubIntegration).where(GitHubIntegration.project_id == project_id))
        ).scalar_one()


def _created(_request):
    return httpx.Response(201, json={"id": 555})


async def test_a_failed_run_is_posted_to_its_own_projects_repo(maker, online, monkeypatch):
    wire = _wire(monkeypatch, _created)
    mine, other = await add_project(maker, "Checkout"), await add_project(maker, "Payroll")
    await _connect(maker, mine)
    await _connect(maker, other, token="someone-elses-token", repo="payroll")
    await add_run(maker, mine, {"a": ("PASSED", None), "b": ("PASSED", None)}, branch="main")
    # A later main-branch run of ANOTHER project must never serve as this run's baseline.
    await add_run(maker, other, {"b": ("FAILED", "x")}, branch="main", minutes=30)
    run = await add_run(
        maker, mine, {"a": ("PASSED", None), "b": ("FAILED", "boom"), "c": ("SKIPPED", None)},
        branch="feature/x", commit_hash=SHA, minutes=60,
    )

    result = await svc.post_check_run_for_run(run)

    assert result == {"posted": True, "status_code": 201, "check_run_id": 555}
    (request,) = wire.requests
    assert str(request.url) == f"{API}/repos/acme/webapp/check-runs"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    body = wire.json()
    assert body["head_sha"] == SHA
    assert body["conclusion"] == "failure"
    assert "1/2 passed (50.0%)" in body["output"]["title"]  # skipped is not executed
    assert "**Newly failed:** 1" in body["output"]["summary"]
    assert "test_b" in body["output"]["text"]
    assert body["details_url"] == f"https://tl.example/intelligence/{run}"
    row = await _row(maker, mine)
    assert row.last_posted_at is not None and row.last_error is None
    assert (await _row(maker, other)).last_posted_at is None


async def test_a_success_clears_the_error_a_previous_post_left(maker, online, monkeypatch):
    _wire(monkeypatch, _created)
    pid = await add_project(maker)
    await _connect(maker, pid, last_error="HTTP 401: bad credentials")
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=SHA)
    await svc.post_check_run_for_run(run)
    row = await _row(maker, pid)
    assert row.last_error is None and row.last_error_at is None


async def test_a_refusal_by_github_is_recorded_and_not_called_a_post(maker, online, monkeypatch):
    _wire(monkeypatch, lambda _r: httpx.Response(403, text="Resource not accessible " + "x" * 2000))
    pid = await add_project(maker)
    await _connect(maker, pid)
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=SHA)

    assert await svc.post_check_run_for_run(run) == {"error": "HTTP 403", "status_code": 403}
    row = await _row(maker, pid)
    assert row.last_error.startswith("HTTP 403: Resource not accessible")
    assert len(row.last_error) <= 500  # String(500): a longer value fails the commit on PostgreSQL
    assert row.last_error_at is not None and row.last_posted_at is None
    assert TOKEN not in row.last_error


async def test_an_unreachable_github_is_an_error_after_retries_never_an_exception(maker, online, monkeypatch):
    def refuse(_request):
        raise httpx.ConnectError("connection refused")

    wire = _wire(monkeypatch, refuse)
    pid = await add_project(maker)
    await _connect(maker, pid)
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=SHA)

    assert await svc.post_check_run_for_run(run) == {"error": "connection refused"}
    assert len(wire.requests) == 4  # nothing reached GitHub, so trying again is safe
    row = await _row(maker, pid)
    assert row.last_error == "ConnectError: connection refused" and row.last_posted_at is None


@pytest.mark.xfail(
    strict=True,
    reason="POST /check-runs is not idempotent but async_retry re-sends it after a ReadTimeout: "
    "a lost response leaves duplicate check runs on the commit",
)
async def test_a_lost_response_does_not_create_a_second_check_run(maker, online, monkeypatch):
    created = []

    def create_then_lose_the_first_answer(_request):
        created.append(len(created) + 1)
        if len(created) == 1:
            raise httpx.ReadTimeout("no response")
        return httpx.Response(201, json={"id": created[-1]})

    _wire(monkeypatch, create_then_lose_the_first_answer)
    pid = await add_project(maker)
    await _connect(maker, pid)
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=SHA)
    await svc.post_check_run_for_run(run)
    assert created == [1]


async def test_offline_mode_sends_nothing_and_opens_no_session(maker, online, monkeypatch):
    wire = _wire(monkeypatch, _created)
    pid = await add_project(maker)
    await _connect(maker, pid)
    run = await add_run(maker, pid, {"a": ("FAILED", "x")}, commit_hash=SHA)
    monkeypatch.setattr(svc.settings, "AI_OFFLINE_MODE", True)

    @contextlib.asynccontextmanager
    async def no_session():
        raise AssertionError("offline mode must not reach the database")
        yield

    monkeypatch.setattr(svc, "AsyncSessionLocal", no_session)
    assert await svc.post_check_run_for_run(run) == {"skipped": "feature_flag_off_or_offline_mode"}
    assert wire.requests == []


async def test_the_flag_is_asked_for_the_runs_own_project(maker, online, monkeypatch):
    wire = _wire(monkeypatch, _created)
    allowed, refused = await add_project(maker), await add_project(maker)
    for pid in (allowed, refused):
        await _connect(maker, pid)
    online["projects"] = {allowed}
    refused_run = await add_run(maker, refused, {"a": ("PASSED", None)}, commit_hash=SHA)
    allowed_run = await add_run(maker, allowed, {"a": ("PASSED", None)}, commit_hash=SHA)
    assert await svc.post_check_run_for_run(refused_run) == {"skipped": "feature_flag_off_or_offline_mode"}
    assert wire.requests == []
    assert (await svc.post_check_run_for_run(allowed_run))["posted"] is True


@pytest.mark.parametrize(
    ("integration", "sha", "reason"),
    [
        ({}, "0123abc", "no_full_commit_sha"),
        ({}, None, "no_full_commit_sha"),
        (None, SHA, "integration_disabled_or_missing"),
        ({"enabled": False}, SHA, "integration_disabled_or_missing"),
        ({"token": None}, SHA, "no_pat_configured"),
    ],
)
async def test_a_run_that_cannot_be_posted_says_why(maker, online, monkeypatch, integration, sha, reason):
    wire = _wire(monkeypatch, _created)
    pid = await add_project(maker)
    if integration is not None:
        await _connect(maker, pid, **integration)
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=sha)
    assert await svc.post_check_run_for_run(run) == {"skipped": reason}
    assert wire.requests == []


async def test_an_unknown_run_is_skipped(maker, online):
    assert await svc.post_check_run_for_run(uuid.uuid4()) == {"skipped": "run_not_found"}


async def test_the_token_is_never_sent_to_a_blocked_target(maker, online, monkeypatch):
    wire = _wire(monkeypatch, _created)
    online["block"] = "blocked_target:169.254.169.254"
    pid = await add_project(maker)
    await _connect(maker, pid, api_base_url="http://metadata.example")
    run = await add_run(maker, pid, {"a": ("PASSED", None)}, commit_hash=SHA)

    result = await svc.post_check_run_for_run(run)
    assert result == {"skipped": "blocked_unsafe_target", "reason": "blocked_target:169.254.169.254"}
    assert wire.requests == []
    assert (await _row(maker, pid)).last_error == "blocked unsafe target: blocked_target:169.254.169.254"


async def test_a_failed_enrichment_still_posts_the_totals(maker, online, monkeypatch):
    wire = _wire(monkeypatch, _created)

    async def broken(*_args, **_kwargs):
        raise RuntimeError("per-test rows unavailable")

    monkeypatch.setattr(svc, "_gather_enrichment", broken)
    pid = await add_project(maker)
    await _connect(maker, pid)
    run = await add_run(maker, pid, {"a": ("FAILED", "x"), "b": ("PASSED", None)}, commit_hash=SHA)
    assert (await svc.post_check_run_for_run(run))["posted"] is True
    body = wire.json()
    assert body["conclusion"] == "failure"
    assert "annotations" not in body["output"] and "text" not in body["output"]
