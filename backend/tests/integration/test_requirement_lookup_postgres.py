"""TM-7 R3 against real PostgreSQL: requirement titles and statuses from the project's tracker.

The tracker itself is an in-process answer: nothing opens a socket.

* nothing is asked until a QA lead chooses a connected tracker, nor in offline mode;
* only a key that names an issue of the project's own tracker is asked for,
  with the connection's credential, and the answer is kept beside what people wrote;
* a tracker that refuses or asks for fewer requests stops the run; the project
  says why, and the next run goes on with the keys that were not asked;
* a key is asked for once a day, or when a lead wants it now.
"""
from __future__ import annotations

import base64
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import delete, select, update

from app.core.config import settings
from app.models.postgres import Project, Requirement, SecretRef, TestCaseAuditLog as AuditRow
from app.services import feature_flags, github_checks_service, gitlab_integration_service
from app.services import requirement_lookup_service as lookup
from app.services import requirement_vocab as vocab
from app.worker import requirement_lookup_runner as runner
from tests.integration.plan_run_world import call, plan_run_world
from tests.integration_world_fakes import Wire

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

JIRA = {"enabled": True, "domain": "jira.example.invalid", "email": "bot@example.invalid", "api_token": "j-token",
        "default_project_key": None}
FLAGS = {"test_case_requirement_traceability", "gitlab"}


class Tracker(Wire):
    """Answers by the path's last part; a missing one is a 404."""

    def __init__(self) -> None:
        super().__init__(self._issue)
        self.issues: dict[str, httpx.Response | dict] = {}

    def _issue(self, request: httpx.Request) -> httpx.Response:
        answer = self.issues.get(request.url.path.rsplit("/", 1)[-1])
        if answer is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def asked(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        real = feature_flags.is_enabled
        made.on = set(FLAGS)

        async def _is_enabled(key, **kwargs):
            return key in made.on if key in FLAGS else await real(key, **kwargs)

        async def _no_block(url, **_kwargs):
            return made.blocked

        async def _jira(_db):
            return dict(made.jira)

        made.blocked, made.jira, made.wire, made.queued = None, dict(JIRA), Tracker(), []
        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
        monkeypatch.setattr(lookup, "egress_block_reason", _no_block)
        monkeypatch.setattr(lookup, "resolve_jira_config", _jira)
        monkeypatch.setattr(lookup, "create_integration_http_client", made.wire.client)
        monkeypatch.setattr(vocab, "LOOKUP_PAUSE_SECONDS", 0)
        from app.routers import test_management_requirements as routes

        monkeypatch.setattr(routes, "_queue_lookup", lambda project_id: made.queued.append(project_id) or "task-1")
        try:
            yield made
        finally:
            async with made.factory() as session:
                await session.execute(delete(SecretRef).where(SecretRef.key_name.contains(str(made.project.id))))
                await session.commit()


async def requirement(world, key, **fields):
    return await call(world, "POST", "/requirements", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "key": key, **fields})


async def choose(world, tracker, *, by=None, expect=200):
    return await call(world, "PUT", "/traceability/look-up", user=by or world.lena, expect=expect, json={
        "project_id": str(world.project.id), "tracker": tracker})


async def shown(world, by=None, expect=200):
    return await call(world, "GET", "/traceability/look-up", user=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id)})


async def bind_jira(world, key="PAY"):
    async with world.factory() as session:
        await session.execute(update(Project).where(Project.id == world.project.id).values(jira_project_key=key))
        await session.commit()


async def connect_github(world, **over):
    async with world.factory() as session:
        await github_checks_service.upsert_integration(session, **{
            "project_id": world.project.id, "actor": world.lena, "enabled": True, "repo_owner": "acme",
            "repo_name": "shop", "api_base_url": "https://api.github.com", "pat": "gh-token", **over})
        await session.commit()


async def connect_gitlab(world, **over):
    async with world.factory() as session:
        await gitlab_integration_service.upsert_integration(session, **{
            "project_id": world.project.id, "actor": world.lena, "enabled": True,
            "base_url": "https://gitlab.example.invalid", "project_path": "acme/shop", "token": "gl-token", **over})
        await session.commit()


async def run(world, **kwargs):
    return await runner.run_project_lookup(world.factory, world.project.id, **kwargs)


async def rows(world):
    async with world.factory() as session:
        found = await session.execute(select(Requirement).where(Requirement.project_id == world.project.id))
        return {row.key: row for row in found.scalars().all()}


def issue(summary, status="In Progress"):
    return {"key": "x", "fields": {"summary": summary, "status": {"name": status}}}


async def test_jira_issues_of_the_projects_own_jira_project(world):
    await bind_jira(world)
    mine = await requirement(world, "pay-12", title="What the lead wrote")
    for key in ("PAY-13", "SHOP-1", "REQ-PAY-07", "PAY-404"):
        await requirement(world, key)
    world.wire.issues = {"PAY-12": issue("Pay by card"), "PAY-13": issue("Refund\x00 a payment", "Done")}
    answer = await choose(world, "jira")
    assert (answer["tracker"], answer["checked_at"], world.queued) == ("jira", None, [world.project.id])
    assert {one["tracker"]: one["available"] for one in answer["trackers"]} == {"jira": True, "github": False, "gitlab": False}

    assert await run(world) == {"tracker": "jira", "due": 3, "looked_up": 3, "not_found": 1, "stopped": None}
    assert sorted(world.wire.asked()) == ["PAY-12", "PAY-13", "PAY-404"]      # not another Jira project's, not REQ-PAY-07
    first = world.wire.requests[0]
    assert first.url.host == "jira.example.invalid" and first.url.params["fields"] == "summary,status"
    assert base64.b64decode(first.headers["authorization"].split()[1]) == b"bot@example.invalid:j-token"

    read = await call(world, "GET", f"/requirements/{mine['id']}", user=world.vera)
    assert (read["title"], read["updated_at"], read["source"]) == ("What the lead wrote", mine["updated_at"], "manual")
    assert {name: read["tracker"][name] for name in ("tracker", "title", "status", "url", "error")} == {
        "tracker": "jira", "title": "Pay by card", "status": "In Progress",
        "url": "https://jira.example.invalid/browse/PAY-12", "error": None}
    matrix = await call(world, "GET", "/traceability/matrix", user=world.vera, params={"project_id": str(world.project.id)})
    titles = {item["key"]: (item["title"], (item["tracker"] or {}).get("error")) for item in matrix["items"]}
    assert titles["PAY-13"] == ("Refund  a payment", None) or titles["PAY-13"] == ("Refund a payment", None)
    assert titles["PAY-404"] == (None, vocab.NO_ISSUE.format(name="Jira", issue="PAY-404")) and titles["SHOP-1"] == (None, None)
    state = await shown(world)
    assert (state["looked_up"], state["not_found"], state["error"]) == (3, 1, None) and state["checked_at"]

    # Asked today already: nothing is due until tomorrow, or until a lead wants it now.
    assert (await run(world))["due"] == 0
    async with world.factory() as session:
        await session.execute(update(Requirement).where(Requirement.key == "PAY-13").values(
            tracker_checked_at=datetime.now(timezone.utc) - timedelta(hours=25)))
        await session.commit()
    assert (await run(world))["due"] == 1
    assert (await run(world, everything=True))["due"] == 3


async def test_github_issues_and_not_its_pull_requests(world):
    await connect_github(world)
    for key in ("#12", "GH-13", "acme/shop#14", "other/repo#15", "REQ-1"):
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
    held = await rows(world)
    assert (held["#12"].tracker_title, held["#12"].tracker_status, held["#12"].tracker_url) == (
        "Pay by card", "open", "https://github.com/acme/shop/issues/12")
    assert held["GH-13"].tracker_error == vocab.PULL_REQUEST.format(issue="#13") and held["GH-13"].tracker_title is None
    assert held["acme/shop#14"].tracker_url is None                         # an address off the tracker's own site is dropped
    assert held["other/repo#15"].tracker_checked_at is None


async def test_gitlab_issues(world):
    await connect_gitlab(world)
    for key in ("GL-7", "ACME/shop#8"):
        await requirement(world, key)
    world.wire.issues = {"7": {"title": "Seven", "state": "opened", "web_url": "https://gitlab.example.invalid/acme/shop/-/issues/7"}}
    await choose(world, "gitlab")
    await run(world)
    assert world.wire.requests[0].url.raw_path.startswith(b"/api/v4/projects/acme%2Fshop/issues/")
    assert world.wire.requests[0].headers["private-token"] == "gl-token"
    held = await rows(world)
    assert (held["GL-7"].tracker_status, held["GL-7"].tracker_url) == (
        "opened", "https://gitlab.example.invalid/acme/shop/-/issues/7")
    assert held["ACME/shop#8"].tracker_error == vocab.NO_ISSUE.format(name="GitLab", issue="#8")


@pytest.mark.parametrize("answer, sentence", [
    (httpx.Response(429), vocab.SLOW_DOWN.format(name="GitHub")),
    (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), vocab.SLOW_DOWN.format(name="GitHub")),
    (httpx.Response(401), vocab.SIGN_IN_REFUSED.format(name="GitHub", status=401)),
    (httpx.Response(503), vocab.NOT_ANSWERED.format(name="GitHub", what="HTTP 503")),
    (httpx.Response(200, text="<html>Sign in</html>"), vocab.NOT_ANSWERED.format(name="GitHub", what="HTTP 200")),
], ids=["too-many", "limit-used-up", "refused", "down", "not-the-api"])
async def test_a_tracker_that_stops_answering_stops_the_run(world, answer, sentence):
    await connect_github(world)
    for number in (1, 2, 3):
        await requirement(world, f"#{number}")
    good = {"title": "One", "state": "open", "html_url": "https://github.com/acme/shop/issues/1"}
    world.wire.issues = {"1": good, "2": answer, "3": good}
    await choose(world, "github")
    assert await run(world) == {"tracker": "github", "due": 3, "looked_up": 1, "not_found": 0, "stopped": sentence}
    assert world.wire.asked() == ["1", "2"] and (await shown(world))["error"] == sentence
    # What was answered is kept, and the next run goes on with the others.
    world.wire.issues["2"] = good
    assert (await run(world))["looked_up"] == 2
    assert world.wire.asked()[2:] == ["2", "3"] and (await shown(world))["error"] is None


async def test_nothing_is_asked_in_offline_mode_or_of_an_address_that_is_refused(world, monkeypatch):
    await connect_github(world)
    await requirement(world, "#1")
    await choose(world, "github")
    world.blocked = "blocked_target:10.0.0.1"
    assert (await run(world))["stopped"] == vocab.HOST_REFUSED.format(name="GitHub")
    world.blocked = None
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert (await run(world))["stopped"] == vocab.OFFLINE
    state = await shown(world)
    assert {one["reason"] for one in state["trackers"]} == {vocab.OFFLINE} and state["error"] == vocab.OFFLINE
    now = await call(world, "POST", "/traceability/look-up", user=world.lena, expect=409, json={"project_id": str(world.project.id)})
    assert now["detail"] == vocab.OFFLINE
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    world.on.discard("test_case_requirement_traceability")
    assert await run(world) == {"skipped": "off"}
    assert world.wire.requests == []


async def test_only_a_connected_tracker_can_be_chosen(world):
    assert (await choose(world, "jira", expect=409))["detail"] == vocab.JIRA_NO_KEY
    world.jira["enabled"] = False
    assert (await choose(world, "jira", expect=409))["detail"] == vocab.JIRA_OFF
    assert (await choose(world, "github", expect=409))["detail"] == vocab.GITHUB_OFF
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.GITLAB_OFF
    assert (await choose(world, "trello", expect=422))["detail"] == vocab.TRACKER_INVALID
    await connect_gitlab(world, token="")
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.NO_TOKEN.format(name="GitLab")
    await connect_gitlab(world, enabled=False, token="t")
    assert (await choose(world, "gitlab", expect=409))["detail"] == vocab.GITLAB_OFF
    now = await call(world, "POST", "/traceability/look-up", user=world.lena, expect=409, json={"project_id": str(world.project.id)})
    assert now["detail"] == vocab.LOOKUP_OFF
    # The instance's default Jira project serves a project without a key of its own.
    world.jira.update(enabled=True, default_project_key="OPS")
    assert (await choose(world, "jira"))["tracker"] == "jira"


async def test_a_lead_chooses_and_a_change_drops_the_old_answers(world):
    await bind_jira(world)
    await connect_github(world)
    await requirement(world, "PAY-1")
    world.wire.issues = {"PAY-1": issue("Pay")}
    for person in (world.tess, world.enzo, world.vera):
        await choose(world, "jira", by=person, expect=403)
    await choose(world, "jira", by=world.outsider, expect=403)
    await shown(world, by=world.outsider, expect=403)
    await choose(world, "jira")
    await choose(world, "jira")                             # the same again: nothing changes, nothing is queued
    await run(world)
    assert (await rows(world))["PAY-1"].tracker_title == "Pay" and len(world.queued) == 1
    now = await call(world, "POST", "/traceability/look-up", user=world.lena, expect=202, json={"project_id": str(world.project.id)})
    assert now == {"queued": True, "task_id": "task-1"} and len(world.queued) == 2

    answer = await choose(world, None)
    assert (answer["tracker"], answer["checked_at"], answer["looked_up"], len(world.queued)) == (None, None, 0, 2)
    held = (await rows(world))["PAY-1"]
    assert (held.tracker, held.tracker_title, held.tracker_checked_at) == (None, None, None)
    assert await run(world) == {"skipped": "off"}
    async with world.factory() as session:
        audits = (
            await session.execute(select(AuditRow).where(
                AuditRow.project_id == world.project.id, AuditRow.action == "requirement_look_up_changed",
            ).order_by(AuditRow.created_at))
        ).scalars().all()
    assert [(row.old_values, row.new_values) for row in audits] == [
        ({"look_up_in": "nowhere"}, {"look_up_in": "Jira"}), ({"look_up_in": "Jira"}, {"look_up_in": "nowhere"})]


async def test_an_answer_for_the_old_tracker_is_not_kept(world):
    await bind_jira(world)
    made = await requirement(world, "PAY-1")
    await choose(world, "jira")
    await choose(world, None)                               # while an issue was being asked for
    async with world.factory() as session:
        await lookup.keep(
            session, world.project.id, "jira", [(uuid.UUID(made["id"]), lookup.Answer(title="Late"))],
            now=datetime.now(timezone.utc))
        await lookup.finish(session, world.project.id, "jira", now=datetime.now(timezone.utc), error="late")
        await session.commit()
    assert (await rows(world))["PAY-1"].tracker_title is None and (await shown(world))["error"] is None


async def test_the_hourly_look_up_visits_the_projects_that_chose_a_tracker(world, monkeypatch):
    from app.db import postgres as app_postgres
    from app.worker import tasks

    await bind_jira(world)
    await requirement(world, "PAY-1")
    world.wire.issues = {"PAY-1": issue("Pay")}

    async def _lock(key, **_kwargs):
        return "acquired"

    async def _unlock(*_args):
        return None

    monkeypatch.setattr(tasks, "_claim_sweep_lock", _lock)
    monkeypatch.setattr(tasks, "_release_sweep_lock", _unlock)
    monkeypatch.setattr(app_postgres, "AsyncSessionLocal", world.factory)
    async with world.factory() as session:
        assert world.project.id not in await lookup.projects_to_look_up(session)
    await choose(world, "jira")
    async with world.factory() as session:
        assert world.project.id in await lookup.projects_to_look_up(session)
    summary = await tasks._look_up_all_projects(owner="beat")
    assert summary["looked_up"] >= 1 and summary["failed"] == 0
    assert (await rows(world))["PAY-1"].tracker_title == "Pay"
