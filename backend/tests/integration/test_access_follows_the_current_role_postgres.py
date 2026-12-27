"""What a person or their key may reach follows the role they hold NOW, in THAT project.

Real app, real PostgreSQL and Redis, and the roles are changed through the routes an
administrator uses. Each test names one way in that did not ask:

* a project key, and a live session opened earlier, went on sending live events after
  their owner's role was lowered below QA engineer, on the instance or in the project;
* the inbox's team scope showed a QA lead of the instance every failure of a project
  in which they are a viewer;
* the same person could download a finished export of that whole project;
* a QA lead read the settings changes of every project, not only those they lead;
* a person who was removed, switched off, signed out or no longer an administrator went
  on receiving a project's live events for up to two minutes;
* a key bound to one project read, and cancelled, background work that its owner had
  started in another.

Uses ``tests/integration/defect_w06_world.py``. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``
migrated to head and ``REDIS_URL``.
"""
from __future__ import annotations

import hashlib
import secrets
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete

from tests.integration.defect_w06_world import defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _the_apps_own_redis(monkeypatch):
    """Until the test ends, the app reaches Redis through its own client, on a connection of this event loop.

    A module that was first imported inside another test's world keeps the client of that world, which is closed.
    ``monkeypatch`` puts every module back, also when the test is skipped: ``stream_service.get_redis`` is a wrapper
    that later tests rely on to reach their fake.
    """
    from app.db import redis_client

    redis_client._client = redis_client._pool = None
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and hasattr(module, "get_redis"):
            monkeypatch.setattr(module, "get_redis", redis_client.get_redis)


async def _drop_cached_clients():
    """The app's cached Mongo and Redis clients belong to the event loop that built them."""
    from app.db.mongo import close_mongo
    from app.db.redis_client import close_redis

    await close_redis()
    await close_mongo()


@pytest.fixture
async def world(monkeypatch):
    _the_apps_own_redis(monkeypatch)
    async with defect_world() as w:
        yield w
    await _drop_cached_clients()


async def _person(w, role="QA_ENGINEER", **in_project):
    """A new account with an instance role, and a membership per ``project label=role``."""
    from app.models.postgres import ProjectMember

    async with w.sessions.begin() as db:
        user_id = await w.user(db, role=role)
        for label, project_role in in_project.items():
            db.add(ProjectMember(project_id=getattr(w, label), user_id=user_id, role=project_role))
    return user_id


async def _key(w, user_id, project_id, scopes=()):
    """An API key of ``user_id`` bound to ``project_id`` (``None``: to no project); its request header."""
    from app.models.postgres import ApiKey

    raw = f"qai_{secrets.token_urlsafe(32)}"
    async with w.sessions.begin() as db:
        db.add(ApiKey(
            id=uuid.uuid4(), user_id=user_id, project_id=project_id, name="access test", is_active=True,
            key_hash=hashlib.sha256(raw.encode()).hexdigest(), key_hint=raw[:8], scopes=list(scopes),
        ))
    return {"X-API-Key": raw}


async def _instance_role(w, user_id, role):
    answer = await w.client.patch(f"/api/v1/users/{user_id}/role", json={"role": role}, headers=w.admin)
    assert answer.status_code == 200, answer.text


async def _project_role(w, user_id, role):
    answer = await w.client.patch(
        f"/api/v1/projects/{w.P}/members/{user_id}", json={"role": role}, headers=w.admin,
    )
    assert answer.status_code == 200, answer.text


# ── live events ─────────────────────────────────────────────────────────────


_RESULT = {"event_type": "test_result", "test_name": "test_checkout", "status": "PASSED"}


async def _live_answers(w, key, opened):
    """The status of one event through each way in: the SDK's, a single event, an open session."""
    sdk = await w.client.post(
        "/api/v1/stream/ingest", headers=key, json={"run_id": f"sdk-{uuid.uuid4().hex[:10]}", "events": [_RESULT]},
    )
    single = await w.client.post(
        f"/ws/events/one-{uuid.uuid4().hex[:10]}", headers=key,
        json={"type": "test_result", "test_name": "test_checkout", "status": "PASSED"},
    )
    session = await w.client.post(
        "/api/v1/stream/events/batch", headers={"X-Session-Token": opened["session_token"]},
        json={"session_id": opened["session_id"], "run_id": opened["run_id"], "events": [_RESULT]},
    )
    return {"sdk": sdk.status_code, "single": single.status_code, "session": session.status_code}


@pytest.mark.parametrize("lower,back", [
    (_instance_role, "TESTER"), (_project_role, "VIEWER"),
], ids=["on the instance", "in the project"])
async def test_live_events_stop_when_the_owner_is_lowered_and_resume_when_raised(world, lower, back):
    w = world
    owner = await _person(w, P="QA_ENGINEER")
    key = await _key(w, owner, w.P, ["stream:write"])
    opened = await w.client.post(
        "/api/v1/stream/sessions", headers=key, json={"project_id": str(w.P), "client_name": "ci"},
    )
    assert opened.status_code == 201, opened.text

    accepted = await _live_answers(w, key, opened.json())
    assert all(code in (200, 202) for code in accepted.values()), accepted

    await lower(w, owner, back)
    assert await _live_answers(w, key, opened.json()) == {"sdk": 403, "single": 403, "session": 403}

    await lower(w, owner, "QA_ENGINEER")
    assert await _live_answers(w, key, opened.json()) == accepted


# ── the team's failures ─────────────────────────────────────────────────────


async def _failure(w, project_id, assignee):
    """One failed test waiting for review in ``project_id``; its id."""
    from app.models.postgres import LaunchStatus, TestRun

    async with w.sessions.begin() as db:
        run_id = uuid.uuid4()
        db.add(TestRun(
            id=run_id, project_id=project_id, build_number=f"team-{run_id.hex[:8]}", jenkins_job="team",
            status=LaunchStatus.FAILED, ingestion_source="unknown", total_tests=1, failed_tests=1,
        ))
        await db.flush()
        return str(await w.case(db, run_id=run_id, assigned_to_user_id=assignee))


async def _team(w, headers, project_id=None):
    """The rows and the applied scope of ``scope=team``; the badge's count has to agree with them."""
    asked = {"scope": "team", "size": 100, **({"project_id": str(project_id)} if project_id else {})}
    listed = await w.client.get("/api/v1/me/assigned-failures", params=asked, headers=headers)
    assert listed.status_code == 200, listed.text
    asked.pop("size")
    counted = await w.client.get("/api/v1/me/assigned-failures/count", params=asked, headers=headers)
    body = listed.json()
    assert counted.json()["count"] == body["unresolved_total"] == len(body["items"])
    return {row["id"] for row in body["items"]}, body["scope"]


@pytest.mark.parametrize("in_project", ["VIEWER", "TESTER", "QA_ENGINEER", "RELEASE_MANAGER"])
async def test_the_team_scope_shows_the_whole_team_only_where_the_caller_leads(world, in_project):
    w = world
    lead = await _person(w, "QA_LEAD", P="QA_LEAD", Q=in_project)
    headers = w.jwt(lead)
    theirs_p, theirs_q = await _failure(w, w.P, w.member_id), await _failure(w, w.Q, w.outsider_id)
    own_q = await _failure(w, w.Q, lead)

    assert await _team(w, headers, w.P) == ({theirs_p}, "team")
    assert await _team(w, headers, w.Q) == ({own_q}, "mine")
    assert await _team(w, headers) == ({theirs_p, own_q}, "mixed")
    everything, applied = await _team(w, w.admin)
    assert {theirs_p, theirs_q, own_q} <= everything and applied == "team"


async def test_the_team_scope_of_a_lead_everywhere_and_of_a_lead_nowhere(world):
    w = world
    everywhere = await _person(w, "QA_LEAD", P="QA_LEAD", Q="QA_LEAD")
    nowhere = await _person(w, "QA_LEAD", P="VIEWER")
    only_there = await _person(w, "QA_ENGINEER", P="QA_LEAD")
    rows = {await _failure(w, w.P, w.member_id), await _failure(w, w.Q, w.outsider_id)}
    assert await _team(w, w.jwt(everywhere)) == (rows, "team")
    assert await _team(w, w.jwt(nowhere)) == (set(), "mine")
    # The instance role still opens the scope: a lead in the project alone reads their own.
    assert await _team(w, w.jwt(only_there)) == (set(), "mine")
    bound = await _key(w, everywhere, w.P)
    seen, applied = await _team(w, bound)
    assert len(seen) == 1 and applied == "team"


# ── a project's exports ─────────────────────────────────────────────────────


async def test_a_project_export_is_read_by_whoever_may_start_one(world, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.models.postgres import ProjectDataJob

    class Storage:
        async def stream_object(self, key, bucket=None):
            yield b"the whole project"

    monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: Storage())
    w = world
    lead = await _person(w, "QA_LEAD", P="QA_LEAD")
    now, export_id = datetime.now(timezone.utc), uuid.uuid4()
    async with w.sessions.begin() as db:
        db.add(ProjectDataJob(
            id=export_id, kind="export", status="succeeded", project_id=w.P, requested_by_id=lead, counts={},
            attempts=1, storage_key="project-exports/access-test.zip", requested_at=now, finished_at=now,
            expires_at=now + timedelta(hours=1),
        ))
    job, project = f"/api/v1/project-data-jobs/{export_id}", f"/api/v1/projects/{w.P}"

    async def answers(user_id):
        headers = w.jwt(user_id)
        ticket = await w.client.post(f"{job}/download-ticket", headers=headers)
        reads = [f"{project}/data-jobs", f"{project}/export-estimate", job, f"{job}/download"]
        return ticket, [(await w.client.get(path, headers=headers)).status_code for path in reads]

    ticket, reads = await answers(lead)
    assert (ticket.status_code, reads) == (200, [200, 200, 200, 200])
    for instance, in_project in (("QA_LEAD", "VIEWER"), ("QA_LEAD", "QA_ENGINEER"), ("QA_ENGINEER", "QA_LEAD")):
        person = await _person(w, instance, P=in_project)
        refused, reads = await answers(person)
        assert (refused.status_code, reads) == (404, [403, 403, 404, 404]), (instance, in_project)
        started = await w.client.post(f"{project}/export", headers=w.jwt(person))
        assert started.status_code == 403, started.text

    # A link taken as a lead of the project is worth nothing once they are not.
    await _project_role(w, lead, "VIEWER")
    assert (await w.client.get(ticket.json()["url"])).status_code in (401, 403, 404, 410)


# ── background work of another project ──────────────────────────────────────


async def test_a_project_key_reaches_no_background_work_of_another_project(world):
    from app.services import bulk_pipeline_job_service as jobs
    from app.services.test_management_ai_service import record_ai_task_owner

    w = world
    owner = await _person(w, "QA_LEAD", P="QA_LEAD", Q="QA_LEAD")

    async def job(per_project):
        job_id = str(uuid.uuid4())
        runs = [uuid.uuid4() for _ in range(sum(per_project.values()))]
        assert await jobs.create_job(
            job_id=job_id, requested_by=owner, workflow_type="offline", source="selection", requested=len(runs),
            queued_rows=runs, skipped=0, not_found=0, matched=None, truncated=False, queued_per_project=per_project,
        )
        return job_id

    async def reached(headers, job_id):
        url = f"/api/v1/agents/pipelines/bulk-jobs/{job_id}"
        read = await w.client.get(url, headers=headers)
        cancelled = await w.client.post(f"{url}/cancel", headers=headers)
        return read.status_code, cancelled.status_code

    in_p, in_both = await job({w.P: 1}), await job({w.P: 1, w.Q: 1})
    task_id = str(uuid.uuid4())
    await record_ai_task_owner(task_id, user_id=owner, project_id=w.P)
    task = f"/api/v1/test-management/cases/ai-task/{task_id}"

    key_p, key_q, person = await _key(w, owner, w.P), await _key(w, owner, w.Q), w.jwt(owner)
    for job_id in (in_p, in_both):
        assert await reached(key_q, job_id) == (404, 404)
        assert await jobs.is_cancelled(job_id) is False
    assert (await w.client.get(task, headers=key_q)).status_code == 404
    # The key of that project, and the person themselves, are served as before.
    assert (await w.client.get(task, headers=key_p)).status_code == 200
    assert (await w.client.get(task, headers=person)).status_code == 200
    assert await reached(key_p, in_p) == (200, 200)
    assert await reached(person, in_both) == (200, 200)


async def test_a_repeated_bulk_request_of_a_project_key_is_not_answered_with_another_projects_job(world):
    from app.services import bulk_pipeline_job_service as jobs

    w = world
    token = f"tok-{uuid.uuid4().hex}"
    owner = await _person(w, "QA_LEAD", P="QA_LEAD", Q="QA_LEAD")
    ask = {"run_ids": [str(uuid.uuid4())], "workflow_type": "offline", "client_token": token}
    url = "/api/v1/agents/pipelines/bulk-trigger"
    key_p, key_q = await _key(w, owner, w.P), await _key(w, owner, w.Q)
    for headers in (key_p, key_q, w.jwt(owner)):
        first = await w.client.post(url, json=ask, headers=headers)
        again = await w.client.post(url, json=ask, headers=headers)
        assert (first.status_code, first.json()["replayed"]) == (202, False), first.text
        assert (again.status_code, again.json()["bulk_job_id"]) == (200, first.json()["bulk_job_id"]), again.text
    assert len({jobs.client_key(owner, token, bound) for bound in (None, w.P, w.Q)}) == 3


# ── settings changes of other projects ──────────────────────────────────────


async def test_a_lead_reads_the_settings_changes_of_the_projects_they_lead(world):
    from app.models.postgres import SettingsAuditLog

    w = world
    lead = await _person(w, "QA_LEAD", P="QA_LEAD", Q="VIEWER")
    flag, someone = f"feature_flag:{w.tag}", f"user:{uuid.uuid4()}"
    of_p, of_p_too = f"github_integration:{w.P}", f"flaky_quarantine:{w.P}:{uuid.uuid4()}"
    of_q, elsewhere = f"github_integration:{w.Q}", f"llm_cost_budget:{uuid.uuid4()}"
    unclassified = f"{w.tag}.reset"  # a row of a kind nobody has classified: the project is in its fields
    async with w.sessions.begin() as db:
        for key in (flag, someone, of_p, of_p_too, of_q, elsewhere, unclassified, "smtp_config"):
            db.add(SettingsAuditLog(setting_key=key, action="updated", actor_name=w.tag,
                                    changed_fields=[f"project:{w.Q}"] if key == unclassified else ["token"]))

    async def read(headers, **params):
        response = await w.client.get("/api/v1/settings/audit-log", params={"limit": 200, **params}, headers=headers)
        assert response.status_code == 200, response.text
        return {row["setting_key"] for row in response.json() if row["actor_name"] == w.tag}

    readable = {flag, of_p, of_p_too, "smtp_config"}
    try:
        assert await read(w.jwt(lead)) == readable
        assert await read(w.jwt(lead), setting_key=of_q) == set()
        assert await read(w.jwt(lead), setting_key=of_p) == {of_p}
        # Leading no project leaves the installation's own changes.
        assert await read(w.jwt(await _person(w, "QA_LEAD"))) == {flag, "smtp_config"}
        assert await read(w.admin) == readable | {someone, of_q, elsewhere, unclassified}
    finally:
        async with w.sessions.begin() as db:
            await db.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_name == w.tag))


# ── live connections that are already open ─────────────────────────────────


async def test_an_open_live_stream_ends_when_its_reader_loses_access(world, monkeypatch):
    import asyncio

    from app.routers.stream import sse_stream
    from app.streams import live_access
    from app.streams.live_fanout import LiveFanoutSubscriber, publish_live_notification

    w = world
    monkeypatch.setattr(live_access, "ANNOUNCE_ENABLED", True)
    readers = {
        "removed": await _person(w, P="QA_ENGINEER"),
        "switched off": await _person(w, P="QA_ENGINEER"),
        "signed out": await _person(w, P="QA_ENGINEER"),
        "no longer an administrator": await _person(w, "ADMIN"),
        "lowered, still a member": await _person(w, "QA_LEAD", P="QA_ENGINEER"),
        "untouched": await _person(w, P="VIEWER"),
    }
    seen = {who: [] for who in readers}
    secret = f"run-{uuid.uuid4().hex}"
    request = SimpleNamespace(headers={}, query_params={}, is_disconnected=AsyncMock(return_value=False))

    async def follow(who, frames):
        async for frame in frames:
            seen[who].append(frame)
            if secret in frame:
                return

    subscriber = LiveFanoutSubscriber()
    await subscriber.initialize()
    tasks = [asyncio.create_task(subscriber.run())]
    try:
        async with asyncio.timeout(30):
            following = {}
            for who, user_id in readers.items():
                token = w.jwt(user_id)["Authorization"].removeprefix("Bearer ")
                response = await sse_stream(str(w.P), request, token)
                following[who] = asyncio.create_task(follow(who, response.body_iterator))
            tasks += following.values()
            while not all(seen.values()):  # each has its opening frame
                await asyncio.sleep(0.01)

            url = f"/api/v1/projects/{w.P}/members/{readers['removed']}"
            assert (await w.client.delete(url, headers=w.admin)).status_code == 204
            async with asyncio.timeout(10):  # well before the stream's own next check, and with no event to send
                await following["removed"]

            users = "/api/v1/users"
            for method, url, body in (
                ("PATCH", f"{users}/{readers['switched off']}/status", {"is_active": False}),
                ("POST", f"{users}/{readers['signed out']}/revoke-sessions", {}),
                ("PATCH", f"{users}/{readers['no longer an administrator']}/role", {"role": "VIEWER"}),
                ("PATCH", f"{users}/{readers['lowered, still a member']}", {"role": "VIEWER"}),
            ):
                answer = await w.client.request(method, url, json=body, headers=w.admin)
                assert answer.status_code in (200, 204), answer.text
            while live_access._announcing:
                await asyncio.sleep(0.01)
            await publish_live_notification(str(w.P), {"type": "live_run_started", "run_id": secret})
            await asyncio.gather(*following.values())
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    got_it = {who for who, frames in seen.items() if secret in "".join(frames)}
    assert got_it == {"lowered, still a member", "untouched"}
    for who in set(readers) - got_it:
        assert "access_revoked" in seen[who][-1], (who, seen[who])
