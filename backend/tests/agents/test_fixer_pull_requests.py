"""Opening a fixer pull request, following it to its end, and the diagnosis it starts from.

``GitHub`` is an in-memory repository behind ``httpx.MockTransport`` that keeps GitHub's own rules: a branch can be
created once (422 after that) and a file is only replaced when the request names its current blob.
"""
from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.agents.fixer import pipeline, workflow
from app.agents.fixer.state import FixCandidate
from app.core.config import settings
from app.db import postgres
from app.models.postgres import (
    AgentInvestigation,
    AIAnalysis,
    AIFeedback,
    FixAttempt,
    FlakyQuarantineRequest,
    GitHubIntegration,
    TestCase,
    TestRun,
)
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

P, Q = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99)
PATH = "tests/test_pay.py"
BEFORE = "def test_pay():\n    sleep(1)\n    assert paid()\n"
AFTER = "def test_pay():\n    wait_for(paid)\n    assert paid()\n"
PATCH = (f"--- a/{PATH}\n+++ b/{PATH}\n@@ -1,3 +1,3 @@\n def test_pay():\n-    sleep(1)\n+    wait_for(paid)\n"
         "     assert paid()\n")
CANDIDATE = FixCandidate(test_fingerprint="f" * 32, test_name="test_pay", suite_name="s", flip_rate=0.25,
                         flip_window_size=20)


class GitHub:
    def __init__(self):
        self.default, self.branches, self.pulls = "trunk", {"trunk": {PATH: BEFORE}}, []
        self.fail: dict[str, httpx.Response] = {}
        self.requests: list[httpx.Request] = []

    @staticmethod
    def sha(text):
        return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path.removeprefix("/repos/acme/app")
        body = json.loads(request.content) if request.content else {}
        for key, response in self.fail.items():
            if f"{request.method} {path}".startswith(key):
                return response
        if path == "":
            return httpx.Response(200, json={"default_branch": self.default})
        if path.startswith("/git/ref/heads/"):
            return httpx.Response(200, json={"object": {"sha": "base"}})
        if path == "/git/refs":
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.branches[name] = dict(self.branches[self.default])
            return httpx.Response(201, json={})
        if path.startswith("/contents/"):
            files = self.branches[body.get("branch") or request.url.params["ref"]]
            name = path.removeprefix("/contents/")
            if request.method == "GET":
                return httpx.Response(200, json={
                    "sha": self.sha(files[name]), "content": base64.b64encode(files[name].encode()).decode()})
            if body["sha"] != self.sha(files[name]):
                return httpx.Response(409, json={"message": f"{name} does not match"})
            files[name] = base64.b64decode(body["content"]).decode()
            return httpx.Response(200, json={})
        if path == "/pulls" and request.method == "GET":
            head = request.url.params["head"].removeprefix("acme:")
            assert request.url.params["state"] == "open"
            return httpx.Response(200, json=[p for p in self.pulls if p["head"] == head and p.get("state") != "closed"])
        if path == "/pulls":
            self.pulls.append(body)
            number = 6 + len(self.pulls)
            return httpx.Response(201, json={"html_url": f"https://gh.example/pr/{number}", "number": number})
        return httpx.Response(200, json=self.pulls[0] if self.pulls else {})


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()

    async def allowed(_url, **_kw):
        return None

    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_k: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", allowed)
    return fake


async def open_pr(**over):
    return await pipeline.open_draft_pr(**{
        "api_base_url": "https://api.gh.example/", "repo_owner": "acme", "repo_name": "app", "pat": "tok-1",
        "candidate": CANDIDATE, "patch": PATCH, "validation": {"passed": 5, "reruns": 5}, "reasoning": "Slow poll.",
        "ledger_deep_link": "https://tl.example/runs/1", "runner_type": "docker", **over})


# ── Opening ──────────────────────────────────────────────────────────────────


async def test_the_fix_goes_to_its_own_branch_and_a_draft_against_the_default_branch(github):
    assert await open_pr() == {"pr_url": "https://gh.example/pr/7", "pr_number": 7}
    [pull] = github.pulls
    branch = "testlookup/fix-flaky-" + "f" * 12
    assert (pull["draft"], pull["base"], pull["head"]) == (True, "trunk", branch)
    assert "5/5" in pull["title"]
    assert github.branches[branch][PATH] == AFTER
    assert github.branches["trunk"][PATH] == BEFORE


@pytest.mark.parametrize("step, reason", [
    ("GET /git/ref", "base ref HTTP 500"), ("POST /git/refs", "branch create HTTP 500"),
    ("GET /contents", "content GET"), ("PUT /contents", "content PUT"),
])
async def test_no_pull_request_is_opened_after_a_failed_step(github, step, reason):
    github.fail[step] = httpx.Response(500)
    result = await open_pr()
    assert reason in result["error"] and github.pulls == []


async def test_a_patch_that_no_longer_matches_the_file_changes_nothing(github):
    github.branches["trunk"][PATH] = "rewritten = True\n"
    assert "context mismatch" in (await open_pr())["error"]
    assert not [r for r in github.requests if r.method == "PUT"] and github.pulls == []


async def test_a_refused_pull_request_reports_githubs_message_only(github):
    github.fail["POST /pulls"] = httpx.Response(
        422, json={"message": "Draft pull requests are not supported", "documentation_url": "https://docs.example"})
    error = (await open_pr())["error"]
    assert "Draft pull requests are not supported" in error and "docs.example" not in error


async def test_a_blocked_address_is_never_contacted(github, monkeypatch):
    async def blocked(_url, **_kw):
        return "private address"

    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", blocked)
    assert "private address" in (await open_pr())["error"]
    assert await pipeline.fetch_default_branch(
        api_base_url="http://10.0.0.1", repo_owner="acme", repo_name="app", pat="tok-1") is None
    assert github.requests == []


BRANCH = "testlookup/fix-flaky-" + "f" * 12
SECOND_PATCH = PATCH.replace("wait_for(paid)", "wait_for(paid, 30)")


async def test_a_second_attempt_gets_a_branch_and_a_pull_request_of_its_own(github):
    await open_pr()
    github.pulls[0]["state"] = "closed"
    github.branches[BRANCH]["notes.txt"] = "a person's commit"

    assert await open_pr(patch=SECOND_PATCH) == {"pr_url": "https://gh.example/pr/8", "pr_number": 8}
    assert github.pulls[1]["head"] == f"{BRANCH}-2"
    assert github.branches[f"{BRANCH}-2"] == {PATH: AFTER.replace("wait_for(paid)", "wait_for(paid, 30)")}
    assert github.branches[BRANCH] == {PATH: AFTER, "notes.txt": "a person's commit"}, "the first branch was rewritten"


async def test_a_fix_still_in_review_is_left_alone(github):
    await open_pr()
    writes = len([r for r in github.requests if r.method == "PUT"])
    assert "still open" in (await open_pr(patch=SECOND_PATCH))["skipped"]
    assert len(github.pulls) == 1 and list(github.branches) == ["trunk", BRANCH]
    assert len([r for r in github.requests if r.method == "PUT"]) == writes


@pytest.mark.parametrize("step, response, reason", [
    ("POST /git/refs", httpx.Response(422, json={"message": "Object does not exist"}), "branch create HTTP 422"),
    ("GET /pulls", httpx.Response(502), "pull list HTTP 502"),
])
async def test_an_unclear_answer_about_the_branch_opens_nothing(github, step, response, reason):
    await open_pr()
    github.fail[step] = response
    assert (await open_pr(patch=SECOND_PATCH))["error"] == reason
    assert len(github.pulls) == 1


async def test_the_search_for_a_free_branch_ends(github, monkeypatch):
    monkeypatch.setattr(pipeline, "_MAX_FIX_BRANCHES", 2)
    for _ in range(2):
        await open_pr()
        github.pulls[-1]["state"] = "closed"
    assert "2 earlier fix branches" in (await open_pr())["error"]
    assert list(github.branches) == ["trunk", BRANCH, f"{BRANCH}-2"]


@pytest.mark.parametrize("response, expected", [
    (None, "trunk"), (httpx.Response(404), None), (httpx.Response(200, text="<html>"), None),
    (httpx.Response(200, json={}), None),
])
async def test_the_default_branch_is_unknown_when_github_does_not_say(github, response, expected):
    if response is not None:
        github.fail["GET "] = response
    assert await pipeline.fetch_default_branch(
        api_base_url="https://api.gh.example", repo_owner="acme", repo_name="app", pat="tok-1") == expected


@pytest.mark.parametrize("base, hunks, expected", [
    ("a\r\nb\r\nc\r\n", "@@ -1,2 +1,2 @@\n a\r\n-b\r\n+B\r\n", "a\r\nB\r\nc\r\n"),
    ("a\r\nb\r\n", "@@ -1 +1 @@\n-a\n+A\n", None),
    ("a\nb", "@@ -2 +2 @@\n-b\n\\ No newline at end of file\n+b\n", "a\nb\n"),
    ("a\nb\n", "@@ -2 +2 @@\n-b\n+B\n\\ No newline at end of file\n", "a\nB"),
    ("a\nb", "@@ -1,2 +1,2 @@\n-a\n+A\n b\n\\ No newline at end of file\n", "A\nb"),
    ("a\n", "@@ -1 +0,0 @@\n-a\n", ""),
], ids=["Windows line ends stay", "other line ends do not match", "a last line end is added", "it is taken away",
        "it stays missing", "nothing is left"])
def test_the_line_ends_are_those_git_writes(base, hunks, expected):
    assert pipeline.apply_unified_diff(base, hunks) == expected


# ── With a database ──────────────────────────────────────────────────────────


@pytest.fixture
async def db(monkeypatch, github):
    async def token(_db, project_id, **_kw):
        return SimpleNamespace(token=f"tok-{project_id.int >> 99}")

    accept_str_uuids(monkeypatch)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.github_auth.get_github_token", token)
    async with sqlite_sessions(AgentInvestigation, AIAnalysis, AIFeedback, FixAttempt, FlakyQuarantineRequest,
                               GitHubIntegration, TestCase, TestRun) as sessions:
        for module in (postgres, workflow):
            monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        async with sessions() as session:
            yield session


def integration(project=P, **kw):
    return GitHubIntegration(**{"project_id": project, "enabled": True, "repo_owner": "acme", "repo_name": "app",
                                "api_base_url": "https://api.gh.example", **kw})


async def analysed(db, fingerprint, project=P):
    run, case = uuid.uuid4(), uuid.uuid4()
    db.add_all([TestRun(id=run, project_id=project, build_number="1", status="FAILED"),
                TestCase(id=case, test_run_id=run, test_name="t", test_fingerprint=fingerprint, status="FAILED"),
                AIAnalysis(test_case_id=case, failure_category="FLAKY")])


def attempt(fingerprint="fp", project=P, **kw):
    return FixAttempt(**{"project_id": project, "fixer_run_id": uuid.uuid4(), "test_fingerprint": fingerprint,
                         "status": "pr_opened", "pr_state": "open", "pr_number": 7, **kw})


@pytest.mark.parametrize("pull, state, outcome", [
    ({"state": "closed", "merged_at": "2026-01-01T00:00:00Z"}, "merged", "CORRECT"),
    ({"state": "closed", "merged_at": None}, "closed", "INCORRECT"),
    ({"state": "open"}, "open", None),
])
async def test_a_finished_pull_request_teaches_the_classifier_once(db, github, pull, state, outcome):
    github.pulls = [pull]
    row = attempt()
    await analysed(db, "fp")
    db.add_all([integration(), row])
    await db.commit()
    for _ in range(2):
        await pipeline.poll_open_fixer_prs()
    await db.refresh(row)
    assert row.pr_state == state
    feedback = (await db.execute(select(AIFeedback))).scalars().all()
    assert len(feedback) == (outcome is not None)
    if outcome:
        assert feedback[0].source == "fix_outcome"
        assert str(getattr(feedback[0].rating, "value", feedback[0].rating)).upper() == outcome


async def test_a_finished_pull_request_without_an_analysis_frees_its_place(db, github):
    """There is nothing to grade, so it stayed "open" for good and held one of ``max_concurrent_open_prs``."""
    github.pulls = [{"state": "closed", "merged_at": None}]
    db.add_all([integration(), attempt()])
    await db.commit()
    assert await pipeline.poll_open_fixer_prs() == {"checked": 1, "merged": 0, "closed": 1}
    assert (await db.execute(select(FixAttempt.pr_state))).scalars().all() == ["closed"]
    assert (await db.execute(select(AIFeedback))).scalars().all() == []


async def test_each_project_is_polled_with_its_own_token_and_a_disabled_one_is_left_alone(db, github):
    github.pulls = [{"state": "open"}]
    db.add_all([integration(P), integration(Q, enabled=False), attempt(project=P), attempt(project=Q),
                attempt(project=P, pr_state="merged"), attempt(project=P, pr_number=None)])
    await db.commit()
    assert await pipeline.poll_open_fixer_prs() == {"checked": 1, "merged": 0, "closed": 0}
    assert [r.headers["authorization"] for r in github.requests] == ["Bearer tok-1"]


async def test_offline_polls_nothing_and_offers_no_github_context(db, github, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    db.add_all([integration(), attempt()])
    await db.commit()
    assert (await pipeline.poll_open_fixer_prs())["checked"] == 0
    assert await workflow._github_ctx(P) is None
    assert github.requests == []


async def test_the_github_context_belongs_to_the_project_and_needs_an_enabled_integration(db, github, monkeypatch):
    db.add_all([integration(P, repo_owner="acme"), integration(Q, enabled=False)])
    await db.commit()
    context = await workflow._github_ctx(P)
    assert (context["default_branch"], context["pat"], context["repo_owner"]) == ("trunk", "tok-1", "acme")
    assert context["repository_archive_url"] == "https://api.gh.example/repos/acme/app/tarball"
    assert await workflow._github_ctx(Q) is None
    assert await workflow._github_ctx(uuid.uuid4()) is None

    async def no_token(*_a, **_k):
        return None

    monkeypatch.setattr("app.services.github_auth.get_github_token", no_token)
    assert await workflow._github_ctx(P) is None


# ── Which tests are tried ────────────────────────────────────────────────────


async def test_tests_without_attempts_left_come_last_and_take_no_place(db):
    for name, flip_rate in (("tried a", 0.9), ("tried b", 0.8), ("tried c", 0.7), ("once", 0.6), ("fresh", 0.5), ("calm", 0.1)):
        db.add(FlakyQuarantineRequest(project_id=P, test_fingerprint=name, status="QUARANTINED", flip_rate=flip_rate))
        db.add_all([attempt(name, status="failed_validation", pr_state=None)
                    for _ in range({"tried": 2, "once": 1}.get(name.split()[0], 0))])
    db.add_all([attempt("fresh", Q, status="error", pr_state=None) for _ in range(2)])
    await db.commit()
    chosen = await pipeline.select_candidates(db, P, max_tests=2, max_attempts=2)
    assert [(c.test_fingerprint, c.prior_attempts) for c in chosen] == [("once", 1), ("fresh", 0), ("tried a", 2), ("tried b", 2)]


async def test_a_test_whose_fix_is_in_review_is_not_tried_again_until_it_is_closed(db):
    names = ("in review", "closed", "in review elsewhere", "never tried")
    db.add_all([FlakyQuarantineRequest(project_id=P, test_fingerprint=name, status="QUARANTINED") for name in names])
    db.add_all([attempt("in review"), attempt("closed", pr_state="closed"), attempt("in review elsewhere", project=Q)])
    await db.commit()
    assert {c.test_fingerprint: c.prior_attempts for c in await pipeline.select_candidates(db, P)} == {
        "closed": 1, "in review elsewhere": 0, "never tried": 0}


# ── The diagnosis ────────────────────────────────────────────────────────────


@pytest.fixture
def no_memory(monkeypatch):
    async def recall(*_a, **_k):
        return {"has_history": False}

    monkeypatch.setattr("app.services.memory_recall.recall_failure_history", recall)


def verdict(project, narrative, *, day=1, status="completed"):
    return AgentInvestigation(project_id=project, run_id=uuid.uuid4(), status=status, budget={}, spend={},
                              hypotheses=[], cluster_member_test_ids=[], verdict={"narrative": narrative},
                              created_at=datetime(2026, 1, day, tzinfo=timezone.utc))


async def test_the_diagnosis_uses_the_projects_latest_finished_verdict(db, no_memory):
    db.add_all([verdict(P, "old verdict"), verdict(P, "new verdict", day=2), verdict(P, "partial", day=3,
                status="failed"), verdict(Q, "other project", day=4)])
    await db.commit()
    diagnosis = await pipeline.gather_diagnosis(db, P, CANDIDATE)
    assert "new verdict" in diagnosis["text"]
    assert not any(word in diagnosis["text"] for word in ("old verdict", "partial", "other project"))
    assert "25% over 20 runs" in diagnosis["text"]
    assert diagnosis["sources"] == ["flip_history", "investigation"]


async def test_no_signal_and_a_broken_memory_still_give_a_diagnosis(db, monkeypatch):
    async def broken(*_a, **_k):
        raise ConnectionError("vector store is down")

    monkeypatch.setattr("app.services.memory_recall.recall_failure_history", broken)
    diagnosis = await pipeline.gather_diagnosis(db, P, FixCandidate(
        test_fingerprint="f", test_name="t", suite_name=None, flip_rate=None, flip_window_size=None))
    assert "No prior diagnosis" in diagnosis["text"] and diagnosis["sources"] == []
