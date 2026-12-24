"""The sticky PR comment (GitHub) and MR note (GitLab), from stored rows to the bytes sent.

Both posters promise the same things, so one set of tests drives both: real rows in SQLite, the real
body builder, and the Git host played in-process.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy import select

from app.models.postgres import FlakyCoachResult, GitHubIntegration, GitLabIntegration
from app.services import github_checks_service, resilience, secret_service
from app.services import github_pr_comment_service as gh
from app.services import gitlab_integration_service as gl
from tests.integration_world_fakes import T0, Wire, add_project, add_run, open_world
from tests.session_factory_fakes import use_sessions

TOKEN = "stored-token-for-tests"
REVIEWED = "Reviewed by Dana"


@dataclass
class Host:
    """One Git host: its module, its row, and a tiny in-memory comment store."""

    name: str
    svc: Any
    model: Any
    flag: str
    edit_method: str
    mode_column: str
    post: Any
    repost: Any

    def row(self, project_id: uuid.UUID, **fields: Any) -> Any:
        if self.name == "github":
            values = dict(repo_owner="acme", repo_name="webapp", api_base_url="https://git.example", auth_kind="pat")
        else:
            values = dict(project_path="acme/webapp", base_url="https://git.example", commit_status_enabled=True)
        values.update(id=uuid.uuid4(), project_id=project_id, enabled=True, has_pat=True)
        values[self.mode_column] = "failures_only"
        values.update(fields)
        return self.model(**values)

    def collection(self) -> str:
        if self.name == "github":
            return "/repos/acme/webapp/issues/42/comments"
        return "/api/v4/projects/acme/webapp/merge_requests/42/notes"

    def item(self, comment_id: int) -> str:
        if self.name == "github":
            return f"/repos/acme/webapp/issues/comments/{comment_id}"
        return f"{self.collection()}/{comment_id}"


HOSTS = [
    Host("github", gh, GitHubIntegration, "github_checks", "PATCH", "pr_comment_mode",
         gh.post_pr_summary_for_run, gh.repost_pr_summary_for_run),
    Host("gitlab", gl, GitLabIntegration, "gitlab", "PUT", "mr_comment_mode",
         gl.post_mr_note_for_run, gl.repost_mr_note_for_run),
]


class CommentApi:
    """The host's comment endpoints. ``fail`` maps a method to a list of outcomes used before the real one."""

    def __init__(self, host: Host) -> None:
        self.host = host
        self.comments: dict[int, str] = {1: "LGTM"}
        self.fail: dict[str, list[Any]] = {}
        self.wire = Wire(self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        planned = self.fail.get(request.method) or []
        outcome = planned.pop(0) if planned else None
        if isinstance(outcome, httpx.Response):
            return outcome
        if isinstance(outcome, Exception) and not getattr(outcome, "after_write", False):
            raise outcome
        if request.method == "GET":
            assert path == self.host.collection()
            return httpx.Response(200, json=[{"id": i, "body": b} for i, b in self.comments.items()])
        body = json.loads(request.content)["body"]
        if request.method == "POST":
            assert path == self.host.collection()
            comment_id = max(self.comments) + 1
        else:
            assert request.method == self.host.edit_method
            comment_id = next(i for i in self.comments if self.host.item(i) == path)
        self.comments[comment_id] = body
        if outcome is not None:
            raise outcome
        return httpx.Response(201 if request.method == "POST" else 200, json={"id": comment_id})

    def ours(self) -> list[str]:
        return [body for body in self.comments.values() if body.startswith("<!-- testlookup")]


@pytest.fixture(params=HOSTS, ids=lambda host: host.name)
def host(request) -> Host:
    return request.param


@pytest.fixture
async def maker(monkeypatch):
    async with open_world() as sessions:
        for module in (gh, gl):
            monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        use_sessions(monkeypatch, sessions)
        yield sessions


@pytest.fixture
def flags(monkeypatch):
    """The projects each flag is on for (None = all), and what the egress guard answers."""
    state: dict[str, Any] = {"projects": None, "block": None}

    async def is_enabled(key, *, db=None, project_id=None, user=None, any_scope=False):
        if key not in ("github_checks", "gitlab"):
            return False
        return any_scope or state["projects"] is None or project_id in state["projects"]

    async def egress(_url, *, scope=None):
        return state["block"]

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("app.services.feature_flags.is_enabled", is_enabled)
    monkeypatch.setattr(github_checks_service.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(resilience.asyncio, "sleep", no_sleep)
    for module in (gh, gl):
        monkeypatch.setattr(module, "_ssrf_block_reason", egress)
    return state


@pytest.fixture
def api(host, flags, monkeypatch) -> CommentApi:
    api = CommentApi(host)
    monkeypatch.setattr(host.svc, "create_integration_http_client", api.wire.client)
    return api


async def _connect(maker, host: Host, project_id, *, token: str | None = TOKEN, **fields) -> None:
    async with maker() as db:
        db.add(host.row(project_id, **fields))
        if token:
            await secret_service.store_secret(
                db, f"{host.name}_integration", f"project:{project_id}:pat", token
            )
        await db.commit()


async def _row(maker, host: Host, project_id):
    async with maker() as db:
        return (await db.execute(select(host.model).where(host.model.project_id == project_id))).scalar_one()


async def _pr_run(maker, project_id, cases, **fields):
    values = dict(pr_number=42, ci_repo="Acme/WebApp", branch="feature/x", minutes=60)
    values.update(fields)
    return await add_run(maker, project_id, cases, **values)


RED = {"pay": ("FAILED", "card declined"), "cart": ("PASSED", None)}
GREEN = {"pay": ("PASSED", None), "cart": ("PASSED", None)}


# ── what the comment says ────────────────────────────────────────────────────


async def test_the_comment_splits_new_flaky_and_fixed_against_this_projects_baseline(maker, host, api):
    mine, other = await add_project(maker, "Checkout"), await add_project(maker, "Payroll")
    await _connect(maker, host, mine)
    await add_run(
        maker, mine,
        {"pay": ("PASSED", None), "wobbly": ("PASSED", None), "search": ("FAILED", "old"), "old": ("FAILED", "still")},
        branch="Main", build_number="base-1",
    )
    # Newer, on main, but another tenant's: must not become the baseline.
    await add_run(maker, other, {"pay": ("FAILED", "x")}, branch="main", minutes=30, build_number="foreign")
    # Newer and ours, but still running: not a baseline either.
    await add_run(maker, mine, {"pay": ("FAILED", "x")}, branch="main", minutes=40, status="IN_PROGRESS")
    async with maker() as db:
        for project_id, fingerprint in ((mine, "wobbly"), (other, "pay")):
            db.add(FlakyCoachResult(id=uuid.uuid4(), project_id=project_id, test_fingerprint=fingerprint,
                                    test_name=fingerprint, failure_rate=0.4))
        await db.commit()
    run = await _pr_run(maker, mine, {
        "pay": ("FAILED", "card declined"), "wobbly": ("FAILED", "timeout"),
        "search": ("PASSED", None), "old": ("FAILED", "still"),
    })

    result = await host.post(run)

    assert result["posted"] is True and result["updated"] is False
    (body,) = api.ours()
    assert body.startswith(host.svc._marker(mine))
    sections = {part.split(" (")[0].strip(): part for part in body.split("### ")[1:]}
    named = {title: [t for t in ("pay", "wobbly", "search") if f"`test_{t}`" in text] for title, text in sections.items()}
    assert sorted(named.values()) == [["pay"], ["search"], ["wobbly"]], named
    assert named[next(t for t in named if "Newly failed" in t)] == ["pay"]
    assert named[next(t for t in named if "laky" in t)] == ["wobbly"]
    assert "`test_pay`" in body and "`card declined`" in body
    assert "1 still failing on baseline" in body and "baseline: base-1" in body
    assert "test_old" not in body  # counted, not blamed on this change
    row = await _row(maker, host, mine)
    assert row.last_posted_at is not None and row.last_error is None


async def test_a_run_with_no_main_run_compares_with_another_branch_not_its_own(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    await add_run(maker, pid, GREEN, branch="develop", build_number="dev-7")
    await add_run(maker, pid, GREEN, branch="feature/x", minutes=30, build_number="same-branch")
    await host.post(await _pr_run(maker, pid, RED))
    (body,) = api.ours()
    assert "baseline: dev-7" in body


async def test_a_baseline_without_result_rows_is_no_baseline(maker, host, api):
    """Otherwise every failure would be called new against an empty left side."""
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    await add_run(maker, pid, {}, branch="main", build_number="empty")
    await host.post(await _pr_run(maker, pid, RED))
    (body,) = api.ours()
    assert "Newly failed" not in body and "baseline: empty" not in body
    assert "test_pay" in body


# ── one comment per PR ───────────────────────────────────────────────────────


async def test_a_second_run_edits_the_first_runs_comment(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    await host.post(await _pr_run(maker, pid, RED))
    second = await host.post(await _pr_run(maker, pid, GREEN, minutes=90))
    assert second["updated"] is True
    (body,) = api.ours()
    assert "card declined" not in body
    assert api.comments[1] == "LGTM"
    assert api.wire.methods() == ["GET", "POST", "GET", host.edit_method]


async def test_a_lost_response_does_not_leave_two_comments(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    lost = httpx.ReadTimeout("no response")
    lost.after_write = True  # type: ignore[attr-defined]
    api.fail["POST"] = [lost]
    assert (await host.post(await _pr_run(maker, pid, RED)))["posted"] is True
    assert len(api.ours()) == 1
    assert api.wire.methods() == ["GET", "POST", "GET", host.edit_method]


async def test_a_create_that_left_nothing_behind_is_sent_once_more(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    api.fail["POST"] = [httpx.Response(502, text="bad gateway")]
    assert (await host.post(await _pr_run(maker, pid, RED)))["posted"] is True
    assert len(api.ours()) == 1 and api.wire.methods() == ["GET", "POST", "GET", "POST"]


async def test_a_create_is_not_repeated_when_the_comments_cannot_be_read_again(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    api.fail["POST"] = [httpx.Response(502, text="bad gateway")]

    def only_the_first_listing_works(request):
        if request.method == "GET" and "POST" in api.wire.methods():
            return httpx.Response(503, text="down")
        return api.answer(request)

    api.wire.handler = only_the_first_listing_works
    result = await host.post(await _pr_run(maker, pid, RED))
    assert "HTTP 503" in result["error"] and api.wire.methods().count("POST") == 1


async def test_nothing_is_written_when_the_existing_comments_cannot_be_listed(maker, host, api):
    """Unknown is not "absent": posting here would duplicate the comment."""
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    api.fail["GET"] = [httpx.Response(500, text="oops"), httpx.Response(500, text="oops")]
    result = await host.post(await _pr_run(maker, pid, RED))
    assert "HTTP 500" in result["error"]
    assert api.ours() == [] and set(api.wire.methods()) == {"GET"}
    assert "HTTP 500" in (await _row(maker, host, pid)).last_error


# ── outcomes ─────────────────────────────────────────────────────────────────


async def test_a_refused_comment_is_recorded_without_the_token(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    api.fail["POST"] = [httpx.Response(403, text="forbidden " + "x" * 2000)]
    result = await host.post(await _pr_run(maker, pid, RED))
    assert result == {"error": "HTTP 403", "status_code": 403}
    row = await _row(maker, host, pid)
    assert row.last_error.startswith("HTTP 403: forbidden") and len(row.last_error) <= 500
    assert TOKEN not in row.last_error and row.last_posted_at is None


async def test_an_unreachable_host_is_an_error_not_an_exception(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    api.fail["POST"] = [httpx.ConnectError("refused"), httpx.ConnectError("refused")]
    assert await host.post(await _pr_run(maker, pid, RED)) == {"error": "refused"}
    assert (await _row(maker, host, pid)).last_error == "ConnectError: refused"


async def test_a_bookkeeping_failure_does_not_undo_a_delivered_comment(maker, host, api, monkeypatch):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    run = await _pr_run(maker, pid, RED)
    opened = []

    def first_session_only():
        opened.append(1)
        if len(opened) > 1:
            raise RuntimeError("database gone")
        return maker()

    monkeypatch.setattr(host.svc, "AsyncSessionLocal", first_session_only)
    assert (await host.post(run))["posted"] is True
    assert len(opened) == 2 and len(api.ours()) == 1


# ── nothing leaves when it must not ──────────────────────────────────────────


async def test_offline_mode_sends_nothing(maker, host, api, monkeypatch):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    run = await _pr_run(maker, pid, RED)
    monkeypatch.setattr(github_checks_service.settings, "AI_OFFLINE_MODE", True)
    assert await host.post(run) is None
    assert (await host.repost(run, reviewed_line=REVIEWED))["reason"] == "offline_mode"
    assert api.wire.requests == []


async def test_the_flag_is_asked_for_the_runs_own_project(maker, host, api, flags):
    pid, allowed = await add_project(maker), await add_project(maker)
    await _connect(maker, host, pid)
    flags["projects"] = {allowed}
    run = await _pr_run(maker, pid, RED)
    assert await host.post(run) is None
    answer = await host.repost(run, reviewed_line=REVIEWED)
    assert answer["outcome"] == "skipped" and answer["reason"].endswith("_off")
    assert api.wire.requests == []


async def test_the_token_is_not_sent_to_a_blocked_target(maker, host, api, flags):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    flags["block"] = "blocked_target:10.0.0.5"
    run = await _pr_run(maker, pid, RED)
    assert (await host.post(run))["skipped"] == "blocked_unsafe_target"
    assert (await host.repost(run, reviewed_line=REVIEWED))["reason"] == "blocked_unsafe_target"
    assert api.wire.requests == []
    assert (await _row(maker, host, pid)).last_error == "blocked unsafe target: blocked_target:10.0.0.5"


@pytest.mark.parametrize(
    ("connection", "run_fields", "reason"),
    [
        ({}, {"pr_number": None}, "no_pr_for_run"),
        ({}, {"ci_repo": None}, "no_pr_for_run"),
        ({}, {"ci_repo": "acme/other"}, "repo_mismatch"),
        (None, {}, "no_integration"),
        ({"enabled": False}, {}, "integration_disabled"),
        ({"mode": "off"}, {}, "mode_off"),
        ({"token": None}, {}, "no_token"),
    ],
)
async def test_a_run_that_does_not_take_part_reaches_no_host(maker, host, api, connection, run_fields, reason):
    pid = await add_project(maker)
    if connection is not None:
        fields = dict(connection)
        if "mode" in fields:
            fields[host.mode_column] = fields.pop("mode")
        await _connect(maker, host, pid, **fields)
    run = await _pr_run(maker, pid, RED, **run_fields)
    assert await host.post(run) is None
    answer = await host.repost(run, reviewed_line=REVIEWED)
    assert (answer["outcome"], answer["reason"]) == ("skipped", reason)
    assert api.wire.requests == []


async def test_an_unknown_run_is_skipped(maker, host, api):
    assert await host.post(uuid.uuid4()) is None
    assert (await host.repost(uuid.uuid4(), reviewed_line=REVIEWED))["reason"] == "run_not_found"


# ── the re-post after a review ───────────────────────────────────────────────


async def test_a_repost_edits_the_existing_comment_with_the_reviewed_line(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    run = await _pr_run(maker, pid, RED)
    await host.post(run)
    assert REVIEWED not in api.ours()[0]
    answer = await host.repost(run, reviewed_line=REVIEWED)
    assert answer == {"outcome": "updated", "reason": None, "status_code": 200, "error_type": None}
    (body,) = api.ours()
    assert REVIEWED in body


async def test_a_repost_never_adds_a_comment(maker, host, api):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    answer = await host.repost(await _pr_run(maker, pid, RED), reviewed_line=REVIEWED)
    assert (answer["outcome"], answer["reason"]) == ("skipped", "no_prior_comment")
    assert api.wire.methods() == ["GET"] and api.ours() == []


@pytest.mark.parametrize(
    ("method", "failures", "expected", "recorded"),
    [
        ("EDIT", [httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow")],
         {"outcome": "timed_out", "status_code": None, "error_type": None}, None),
        ("EDIT", [httpx.Response(404, text="gone")],
         {"outcome": "failed", "status_code": 404, "error_type": None}, "HTTP 404: gone"),
        ("EDIT", [httpx.ConnectError("refused"), httpx.ConnectError("refused")],
         {"outcome": "failed", "status_code": None, "error_type": "ConnectError"}, "ConnectError: refused"),
        ("GET", [httpx.Response(401, text="bad token")],
         {"outcome": "failed", "status_code": 401, "error_type": "RuntimeError"}, "HTTP 401"),
    ],
    ids=["timeout", "rejected", "unreachable", "listing-refused"],
)
async def test_a_repost_that_fails_says_how(maker, host, api, method, failures, expected, recorded):
    pid = await add_project(maker)
    await _connect(maker, host, pid)
    run = await _pr_run(maker, pid, RED)
    await host.post(run)
    api.fail[host.edit_method if method == "EDIT" else method] = list(failures)
    answer = await host.repost(run, reviewed_line=REVIEWED)
    assert {key: answer[key] for key in expected} == expected
    last_error = (await _row(maker, host, pid)).last_error
    # A timeout is not a failure: nobody knows whether the edit landed.
    assert last_error is None if recorded is None else recorded in last_error


# ── GitLab only: the target resolver and the commit status ───────────────────

GITLAB = HOSTS[1]
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    ("connection", "kwargs", "reason"),
    [
        (None, {}, "no_integration"),
        ({"enabled": False}, {}, "integration_disabled"),
        ({"enabled": False}, {"require_enabled": False}, None),
        ({"project_path": "  "}, {}, "no_project_path"),
        ({"token": None}, {}, "no_token"),
        ({}, {}, None),
    ],
)
async def test_gitlab_target_names_the_missing_piece(maker, flags, connection, kwargs, reason):
    pid, other = await add_project(maker), await add_project(maker)
    await _connect(maker, GITLAB, other, token="other-projects-token")
    if connection is not None:
        await _connect(maker, GITLAB, pid, **connection)
    async with maker() as db:
        target = await gl.load_gitlab_target(db, str(pid), **kwargs)
    assert target.reason == reason
    assert target.pat == (TOKEN if reason is None else None)
    assert TOKEN not in repr(target)


async def test_gitlab_target_offline_reads_nothing(flags, monkeypatch):
    monkeypatch.setattr(gl.settings, "AI_OFFLINE_MODE", True)
    target = await gl.load_gitlab_target(None, uuid.uuid4())  # type: ignore[arg-type]
    assert (target.reason, target.pat) == ("offline_mode", None)


async def test_gitlab_commit_status_carries_the_verdict_and_records_a_refusal(maker, flags, monkeypatch):
    answers = [httpx.Response(201, json={}), httpx.Response(400, text="cannot transition")]
    wire = Wire(lambda _request: answers.pop(0))
    monkeypatch.setattr(gl, "create_integration_http_client", wire.client)
    pid = await add_project(maker)
    await _connect(maker, GITLAB, pid)
    run = await _pr_run(maker, pid, RED, commit_hash=SHA)
    assert await gl.post_commit_status_for_run(run) == {"posted": True, "status_code": 201, "state": "failed"}
    assert unquote(wire.requests[0].url.path) == f"/api/v4/projects/acme/webapp/statuses/{SHA}"
    assert wire.json(0)["description"] == "1/2 passed (50.0%)"
    assert (await _row(maker, GITLAB, pid)).last_posted_at is not None

    assert await gl.post_commit_status_for_run(run) == {"error": "HTTP 400", "status_code": 400}
    assert (await _row(maker, GITLAB, pid)).last_error == "HTTP 400: cannot transition"


async def test_gitlab_commit_status_survives_an_unreachable_host(maker, flags, monkeypatch):
    def refuse(_request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(gl, "create_integration_http_client", Wire(refuse).client)
    pid = await add_project(maker)
    await _connect(maker, GITLAB, pid, last_posted_at=T0 - timedelta(days=1))
    run = await _pr_run(maker, pid, RED, commit_hash=SHA)
    assert await gl.post_commit_status_for_run(run) == {"error": "refused"}
    row = await _row(maker, GITLAB, pid)
    assert row.last_error == "ConnectError: refused" and row.last_posted_at == T0 - timedelta(days=1)
