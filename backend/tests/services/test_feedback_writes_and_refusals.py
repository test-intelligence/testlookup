"""What feedback writes, and what it refuses: decision reports, corrected verdicts, Jira closes, model promotion.

Feedback becomes training data, so a refused submission must leave no row, one opinion must be one row, and a
corrected verdict must leave the cache that would serve it to the next similar test.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from langchain_core.language_models import FakeListChatModel
from sqlalchemy import delete, select

from app.models.postgres import AIAnalysis, AIFeedback, DecisionReportFeedback, Defect, FeedbackRating, ModelVersion
from app.models.postgres import TestCase as CaseRow
from app.services import agent, feedback_service, semantic_cache
from tests.integration_world_fakes import add_project, add_run, open_world

HASH = "a" * 64


@pytest.fixture
async def maker():
    async with open_world() as sessions:
        yield sessions


async def rows(maker, model, *where):
    async with maker() as db:
        return list((await db.execute(select(model).where(*where))).scalars().all())


# ── A published report ───────────────────────────────────────────────────


class Reports:
    """``find_one`` over a list, matching every field asked for."""

    def __init__(self, *documents: dict) -> None:
        self.documents = documents

    def __getitem__(self, _collection):
        return self

    async def find_one(self, query, _projection=None):
        return next((d for d in self.documents if all(d.get(k) == v for k, v in query.items())), None)


def report(project, run, **changes) -> dict:
    claim = {"claim_id": "claim-1", "kind": "fact", "evidence": [{"id": f"e{n}"} for n in range(1, 8)]}
    return {
        "project_id": str(project), "test_run_id": str(run), "report_id": "report-1", "report_version": 2,
        "status": "published", "evidence_bundle_sha256": HASH, "decision_intelligence": {"claims": [claim]},
        **changes,
    }


def opinion(**changes) -> SimpleNamespace:
    return SimpleNamespace(**{
        "report_version": 2, "feedback_kind": "utility", "utility_rating": "useful", "idempotency_key": "retry-1",
        **changes,
    })


def correction(**changes) -> SimpleNamespace:
    return opinion(**{
        "feedback_kind": "claim_correction", "utility_rating": None, "claim_id": "claim-1",
        "correction_type": "cause", "corrected_value": "a full disk", "reason": "df shows 100%",
        "evidence_ids": ["e1"], **changes,
    })


async def give(maker, reports, run, body, *, user=None, report_id="report-1") -> dict:
    async with maker() as db:
        result = await feedback_service.submit_decision_report_feedback(
            db, reports, run_id=run, report_id=report_id, body=body,
            current_user=SimpleNamespace(id=user or uuid.UUID(int=7)),
        )
        await db.commit()
        return result


async def refused(maker, reports, run, body, **options) -> HTTPException:
    with pytest.raises(HTTPException) as caught:
        await give(maker, reports, run, body, **options)
    return caught.value


@pytest.mark.parametrize("stored", [
    {"status": "draft"}, {"report_version": 3}, {"report_id": "report-9"}, {"project_id": "another project"},
], ids=lambda change: next(iter(change)))
async def test_only_the_exact_published_version_in_the_runs_own_project_takes_feedback(maker, stored):
    project = await add_project(maker)
    run = await add_run(maker, project)

    error = await refused(maker, Reports(report(project, run, **stored)), run, opinion())

    assert error.status_code == 404 and "DecisionReport" in error.detail
    assert await rows(maker, DecisionReportFeedback) == []


async def test_a_run_that_is_gone_takes_no_feedback(maker):
    project, run = uuid.uuid4(), uuid.uuid4()

    error = await refused(maker, Reports(report(project, run)), run, opinion())

    assert (error.status_code, error.detail) == (404, "Test run not found")


async def test_a_report_with_no_whole_fingerprint_cannot_be_judged(maker):
    """The row must name the evidence it judged; without the hash it would name nothing."""
    project = await add_project(maker)
    run = await add_run(maker, project)

    for partial in (None, "", "a" * 63):
        error = await refused(maker, Reports(report(project, run, evidence_bundle_sha256=partial)), run, opinion())
        assert error.status_code == 409
    assert await rows(maker, DecisionReportFeedback) == []

    older_shape = report(project, run, evidence_bundle_sha256=None,
                         decision_intelligence={"evidence_bundle_sha256": "b" * 64})
    assert (await give(maker, Reports(older_shape), run, opinion()))["status"] == "recorded"
    assert [row.report_evidence_sha256 for row in await rows(maker, DecisionReportFeedback)] == ["b" * 64]


async def test_a_retried_submission_is_one_row_and_its_key_belongs_to_one_report(maker):
    project = await add_project(maker)
    run = await add_run(maker, project)
    reports = Reports(report(project, run), report(project, run, report_id="report-2"))

    first = await give(maker, reports, run, opinion())
    again = await give(maker, reports, run, opinion(utility_rating="not_useful"))
    error = await refused(maker, reports, run, opinion(), report_id="report-2")
    colleague = await give(maker, reports, run, opinion(), user=uuid.UUID(int=8))

    assert (again["status"], again["feedback_id"]) == ("already_recorded", first["feedback_id"])
    assert error.status_code == 409
    assert colleague["status"] == "recorded", "one person's key blocked another person"
    stored = await rows(maker, DecisionReportFeedback)
    assert sorted((row.user_id.int, row.utility_rating) for row in stored) == [(7, "useful"), (8, "useful")]


@pytest.mark.parametrize("body", [
    opinion(utility_rating=None),
    opinion(utility_rating="brilliant"),
    opinion(claim_id="claim-1"),
    opinion(corrected_value=False),
    opinion(evidence_ids=["e1"]),
    correction(claim_id=None),
    correction(correction_type="colour"),
    correction(reason="   "),
    correction(evidence_ids=[]),
    correction(evidence_ids=["e1", "e2", "e3", "e4", "e5", "e6"]),
    correction(corrected_value="  "),
    correction(corrected_value={"cause": "disk"}),
    correction(claim_id="claim-of-another-report"),
    opinion(feedback_kind="applause"),
], ids=["no rating", "unknown rating", "rating with a claim", "rating with a value", "rating with evidence",
        "no claim", "unknown correction", "blank reason", "no evidence", "six pieces of evidence", "blank value",
        "a value that is not text", "a claim the report does not make", "unknown kind"])
async def test_incomplete_feedback_is_refused_and_writes_nothing(maker, body):
    project = await add_project(maker)
    run = await add_run(maker, project)

    assert (await refused(maker, Reports(report(project, run)), run, body)).status_code == 422
    assert await rows(maker, DecisionReportFeedback) == []


async def test_a_correction_may_cite_five_pieces_and_keeps_a_false_value_and_no_personal_data(maker):
    project = await add_project(maker)
    run = await add_run(maker, project)

    await give(maker, Reports(report(project, run)), run, correction(
        evidence_ids=["e1", "e2", "e3", "e4", "e5"], correction_type="flaky", corrected_value=False,
        reason="ask jane.doe@example.com, she saw it",
    ))

    [row] = await rows(maker, DecisionReportFeedback)
    assert [ref["id"] for ref in row.evidence_refs] == ["e1", "e2", "e3", "e4", "e5"]
    assert row.corrected_value == {"value": False} and row.claim_kind == "fact"
    assert "jane.doe@example.com" not in row.reason and "she saw it" in row.reason


# ── A corrected verdict leaves the similarity cache ──────────────────────


class Collection:
    def __init__(self) -> None:
        self.documents: dict[str, str] = {}

    def upsert(self, ids, documents, metadatas):
        self.documents.update(zip(ids, documents))

    def delete(self, ids):
        for one in ids:
            self.documents.pop(one, None)

    def count(self):
        return len(self.documents)


@pytest.fixture
def similar(monkeypatch):
    """One similarity collection per project."""
    collections: dict[str, Collection] = {}

    async def collection_for(project_id=None):
        return collections.setdefault(str(project_id), Collection())

    monkeypatch.setattr(semantic_cache, "_get_or_create_collection", collection_for)
    return collections


@pytest.fixture
def triaged(maker, similar, monkeypatch):
    """Triage one failed test with a scripted model, then store its verdict: ``(project, analysis id)``."""
    answer = json.dumps({
        "root_cause_summary": "slow", "failure_category": "FLAKY", "confidence_score": 82, "is_flaky": True,
        "backend_error_found": False, "pod_issue_found": False, "recommended_actions": ["retry"],
        "role_actions": {}, "evidence_references": [],
    })

    async def nothing(*_args, **_kwargs):
        return None

    async def model(**_options):
        return FakeListChatModel(responses=[f"Thought: I now know\nFinal Answer: {answer}"])

    async def gate(score):
        return {"passed": True, "threshold": 70, "score": score}

    monkeypatch.setattr(agent, "get_llm", model)
    monkeypatch.setattr(agent, "_get_tools", list)
    monkeypatch.setattr(agent, "_emit_event", nothing)
    monkeypatch.setattr(agent, "_store_audit_trail", nothing)
    monkeypatch.setattr(agent, "_check_analysis_cache", nothing)
    monkeypatch.setattr(agent, "_store_analysis_cache", nothing)
    monkeypatch.setattr("app.services.semantic_cache.semantic_cache_lookup", nothing)
    monkeypatch.setattr("app.services.confidence_gate.check_confidence", gate)

    async def run(error: str):
        project = await add_project(maker)
        run_id = await add_run(maker, project, {"fp": ("FAILED", error)})
        [case] = await rows(maker, CaseRow, CaseRow.test_run_id == run_id)
        verdict = await agent.run_triage_agent(
            test_case_id=str(case.id), test_name=case.test_name, error_message=error, project_id=str(project),
            skip_fast_classifier=True,
        )
        analysis_id = uuid.uuid4()
        async with maker() as db:
            db.add(AIAnalysis(id=analysis_id, test_case_id=case.id, failure_category=verdict["failure_category"]))
            await db.commit()
        return project, analysis_id

    return run


WRONG = SimpleNamespace(rating=FeedbackRating.INCORRECT, corrected_category="PRODUCT_BUG")


@pytest.mark.parametrize("error", [
    "TimeoutError: checkout took 31s",
    pytest.param("AssertionError: login failed for user: alice", marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
        "product bug: feedback_service._invalidate_analysis_cache_for looks the entry up by the stored error text, "
        "but triage cached it under its cleaned text, so the wrong verdict stays and is served to similar tests"))),
], ids=["plain text", "text that triage cleans first"])
async def test_a_corrected_verdict_is_no_longer_offered_to_similar_tests(maker, similar, triaged, error):
    ours, analysis = await triaged(error)
    theirs, _ = await triaged(error)
    assert len(similar[str(ours)].documents) == len(similar[str(theirs)].documents) == 1

    async with maker() as db:
        await feedback_service.evict_corrected_analysis_cache(db, analysis, WRONG)

    assert similar[str(ours)].documents == {}
    assert len(similar[str(theirs)].documents) == 1, "a correction in one project emptied another project's cache"


async def test_a_correction_whose_test_is_gone_evicts_nothing_and_does_not_fail(maker, similar, triaged):
    project, analysis = await triaged("TimeoutError: checkout took 31s")
    async with maker() as db:
        await db.execute(delete(CaseRow))
        await db.commit()

    async with maker() as db:
        await feedback_service.evict_corrected_analysis_cache(db, analysis, WRONG)
        await feedback_service.evict_corrected_analysis_cache(db, uuid.uuid4(), WRONG)

    assert len(similar[str(project)].documents) == 1


# ── Jira closes the ticket ───────────────────────────────────────────────


def jira(key="QA-1", *, status="Done", resolution=None, **extra) -> dict:
    fields = {"status": {"name": status}, "resolution": {"name": resolution} if resolution else None}
    return {"issue": {"key": key, "fields": fields}, **extra}


async def deliver(maker, payload) -> dict:
    async with maker() as db:
        result = await feedback_service.jira_resolution_webhook(db, payload)
        await db.commit()
        return result


@pytest.fixture
async def ticket(maker):
    """Two defects on QA-1 (only the second has an analysed test), one on QA-2 and one with a blank key."""
    project = await add_project(maker)
    run = await add_run(maker, project, {"fp": ("FAILED", "boom")})
    [case] = await rows(maker, CaseRow)
    analysis, ids = uuid.uuid4(), [uuid.uuid4() for _ in range(4)]
    async with maker() as db:
        db.add(AIAnalysis(id=analysis, test_case_id=case.id, failure_category="PRODUCT_BUG"))
        db.add_all([
            Defect(id=ids[0], project_id=project, jira_ticket_id="QA-1", resolution_status="OPEN"),
            Defect(id=ids[1], project_id=project, jira_ticket_id="QA-1", resolution_status="OPEN",
                   test_case_id=case.id),
            Defect(id=ids[2], project_id=project, jira_ticket_id="QA-2", resolution_status="OPEN"),
            Defect(id=ids[3], project_id=project, jira_ticket_id="", resolution_status="OPEN"),
        ])
        await db.commit()
    return SimpleNamespace(run=run, case=case.id, analysis=analysis, ids=ids)


async def status_of(maker) -> dict:
    return {row.id: (row.resolution_status, row.resolved_at is not None) for row in await rows(maker, Defect)}


async def test_a_done_ticket_closes_every_linked_defect_and_confirms_the_analysis(maker, ticket):
    result = await deliver(maker, jira(status="Done"))

    assert set(result["defect_ids"]) == {str(ticket.ids[0]), str(ticket.ids[1])}
    assert await status_of(maker) == {
        ticket.ids[0]: ("RESOLVED", True), ticket.ids[1]: ("RESOLVED", True),
        ticket.ids[2]: ("OPEN", False), ticket.ids[3]: ("OPEN", False),
    }
    [label] = await rows(maker, AIFeedback)
    assert (label.analysis_id, label.test_case_id) == (ticket.analysis, ticket.case)
    assert (label.rating, label.source, label.exported) == ("correct", "jira_resolved", False)


async def test_a_ticket_closed_as_not_a_bug_counts_against_the_analysis(maker, ticket):
    await deliver(maker, jira(status="Done", resolution="Won't Fix"))

    assert (await status_of(maker))[ticket.ids[1]] == ("INVALID", True)
    [label] = await rows(maker, AIFeedback)
    assert (label.rating, label.source) == ("incorrect", "jira_invalid")


async def test_a_close_without_an_analysis_teaches_nothing(maker, ticket):
    result = await deliver(maker, jira("QA-2"))

    assert "no analysis found" in result["message"]
    assert (await status_of(maker))[ticket.ids[2]] == ("RESOLVED", True)
    assert await rows(maker, AIFeedback) == []


@pytest.mark.parametrize("payload", [
    jira(status="In Progress"), jira("QA-404"), jira(""), {"issue": None}, {"issue": ["QA-1"]},
], ids=["still open", "unknown ticket", "no key", "no issue", "an issue that is a list"])
async def test_a_delivery_that_closes_nothing_changes_nothing(maker, ticket, payload):
    assert "defect_id" not in await deliver(maker, payload)
    assert {state for state, _ in (await status_of(maker)).values()} == {"OPEN"}
    assert await rows(maker, AIFeedback) == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: feedback_service.jira_resolution_webhook adds a label on every delivery for a closed ticket, so "
    "each later edit in Jira is exported as one more training example"))
async def test_editing_a_closed_ticket_is_not_a_second_opinion(maker, ticket):
    """Jira sends ``issue_updated`` for a comment or a label too; the ticket is still Done."""
    await deliver(maker, jira(status="Done"))
    await deliver(maker, jira(status="Done", comment={"body": "released in 4.2"}))

    assert len(await rows(maker, AIFeedback)) == 1


# ── Training ─────────────────────────────────────────────────────────────


async def test_only_a_known_track_can_be_fine_tuned(monkeypatch):
    queued = []
    task = SimpleNamespace(apply_async=lambda **options: queued.append(options) or SimpleNamespace(id="t-1"))
    monkeypatch.setattr("app.worker.training_tasks.run_finetune_pipeline", task)

    with pytest.raises(HTTPException) as caught:
        feedback_service.trigger_finetune("vision")
    assert caught.value.status_code == 400 and queued == []

    assert feedback_service.trigger_finetune("reasoning")["task_id"] == "t-1"
    assert queued == [{"kwargs": {"track": "reasoning"}, "queue": "default"}]


@pytest.fixture
def registry(monkeypatch):
    live: dict[str, str] = {}

    async def promote(track, model_name, metrics):
        live[track] = model_name

    monkeypatch.setattr("app.services.model_registry.ModelRegistry.promote", promote)
    return live


async def promote(maker, name, track="classifier"):
    async with maker() as db:
        body = SimpleNamespace(track=track, model_name=name, eval_accuracy=0.91, baseline_accuracy=0.88)
        await feedback_service.promote_model(db, body, "ollama")
        await db.commit()


async def test_a_promoted_model_is_live_and_in_the_version_history(maker, registry):
    await promote(maker, "triage-v3")

    assert registry == {"classifier": "triage-v3"}
    [version] = await rows(maker, ModelVersion)
    assert (version.model_name, version.track, version.status) == ("triage-v3", "classifier", "active")
    assert (version.eval_accuracy, version.baseline_accuracy) == (0.91, 0.88) and version.promoted_at


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: feedback_service.promote_model never retires the version it replaces, so the AI evaluation page "
    "shows two active models for one track"))
async def test_a_manual_promotion_retires_the_version_it_replaces(maker, registry):
    """The training pipeline retires it (``training_tasks._run_pipeline``); only one model can be live."""
    await promote(maker, "triage-v3")
    await promote(maker, "embed-v1", track="embedding")
    await promote(maker, "triage-v4")

    active = await rows(maker, ModelVersion, ModelVersion.status == "active")
    assert sorted(version.model_name for version in active) == ["embed-v1", "triage-v4"]
