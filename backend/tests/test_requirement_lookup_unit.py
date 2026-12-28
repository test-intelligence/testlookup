"""TM-7 R3: looking requirement keys up in the project's tracker, in memory and without a tracker.

Requests go to ``integration_world_fakes.Wire``; no socket is opened. What is asked and with which sign-in, what an
answer means, when a run stops, what is kept, and what a lead can choose. That two look-ups of one project never run at
once is in ``tests/test_requirements_unit.py``; the statements are run again on PostgreSQL in
``tests/integration/test_requirement_lookup_postgres.py``.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import update

from app.core.config import settings
from app.models.postgres import Project, Requirement
from app.services import github_checks_service, github_target, gitlab_integration_service
from app.services import requirement_lookup_service as lookup
from app.services import requirement_vocab as vocab
from app.worker import requirement_lookup_runner as runner
from tests.integration_world_fakes import Wire
from tests.requirement_unit_world import audits, call, requirement, requirement_world, stored

JIRA = {"enabled": True, "domain": "jira.example.invalid", "email": "bot@example.invalid", "api_token": "j-token",
        "default_project_key": None}
GITHUB = SimpleNamespace(api_base="https://api.github.com", repo="acme/shop", pat="gh-token")
GITLAB = SimpleNamespace(reason=None, pat="gl-token", base_url="https://gitlab.example.invalid", project_path="acme/shop")


class Tracker(Wire):
    """Answers by the path's last part; an issue it does not have is a 404."""

    def __init__(self) -> None:
        super().__init__(self._issue)
        self.issues: dict = {}

    def _issue(self, request: httpx.Request) -> httpx.Response:
        answer = self.issues.get(request.url.path.rsplit("/", 1)[-1])
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def asked(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]


@pytest.fixture
async def world(monkeypatch):
    """The connections are given: ``jira`` is the instance's, ``github`` and ``gitlab`` are the project's (None: none)."""
    async with requirement_world(monkeypatch) as made:
        made.jira, made.github, made.gitlab, made.blocked = dict(JIRA), GITHUB, GITLAB, None
        made.wire, made.queued, made.queue_up = Tracker(), [], True

        async def _jira(_db):
            return dict(made.jira)

        async def _github_row(_db, _project_id):
            return SimpleNamespace(enabled=True) if made.github else None

        async def _github_target(_db, _project_id, **kwargs):
            assert kwargs == {"check_gate": False, "release_before_http": True}
            return SimpleNamespace(target=made.github if made.github.pat else None)

        async def _gitlab_allowed(_db, **_kwargs):
            return "gitlab" in made.on

        async def _gitlab_target(_db, _project_id):
            return made.gitlab

        async def _blocked(_url, **_kwargs):
            return made.blocked

        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
        monkeypatch.setattr(lookup, "resolve_jira_config", _jira)
        monkeypatch.setattr(github_checks_service, "get_integration", _github_row)
        monkeypatch.setattr(github_target, "resolve_github_target", _github_target)
        monkeypatch.setattr(gitlab_integration_service, "_post_allowed", _gitlab_allowed)
        monkeypatch.setattr(gitlab_integration_service, "load_gitlab_target", _gitlab_target)
        monkeypatch.setattr(lookup, "egress_block_reason", _blocked)
        monkeypatch.setattr(lookup, "create_integration_http_client", made.wire.client)
        monkeypatch.setattr(vocab, "LOOKUP_PAUSE_SECONDS", 0)
        monkeypatch.setattr(lookup, "queue_lookup", lambda project_id: made.queued.append(project_id) or made.queue_up)
        yield made


async def choose(world, tracker, *, by=None, expect=200):
    return await call(world, "PUT", "/traceability/look-up", by=by, expect=expect, json={
        "project_id": str(world.project.id), "tracker": tracker})


async def shown(world):
    return await call(world, "GET", "/traceability/look-up", by=world.vera, params={"project_id": str(world.project.id)})


async def now(world, *, expect=202, by=None):
    return await call(world, "POST", "/traceability/look-up", by=by, expect=expect, json={"project_id": str(world.project.id)})


async def write(world, statement):
    async with world.maker() as db:
        await db.execute(statement)
        await db.commit()


async def bind_jira(world, key="PAY"):
    await write(world, update(Project).where(Project.id == world.project.id).values(jira_project_key=key))


async def run(world, **kwargs):
    return await runner.run_project_lookup(world.maker, world.project.id, **kwargs)


def issue(summary, status="In Progress"):
    return {"fields": {"summary": summary, "status": {"name": status}}}


# ── a run ────────────────────────────────────────────────────────────────────


async def test_jira_is_asked_for_the_keys_of_the_projects_own_jira_project(world):
    await bind_jira(world)
    for key in ("pay-12", "PAY-13", "SHOP-1", "REQ-PAY-07", "PAY-404"):
        await requirement(world, key, title="What the lead wrote" if key == "pay-12" else None)
    await requirement(world, "PAY-99", status="retired")
    world.wire.issues = {"PAY-12": issue("Pay by card"), "PAY-13": {"fields": {"summary": 7, "status": "Done"}}}
    await choose(world, "jira")
    assert world.queued == [world.project.id]
    assert await run(world) == {"tracker": "jira", "due": 3, "looked_up": 3, "not_found": 1, "stopped": None}
    assert sorted(world.wire.asked()) == ["PAY-12", "PAY-13", "PAY-404"]
    first = world.wire.requests[0]
    assert (first.url.host, dict(first.url.params)) == ("jira.example.invalid", {"fields": "summary,status"})
    assert base64.b64decode(first.headers["authorization"].split()[1]) == b"bot@example.invalid:j-token"

    held = await stored(world)
    card = held["pay-12"]
    assert (card.title, card.tracker_title, card.tracker_status, card.tracker_error) == (
        "What the lead wrote", "Pay by card", "In Progress", None)
    assert card.tracker_url == "https://jira.example.invalid/browse/PAY-12"
    assert card.updated_at == world.t0                                          # an answer is no change of the requirement
    assert (held["PAY-13"].tracker_title, held["PAY-13"].tracker_status) == (None, None)       # not the text it should be
    assert held["PAY-404"].tracker_error == vocab.NO_ISSUE.format(name="Jira", issue="PAY-404")
    assert held["SHOP-1"].tracker_checked_at is None and held["PAY-99"].tracker_checked_at is None
    state = await shown(world)
    assert (state["tracker"], state["looked_up"], state["not_found"], state["error"]) == ("jira", 3, 1, None)

    # Asked today already: nothing is due until tomorrow, or until a lead wants it now.
    assert (await run(world))["due"] == 0
    await write(world, update(Requirement).where(Requirement.key == "PAY-13").values(
        tracker_checked_at=datetime.now(timezone.utc) - timedelta(hours=vocab.LOOKUP_REFRESH_HOURS + 1)))
    assert (await run(world))["due"] == 1
    assert (await run(world, everything=True))["due"] == 3


async def test_github_issues_but_not_its_pull_requests(world):
    for key in ("#12", "GH-13", "acme/shop#14", "other/repo#15"):
        await requirement(world, key)
    world.wire.issues = {
        "12": {"title": "Pay by card", "state": "open", "html_url": "https://github.com/acme/shop/issues/12"},
        "13": {"title": "A change", "state": "open", "pull_request": {"url": "x"}},
        "14": {"title": "Refund", "state": "closed", "html_url": "https://evil.example/14"},
    }
    await choose(world, "github")
    assert (await run(world))["looked_up"] == 3
    assert {request.url.path for request in world.wire.requests} == {f"/repos/acme/shop/issues/{n}" for n in (12, 13, 14)}
    assert world.wire.requests[0].headers["authorization"] == "Bearer gh-token"
    held = await stored(world)
    assert (held["#12"].tracker_title, held["#12"].tracker_status, held["#12"].tracker_url) == (
        "Pay by card", "open", "https://github.com/acme/shop/issues/12")
    assert (held["GH-13"].tracker_error, held["GH-13"].tracker_title) == (vocab.PULL_REQUEST.format(issue="#13"), None)
    assert (held["acme/shop#14"].tracker_title, held["acme/shop#14"].tracker_url) == ("Refund", None)   # not on GitHub


async def test_gitlab_issues(world):
    for key in ("GL-7", "ACME/shop#8"):
        await requirement(world, key)
    world.wire.issues = {
        "7": {"title": "Seven", "state": "opened", "web_url": "https://gitlab.example.invalid/acme/shop/-/issues/7"}}
    await choose(world, "gitlab")
    await run(world)
    assert world.wire.requests[0].url.raw_path.startswith(b"/api/v4/projects/acme%2Fshop/issues/")
    assert world.wire.requests[0].headers["private-token"] == "gl-token"
    held = await stored(world)
    assert (held["GL-7"].tracker_status, held["GL-7"].tracker_url) == (
        "opened", "https://gitlab.example.invalid/acme/shop/-/issues/7")
    assert held["ACME/shop#8"].tracker_error == vocab.NO_ISSUE.format(name="GitLab", issue="#8")


@pytest.mark.parametrize("answer, sentence", [
    (httpx.Response(429), vocab.SLOW_DOWN.format(name="GitHub")),
    (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), vocab.SLOW_DOWN.format(name="GitHub")),
    (httpx.Response(403, headers={"retry-after": "60"}), vocab.SLOW_DOWN.format(name="GitHub")),
    (httpx.Response(403), vocab.SIGN_IN_REFUSED.format(name="GitHub", status=403)),
    (httpx.Response(401), vocab.SIGN_IN_REFUSED.format(name="GitHub", status=401)),
    (httpx.Response(503), vocab.NOT_ANSWERED.format(name="GitHub", what="HTTP 503")),
    (httpx.Response(200, text="<html>Sign in</html>"), vocab.NOT_ANSWERED.format(name="GitHub", what="HTTP 200")),
    (httpx.ConnectTimeout("10.0.0.1 did not answer"), vocab.NOT_ANSWERED.format(name="GitHub", what="ConnectTimeout")),
], ids=["too-many", "limit-used-up", "wait", "forbidden", "refused", "down", "not-the-api", "no-answer"])
async def test_a_tracker_that_stops_answering_stops_the_run_and_keeps_what_it_said(world, answer, sentence):
    for number in (1, 2, 3):
        await requirement(world, f"#{number}")
    good = {"title": "One", "state": "open", "html_url": "https://github.com/acme/shop/issues/1"}
    world.wire.issues = {"1": good, "2": answer, "3": good}
    await choose(world, "github")
    assert await run(world) == {"tracker": "github", "due": 3, "looked_up": 1, "not_found": 0, "stopped": sentence}
    assert world.wire.asked() == ["1", "2"] and (await shown(world))["error"] == sentence
    world.wire.issues["2"] = good
    assert (await run(world))["looked_up"] == 2
    assert world.wire.asked()[2:] == ["2", "3"] and (await shown(world))["error"] is None


async def test_a_run_saves_as_it_goes_and_ends_in_time(world, monkeypatch):
    for number in (1, 2, 3):
        await requirement(world, f"#{number}")
    world.wire.issues = {str(number): {"title": f"Issue {number}", "state": "open"} for number in (1, 2, 3)}
    await choose(world, "github")
    assert await run(world, max_seconds=0) == {"tracker": "github", "due": 3, "looked_up": 0, "not_found": 0, "stopped": None}
    assert world.wire.requests == []

    monkeypatch.setattr(runner, "_SAVE_EVERY", 2)
    saved = []
    real = lookup.keep

    async def keep(db, project_id, tracker, answers, **kwargs):
        saved.append(len(answers))
        await real(db, project_id, tracker, answers, **kwargs)

    monkeypatch.setattr(lookup, "keep", keep)
    assert (await run(world))["looked_up"] == 3
    assert saved == [2, 1] and {row.tracker_title for row in (await stored(world)).values()} == {"Issue 1", "Issue 2", "Issue 3"}
    monkeypatch.setattr(vocab, "LOOKUPS_PER_RUN", 2)
    assert (await run(world, everything=True))["due"] == 2


async def test_an_answer_for_a_tracker_that_is_no_longer_chosen_is_dropped(world):
    row = await requirement(world, "#1")
    await choose(world, "gitlab")
    async with world.maker() as db:
        at = datetime.now(timezone.utc)
        await lookup.keep(db, world.project.id, "github", [(row.id, lookup.Answer(title="Old"))], now=at)
        await lookup.finish(db, world.project.id, "github", now=at, error="Old")
        await db.commit()
    assert (await stored(world))["#1"].tracker_title is None
    assert ((await shown(world))["checked_at"], (await shown(world))["error"]) == (None, None)


async def test_nothing_is_asked_when_it_may_not_be(world, monkeypatch):
    await requirement(world, "#1")
    assert await run(world) == {"skipped": "off"}                                # nobody chose a tracker
    await choose(world, "github")
    world.blocked = "blocked_target:10.0.0.1"
    refused = vocab.HOST_REFUSED.format(name="GitHub")
    assert await run(world) == {"tracker": "github", "due": 0, "looked_up": 0, "not_found": 0, "stopped": refused}
    world.blocked = None
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert (await run(world))["stopped"] == vocab.OFFLINE
    state = await shown(world)
    assert {one["reason"] for one in state["trackers"]} == {vocab.OFFLINE} and state["error"] == vocab.OFFLINE
    assert (await now(world, expect=409))["detail"] == vocab.OFFLINE
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    world.on.discard("test_case_requirement_traceability")
    assert await run(world) == {"skipped": "off"}
    assert world.wire.requests == []


# ── the setting ──────────────────────────────────────────────────────────────


async def test_only_a_connected_tracker_can_be_chosen(world):
    assert (await choose(world, "jira", expect=409))["detail"] == vocab.JIRA_NO_KEY
    for missing in ("enabled", "email", "api_token", "domain"):
        world.jira = {**JIRA, missing: None}
        assert (await choose(world, "jira", expect=409))["detail"] == vocab.JIRA_OFF, missing
    world.github = None
    assert (await choose(world, "github", expect=409))["detail"] == vocab.GITHUB_OFF
    world.gitlab = SimpleNamespace(**{**vars(GITLAB), "reason": "no_token"})
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.NO_TOKEN.format(name="GitLab")
    world.gitlab = SimpleNamespace(**{**vars(GITLAB), "project_path": ""})
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.GITLAB_OFF
    world.gitlab = GITLAB
    world.on.discard("gitlab")
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.GITLAB_OFF
    assert (await choose(world, "trello", expect=422))["detail"] == vocab.TRACKER_INVALID
    assert world.queued == [] and (await shown(world))["tracker"] is None
    assert [(one["name"], one["available"]) for one in (await shown(world))["trackers"]] == [
        ("Jira", False), ("GitHub", False), ("GitLab", False)]


async def test_a_github_connection_without_a_working_token_is_told_by_the_run(world):
    await requirement(world, "#1")
    await choose(world, "github")
    world.github = SimpleNamespace(**{**vars(GITHUB), "pat": None})
    assert (await run(world))["stopped"] == vocab.NO_TOKEN.format(name="GitHub") and world.wire.requests == []


async def test_a_lead_chooses_and_a_change_drops_the_old_answers(world):
    await requirement(world, "#1")
    world.wire.issues = {"1": {"title": "One", "state": "open"}}
    await choose(world, "github")
    await run(world)
    assert (await stored(world))["#1"].tracker_title == "One"
    await choose(world, "github")                                               # as it was: nothing is asked again
    assert len(world.queued) == 1
    await choose(world, "gitlab")
    row = (await stored(world))["#1"]
    assert (row.tracker, row.tracker_title, row.tracker_status, row.tracker_checked_at) == (None, None, None, None)
    assert row.updated_at == world.t0
    off = await choose(world, None)
    assert (off["tracker"], off["checked_at"], off["looked_up"], len(world.queued)) == (None, None, 0, 2)
    assert sorted(await audits(world), key=str) == [
        ("requirement_look_up_changed", "Requirements are looked up in GitHub"),
        ("requirement_look_up_changed", "Requirements are looked up in GitLab"),
        ("requirement_look_up_changed", "Requirements are no longer looked up"),
    ]
    await choose(world, "github", by=world.vera, expect=403)
    await choose(world, "github", by=world.otto, expect=403)
    await call(world, "GET", "/traceability/look-up", expect=422)                # no project


async def test_look_up_now_says_when_it_cannot(world):
    assert (await now(world, expect=409))["detail"] == vocab.LOOKUP_OFF
    await choose(world, "github")
    assert await now(world) == {"queued": True} and len(world.queued) == 2
    world.queue_up = False
    assert "task queue is unavailable" in (await now(world, expect=503))["detail"]
    await now(world, by=world.vera, expect=403)


# ── every hour ───────────────────────────────────────────────────────────────


async def test_the_hourly_look_up_goes_on_after_a_project_that_fails(world, monkeypatch):
    from app.db import postgres as app_postgres
    from app.worker import tasks

    locks = []

    async def _lock(key, **_kwargs):
        locks.append(key)
        return "acquired"

    async def _unlock(key, _owner):
        locks.append(f"-{key}")

    async def _run(_factory, project_id, *, everything, max_seconds):
        assert everything is False and 0 < max_seconds <= vocab.LOOKUP_MAX_SECONDS
        if project_id == world.other.id:
            raise RuntimeError("the database is away")
        return {"tracker": "github", "due": 3, "looked_up": 2, "not_found": 1, "stopped": "it stopped"}

    monkeypatch.setattr(tasks, "_claim_sweep_lock", _lock)
    monkeypatch.setattr(tasks, "_release_sweep_lock", _unlock)
    monkeypatch.setattr(app_postgres, "AsyncSessionLocal", world.maker)
    monkeypatch.setattr(runner, "run_project_lookup", _run)
    assert (await tasks._look_up_all_projects(owner="beat"))["projects"] == 0
    await write(world, update(Project).values(requirement_tracker="github"))
    await write(world, update(Project).where(Project.id == world.project.id).values(requirement_tracker_checked_at=world.t0))
    async with world.maker() as db:                                              # the one that never was asked goes first
        assert await lookup.projects_to_look_up(db) == [world.other.id, world.project.id]
    assert await tasks._look_up_all_projects(owner="beat") == {
        "projects": 1, "looked_up": 2, "not_found": 1, "stopped": 1, "failed": 1, "left": 0}
    mine, theirs = f"requirement-lookup:{world.project.id}", f"requirement-lookup:{world.other.id}"
    assert locks == [theirs, f"-{theirs}", mine, f"-{mine}"]                     # the lock of a failed one is given back

    monkeypatch.setattr(vocab, "LOOKUP_MAX_SECONDS", 0)
    assert (await tasks._look_up_all_projects(owner="beat"))["left"] == 2
    await write(world, update(Project).where(Project.id == world.other.id).values(is_active=False))
    async with world.maker() as db:
        assert await lookup.projects_to_look_up(db) == [world.project.id]
