"""What the evidence readers put in front of a person, over real rows.

Agent memory recall, kind evidence, the decision trail, the compliance pack
sections, the release-council snapshot, the ownership report, the run-diff
clusters and the import's id pruning. Each reads by a key another project can
share, and each has a "nothing found" answer that must differ from "failed".
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db import mongo as mongo_db
from app.models.postgres import (
    AccessAuditLog,
    AgentMemoryEntry,
    AgentPipelineRun,
    AIAnalysis,
    AIFeedback,
    Defect,
    FailureCluster,
    FeedbackRating,
    Project,
    Release,
    ReleaseDecision,
    ReleaseGatePolicy,
    ServiceOwnershipRule,
    SettingsAuditLog,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import agent_memory_service as memory
from app.services import analysis_report_service as report
from app.services import compliance_pack_service as pack
from app.services import decision_trail_service as trail
from app.services import kind_evidence, metrics_service, project_import_service, release_council_service, run_diff_service
from app.services import ownership_resolver_service
from app.services import project_import_history as history

T0 = datetime(2026, 12, 1, 9, 0)
MODELS = (
    AccessAuditLog, AgentMemoryEntry, AgentPipelineRun, AIAnalysis, AIFeedback, Defect, FailureCluster, Project,
    Release, ReleaseDecision, ReleaseGatePolicy, ServiceOwnershipRule, SettingsAuditLog, CaseRow, RunRow,
)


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


async def _add(db, model, **kw):
    row = model(**{"id": uuid.uuid4(), **kw})
    db.add(row)
    await db.flush()
    return row


async def _run(db, project_id, **kw) -> RunRow:
    return await _add(db, RunRow, **{"project_id": project_id, "build_number": "1", "created_at": T0, **kw})


async def _case(db, run_id, fingerprint="fp", **kw) -> CaseRow:
    return await _add(db, CaseRow, **{"test_run_id": run_id, "test_fingerprint": fingerprint,
                                      "test_name": fingerprint, "status": "FAILED", "created_at": T0, **kw})


async def _analysis(db, case_id, **kw) -> AIAnalysis:
    return await _add(db, AIAnalysis, **{"test_case_id": case_id, "failure_category": "PRODUCT_BUG",
                                         "confidence_score": 80, "created_at": T0, **kw})


class _BrokenDB:
    async def execute(self, *_args, **_kw):
        raise ConnectionError("no database")


# ── agent memory ─────────────────────────────────────────────────────────────


class _Collection:
    """A Chroma collection that checks its filter with Chroma's own validator."""

    def __init__(self, *entries):
        self.entries, self.stored = list(entries), {}

    def query(self, *, query_texts, n_results, where, include):
        from chromadb.api.types import validate_where

        validate_where(where)
        hits = [(d, m) for d, m in self.entries if all(m.get(k) == v for k, v in where.items())][:n_results]
        return {"distances": [[d for d, _ in hits]], "metadatas": [[m for _, m in hits]]}

    def upsert(self, *, ids, documents, metadatas):
        self.stored.update({i: (d, m) for i, d, m in zip(ids, documents, metadatas)})


@pytest.fixture
def index(monkeypatch):
    pytest.importorskip("chromadb")
    collection = _Collection()

    async def resolve():
        return collection

    monkeypatch.setattr(memory, "_get_or_create_collection", resolve)
    return collection


async def _remember(db, project_id, entity_type="promoted_defect", **kw) -> AgentMemoryEntry:
    return await _add(db, AgentMemoryEntry, **{
        "project_id": project_id, "run_id": uuid.uuid4(), "entity_type": entity_type, "entity_id": "d",
        "lifecycle_status": "active", "created_at": T0, **kw})


async def test_recall_keeps_close_matches_of_this_project_only(db, index):
    mine, other = uuid.uuid4(), uuid.uuid4()
    close, edge, far, foreign, expired = [
        await _remember(db, project, expires_at=until) for project, until in (
            (mine, None), (mine, None), (mine, None), (other, None),
            (mine, datetime.now(timezone.utc) - timedelta(days=1)))]
    here = str(mine)
    index.entries = [
        (0.6, {"entry_id": str(edge.id), "project_id": here}),     # similarity 0.70: the threshold itself
        (0.62, {"entry_id": str(far.id), "project_id": here}),
        (0.1, {"entry_id": str(close.id), "project_id": here}),
        (0.0, {"entry_id": str(foreign.id), "project_id": here}),  # an index row that names the wrong project
        (0.0, {"entry_id": str(expired.id), "project_id": here}),
        (0.0, {"entry_id": "not-a-uuid", "project_id": here}),
    ]
    found = await memory.recall_similar(db, mine, "Timeout  in checkout")
    assert [(m["memory"].id, m["similarity"]) for m in found] == [(close.id, 0.95), (edge.id, 0.7)]


@pytest.mark.xfail(strict=True, reason=(
    "_query_similar_vectors passes a two-key 'where'; Chroma requires one operator ($and), so every recall by "
    "entity type raises, is swallowed, and finds nothing"))
async def test_recall_by_entity_type_uses_the_index(db, index):
    project = uuid.uuid4()
    entry = await _remember(db, project)
    index.entries = [(0.0, {"entry_id": str(entry.id), "project_id": str(project), "entity_type": "promoted_defect"})]
    found = await memory.recall_similar(db, project, "timeout", entity_type="promoted_defect")
    assert [m["memory"].id for m in found] == [entry.id]


async def test_a_memory_is_indexed_once_per_entry(index, monkeypatch):
    for entry in ("e1", "e1", "e2"):
        await memory._index_memory_vector(entry, "Timeout  IN checkout", {"project_id": "p", "entity_type": "t"})
    assert sorted(meta["entry_id"] for _, meta in index.stored.values()) == ["e1", "e2"]
    assert {doc for doc, _ in index.stored.values()} == {"timeout in checkout"}

    async def down():
        raise ConnectionError("index is down")

    monkeypatch.setattr(memory, "_get_or_create_collection", down)
    await memory._index_memory_vector("e3", "x", {})  # indexing is best effort
    assert await memory._query_similar_vectors("x", "p", None, 5) == []


@pytest.fixture
def matches(monkeypatch):
    """Vector matches by entity type, as the index would rank them."""
    found: dict[str, list] = {}

    async def query(signature, project_id, entity_type, limit):
        return found.get(entity_type, [])

    monkeypatch.setattr(memory, "_query_similar_vectors", query)
    return found


async def test_the_closest_open_defect_is_the_duplicate(db, matches):
    project = uuid.uuid4()
    closed = await _remember(db, project, payload={"status": "closed", "defect_id": "D-0"})
    weaker = await _remember(db, project, payload={"status": "open", "defect_id": "D-1"})
    best = await _remember(db, project, "defect_candidate", payload={"defect_id": "D-2"})
    matches["promoted_defect"] = [{"entry_id": str(closed.id), "similarity": 0.99},
                                  {"entry_id": str(weaker.id), "similarity": 0.8}]
    matches["defect_candidate"] = [{"entry_id": str(best.id), "similarity": 0.9}]
    found = await memory.find_duplicate_defect_memory(db, project, "timeout")
    assert (found["found"], found["duplicate_defect_id"], found["similarity"]) == (True, "D-2", 0.9)


async def test_without_the_index_a_similar_title_in_the_same_project_still_matches(db, matches):
    project, other = uuid.uuid4(), uuid.uuid4()
    title = "Checkout times out on retry"
    await _remember(db, other, payload={"title": title, "defect_id": "FOREIGN"})
    await _remember(db, project, payload={"title": title, "defect_id": "CLOSED", "status": "closed"})
    await _remember(db, project, payload={"title": "Login button is misaligned", "defect_id": "D-1"})
    nothing = await memory.find_duplicate_defect_memory(db, project, title)
    assert (nothing["found"], nothing["duplicate_defect_id"]) == (False, None)
    await _remember(db, project, payload={"title": title + "s", "defect_id": "D-2"})
    found = await memory.find_duplicate_defect_memory(db, project, title)
    assert (found["duplicate_defect_id"], found["similarity"] > 0.9) == ("D-2", True)


async def test_ownership_is_remembered_for_clusters_without_one(db, monkeypatch):
    project = uuid.uuid4()
    await _add(db, Project, id=project, name="p", slug="p")
    mine = await _case(db, (await _run(db, project)).id, owner="Payments")
    foreign = await _case(db, (await _run(db, uuid.uuid4())).id, owner="Rivals")
    broken = str(uuid.uuid4())
    real = ownership_resolver_service.resolve_cluster_ownership

    async def resolve(session, project_id, members):
        if broken in members:
            raise RuntimeError("bad rule")
        return await real(session, project_id, members)

    monkeypatch.setattr(ownership_resolver_service, "resolve_cluster_ownership", resolve)
    entries: list = []
    emitted = {"done"}
    await memory._append_resolved_ownership_memories(db, entries, {"run_id": "r"}, project, [
        {"cluster_id": "done", "member_test_ids": [str(mine.id)]},
        {"cluster_id": "no-members", "member_test_ids": ["junk"]},
        {"cluster_id": "broken", "member_test_ids": [broken]},
        {"cluster_id": "mine", "member_test_ids": [str(mine.id), "junk"]},
        {"cluster_id": "foreign", "member_test_ids": [str(foreign.id)]},
    ], emitted)
    assert [(e["entity_id"], e["payload"]["ownership"]["team_name"], e["confidence"]) for e in entries] == [
        ("mine", "Payments", 90), ("foreign", None, 0)]
    assert entries[0]["payload"]["member_test_ids"] == [str(mine.id)]
    assert emitted == {"done", "mine", "foreign"}


# ── kind evidence ────────────────────────────────────────────────────────────


async def test_labels_appear_only_from_the_confidence_floor_up(db):
    run = await _run(db, uuid.uuid4())
    floor = kind_evidence.KIND_DISPLAY_CONFIDENCE_FLOOR
    cases = {name: await _case(db, run.id, name) for name in ("at", "below", "evidence-wins", "unanalysed")}
    await _analysis(db, cases["at"].id, confidence_score=floor)
    await _analysis(db, cases["below"].id, confidence_score=floor - 1)
    await _analysis(db, cases["evidence-wins"].id, confidence_score=95,
                    routing_metadata={"kind_evidence": {"confidence": floor - 1}})
    labels = await kind_evidence.kind_labels_for_test_cases(db, [c.id for c in cases.values()])
    assert labels == {str(cases["at"].id): f"Product ({floor}% conf, AI-classified)"}
    assert await kind_evidence.kind_labels_for_test_cases(db, []) == {}
    assert await kind_evidence.kind_labels_for_test_cases(_BrokenDB(), [cases["at"].id]) == {}


async def test_history_counts_only_this_projects_outcomes(db):
    project = uuid.uuid4()
    for status in ("PASSED", "FAILED", "BROKEN", "SKIPPED"):
        await _case(db, (await _run(db, project)).id, status=status)
    await _case(db, (await _run(db, uuid.uuid4())).id, status="FAILED")
    assert await kind_evidence._fetch_history(db, project, "fp") == {"pass_count": 1, "fail_count": 2}
    assert await kind_evidence._fetch_history(db, project, "never-ran") == {"pass_count": 0, "fail_count": 0}
    # "Could not read" is not "never failed".
    assert await kind_evidence._fetch_history(_BrokenDB(), project, "fp") is None


async def test_an_analysis_cannot_vouch_for_itself(db):
    project, ids = uuid.uuid4(), []
    for day, category in enumerate(("INFRASTRUCTURE", "FLAKY", "PRODUCT_BUG", "AUTOMATION_DEFECT", "UNKNOWN")):
        case = await _case(db, (await _run(db, project)).id)
        ids.append((await _analysis(db, case.id, failure_category=category, created_at=T0 + timedelta(days=day))).id)
    foreign = await _case(db, (await _run(db, uuid.uuid4())).id)
    await _analysis(db, foreign.id, failure_category="FOREIGN", created_at=T0 + timedelta(days=9))

    prior = await kind_evidence._fetch_prior_analyses(db, project, "fp", exclude_analysis_id=ids[-1])
    assert [p["failure_category"] for p in prior] == ["AUTOMATION_DEFECT", "PRODUCT_BUG", "FLAKY"]
    unfiltered = await kind_evidence._fetch_prior_analyses(db, project, "fp", limit=1)
    assert [p["failure_category"] for p in unfiltered] == ["UNKNOWN"]
    assert await kind_evidence._fetch_prior_analyses(_BrokenDB(), project, "fp") == []


async def test_the_newest_human_correction_of_this_project_is_used(db):
    project, other = uuid.uuid4(), uuid.uuid4()
    for owner, day, category in ((project, 1, "FLAKY"), (project, 2, "INFRASTRUCTURE"), (other, 3, "FOREIGN")):
        case = await _case(db, (await _run(db, owner)).id)
        analysis = await _analysis(db, case.id)
        await _add(db, AIFeedback, analysis_id=analysis.id, test_case_id=case.id, rating=FeedbackRating.INCORRECT,
                   corrected_category=category, created_at=T0 + timedelta(days=day))
    correction = await kind_evidence._fetch_correction(db, project, "fp")
    assert correction["corrected_category"] == "INFRASTRUCTURE"
    assert await kind_evidence._fetch_correction(db, project, "other-test") is None
    assert await kind_evidence._fetch_correction(_BrokenDB(), project, "fp") is None


# ── the decision trail ───────────────────────────────────────────────────────


class _EventLog:
    """``pipeline_event_log`` answering ``find().sort().limit()`` over stored events."""

    def __init__(self, *docs):
        self.docs = docs

    def __getitem__(self, name):
        assert name == "pipeline_event_log"
        return self

    def find(self, query, _projection):
        self.rows = [d for d in self.docs if all(d.get(k) == v for k, v in query.items())]
        return self

    def sort(self, key, direction):
        self.rows.sort(key=lambda d: d[key], reverse=direction < 0)
        return self

    def limit(self, n):
        self.rows = self.rows[:n]
        return self

    async def __aiter__(self):
        for row in self.rows:
            yield row


def _event(pipeline_id, minute, **kw):
    return {"pipeline_run_id": str(pipeline_id), "event_type": "decision_made", "stage_name": "workflow",
            "timestamp": T0 + timedelta(minutes=minute), "detail": {"chosen": f"route-{minute}"}, **kw}


async def test_route_decisions_are_this_pipelines_in_order(monkeypatch):
    pipeline = SimpleNamespace(id=uuid.uuid4(), execution_metadata={})
    log = _EventLog(_event(pipeline.id, 2), _event(pipeline.id, 1), _event(uuid.uuid4(), 0),
                    _event(pipeline.id, 3, stage_name="triage"), _event(pipeline.id, 4, event_type="stage_started"))
    monkeypatch.setattr(mongo_db, "get_mongo_db", lambda: log)
    events = await trail._load_workflow_events(pipeline)
    assert [(e["chosen"], e["at"]) for e in events] == [
        ("route-1", "2026-12-01T09:01:00"), ("route-2", "2026-12-01T09:02:00")]


@pytest.mark.parametrize("log", [_EventLog(), None])
async def test_a_missing_event_log_falls_back_to_the_stored_copy(monkeypatch, log):
    def connect():
        if log is None:
            raise ConnectionError("mongo is down")
        return log

    monkeypatch.setattr(mongo_db, "get_mongo_db", connect)
    stored = [{"chosen": "fast"}]
    pipeline = SimpleNamespace(id=uuid.uuid4(), execution_metadata={"workflow_route_decisions": stored})
    assert await trail._load_workflow_events(pipeline) == stored


async def test_only_routed_tests_of_the_run_are_listed(db):
    run, other = await _run(db, uuid.uuid4()), await _run(db, uuid.uuid4())
    gate = {"threshold": 70, "passed": False}
    for owner, name, meta in ((run, "routed", {"analysis_mode": "rules", "threshold_check": gate}),
                              (run, "old", {"analysis_mode": "llm", "threshold_check": "yes"}),
                              (other, "foreign", {"analysis_mode": "llm"})):
        await _analysis(db, (await _case(db, owner.id, name)).id, routing_metadata=meta)
    rows = {r["test_name"]: r for r in await trail._load_per_test_routing(db, run.id)}
    assert {n: (r["analysis_mode"], r["threshold_check"], r["retry_count"]) for n, r in rows.items()} == {
        "routed": ("rules", gate, 0), "old": ("llm", None, 0)}


# ── the compliance pack ──────────────────────────────────────────────────────


async def _policy(db, project_id, version, active=True) -> ReleaseGatePolicy:
    return await _add(db, ReleaseGatePolicy, project_id=project_id, version=version, name=f"v{version}",
                      rules={}, is_active=active, created_by=uuid.uuid4())


async def test_the_pack_names_the_policy_that_decided(db):
    project = uuid.uuid4()
    none = await pack._gather_policy_snapshot(db, None, project)
    assert none["source"] == "hardcoded_config_defaults"

    await _policy(db, uuid.uuid4(), 9)
    await _policy(db, None, 1)
    used = await _policy(db, project, 2, active=False)
    decision = SimpleNamespace(policy_id=used.id)

    async def version(decided):
        return (await pack._gather_policy_snapshot(db, decided, project))["policy"]["version"]

    assert await version(None) == 1            # the system default, never another project's policy
    await _policy(db, project, 3)
    assert await version(None) == 3            # the project's own policy wins over the default
    assert await version(decision) == 2        # the one the decision recorded wins, active or not
    assert await version(SimpleNamespace(policy_id=uuid.uuid4())) == 3


async def test_the_pack_lists_the_defects_of_its_run(db):
    project = uuid.uuid4()
    run, other = await _run(db, project), await _run(db, project)
    for owner, title in ((run, "linked"), (other, "another run")):
        await _add(db, Defect, project_id=project, title=title, test_case_id=(await _case(db, owner.id)).id,
                   resolution_status="CLOSED")
    assert [d["title"] for d in await pack._gather_defects(db, project, run.id)] == ["linked"]


@pytest.mark.xfail(strict=True, reason=(
    "_gather_defects promises the project's open defects too, but returns only the run-linked ones"))
async def test_the_pack_lists_the_projects_open_defects(db):
    project = uuid.uuid4()
    await _add(db, Defect, project_id=project, title="open", resolution_status="OPEN")
    await _add(db, Defect, project_id=uuid.uuid4(), title="foreign", resolution_status="OPEN")
    assert [d["title"] for d in await pack._gather_defects(db, project, None)] == ["open"]


async def test_the_pack_audit_is_scoped_to_the_release_and_its_project(db):
    release = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    for key in (f"release:{release.id}:compliance_pack:1", f"release:{uuid.uuid4()}:compliance_pack:2", "llm"):
        await _add(db, SettingsAuditLog, setting_key=key, action="create", created_at=T0)
    for project, action in ((release.project_id, "grant"), (uuid.uuid4(), "foreign")):
        await _add(db, AccessAuditLog, project_id=project, action=action, created_at=T0)
    events = await pack._gather_audit_events(db, release, None)
    assert [e["setting_key"] for e in events["settings_audit"]] == [f"release:{release.id}:compliance_pack:1"]
    assert [e["action"] for e in events["access_audit"]] == ["grant"]


async def test_a_pack_trail_that_cannot_be_read_says_so(db, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("trail store is down")

    monkeypatch.setattr(trail, "build_trail", broken)
    assert "trail store is down" in (await pack._gather_decision_trail(db, uuid.uuid4()))["error"]
    assert "unavailable" in (await pack._gather_decision_trail(db, None))["note"]


# ── the release council ──────────────────────────────────────────────────────


async def _cluster(db, run_id, name, size, *, pipeline=None, at=T0, members=()):
    return await _add(db, FailureCluster, test_run_id=run_id, cluster_id=name, label=name, size=size,
                      pipeline_run_id=pipeline, created_at=at, member_test_ids=list(members))


async def _council_world(db):
    project = uuid.uuid4()
    run = await _run(db, project, pass_rate=10.0, total_tests=10, failed_tests=9)
    await _cluster(db, run.id, "superseded", 99, pipeline=uuid.uuid4(), at=T0 - timedelta(hours=1))
    current = uuid.uuid4()
    await _cluster(db, run.id, "small", 1, pipeline=current)
    await _cluster(db, run.id, "big", 5, pipeline=current, members=["a", "b"])
    for owner, component, status in ((project, "api", "OPEN"), (project, None, "OPEN"), (project, "api", "CLOSED"),
                                     (uuid.uuid4(), "api", "OPEN")):
        await _add(db, Defect, project_id=owner, component=component, resolution_status=status)
    return run


OPEN_DEFECTS = [("api", 1), ("unassigned", 1)]


def _counts(rows):
    return sorted((r["component"], r["count"]) for r in rows)


async def test_the_decision_snapshot_records_what_was_known(db):
    run = await _council_world(db)
    snapshot = await release_council_service.assemble_input_snapshot(run.id, db)
    assert (snapshot["test_run"]["pass_rate"], snapshot["test_run"]["failed_tests"]) == (10.0, 9)
    assert [(c["cluster_id"], c["member_count"]) for c in snapshot["clusters"]] == [("big", 2), ("small", 0)]
    assert _counts(snapshot["open_defects_by_component"]) == OPEN_DEFECTS
    unknown = await release_council_service.assemble_input_snapshot(uuid.uuid4(), db)
    assert (unknown["test_run"], unknown["clusters"], unknown["open_defects_by_component"]) == (None, [], [])


async def test_a_stored_verdict_is_held_to_the_policy_bands_unless_a_person_overrode_it(db, monkeypatch):
    # The resolver binds the id as text, which PostgreSQL casts and SQLite does not.
    real = metrics_service._resolve_active_policy_for_project
    monkeypatch.setattr(metrics_service, "_resolve_active_policy_for_project",
                        lambda session, project_id: real(session, uuid.UUID(project_id)))
    run = await _council_world(db)
    await _add(db, ReleaseGatePolicy, project_id=run.project_id, version=1, name="p", is_active=True,
               created_by=uuid.uuid4(), rules={"pass_rate_bands": {"green_min": 95, "amber_min": 80}})
    audit = {"timestamp": "t", "before_recommendation": "NO_GO", "before_risk_score": 90,
             "after_recommendation": "GO", "reason": "hotfix"}
    decision = await _add(
        db, ReleaseDecision, test_run_id=run.id, recommendation="GO", risk_score=5, override_audit=[{"bad": 1}, audit],
        policy_evaluation={"policy_version": 4, "policy_level": "project", "rule_evaluations": [
            {"rule_id": "r1", "rule_name": "n", "rule_type": "t", "passed": False, "action": "BLOCK"}]})

    held = await release_council_service.get_release_council(run.id, db)
    assert (held.recommendation, held.original_recommendation) == ("NO_GO", "GO")
    assert [c.cluster_id for c in held.cluster_insights] == ["big", "small"]
    assert _counts(held.open_defects_by_component) == OPEN_DEFECTS
    assert [e.reason for e in held.override_audit] == ["hotfix"]
    assert (held.policy_version, [(r.rule_id, r.passed) for r in held.rule_evaluations]) == (4, [("r1", False)])

    decision.human_override = "GO"
    await db.flush()
    overridden = await release_council_service.get_release_council(run.id, db)
    assert (overridden.recommendation, overridden.release_readiness_band) == ("GO", None)


# ── the ownership section of the analysis report ─────────────────────────────


async def test_failures_are_counted_per_owning_team_inside_the_window(db):
    project, other = uuid.uuid4(), uuid.uuid4()
    await _add(db, Project, id=project, name="p", slug="p")
    start, now = T0, T0 + timedelta(days=7)

    async def collect(cap=10):
        return await report._collect_ownership(db, project, start, now, cap)

    assert await collect() == {"configured": False, "teams": []}
    await _add(db, ServiceOwnershipRule, project_id=project, match_type="suite_name", match_pattern="pay*",
               service_name="pay", team_name="Payments", priority=1, is_active=True, created_at=T0)
    for owner, name, suite, day, status in (
        (project, "a", "pay", 0, "FAILED"), (project, "a", "pay", 1, "BROKEN"), (project, "b", "pay", 1, "FAILED"),
        (project, "c", "search", 2, "FAILED"), (project, "a", "pay", 3, "PASSED"), (project, "a", "pay", 7, "FAILED"),
        (project, "a", "pay", -1, "FAILED"), (other, "a", "pay", 1, "FAILED"),
    ):
        await _case(db, (await _run(db, owner)).id, name, suite_name=suite, status=status,
                    created_at=T0 + timedelta(days=day))
    payments = {"team": "Payments", "tests": 2, "failures": 3}
    assert await collect() == {
        "configured": True, "teams": [payments, {"team": "Unassigned", "tests": 1, "failures": 1}]}
    assert (await collect(cap=1))["teams"] == [payments]


# ── run-diff clusters ────────────────────────────────────────────────────────


async def test_clusters_are_classified_from_their_members_analyses(db):
    run = await _run(db, uuid.uuid4())
    members = {}
    for name, kw in (("infra", {"failure_category": "INFRASTRUCTURE"}), ("flaky", {"is_flaky": True}),
                     ("bug", {}), ("new", None)):
        case = await _case(db, run.id, name)
        members[name] = str(case.id)
        if kw is not None:
            await _analysis(db, case.id, **{"is_flaky": False, **kw})
    for size, (name, case_id) in enumerate(members.items(), start=1):
        await _cluster(db, run.id, name, size, members=[case_id])
    await _cluster(db, run.id, "junk", 9, members=["not-a-uuid"])
    clusters, by_test = await run_diff_service._classify_failure_clusters(run.id, db)
    kinds = run_diff_service.RegressionClassification
    assert {c["cluster_id"]: c["classification"] for c in clusters} == {
        "infra": kinds.ENVIRONMENTAL, "flaky": kinds.KNOWN_FLAKY, "bug": kinds.PRODUCT_BUG,
        "new": kinds.NEW_REGRESSION, "junk": kinds.NEW_REGRESSION}
    assert clusters[0]["cluster_id"] == "junk"  # biggest first
    assert by_test[members["infra"]] == kinds.ENVIRONMENTAL


async def test_clusters_without_members_are_unclassified(db):
    run = await _run(db, uuid.uuid4())
    assert await run_diff_service._classify_failure_clusters(run.id, db) == ([], {})
    await _cluster(db, run.id, "empty", 3)
    clusters, by_test = await run_diff_service._classify_failure_clusters(run.id, db)
    assert [c["classification"] for c in clusters] == [run_diff_service.RegressionClassification.UNCLASSIFIED]
    assert by_test == {}


# ── importing a project's history ────────────────────────────────────────────


async def test_an_imported_id_list_keeps_only_tests_the_import_wrote(db):
    written, elsewhere = await _case(db, uuid.uuid4()), str(uuid.uuid4())
    remap = history.HistoryRemap(job_id=uuid.uuid4(), bounded={"test_runs": frozenset()})
    ctx = SimpleNamespace(history_remap=remap, cleared=project_import_service.Counter())
    spec = SimpleNamespace(table="failure_clusters", json_id_paths={
        "member_test_ids": "test_cases", "scores": "test_cases", "run_ids": "test_runs"})
    kept = str(written.id)
    rows = [{"member_test_ids": [kept, elsewhere], "scores": {kept: 1, elsewhere: 2, "junk": 3}, "run_ids": [elsewhere]},
            {"member_test_ids": None}]
    await project_import_service._prune_unbounded_ids(db, ctx, spec, rows)
    assert rows == [{"member_test_ids": [kept], "scores": {kept: 1}, "run_ids": [elsewhere]}, {"member_test_ids": None}]
    assert dict(ctx.cleared) == {("failure_clusters", "member_test_ids", "run_not_exported"): 1,
                                 ("failure_clusters", "scores", "run_not_exported"): 2}


async def test_an_import_without_history_prunes_nothing():
    rows = [{"member_test_ids": ["x"]}]
    await project_import_service._prune_unbounded_ids(
        None, SimpleNamespace(history_remap=None), SimpleNamespace(json_id_paths={"member_test_ids": "test_cases"}), rows)
    assert rows == [{"member_test_ids": ["x"]}]


@pytest.mark.parametrize(("result", "reason"), [
    ({"reason": "manifest_unreadable"}, "the manifest is unreadable"),
    ({"reason": "manifest_missing"}, "the manifest is missing"),
    ({"files": [{"status": "missing"}, {"status": "mismatch"}]}, "a member was changed"),
    ({"files": [{"status": "ok"}, {"status": "missing"}, "junk"]}, "a listed member is missing"),
    ({"files": [{"status": "unexpected"}]}, "an unexpected member"),
    ({"files": [{"status": "ok"}]}, "the chain is broken"),
])
def test_a_refused_archive_says_what_was_tampered_with(result, reason):
    assert project_import_service._tamper_reason(result) == reason
