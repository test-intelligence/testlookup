"""TM-2 E4 against real PostgreSQL (and the real ticket store): large exports as a background job.

1. A member starts an export of the cases the list's filters select; the route stages it, commits, THEN sends
   it; the real runner builds the file on a read-only snapshot and stores it; the requester downloads it.
2. A browser download goes through a 60-second, single-use ticket: the public route serves the file once,
   and every refusal is one 404 sentence.
3. A job is its requester's: another member, another project's member and a requester who left the project
   all get the same 404. The version history needs QA_LEAD.
4. One export in progress per person and project; more rows than a job holds is refused with the count and
   nothing is queued.
5. The direct exports refuse above their limit with ``export_too_large``, which names the background export.
6. The runner fits a worker pool of 1 + 1, records a failure on the row, and does nothing for a message
   delivered twice.
7. The janitor expires a finished export and removes its file, fails an export whose worker died, and
   re-sends one whose message was lost (three times, then fails it).
8. Every download is recorded in ``settings_audit_log`` and never in ``test_case_audit_logs``.
9. The audit trail (TM-4 A2) is a kind of its own: QA_LEAD, the Audit tab's filters, the same signed file as the
   direct export, which refuses above its limit and names this one.
"""
from __future__ import annotations

import base64
import csv
import inspect
import io
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectMember,
    SettingsAuditLog,
    TestCaseAuditLog,
    TestCaseExportJob,
    TestCaseVersion,
    User,
    UserRole,
)
from app.routers import test_case_export_jobs as export_routes
from app.routers import test_management as tm_router
from app.routers import test_management_exports
from app.services import download_audit
from app.services import test_case_export_job_vocab as vocab
from app.services import compliance_signing, test_management_audit_export as audit_export
from app.services.compliance_pack_service import COMPLIANCE_BUCKET
from app.worker import test_case_export_runner as runner

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


class _Task:
    """The Celery task, standing in for the broker: it refuses anything the real task could not be called with
    (Celery checks a task's arguments inside ``apply_async``, so a mocked send cannot see a mismatch)."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    def apply_async(self, **kwargs):
        from app.worker.tasks import export_test_cases_job

        if self.fail:
            raise ConnectionError("the broker is down")
        inspect.signature(export_test_cases_job.run).bind(*kwargs.get("args", ()), **kwargs.get("kwargs", {}))
        self.calls.append(kwargs)


def _sent(world) -> list[str]:
    """The job ids the route handed to a worker, in order."""
    return [call["kwargs"]["job_id"] for call in world.task.calls]


class _Store:
    """The object store, in memory: what the runner puts, the routes stream and the janitor deletes."""

    def __init__(self) -> None:
        self.objects: dict[tuple, bytes] = {}
        self.fail_put = False

    async def put_object(self, key, content, content_type="application/json", bucket=None):
        if self.fail_put:
            raise ConnectionError("the object store is unreachable")
        self.objects[(bucket, key)] = bytes(content)

    async def stream_object(self, key, bucket=None):
        data = self.objects[(bucket, key)]
        for start in range(0, max(len(data), 1), 64):
            yield data[start:start + 64]

    async def delete_object(self, key, bucket=None):
        self.objects.pop((bucket, key), None)


@pytest.fixture
async def pg_engine():
    # The app's own engine is built lazily on whichever loop first touches it; dispose it before and after,
    # or its pooled connections outlive this test's loop and the next module gets "Event loop is closed".
    # The ticket store is the app's cached Valkey client, bound to the loop that first used it: closed here
    # while this test's loop still runs, or the next test's first ticket is refused (503).
    from app.db import postgres as app_postgres
    from app.db.redis_client import close_redis

    dsn = _dsn()
    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(dsn, pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await close_redis()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


def _user(token: str, name: str, role: UserRole) -> User:
    return User(id=uuid.uuid4(), email=f"tcej-{name}-{token}@example.invalid", username=f"tcej-{name}-{token}",
                full_name=f"TCEJ {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True)


def _case(project_id, title, *, status="active", created=T0, owner=None):
    return ManagedTestCase(id=uuid.uuid4(), project_id=project_id, title=title, status=status, version=1,
                           priority="high", severity="major", test_type="functional", is_automated=False,
                           automation_status="not_automated", ai_generated=False, created_at=created,
                           steps=[{"step_number": 1, "action": "Open the page", "expected_result": "It opens"}])


def _version(case, number, by):
    return TestCaseVersion(id=uuid.uuid4(), test_case_id=case.id, version=number, title=case.title,
                           status=case.status, change_type="created" if number == 1 else "updated",
                           source="person", changed_by_id=by.id, created_at=T0 + timedelta(hours=number))


@pytest.fixture
async def world(pg_engine, monkeypatch):
    token = uuid.uuid4().hex[:10]
    lead, tess, vic, out = (_user(token, n, r) for n, r in (
        ("lead", UserRole.QA_LEAD), ("tess", UserRole.TESTER), ("vic", UserRole.VIEWER), ("out", UserRole.QA_LEAD)))
    a = Project(id=uuid.uuid4(), name=f"TCEJ A {token}", slug=f"tcej-a-{token}")
    b = Project(id=uuid.uuid4(), name=f"TCEJ B {token}", slug=f"tcej-b-{token}")
    login = _case(a.id, "=HYPERLINK(1) login", created=T0 + timedelta(days=2))
    pay = _case(a.id, "Pay by card", created=T0 + timedelta(days=1))
    old = _case(a.id, "Retired export", status="deprecated", created=T0)
    b_case = _case(b.id, "B only")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all([lead, tess, vic, out, a, b])
        await s.flush()
        s.add_all([ProjectMember(user_id=u.id, project_id=a.id, role=u.role.value) for u in (lead, tess, vic)])
        s.add(ProjectMember(user_id=out.id, project_id=b.id, role=out.role.value))
        s.add_all([login, pay, old, b_case])
        await s.flush()
        s.add_all([_version(login, 1, tess), _version(login, 2, lead), _version(pay, 1, tess),
                   _version(old, 1, tess), _version(b_case, 1, out)])
        await s.commit()
    store, task = _Store(), _Task()

    from app.db import storage as app_storage

    monkeypatch.setattr(app_storage, "get_storage_provider", lambda: store)
    # The route sends the job after its commit, through the real ``dispatch``; only the Celery task is a
    # stand-in (it checks what it is sent against the real task's signature). The tests run the runner.
    monkeypatch.setattr(runner, "_task", lambda: task)
    try:
        yield SimpleNamespace(factory=factory, engine=pg_engine, a=a, b=b, lead=lead, tess=tess, vic=vic, out=out,
                              login=login, pay=pay, old=old, b_case=b_case, store=store, task=task)
    finally:
        async with factory() as s:
            await s.execute(delete(SettingsAuditLog).where(
                SettingsAuditLog.setting_key.in_([f"{name}:{p.id}" for p in (a, b)
                                                  for name in ("test_management_export", "test_audit_export")])))
            await s.execute(delete(Project).where(Project.id.in_([a.id, b.id])))     # the jobs go with them
            await s.execute(delete(User).where(User.id.in_([u.id for u in (lead, tess, vic, out)])))
            await s.commit()


def _client(world, user=None):
    """The app as ``user``; with no user, only the public (ticket) route can answer."""
    app = FastAPI()
    app.include_router(tm_router.router)
    app.include_router(export_routes.public_router)

    async def _db():
        async with world.factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    if user is not None:
        app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _start(world, user, kind="cases", **body):
    async with _client(world, user) as client:
        return await client.post(f"{BASE}/case-exports/{kind}", params={"project_id": str(world.a.id)},
                                 json={"format": "csv", **body})


async def _run(world, job_id, **kwargs):
    return await runner.run_export_job(job_id, storage=world.store, session_factory=world.factory, **kwargs)


async def _job(world, job_id) -> TestCaseExportJob:
    async with world.factory() as s:
        return (await s.execute(select(TestCaseExportJob).where(TestCaseExportJob.id == uuid.UUID(str(job_id))))
                ).scalar_one()


async def _set(world, job_id, **values):
    async with world.factory() as s:
        await s.execute(update(TestCaseExportJob).where(TestCaseExportJob.id == uuid.UUID(str(job_id)))
                        .values(**values))
        await s.commit()


def _rows(content: bytes):
    text = content.decode("utf-8")
    assert text.startswith("\ufeff"), "a BOM, so Excel reads the file as UTF-8"
    return list(csv.DictReader(io.StringIO(text[1:])))


async def _downloads(world, export="test_management_export"):
    key = f"{export}:{world.a.id}"
    async with world.factory() as s:
        return (await s.execute(select(SettingsAuditLog).where(SettingsAuditLog.setting_key == key)
                                .order_by(SettingsAuditLog.created_at))).scalars().all()


async def _trail(world) -> int:
    async with world.factory() as s:
        return (await s.execute(select(func.count()).select_from(TestCaseAuditLog)
                                .where(TestCaseAuditLog.project_id.in_([world.a.id, world.b.id])))).scalar() or 0


async def _finished(world, user, kind="cases", **body):
    """Start an export as ``user`` and run it to the end; its id."""
    started = await _start(world, user, kind, **body)
    assert started.status_code == 202, started.text
    assert await _run(world, started.json()["id"]) == "succeeded"
    return started.json()["id"]


# ── 1. start, build, download ────────────────────────────────────────────────


async def test_a_member_exports_the_filtered_cases_in_the_background_and_downloads_the_file(world):
    started = await _start(world, world.vic, status=["active"], search="  ", owner="")
    assert started.status_code == 202, started.text
    job = started.json()
    assert (job["kind"], job["format"], job["status"]) == ("cases", "csv", "queued")
    assert job["filters"] == {"status": ["active"]}, "only the filters that say something are kept"
    assert job["file_name"] is None and job["row_count"] is None
    assert "storage_key" not in job
    # Committed, THEN sent: the worker can see the row it is handed.
    assert _sent(world) == [job["id"]]
    assert (await _job(world, job["id"])).status == "queued"

    assert await _run(world, job["id"]) == "succeeded"

    async with _client(world, world.vic) as client:
        read = await client.get(f"{BASE}/case-exports/{job['id']}")
        listed = await client.get(f"{BASE}/case-exports", params={"project_id": str(world.a.id)})
        file = await client.get(f"{BASE}/case-exports/{job['id']}/download")
    done = read.json()
    assert (done["status"], done["row_count"]) == ("succeeded", 2)
    assert done["file_name"].startswith("test-cases-") and done["file_name"].endswith(".csv")
    assert done["bytes"] == len(file.content) and "storage_key" not in done
    assert [item["id"] for item in listed.json()["items"]] == [job["id"]]
    assert file.status_code == 200, file.text
    assert file.headers["content-type"].startswith("text/csv")
    assert file.headers["content-disposition"] == f'attachment; filename="{done["file_name"]}"'
    assert file.headers["cache-control"] == "no-store"
    rows = _rows(file.content)
    # The list's order (newest first), the filter applied, the other project's case absent.
    assert [row["ID"] for row in rows] == [str(world.login.id), str(world.pay.id)]
    assert rows[0]["Title"] == "'=HYPERLINK(1) login", "a formula-looking title is written inert"
    # One object, under the project, in the bucket the project exports use.
    assert list(world.store.objects) == [(COMPLIANCE_BUCKET, f"test-management-exports/{world.a.id}/{job['id']}.csv")]


async def test_the_version_history_runs_as_a_job_for_a_qa_lead_only(world):
    refused = await _start(world, world.tess, "history")
    assert refused.status_code == 403
    assert _sent(world) == []
    job_id = await _finished(world, world.lead, "history", format="json", status=["active"])
    async with _client(world, world.lead) as client:
        file = await client.get(f"{BASE}/case-exports/{job_id}/download")
    document = json.loads(file.content)
    assert document["kind"] == "testlookup.test_case_history" and document["count"] == 3
    assert [(row["case_id"], row["version"]) for row in document["rows"]] == [
        (str(world.login.id), 1), (str(world.login.id), 2), (str(world.pay.id), 1)]
    assert (await _downloads(world))[-1].action == download_audit.TEST_HISTORY_DOWNLOADED


# ── 2. the browser download: one ticket, one file ───────────────────────────


async def test_a_ticket_opens_the_file_once_without_a_credential(world):
    job_id = await _finished(world, world.tess)
    async with _client(world, world.tess) as client:
        issued = await client.post(f"{BASE}/case-exports/{job_id}/download-ticket")
    assert issued.status_code == 200, issued.text
    ticket = issued.json()
    assert issued.headers["cache-control"] == "no-store"
    assert 1 <= ticket["expires_in"] <= vocab.DOWNLOAD_TICKET_SECONDS
    assert ticket["url"] == f"/api/v1/test-management-downloads/{job_id}?ticket={ticket['ticket']}"

    async with _client(world) as browser:                       # no credential: a navigation
        file = await browser.get(ticket["url"])
        again = await browser.get(ticket["url"])
    assert file.status_code == 200, file.text
    assert file.headers["referrer-policy"] == "no-referrer" and file.headers["cache-control"] == "no-store"
    assert len(_rows(file.content)) == 3
    assert (again.status_code, again.text) == (404, export_routes.LINK_GONE)
    assert again.headers["content-type"].startswith("text/plain")
    # Recorded once, for the account the ticket was issued to.
    recorded = await _downloads(world)
    assert [(row.action, row.actor_id) for row in recorded] == [(download_audit.TEST_CASES_DOWNLOADED, world.tess.id)]
    assert recorded[0].changed_fields == [
        f"project_id={world.a.id}", "format=csv", "rows=3", f"subject=job:{job_id}", "via=ticket"]


async def test_a_ticket_is_bound_to_its_job_and_to_an_account_that_can_still_read_it(world):
    mine = await _finished(world, world.tess)
    other = await _finished(world, world.lead)
    async with _client(world, world.tess) as client:
        first = (await client.post(f"{BASE}/case-exports/{mine}/download-ticket")).json()["ticket"]
        second = (await client.post(f"{BASE}/case-exports/{mine}/download-ticket")).json()["ticket"]
        third = (await client.post(f"{BASE}/case-exports/{mine}/download-ticket")).json()["ticket"]
    async with _client(world) as browser:
        wrong_job = await browser.get(f"/api/v1/test-management-downloads/{other}", params={"ticket": first})
        spent = await browser.get(f"/api/v1/test-management-downloads/{mine}", params={"ticket": first})
        malformed = await browser.get(f"/api/v1/test-management-downloads/{mine}", params={"ticket": "x"})
        unknown = await browser.get(f"/api/v1/test-management-downloads/{mine}", params={"ticket": "y" * 40})
        # The account left the project after the ticket was issued.
        async with world.factory() as s:
            await s.execute(delete(ProjectMember).where(ProjectMember.user_id == world.tess.id))
            await s.commit()
        left = await browser.get(f"/api/v1/test-management-downloads/{mine}", params={"ticket": second})
        async with world.factory() as s:
            s.add(ProjectMember(user_id=world.tess.id, project_id=world.a.id, role="TESTER"))
            await s.execute(update(User).where(User.id == world.tess.id).values(is_active=False))
            await s.commit()
        inactive = await browser.get(f"/api/v1/test-management-downloads/{mine}", params={"ticket": third})
    for refused in (wrong_job, spent, malformed, unknown, left, inactive):
        assert (refused.status_code, refused.text) == (404, export_routes.LINK_GONE)
    assert await _downloads(world) == [], "a refused download is not recorded"


async def test_the_ticket_and_the_download_refuse_an_export_that_is_not_downloadable(world):
    started = await _start(world, world.tess)
    job_id = started.json()["id"]
    async with _client(world, world.tess) as client:
        early_ticket = await client.post(f"{BASE}/case-exports/{job_id}/download-ticket")
        early_file = await client.get(f"{BASE}/case-exports/{job_id}/download")
        assert await _run(world, job_id) == "succeeded"
        await _set(world, job_id, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        late_ticket = await client.post(f"{BASE}/case-exports/{job_id}/download-ticket")
        late_file = await client.get(f"{BASE}/case-exports/{job_id}/download")
        late_read = await client.get(f"{BASE}/case-exports/{job_id}")
        await _set(world, job_id, expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        world.store.objects.clear()                               # the object is gone from the store
        lost_file = await client.get(f"{BASE}/case-exports/{job_id}/download")
    for early in (early_ticket, early_file):
        assert (early.status_code, early.json()["detail"]["code"]) == (409, "export_not_ready")
    for late in (late_ticket, late_file):
        assert (late.status_code, late.json()["detail"]["code"]) == (410, "export_expired")
    # Past its expiry it reads "expired" before the janitor has run, and names no file.
    assert (late_read.json()["status"], late_read.json()["file_name"]) == ("expired", None)
    assert (lost_file.status_code, lost_file.json()["detail"]["code"]) == (502, "file_unreadable")
    assert await _downloads(world) == []


# ── 3. whose job it is ───────────────────────────────────────────────────────


async def test_a_job_is_read_only_by_the_account_that_started_it(world):
    job_id = await _finished(world, world.tess)
    for other in (world.lead, world.vic, world.out):
        async with _client(world, other) as client:
            read = await client.get(f"{BASE}/case-exports/{job_id}")
            file = await client.get(f"{BASE}/case-exports/{job_id}/download")
            ticket = await client.post(f"{BASE}/case-exports/{job_id}/download-ticket")
            listed = await client.get(f"{BASE}/case-exports", params={"project_id": str(world.a.id)})
        for refused in (read, file, ticket):
            assert (refused.status_code, refused.json()["detail"]["code"]) == (404, "job_not_found")
        if other is world.out:
            assert listed.status_code == 403
        else:
            assert listed.json() == {"items": []}
    async with _client(world, world.tess) as client:
        unknown = await client.get(f"{BASE}/case-exports/{uuid.uuid4()}")
        # The requester left the project: the same 404.
        async with world.factory() as s:
            await s.execute(delete(ProjectMember).where(ProjectMember.user_id == world.tess.id))
            await s.commit()
        left = await client.get(f"{BASE}/case-exports/{job_id}")
    assert (unknown.status_code, left.status_code) == (404, 404)
    assert left.json()["detail"] == unknown.json()["detail"]
    assert await _downloads(world) == []


async def test_starting_an_export_is_refused_before_anything_is_queued(world):
    async with _client(world, world.out) as outsider:
        not_a_member = await outsider.post(f"{BASE}/case-exports/cases", params={"project_id": str(world.a.id)},
                                           json={"format": "csv"})
    async with _client(world, world.tess) as client:
        no_project = await client.post(f"{BASE}/case-exports/cases", json={"format": "csv"})
        plain_excel = await _start(world, world.tess, format="xlsx")
        unknown_filter = await _start(world, world.tess, status=["no-such-status"])
        listed_without = await client.get(f"{BASE}/case-exports")
    assert not_a_member.status_code == 403
    assert (no_project.status_code, no_project.json()["detail"]["code"]) == (422, "project_required")
    assert (plain_excel.status_code, plain_excel.json()["detail"]) == (422, {
        "code": "format_invalid", "message": "An export of cases is written as one of: xlsx-v2, csv, json."})
    assert unknown_filter.status_code == 422
    assert (listed_without.status_code, listed_without.json()["detail"]["code"]) == (422, "project_required")
    async with world.factory() as s:
        assert (await s.execute(select(func.count()).select_from(TestCaseExportJob)
                                .where(TestCaseExportJob.project_id == world.a.id))).scalar() == 0
    assert _sent(world) == []


# ── 4. one at a time, and not without bound ──────────────────────────────────


async def test_one_export_in_progress_per_person_and_project(world):
    first = await _start(world, world.tess)
    second = await _start(world, world.tess, format="json")
    someone_else = await _start(world, world.lead)
    assert first.status_code == 202 and someone_else.status_code == 202
    assert second.status_code == 409
    assert second.json()["detail"] == {
        "code": "export_running", "job_id": first.json()["id"],
        "message": "You already have an export of this project in progress. Wait for it to finish.",
    }
    assert await _run(world, first.json()["id"]) == "succeeded"
    assert (await _start(world, world.tess, format="json")).status_code == 202
    assert _sent(world)[:2] == [first.json()["id"], someone_else.json()["id"]]


async def test_more_rows_than_a_job_holds_is_refused_with_the_count(world, monkeypatch):
    monkeypatch.setattr(vocab, "JOB_MAX_ROWS", 2)
    refused = await _start(world, world.tess)
    narrowed = await _start(world, world.tess, status=["active"])
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "job_too_large", "rows": 3, "limit": 2,
        "message": "3 cases match: a background export holds at most 2. Narrow the filters and export each part.",
    }
    assert narrowed.status_code == 202 and _sent(world) == [narrowed.json()["id"]]
    # A case added after the request was accepted: the worker counts again and fails the job, storing nothing.
    async with world.factory() as s:
        s.add(_case(world.a.id, "Added while queued"))
        await s.commit()
    assert await _run(world, narrowed.json()["id"]) == "failed"
    failed = await _job(world, narrowed.json()["id"])
    assert (failed.status, failed.error_code, failed.storage_key) == ("failed", "job_too_large", None)
    assert failed.error.startswith("3 cases match: a background export holds at most 2.")
    assert world.store.objects == {}


# ── 5. the direct exports name the background export ─────────────────────────


async def test_a_direct_export_over_its_limit_is_refused_and_names_the_background_export(world, monkeypatch):
    monkeypatch.setattr(test_management_exports, "_DIRECT_CASES_MAX", 2)
    params = {"project_id": str(world.a.id)}
    async with _client(world, world.vic) as client:
        plain = await client.get(f"{BASE}/cases/export/excel", params=params)
        lossless = await client.get(f"{BASE}/cases/export/v2", params={**params, "format": "csv"})
        within = await client.get(f"{BASE}/cases/export/v2", params={**params, "format": "csv", "status": "active"})
    for refused in (plain, lossless):
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert (detail["code"], detail["limit"]) == ("export_too_large", 2)
        assert detail["message"].startswith("More than 2 cases match: a direct export holds at most 2.")
        assert "in the background" in detail["message"] and "rows" not in detail
    assert within.status_code == 200 and len(_rows(within.content)) == 2


# ── 6. the runner ────────────────────────────────────────────────────────────


async def test_the_runner_fits_a_worker_pool_of_one_plus_one(world):
    """The production worker pool is 1 + 1: a job that holds its snapshot while it opens another session waits
    for the pool's timeout and fails. This pool allows two connections and gives up after five seconds."""
    started = await _start(world, world.lead, "history", format="xlsx")
    tight = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    try:
        outcome = await runner.run_export_job(
            started.json()["id"], storage=world.store,
            session_factory=async_sessionmaker(tight, expire_on_commit=False),
        )
    finally:
        await tight.dispose()
    assert outcome == "succeeded"
    done = await _job(world, started.json()["id"])
    assert (done.status, done.row_count, done.error_code) == ("succeeded", 4, None)
    assert done.expires_at - done.finished_at == timedelta(hours=vocab.EXPORT_TTL_HOURS)


async def test_a_message_delivered_twice_builds_one_file(world):
    started = await _start(world, world.tess)
    job_id = started.json()["id"]
    assert await _run(world, job_id) == "succeeded"
    before = dict(world.store.objects)
    assert await _run(world, job_id) == "skipped"
    assert await _run(world, uuid.uuid4()) == "skipped"
    assert world.store.objects == before


async def test_the_runner_reads_as_the_requester_and_records_why_it_failed(world):
    # The requester left the project while the job was queued: nothing is read for them.
    left = await _start(world, world.tess)
    async with world.factory() as s:
        await s.execute(delete(ProjectMember).where(ProjectMember.user_id == world.tess.id))
        await s.commit()
    assert await _run(world, left.json()["id"]) == "failed"
    gone = await _job(world, left.json()["id"])
    assert (gone.status, gone.error_code, gone.storage_key) == ("failed", "requester_gone", None)
    assert gone.error == "The account that started this export no longer has access to the project."

    # The store refuses the file: the row names the object (for the janitor) and says what happened.
    world.store.fail_put = True
    unstored = await _start(world, world.lead)
    assert await _run(world, unstored.json()["id"]) == "failed"
    failed = await _job(world, unstored.json()["id"])
    assert (failed.status, failed.error_code) == ("failed", "export_write")
    assert failed.error == "The export could not be stored (ConnectionError). Start it again."
    assert failed.storage_key == f"test-management-exports/{world.a.id}/{failed.id}.csv"
    async with _client(world, world.lead) as client:
        read = await client.get(f"{BASE}/case-exports/{failed.id}")
        file = await client.get(f"{BASE}/case-exports/{failed.id}/download")
    assert (read.json()["status"], read.json()["error_code"], read.json()["file_name"]) == (
        "failed", "export_write", None)
    assert (file.status_code, file.json()["detail"]["code"]) == (409, "export_failed")


async def test_the_task_takes_exactly_what_the_route_sends_and_a_refused_send_leaves_the_job_queued(world):
    from app.worker.tasks import export_test_cases_job, sweep_test_case_export_jobs

    inspect.signature(export_test_cases_job.run).bind(**runner.task_payload(uuid.uuid4()))
    inspect.signature(sweep_test_case_export_jobs.run).bind()
    assert runner._task.__module__ != runner.__name__, "the fixture's stand-in; the real one is read below"
    assert (export_test_cases_job.name, export_test_cases_job.max_retries) == (
        "app.worker.tasks.export_test_cases_job", 0)
    # The broker is down: the request still answers 202 and the job waits for the janitor.
    world.task.fail = True
    started = await _start(world, world.tess)
    assert started.status_code == 202, started.text
    assert (await _job(world, started.json()["id"])).status == "queued" and _sent(world) == []


# ── 7. the janitor ───────────────────────────────────────────────────────────


async def test_the_janitor_expires_a_finished_export_and_removes_its_file(world):
    kept = await _finished(world, world.lead)
    expired = await _finished(world, world.tess)
    now = datetime.now(timezone.utc)
    await _set(world, expired, expires_at=now - timedelta(minutes=1))
    summary = await runner.run_sweep(now=now, storage=world.store, session_factory=world.factory, task=_Task())
    assert (summary["expired"], summary["files_removed"], summary["interrupted"]) == (1, 1, 0)
    gone, still = await _job(world, expired), await _job(world, kept)
    assert (gone.status, gone.storage_key) == ("expired", None)
    assert (still.status, still.storage_key is not None) == ("succeeded", True)
    assert list(world.store.objects) == [(COMPLIANCE_BUCKET, still.storage_key)]
    async with _client(world, world.tess) as client:
        file = await client.get(f"{BASE}/case-exports/{expired}/download")
    assert (file.status_code, file.json()["detail"]["code"]) == (410, "export_expired")


async def test_the_janitor_fails_an_export_whose_worker_died_and_cleans_up_after_a_failure(world):
    now = datetime.now(timezone.utc)
    dead = (await _start(world, world.tess)).json()["id"]
    await _set(world, dead, status="running", started_at=now - timedelta(minutes=vocab.JOB_STALE_MINUTES + 1))
    busy = (await _start(world, world.lead)).json()["id"]
    await _set(world, busy, status="running", started_at=now - timedelta(minutes=5))
    world.store.objects[(COMPLIANCE_BUCKET, "leftover")] = b"half a file"
    failed = (await _start(world, world.vic)).json()["id"]
    await _set(world, failed, status="failed", error_code="export_write", storage_key="leftover")

    summary = await runner.run_sweep(now=now, storage=world.store, session_factory=world.factory, task=_Task())

    assert (summary["interrupted"], summary["files_removed"], summary["expired"]) == (1, 1, 0)
    was_dead, was_busy, was_failed = [await _job(world, job_id) for job_id in (dead, busy, failed)]
    assert (was_dead.status, was_dead.error_code) == ("failed", "interrupted")
    assert was_dead.error == "The export was interrupted before it finished. Start it again."
    assert was_busy.status == "running", "an export that is still being built is left alone"
    assert (was_failed.status, was_failed.storage_key) == ("failed", None)
    assert world.store.objects == {}


async def test_the_janitor_sends_a_lost_export_again_three_times_then_fails_it(world):
    now = datetime.now(timezone.utc)
    lost = (await _start(world, world.tess)).json()["id"]
    fresh = (await _start(world, world.lead)).json()["id"]
    await _set(world, lost, requested_at=now - timedelta(minutes=vocab.QUEUED_REDISPATCH_MINUTES + 1))
    task = _Task()
    for attempt in range(1, vocab.REDISPATCH_MAX + 1):
        summary = await runner.run_sweep(now=now, storage=world.store, session_factory=world.factory, task=task)
        assert (summary["redispatched"], summary["interrupted_queued"]) == (1, 0)
        assert (await _job(world, lost)).attempts == attempt
    assert task.calls == [{"kwargs": {"job_id": lost}}] * vocab.REDISPATCH_MAX, "only the lost job, as the route sends it"
    assert _sent(world) == [lost, fresh], "the route's own two sends went to the fixture's stand-in"

    # The broker refusing the send is counted and leaves the job queued for the next hour.
    await _set(world, lost, attempts=0)
    down = await runner.run_sweep(now=now, storage=world.store, session_factory=world.factory, task=_Task(fail=True))
    assert (down["redispatched"], down["redispatch_failed"]) == (0, 1)
    assert (await _job(world, lost)).status == "queued"

    await _set(world, lost, attempts=vocab.REDISPATCH_MAX)
    last = await runner.run_sweep(now=now, storage=world.store, session_factory=world.factory, task=task)
    assert (last["redispatched"], last["interrupted_queued"]) == (0, 1)
    given_up = await _job(world, lost)
    assert (given_up.status, given_up.error_code) == ("failed", "interrupted")
    assert (await _job(world, fresh)).status == "queued" and (await _job(world, fresh)).attempts == 0


# ── 8. recorded as downloads, never as changes ──────────────────────────────


async def test_downloads_are_recorded_in_the_settings_audit_log_and_never_in_the_audit_trail(world):
    before = await _trail(world)
    job_id = await _finished(world, world.tess, status=["active"])
    async with _client(world, world.tess) as client:
        await client.get(f"{BASE}/case-exports/{job_id}")
        await client.get(f"{BASE}/case-exports", params={"project_id": str(world.a.id)})
        assert await _downloads(world) == [], "starting, building and reading an export is not a download"
        file = await client.get(f"{BASE}/case-exports/{job_id}/download")
    assert file.status_code == 200
    recorded = await _downloads(world)
    assert [(row.action, row.actor_id, row.actor_name) for row in recorded] == [
        (download_audit.TEST_CASES_DOWNLOADED, world.tess.id, world.tess.username)]
    assert recorded[0].changed_fields == [
        f"project_id={world.a.id}", "format=csv", "rows=2", f"subject=job:{job_id}", "via=session"]
    assert await _trail(world) == before


# ── 9. the audit trail ───────────────────────────────────────────────────────


async def _changes(world, *titles):
    """One entry of the trail per title, an hour apart from ``T0``; the first by Tess, the others by the lead."""
    async with world.factory() as s:
        s.add_all([
            TestCaseAuditLog(
                project_id=world.a.id, entity_type="test_case", entity_id=world.pay.id, action="updated",
                actor_id=(world.lead if index else world.tess).id, actor_name="=lead" if index else "tess",
                old_values={"title": "before"}, new_values={"title": title}, created_at=T0 + timedelta(hours=index),
            ) for index, title in enumerate(titles)
        ])
        s.add(TestCaseAuditLog(project_id=world.b.id, entity_type="test_case", entity_id=world.b_case.id,
                               action="updated", actor_name="out", created_at=T0))
        await s.commit()


async def _public_key(world, key_id):
    async with world.factory() as s:
        return (await compliance_signing.public_keys(s))[key_id]


async def test_the_audit_trail_runs_as_a_job_and_its_file_is_the_direct_exports(world):
    await _changes(world, "one", "two", "three")
    async with world.factory() as s:                    # the hourly checkpoint makes the deployment's key
        await compliance_signing.active_signing_key(s, actor=None, create=True)
        await s.commit()
    for person in (world.tess, world.vic):
        assert (await _start(world, person, "audit")).status_code == 403
    assert _sent(world) == []

    window = {"from": (T0 + timedelta(minutes=30)).isoformat(), "to": (T0 + timedelta(hours=5)).isoformat()}
    before = await _trail(world)
    job_id = await _finished(world, world.lead, "audit", format="json", action=["updated"],
                             actor_id=str(world.lead.id), **window)
    async with _client(world, world.lead) as client:
        read = (await client.get(f"{BASE}/case-exports/{job_id}")).json()
        file = await client.get(f"{BASE}/case-exports/{job_id}/download")
        direct = await client.get(f"{BASE}/audit/export", params={
            "project_id": str(world.a.id), "format": "json", "action": "updated", "actor_id": str(world.lead.id),
            **window})
    assert (read["kind"], read["row_count"], read["file_name"][:21]) == ("audit", 2, "test-management-audit")
    document, straight = json.loads(file.content), json.loads(direct.content)
    assert [entry["new_values"]["title"] for entry in document["entries"]] == ["three", "two"], (
        "newest first; Tess's change, the other project's and what lies outside the dates are not in the file")
    assert document["entries"] == straight["entries"]
    assert document["manifest"] == read["manifest"]
    assert document["manifest"]["filters"] == {
        "action": ["updated"], "actor_id": str(world.lead.id), **read["filters"]}
    assert set(read["filters"]) == {"action", "actor_id", "from", "to"}
    # The same facts travel in the headers, for the CSV file that has nowhere else to say them.
    assert file.headers["x-audit-export-sha256"] == read["manifest"]["sha256"] == straight["manifest"]["sha256"]
    assert file.headers["x-audit-export-rows"] == "2"
    for signed in (document, straight):
        signature = signed["signature"]
        assert signature["manifest_sha256"] == audit_export.manifest_digest(signed["manifest"])
        statement = audit_export.SIGNED_STATEMENT.format(
            project_id=world.a.id, manifest_sha256=signature["manifest_sha256"], key_id=signature["key_id"])
        load_pem_public_key((await _public_key(world, signature["key_id"])).encode()).verify(
            base64.b64decode(signature["signature"]), statement.encode())       # raises when it does not hold
    # Recorded as downloads of the trail, with the digest of what was taken; the trail itself did not change.
    recorded = await _downloads(world, "test_audit_export")
    assert [row.action for row in recorded] == [download_audit.TEST_AUDIT_EXPORT_DOWNLOADED] * 2
    assert f"sha256={read['manifest']['sha256']}" in recorded[0].changed_fields
    assert f"subject=job:{job_id}" in recorded[0].changed_fields
    assert await _trail(world) == before


async def test_a_direct_audit_export_over_its_limit_names_the_background_one(world, monkeypatch):
    await _changes(world, "one", "two", "three")
    monkeypatch.setattr(audit_export, "AUDIT_EXPORT_MAX_ROWS", 2)
    async with _client(world, world.lead) as client:
        refused = await client.get(f"{BASE}/audit/export", params={"project_id": str(world.a.id)})
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "export_too_large", "rows": 3, "limit": 2,
        "message": "3 audit entries match: a direct export holds at most 2. Export them in the background from the "
                   "Audit tab, or narrow the dates or the filters."}
    assert await _downloads(world, "test_audit_export") == []
    job_id = await _finished(world, world.lead, "audit")
    async with _client(world, world.lead) as client:
        rows = _rows((await client.get(f"{BASE}/case-exports/{job_id}/download")).content)
    assert [json.loads(row["new_values"])["title"] for row in rows] == ["three", "two", "one"]
    assert rows[0]["actor_name"] == "'=lead", "a formula-looking name is written inert"


async def test_an_audit_export_is_refused_as_the_audit_tab_refuses_the_same_filters(world):
    backwards = await _start(world, world.lead, "audit", **{"from": T0.isoformat(), "to": T0.isoformat()})
    workbook = await _start(world, world.lead, "audit", format="xlsx")
    assert (backwards.status_code, backwards.json()["detail"]) == (422, audit_export.AUDIT_RANGE_INVALID)
    assert (workbook.status_code, workbook.json()["detail"]["message"]) == (
        422, "An export of audit entries is written as one of: csv, json.")
    assert _sent(world) == []
