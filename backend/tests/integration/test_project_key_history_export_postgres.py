"""A CI key limited to one project exports that project's version history, and no other project's.

The bulk history export (``GET /cases/history/export``) and its background job
(``POST /case-exports/history``) are ``QA_LEAD`` routes. A ``QA_LEAD`` route refuses an API
key that is bound to one project unless it opts in, and these two had not: a pipeline's key
got ``403`` "this endpoint spans every project" from a route that takes exactly one project.

The real app, real ``api_keys`` rows, no override of who is asking: the key alone decides.
Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and ``REDIS_URL``, migrated to head.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import secrets
import uuid

import pytest
from sqlalchemy import delete, func, select

from app.core import deps
from app.models.postgres import (
    AccessAuditLog,
    ApiKey,
    ProjectMember,
    SettingsAuditLog,
    TestCaseExportJob as JobRow,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseCreate
from app.services import download_audit
from app.services.test_management_service import create_managed_test_case
from tests.integration.plan_run_world import BASE, STEPS, case, edit, plan_run_world, user

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HISTORY = "/cases/history/export"
JOBS = "/case-exports"
#: key -> (whose, scopes, the project it is limited to). An empty scope list is a key that may do all its owner may.
KEYS = {
    "ci": ("admin", [], "project"),
    "ci_admin_scope": ("admin", ["project:admin"], "project"),
    "ci_read": ("admin", ["project:read"], "project"),
    "ci_write": ("admin", ["project:read", "project:write"], "project"),
    "other_team": ("admin", [], "other"),
    "leads": ("lena", [], "project"),
    "engineers": ("enzo", [], "project"),
    # The lead role is asked twice, of the account and of the membership. One of the two is not enough.
    "lead_by_account_only": ("visiting", [], "project"),
    "lead_in_project_only": ("promoted", [], "project"),
}


class _Task:
    """The Celery task, standing in for the broker: it refuses what the real task could not be called with."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def apply_async(self, **kwargs):
        from app.worker.tasks import export_test_cases_job

        inspect.signature(export_test_cases_job.run).bind(*kwargs.get("args", ()), **kwargs.get("kwargs", {}))
        self.sent.append(kwargs["kwargs"]["job_id"])


class _Store:
    """The object store, in memory: what the runner puts and the download streams."""

    def __init__(self) -> None:
        self.objects: dict[tuple, bytes] = {}

    async def put_object(self, key, content, content_type="application/json", bucket=None):
        self.objects[(bucket, key)] = bytes(content)

    async def stream_object(self, key, bucket=None):
        yield self.objects[(bucket, key)]

    async def delete_object(self, key, bucket=None):
        self.objects.pop((bucket, key), None)


@pytest.fixture
async def world(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.db import storage as app_storage
    from app.db.postgres import get_db
    from app.db.redis_client import close_redis
    from app.main import app
    from app.worker import test_case_export_runner as runner

    await close_redis()
    async with plan_run_world(monkeypatch) as made:

        async def _get_db():
            async with made.factory() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_db, _get_db)
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", made.factory, raising=False)
        made.store, made.task = _Store(), _Task()
        monkeypatch.setattr(app_storage, "get_storage_provider", lambda: made.store)
        monkeypatch.setattr(runner, "_task", lambda: made.task)
        made.runner = runner

        token = uuid.uuid4().hex[:12]
        made.admin = user(token, "admin", UserRole.ADMIN)
        #: A QA lead by account who is an engineer in this project, and an engineer by account who leads it.
        made.visiting = user(token, "visiting", UserRole.QA_LEAD)
        made.promoted = user(token, "promoted", UserRole.QA_ENGINEER)
        added = [made.admin.id, made.visiting.id, made.promoted.id]
        raw = {name: f"qai_{secrets.token_urlsafe(32)}" for name in KEYS}
        owners = [*added, made.lena.id, made.enzo.id]
        async with made.factory() as session:
            session.add_all([made.admin, made.visiting, made.promoted])
            await session.flush()
            session.add_all([
                ProjectMember(user_id=made.visiting.id, project_id=made.project.id, role=UserRole.QA_ENGINEER.value),
                ProjectMember(user_id=made.promoted.id, project_id=made.project.id, role=UserRole.QA_LEAD.value),
            ])
            session.add_all([
                ApiKey(
                    id=uuid.uuid4(), user_id=getattr(made, who).id, name=f"history {name}", scopes=scopes,
                    project_id=getattr(made, where).id,
                    key_hash=hashlib.sha256(raw[name].encode()).hexdigest(), key_hint=raw[name][:8] + "...",
                )
                for name, (who, scopes, where) in KEYS.items()
            ])
            foreign = await create_managed_test_case(session, ManagedTestCaseCreate(
                project_id=made.other.id, title="Another team's case", steps=STEPS,
            ), made.outsider)
            await session.commit()
        made.foreign = foreign.id
        made.card = await case(made, "Pay by card")
        await edit(made, made.card, title="Pay by card or wallet")
        made.invoice = await case(made, "Pay by invoice")
        #: What the project's history holds: two versions of one case, one of the other.
        made.versions = sorted([(str(made.card), 1), (str(made.card), 2), (str(made.invoice), 1)])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:

            async def send(key, method, path, *, expect, project="project", **kwargs):
                params = dict(kwargs.pop("params", None) or {})
                if project is not None:
                    params["project_id"] = str(getattr(made, project).id)
                answer = await http.request(
                    method, f"{BASE}{path}", headers={"X-API-Key": raw[key]}, params=params, **kwargs,
                )
                assert answer.status_code == expect, f"{key} {method} {path}: {answer.status_code} {answer.text}"
                return answer

            made.send = send
            yield made
        async with made.factory() as session:
            await session.execute(delete(ApiKey).where(ApiKey.user_id.in_(owners)))
            await session.execute(delete(AccessAuditLog).where(AccessAuditLog.actor_user_id.in_(owners)))
            await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_id.in_(added)))
            await session.execute(delete(ProjectMember).where(ProjectMember.user_id.in_(added)))
            await session.execute(delete(User).where(User.id.in_(added)))
            await session.commit()
    await close_redis()


def _versions(answer) -> list[tuple[str, int]]:
    """The (case, version) pairs of a JSON history file."""
    document = json.loads(answer.content)
    assert document["kind"] == "testlookup.test_case_history", document["kind"]
    assert document["count"] == len(document["rows"])
    return sorted((row["case_id"], row["version"]) for row in document["rows"])


async def _downloads(world, actor) -> list[SettingsAuditLog]:
    async with world.factory() as session:
        return (await session.scalars(
            select(SettingsAuditLog).where(
                SettingsAuditLog.setting_key == f"test_management_export:{world.project.id}",
                SettingsAuditLog.actor_id == actor.id,
            )
        )).all()


async def _jobs(world) -> int:
    async with world.factory() as session:
        return await session.scalar(select(func.count()).select_from(JobRow).where(
            JobRow.project_id.in_([world.project.id, world.other.id]),
        )) or 0


async def test_a_project_key_exports_the_history_of_its_project(world):
    """Refused before the fix with 403 "This API key is bound to one project; this endpoint spans every project"."""
    for key in ("ci", "ci_admin_scope", "leads"):
        answer = await world.send(key, "GET", HISTORY, expect=200, params={"format": "json"})
        assert _versions(answer) == world.versions, key
    # The other formats come from the same rows; one of them as the pipeline would fetch it.
    sheet = await world.send("ci", "GET", HISTORY, expect=200, params={"format": "csv"})
    assert sheet.headers["content-type"].startswith("text/csv")
    assert sheet.text.count(str(world.card)) == 2 and str(world.foreign) not in sheet.text

    # Each download is recorded under the key's owner, like a signed-in download.
    taken = await _downloads(world, world.admin)
    assert [row.action for row in taken] == [download_audit.TEST_HISTORY_DOWNLOADED] * 3
    assert all("rows=3" in row.changed_fields for row in taken)
    assert len(await _downloads(world, world.lena)) == 1


async def test_it_reads_no_other_project(world):
    # Its own project is the only one it can name.
    for key, project in (("ci", "other"), ("other_team", "project"), ("leads", "other")):
        refused = await world.send(key, "GET", HISTORY, expect=403, project=project, params={"format": "json"})
        assert refused.json()["detail"] == "You do not have access to this project", (key, refused.text)
        refused = await world.send(key, "POST", f"{JOBS}/history", expect=403, project=project, json={"format": "csv"})
        assert refused.json()["detail"] == "You do not have access to this project", (key, refused.text)
    # Naming none is still "choose a project", never every project the owner can read.
    missing = await world.send("ci", "GET", HISTORY, expect=422, project=None)
    assert missing.json()["detail"].startswith("Choose a project"), missing.text
    missing = await world.send("ci", "POST", f"{JOBS}/history", expect=422, project=None, json={"format": "csv"})
    assert missing.json()["detail"]["code"] == "project_required", missing.text
    # A filter cannot reach across either: the other team's case is in no file of this key.
    searched = await world.send("ci", "GET", HISTORY, expect=200, params={"format": "json", "search": "team"})
    assert _versions(searched) == []
    assert (await _jobs(world), world.task.sent) == (0, []), "a refused export queued nothing"
    # The other team's key reads its own project, so the refusals above are about the project, not the key.
    theirs = await world.send("other_team", "GET", HISTORY, expect=200, project="other", params={"format": "json"})
    assert _versions(theirs) == [(str(world.foreign), 1)]


async def test_the_background_export_runs_for_a_project_key(world):
    started = await world.send("ci", "POST", f"{JOBS}/history", expect=202, json={"format": "json"})
    job = started.json()
    assert (job["kind"], job["status"], world.task.sent) == ("history", "queued", [job["id"]])
    finished = await world.runner.run_export_job(job["id"], storage=world.store, session_factory=world.factory)
    assert finished == "succeeded"

    read = await world.send("ci", "GET", f"{JOBS}/{job['id']}", expect=200, project=None)
    assert (read.json()["status"], read.json()["row_count"]) == ("succeeded", 3)
    listed = await world.send("ci", "GET", JOBS, expect=200)
    assert [item["id"] for item in listed.json()["items"]] == [job["id"]]
    file = await world.send("ci", "GET", f"{JOBS}/{job['id']}/download", expect=200, project=None)
    assert _versions(file) == world.versions

    # The same owner's key for another project finds no such export, and cannot list this project's.
    for ending in ("", "/download"):
        gone = await world.send("other_team", "GET", f"{JOBS}/{job['id']}{ending}", expect=404, project=None)
        assert gone.json()["detail"]["code"] == "job_not_found", gone.text
    await world.send("other_team", "GET", JOBS, expect=403)
    # One download was served, and it is on record under the key's owner.
    (taken,) = await _downloads(world, world.admin)
    assert taken.action == download_audit.TEST_HISTORY_DOWNLOADED and f"subject=job:{job['id']}" in taken.changed_fields


async def test_a_key_with_a_scope_list_still_needs_project_admin(world):
    """What the opt-in does not change: on a ``QA_LEAD`` route a scoped key needs ``project:admin``."""
    for key in ("ci_read", "ci_write"):
        refused = await world.send(key, "GET", HISTORY, expect=403, params={"format": "json"})
        assert refused.json()["detail"] == deps.PROJECT_ADMIN_SCOPE_DETAIL, (key, refused.text)
        refused = await world.send(key, "POST", f"{JOBS}/history", expect=403, json={"format": "csv"})
        # A read-only key is told first that it cannot write at all; both sentences name the scope that would do.
        told = deps.PROJECT_WRITE_SCOPE_DETAIL if key == "ci_read" else deps.PROJECT_ADMIN_SCOPE_DETAIL
        assert refused.json()["detail"] == told, (key, refused.text)
        assert repr(deps.PROJECT_ADMIN_SCOPE) in told
    assert (await _jobs(world), world.task.sent) == (0, [])
    # The same read-only key reads one case's history, which every member of the project may.
    one = await world.send("ci_read", "GET", f"/cases/{world.card}/history/export", expect=200, project=None,
                           params={"format": "json"})
    assert _versions(one) == [(str(world.card), 1), (str(world.card), 2)]
    started = await world.send("ci_admin_scope", "POST", f"{JOBS}/history", expect=202, json={"format": "csv"})
    assert world.task.sent == [started.json()["id"]]


async def test_the_keys_owner_still_needs_the_lead_role(world):
    """As an account role and in the project: the key of an owner who holds it in one of the two is refused."""
    for key in ("engineers", "lead_by_account_only", "lead_in_project_only"):
        for method, path, body in (("GET", HISTORY, None), ("POST", f"{JOBS}/history", {"format": "csv"})):
            refused = await world.send(key, method, path, expect=403, json=body)
            # The refusal is about the person: it is neither the sentence for a key bound to one project
            # nor one about the key's scopes.
            assert "API key" not in refused.json()["detail"], (key, refused.text)
    assert (await _jobs(world), world.task.sent) == (0, [])


async def test_a_lead_route_that_did_not_opt_in_stays_closed_to_a_project_key(world):
    """The opening is these two routes. The audit trail's export, for one, still refuses the same key."""
    for method, path, body in (("GET", "/audit/export", None), ("POST", f"{JOBS}/audit", {"format": "csv"})):
        refused = await world.send("ci", method, path, expect=403, json=body)
        assert refused.json()["detail"] == deps.PROJECT_KEY_NOT_INSTANCE_ADMIN_DETAIL, refused.text
