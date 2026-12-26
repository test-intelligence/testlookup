"""Duplicate detection, suite membership sync, canonical rows, tags and default releases, over real rows.

What these write is project-wide state derived from one run or one scan, so the
cases are: a rerun changes nothing, another project is untouched, and a
person's decision (a dismissed or merged pair) is not undone.
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import JSON, Boolean, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    CanonicalTestCase,
    DismissedDuplicatePair,
    DuplicateTestCaseCandidate,
    ManagedTestCase,
    Project,
    Release,
    SuiteMembership,
    SuiteMembershipEvent,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestRun as RunRow
from app.models.postgres import TestSuite as SuiteRow
from app.models.postgres import TestSuiteOwner as SuiteOwnerRow
from app.services import chroma_collections, release_linker, suite_sync_service, test_suite_service
from app.services import duplicate_detection_service as dup
from app.services.activity import service as activity
from app.services.auto_tagging_service import auto_tag_test_cases, auto_tag_test_run

T0 = datetime(2026, 12, 1, 9, 0)
MODELS = (
    CanonicalTestCase, DismissedDuplicatePair, DuplicateTestCaseCandidate, ManagedTestCase, Project, Release,
    SuiteMembership, SuiteMembershipEvent, CaseRow, AuditRow, RunRow, SuiteRow, SuiteOwnerRow,
)


def _portable(table: Table) -> Table:
    """The table without its PostgreSQL-only checks and defaults; unique constraints stay."""
    def portable_default(column):
        if column.server_default is not None:
            if isinstance(column.type, DateTime):
                return func.now()
            if isinstance(column.type, Boolean):
                return column.server_default.arg
        return None

    columns = [
        Column(
            c.name, JSON() if isinstance(c.type, JSON) else c.type,
            primary_key=c.primary_key, nullable=c.nullable,
            server_default=portable_default(c),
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


async def _project(db, name="p") -> Project:
    row = Project(id=uuid.uuid4(), name=name, slug=uuid.uuid4().hex)
    db.add(row)
    await db.flush()
    return row


async def _run(db, project_id, **kw) -> uuid.UUID:
    rid = uuid.uuid4()
    db.add(RunRow(id=rid, project_id=project_id, build_number="1", created_at=T0, **kw))
    await db.flush()
    return rid


async def _case(db, run_id, fingerprint, **kw) -> CaseRow:
    row = CaseRow(**{"id": uuid.uuid4(), "test_run_id": run_id, "test_fingerprint": fingerprint,
                     "test_name": fingerprint, "suite_name": "checkout", "status": "PASSED", **kw})
    db.add(row)
    await db.flush()
    return row


# ── duplicate detection ──────────────────────────────────────────────────────


async def _authored(db, project_id, title, **kw) -> ManagedTestCase:
    row = ManagedTestCase(**{"id": uuid.uuid4(), "project_id": project_id, "title": title, "status": "draft",
                             "expected_result": "the order is placed", "created_at": T0, **kw})
    db.add(row)
    await db.flush()
    return row


def _pair(a, b):
    return tuple(sorted((a.id, b.id)))


async def _candidates(db) -> dict:
    rows = (await db.execute(select(DuplicateTestCaseCandidate))).scalars().all()
    return {(r.case_a_id, r.case_b_id): r for r in rows}


async def _detect(db, project_id, semantic=False):
    return await dup.detect_duplicates_for_project(db, project_id, enable_semantic=semantic)


async def test_an_authored_case_starts_visible_and_without_pr_delivery(db):
    row = await _authored(db, uuid.uuid4(), "Pay by card")
    await db.refresh(row)
    assert row.hidden_from_agents is False and row.pr_delivery_started is False


async def test_a_rescan_adds_nothing_and_stays_inside_the_project(db):
    mine, other = uuid.uuid4(), uuid.uuid4()
    a, b = await _authored(db, mine, "Pay by card"), await _authored(db, mine, "pay  BY card")
    await _authored(db, other, "Pay by card")
    first, second = await _detect(db, mine), await _detect(db, mine)
    assert (first["candidates_created"], second["candidates_created"], second["candidates_total"]) == (1, 0, 1)
    assert set(await _candidates(db)) == {_pair(a, b)}
    assert a.dup_fingerprint == b.dup_fingerprint != None  # noqa: E711 - persisted for the next scan


async def test_a_dismissed_pair_is_not_proposed_again(db):
    project = uuid.uuid4()
    a, b = await _authored(db, project, "Pay by card"), await _authored(db, project, "Pay by card")
    low, high = _pair(a, b)
    # Stored in the "wrong" order on purpose: suppression must not depend on it.
    db.add(DismissedDuplicatePair(id=uuid.uuid4(), project_id=project, case_a_id=high, case_b_id=low))
    await db.flush()
    assert (await _detect(db, project))["candidates_created"] == 0
    assert await _candidates(db) == {}


async def test_a_rescan_refreshes_open_pairs_and_leaves_resolved_ones_alone(db):
    project = uuid.uuid4()
    a, b = await _authored(db, project, "Pay by card"), await _authored(db, project, "Pay by card")
    await _detect(db, project)
    row = (await _candidates(db))[_pair(a, b)]
    row.band, row.score, row.status = "possible", 0.1, "open"
    await db.flush()
    await _detect(db, project)
    assert (row.band, row.score) == ("exact", 1.0)
    row.band, row.score, row.status = "possible", 0.1, "merged"
    await _detect(db, project)
    assert (row.band, row.score, row.status) == ("possible", 0.1, "merged")


async def test_empty_drafts_are_not_duplicates_of_each_other(db):
    project = uuid.uuid4()
    for _ in range(4):
        await _authored(db, project, " ", expected_result=None)
    assert (await _detect(db, project))["candidates_total"] == 0
    lonely = await _detect(db, uuid.uuid4())
    assert (lonely["cases_scanned"], lonely["note"]) == (0, "fewer than 2 authored cases — nothing to compare")


async def test_a_scan_cut_short_says_so(db, monkeypatch):
    project = uuid.uuid4()
    for _ in range(4):
        await _authored(db, project, "Pay by card", suite_name="checkout")
    monkeypatch.setattr(dup, "_MAX_PAIR_BUDGET", 2)
    result = await _detect(db, project)
    assert (result["candidates_total"], result["sampled"]) == (2, True)
    assert "fingerprint budget 2 exhausted" in result["note"] and "comparison budget 2 exhausted" in result["note"]


async def test_an_oversized_block_is_truncated_and_named_in_the_note(db, monkeypatch):
    project = uuid.uuid4()
    for number in range(4):
        await _authored(db, project, f"case {number}", suite_name="checkout", expected_result=f"result {number}")
    monkeypatch.setattr(dup, "_MAX_BLOCK_SIZE", 2)
    assert "oversized block(s) truncated" in (await _detect(db, project))["note"]


async def test_semantic_similarity_adds_a_possible_pair_and_only_annotates_a_known_one(db, monkeypatch):
    project = uuid.uuid4()
    a = await _authored(db, project, "Pay by card", suite_name="s")
    b = await _authored(db, project, "Pay by card", suite_name="s")
    c = await _authored(db, project, "Settle an invoice", suite_name="s", expected_result="receipt sent")
    monkeypatch.setattr(dup, "_semantic_neighbours", AsyncMock(
        return_value={_pair(a, b): 0.99, _pair(a, c): 0.8123456}))
    result = await _detect(db, project, semantic=True)
    rows = await _candidates(db)
    assert result["semantic_used"] is True
    assert (rows[_pair(a, b)].band, rows[_pair(a, b)].method) == ("exact", "fingerprint")
    assert rows[_pair(a, b)].component_scores["semantic"] == 0.99
    assert (rows[_pair(a, c)].band, rows[_pair(a, c)].method, rows[_pair(a, c)].score) == (
        "possible", "semantic", 0.8123)


async def test_the_semantic_tier_is_skipped_above_its_cap_and_reported(db, monkeypatch):
    project = uuid.uuid4()
    for number in range(3):
        await _authored(db, project, f"case {number}", suite_name="s", expected_result=f"r{number}")
    neighbours = AsyncMock(return_value={})
    monkeypatch.setattr(dup, "_semantic_neighbours", neighbours)
    monkeypatch.setattr(dup, "_MAX_SEMANTIC_CASES", 2)
    result = await _detect(db, project, semantic=True)
    assert "semantic tier skipped (>2 cases)" in result["note"]
    neighbours.assert_not_called()


class _Index:
    """An in-memory ChromaDB whose neighbours are given, not embedded."""

    def __init__(self, distances):
        self.distances, self.ids = distances, []

    def EphemeralClient(self):  # noqa: N802 - chromadb's name
        return self

    def create_collection(self, name, **_kw):
        return self

    def add(self, documents, ids):
        self.ids = ids

    def query(self, query_texts, n_results):
        pick = [[other for other in self.ids] for _ in query_texts]
        dist = [[self.distances.get(frozenset((source, other)), 0.0 if source == other else 9.0) for other in row]
                for source, row in zip(self.ids, pick)]
        return {"ids": pick, "distances": dist}


def _views(*ids):
    return [SimpleNamespace(id=i, norm_text="", norm_title="t") for i in ids]


async def test_neighbours_are_canonical_pairs_under_the_distance_ceiling(monkeypatch):
    a, b, c = sorted(uuid.uuid4() for _ in range(3))
    index = _Index({frozenset((str(a), str(b))): dup._SEMANTIC_MAX_DISTANCE,
                    frozenset((str(b), str(c))): dup._SEMANTIC_MAX_DISTANCE + 0.01})
    monkeypatch.setitem(sys.modules, "chromadb", index)
    monkeypatch.setattr(chroma_collections, "resolve", AsyncMock(
        return_value=SimpleNamespace(create_kwargs=lambda: {})))
    found = await dup._semantic_neighbours(_views(c, b, a))
    assert found == {(a, b): 1 - dup._SEMANTIC_MAX_DISTANCE}


async def test_no_embedder_means_no_semantic_pairs(monkeypatch):
    monkeypatch.setattr(chroma_collections, "resolve", AsyncMock(side_effect=RuntimeError("refused offline")))
    assert await dup._semantic_neighbours(_views(uuid.uuid4(), uuid.uuid4())) == {}
    assert await dup._semantic_neighbours([]) == {}


# ── suite membership ─────────────────────────────────────────────────────────


@pytest.fixture
def ledger(monkeypatch):
    record = AsyncMock()
    monkeypatch.setattr(activity, "record", record)
    return record


async def _members(db, project_id) -> dict:
    rows = (await db.execute(select(SuiteMembership).where(SuiteMembership.project_id == project_id))).scalars()
    return {r.test_fingerprint: (r.suite_name, r.status) for r in rows}


async def _events(db, run_id) -> list:
    rows = await db.execute(select(SuiteMembershipEvent.test_fingerprint, SuiteMembershipEvent.event_type)
                            .where(SuiteMembershipEvent.run_id == run_id))
    return sorted(tuple(r) for r in rows)


async def test_a_suite_follows_its_runs_and_a_resync_changes_nothing(db, ledger):
    project = uuid.uuid4()
    managed = await _authored(db, project, "a", test_fingerprint="a")
    await _authored(db, uuid.uuid4(), "b", test_fingerprint="b")  # another project's authored case
    first = await _run(db, project)
    for fingerprint in ("a", "b"):
        await _case(db, first, fingerprint)
    [summary] = await suite_sync_service.sync_suite_membership(db, project, first)
    assert (summary["added_count"], summary["deleted_count"]) == (2, 0)
    links = dict((await db.execute(select(SuiteMembership.test_fingerprint, SuiteMembership.managed_test_case_id)))
                 .tuples().all())
    assert links == {"a": managed.id, "b": None}

    [again] = await suite_sync_service.sync_suite_membership(db, project, first)
    assert (again["unchanged_count"], again["added_count"]) == (2, 0)
    assert await _events(db, first) == [("a", "added"), ("b", "added")]

    second = await _run(db, project)
    await _case(db, second, "a", test_name="renamed")
    [summary] = await suite_sync_service.sync_suite_membership(db, project, second)
    assert (summary["modified_count"], summary["deleted_count"]) == (1, 1)
    assert await _members(db, project) == {"a": ("checkout", "active"), "b": ("checkout-deleted", "needs_review")}
    [audit] = (await db.execute(select(AuditRow))).scalars().all()
    assert (audit.action, audit.project_id) == ("sync_deleted", project)
    assert ledger.await_args.kwargs["context"] == {"count": 1, "run_id": str(second)}

    third = await _run(db, project)
    for fingerprint in ("a", "b"):
        await _case(db, third, fingerprint, test_name="renamed" if fingerprint == "a" else "b")
    [summary] = await suite_sync_service.sync_suite_membership(db, project, third)
    assert (summary["restored_count"], summary["added_count"]) == (1, 0)
    assert await _members(db, project) == {"a": ("checkout", "active"), "b": ("checkout", "active")}


async def test_a_run_of_one_suite_does_not_retire_another_suite_or_project(db, ledger):
    mine, other = uuid.uuid4(), uuid.uuid4()
    for project in (mine, other):
        run = await _run(db, project)
        await _case(db, run, "x")
        await _case(db, run, "s", suite_name="search")
        await suite_sync_service.sync_suite_membership(db, project, run)
    partial = await _run(db, mine)
    await _case(db, partial, "y")
    await _case(db, partial, "no-suite", suite_name=None)
    await suite_sync_service.sync_suite_membership(db, mine, partial)
    assert await _members(db, mine) == {
        "x": ("checkout-deleted", "needs_review"), "y": ("checkout", "active"), "s": ("search", "active")}
    assert await _members(db, other) == {"x": ("checkout", "active"), "s": ("search", "active")}


async def test_a_run_without_suites_syncs_nothing(db, ledger):
    project = uuid.uuid4()
    run = await _run(db, project)
    await _case(db, run, "a", suite_name="")
    assert await suite_sync_service.sync_suite_membership(db, project, run) == []


# ── canonical test rows ──────────────────────────────────────────────────────


async def _canonical(db, project_id, run_id, suite_name="checkout", fingerprint="fp"):
    return await test_suite_service.get_or_create_canonical(
        db, project_id, run_id, test_fingerprint=fingerprint, test_name="", class_name=None, suite_name=suite_name)


async def test_a_canonical_row_is_created_once_per_project(db):
    a, b = await _project(db, "A"), await _project(db, "B")
    runs = [uuid.uuid4() for _ in range(3)]
    first = await _canonical(db, a.id, runs[0])
    await db.flush()
    again = await _canonical(db, a.id, runs[1])
    foreign = await _canonical(db, b.id, runs[2])
    assert again.id == first.id != foreign.id
    assert (first.first_seen_run_id, first.last_seen_run_id, first.test_name) == (runs[0], runs[1], "Unknown")


async def test_a_suiteless_test_lands_in_its_projects_default_suite(db):
    project = await _project(db, "Web")
    row = await _canonical(db, project.id, uuid.uuid4(), suite_name="  ")
    suite = await db.get(SuiteRow, row.test_suite_id)
    assert (suite.is_default, suite.project_id) == (True, project.id)
    with pytest.raises(ValueError, match="Project not found"):
        await _canonical(db, uuid.uuid4(), uuid.uuid4(), suite_name=None)


async def test_losing_the_canonical_insert_race_returns_the_winner(db, monkeypatch):
    project, run = await _project(db), uuid.uuid4()
    real = test_suite_service.get_or_create_suite_by_name

    async def racing(session, project_id, name):
        suite = await real(session, project_id, name)
        session.add(CanonicalTestCase(id=uuid.uuid4(), project_id=project_id, test_suite_id=suite.id,
                                      test_fingerprint="fp", test_name="winner"))
        await session.flush()
        return suite

    monkeypatch.setattr(test_suite_service, "get_or_create_suite_by_name", racing)
    row = await _canonical(db, project.id, run)
    assert (row.test_name, row.last_seen_run_id) == ("winner", run)
    # Only the losing insert was undone, not the caller's work.
    assert (await db.execute(select(func.count()).select_from(SuiteRow))).scalar() == 1


# ── outcome tags ─────────────────────────────────────────────────────────────


async def test_cases_are_tagged_by_outcome_once_and_keep_their_own_tags(db):
    run, other = await _run(db, uuid.uuid4()), await _run(db, uuid.uuid4())
    red = await _case(db, run, "red", status="FAILED", tags=["smoke"])
    odd = await _case(db, run, "odd", status="UNKNOWN")
    foreign = await _case(db, other, "foreign", status="FAILED")
    assert await auto_tag_test_cases(db, run) == 1
    assert await auto_tag_test_cases(db, run) == 0
    assert (red.tags, odd.tags or [], foreign.tags or []) == (["smoke", "failed"], [], [])


@pytest.mark.parametrize(("counts", "tags"), [
    ({"total_tests": 3, "pass_rate": 100.0}, ["all_passed"]),
    ({"total_tests": 0, "pass_rate": 100.0}, []),
    ({"total_tests": 0, "pass_rate": None}, []),
    ({"total_tests": 3, "pass_rate": 99.9, "failed_tests": 1, "skipped_tests": 1}, ["has_failures", "has_skips"]),
])
async def test_a_run_is_tagged_by_its_counts_and_an_empty_run_is_not_all_passed(db, counts, tags):
    run = await _run(db, uuid.uuid4(), tags=["nightly"], **counts)
    assert await auto_tag_test_run(db, run) == tags
    assert (await db.get(RunRow, run)).tags == ["nightly", *tags]
    assert await auto_tag_test_run(db, uuid.uuid4()) == []


async def test_a_run_that_gains_a_failure_is_no_longer_all_passed(db):
    run_id = await _run(db, uuid.uuid4(), total_tests=3, pass_rate=100.0, tags=["nightly"])
    await auto_tag_test_run(db, run_id)
    run = await db.get(RunRow, run_id)
    assert run.tags == ["nightly", "all_passed"]
    run.total_tests, run.failed_tests, run.pass_rate = 4, 1, 75.0
    await db.flush()
    await auto_tag_test_run(db, run_id)
    assert run.tags == ["nightly", "has_failures"]


async def test_a_test_whose_status_changes_keeps_one_outcome_tag(db):
    run_id = await _run(db, uuid.uuid4())
    case = await _case(db, run_id, "pay", status="FAILED", tags=["smoke", "failed", "flaky"])
    assert await auto_tag_test_cases(db, run_id) == 0  # nothing changed, nothing written
    case.status = "PASSED"
    await db.flush()
    assert await auto_tag_test_cases(db, run_id) == 1
    assert case.tags == ["smoke", "flaky", "passed"]


# ── the default release ──────────────────────────────────────────────────────


@pytest.fixture
async def one_default_release(db):
    """The partial unique index the race handling relies on."""
    await db.execute(text("CREATE UNIQUE INDEX ix_releases_project_default ON releases (project_id) WHERE is_default"))


async def test_each_project_gets_one_default_release(db, one_default_release):
    web, api = await _project(db, "Web"), await _project(db, "API")
    first = await release_linker.get_or_create_default_release(db, web)
    assert (await release_linker.get_or_create_default_release(db, web)).id == first.id
    other = await release_linker.get_or_create_default_release(db, api)
    assert (first.name, other.name, other.project_id) == (
        "Default Release (Web)", "Default Release (API)", api.id)


async def test_losing_the_default_release_race_returns_the_winner(db, one_default_release, monkeypatch):
    project = await _project(db, "Web")
    winner = Release(id=uuid.uuid4(), project_id=project.id, name="winner", is_default=True)
    db.add(winner)
    await db.flush()
    real, calls = db.execute, []

    async def blind_first_read(statement, *args, **kw):
        calls.append(statement)
        if len(calls) == 1:
            return SimpleNamespace(scalar_one_or_none=lambda: None)
        return await real(statement, *args, **kw)

    monkeypatch.setattr(db, "execute", blind_first_read)
    assert (await release_linker.get_or_create_default_release(db, project)).id == winner.id


async def test_a_release_sort_key_orders_versions_numerically(db):
    project, keys = uuid.uuid4(), {}
    for version in ("1.10.0", "1.9.0"):
        row = Release(id=uuid.uuid4(), project_id=project, name=version, version=version)
        db.add(row)
        await db.flush()
        keys[version] = await release_linker.sync_release_sort_key(db, row.id)
        assert row.sort_key == keys[version]
    assert keys["1.9.0"] < keys["1.10.0"]
    assert await release_linker.sync_release_sort_key(db, uuid.uuid4()) is None
