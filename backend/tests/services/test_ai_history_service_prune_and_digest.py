"""The AI history rows: what a write-time prune deletes, and what a digest reads.

``_prune_tests_after_insert`` permanently deletes answers, so the cases here are
the ones where a wrong delete is silent: the cap is the project's own, a version
cited by a published report survives, and unreadable citations delete nothing.
The digest half pins the scoping of clusters and the choice of verdict source.

Real SQL on in-memory SQLite; only MongoDB is a fake.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models.postgres import (
    AIAnalysis,
    AIAnalysisVersion,
    FailureCluster,
    ProjectRetentionPolicy,
    ReleaseDecision,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import ai_history_service as svc
from app.services.ai_history_service import AnalysisSnapshot

T0 = datetime(2026, 12, 1, 9, 0)
MODELS = (RunRow, CaseRow, AIAnalysis, AIAnalysisVersion, FailureCluster, ProjectRetentionPolicy, ReleaseDecision)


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
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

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
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _run(db, project_id, **kw) -> uuid.UUID:
    rid = uuid.uuid4()
    db.add(RunRow(id=rid, project_id=project_id, build_number=kw.pop("build", "42"), created_at=T0, **kw))
    await db.flush()
    return rid


async def _case(db, run_id, fingerprint="fp-1", status="FAILED", suite="checkout") -> uuid.UUID:
    cid = uuid.uuid4()
    db.add(CaseRow(id=cid, test_run_id=run_id, test_fingerprint=fingerprint, test_name=f"test {fingerprint}",
                   suite_name=suite, status=status, created_at=T0))
    await db.flush()
    return cid


async def _version(db, case_id, run_id, project_id, number, pipeline=None) -> None:
    db.add(AIAnalysisVersion(
        id=uuid.uuid4(), test_case_id=case_id, test_run_id=run_id, project_id=project_id,
        test_fingerprint="fp", version=number, trigger="pipeline", pipeline_run_id=pipeline,
        content_sha256=f"{number:064d}", is_flaky=False, backend_error_found=False, pod_issue_found=False,
        requires_human_review=False, provenance={}, created_at=T0 + timedelta(minutes=number),
    ))
    await db.flush()


async def _numbers(db, case_id) -> list[int]:
    rows = await db.execute(select(AIAnalysisVersion.version).where(AIAnalysisVersion.test_case_id == case_id))
    return sorted(rows.scalars())


class ReportStore:
    """``decision_reports`` with the two operators the citation query uses."""

    def __init__(self, docs=(), error: Exception | None = None):
        self.docs, self.error = list(docs), error

    def __getitem__(self, _name):
        return self

    def find(self, query, _projection):
        def matches(doc):
            for key, wanted in query.items():
                if isinstance(wanted, dict):
                    if doc.get(key) not in wanted["$in"]:
                        return False
                elif doc.get(key) != wanted:
                    return False
            return True

        rows, error = [d for d in self.docs if matches(d)], self.error

        class Cursor:
            async def to_list(self, length=None):
                if error:
                    raise error
                return rows

        return Cursor()


async def _seed_versions(db, count=5, *, cap=3, project_id=None):
    """One case with ``count`` versions, the last one just inserted."""
    project_id = project_id or uuid.uuid4()
    db.add(ProjectRetentionPolicy(id=uuid.uuid4(), project_id=project_id, ai_versions_per_test=cap))
    run_id = await _run(db, project_id)
    case_id = await _case(db, run_id)
    pipelines = [uuid.uuid4() for _ in range(count)]
    for number, pipeline in enumerate(pipelines, start=1):
        await _version(db, case_id, run_id, project_id, number, pipeline)
    return SimpleNamespace(
        project_id=project_id, run_id=run_id, case_id=case_id, pipelines=pipelines,
        latest={case_id: (count - 1, "x", count - 1)}, subjects={case_id: (run_id, project_id, "fp")},
    )


async def _prune(db, seeded, mongo):
    return await svc._prune_tests_after_insert(
        db, [seeded.case_id], latest=seeded.latest, subjects=seeded.subjects, mongo=mongo,
    )


# ── the write-time prune ─────────────────────────────────────────────────────


async def test_the_prune_keeps_the_first_the_newest_and_the_projects_cap(db):
    seeded = await _seed_versions(db, 5, cap=3)
    assert await _prune(db, seeded, ReportStore()) == 2
    assert await _numbers(db, seeded.case_id) == [1, 4, 5]


async def test_a_version_cited_by_a_published_report_of_the_run_survives(db):
    seeded = await _seed_versions(db, 5, cap=3)
    cited = {"test_run_id": str(seeded.run_id), "status": "published", "pipeline_run_id": str(seeded.pipelines[1])}
    assert await _prune(db, seeded, ReportStore([cited])) == 2
    assert await _numbers(db, seeded.case_id) == [1, 2, 5]


async def test_a_draft_report_protects_nothing(db):
    seeded = await _seed_versions(db, 5, cap=3)
    draft = {"test_run_id": str(seeded.run_id), "status": "draft", "pipeline_run_id": str(seeded.pipelines[1])}
    await _prune(db, seeded, ReportStore([draft]))
    assert await _numbers(db, seeded.case_id) == [1, 4, 5]


@pytest.mark.parametrize("mongo", [None, ReportStore(error=ConnectionError("mongo down"))])
async def test_unreadable_citations_delete_nothing(db, mongo):
    seeded = await _seed_versions(db, 5, cap=3)
    assert await _prune(db, seeded, mongo) == 0
    assert await _numbers(db, seeded.case_id) == [1, 2, 3, 4, 5]


async def test_exactly_the_cap_is_not_over_it(db):
    seeded = await _seed_versions(db, 3, cap=3)
    assert await _prune(db, seeded, ReportStore()) == 0
    assert await _numbers(db, seeded.case_id) == [1, 2, 3]


async def test_each_test_is_pruned_by_its_own_projects_cap(db):
    tight = await _seed_versions(db, 5, cap=2)
    roomy = await _seed_versions(db, 5, cap=4)
    bystander = await _seed_versions(db, 5, cap=1)
    deleted = await svc._prune_tests_after_insert(
        db, [tight.case_id, roomy.case_id],
        latest={**tight.latest, **roomy.latest}, subjects={**tight.subjects, **roomy.subjects}, mongo=ReportStore(),
    )
    assert deleted == 4
    assert await _numbers(db, tight.case_id) == [1, 5]
    assert await _numbers(db, roomy.case_id) == [1, 3, 4, 5]
    assert await _numbers(db, bystander.case_id) == [1, 2, 3, 4, 5]


async def test_a_database_error_while_pruning_is_reported_as_nothing_pruned(db, monkeypatch):
    seeded = await _seed_versions(db, 5, cap=3)
    monkeypatch.setattr(svc, "resolve_caps", AsyncMock(side_effect=OperationalError("x", {}, Exception("gone"))))
    assert await _prune(db, seeded, ReportStore()) == 0
    # The caller's transaction is still usable, and still holds every row.
    assert await _numbers(db, seeded.case_id) == [1, 2, 3, 4, 5]


# ── staging ──────────────────────────────────────────────────────────────────


def _snapshot(case_id, summary="Gateway timed out") -> AnalysisSnapshot:
    return svc.snapshot_from_analysis_dict(
        case_id, {"failure_category": "INFRASTRUCTURE", "confidence_score": 80, "root_cause_summary": summary},
        {"analysis_mode": "llm"},
    )


async def test_staging_versions_a_change_and_skips_an_identical_answer(db):
    project_id = uuid.uuid4()
    run_id = await _run(db, project_id)
    case_id = await _case(db, run_id)
    actor = uuid.uuid4()

    first = await svc.stage_analysis_version(db, _snapshot(case_id), trigger="correction", actor_user_id=actor)
    same = await svc.stage_analysis_version(db, _snapshot(case_id), trigger="correction", actor_user_id=actor)
    changed = await svc.stage_analysis_version(db, _snapshot(case_id, "Disk full"), trigger="correction")

    assert (first.staged, same.staged, same.skipped_identical, changed.staged) == (1, 0, 1, 1)
    rows = (await db.execute(select(AIAnalysisVersion).order_by(AIAnalysisVersion.version))).scalars().all()
    assert [(r.version, r.root_cause_summary, r.actor_user_id) for r in rows] == [
        (1, "Gateway timed out", actor), (2, "Disk full", None),
    ]
    # The scope comes from the run, never from the caller.
    assert {(r.project_id, r.test_run_id, r.test_fingerprint) for r in rows} == {(project_id, run_id, "fp-1")}


async def test_a_test_deleted_meanwhile_is_counted_failed_and_the_rest_is_kept(db):
    run_id = await _run(db, uuid.uuid4())
    case_id = await _case(db, run_id)
    result = await svc.stage_analysis_versions(
        db, [_snapshot(uuid.uuid4()), _snapshot(case_id)], trigger="correction",
    )
    assert (result.staged, result.failed) == (1, 1)
    assert await _numbers(db, case_id) == [1]


async def test_staging_leaves_the_transaction_to_the_caller(db):
    run_id = await _run(db, uuid.uuid4())
    case_id = await _case(db, run_id)
    await db.commit()
    await svc.stage_analysis_version(db, _snapshot(case_id), trigger="correction")
    await db.rollback()
    assert await _numbers(db, case_id) == []


# ── the verdict of a digest ──────────────────────────────────────────────────


async def _verdict(db, run_id, *, mongo=object(), pipeline=None):
    partial: list[str] = []
    result = await svc._resolve_verdict(db, mongo, run_id=run_id, pipeline_run_id=pipeline, partial=partial)
    return (*result, partial)


async def _decision(db, run_id, **kw):
    row = {"recommendation": "NO_GO", "risk_score": 80, "conditions_for_go": ["fix login", ""], **kw}
    db.add(ReleaseDecision(id=uuid.uuid4(), test_run_id=run_id, **row))
    await db.flush()


async def test_the_decision_report_outranks_the_release_decision_row(db, monkeypatch):
    run_id = await _run(db, uuid.uuid4())
    await _decision(db, run_id)
    report = {
        "report_id": "r-1", "report_version": 3,
        "decision_intelligence": {
            "release_decision": {"recommendation": "GO", "risk_score": 5},
            "proposed_actions": [
                {"title": "Resolve release condition", "rationale": "rerun the payment suite"},
                {"title": "Watch errors"}, "garbage", {},
            ],
        },
    }
    monkeypatch.setattr(svc, "load_latest_decision_report", AsyncMock(return_value=report))
    verdict, actions, source, ref, partial = await _verdict(db, run_id)
    assert (verdict["recommendation"], verdict["risk_score"], verdict["decision_report_version"]) == ("GO", 5, 3)
    assert actions == ["rerun the payment suite", "Watch errors"]
    assert (source, ref, partial) == ("decision_report", {"report_id": "r-1", "report_version": 3}, [])


async def test_a_report_without_a_recommendation_falls_back_but_is_still_referenced(db, monkeypatch):
    run_id = await _run(db, uuid.uuid4())
    await _decision(db, run_id)
    monkeypatch.setattr(svc, "load_latest_decision_report", AsyncMock(
        return_value={"report_id": "r-1", "report_version": 1, "decision_intelligence": None}))
    verdict, actions, source, ref, _ = await _verdict(db, run_id)
    assert (verdict["recommendation"], source, actions) == ("NO_GO", "release_decision", ["fix login"])
    assert ref == {"report_id": "r-1", "report_version": 1}


@pytest.mark.parametrize("mongo", [None, object()])
async def test_an_unreadable_report_store_is_declared_and_the_row_is_used(db, monkeypatch, mongo):
    run_id = await _run(db, uuid.uuid4())
    await _decision(db, run_id)
    monkeypatch.setattr(svc, "load_latest_decision_report", AsyncMock(side_effect=ConnectionError("down")))
    verdict, _, source, _, partial = await _verdict(db, run_id, mongo=mongo)
    assert (verdict["recommendation"], source, partial) == (
        "NO_GO", "release_decision", ["decision_report_unavailable"])


async def test_an_overridden_decision_shows_what_the_ai_said_and_that_it_was_overridden(db):
    run_id = await _run(db, uuid.uuid4())
    # original_risk_score 0 is a real score, not "missing".
    await _decision(db, run_id, recommendation="NO_GO", risk_score=90, original_recommendation="GO",
                    original_risk_score=0, human_override="known outage")
    verdict, *_ = await _verdict(db, run_id, mongo=None)
    assert (verdict["recommendation"], verdict["risk_score"], verdict["overridden"]) == ("GO", 0, True)


async def test_another_pipelines_decision_is_not_this_pipelines_verdict(db, monkeypatch):
    run_id = await _run(db, uuid.uuid4())
    mine, other = uuid.uuid4(), uuid.uuid4()
    await _decision(db, run_id, pipeline_run_id=other)
    monkeypatch.setattr(svc, "load_decision_report_for_pipeline", AsyncMock(return_value=None))
    verdict, actions, source, _, _ = await _verdict(db, run_id, pipeline=mine)
    assert (verdict["recommendation"], actions, source) == (None, [], None)
    verdict, *_ = await _verdict(db, run_id, pipeline=other)
    assert verdict["recommendation"] == "NO_GO"


# ── the digest ───────────────────────────────────────────────────────────────


async def _cluster(db, run_id, cluster_id, members, *, pipeline=None, at=T0):
    db.add(FailureCluster(id=uuid.uuid4(), test_run_id=run_id, pipeline_run_id=pipeline, cluster_id=cluster_id,
                          label=f"label {cluster_id}", size=len(members), member_test_ids=members, created_at=at))
    await db.flush()


async def test_the_live_digest_reads_only_this_run_and_its_newest_clusters(db):
    project_id = uuid.uuid4()
    run_id = await _run(db, project_id, total_tests=10, failed_tests=2, pass_rate=80.0, primary_suite_name="checkout")
    other_run = await _run(db, uuid.uuid4(), build="secret")
    mine = await _case(db, run_id, "fp-mine")
    foreign = await _case(db, other_run, "fp-foreign")
    for case_id, category in ((mine, "PRODUCT_BUG"), (foreign, "INFRASTRUCTURE")):
        db.add(AIAnalysis(id=uuid.uuid4(), test_case_id=case_id, failure_category=category, confidence_score=70,
                          created_at=T0))
    old, new = uuid.uuid4(), uuid.uuid4()
    await _cluster(db, run_id, "old", [str(mine)], pipeline=old)
    await _cluster(db, run_id, "new", [str(mine), str(foreign), "not-a-uuid"], pipeline=new, at=T0 + timedelta(hours=1))

    digest = await svc.build_digest(db, None, run_id=run_id)

    assert digest["run"]["project_id"] == str(project_id)
    assert digest["categories"] == {"PRODUCT_BUG": 1}
    assert [c["label"] for c in digest["clusters"]] == ["label new"]
    assert digest["clusters"][0]["member_fingerprints"] == ["fp-mine"]
    assert digest["provenance"]["partial"] == ["decision_report_unavailable"]
    assert digest["provenance"]["carried_over_tests"] is None


async def test_a_pipelines_digest_counts_the_answers_it_did_not_produce(db):
    project_id, pipeline = uuid.uuid4(), uuid.uuid4()
    run_id = await _run(db, project_id)
    for number, fingerprint in enumerate(("a", "b", "c")):
        case_id = await _case(db, run_id, fingerprint)
        db.add(AIAnalysis(id=uuid.uuid4(), test_case_id=case_id, failure_category="FLAKY", created_at=T0))
        await _version(db, case_id, run_id, project_id, 1, pipeline if number == 0 else uuid.uuid4())
    await _cluster(db, run_id, "mine", [], pipeline=pipeline)
    await _cluster(db, run_id, "later", [], pipeline=uuid.uuid4(), at=T0 + timedelta(hours=1))

    digest = await svc.build_digest(db, None, run_id=run_id, pipeline_run_id=pipeline)

    assert digest["analysed_tests"] == 3
    assert digest["provenance"]["carried_over_tests"] == 2
    assert [c["label"] for c in digest["clusters"]] == ["label mine"]


async def test_a_run_without_analysis_has_no_confidence_rather_than_zero(db):
    run_id = await _run(db, uuid.uuid4())
    digest = await svc.build_digest(db, None, run_id=run_id)
    assert digest["avg_confidence"] is None
    assert digest["clusters"] == []
    assert digest["verdict"]["recommendation"] is None


async def test_an_unknown_run_is_an_error_not_an_empty_digest(db):
    with pytest.raises(svc.AIHistoryRunNotFound):
        await svc.build_digest(db, None, run_id=uuid.uuid4())
