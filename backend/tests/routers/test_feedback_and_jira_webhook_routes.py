"""``/api/v1/feedback``: Jira's signed deliveries, a person's opinion of an analysis, and which model is live."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.models.postgres import (
    AIAnalysis,
    AIAnalysisVersion,
    AIFeedback,
    DecisionReportFeedback,
    Defect,
    ModelVersion,
    ProjectMember,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from app.services import feedback_service, mcp_write_approval_service as approvals
from app.services.model_registry import ModelRegistry
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

FEEDBACK, WEBHOOK, PROMOTE = "/api/v1/feedback", "/api/v1/feedback/jira-webhook", "/api/v1/training/promote"
SHARED = "a phrase only Jira and this deployment know"
WRONG = {"rating": "incorrect", "corrected_category": "INFRASTRUCTURE"}


@pytest.fixture
async def sessions():
    async with database(
        RunRow, CaseRow, AIAnalysis, AIAnalysisVersion, AIFeedback, Defect, DecisionReportFeedback, ModelVersion,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: None)
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture(autouse=True)
def refreshed(monkeypatch) -> list[set]:
    """The projects whose cached dashboards were dropped, one entry per refresh."""
    calls: list[set] = []

    async def _bump(project_ids):
        calls.append(set(project_ids))

    monkeypatch.setattr("app.services.cache_service.bump_analytics_epochs", _bump)
    return calls


async def _rows(sessions, model, *where):
    async with sessions() as db:
        return (await db.execute(select(model).where(*where))).scalars().all()


# -- Jira closes a ticket ------------------------------------------------------------------------------


class _Deliveries:
    """The record of the deliveries received; it can be unreachable."""

    def __init__(self):
        self.seen, self.down = {}, False

    async def set(self, key, value, nx=False, ex=None):
        if self.down:
            raise ConnectionError("redis is down")
        if nx and key in self.seen:
            return None
        self.seen[key] = ex
        return True

    async def delete(self, key):
        self.seen.pop(key, None)


@pytest.fixture
def deliveries(client, monkeypatch):
    store = _Deliveries()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: store)
    monkeypatch.setattr(settings, "JIRA_WEBHOOK_SECRET", SHARED)
    return store


@pytest.fixture
async def ticket(sessions):
    """``QA-1`` is linked to a defect in each of two projects, ``QA-2`` to one in the first."""
    one, two = await make_project(sessions), await make_project(sessions)
    await save(sessions, *[
        Defect(id=uuid.uuid4(), project_id=project.id, title=title, jira_ticket_id=key, resolution_status="OPEN")
        for project, title, key in ((one, "pay", "QA-1"), (two, "refund", "QA-1"), (one, "other", "QA-2"))])
    return one, two


def _closed(**values) -> bytes:
    return json.dumps({
        "timestamp": int(time.time() * 1000),
        "issue": {"key": "QA-1", "fields": {"status": {"name": "Done"}, "resolution": None}}, **values,
    }).encode()


def _signature(body: bytes, phrase: str = SHARED) -> str:
    return "sha256=" + hmac.new(phrase.encode(), body, hashlib.sha256).hexdigest()


async def _deliver(client, body: bytes, signature=None):
    return await client.post(WEBHOOK, content=body, headers={
        "Content-Type": "application/json", "X-Hub-Signature": signature or _signature(body)})


async def _open(sessions) -> set[str]:
    return {d.title for d in await _rows(sessions, Defect, Defect.resolution_status == "OPEN")}


async def test_a_signed_close_resolves_the_ticket_in_every_project_and_refreshes_each(
    client, sessions, deliveries, ticket, refreshed,
):
    response = await _deliver(client, _closed())

    assert response.status_code == 200 and len(response.json()["defect_ids"]) == 2
    assert await _open(sessions) == {"other"}
    assert refreshed == [{project.id for project in ticket}]


async def test_a_delivery_is_applied_once_however_often_it_is_sent(client, sessions, deliveries, ticket):
    body = _closed()
    await _deliver(client, body)
    async with sessions() as db:  # somebody reopens one of them
        (await db.execute(select(Defect).where(Defect.title == "pay"))).scalar_one().resolution_status = "OPEN"
        await db.commit()

    replayed = await _deliver(client, body)

    assert (replayed.status_code, replayed.json()["applied"]) == (200, False)  # a 4xx would make Jira retry it
    assert await _open(sessions) == {"other", "pay"}


async def test_a_delivery_outlives_the_week_in_which_it_could_be_replayed(client, sessions, deliveries, ticket):
    week_ms = 7 * 24 * 3600 * 1000
    stale = await _deliver(client, _closed(timestamp=int(time.time() * 1000) - week_ms - 60_000))
    assert (stale.status_code, stale.json()["applied"]) == (200, False)
    assert await _open(sessions) == {"pay", "refund", "other"} and deliveries.seen == {}
    await _deliver(client, _closed())
    assert [ttl * 1000 > week_ms for ttl in deliveries.seen.values()] == [True]


@pytest.mark.parametrize("sign", [
    lambda body: "sha256=" + "0" * 64, lambda body: "none", lambda body: b"sha256=\xff\xfe",
    lambda body: _signature(body, "somebody else's phrase"), lambda body: _signature(body + b" "),
], ids=["wrong", "not a signature", "not ASCII", "another key", "another body"])
async def test_a_delivery_jira_did_not_sign_is_refused_unread(client, sessions, deliveries, ticket, sign):
    body = _closed()
    assert (await _deliver(client, body, sign(body))).status_code == 401
    assert (await client.post(WEBHOOK, content=body)).status_code == 401  # and one without a signature
    assert await _open(sessions) == {"pay", "refund", "other"} and deliveries.seen == {}


@pytest.mark.parametrize("configured", [None, "", "change-me-before-use"])
async def test_the_webhook_is_closed_until_a_phrase_of_our_own_is_configured(
    client, sessions, deliveries, ticket, monkeypatch, configured,
):
    monkeypatch.setattr(settings, "JIRA_WEBHOOK_SECRET", configured)
    body = _closed()
    assert (await _deliver(client, body, _signature(body, configured or ""))).status_code == 403
    assert await _open(sessions) == {"pay", "refund", "other"}


@pytest.mark.parametrize("body", [b"closed", b'["closed"]'])
async def test_a_signed_body_that_is_not_a_json_object_is_refused(client, deliveries, body):
    assert (await _deliver(client, body)).status_code == 422
    assert deliveries.seen == {}


async def test_a_delivery_that_cannot_be_recorded_waits_for_jiras_retry(client, sessions, deliveries, ticket):
    body = _closed()
    deliveries.down = True
    assert (await _deliver(client, body)).status_code == 503
    assert await _open(sessions) == {"pay", "refund", "other"}
    deliveries.down = False
    assert (await _deliver(client, body)).status_code == 200
    assert await _open(sessions) == {"other"}


async def test_a_delivery_that_failed_while_being_applied_can_be_retried(
    client, sessions, deliveries, ticket, monkeypatch,
):
    body, apply = _closed(), feedback_service.jira_resolution_webhook
    monkeypatch.setattr(feedback_service, "jira_resolution_webhook", AsyncMock(side_effect=RuntimeError("deadlock")))
    with pytest.raises(RuntimeError, match="deadlock"):
        await _deliver(client, body)
    assert deliveries.seen == {}

    monkeypatch.setattr(feedback_service, "jira_resolution_webhook", apply)
    assert "applied" not in (await _deliver(client, body)).json()
    assert await _open(sessions) == {"other"}


async def test_a_ticket_that_is_not_closed_refreshes_nothing(client, sessions, deliveries, ticket, refreshed):
    fields = {"status": {"name": "In Progress"}, "resolution": None}
    assert (await _deliver(client, _closed(issue={"key": "QA-1", "fields": fields}))).status_code == 200
    assert await _open(sessions) == {"pay", "refund", "other"} and refreshed == []


# -- a person's opinion of an analysis --------------------------------------------------------------------


@pytest.fixture
async def analysed(sessions, monkeypatch):
    """One analysed failure, the people around it, and what left the similarity cache."""
    project = await make_project(sessions)
    run = RunRow(id=uuid.uuid4(), project_id=project.id, build_number="7", status="FAILED")
    case = CaseRow(id=uuid.uuid4(), test_run_id=run.id, test_name="pays", test_fingerprint="fp-pays", status="FAILED",
                   failure_category="PRODUCT_BUG", failure_category_source="ai")
    analysis = AIAnalysis(id=uuid.uuid4(), test_case_id=case.id, failure_category="PRODUCT_BUG", confidence_score=61,
                          root_cause_summary="The total is wrong.", requires_human_review=True)
    await save(sessions, run, case, analysis)
    evicted: list = []

    async def _evict(**entry):
        evicted.append((entry["test_name"], uuid.UUID(entry["project_id"])))

    monkeypatch.setattr("app.services.semantic_cache.semantic_cache_invalidate", _evict)
    return {
        "project": project, "url": f"{FEEDBACK}/{analysis.id}", "evicted": evicted,
        "engineer": await make_user(sessions, UserRole.QA_ENGINEER, project),
        "colleague": await make_user(sessions, UserRole.QA_LEAD, project),
        "viewer": await make_user(sessions, UserRole.VIEWER, project),
    }


async def _verdict(sessions) -> tuple:
    (analysis,), (case,) = await _rows(sessions, AIAnalysis), await _rows(sessions, CaseRow)
    return analysis.failure_category, analysis.requires_human_review, case.failure_category, case.failure_category_source


UNTOUCHED = ("PRODUCT_BUG", True, "PRODUCT_BUG", "ai")


async def test_a_revised_opinion_reaches_the_analysis_the_test_and_the_next_export(
    client, sessions, analysed, refreshed,
):
    headers, project = auth(analysed["engineer"]), analysed["project"].id
    await client.post(analysed["url"], json={"rating": "correct"}, headers=headers)
    assert await _verdict(sessions) == UNTOUCHED and refreshed == [] == analysed["evicted"]
    async with sessions() as db:
        (await db.execute(select(AIFeedback))).scalar_one().exported = True
        await db.commit()

    response = await client.put(analysed["url"], json={**WRONG, "comment": "disk"}, headers=headers)

    assert response.status_code == 200
    (opinion,) = await _rows(sessions, AIFeedback)
    assert (opinion.rating, opinion.corrected_category, opinion.comment, opinion.exported) == (
        "incorrect", "INFRASTRUCTURE", "disk", False)
    assert await _verdict(sessions) == ("INFRASTRUCTURE", False, "INFRASTRUCTURE", "human")
    assert refreshed == [{project}] and analysed["evicted"] == [("pays", project)]


async def test_nobody_revises_an_opinion_that_is_not_their_own(client, sessions, analysed):
    await client.post(analysed["url"], json={"rating": "correct"}, headers=auth(analysed["engineer"]))
    assert (await client.put(analysed["url"], json=WRONG, headers=auth(analysed["colleague"]))).status_code == 404
    (opinion,) = await _rows(sessions, AIFeedback)
    assert opinion.rating == "correct" and await _verdict(sessions) == UNTOUCHED


@pytest.mark.parametrize("author,leaves", [("viewer", False), ("engineer", True)])
async def test_an_opinion_cannot_become_a_correction_its_author_may_not_make(
    client, sessions, analysed, refreshed, author, leaves,
):
    person = analysed[author]
    assert (await client.post(analysed["url"], json={"rating": "correct"}, headers=auth(person))).status_code == 201
    if leaves:  # they have left the project since
        async with sessions() as db:
            await db.execute(delete(ProjectMember).where(ProjectMember.user_id == person.id))
            await db.commit()

    assert (await client.put(analysed["url"], json=WRONG, headers=auth(person))).status_code == 403

    (opinion,) = await _rows(sessions, AIFeedback)
    assert (opinion.rating, opinion.corrected_category) == ("correct", None)
    assert await _verdict(sessions) == UNTOUCHED and refreshed == []


async def test_a_correction_sent_for_an_assistant_must_be_the_one_that_was_approved(
    client, sessions, analysed, monkeypatch,
):
    approval, analysis_id = uuid.uuid4(), analysed["url"].rsplit("/", 1)[1]
    approved = {"analysis_id": analysis_id, "rating": "incorrect", "corrected_category": "INFRASTRUCTURE"}

    async def _enforce(_db, *, approval_id, action, arguments, user):
        assert (approval_id, action, user.id) == (approval, "classification.correct", analysed["engineer"].id)
        if arguments != approved:
            raise approvals.ApprovalRefused("approval_arguments_mismatch", 409)

    monkeypatch.setattr(approvals, "enforce_execution", _enforce)
    headers = {**auth(analysed["engineer"]), approvals.EXECUTION_HEADER: str(approval)}

    other = await client.post(analysed["url"], json={**WRONG, "corrected_category": "FLAKY"}, headers=headers)
    assert (other.status_code, other.json()["detail"]["code"]) == (409, "approval_arguments_mismatch")
    assert await _verdict(sessions) == UNTOUCHED and await _rows(sessions, AIFeedback) == []

    assert (await client.post(analysed["url"], json=WRONG, headers=headers)).status_code == 201
    assert (await _verdict(sessions))[0] == "INFRASTRUCTURE"


USEFUL = {"report_version": 1, "feedback_kind": "utility", "utility_rating": "useful"}
CORRECTION = {
    "report_version": 1, "feedback_kind": "claim_correction", "claim_id": "c1", "correction_type": "cause",
    "corrected_value": "a full disk", "reason": "df shows 100%", "evidence_ids": ["e1"],
}


@pytest.mark.parametrize("body,said", [
    ({**USEFUL, "utility_rating": None}, "utility_rating is required"),
    ({**USEFUL, "claim_id": "c1"}, "cannot include claim correction fields"),
    ({**CORRECTION, "claim_id": None}, "claim_id and correction_type are required"),
    ({**CORRECTION, "correction_type": None}, "claim_id and correction_type are required"),
    ({**CORRECTION, "reason": "  "}, "require a value, reason, and evidence_ids"),
    ({**CORRECTION, "evidence_ids": []}, "require a value, reason, and evidence_ids"),
    ({**CORRECTION, "evidence_ids": ["e" * 129]}, "must be <= 128 characters"),
])
async def test_half_an_opinion_of_a_report_is_refused_with_what_it_lacks(client, sessions, analysed, body, said):
    (run,) = await _rows(sessions, RunRow)
    response = await client.post(f"/api/v1/runs/{run.id}/decision-reports/r1/feedback", json=body,
                                 headers=auth(analysed["engineer"]))
    assert response.status_code == 422 and said in response.text
    assert await _rows(sessions, DecisionReportFeedback) == []


async def test_a_viewer_does_not_correct_a_claim_in_a_report(client, sessions, analysed):
    (run,) = await _rows(sessions, RunRow)
    response = await client.post(f"/api/v1/runs/{run.id}/decision-reports/r1/feedback", json=CORRECTION,
                                 headers=auth(analysed["viewer"]))
    assert response.status_code == 403 and await _rows(sessions, DecisionReportFeedback) == []


# -- which model is live ---------------------------------------------------------------------------------------


async def test_only_an_administrator_puts_a_model_live_and_only_on_a_known_track(client, sessions, monkeypatch):
    live: dict = {}

    async def _promote(track, model_name, metrics):
        live[track] = (model_name, metrics["eval_accuracy"], metrics["promoted_by"])

    monkeypatch.setattr(ModelRegistry, "promote", _promote)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "ollama")
    body = {"track": "classifier", "model_name": "triage-2", "eval_accuracy": 0.91, "baseline_accuracy": 0.88}
    admin, lead = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.QA_LEAD)

    assert (await client.post(PROMOTE, json=body, headers=auth(lead))).status_code == 403
    assert (await client.post(PROMOTE, json={**body, "track": "clasifier"}, headers=auth(admin))).status_code == 422
    assert live == {} and await _rows(sessions, ModelVersion) == []

    assert (await client.post(PROMOTE, json=body, headers=auth(admin))).status_code == 200
    assert live == {"classifier": ("triage-2", 0.91, "manual")}
    (version,) = await _rows(sessions, ModelVersion)
    assert (version.track, version.model_name, version.provider, version.status, version.baseline_accuracy) == (
        "classifier", "triage-2", "ollama", "active", 0.88)
