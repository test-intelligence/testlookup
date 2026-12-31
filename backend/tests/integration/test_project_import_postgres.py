"""W24 ADM-05 — the project import against a real PostgreSQL and the REAL local object store (§6.3 G-C).

The source is G-A's ``seed_transfer_project`` (≥ 1 row of every exported entity),
exported through G-B's REAL runner (``run_export_job``); every import goes through
the ASGI route (``POST /api/v1/projects/import`` as an ADMIN) and the REAL runner
(``run_import_job``) on this module's engine. Proven:

1. ROUND TRIP — for EVERY exported entity ``count(new) == count(source)`` (> 0); every
   FK of every imported row points inside the NEW project; authorship maps to the
   same users by username, and to NULL for a user deactivated between export and
   import (counted ``user_not_found``); assignments cleared (counted); every inert
   value in force; exactly ONE active release; the in-review case arrived ``draft``;
   ``project.created`` + ``project.imported`` on the new project; ZERO run history /
   defects / holds / knowledge sources / digests in it; the importer is a member and
   no seeded user is.
2. The same upload + the same ``client_token`` twice → ONE job, ONE project (200 on
   the second POST); a NEW token → ``… (imported 2)``.
3. A MID-IMPORT FAILURE (the ``test_plans`` batch raises) leaves no project, no
   ``qalead-<slug>`` user, no orphan row; the job reads ``import_failed``; the upload
   object is removed.
4. Every REFUSED-BEFORE-ANY-WRITE archive: an engine listener counts ZERO INSERT
   statements during the job and ``projects`` is unchanged.
5. authz — an engineer / a QA lead POST → 403; another ADMIN's import job → the
   SAME 404 body as an unknown id.
6. W25d HYG-02 — the step-0 FIXTURE ``tests/fixtures/project_export_w24_schema1.zip`` (a REAL
   pre-W25d export: 30 entities, ``quality_gates`` 1 row) imports; ``quality_gates`` is
   reported skipped (``retired_table``, 1 row) and every exported table arrives with
   exactly the manifest's rows.

7. W30 (ADM-05 phase 2) — a body-less export has no ``history`` block, no documents / objects counts and
   no retention pause; a phase-1 importer (``SUPPORTED_SCHEMA_VERSIONS`` patched to ``(1,)``) meeting a
   small schema-2 archive reads ``schema_newer`` naming "2" and "1"; a schema-5 archive reads
   ``schema_newer`` naming "1, 2, 3, 4, 5".
   W37 D-1: its 2-vs-3 twin — a W30 importer (``(1, 2)``) meeting a schema-3 history archive reads
   ``schema_newer`` naming "3" and "1, 2".
   The run-history round trip is ``test_project_history_transfer_postgres_mongo.py``.
8. TM-9 M5 — ``tests/fixtures/project_export_0_1_1_catalog.zip``, written by the released 0.1.1, imports whole.

Fixture rule (§6.3): ``dispose_engine_for_loop()`` before the engine is built and
after it is disposed; the route's ``get_db`` and the runner run on THIS module's
engine (so the listener sees every statement); storage = ``LocalStorageProvider``
on a temporary directory; no Mongo; Redis is closed only if this module bound it.
Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` migrated to head (0252).
"""
from __future__ import annotations

import inspect
import io
import json
import os
import uuid
import zipfile
from collections import Counter
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]


def _dsn() -> str:
    value = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


class _InsertCounter:
    """An engine-level listener: every INSERT statement the engine sends, while armed."""

    def __init__(self) -> None:
        self.armed = False
        self.inserts: list[str] = []

    def __call__(self, conn, cursor, statement, parameters, context, executemany) -> None:
        if self.armed and statement.lstrip().upper().startswith("INSERT"):
            self.inserts.append(statement.split("(")[0].strip())


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _members(archive: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        return {info.filename: zf.read(info) for info in zf.infolist()}


def _rewrap(
    archive: bytes, *, replace: Optional[dict[str, Optional[bytes]]] = None,
    manifest: Optional[Callable[[dict[str, Any]], None]] = None, relist: bool = False, unsign: bool = False,
) -> bytes:
    """A variant of a real export: members replaced / added / removed, the manifest edited,
    its ``files`` list recomputed (``relist``), ``signature.json`` dropped (``unsign``)."""
    import hashlib

    members = _members(archive)
    for name, data in (replace or {}).items():
        if data is None:
            members.pop(name, None)
        else:
            members[name] = data
    doc = json.loads(members["manifest.json"])
    if manifest is not None:
        manifest(doc)
    if relist:
        doc["files"] = [
            {"name": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
            for n, b in sorted(members.items()) if n not in ("manifest.json", "signature.json")
        ]
    if manifest is not None or relist:
        members["manifest.json"] = json.dumps(doc, sort_keys=True).encode("utf-8")
    if unsign:
        members.pop("signature.json", None)
    return _zip(members)


async def _cleanup(sessions: Any, seeded: Any, people: list[Any]) -> None:
    """The source, every project this module imported (+ their secrets and synthetic QA leads), the people and the
    instance secrets the seed overwrote — CI shares ONE database across modules (#308: a leaked GitHub integration
    failed the integration-health sweep three modules later)."""
    from app.models.postgres import ProjectDataJob
    from tests.integration.project_transfer_seed import remove_transfer_data

    people_ids = [p.id for p in people]
    async with sessions() as db:
        imported = (await db.execute(
            select(ProjectDataJob.project_id).where(
                ProjectDataJob.requested_by_id.in_(people_ids), ProjectDataJob.project_id.is_not(None))
        )).scalars().all()
    await remove_transfer_data(sessions, seeded, project_ids=imported, user_ids=people_ids)


async def _setup_failed(sessions: Any, seeded: Any, people: list[Any]) -> None:
    """The fixture's setup raised (a seed or an export that failed): remove what it already committed."""
    from sqlalchemy import delete

    from app.models.postgres import User

    if seeded is not None:
        await _cleanup(sessions, seeded, people)
        return
    async with sessions() as db:
        await db.execute(delete(User).where(User.id.in_([p.id for p in people])))
        await db.commit()


def _user(tag: str, role: str, label: str) -> Any:
    from app.models.postgres import User

    username = f"w24c-{label}-{tag}"
    return User(id=uuid.uuid4(), email=f"{username}@w24c.example.test", username=username, full_name=None,
                hashed_password="!integration", role=role, is_active=True)


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def env(tmp_path_factory):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.core import deps
    from app.db import mongo as app_mongo
    from app.db import postgres as app_postgres
    from app.db import redis_client
    from app.db import storage as storage_module
    from app.models.postgres import Project, ProjectDataJob, User, UserRole
    from app.routers import project_data
    from app.services import project_data_job_service as jobs
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET
    from app.worker import project_data_runner as runner
    from app.worker import tasks
    from tests.integration.project_transfer_seed import make_sentinels, seed_transfer_project

    await app_postgres.dispose_engine_for_loop()
    mongo_was_bound, redis_was_bound = app_mongo._client is not None, redis_client._pool is not None
    engine = create_async_engine(_dsn(), pool_size=4, max_overflow=4)
    counter = _InsertCounter()
    event.listen(engine.sync_engine, "before_cursor_execute", counter)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    patcher = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("w24c-objects")
    patcher.setattr(storage_module.settings, "LOCAL_STORAGE_PATH", str(root))
    storage = storage_module.LocalStorageProvider(default_bucket="artifacts")
    patcher.setattr(storage_module, "get_storage_provider", lambda: storage)
    dispatched: list[list[str]] = []

    def apply_async(*, args, **_kw):          # the REAL payload is bound, never only recorded
        inspect.signature(tasks.import_project_data.run).bind(*args)
        dispatched.append(list(args))

    patcher.setattr(tasks.import_project_data, "apply_async", apply_async)

    tag = uuid.uuid4().hex[:10].translate(str.maketrans("0123456789abcdef", "ghjkmnpqrstvwxyz"))
    admin = _user(tag, UserRole.ADMIN.value, "admin")
    other_admin = _user(tag, UserRole.ADMIN.value, "admin2")
    lead = _user(tag, UserRole.QA_LEAD.value, "lead")
    engineer = _user(tag, UserRole.QA_ENGINEER.value, "eng")
    people = [admin, other_admin, lead, engineer]
    async with sessions() as db:
        db.add_all(people)
        await db.commit()
    for person in people:
        deps._bind_credential_kind(person, deps.CREDENTIAL_KIND_JWT)
    seeded = None
    try:
        async with sessions() as db:
            seeded = await seed_transfer_project(db, sentinels=make_sentinels())
        async with sessions() as db:
            source = await db.get(Project, seeded.project_id)
            export_job = await jobs.create_export_job(db, project=source, actor=admin)
            await db.commit()
        await runner.run_export_job(export_job.id, storage=storage, session_factory=sessions)
        async with sessions() as db:
            exported = await db.get(ProjectDataJob, export_job.id)
        assert exported.status == "succeeded", (exported.error_code, exported.error)   # G-B's real export runner
        archive = await storage.get_object_content(exported.storage_key, bucket=COMPLIANCE_BUCKET)
    except BaseException:                     # a failed SETUP must not leak its people / seed into the shared DB
        await _setup_failed(sessions, seeded, people)
        patcher.undo()
        event.remove(engine.sync_engine, "before_cursor_execute", counter)
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()
        raise

    state = SimpleNamespace(user=admin)
    app = FastAPI()
    app.include_router(project_data.router)
    app.dependency_overrides[deps.get_current_active_user] = lambda: state.user

    async def own_db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[app_postgres.get_db] = own_db

    async def call(method: str, path: str, *, user: Any = None, **kwargs: Any):
        state.user = user or admin
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    try:
        yield SimpleNamespace(
            sessions=sessions, storage=storage, root=root, counter=counter, call=call, dispatched=dispatched,
            seeded=seeded, archive=archive, admin=admin, other_admin=other_admin, lead=lead, engineer=engineer,
            runner=runner, tag=tag, User=User,
        )
    finally:
        patcher.undo()
        await _cleanup(sessions, seeded, people)
        event.remove(engine.sync_engine, "before_cursor_execute", counter)
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()
        if not redis_was_bound and redis_client._pool is not None:   # close ONLY what this module bound
            await redis_client.close_redis()
        if not mongo_was_bound and app_mongo._client is not None:
            await app_mongo.close_mongo()


# ── helpers ──────────────────────────────────────────────────────────────────


async def _post(env, archive: bytes, *, token: Optional[uuid.UUID] = None, name: Optional[str] = None,
                user: Any = None):
    data = {"client_token": str(token or uuid.uuid4())}
    if name:
        data["name"] = name
    return await env.call("POST", "/api/v1/projects/import", user=user,
                          files={"file": ("export.zip", archive, "application/zip")}, data=data)


async def _job(env, job_id: Any) -> Any:
    from app.models.postgres import ProjectDataJob

    async with env.sessions() as db:
        return await db.get(ProjectDataJob, uuid.UUID(str(job_id)))


async def _import(env, archive: bytes, **kwargs: Any) -> Any:
    """POST through the route (202), then the REAL runner on this engine; returns the job row."""
    response = await _post(env, archive, **kwargs)
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    assert env.dispatched[-1] == [job_id]
    await env.runner.run_import_job(uuid.UUID(job_id), storage=env.storage, session_factory=env.sessions)
    return await _job(env, job_id)


async def _scalar(env, sql: str, **params: Any) -> Any:
    async with env.sessions() as db:
        return (await db.execute(text(sql), params)).scalar_one()


def _in_project(table: Any, project_id: uuid.UUID) -> Any:
    """The rows of ``table`` belonging to ``project_id`` (directly, or through the parent's scope)."""
    from app.models.postgres import Base
    from app.services.project_export_entities import spec_for

    spec = spec_for(table.name)
    if table.name == "projects":
        return table.c.id == project_id
    if "project_id" in table.c:
        return table.c.project_id == project_id
    parent_name, column = spec.parent
    parent = Base.metadata.tables[parent_name]
    return table.c[column].in_(select(parent.c.id).where(_in_project(parent, project_id)))


async def _column_values(env, table_name: str, column: str, project_id: uuid.UUID) -> list[Any]:
    from app.models.postgres import Base

    table = Base.metadata.tables[table_name]
    async with env.sessions() as db:
        return list((await db.execute(select(table.c[column]).where(_in_project(table, project_id)))).scalars())


# ── 1. the round trip ────────────────────────────────────────────────────────


async def test_the_round_trip_copies_every_entity_into_a_new_project_and_nothing_else(env):
    from app.models.postgres import Base, User
    from app.services import project_export_vocab as vocab
    from app.services.project_export_entities import exported_columns, plan
    from tests.integration.project_transfer_seed import exported_counts

    seeded = env.seeded
    async with env.sessions() as db:
        source_counts = await exported_counts(db, seeded.project_id)
    assert all(count > 0 for count in source_counts.values()), source_counts       # declaration is not emission
    source_users = {
        (spec.table, column): Counter(await _column_values(env, spec.table, column, seeded.project_id))
        for spec in plan() for column in spec.user_refs
        if column in exported_columns(spec)      # W37: a schema-3 user ref (executed_by_id) is not in a schema-1 archive
    }
    source_cleared = {
        (spec.table, column): sum(v is not None for v in await _column_values(env, spec.table, column, seeded.project_id))
        for spec in plan() for column in spec.cleared
    }
    in_review = sum(
        status in vocab.REVIEW_RESET_STATES
        for status in await _column_values(env, "managed_test_cases", "status", seeded.project_id)
    )
    assert in_review >= 1

    # The author is deactivated BETWEEN the export and the import: their authorship cannot travel.
    async with env.sessions() as db:
        await db.execute(update(User).where(User.id == seeded.author_id).values(is_active=False))
        await db.commit()
    try:
        job = await _import(env, env.archive)
    finally:
        async with env.sessions() as db:
            await db.execute(update(User).where(User.id == seeded.author_id).values(is_active=True))
            await db.commit()
    assert job.status == "succeeded", (job.error_code, job.error)
    new_id = job.project_id
    report = job.report
    assert report["project_name"] == f"{seeded.project_name} (imported)"
    assert report["project_slug"] == f"{seeded.project_slug}-imported"
    assert report["signature"] == "valid" and job.signature == "valid"

    async with env.sessions() as db:
        new_counts = await exported_counts(db, new_id)
    assert new_counts == source_counts                                    # every entity, equal counts
    assert report["inserted"] == source_counts == job.counts
    assert env.root.exists() and job.storage_key is None                  # the upload was removed
    # W30: a body-less export has no history block, no documents / objects counts and no retention pause
    assert json.loads(_members(env.archive)["manifest.json"])["schema_version"] == job.options["schema_version"] == 5
    assert report.get("history") is None and set(job.counts) == {spec.table for spec in plan()}
    assert await _scalar(env, (
        "SELECT count(*) FROM project_retention_policies WHERE project_id = :p AND purge_paused_until IS NOT NULL"
    ), p=new_id) == 0

    # Every FK of every imported row points inside the NEW project.
    async with env.sessions() as db:
        for spec in plan():
            table = Base.metadata.tables[spec.table]
            edges = {**spec.fks, **{column: spec.table for column in spec.self_fks}}
            for column, parent_name in edges.items():
                parent = Base.metadata.tables[parent_name]
                outside = (await db.execute(
                    select(func.count()).select_from(table).where(
                        _in_project(table, new_id), table.c[column].is_not(None),
                        table.c[column].not_in(select(parent.c.id).where(_in_project(parent, new_id))),
                    )
                )).scalar_one()
                assert outside == 0, f"{spec.table}.{column} points outside the new project"
        chained = (await db.execute(text(
            "SELECT count(*) FROM releases WHERE project_id = :p AND baseline_release_id IS NOT NULL"), {"p": new_id}
        )).scalar_one()
    assert chained >= 1                                                   # the baseline chain survived the remap
    # TM-7: a link keeps the record it points to, and the copy looks nothing up in the source's tracker.
    assert None not in await _column_values(env, "test_case_requirement_links", "requirement_id", new_id)
    # TM-6: the tree is whole, the cases are in it, and a clone still says what it came from.
    placed = (
        "SELECT c.title || ' in ' || f.path || ' of ' || p.path FROM managed_test_cases c "
        "JOIN test_case_folders f ON f.id = c.folder_id JOIN test_case_folders p ON p.id = f.parent_id "
        "WHERE c.project_id = :p"
    )
    assert await _scalar(env, placed, p=new_id) == "Checkout charges the saved card in Shop/Payments of Shop"
    origin = (
        "SELECT o.title FROM managed_test_cases c JOIN managed_test_cases o ON o.id = c.cloned_from_id "
        "WHERE c.project_id = :p"
    )
    assert await _scalar(env, origin, p=new_id) == "Refund reverses the ledger entry"
    # TM-6: the values travel, scrubbed; a person in one is an assignment and does not.
    cases = await _column_values(env, "managed_test_cases", "custom_fields", new_id)
    [values] = [value for value in cases if value is not None]
    assert set(values) == {"browser", "notes"} and values["browser"] == "Chrome" and "ghp_" not in values["notes"]
    assert await _column_values(env, "test_case_templates", "custom_fields", new_id) == [{"browser": "Safari"}]
    assert sorted(await _column_values(env, "test_case_field_definitions", "key", new_id)) == ["browser", "expert", "notes"]
    # TM-6: shared steps travel with their versions, and what names them names the copy's. Files stay behind.
    blocks = "SELECT id FROM shared_step_blocks WHERE project_id = :p AND archived_at IS NULL"
    login = str(await _scalar(env, blocks, p=new_id))
    assert login != str(await _scalar(env, blocks, p=seeded.project_id))
    versions = "SELECT array_agg(version ORDER BY version) FROM shared_step_versions WHERE block_id = :b"
    assert await _scalar(env, versions, b=uuid.UUID(login)) == [1, 2]
    [steps] = [value for value in await _column_values(env, "managed_test_cases", "steps", new_id)
               if value and len(value) == 3]
    assert [(step["action"], step.get("shared_block_id"), step.get("shared_block_version")) for step in steps] == [
        ("Sign in", login, 2), ("Refund", None, None), ("Sign out", None, None),
    ]
    [[step]] = await _column_values(env, "test_case_templates", "steps", new_id)
    assert (step["shared_block_id"], step["shared_block_version"]) == (login, 2)
    assert set(map(str, await _column_values(env, "managed_test_cases", "file_ids", new_id))) == {"None"}
    assert await _scalar(env, "SELECT count(*) FROM test_case_files WHERE project_id = :p", p=new_id) == 0
    trackers = "SELECT requirement_tracker FROM projects WHERE id = :p"
    assert (await _scalar(env, trackers, p=seeded.project_id), await _scalar(env, trackers, p=new_id)) == ("jira", None)

    # Authorship by username (the deactivated author → NULL, or the importer where NOT NULL); assignments NULL.
    author_misses = 0
    for (table_name, column), before in source_users.items():
        after = Counter(await _column_values(env, table_name, column, new_id))
        expected = Counter({k: v for k, v in before.items() if k not in (None, seeded.author_id)})
        nullable = Base.metadata.tables[table_name].c[column].nullable
        misses = before.get(seeded.author_id, 0)
        author_misses += misses
        if not nullable and misses:
            expected[env.admin.id] += misses
        assert Counter({k: v for k, v in after.items() if k is not None}) == expected, (table_name, column)
    cleared = {(c["entity"], c["column"], c["reason"]): c["count"] for c in report["cleared"]}
    assert author_misses >= 1
    assert sum(n for (_e, _c, reason), n in cleared.items() if reason == "user_not_found") == author_misses
    for (table_name, column), was_set in source_cleared.items():
        assert cleared.get((table_name, column, "assignment"), 0) == was_set
        if (table_name, column) == ("projects", "default_qa_lead_user_id"):
            continue                       # cleared from the archive, then set by provisioning (below)
        assert set(await _column_values(env, table_name, column, new_id)) <= {None}, (table_name, column)
    # The copy's default QA lead is its OWN synthetic account (create_project's provisioning), never the source's.
    async with env.sessions() as db:
        lead = (await db.execute(text(
            "SELECT u.username FROM projects p JOIN users u ON u.id = p.default_qa_lead_user_id WHERE p.id = :p"),
            {"p": new_id})).scalar_one()
    assert lead == f"qalead-{report['project_slug']}"

    await _assert_inert(env, new_id, report)
    await _assert_isolated(env, new_id, in_review, report)
    await _assert_versions_and_baselines(env, new_id, report)


async def _assert_versions_and_baselines(env, new_id: uuid.UUID, report: dict[str, Any]) -> None:
    """The saved versions of the plan and the strategy and the baselines arrive whole, name the copy's cases, and
    read as they did in the source: a digest that matched matches, one that did not still does not."""
    from app.models.postgres import ManagedTestCase, TestBaseline, TestBaselineItem, TestPlan, TestPlanVersion
    from app.models.postgres import TestStrategy, TestStrategyVersion
    from app.services import test_baseline_service, test_plan_history_service, test_strategy_history_service
    from app.services.test_baseline_vocab import content_digest

    seeded = env.seeded
    source_cases = {seeded.ids[name] for name in ("case_author_assignee", "case_review_requested", "case_other", "case_gone")}
    async with env.sessions() as db:
        every_case = set((await db.execute(select(ManagedTestCase.id))).scalars())
        charge = (await db.execute(select(ManagedTestCase.id).where(
            ManagedTestCase.project_id == new_id, ManagedTestCase.title == "Checkout charges the saved card",
        ))).scalar_one()
        plan = (await db.execute(select(TestPlan).where(TestPlan.project_id == new_id))).scalar_one()
        versions = list((await db.execute(
            select(TestPlanVersion).where(TestPlanVersion.plan_id == plan.id).order_by(TestPlanVersion.version)
        )).scalars())
        assert [(v.version, v.change_type, v.item_count) for v in versions] == [(1, "baseline", 2), (2, "items_removed", 1)]
        assert plan.version == 2 and {v.assigned_to_id for v in versions} == {None}
        assert "ghp_" not in versions[1].objective and versions[1].changed_fields == ["objective"]
        # The case that was deleted in the source is one id of the copy's own, in no project, wherever it is named.
        [gone] = [item["test_case_id"] for item in versions[0].items if item["test_case_id"] != str(charge)]
        assert uuid.UUID(gone) not in every_case | source_cases
        assert [item["test_case_id"] for item in versions[0].items] == [str(charge), gone]
        assert [item["test_case_id"] for item in versions[1].items] == [str(charge)]
        assert versions[1].item_changes["removed"] == {"count": 1, "items": [{"test_case_id": gone, "pinned_case_version": 1}]}
        stored = json.dumps([[v.items, v.item_changes] for v in versions])
        assert not any(str(case_id) in stored for case_id in source_cases)
        # The copy's plan is what its newest version says: a change that changes nothing writes no version.
        assert await test_plan_history_service.record_plan_version(db, plan, env.admin, "updated") is None

        strategy = (await db.execute(select(TestStrategy).where(TestStrategy.project_id == new_id))).scalar_one()
        saved = list((await db.execute(
            select(TestStrategyVersion).where(TestStrategyVersion.strategy_id == strategy.id)
            .order_by(TestStrategyVersion.version)
        )).scalars())
        assert [(v.version, v.change_type) for v in saved] == [(1, "created"), (2, "updated"), (3, "approved")]
        assert (strategy.version, strategy.approved_version, strategy.approved_by_id) == (3, 3, seeded.admin_id)
        assert saved[2].changed_by_id == seeded.admin_id and "ghp_" not in saved[1].scope
        assert await test_strategy_history_service.record_strategy_version(db, strategy, env.admin, "updated") is None
        plan_id = plan.id
        await db.rollback()                      # nothing was written; the rows read above are not used again

        baselines = {b.name: b for b in (await db.execute(
            select(TestBaseline).where(TestBaseline.project_id == new_id))).scalars()}
        before = {b.name: b for b in (await db.execute(
            select(TestBaseline).where(TestBaseline.project_id == seeded.project_id))).scalars()}
        assert set(baselines) == set(before) == {"2026.11 scope", "2026.12 scope", "Changed behind the product"}
        first, second, changed = (baselines[name] for name in ("2026.11 scope", "2026.12 scope", "Changed behind the product"))
        assert second.supersedes_id == first.id and (second.source_plan_id, second.source_plan_version) == (plan_id, 2)
        assert first.release_name == "2026.11" and "ghp_" not in first.description
        assert await _scalar(env, "SELECT name FROM releases WHERE id = :r AND project_id = :p", r=first.release_id, p=new_id) == "2026.11"
        pairs = {}
        for name, baseline in baselines.items():
            rows = (await db.execute(select(TestBaselineItem.test_case_id, TestBaselineItem.case_version).where(
                TestBaselineItem.baseline_id == baseline.id))).all()
            pairs[name] = [(row[0], row[1]) for row in rows]
            assert len(rows) == baseline.item_count == before[name].item_count
            assert baseline.source_content_digest == before[name].content_digest and before[name].source_content_digest is None
        # The deleted case is the same one as in the plan's versions, and is still missing here.
        assert {case_id for case_id, _version in pairs["2026.11 scope"]} - every_case == {uuid.UUID(gone)}
        for name in ("2026.11 scope", "2026.12 scope"):
            assert baselines[name].content_digest == content_digest(pairs[name]) != before[name].content_digest
            assert (await test_baseline_service.baseline_detail(db, baselines[name]))["digest_matches"] is True
        assert changed.content_digest == before[changed.name].content_digest != content_digest(pairs[changed.name])
        assert (await test_baseline_service.baseline_detail(db, changed))["digest_matches"] is False
        detail = await test_baseline_service.baseline_detail(db, first)
        assert detail["source_content_digest"] == before[first.name].content_digest
        links = (await db.execute(select(TestBaselineItem.requirement_links).where(
            TestBaselineItem.baseline_id == second.id))).scalar_one()
        assert [link["requirement_key"] for link in links] == ["PAY-101"]
    assert report["switched_off"]["test_baselines.digest_differs"] == 1
    # A signature stays where it was made, and the report says how many there were.
    assert json.loads(_members(env.archive)["manifest.json"])["left_out"] == {"test_signatures": 1}
    assert {"entity": "test_signatures", "column": None, "reason": "signature", "count": 1} in report["skipped"]
    assert await _scalar(env, "SELECT count(*) FROM test_signatures WHERE project_id = :p", p=new_id) == 0
    # The environments are setup and arrive with every archive; the runs only when the exporter chose them.
    names = "SELECT array_agg(name ORDER BY name) FROM test_environments WHERE project_id = :p"
    assert await _scalar(env, names, p=new_id) == ["Chrome 131", "Staging"]
    assert await _scalar(env, "SELECT count(*) FROM test_plan_runs WHERE project_id = :p", p=new_id) == 0
    assert not set(report["inserted"]) & {"test_plan_runs", "test_plan_run_items", "test_plan_run_results"}


async def _assert_inert(env, new_id: uuid.UUID, report: dict[str, Any]) -> None:
    """Every sender arrives switched off; cadences paused 90 days with the reason."""
    from app.services import project_export_vocab as vocab
    from app.services.project_export_entities import spec_for

    async with env.sessions() as db:
        async def rows(sql: str) -> list[Any]:
            return list((await db.execute(text(sql), {"p": new_id})).all())

        hooks = await rows("SELECT enabled, has_secret, disabled_reason, disabled_at FROM webhook_subscriptions WHERE project_id = :p")
        assert hooks and all(
            (h.enabled, h.has_secret, h.disabled_reason) == (False, False, spec_for("webhook_subscriptions").inert["disabled_reason"])
            and h.disabled_at is not None for h in hooks
        )
        channels = await rows("SELECT channel_type, target, is_active FROM team_notification_channels WHERE project_id = :p")
        assert channels and not any(c.is_active for c in channels)
        assert {c.target for c in channels if c.channel_type in ("slack", "teams")} == {vocab.REDACTED}
        assert any(c.channel_type == "email" and c.target != vocab.REDACTED for c in channels)
        for policy in await rows("SELECT transitions_enabled, per_run_events_enabled FROM notification_transition_policies WHERE project_id = :p"):
            assert (policy.transitions_enabled, policy.per_run_events_enabled) == (False, False)
        assert {r.auto_create_defect for r in await rows(
            "SELECT auto_create_defect FROM quarantine_lifecycle_policies WHERE project_id = :p")} == {False}
        assert {(r.enabled, r.has_pat) for r in await rows(
            "SELECT enabled, has_pat FROM github_integrations WHERE project_id = :p")} == {(False, False)}
        assert {(r.enabled, r.has_pat, r.commit_status_enabled) for r in await rows(
            "SELECT enabled, has_pat, commit_status_enabled FROM gitlab_integrations WHERE project_id = :p")} == {(False, False, False)}
        cadences = await rows("SELECT paused_at, paused_until, paused_reason, paused_by_id FROM run_cadences WHERE project_id = :p")
        assert cadences and all(
            c.paused_reason == vocab.IMPORTED_PAUSE_REASON and c.paused_by_id == env.admin.id
            and c.paused_until - c.paused_at == timedelta(days=vocab.IMPORTED_PAUSE_DAYS) for c in cadences
        )
        assert (await db.execute(text(
            "SELECT count(*) FROM releases WHERE project_id = :p AND is_active"), {"p": new_id})).scalar_one() == 1
    for entity in ("webhook_subscriptions", "team_notification_channels", "run_cadences", "github_integrations",
                   "gitlab_integrations", "notification_transition_policies", "quarantine_lifecycle_policies"):
        assert report["switched_off"].get(entity, 0) >= 1, entity


async def _assert_isolated(env, new_id: uuid.UUID, in_review: int, report: dict[str, Any]) -> None:
    """No run history / defect / hold / knowledge source / digest travelled; no access was granted."""
    from app.services import project_export_vocab as vocab

    async with env.sessions() as db:
        async def count(sql: str) -> int:
            return int((await db.execute(text(sql), {"p": new_id})).scalar_one())

        for table in ("test_runs", "defects", "retention_holds", "knowledge_sources", "digest_subscriptions", "api_keys"):
            assert await count(f"SELECT count(*) FROM {table} WHERE project_id = :p") == 0, table   # noqa: S608
        assert await count(
            "SELECT count(*) FROM managed_test_cases WHERE project_id = :p AND status IN ('review_requested', 'under_review')"
        ) == 0
        events = {row[0] for row in (await db.execute(text(
            "SELECT event_type FROM project_activity_events WHERE project_id = :p"), {"p": new_id})).all()}
        members = {row[0] for row in (await db.execute(text(
            "SELECT user_id FROM project_members WHERE project_id = :p"), {"p": new_id})).all()}
    assert report["switched_off"].get("managed_test_cases.review_reset") == in_review
    assert {"project.created", "project.imported"} <= events
    assert env.admin.id in members
    async with env.sessions() as db:
        seeded_people = set((await db.execute(
            select(env.User.id).where(env.User.username.in_(list(env.seeded.usernames.values())))
        )).scalars())
    seeded_people |= {env.seeded.admin_id, env.seeded.author_id, env.seeded.assignee_id}
    assert not members & seeded_people                                    # an archive never grants access
    assert not set(vocab.REVIEW_RESET_STATES) & set(await _column_values(env, "managed_test_cases", "status", new_id))


# ── 1b. the runs of the test plans (Include test plan runs) ─────────────────


async def _export(env, **options: Any) -> bytes:
    """An export of the seeded project with ``options``, through the real runner."""
    from app.models.postgres import Project, ProjectDataJob
    from app.models.schemas import ProjectDataOptions
    from app.services import project_data_job_service as jobs
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    async with env.sessions() as db:
        source = await db.get(Project, env.seeded.project_id)
        job = await jobs.create_export_job(db, project=source, actor=env.admin, options=ProjectDataOptions(**options))
        await db.commit()
    await env.runner.run_export_job(job.id, storage=env.storage, session_factory=env.sessions)
    async with env.sessions() as db:
        done = await db.get(ProjectDataJob, job.id)
    assert done.status == "succeeded", (done.error_code, done.error)
    assert done.options == {flag: True for flag in options}
    return await env.storage.get_object_content(done.storage_key, bucket=COMPLIANCE_BUCKET)


async def _rows(env, sql: str, project_id: uuid.UUID) -> list[tuple[Any, ...]]:
    async with env.sessions() as db:
        return [tuple(row) for row in (await db.execute(text(sql), {"p": project_id})).all()]


_RUNS = (
    "SELECT r.number, r.name, r.state, r.source, r.plan_version, r.release_name, r.build, r.environment_name, "
    "r.created_at, r.closed_at, c.username, k.username, e.name, l.name, e.project_id, l.project_id, t.project_id "
    "FROM test_plan_runs r JOIN test_plans t ON t.id = r.plan_id "
    "LEFT JOIN test_environments e ON e.id = r.environment_id LEFT JOIN releases l ON l.id = r.release_id "
    "LEFT JOIN users c ON c.id = r.created_by_id LEFT JOIN users k ON k.id = r.closed_by_id "
    "WHERE r.project_id = :p ORDER BY r.number"
)
_RUN_ITEMS = (
    "SELECT r.number, i.order_index, i.case_title, i.suite_name, i.case_version, i.status, i.result_count, "
    "i.executed_at, u.username, c.title, pi.plan_id = r.plan_id "
    "FROM test_plan_run_items i JOIN test_plan_runs r ON r.id = i.run_id "
    "LEFT JOIN users u ON u.id = i.executed_by_id LEFT JOIN managed_test_cases c ON c.id = i.test_case_id "
    "LEFT JOIN test_plan_items pi ON pi.id = i.plan_item_id "
    "WHERE r.project_id = :p ORDER BY r.number, i.order_index"
)
_RUN_RESULTS = (
    "SELECT r.number, i.order_index, x.number, x.status, x.duration_minutes, x.case_version, x.recorded_at, "
    "x.source, u.username FROM test_plan_run_results x JOIN test_plan_run_items i ON i.id = x.run_item_id "
    "JOIN test_plan_runs r ON r.id = i.run_id LEFT JOIN users u ON u.id = x.recorded_by_id "
    "WHERE r.project_id = :p ORDER BY r.number, i.order_index, x.number"
)
_RUN_STEPS = (
    "SELECT r.number, i.order_index, x.number, s.step_number, s.status FROM test_plan_run_step_results s "
    "JOIN test_plan_run_results x ON x.id = s.result_id JOIN test_plan_run_items i ON i.id = x.run_item_id "
    "JOIN test_plan_runs r ON r.id = i.run_id WHERE r.project_id = :p "
    "ORDER BY r.number, i.order_index, x.number, s.step_number"
)
_PLAN_ITEMS = (
    "SELECT i.execution_status, i.executed_at, i.actual_duration_minutes, i.executed_case_version, u.username, "
    "t.total_cases, t.executed_cases, t.passed_cases, t.failed_cases, t.blocked_cases "
    "FROM test_plan_items i JOIN test_plans t ON t.id = i.plan_id LEFT JOIN users u ON u.id = i.executed_by_id "
    "WHERE t.project_id = :p ORDER BY i.order_index"
)


async def test_an_archive_with_the_plan_runs_copies_every_run_result_and_step(env):
    from app.models.postgres import Base
    from app.services.project_export_entities import PLAN_RUN_TABLES
    from tests.integration.project_transfer_seed import PLAN_RUN_BUILD, exported_counts

    seeded = env.seeded
    archive = await _export(env, include_plan_runs=True)
    manifest = json.loads(_members(archive)["manifest.json"])
    assert {table: manifest["entities"][table]["rows"] for table in PLAN_RUN_TABLES} == seeded.plan_run_counts
    assert manifest["left_out"] == {
        "test_signatures": 1, "test_plan_run_evidence": 1, "test_plan_run_result_defects": 1,
    }
    assert "history" not in manifest and manifest["schema_version"] == 5

    job = await _import(env, archive, name=f"Runs copy {env.tag}")
    assert job.status == "succeeded", (job.error_code, job.error)
    new_id, report = job.project_id, job.report
    async with env.sessions() as db:
        source_counts = await exported_counts(db, seeded.project_id, include_plan_runs=True)
        new_counts = await exported_counts(db, new_id, include_plan_runs=True)
    assert new_counts == source_counts == report["inserted"] == job.counts
    assert {table: new_counts[table] for table in PLAN_RUN_TABLES} == seeded.plan_run_counts

    # No row of the copy has an id of the source's.
    for table_name in PLAN_RUN_TABLES:
        mine = set(await _column_values(env, table_name, "id", new_id))
        assert mine and not mine & set(await _column_values(env, table_name, "id", seeded.project_id)), table_name

    # The runs read as they did: number, name, state, dates, what they ran on, who started and closed them.
    before, after = await _rows(env, _RUNS, seeded.project_id), await _rows(env, _RUNS, new_id)
    assert [row[:14] for row in after] == [row[:14] for row in before]
    assert [(row[0], row[2], row[6], row[12], row[13]) for row in after] == [
        (1, "closed", PLAN_RUN_BUILD, "Staging", "2026.11"), (2, "closed", PLAN_RUN_BUILD, "Chrome 131", "2026.11"),
        (3, "open", None, None, None),
    ]
    assert [(row[10], row[11]) for row in after[:2]] == [(seeded.usernames["author"], seeded.usernames["admin"])] * 2
    # Their plan, release and environment are the copy's own.
    assert {owner for row in after for owner in row[14:] if owner is not None} == {new_id}
    # Runs that were started together are still one set, under an id of the copy's own.
    sets = await _column_values(env, "test_plan_runs", "matrix_id", new_id)
    together = [value for value in sets if value is not None]
    assert len(sets) == 3 and len(together) == 2 and len(set(together)) == 1
    assert together[0] != seeded.ids["run_set"]

    # Each case of each run: the copy's case and plan item, the same outcome, nobody assigned.
    before, after = await _rows(env, _RUN_ITEMS, seeded.project_id), await _rows(env, _RUN_ITEMS, new_id)
    assert after == before
    assert [(row[0], row[1], row[5], row[6], row[9], row[10]) for row in after] == [
        (1, 0, "passed", 2, "Checkout charges the saved card", True), (1, 1, "skipped", 1, None, None),
        (2, 0, "not_run", 0, "Checkout charges the saved card", True),
        (3, 0, "not_run", 0, "Checkout charges the saved card", True),
    ]
    cases = set(await _column_values(env, "test_plan_run_items", "test_case_id", new_id))
    charge = await _scalar(env, (
        "SELECT id FROM managed_test_cases WHERE project_id = :p AND title = 'Checkout charges the saved card'"
    ), p=new_id)
    [gone] = cases - {charge}
    # The case that was deleted since is the one the plan's first saved version names, and no case anywhere.
    listed = await _scalar(env, (
        "SELECT v.items FROM test_plan_versions v JOIN test_plans t ON t.id = v.plan_id "
        "WHERE t.project_id = :p AND v.version = 1"
    ), p=new_id)
    assert str(gone) in {item["test_case_id"] for item in listed} and gone != seeded.ids["case_gone"]
    assert await _scalar(env, "SELECT count(*) FROM managed_test_cases WHERE id = :g", g=gone) == 0
    for column in ("assigned_to_id", "assigned_by_id", "assigned_at"):
        assert set(await _column_values(env, "test_plan_run_items", column, new_id)) == {None}, column
    cleared = {(c["entity"], c["column"], c["reason"]): c["count"] for c in report["cleared"]}
    assert cleared[("test_plan_run_items", "assigned_to_id", "assignment")] == 1

    # Every result and step, in order; the notes without the secrets typed into them.
    assert await _rows(env, _RUN_RESULTS, new_id) == await _rows(env, _RUN_RESULTS, seeded.project_id)
    assert [row[:4] for row in await _rows(env, _RUN_RESULTS, new_id)] == [
        (1, 0, 1, "failed"), (1, 0, 2, "passed"), (1, 1, 1, "skipped"),
    ]
    assert await _rows(env, _RUN_STEPS, new_id) == await _rows(env, _RUN_STEPS, seeded.project_id) == [
        (1, 0, 1, 1, "passed"), (1, 0, 1, 2, "failed"), (1, 0, 2, 1, "passed"), (1, 0, 2, 2, "passed"),
    ]
    notes = [note for note in await _column_values(env, "test_plan_run_results", "notes", new_id) if note]
    assert len(notes) == 1 and notes[0].startswith("Declined at the gateway.") and "ghp_" not in notes[0]
    [step_note] = [note for note in await _column_values(env, "test_plan_run_step_results", "note", new_id) if note]
    assert step_note.startswith("The sandbox answered 402") and "eyJ" not in step_note
    assert set(await _column_values(env, "test_plan_run_results", "audit_log_id", new_id)) == {None}
    for value in seeded.sentinels.values().values():
        assert value.encode() not in archive

    # The file and the defect of the failed result stay behind, and the report says so.
    results = await _column_values(env, "test_plan_run_results", "id", new_id)
    async with env.sessions() as db:
        for table_name in ("test_plan_run_evidence", "test_plan_run_result_defects"):
            table = Base.metadata.tables[table_name]
            hanging = select(func.count()).select_from(table).where(table.c.result_id.in_(results))
            assert (await db.execute(hanging)).scalar_one() == 0, table_name
    assert {"entity": "test_plan_run_evidence", "column": None, "reason": "evidence_file", "count": 1} in report["skipped"]
    assert {"entity": "test_plan_run_result_defects", "column": None, "reason": "defect_link", "count": 1} in report["skipped"]
    assert str(seeded.excluded["test_plan_run_evidence"][0]).encode() not in archive

    # The plan shows what it showed in the source, counters included; nothing points into a run history.
    assert await _rows(env, _PLAN_ITEMS, new_id) == await _rows(env, _PLAN_ITEMS, seeded.project_id)
    assert (await _rows(env, _PLAN_ITEMS, new_id))[0][:1] == ("passed",)
    assert set(await _column_values(env, "test_plan_items", "test_case_result_id", new_id)) == {None}
    [plan_note] = [n for n in await _column_values(env, "test_plan_items", "execution_notes", new_id) if n]
    assert plan_note.startswith("Passed after re-auth") and "eyJ" not in plan_note


def _a_result_of_no_run(archive: bytes) -> bytes:
    """The archive with one more result, of a case of a run the archive does not hold."""
    name = "entities/test_plan_run_results/part-0001.jsonl"
    part = _members(archive)[name]
    stray = {**json.loads(part.decode("utf-8").splitlines()[0]), "id": str(uuid.uuid4()),
             "run_item_id": str(uuid.uuid4())}
    body = part + json.dumps(stray, sort_keys=True).encode("utf-8") + b"\n"

    def count(manifest: dict[str, Any]) -> None:
        manifest["entities"]["test_plan_run_results"]["rows"] += 1

    return _rewrap(archive, replace={name: body}, manifest=count, relist=True, unsign=True)


async def test_a_result_of_a_run_the_archive_does_not_hold_fails_the_import_and_leaves_nothing(env):
    """Run items, results and steps get ids computed from the archive's, so nothing remembers which of them
    arrived: a result that names a missing case of a run is refused by its foreign key, and the import is undone."""
    from app.services import project_export_vocab as vocab

    archive = _a_result_of_no_run(await _export(env, include_plan_runs=True))
    name = f"Runs broken {env.tag}"
    before = {table: await _scalar(env, f"SELECT count(*) FROM {table}")      # noqa: S608 - fixed names
              for table in ("projects", "test_plan_runs", "test_plan_run_items", "test_plan_run_results",
                            "test_plan_run_step_results", "test_environments")}

    job = await _import(env, archive, name=name)

    assert (job.status, job.error_code) == ("failed", "import_failed")
    assert job.error == vocab.ERROR_SENTENCES["import_failed"].format(error_type="IntegrityError")
    assert job.project_id is None and job.storage_key is None
    assert await _scalar(env, "SELECT count(*) FROM projects WHERE lower(name) = lower(:n)", n=name) == 0
    after = {table: await _scalar(env, f"SELECT count(*) FROM {table}") for table in before}   # noqa: S608
    assert after == before


# ── 1c. the attached files (Include attached files) ─────────────────────────

_CASE_FILES = (
    "SELECT f.id, f.file_name, f.media_type, f.size_bytes, f.sha256, f.storage_key, f.scan_status, u.username "
    "FROM test_case_files f LEFT JOIN users u ON u.id = f.uploaded_by_id WHERE f.project_id = :p ORDER BY f.file_name"
)
_RESULT_FILES = (
    "SELECT f.id, f.file_name, f.media_type, f.size_bytes, f.sha256, f.storage_key, f.scan_status, u.username, "
    "x.status, x.number FROM test_plan_run_evidence f JOIN test_plan_run_results x ON x.id = f.result_id "
    "LEFT JOIN users u ON u.id = f.uploaded_by_id WHERE f.project_id = :p ORDER BY f.file_name"
)


async def _stored_under(env, prefix: str) -> dict[str, bytes]:
    """Every object under ``prefix`` in the default bucket, with its bytes."""
    listed = await env.storage.list_objects(prefix)
    return {item["Key"]: await env.storage.get_object_content(item["Key"]) for item in listed}


async def _files_archive(env) -> bytes:
    """An export of the seed with the plan runs and the attached files (their bytes are written first)."""
    from tests.integration.project_transfer_seed import store_attached_files

    await store_attached_files(env.storage, env.seeded)
    return await _export(env, include_plan_runs=True, include_files=True)


def _sha(content: bytes) -> str:
    import hashlib

    return hashlib.sha256(content).hexdigest()


async def test_an_archive_with_the_files_copies_each_file_and_its_bytes_under_the_new_project(env, monkeypatch):
    from app.services import malware_scan
    from app.services.project_export_files import member_name

    seeded, files = env.seeded, env.seeded.files
    card, lost, program, orphan, evidence = (files[k] for k in ("card", "lost", "program", "orphan", "evidence"))
    archive = await _files_archive(env)
    source_objects = {**await _stored_under(env, f"test-case-files/{seeded.project_id}/"),
                      **await _stored_under(env, f"test-evidence/{seeded.project_id}/")}
    assert source_objects == {f.storage_key: f.content for f in (card, program, orphan, evidence)}

    # The archive: each file that could be read, as it is, once; where the source keeps it is not in it.
    members = _members(archive)
    manifest = json.loads(members["manifest.json"])
    travelling = (card, program, evidence)
    assert manifest["attached_files"] == {
        "count": 3, "bytes": sum(len(f.content) for f in travelling),
        "skipped": [{"entity": "test_case_files", "reason": "file_unreadable", "count": 1}],
    }
    assert {name: body for name, body in members.items() if name.startswith("files/")} == {
        member_name(f.table, f.id): f.content for f in travelling}
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        assert {zf.getinfo(member_name(f.table, f.id)).compress_type for f in travelling} == {zipfile.ZIP_STORED}
    assert manifest["entities"]["test_case_files"]["rows"] == 2
    assert manifest["entities"]["test_plan_run_evidence"]["rows"] == 1
    assert manifest["left_out"] == {"test_signatures": 1, "test_plan_run_result_defects": 1}
    assert manifest["schema_version"] == 5 and "history" not in manifest
    for held in files.values():
        assert held.storage_key.encode() not in archive
    assert str(orphan.id).encode() not in archive and b"scan_status" not in archive

    scanned: list[bytes] = []

    async def scan(content: bytes) -> str:
        scanned.append(content)
        return "clean"

    monkeypatch.setattr(malware_scan, "scan", scan)
    job = await _import(env, archive, name=f"Files copy {env.tag}")
    assert job.status == "succeeded", (job.error_code, job.error)
    new_id, report = job.project_id, job.report
    assert await _scalar(env, "SELECT cleanup FROM project_data_jobs WHERE id = :j", j=job.id) is None

    # The picture of the case: a row and an object of the copy's own, checked here, by the person who added it.
    [(card_id, name, media, size, digest, key, scan_status, uploader)] = await _rows(env, _CASE_FILES, new_id)
    assert (name, media, size, digest) == ("card.png", "image/png", len(card.content), _sha(card.content))
    assert card_id != card.id and key == f"test-case-files/{new_id}/{card_id}"
    assert (scan_status, uploader) == ("clean", seeded.usernames["author"])
    # The picture of the failed result, on the copy of that result.
    [(proof_id, name, media, size, digest, proof_key, scan_status, uploader, status, _number)] = await _rows(
        env, _RESULT_FILES, new_id)
    assert (name, media, size, digest) == ("declined.png", "image/png", 2048, _sha(evidence.content))
    assert proof_id != evidence.id and proof_key == f"test-evidence/{new_id}/{proof_id}"
    assert (scan_status, uploader, status) == ("clean", seeded.usernames["assignee"], "failed")
    assert await _rows(env, _RESULT_FILES, seeded.project_id) != []          # the source still has its own
    # The bytes: exactly these two objects, and the source's untouched.
    assert await _stored_under(env, f"test-case-files/{new_id}/") == {key: card.content}
    assert await _stored_under(env, f"test-evidence/{new_id}/") == {proof_key: evidence.content}
    assert {**await _stored_under(env, f"test-case-files/{seeded.project_id}/"),
            **await _stored_under(env, f"test-evidence/{seeded.project_id}/")} == source_objects
    # Every file that arrived was scanned here before it was kept; the refused program was not kept at all.
    assert sorted(scanned) == sorted([card.content, evidence.content])

    # The case names the copy of its picture, and nothing that did not come.
    named = [value for value in await _column_values(env, "managed_test_cases", "file_ids", new_id) if value]
    assert named == [[str(card_id)]]
    source_versions = await _column_values(env, "test_case_versions", "file_ids", seeded.project_id)
    new_versions = [value for value in await _column_values(env, "test_case_versions", "file_ids", new_id) if value]
    assert all(value == [str(card_id)] for value in new_versions)
    assert len(new_versions) == sum(1 for value in source_versions if value and str(card.id) in value)

    # The report: what arrived, what did not and why.
    assert (report["inserted"]["test_case_files"], report["inserted"]["test_plan_run_evidence"]) == (1, 1)
    skipped = Counter({(item["entity"], item["reason"]): item["count"] for item in report["skipped"]})
    assert skipped[("test_case_files", "file_unreadable")] == 1          # the export could not read it
    assert skipped[("test_case_files", "file_not_allowed")] == 1         # a program named as a picture
    assert skipped[("test_plan_run_evidence", "evidence_file")] == 0     # the picture of the result did arrive
    assert skipped[("test_plan_run_result_defects", "defect_link")] == 1
    cleared = {(item["entity"], item["column"], item["reason"]): item["count"] for item in report["cleared"]}
    assert cleared[("managed_test_cases", "file_ids", "file_not_imported")] == 1


async def _run_posted_import(env, archive: bytes, name: str) -> Any:
    response = await _post(env, archive, name=name)
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])
    await env.runner.run_import_job(job_id, storage=env.storage, session_factory=env.sessions)
    return await _job(env, job_id)


async def _assert_no_copy(env, name: str, objects_before: dict[str, bytes], rows_before: dict[str, int], job: Any) -> None:
    assert job.project_id is None and job.storage_key is None
    assert await _scalar(env, "SELECT count(*) FROM projects WHERE lower(name) = lower(:n)", n=name) == 0
    assert {table: await _scalar(env, f"SELECT count(*) FROM {table}") for table in rows_before} == rows_before   # noqa: S608
    assert {**await _stored_under(env, "test-case-files/"), **await _stored_under(env, "test-evidence/")} == objects_before
    assert await _scalar(env, "SELECT cleanup FROM project_data_jobs WHERE id = :j", j=job.id) is None


async def _state_before(env) -> tuple[dict[str, bytes], dict[str, int]]:
    objects = {**await _stored_under(env, "test-case-files/"), **await _stored_under(env, "test-evidence/")}
    rows = {table: await _scalar(env, f"SELECT count(*) FROM {table}")      # noqa: S608 - fixed names
            for table in ("projects", "test_case_files", "test_plan_run_evidence", "managed_test_cases")}
    return objects, rows


async def test_a_file_that_cannot_be_stored_fails_the_import_and_leaves_no_row_and_no_object(env, monkeypatch):
    """The files are stored after every row is in and before the commit. When the store fails on the second
    file, the first is taken back by the ledger and the transaction is undone: no project, no row, no object."""
    from app.services import project_export_vocab as vocab

    archive = await _files_archive(env)
    objects_before, rows_before = await _state_before(env)
    real_put, put = env.storage.put_object_stream, []

    async def failing_put(key: str, fileobj: Any, **kwargs: Any) -> None:
        if key.startswith("test-evidence/"):
            raise ConnectionResetError("the object store went away")
        await real_put(key, fileobj, **kwargs)
        put.append(key)

    name = f"Files broken {env.tag}"
    response = await _post(env, archive, name=name)
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])
    monkeypatch.setattr(env.storage, "put_object_stream", failing_put)
    await env.runner.run_import_job(job_id, storage=env.storage, session_factory=env.sessions)
    job = await _job(env, job_id)

    assert (job.status, job.error_code) == ("failed", "object_unreadable")
    assert job.error == vocab.ERROR_SENTENCES["object_unreadable"].format(error_type="ConnectionResetError")
    assert len(put) == 1 and put[0].startswith("test-case-files/")       # one file HAD been stored
    await _assert_no_copy(env, name, objects_before, rows_before, job)


class _NoDocuments:
    """A MongoDB that must not be opened: an archive without run history has no document to remove."""

    def __getitem__(self, name: str) -> Any:
        raise AssertionError(f"MongoDB was opened for {name}")


async def test_a_crash_while_the_files_are_stored_is_cleaned_up_by_the_hourly_job(env, monkeypatch):
    """The worker is killed after the first file is stored: no handler runs, so the job stays ``running`` with
    its ledger, which names the new project alone. Past the stale limit the hourly job removes what lies under
    that project's two folders and ends the job as interrupted. MongoDB is never opened."""
    from app.services import project_export_vocab as vocab
    from app.services import project_import_history as hist

    archive = await _files_archive(env)
    objects_before, rows_before = await _state_before(env)
    name = f"Files crashed {env.tag}"
    response = await _post(env, archive, name=name)
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])
    real_put, real_cleanup, put = env.storage.put_object_stream, hist.cleanup_outside_postgres, []

    async def killed_on_the_second(key: str, fileobj: Any, **kwargs: Any) -> None:
        if put:
            raise SystemExit("simulated worker crash")
        await real_put(key, fileobj, **kwargs)
        put.append(key)

    async def no_cleanup(*_a: Any, **_k: Any) -> dict[str, int]:
        return {}

    monkeypatch.setattr(env.storage, "put_object_stream", killed_on_the_second)
    monkeypatch.setattr(hist, "cleanup_outside_postgres", no_cleanup)
    with pytest.raises(SystemExit):
        await env.runner.run_import_job(job_id, storage=env.storage, session_factory=env.sessions)
    crashed = await _job(env, job_id)
    ledger = await _scalar(env, "SELECT cleanup FROM project_data_jobs WHERE id = :j", j=job_id)
    assert crashed.status == "running" and ledger["project_id"] and not ledger.get("run_ids")
    assert put == [f"test-case-files/{ledger['project_id']}/{put[0].rsplit('/', 1)[1]}"]
    assert set(await _stored_under(env, f"test-case-files/{ledger['project_id']}/")) == set(put)   # it IS there

    monkeypatch.setattr(env.storage, "put_object_stream", real_put)
    monkeypatch.setattr(hist, "cleanup_outside_postgres", real_cleanup)
    async with env.sessions() as db:
        started = (await db.execute(text("SELECT started_at FROM project_data_jobs WHERE id = :j"), {"j": job_id})).scalar_one()
    soon = started + timedelta(minutes=vocab.JOB_STALE_MINUTES - 1)
    await env.runner.run_sweep(now=soon, storage=env.storage, session_factory=env.sessions, mongo=_NoDocuments())
    assert (await _job(env, job_id)).status == "running"                      # not yet: it may still be at work
    later = started + timedelta(minutes=vocab.JOB_STALE_MINUTES + 5)
    await env.runner.run_sweep(now=later, storage=env.storage, session_factory=env.sessions, mongo=_NoDocuments())
    job = await _job(env, job_id)
    assert (job.status, job.error_code, job.error) == ("failed", "interrupted", vocab.ERROR_SENTENCES["interrupted"])
    await _assert_no_copy(env, name, objects_before, rows_before, job)


async def test_a_scanner_that_does_not_answer_fails_the_import_before_anything_is_written(env, monkeypatch):
    from app.services import malware_scan
    from app.services import project_export_vocab as vocab

    archive = await _files_archive(env)
    objects_before, rows_before = await _state_before(env)

    async def down(content: bytes) -> str:
        raise malware_scan.ScannerUnavailable("TimeoutError")

    monkeypatch.setattr(malware_scan, "scan", down)
    name = f"Files unscanned {env.tag}"
    job = await _run_posted_import(env, archive, name)

    assert (job.status, job.error_code) == ("failed", "scanner_unavailable")
    assert job.error == vocab.ERROR_SENTENCES["scanner_unavailable"]
    await _assert_no_copy(env, name, objects_before, rows_before, job)


def _another_file_under_a_name_of_the_archive(archive: bytes) -> bytes:
    """The archive with the picture of the case replaced by other bytes of the same length, listed and unsigned:
    only its row still says what the file was."""
    name = next(n for n in _members(archive) if n.startswith("files/test_case_files/"))
    body = _members(archive)[name]
    return _rewrap(archive, replace={name: bytes(b ^ 0x5A for b in body)}, relist=True, unsign=True)


async def test_a_file_that_is_not_the_one_its_row_names_is_refused_and_nothing_is_written(env):
    archive = _another_file_under_a_name_of_the_archive(await _files_archive(env))
    objects_before, rows_before = await _state_before(env)
    name = f"Files swapped {env.tag}"
    job = await _run_posted_import(env, archive, name)
    assert (job.status, job.error_code) == ("failed", "tampered"), job.error
    assert "an attached file does not match its row" in job.error
    await _assert_no_copy(env, name, objects_before, rows_before, job)


async def test_an_export_and_an_import_with_files_fit_a_two_connection_worker_pool(env):
    """Reading each file for the export, and committing the ledger before the first file of the import is stored,
    both happen while the job's own transaction is open: the two together must fit the worker's 1 + 1 pool."""
    from app.models.postgres import Project, ProjectDataJob
    from app.models.schemas import ProjectDataOptions
    from app.services import project_data_job_service as jobs
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET
    from tests.integration.project_transfer_seed import store_attached_files

    await store_attached_files(env.storage, env.seeded)
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    small = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with small() as db:
            source = await db.get(Project, env.seeded.project_id)
            export = await jobs.create_export_job(
                db, project=source, actor=env.admin, options=ProjectDataOptions(include_plan_runs=True, include_files=True))
            await db.commit()
        assert await env.runner.run_export_job(export.id, storage=env.storage, session_factory=small) == "succeeded"
        async with small() as db:
            done = await db.get(ProjectDataJob, export.id)
        archive = await env.storage.get_object_content(done.storage_key, bucket=COMPLIANCE_BUCKET)
        response = await _post(env, archive, name=f"Files pool check {env.tag}")
        assert response.status_code == 202, response.text
        job_id = uuid.UUID(response.json()["id"])
        status = await env.runner.run_import_job(job_id, storage=env.storage, session_factory=small)
    finally:
        await engine.dispose()
    job = await _job(env, job_id)
    assert status == "succeeded", (job.error_code, job.error)
    assert await _stored_under(env, f"test-case-files/{job.project_id}/") != {}


# ── 2. idempotency ───────────────────────────────────────────────────────────


async def test_the_same_upload_and_token_make_one_project_and_a_new_token_the_next_name(env):
    from app.services.project_export_entities import exported_columns, plan
    from app.services.project_import_service import name_candidates

    token = uuid.uuid4()
    dispatched_before = len(env.dispatched)
    first = await _post(env, env.archive, token=token)
    again = await _post(env, env.archive, token=token)            # before the worker ran
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["id"] == first.json()["id"] and len(env.dispatched) == dispatched_before + 1
    job_id = first.json()["id"]
    await env.runner.run_import_job(uuid.UUID(job_id), storage=env.storage, session_factory=env.sessions)
    after = await _post(env, env.archive, token=token)            # after it succeeded
    assert after.status_code == 200 and after.json()["id"] == job_id and after.json()["status"] == "succeeded"
    assert len(env.dispatched) == dispatched_before + 1
    job = await _job(env, job_id)
    assert await _scalar(env, "SELECT count(*) FROM project_data_jobs WHERE client_token = :t", t=token) == 1
    assert await _scalar(env, "SELECT count(*) FROM projects WHERE id = :p", p=job.project_id) == 1

    # Every author is active here: authorship maps to the SAME users, by username.
    for spec in plan():
        for column in (c for c in spec.user_refs if c in exported_columns(spec)):   # W37: schema 1's user refs
            before = Counter(await _column_values(env, spec.table, column, env.seeded.project_id))
            assert Counter(await _column_values(env, spec.table, column, job.project_id)) == before, (spec.table, column)

    second = await _import(env, env.archive)                       # a NEW token: a deliberate second copy
    ladder = name_candidates(env.seeded.project_name)
    assert second.status == "succeeded" and second.project_id != job.project_id
    assert ladder.index(second.report["project_name"]) == ladder.index(job.report["project_name"]) + 1


# ── 3. a failure mid-import ──────────────────────────────────────────────────


async def test_a_failure_mid_import_leaves_no_project_no_user_no_orphan_and_no_upload(env, monkeypatch):
    from app.models.postgres import Base
    from app.services import project_export_vocab as vocab
    from app.services import project_import_service as svc
    from app.services.project_export_entities import plan

    real_insert = svc._insert_batch

    async def failing_insert(db, table, rows):
        if table.name == "test_plans":
            raise RuntimeError("injected mid-import failure")
        await real_insert(db, table, rows)

    monkeypatch.setattr(svc, "_insert_batch", failing_insert)
    slugs = svc.slug_candidates(env.seeded.project_slug)
    async with env.sessions() as db:
        taken = set((await db.execute(text("SELECT slug FROM projects WHERE slug = ANY(:s)"), {"s": slugs})).scalars())
    doomed_slug = svc.pick_free(slugs, taken)
    doomed_name = f"W24c doomed {env.tag}"
    projects_before = await _scalar(env, "SELECT count(*) FROM projects")

    job = await _import(env, env.archive, name=doomed_name)

    assert job.status == "failed" and job.error_code == "import_failed"
    assert job.error == vocab.ERROR_SENTENCES["import_failed"].format(error_type="RuntimeError")
    assert job.project_id is None and job.storage_key is None
    assert await _scalar(env, "SELECT count(*) FROM projects") == projects_before
    assert await _scalar(env, "SELECT count(*) FROM projects WHERE lower(name) = lower(:n)", n=doomed_name) == 0
    assert await _scalar(env, "SELECT count(*) FROM projects WHERE slug = :s", s=doomed_slug) == 0
    assert await _scalar(env, "SELECT count(*) FROM users WHERE username = :u", u=f"qalead-{doomed_slug}") == 0
    for spec in plan():
        table = Base.metadata.tables[spec.table]
        if "project_id" in table.c and spec.table != "projects":
            orphans = await _scalar(env, (
                f"SELECT count(*) FROM {spec.table} t WHERE t.project_id IS NOT NULL "   # noqa: S608 - metadata names
                "AND NOT EXISTS (SELECT 1 FROM projects p WHERE p.id = t.project_id)"
            ))
            assert orphans == 0, spec.table
    uploads = [p for p in env.root.rglob("*.zip") if str(job.id) in p.name]
    assert uploads == []                                                   # the upload object was removed


# ── 4. refused before any write ──────────────────────────────────────────────

_PART = "entities/test_suites/part-0001.jsonl"


def _flip_a_byte(archive: bytes) -> bytes:
    part = _members(archive)[_PART]
    return _rewrap(archive, replace={_PART: part[:-2] + bytes([part[-2] ^ 0x01]) + part[-1:]})


def _edit_after_signing(archive: bytes) -> bytes:
    return _rewrap(archive, manifest=lambda m: m["project"].update(name="Someone Else's Service"))


def _wrong_type(archive: bytes) -> bytes:
    lines = _members(archive)[_PART].decode("utf-8").splitlines()
    first = json.loads(lines[0])
    first["name"] = ["SENTINELwrongTypeValue"]
    body = "\n".join([json.dumps(first, sort_keys=True), *lines[1:]]) + "\n"
    return _rewrap(archive, replace={_PART: body.encode("utf-8")}, relist=True, unsign=True)


def _unknown_entity(archive: bytes) -> bytes:
    row = json.dumps({"id": str(uuid.uuid4()), "status": "PASSED"}).encode("utf-8") + b"\n"
    return _rewrap(archive, replace={"entities/test_runs/part-0001.jsonl": row},
                   manifest=lambda m: m["entities"].update(test_runs={"rows": 1, "parts": 1}), relist=True, unsign=True)


def _unknown_column(archive: bytes) -> bytes:
    def add(m: dict[str, Any]) -> None:
        entry = m["entities"]["test_suites"]
        entry["columns"] = [*(entry.get("columns") or ["name"]), "added_later"]
    return _rewrap(archive, manifest=add, unsign=True)


_REFUSED: list[tuple[str, Callable[[bytes], bytes], str, str]] = [
    ("byte-flipped", _flip_a_byte, "tampered", "a member was changed"),
    ("manifest-edited-after-signing", _edit_after_signing, "signature_invalid", "signature is not valid"),
    ("zip-slip", lambda a: _rewrap(a, replace={"../evil": b"x"}), "unsafe_archive", "unsafe path"),
    ("ratio-bomb", lambda a: _rewrap(a, replace={"bomb.bin": b"\x00" * (4 * 1024 * 1024)}),
     "unsafe_archive", "compression ratio"),
    ("schema-6", lambda a: _rewrap(a, manifest=lambda m: m.update(schema_version=6)), "schema_newer",
     "(schema 6); this deployment reads schema 1, 2, 3, 4, 5"),
    ("unknown-entity", _unknown_entity, "unknown_entity", "contains test_runs"),
    ("unknown-column", _unknown_column, "unknown_column", "test_suites.added_later"),
    ("wrong-type", _wrong_type, "invalid_row",
     "test_suites row 1 in entities/test_suites/part-0001.jsonl is not valid (name); nothing was imported."),
    ("retention-archive", lambda a: _rewrap(a, manifest=lambda m: m.update(scope="runs", format=None), unsign=True),
     "not_a_project_export", "not a TestLookup project export"),
]


@pytest.mark.parametrize(("variant", "code", "fragment"), [r[1:] for r in _REFUSED], ids=[r[0] for r in _REFUSED])
async def test_a_refused_archive_writes_nothing(env, variant, code, fragment):
    archive = variant(env.archive)
    projects_before = await _scalar(env, "SELECT count(*) FROM projects")
    response = await _post(env, archive)
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    env.counter.inserts.clear()
    env.counter.armed = True
    try:
        await env.runner.run_import_job(uuid.UUID(job_id), storage=env.storage, session_factory=env.sessions)
    finally:
        env.counter.armed = False
    job = await _job(env, job_id)
    assert (job.status, job.error_code) == ("failed", code)
    assert fragment in job.error and "SENTINEL" not in job.error
    assert env.counter.inserts == [], f"the refused import wrote: {env.counter.inserts}"
    assert await _scalar(env, "SELECT count(*) FROM projects") == projects_before
    assert job.project_id is None and job.storage_key is None


def _small_schema2(archive: bytes) -> bytes:
    """A small schema-2 archive as a W30 exporter writes it: schema_version 2 + a ``history`` block + one
    stored document (≤ 50 MB, ≤ 10 000 members — it reaches a phase-1 importer's manifest check)."""
    from app.services.project_export_documents import encode_document

    run = str(uuid.uuid4())
    doc = (encode_document({"test_run_id": run, "summary": "one failed"}) + "\n").encode("utf-8")

    def bump(m: dict[str, Any]) -> None:
        m["schema_version"] = 2
        m["history"] = {"window_days": 90, "max_runs": 2000, "runs": 0,
                        "documents": {"run_summaries": {"docs": 1, "parts": 1}},
                        "objects": {"count": 0, "bytes": 0, "parts": 0}, "skipped": []}
    return _rewrap(archive, replace={"documents/run_summaries/part-0001.jsonl": doc}, manifest=bump, relist=True,
                   unsign=True)


async def test_a_phase1_importer_meets_a_schema2_archive_and_reads_schema_newer(env, monkeypatch):
    """Contract §0.12 / R-12: a DEPLOYED phase-1 importer (``SUPPORTED_SCHEMA_VERSIONS == (1,)``) meeting a
    small schema-2 archive answers its own ``schema_newer`` sentence naming "2" and "1" — nothing written."""
    from app.services import project_export_vocab as vocab

    monkeypatch.setattr(vocab, "SUPPORTED_SCHEMA_VERSIONS", (1,))
    projects_before = await _scalar(env, "SELECT count(*) FROM projects")
    response = await _post(env, _small_schema2(env.archive))
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    env.counter.inserts.clear()
    env.counter.armed = True
    try:
        await env.runner.run_import_job(uuid.UUID(job_id), storage=env.storage, session_factory=env.sessions)
    finally:
        env.counter.armed = False
    job = await _job(env, job_id)
    assert (job.status, job.error_code) == ("failed", "schema_newer")
    assert job.error == vocab.ERROR_SENTENCES["schema_newer"].format(found=2, supported="1")
    assert "(schema 2)" in job.error and "reads schema 1." in job.error
    assert env.counter.inserts == [] and await _scalar(env, "SELECT count(*) FROM projects") == projects_before


def _small_schema3(archive: bytes) -> bytes:
    """The same small history archive as a W37 exporter writes it: schema_version 3 + the ``history`` block, its
    plan items carrying F-W30-3's schema-3 columns (what a W30 importer would read as ``unknown_column``)."""
    small = _small_schema2(archive)
    part = "entities/test_plan_items/part-0001.jsonl"
    rows = [json.loads(line) for line in _members(small)[part].decode("utf-8").splitlines() if line.strip()]
    assert rows, "the seed has a plan item"
    executed = b"".join(json.dumps({**row, "execution_status": "passed", "executed_case_version": 1},
                                   sort_keys=True).encode("utf-8") + b"\n" for row in rows)

    def bump(m: dict[str, Any]) -> None:
        m["schema_version"] = 3
        m["entities"]["test_plan_items"]["columns"] += ["execution_status", "executed_case_version"]
    return _rewrap(small, replace={part: executed}, manifest=bump, relist=True, unsign=True)


async def test_a_w30_importer_meets_a_schema3_archive_and_reads_schema_newer(env, monkeypatch):
    """W37 D-1, the 2-vs-3 twin of the test above: a DEPLOYED W30 importer (``SUPPORTED_SCHEMA_VERSIONS ==
    (1, 2)``) meeting a schema-3 history archive answers its own ``schema_newer`` sentence naming "3" and "1, 2"
    — never ``unknown_column`` on the schema-3 plan columns — and writes nothing."""
    from app.services import project_export_vocab as vocab

    monkeypatch.setattr(vocab, "SUPPORTED_SCHEMA_VERSIONS", (1, 2))
    projects_before = await _scalar(env, "SELECT count(*) FROM projects")
    response = await _post(env, _small_schema3(env.archive))
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    env.counter.inserts.clear()
    env.counter.armed = True
    try:
        await env.runner.run_import_job(uuid.UUID(job_id), storage=env.storage, session_factory=env.sessions)
    finally:
        env.counter.armed = False
    job = await _job(env, job_id)
    assert (job.status, job.error_code) == ("failed", "schema_newer")
    assert job.error == vocab.ERROR_SENTENCES["schema_newer"].format(found=3, supported="1, 2")
    assert "(schema 3)" in job.error and "reads schema 1, 2." in job.error
    assert env.counter.inserts == [] and await _scalar(env, "SELECT count(*) FROM projects") == projects_before


# ── 5. authorization ─────────────────────────────────────────────────────────


async def test_only_an_admin_imports_and_another_admins_job_is_the_unknown_404(env):
    for user in (env.engineer, env.lead):
        refused = await _post(env, env.archive, user=user)
        assert refused.status_code == 403, refused.text
    mine = await _post(env, env.archive)
    assert mine.status_code == 202
    job_path = f"/api/v1/project-data-jobs/{mine.json()['id']}"
    theirs = await env.call("GET", job_path, user=env.other_admin)
    unknown = await env.call("GET", f"/api/v1/project-data-jobs/{uuid.uuid4()}", user=env.other_admin)
    assert theirs.status_code == unknown.status_code == 404
    assert theirs.json() == unknown.json()
    own = await env.call("GET", job_path)
    assert own.status_code == 200 and own.json()["kind"] == "import"


async def test_the_import_runs_inside_a_two_connection_worker_pool(env):
    """The reference K3s install's Celery worker pool is size 1 + overflow 1 (the export failed export_write there by holding a
    third connection): the import's ONE transaction plus its progress / manifest writes must fit in two."""
    response = await _post(env, env.archive, name=f"W24 pool check {env.tag}")
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    small = async_sessionmaker(engine, expire_on_commit=False)
    try:
        status = await env.runner.run_import_job(job_id, storage=env.storage, session_factory=small)
    finally:
        await engine.dispose()
    job = await _job(env, job_id)
    assert status == "succeeded", (job.error_code, job.error)
    assert job.project_id is not None


# ── 6. W25d HYG-02: a REAL pre-W25d archive (it lists the dropped quality_gates) still imports ──

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURE = FIXTURES / "project_export_w24_schema1.zip"
#: What an archive gained after 0.2.0 (format 5): the saved versions of plans and strategies and the baselines (in
#: the product since 0284 to 0286) and the environments of the test plan runs (0306). 0.2.0 lists none of them.
AFTER_0_2_0 = ("test_plan_versions", "test_strategy_versions", "test_baselines", "test_baseline_items",
               "test_environments")
#: TM-7, TM-6: what the catalog gained after 0.1.1 (format 4, written by 0.2.0) — requirement records (0310),
#: folders (0311), custom fields and templates (0312) and shared steps (0313) — and what came after 0.2.0.
#: An archive from before lists none of them.
AFTER_0_1_1 = ("requirements", "test_case_folders", "test_case_field_definitions", "test_case_templates",
               "shared_step_blocks", "shared_step_versions", *AFTER_0_2_0)


async def test_a_pre_w25d_archive_imports_with_quality_gates_skipped_and_nothing_else_lost(env):
    """The step-0 FIXTURE (written by the W24 exporter on the pre-W25d tree; signed by a key that exists only in
    the database it came from). Every W24 export lists all its tables, so without the RETIRED_ENTITIES tolerance
    it would be refused ``unknown_entity`` for ``quality_gates``."""
    from app.services import project_export_vocab as vocab
    from app.services.project_export_entities import CATALOG_TABLES                      # W30: a schema-1 archive
    from tests.integration.project_transfer_seed import exported_counts

    EXPORTED_TABLES = [table for table in CATALOG_TABLES if table not in AFTER_0_1_1]
    archive = FIXTURE.read_bytes()
    members = _members(archive)
    manifest = json.loads(members["manifest.json"])
    listed = {table: entry["rows"] for table, entry in manifest["entities"].items()}
    assert manifest["schema_version"] == 1 and len(listed) == 30 and listed["quality_gates"] == 1
    assert set(listed) == set(EXPORTED_TABLES) | set(vocab.RETIRED_ENTITIES)
    assert "entities/quality_gates/part-0001.jsonl" in members and "signature.json" in members

    job = await _import(env, archive)

    assert job.status == "succeeded", (job.error_code, job.error)
    report = job.report
    assert report["skipped"] == [{"entity": "quality_gates", "column": None, "reason": "retired_table", "count": 1}]
    expected = {table: listed[table] for table in EXPORTED_TABLES}
    assert all(rows > 0 for rows in expected.values()), expected               # declaration is not emission
    expected.update(dict.fromkeys(AFTER_0_1_1, 0))
    assert report["inserted"] == expected == job.counts                         # nothing else was lost
    async with env.sessions() as db:
        assert await exported_counts(db, job.project_id) == expected
    # Its links keep their keys and point to no record: the project counts from the links, as before the records.
    assert await _column_values(env, "test_case_requirement_links", "requirement_id", job.project_id) == [
        None] * listed["test_case_requirement_links"]
    # Signed by the key of the database step 0 ran in: "unknown_key" everywhere else (CI), "valid" only there.
    async with env.sessions() as db:
        from app.services import compliance_signing

        known = json.loads(members["signature.json"])["key_id"] in await compliance_signing.public_keys(db)
    assert report["signature"] == ("valid" if known else "unknown_key") == job.signature
    assert report["source_project_name"] == manifest["project"]["name"]
    assert await _scalar(env, "SELECT to_regclass('quality_gates') IS NULL")    # the table is gone (0250)


# ── 8. TM-9 M5: an archive written by the released 0.1.1 ──


async def test_an_archive_written_by_0_1_1_imports_whole(env):
    """Written by the exporter of the tag v0.1.1, on a database at its revision (0282)."""
    from app.services.project_export_entities import CATALOG_TABLES
    from tests.integration.project_transfer_seed import exported_counts

    archive = (FIXTURES / "project_export_0_1_1_catalog.zip").read_bytes()
    manifest = json.loads(_members(archive)["manifest.json"])
    listed = {table: entry["rows"] for table, entry in manifest["entities"].items()}
    assert (manifest["source"]["app_version"], manifest["schema_version"]) == ("0.1.1", 1)
    assert set(listed) == set(CATALOG_TABLES) - set(AFTER_0_1_1) and all(listed.values()), listed

    job = await _import(env, archive)

    assert job.status == "succeeded", (job.error_code, job.error)
    assert job.report["skipped"] == []
    expected = {**listed, **dict.fromkeys(AFTER_0_1_1, 0)}
    assert job.report["inserted"] == expected
    async with env.sessions() as db:
        assert await exported_counts(db, job.project_id) == expected
    # It carries no version number and no saved version: each plan and strategy starts at 1, with nothing approved
    # on record, and its history begins with its first change here.
    assert set(await _column_values(env, "test_plans", "version", job.project_id)) == {1}
    assert set(await _column_values(env, "test_strategies", "version", job.project_id)) == {1}
    assert set(await _column_values(env, "test_strategies", "approved_version", job.project_id)) == {None}


# ── 9. An archive written by 0.2.0 (format 4) ──


async def test_an_archive_written_by_0_2_0_imports_whole(env):
    """Written by the exporter of 0.2.0 (``main`` at the release, b799cb1a) on a database at its revision (0320).
    Format 4: the catalog with what test management added, and nothing of what format 5 carries."""
    from app.services.project_export_entities import CATALOG_TABLES
    from tests.integration.project_transfer_seed import exported_counts

    archive = (FIXTURES / "project_export_0_2_0_catalog.zip").read_bytes()
    manifest = json.loads(_members(archive)["manifest.json"])
    listed = {table: entry["rows"] for table, entry in manifest["entities"].items()}
    assert (manifest["source"]["app_version"], manifest["schema_version"]) == ("0.2.0", 4)
    assert set(listed) == set(CATALOG_TABLES) - set(AFTER_0_2_0) and all(listed.values()), listed
    assert not {"left_out", "attached_files", "history"} & set(manifest)

    job = await _import(env, archive)

    assert job.status == "succeeded", (job.error_code, job.error)
    assert job.report["skipped"] == [] and job.options["schema_version"] == 4
    expected = {**listed, **dict.fromkeys(AFTER_0_2_0, 0)}
    assert job.report["inserted"] == expected
    async with env.sessions() as db:
        assert await exported_counts(db, job.project_id) == expected
    # 0.2.0 wrote no version number and no saved version: each plan and strategy starts at 1, as from 0.1.1.
    assert set(await _column_values(env, "test_plans", "version", job.project_id)) == {1}
    assert set(await _column_values(env, "test_strategies", "version", job.project_id)) == {1}
    assert set(await _column_values(env, "test_strategies", "approved_version", job.project_id)) == {None}
    # What 0.2.0 already carried arrives: the plan items keep the case version they were pinned to.
    assert listed["requirements"] and listed["test_case_folders"] and listed["shared_step_versions"]
