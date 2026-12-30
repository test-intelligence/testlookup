"""W13 TCL-04 against real PostgreSQL: export -> import round trip.

8. N generated cases (a seeded generator inside the test: titles starting
   ``=`` / ``-`` / ``+`` / ``@``, unicode, tags, steps, suites) are exported by
   the REAL Excel export route of project A and imported into project B through
   the real import route: the same title, type, priority, severity, feature
   area, objective, preconditions, step actions, expected result, automated
   flag, automation status, tags, suite and description; every case a Draft at
   version 1. A re-import of the same file -> every row ``duplicate``.
9. TM-1 I1: the lossless CSV export of project A, edited and imported back
   into A with ``mode=upsert``: an untouched row is ``unchanged`` (no new
   version), an edited row gets ONE new version through the edit path (audit
   row, snapshot, each step's expected result kept, a masked parameter's
   secret kept), a stale ``Version`` is a ``conflict`` that overwrites
   nothing, another project's ID is refused, and a row without an ID is
   created. The same file again changes nothing. The default mode still
   ignores ``ID``.
10. TM-4 A2: the audit export of a project writes its entries with a digest
    that the file reproduces, filters by action and by date, and records the
    download in ``settings_audit_log``, not in the trail it exports.
"""
from __future__ import annotations

import csv
import io
import json
import os
import random
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.core.test_library_vocab import AUTOMATION_STATUSES, CASE_PRIORITIES, CASE_SEVERITIES
from app.models.postgres import ManagedTestCase, Project, SettingsAuditLog, TestCaseVersion, User, UserRole
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.routers import test_management as tm_router

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

N = 30
FIELDS = ("title", "test_type", "priority", "severity", "feature_area", "objective", "preconditions",
          "expected_result", "is_automated", "automation_status", "tags", "suite_name", "description")


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    # The app's own engine is lazily built on whichever loop first touches it
    # (a route's activity write, a service's own session); dispose it before
    # and after, or its pooled connections outlive this test's loop and the
    # next module that uses AsyncSessionLocal gets "Event loop is closed".
    from app.db import postgres as app_postgres

    dsn = _dsn()
    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(dsn, pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


def _generated(project_id) -> list[ManagedTestCase]:
    """A seeded, varied library (built inside the test, never at collection)."""
    rng = random.Random(1307)
    prefixes = ["=SUM(A{i}:A2)", "-minus {i}", "+plus {i}", "@at {i}", "Ünïcødé {i} 日本語", "Plain case {i}"]
    texts = ["=1+1 objective", "- a dash first", "Checks the basket", "Ünïcødé → ✓", "  leading spaces"]
    cases = []
    for i in range(N):
        steps = [{"step_number": n + 1, "action": f"{rng.choice(texts).strip()} step {n + 1}", "expected_result": ""}
                 for n in range(rng.randint(0, 3))]
        cases.append(ManagedTestCase(
            id=uuid.uuid4(), project_id=project_id, title=prefixes[i % len(prefixes)].format(i=i),
            status=rng.choice(["draft", "approved", "active", "review_requested"]), version=rng.randint(1, 4),
            test_type=rng.choice(["functional", "e2e", "smoke", "regression"]),
            priority=rng.choice(CASE_PRIORITIES), severity=rng.choice(CASE_SEVERITIES),
            feature_area=rng.choice([None, "Payments", "=area"]), objective=rng.choice([None, *texts]),
            preconditions=rng.choice([None, "Signed in", "@admin present"]), steps=steps or None,
            expected_result=rng.choice([None, "Paid", "=OK"]), is_automated=rng.random() < 0.5,
            automation_status=rng.choice(AUTOMATION_STATUSES),
            tags=rng.sample(["smoke", "pay", "=tag", "ünï"], rng.randint(0, 3)) or None,
            suite_name=rng.choice([None, "Checkout", "=Suite"]),
            description=rng.choice([None, "Line one\nline two", "-negative description"]),
            ai_generated=False,
        ))
    return cases


@pytest.fixture
async def world(pg_engine):
    token = uuid.uuid4().hex[:10]
    admin = User(id=uuid.uuid4(), email=f"w13i-{token}@example.invalid", username=f"w13i-{token}",
                 full_name="W13 Importer", hashed_password="not-a-real-password", role=UserRole.ADMIN, is_active=True)
    a = Project(id=uuid.uuid4(), name=f"W13 import A {token}", slug=f"w13-import-a-{token}")
    b = Project(id=uuid.uuid4(), name=f"W13 import B {token}", slug=f"w13-import-b-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    source = _generated(a.id)
    async with factory() as s:
        s.add_all([admin, a, b])
        await s.flush()
        s.add_all(source)
        await s.commit()
    try:
        yield SimpleNamespace(factory=factory, admin=admin, a=a, b=b, source=source)
    finally:
        async with factory() as s:
            await s.execute(delete(AuditRow).where(AuditRow.project_id.in_([a.id, b.id])))
            await s.execute(delete(Project).where(Project.id.in_([a.id, b.id])))
            await s.execute(delete(User).where(User.id == admin.id))
            await s.commit()


def _client(world):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: world.admin
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _comparable(case) -> tuple:
    actions = [s["action"] for s in (case.steps or [])]
    return (*[getattr(case, f) for f in FIELDS], actions)


async def test_an_export_imports_into_another_project_unchanged_and_then_only_duplicates(world):
    async with _client(world) as client:
        export = await client.get("/api/v1/test-management/cases/export/excel", params={"project_id": str(world.a.id)})
        assert export.status_code == 200, export.text
        files = {"file": ("test-cases.xlsx", export.content,
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        url = "/api/v1/test-management/cases/import"
        dry = await client.post(url, params={"project_id": str(world.b.id)}, files=files)
        applied = await client.post(url, params={"project_id": str(world.b.id), "dry_run": "false"}, files=files)
        again = await client.post(url, params={"project_id": str(world.b.id)}, files=files)
    assert dry.status_code == 200, dry.text
    assert dry.json()["summary"] == {"rows": N, "create": N, "duplicate": 0, "invalid": 0, "created": 0,
                                     "update": 0, "unchanged": 0, "conflict": 0, "updated": 0}
    assert dry.json()["mode"] == "create"
    assert set(dry.json()["headers"]["ignored"]) >= {"Status", "Version", "ID", "AI Generated"}
    assert dry.json()["headers"]["unknown"] == []
    assert applied.json()["summary"]["created"] == N, applied.text
    assert {r["outcome"] for r in again.json()["rows"]} == {"duplicate"}

    async with world.factory() as s:
        imported = (await s.execute(select(ManagedTestCase).where(ManagedTestCase.project_id == world.b.id))).scalars().all()
    assert len(imported) == N
    assert {(c.status, c.version) for c in imported} == {("draft", 1)}
    by_title = {c.title: c for c in imported}
    for original in world.source:
        copy = by_title[original.title]
        assert _comparable(copy) == _comparable(original), original.title


# ── 9. update on import (mode=upsert) ────────────────────────────────────────


def _rewrite(content: bytes, edit) -> bytes:
    """Read the exported CSV, let ``edit(rows)`` change the row dicts, write it back."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    rows = list(reader)
    rows = edit(rows) or rows
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=reader.fieldnames, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


async def test_an_edited_export_updates_its_own_cases_and_overwrites_nothing_stale(world):
    editable = [c for c in world.source if c.status in ("draft", "approved", "active", "review_requested")]
    target, stale, untouched = editable[0], editable[1], editable[2]
    secret = [{"name": "password", "value": "s3cret", "mode": "masked", "masked": True}]
    async with world.factory() as s:
        row = await s.get(ManagedTestCase, target.id)
        row.steps = [{"step_number": 1, "action": "Open the basket", "expected_result": "Two items"}]
        row.parameters = secret
        other = ManagedTestCase(id=uuid.uuid4(), project_id=world.b.id, title="Another project's case",
                                status="draft", version=1, test_type="functional", priority="medium",
                                severity="major", automation_status="not_automated", ai_generated=False)
        s.add(other)
        await s.commit()
    url = "/api/v1/test-management/cases/import"
    params = {"project_id": str(world.a.id), "mode": "upsert"}
    async with _client(world) as client:
        export = await client.get("/api/v1/test-management/cases/export/v2",
                                  params={"project_id": str(world.a.id), "format": "csv"})
        assert export.status_code == 200, export.text
        assert b"s3cret" not in export.content

        def edit(rows):
            by_id = {r["ID"]: r for r in rows}
            mine = by_id[str(target.id)]
            mine["Objective"] = "A new objective"
            steps = json.loads(mine["Steps JSON"])
            steps.append({"action": "Pay by card", "expected_result": "The order is confirmed"})
            mine["Steps JSON"] = json.dumps(steps)
            by_id[str(stale.id)]["Version"] = str(stale.version + 5)
            by_id[str(stale.id)]["Objective"] = "Must not be written"
            foreign = dict(mine, ID=str(other.id), Title="Aimed at another project")
            fresh = dict(mine, ID="", Version="", Title="A brand new case from the same file",
                         **{"Steps JSON": "", "Parameters JSON": ""})
            return [*rows, foreign, fresh]

        content = _rewrite(export.content, edit)
        files = {"file": ("test-cases.csv", content, "text/csv")}
        dry = await client.post(url, params=params, files=files)
        applied = await client.post(url, params={**params, "dry_run": "false"}, files=files)
        again = await client.post(url, params={**params, "dry_run": "false"}, files=files)
        default_mode = await client.post(url, params={"project_id": str(world.a.id)}, files=files)

    assert dry.status_code == 200, dry.text
    assert dry.json()["headers"]["unknown"] == [] and {"ID", "Version"} <= set(dry.json()["headers"]["recognised"])
    outcomes = {r["case_id"]: r for r in dry.json()["rows"] if r["case_id"]}
    assert outcomes[str(target.id)]["outcome"] == "update"
    assert outcomes[str(target.id)]["changed_fields"] == ["objective", "steps"], "the masked parameter is no change"
    assert outcomes[str(stale.id)]["outcome"] == "conflict"
    assert outcomes[str(untouched.id)]["outcome"] == "unchanged"
    summary = dry.json()["summary"]
    assert (summary["update"], summary["conflict"], summary["invalid"], summary["create"]) == (1, 1, 1, 1)
    assert summary["unchanged"] == N - 2 and summary["updated"] == 0

    assert applied.status_code == 200, applied.text
    assert (applied.json()["summary"]["updated"], applied.json()["summary"]["created"]) == (1, 1)
    # the same file again: the case is a version ahead of the file, and says already what the file says
    second = {r["case_id"]: r["outcome"] for r in again.json()["rows"] if r["case_id"]}
    assert second[str(target.id)] == "unchanged" and again.json()["summary"]["updated"] == 0
    assert second[str(stale.id)] == "conflict", "this row says something else than its case"
    # the default mode never reads ID: every row is judged as a new case
    assert default_mode.json()["mode"] == "create"
    assert {r["outcome"] for r in default_mode.json()["rows"]} <= {"create", "duplicate"}

    async with world.factory() as s:
        after = await s.get(ManagedTestCase, target.id)
        kept = await s.get(ManagedTestCase, stale.id)
        same = await s.get(ManagedTestCase, untouched.id)
        foreign_case = await s.get(ManagedTestCase, other.id)
        versions = (await s.execute(select(TestCaseVersion).where(
            TestCaseVersion.test_case_id == target.id))).scalars().all()
        audit = (await s.execute(select(AuditRow).where(
            AuditRow.entity_id == target.id, AuditRow.action == "updated"))).scalars().all()
    assert after.version == target.version + 1 and after.status == target.status
    assert after.objective == "A new objective"
    assert [(st["action"], st["expected_result"]) for st in after.steps] == [
        ("Open the basket", "Two items"), ("Pay by card", "The order is confirmed")]
    assert after.parameters == secret, "the stored secret survives an export that never carried it"
    assert len(audit) == 1
    snapshot = max(versions, key=lambda v: v.version)
    assert snapshot.version == after.version and "row" in (snapshot.change_summary or "")
    assert kept.version == stale.version and kept.objective == stale.objective
    assert same.version == untouched.version
    assert foreign_case.title == "Another project's case" and foreign_case.version == 1


# ── 10. the audit export ─────────────────────────────────────────────────────


async def test_the_audit_export_is_checkable_and_does_not_write_to_its_own_trail(world):
    import hashlib

    from app.services.canonical_json import canonical_json_bytes

    url = "/api/v1/test-management/cases/import"
    content = "Title,Objective\r\nAudited case one,first\r\nAudited case two,second\r\n".encode()
    audit_url = "/api/v1/test-management/audit/export"
    scope = {"project_id": str(world.a.id), "format": "json"}
    try:
        async with _client(world) as client:
            created = await client.post(url, params={"project_id": str(world.a.id), "dry_run": "false"},
                                        files={"file": ("two.csv", content, "text/csv")})
            assert created.json()["summary"]["created"] == 2, created.text
            first = await client.get(audit_url, params=scope)
            second = await client.get(audit_url, params=scope)
            none = await client.get(audit_url, params={**scope, "action": "no_such_action"})
            past = await client.get(audit_url, params={**scope, "to": "2000-01-01T00:00:00Z"})
            listed = await client.get("/api/v1/test-management/audit",
                                      params={"project_id": str(world.a.id), "action": ["created", "deleted"],
                                              "actor_id": str(world.admin.id)})
        assert first.status_code == 200, first.text
        document = first.json()
        assert document["manifest"]["row_count"] == len(document["entries"]) == 2
        assert {e["action"] for e in document["entries"]} == {"created"}
        digest = hashlib.sha256()
        for item in document["entries"]:
            digest.update(canonical_json_bytes(item) + b"\n")
        assert digest.hexdigest() == document["manifest"]["sha256"] == first.headers["x-audit-export-sha256"]
        assert second.json()["manifest"]["sha256"] == document["manifest"]["sha256"], "an export does not count itself"
        assert none.json()["manifest"]["row_count"] == 0 and past.json()["manifest"]["row_count"] == 0
        assert listed.status_code == 200 and listed.json()["total"] == 2
        async with world.factory() as s:
            recorded = (await s.execute(select(SettingsAuditLog).where(
                SettingsAuditLog.setting_key == f"test_audit_export:{world.a.id}"))).scalars().all()
        assert len(recorded) == 4 and {r.actor_id for r in recorded} == {world.admin.id}
        # Compared as a whole: the rows come back in no particular order.
        digest_of_nothing = hashlib.sha256().hexdigest()
        assert sorted(r.changed_fields[2:] for r in recorded) == sorted(
            [["rows=2", f"sha256={document['manifest']['sha256']}"]] * 2 + [["rows=0", f"sha256={digest_of_nothing}"]] * 2
        )
    finally:
        async with world.factory() as s:
            await s.execute(delete(SettingsAuditLog).where(
                SettingsAuditLog.setting_key == f"test_audit_export:{world.a.id}"))
            await s.commit()
