"""AI evaluation plans, online drift, signed evidence, run intelligence and AI versions, over real rows.

These decide whether an AI answer is trusted, so the cases are the ones that
would let a wrong answer through: another project's row, a tampered artifact, a
window with no data, and a store that is down.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    AIAnalysis,
    AIAnalysisVersion,
    AIEvalDataset,
    AIEvalItemOutput,
    AIEvalRun,
    EvidenceArtifact,
    FailureCluster,
    Project,
    Release,
    ReleaseDecision,
    ReleaseGateDecision,
    ReleaseGatePolicy,
    ReleaseOutcome,
    ReviewRequest,
    User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import ai_eval_runner as runner
from app.services import ai_history_read_service as versions
from app.services import evidence_artifact_service as evidence
from app.services import online_drift_service as drift
from app.services import run_intelligence_service as intelligence
from tests.fakes.fake_ai_history_store import FakeMongo

T0 = datetime(2026, 12, 1, 9, 0)
MODELS = (
    AgentInvocation, AgentPipelineRun, AgentStageResult, AIAnalysis, AIAnalysisVersion, AIEvalDataset, AIEvalItemOutput,
    AIEvalRun, EvidenceArtifact, FailureCluster, Project, Release, ReleaseDecision, ReleaseGateDecision, ReleaseGatePolicy,
    ReleaseOutcome, ReviewRequest, User, CaseRow, RunRow,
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


async def _case(db, run_id, **kw) -> CaseRow:
    return await _add(db, CaseRow, **{"test_run_id": run_id, "test_fingerprint": uuid.uuid4().hex, "test_name": "t",
                                      "status": "FAILED", "created_at": T0, **kw})


# ── what an evaluation run replays ───────────────────────────────────────────

AI_CONFIG = {"provider": "ollama", "model": "llama", "offline_mode": True, "timeout_seconds": 30}


@pytest.fixture
def limits(monkeypatch):
    monkeypatch.setattr(runner, "_effective_ai_config", AsyncMock(return_value=dict(AI_CONFIG)))
    monkeypatch.setattr(runner, "_llm_call_limit", AsyncMock(return_value=2))


def _candidate(tier="rules", **kw):
    return {"tier": tier, "offline_mode": True, "requested": {"tier": tier}, **kw}


async def _eval_run(db, *, project=None, items=4, active=True, **kw) -> AIEvalRun:
    if project is None:
        project = (await _add(db, Project, name="p", slug=uuid.uuid4().hex)).id
    dataset = await _add(db, AIEvalDataset, name="d", task_type="classification", is_active=active,
                         items=[{"input": n} for n in range(items)])
    return await _add(db, AIEvalRun, **{"dataset_id": dataset.id, "model_name": "m", "task_type": "classification",
                                        "project_id": project, "candidate": _candidate(), "total_items": items, **kw})


async def test_a_plan_replays_the_capped_items_and_skips_the_stored_ones(db, limits):
    run, other = await _eval_run(db, total_items=3), await _eval_run(db)
    for owner, item in ((run, 1), (other, 2)):
        await _add(db, AIEvalItemOutput, eval_run_id=owner.id, item_index=item, status="correct", expected={})
    plan = await runner.load_plan(db, run_id=run.id)
    assert ([i for i, _ in plan.items], plan.stored, plan.project_id) == ([0, 1, 2], {1}, run.project_id)
    assert (plan.budget.limit, plan.policy_context) == (3, None)


async def test_an_llm_plan_is_held_to_the_projects_call_budget(db, limits):
    candidate = _candidate("llm", provider="ollama", model="llama", prompt_version=runner.current_prompt_tag())
    run = await _eval_run(db, candidate=candidate)
    assert (await runner.load_plan(db, run_id=run.id)).budget.limit == 2
    changed = await _eval_run(db, candidate={**candidate, "model": "another-model"})
    assert await runner.load_plan(db, run_id=changed.id) == "candidate_changed"


async def test_a_plan_that_cannot_be_replayed_names_the_reason(db, limits):
    async def refusal(**kw):
        return await runner.load_plan(db, run_id=(await _eval_run(db, **kw)).id)

    assert await runner.load_plan(db, run_id=uuid.uuid4()) == "run_error"
    assert await refusal(active=False) == "dataset_missing"
    assert await refusal(project=uuid.uuid4()) == "project_missing"
    assert await refusal(candidate={"tier": "rules"}) == "run_error"


async def test_a_release_evaluation_uses_a_copy_of_the_projects_policy(db, limits):
    run = await _eval_run(db, task_type="release_decision")
    assert (await runner.load_plan(db, run_id=run.id)).policy_context.level == "hardcoded"
    _, stored = [await _add(db, ReleaseGatePolicy, project_id=project, version=version, name="p", rules={"min": [1]},
                            is_active=True, created_by=uuid.uuid4())
                 for project, version in ((uuid.uuid4(), 9), (run.project_id, 3))]
    context = (await runner.load_plan(db, run_id=run.id)).policy_context
    assert (context.level, context.version) == ("project", 3)
    context.policy.rules["min"].append(2)
    assert stored.rules == {"min": [1]}


# ── online drift ─────────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
LAST_WEEK, THIS_WEEK = NOW - timedelta(days=10), NOW - timedelta(days=3)


async def _reviews(db, project, at, state, count, reason=None, capability="cap"):
    for _ in range(count):
        await _add(db, ReviewRequest, project_id=project, subject_type="run", subject_id=uuid.uuid4().hex, state=state,
                   capability_id=capability, reviewed_at=at, reason_code=reason, ai_disclaimer_version="1")


async def _drift(db, project, task_type="classification"):
    result = await drift.evaluate_project_capability_drift(
        db, project_id=project, task_type=task_type, capability_id="cap", now=NOW)
    return result, {m["name"]: m for m in result["metrics"]}


async def test_reviewers_starting_to_reject_is_drift_in_that_project_only(db):
    mine, other = uuid.uuid4(), uuid.uuid4()
    await _reviews(db, mine, LAST_WEEK, "accepted", 20)
    await _reviews(db, mine, THIS_WEEK, "rejected", 20, "wrong_category")
    await _reviews(db, other, LAST_WEEK, "accepted", 20)
    await _reviews(db, other, THIS_WEEK, "accepted", 20)
    await _reviews(db, other, THIS_WEEK, "rejected", 20, capability="another")
    result, metrics = await _drift(db, mine)
    assert (result["drift"], result["measured"]) == (True, True)
    assert sorted(result["degrading_metrics"]) == ["review_accept_rate", "review_reason:wrong_category"]
    assert (metrics["review_accept_rate"]["current"]["rate"], metrics["review_accept_rate"]["previous"]["rate"]) == (0, 1)
    assert (await _drift(db, other))[0]["drift"] is False


async def test_each_review_belongs_to_exactly_one_window(db):
    project = uuid.uuid4()
    for days in (0, 7, 14, 15):  # the end is open; both starts are closed
        await _reviews(db, project, NOW - timedelta(days=days), "accepted", 1)
    await _reviews(db, project, THIS_WEEK, "pending_review", 5)
    _, metrics = await _drift(db, project)
    accept = metrics["review_accept_rate"]
    assert (accept["current"]["total"], accept["previous"]["total"]) == (1, 1)


async def test_no_evidence_is_unmeasured_not_stable(db):
    result, metrics = await _drift(db, uuid.uuid4())
    assert (result["measured"], result["drift"]) == (False, False)
    assert {m["direction"] for m in metrics.values()} == {"unmeasured"}
    assert metrics["eval_accuracy"]["current"]["rate"] is None
    assert "incident_after_go_rate" not in metrics


async def test_incidents_after_a_go_count_against_release_decisions(db):
    project = uuid.uuid4()
    for at, count, incident in ((LAST_WEEK, 20, False), (THIS_WEEK, 20, True)):
        for _ in range(count):
            release = await _add(db, Release, project_id=project, name="r")
            await _add(db, ReleaseGateDecision, release_id=release.id, verdict="GO", created_at=at)
            await _add(db, ReleaseOutcome, release_id=release.id, project_id=project, reason="r",
                       outcome_kind="incident", marked_at=at + timedelta(hours=1 if incident else -1))
    result, metrics = await _drift(db, project, "release_decision")
    rates = metrics["incident_after_go_rate"]
    assert (rates["previous"]["rate"], rates["current"]["rate"]) == (0, 1)
    assert result["degrading_metrics"] == ["incident_after_go_rate"]


async def _evaluated(db, at, correct, total, **kw):
    await _add(db, AIEvalRun, dataset_id=uuid.uuid4(), model_name="m", task_type="classification", evaluated_at=at,
               correct_items=correct, total_items=total, **kw)


async def test_a_falling_evaluation_accuracy_is_drift(db):
    await _evaluated(db, LAST_WEEK, 50, 50, status="completed")
    await _evaluated(db, THIS_WEEK, 10, 50, status="completed")
    assert (await _drift(db, uuid.uuid4()))[0]["degrading_metrics"] == ["eval_accuracy"]


@pytest.mark.xfail(strict=True, reason=(
    "_eval_counts sums every ai_eval_runs row: a candidate replay still queued (total_items set, 0 correct) "
    "reads as all wrong and reports drift"))
async def test_a_queued_evaluation_is_not_counted_as_wrong_answers(db):
    await _evaluated(db, LAST_WEEK, 50, 50, status="completed")
    await _evaluated(db, THIS_WEEK, 50, 50, status="completed")
    await _evaluated(db, THIS_WEEK, 0, 50, status="queued", metric_kind="replay")
    assert (await _drift(db, uuid.uuid4()))[0]["drift"] is False


# ── signed evidence ──────────────────────────────────────────────────────────


@pytest.fixture
async def scope(db, factory, monkeypatch):
    """One project-owned pipeline with a test, and the capture reading the same database."""
    monkeypatch.setattr(evidence, "AsyncSessionLocal", factory)
    monkeypatch.setattr(evidence.settings, "APP_SECRET_KEY", "k" * 40)
    await db.execute(text("CREATE UNIQUE INDEX ux_evidence_idempotency ON evidence_artifacts (idempotency_key)"))
    run = await _run(db, uuid.uuid4())
    pipeline = await _add(db, AgentPipelineRun, test_run_id=run.id)
    case = await _case(db, run.id)
    await db.commit()
    return {"project_id": str(run.project_id), "test_run_id": str(run.id), "pipeline_run_id": str(pipeline.id),
            "case": str(case.id)}


def _observed(scope, excerpt="assertion failed", *, case=None, **ids):
    """The state after a tool observation, attested for ``scope`` (``ids`` replaces its identity)."""
    ids, case = {**scope, **ids}, case or scope["case"]
    reference = {"source": "fetch_allure_stacktrace", "kind": "tool_observation", "excerpt": excerpt}
    reference["producer_attestation"] = evidence.tool_observation_attestation(
        project_id=ids["project_id"], run_id=ids["test_run_id"], pipeline_id=ids["pipeline_run_id"],
        test_case_id=case, **reference)
    return {k: ids[k] for k in ("project_id", "test_run_id", "pipeline_run_id")} | {
        "analyses": {case: {"evidence_references": [reference]}}}


async def _stored(db) -> int:
    stored = (await db.execute(select(func.count()).select_from(EvidenceArtifact))).scalar()
    await db.rollback()  # the one shared connection must be free for the next capture
    return stored


def _bundle(scope, references, **ids):
    return {**{k: scope[k] for k in ("project_id", "test_run_id", "pipeline_run_id")}, "evidence_refs": references, **ids}


async def test_captured_evidence_is_stored_once_and_verifies(db, scope):
    first, errors = await evidence.capture_authorized_evidence_artifacts(_observed(scope))
    again, _ = await evidence.capture_authorized_evidence_artifacts(_observed(scope))
    assert (errors, [r["artifact_id"] for r in again]) == ([], [r["artifact_id"] for r in first])
    assert await _stored(db) == 1
    verified = await evidence.verify_bundle_evidence_artifacts(_bundle(scope, first))
    assert verified == {"status": "passed", "failures": [], "verified_count": 1}


async def test_evidence_of_another_project_run_or_test_is_refused_and_not_stored(db, scope):
    stranger = str((await _case(db, (await _run(db, uuid.uuid4())).id)).id)
    await db.commit()
    for state in (_observed(scope, project_id=str(uuid.uuid4())), _observed(scope, pipeline_run_id=str(uuid.uuid4())),
                  _observed(scope, case=stranger)):
        with pytest.raises(evidence.EvidenceAuthorizationError):
            await evidence.capture_authorized_evidence_artifacts(state)
    assert await _stored(db) == 0


async def test_malformed_references_are_reported_and_the_good_one_is_kept(scope, monkeypatch):
    state = _observed(scope)
    good = state["analyses"][scope["case"]]["evidence_references"][0]
    state["analyses"][scope["case"]]["evidence_references"] = ["junk", {**good, "source": "made_up_tool"}, good]
    state["analyses"]["not-a-uuid"] = {"evidence_references": [good]}
    state["analyses"][str(uuid.uuid4())] = {"evidence_references": "junk"}
    kept, errors = await evidence.capture_authorized_evidence_artifacts(state)
    assert len(kept) == 1
    assert errors == ["evidence_producer_unverified", "evidence_reference_collection_invalid",
                      "evidence_reference_invalid", "evidence_test_identity_invalid"]
    monkeypatch.setattr(evidence, "MAX_CAPTURE_SCAN", 2)
    state["analyses"] = {scope["case"]: state["analyses"][scope["case"]]}
    assert await evidence.capture_authorized_evidence_artifacts(state) == (
        [], ["evidence_capture_scan_limit_reached", "evidence_producer_unverified", "evidence_reference_invalid"])


async def test_evidence_above_the_limit_is_cut_and_reported(scope, monkeypatch):
    state = _observed(scope)
    references = state["analyses"][scope["case"]]["evidence_references"]
    references += _observed(scope, "another failure")["analyses"][scope["case"]]["evidence_references"]
    monkeypatch.setattr(evidence, "MAX_CAPTURED_ARTIFACTS", 1)
    kept, errors = await evidence.capture_authorized_evidence_artifacts(state)
    assert ([r["excerpt"] for r in kept], errors) == (["assertion failed"], ["evidence_artifact_limit_reached"])


async def test_a_bundle_fails_when_an_artifact_is_foreign_repeated_or_altered(db, scope):
    [reference], _ = await evidence.capture_authorized_evidence_artifacts(_observed(scope))

    async def failures(*references, **ids):
        result = await evidence.verify_bundle_evidence_artifacts(_bundle(scope, list(references), **ids))
        assert result["status"] == ("failed" if result["failures"] else "passed")
        return result["failures"]

    assert await failures() == []
    assert await failures(reference, project_id=str(uuid.uuid4())) == ["artifact_unresolved"]
    assert await failures(reference, project_id="junk") == ["artifact_reference_identity_invalid"]
    assert await failures("junk") == ["artifact_reference_identity_invalid"]
    assert await failures(reference, reference) == ["artifact_reference_duplicate"]
    assert await failures({**reference, "evidence_id": "0" * 64}) == ["artifact_integrity_mismatch"]
    assert await failures({**reference, "excerpt": "all good"}) == ["artifact_integrity_mismatch"]
    assert (await evidence.verify_bundle_evidence_artifacts(_bundle(scope, {"a": 1})))["failures"] == [
        "artifact_reference_set_invalid"]
    await db.execute(update(EvidenceArtifact).values(content_sha256="0" * 64))
    await db.commit()
    assert await failures(reference) == ["artifact_integrity_mismatch"]
    await db.execute(update(EvidenceArtifact).values(
        summary_excerpt="all good", content_sha256=reference["checksum_sha256"]))
    await db.commit()
    assert await failures(reference) == ["artifact_integrity_mismatch"]
    assert await failures({**reference, "excerpt": "all good"}) == ["artifact_integrity_mismatch"]


# ── run intelligence: the summary document ───────────────────────────────────


async def _intelligence(db, monkeypatch, mongo, *, published=None, report_version=None):
    run = await _run(db, uuid.uuid4(), total_tests=1, passed_tests=1)
    if not mongo.fail:
        mongo["run_summaries"].docs.append(
            {"test_run_id": str(run.id), "executive_summary": "summary", "decision_intelligence": {"verdict": "stale"}})
    monkeypatch.setattr(intelligence, "load_decision_report", AsyncMock(return_value=published))
    return await intelligence.get_run_intelligence(run.id, db, mongo, report_version=report_version)


async def test_a_summary_store_outage_is_named_and_the_run_is_still_shown(db, monkeypatch):
    mongo = FakeMongo()
    mongo.fail = True
    result = await _intelligence(db, monkeypatch, mongo)
    assert (result["partial_errors"], result["structured_summary"]) == (["summary_unavailable"], None)
    assert result["run"]["total_tests"] == 1
    assert result["intelligence_available"] is False


async def test_the_published_report_replaces_the_lagging_summary(db, monkeypatch):
    published = {"report_id": "r", "report_version": 2, "pipeline_run_id": "p",
                 "evidence_bundle_sha256": "sha", "decision_intelligence": {"verdict": "published"}}
    latest = await _intelligence(db, monkeypatch, FakeMongo(), published=published)
    assert latest["partial_errors"] is None
    assert latest["structured_summary"]["decision_intelligence"] == {"verdict": "published"}
    assert latest["structured_summary"]["executive_summary"] == "summary"
    assert latest["structured_summary"]["decision_report"]["report_version"] == 2
    assert "_decision_report_pipeline_run_id" not in latest
    pinned = await _intelligence(db, monkeypatch, FakeMongo(), published=published, report_version=2)
    assert (pinned["_decision_report_pipeline_run_id"], pinned["_decision_report_evidence_bundle_sha256"]) == ("p", "sha")


async def test_a_report_version_that_does_not_exist_is_an_error_not_an_empty_page(db, monkeypatch):
    with pytest.raises(ValueError, match="decision_report_version_not_found"):
        await _intelligence(db, monkeypatch, FakeMongo(), report_version=7)
    with pytest.raises(ValueError, match="decision_report_version_invalid"):
        await _intelligence(db, monkeypatch, FakeMongo(), report_version=0)


# ── stored AI versions ───────────────────────────────────────────────────────


async def test_a_tests_versions_are_newest_first_with_the_person_who_edited(db):
    run = await _run(db, uuid.uuid4())
    case, other = await _case(db, run.id, test_name="pays"), await _case(db, run.id)
    ann = await _add(db, User, email="ann@example.com", username="ann", hashed_password="not-a-hash")
    for owner, version, actor in ((case, 1, None), (case, 2, ann.id), (case, 3, None), (other, 9, None)):
        await _add(db, AIAnalysisVersion, test_case_id=owner.id, test_run_id=run.id, project_id=run.project_id,
                   test_fingerprint="fp", version=version, trigger="edit", content_sha256="0" * 64, actor_user_id=actor)

    async def read(**kw):
        return await versions.list_test_versions(db, **{"run_id": run.id, "test_id": case.id, **kw})

    page = await read(limit=2)
    assert ([v["version"] for v in page["versions"]], page["total"], page["current"]) == ([3, 2], 3, None)
    assert [v["actor"] for v in page["versions"]] == [None, {"user_id": str(ann.id), "name": "ann"}]
    await _add(db, AIAnalysis, test_case_id=case.id, failure_category="FLAKY", created_at=T0)
    current = (await read())["current"]
    assert (current["version"], current["trigger"], current["failure_category"]) == (3, "current", "FLAKY")
    assert await read(run_id=uuid.uuid4()) is None


async def test_a_version_page_says_whether_it_is_the_latest(db):
    run, mongo, ids = await _run(db, uuid.uuid4()), FakeMongo(), {}
    for version in (1, 2):
        ids[version] = str(uuid.uuid4())
        mongo[versions.Collections.AI_RUN_VERSIONS].docs.append({
            "version_id": ids[version], "test_run_id": str(run.id), "kind": "digest", "version": version,
            "trigger": "pipeline", "payload": {"n": version}, "created_at": T0, "generated_at": T0})
    pages = {v: await versions.get_version_detail(db, mongo, run=run, version_id=ids[v]) for v in ids}
    assert {v: (p["version"], p["is_latest"], p["payload"]) for v, p in pages.items()} == {
        1: (1, False, {"n": 1}), 2: (2, True, {"n": 2})}
    with pytest.raises(versions.AIVersionNotFound):
        await versions.get_version_detail(db, mongo, run=await _run(db, uuid.uuid4()), version_id=ids[1])


@pytest.mark.parametrize(("diff", "sentence"), [
    ({"verdict": {"changed": True, "from": "GO", "to": "NO_GO"}}, "verdict GO -> NO_GO"),
    ({"verdict": {"changed": True, "to": "GO"}}, "verdict unknown -> GO"),
    ({"verdict": {"to": "GO"}, "provenance": {"engine_only": True}},
     "verdict GO (unchanged), only the analysis engine changed"),
    ({"clusters": {"counts": {"added": 2, "removed": 1}},
      "tests": {"counts": {"material_changed": 3, "added": 4, "removed": 5}}},
     "2 new root cause(s), 1 resolved, 3 test(s) changed category, confidence or flakiness, "
     "4 new failing test(s), 5 resolved test(s)"),
    ({"tests": {"counts": {"removed": 5}}}, "5 resolved test(s)"),
    ({}, "root-cause wording changed"),
])
def test_the_sentence_names_every_change(diff, sentence):
    assert versions.deterministic_sentence({"has_changes": True, **diff}) == (
        f"Compared with the baseline run: {sentence}.")
