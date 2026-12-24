"""Who owns a semantic rebuild, and what a purge removes from the other embedding generations.

``_claim_full_reindex_job`` is the lease every rebuild runs under: two owners at
once would index (and checkpoint) over each other. The unit suite replaced it
with a stub everywhere; here it runs its real SQL on in-memory SQLite.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import Project, SemanticReindexJob
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.models.postgres import TestStep as StepRow
from app.services import chroma_collections as cc
from app.services import semantic_search as svc

T0 = datetime(2026, 12, 1, 9, 0)
MODELS = (Project, RunRow, CaseRow, StepRow, SemanticReindexJob)


def _portable(table: Table) -> Table:
    """The table without its PostgreSQL-only checks and defaults; unique constraints stay."""
    columns = [
        Column(
            c.name, JSON() if isinstance(c.type, JSON) else c.type,
            primary_key=c.primary_key, nullable=c.nullable,
            server_default=func.now() if c.server_default is not None and isinstance(c.type, DateTime) else None,
        )
        for c in table.columns
    ]
    uniques = [
        UniqueConstraint(*[c.name for c in k.columns])
        for k in table.constraints if isinstance(k, UniqueConstraint)
    ]
    return Table(table.name, MetaData(), *columns, *uniques)


@pytest.fixture
async def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    # SAVEPOINTs only nest inside a real transaction when the driver does not
    # manage BEGIN itself (SQLAlchemy's documented pysqlite recipe).
    @event.listens_for(engine.sync_engine, "connect")
    def _no_driver_begin(connection, _record):
        connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    async with engine.begin() as conn:
        for model in MODELS:
            await conn.run_sync(_portable(model.__table__).create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def db(factory):
    async with factory() as session:
        yield session


async def _project(db, *, active=True) -> uuid.UUID:
    pid = uuid.uuid4()
    db.add(Project(id=pid, name="p", slug=pid.hex, is_active=active))
    await db.flush()
    return pid


async def _case(db, project_id, minutes=0) -> uuid.UUID:
    rid, cid = uuid.uuid4(), uuid.uuid4()
    db.add(RunRow(id=rid, project_id=project_id, build_number="1", created_at=T0))
    db.add(CaseRow(id=cid, test_run_id=rid, test_fingerprint="fp", test_name="t", status="FAILED",
                   created_at=T0 + timedelta(minutes=minutes)))
    await db.commit()
    return cid


async def _claim(db, project_id=None, **kw):
    # The project filter is the caller's query; the claim only orders and reads it.
    query = svc._full_index_query(None)
    if project_id is not None:
        query = query.where(RunRow.project_id == project_id)
    return await svc._claim_full_reindex_job(db, query, str(project_id) if project_id else None, **kw)


async def _job(db, scope="global") -> SemanticReindexJob:
    return (await db.execute(
        select(SemanticReindexJob).where(SemanticReindexJob.scope_key == scope)
        .execution_options(populate_existing=True)
    )).scalar_one()


async def _checkpoint(db, state, row_id, count) -> None:
    await svc._checkpoint_full_reindex_page(db, state, SimpleNamespace(id=row_id, created_at=T0), count)


# ── the claim ────────────────────────────────────────────────────────────────


async def test_a_first_claim_snapshots_the_newest_row_of_active_projects(db):
    live, deleted = await _project(db), await _project(db, active=False)
    await _case(db, live, 1)
    newest = await _case(db, live, 5)
    await _case(db, deleted, 60)

    state = await _claim(db)

    assert state["high_water_id"] == newest
    assert (state["status"], state["processed_count"], state["cursor_id"]) == ("running", 0, None)
    assert (await _job(db)).lease_owner == state["lease_owner"]


async def test_nothing_to_index_leaves_no_job_behind(db):
    await _case(db, await _project(db, active=False))
    assert await _claim(db) is None
    assert (await db.execute(select(func.count()).select_from(SemanticReindexJob))).scalar() == 0


async def test_a_live_lease_refuses_a_second_owner_and_keeps_the_first(db):
    await _case(db, await _project(db))
    first = await _claim(db)
    with pytest.raises(svc._FullReindexBusy):
        await _claim(db)
    job = await _job(db)
    assert (job.lease_owner, job.fence_token) == (first["lease_owner"], first["fence_token"])


async def test_project_scopes_do_not_block_each_other(db):
    a, b = await _project(db), await _project(db)
    case_a, case_b = await _case(db, a, 1), await _case(db, b, 2)
    state_a, state_b = await _claim(db, a), await _claim(db, b)
    assert (state_a["high_water_id"], state_b["high_water_id"]) == (case_a, case_b)
    assert (await _job(db, f"project:{a}")).project_id == a


async def test_an_expired_lease_is_taken_over_at_the_checkpoint_and_fences_the_old_owner(db):
    project = await _project(db)
    done = await _case(db, project, 1)
    top = await _case(db, project, 5)
    old = await _claim(db)
    await _checkpoint(db, old, done, 7)
    (await _job(db)).lease_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await db.commit()
    await _case(db, project, 90)  # arrives after the snapshot: a resumed job must not move its goal

    new = await _claim(db)

    assert (new["cursor_id"], new["processed_count"], new["high_water_id"]) == (done, 7, top)
    assert new["job_id"] == old["job_id"]
    assert new["fence_token"] == old["fence_token"] + 1
    with pytest.raises(svc._FullReindexOwnershipLost):
        await _checkpoint(db, old, top, 99)
    assert (await _job(db)).processed_count == 7


async def test_a_finished_job_starts_over_with_a_new_snapshot(db):
    project = await _project(db)
    await _case(db, project, 1)
    first = await _claim(db)
    fence = first["fence_token"]
    await _checkpoint(db, first, first["high_water_id"], 1)
    await svc._mark_full_reindex_finalizing(db, first)
    await svc._complete_full_reindex_job(db, first)
    newest = await _case(db, project, 9)

    again = await _claim(db)

    assert again["job_id"] != first["job_id"]
    assert (again["status"], again["high_water_id"], again["cursor_id"], again["processed_count"]) == (
        "running", newest, None, 0)
    assert again["fence_token"] == fence + 1
    assert (await _job(db)).completed_at is None


@pytest.mark.xfail(
    strict=True, raises=DBAPIError,
    reason="_claim_full_reindex_job reads job.state_version AFTER its rollback expired the row: "
           "MissingGreenlet hides the 'unsupported state version' message",
)
async def test_an_unsupported_state_version_is_named_in_the_error(db):
    await _case(db, await _project(db))
    await _claim(db)
    job = await _job(db)
    job.state_version, job.lease_expires_at = 99, None
    await db.commit()
    with pytest.raises(RuntimeError, match="unsupported semantic reindex state version: 99"):
        await _claim(db)


async def test_a_generation_build_records_what_it_builds(db):
    await _case(db, await _project(db))
    await _claim(db, scope_key="generation:e1", collection="tcs-e1", embedder_key="ollama:x")
    job = await _job(db, "generation:e1")
    assert (job.collection, job.embedder_key, job.project_id) == ("tcs-e1", "ollama:x", None)


@pytest.mark.parametrize(("failures", "claimed"), [(1, True), (2, False)])
async def test_losing_the_first_insert_race_is_retried_once(db, monkeypatch, failures, claimed):
    await _case(db, await _project(db))
    real_commit, left = db.commit, [failures]

    async def commit():
        if left[0]:
            left[0] -= 1
            raise IntegrityError("insert", {}, Exception("duplicate scope"))
        await real_commit()

    monkeypatch.setattr(db, "commit", commit)
    if claimed:
        assert (await _claim(db))["status"] == "running"
    else:
        with pytest.raises(IntegrityError):
            await _claim(db)


async def test_a_failed_page_keeps_its_progress_and_frees_the_lease(db):
    await _case(db, await _project(db))
    state = await _claim(db)
    await _checkpoint(db, state, uuid.uuid4(), 3)
    await svc._release_full_reindex_after_error(db, state, RuntimeError("embedder down"))
    job = await _job(db)
    assert (job.last_error, job.processed_count, job.status) == ("embedder down", 3, "running")
    assert (await _claim(db))["processed_count"] == 3


# ── the rebuild's answers ────────────────────────────────────────────────────


async def test_an_unreachable_index_is_not_reported_as_zero_documents(db, monkeypatch):
    monkeypatch.setattr(svc, "_get_or_create_collection", AsyncMock(side_effect=ConnectionError("chroma")))
    assert await svc.index_test_cases(db) is None


@pytest.mark.parametrize(("outcome", "answer"), [
    ({"return_value": None}, 0),
    ({"side_effect": svc._FullReindexBusy("global")}, None),
    ({"side_effect": RuntimeError("db")}, None),
])
async def test_nothing_to_do_is_zero_and_could_not_start_is_none(db, monkeypatch, outcome, answer):
    monkeypatch.setattr(svc, "_get_or_create_collection", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(svc, "_claim_full_reindex_job", AsyncMock(**outcome))
    assert await svc.index_test_cases(db) == answer


async def test_a_rebuild_whose_cursor_cannot_move_is_not_reported_as_done(db, monkeypatch):
    await _case(db, await _project(db))
    monkeypatch.setattr(svc, "_get_or_create_collection", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(svc, "_index_keyset_pages", AsyncMock(return_value=(1, True)))
    monkeypatch.setattr(svc, "_get_redis", MagicMock(side_effect=ConnectionError("redis")))
    assert await svc.index_test_cases(db) is None
    job = await _job(db)
    assert (job.status, job.last_error) == ("running", "incremental cursor update failed")


class FakeRedis(dict):
    def set(self, key, value):
        self[key] = value

    def pipeline(self, transaction=True):
        return self

    def execute(self):
        return []


def test_a_projects_cursor_never_moves_the_global_one(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(svc, "_get_redis", lambda: redis)
    assert svc._update_cursor_from_values("last-global", None) is True
    assert svc._update_cursor_from_values("last-a", "a") is True
    svc._update_cursor([SimpleNamespace(id="b-1"), SimpleNamespace(id="b-2")], "b")
    svc._update_cursor([], None)
    values = {project: redis[svc._cursor_keys(project)[0]] for project in (None, "a", "b")}
    assert values == {None: "last-global", "a": "last-a", "b": "b-2"}


def test_a_cursor_that_cannot_be_written_is_reported_and_does_not_raise(monkeypatch):
    monkeypatch.setattr(svc, "_get_redis", MagicMock(side_effect=ConnectionError("redis")))
    svc._update_cursor([SimpleNamespace(id="x")])
    assert svc._update_cursor_from_values("x", None) is False


# ── purging the generations a purge would otherwise miss ─────────────────────


@pytest.fixture
def generations(monkeypatch):
    """Active + building + retiring generations over an in-memory client."""
    gens = [cc.Generation(prefix, cc.LEGACY_GENERATION.embedder) for prefix in ("", "building", "retiring")]
    state = cc.Generations(active=gens[0], target=gens[1], retiring=(gens[2],))
    names = [cc.collection_name("test_case_search", generation=g) for g in gens]
    collections = {name: MagicMock() for name in names}

    class Client:
        def get_collection(self, name, **_kw):
            if name not in collections:
                raise ValueError(f"Collection {name} does not exist")
            return collections[name]

    monkeypatch.setattr(cc, "current_generations", AsyncMock(return_value=state))
    monkeypatch.setattr(cc.ResolvedCollection, "create_kwargs", lambda self: {})
    get_client = AsyncMock(return_value=Client())
    monkeypatch.setattr(svc, "_get_chroma_client", get_client)
    return SimpleNamespace(collections=collections, names=names, client=get_client)


async def test_a_purge_reaches_the_building_and_retiring_generations_only(generations):
    where = {"project_id": "p-1"}
    await svc._purge_inactive_generations(where, execute=True)
    active, building, retiring = (generations.collections[n] for n in generations.names)
    building.delete.assert_called_once_with(where=where)
    retiring.delete.assert_called_once_with(where=where)
    active.delete.assert_not_called()  # the caller purged (and counted) that one


async def test_a_dry_run_opens_nothing(generations):
    await svc._purge_inactive_generations({"project_id": "p-1"}, execute=False)
    generations.client.assert_not_called()


async def test_a_generation_without_a_collection_does_not_stop_the_next_one(generations):
    del generations.collections[generations.names[1]]
    await svc._purge_inactive_generations({"project_id": "p-1"}, execute=True)
    generations.collections[generations.names[2]].delete.assert_called_once()


async def test_a_refused_embedder_still_deletes_by_name(generations, monkeypatch):
    monkeypatch.setattr(cc, "resolve", AsyncMock(side_effect=RuntimeError("embedder refused offline")))
    await svc._purge_inactive_generations({"project_id": "p-1"}, execute=True)
    assert generations.collections[generations.names[1]].delete.called
    assert generations.collections[generations.names[2]].delete.called


async def test_a_failing_generation_purge_never_blocks_the_callers_purge(generations, monkeypatch):
    active = MagicMock()
    active.get.return_value = {"ids": ["1", "2"]}
    monkeypatch.setattr(svc, "_get_or_create_collection", AsyncMock(return_value=active))
    generations.collections[generations.names[1]].delete.side_effect = ConnectionError("chroma")
    assert await svc.purge_run_documents("p-1", "r-1", execute=True) == 2
