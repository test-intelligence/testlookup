"""AI report reviews, a person's verdict on one failed test, and the health findings of a run."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AccessAuditLog,
    FeatureFlag,
    LiveSession,
    PipelineEventOutbox,
    ProjectActivityEvent,
    ReviewRequest,
    RunIntelligenceSnapshot,
    TestCase,
    TestExecutionReview,
    TestHealthRecommendation,
    TestRun,
    TestStatus,
    UserRole,
)
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

DAY = datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(
        FeatureFlag, LiveSession, PipelineEventOutbox, ReviewRequest, RunIntelligenceSnapshot, TestCase,
        TestExecutionReview, TestHealthRecommendation, TestRun,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Enna Gineer")


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
async def outsider(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


@pytest.fixture
async def run(sessions, project):
    return await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="7", status="FAILED", created_at=DAY))


@pytest.fixture
async def failure(sessions, run):
    return await save(sessions, TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_name="refund", full_name="pay.refund", test_fingerprint="fp-1",
        status=TestStatus.FAILED))


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


# ── reviews of AI reports ────────────────────────────────────────────────────


async def _review(sessions, project, **values):
    return await save(sessions, ReviewRequest(**{
        "id": uuid.uuid4(), "project_id": project.id, "kind": "report", "subject_type": "summary",
        "subject_id": "summary-1", "state": "pending_review", "ai_disclaimer_version": "v1", "created_at": DAY,
        **values}))


async def test_a_settled_review_is_read_without_the_name_of_its_reviewer(
        client, sessions, project, viewer, lead, outsider):
    review = await _review(sessions, project, state="rejected", reason_code="stale_data", reviewed_by=lead.id,
                           reviewed_at=DAY + timedelta(hours=2))
    url = f"/api/v1/reviews/{review.id}"

    shown = await client.get(url, headers=auth(viewer))

    assert shown.status_code == 200
    body = shown.json()
    assert (body["state"], body["reviewed"], body["reason_code"], body["subject_id"]) == (
        "rejected", True, "stale_data", "summary-1")
    assert body["ai_disclaimer"] and str(lead.id) not in shown.text and lead.username not in shown.text
    assert (await client.get(url, headers=auth(outsider))).status_code == 404
    assert (await client.get(f"/api/v1/reviews/{uuid.uuid4()}", headers=auth(viewer))).status_code == 404


async def test_a_report_without_a_pipeline_run_is_accepted_once_by_a_lead(
        client, sessions, project, engineer, lead, outsider):
    review = await _review(sessions, project)
    url = f"/api/v1/reviews/{review.id}/accept"

    assert (await client.post(url, headers=auth(engineer))).status_code == 403
    assert (await client.post(url, headers=auth(outsider))).status_code == 404
    assert [row.state for row in await _rows(sessions, ReviewRequest)] == ["pending_review"]
    assert await _rows(sessions, ProjectActivityEvent) == []

    accepted = await client.post(url, json={"notes": "Checked the numbers"}, headers=auth(lead))
    again = await client.post(url, headers=auth(lead))

    assert (accepted.status_code, accepted.json()["state"], accepted.json()["notes"]) == (
        200, "accepted", "Checked the numbers")
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "review_not_pending")
    (stored,) = await _rows(sessions, ReviewRequest)
    assert (stored.state, stored.reviewed_by) == ("accepted", lead.id)
    assert [event.event_type for event in await _rows(sessions, ProjectActivityEvent)] == ["review.accepted"]
    assert [entry.action for entry in await _rows(sessions, AccessAuditLog)] == ["ai_review.accepted"]
    assert await _rows(sessions, PipelineEventOutbox) == []


async def test_the_review_queue_says_which_run_each_report_is_about(
        client, sessions, project, viewer, outsider, monkeypatch):
    """Issue 994: suite, build, verdict and failure count on every row, from one statement for the page."""
    from sqlalchemy import event

    from app.services.intelligence_snapshot_service import CURRENT_SCHEMA_VERSION

    analysed = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="412", primary_suite_name="Checkout", status="FAILED",
        failed_tests=3, broken_tests=1, ai_recommendation="NO_GO", created_at=DAY))
    await save(sessions, RunIntelligenceSnapshot(
        id=uuid.uuid4(), run_id=analysed.id, schema_version=CURRENT_SCHEMA_VERSION, payload={}))
    # A verdict whose snapshot is out of date is no verdict, as on the Runs list.
    outdated = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="413", primary_suite_name="API", status="FAILED",
        failed_tests=2, broken_tests=0, ai_recommendation="GO", created_at=DAY))
    await save(sessions, RunIntelligenceSnapshot(
        id=uuid.uuid4(), run_id=outdated.id, schema_version=CURRENT_SCHEMA_VERSION - 1, payload={}))
    elsewhere = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=(await make_project(sessions)).id, build_number="9", primary_suite_name="Secret",
        status="FAILED", failed_tests=5, created_at=DAY))
    await _review(sessions, project, subject_id="a", test_run_id=analysed.id, created_at=DAY + timedelta(hours=3))
    await _review(sessions, project, subject_id="b", test_run_id=outdated.id, created_at=DAY + timedelta(hours=2))
    await _review(sessions, project, subject_id="c", created_at=DAY + timedelta(hours=1))
    # A review that names another project's run shows nothing of that run.
    await _review(sessions, project, subject_id="d", test_run_id=elsewhere.id, created_at=DAY)

    statements: list[str] = []
    engine = sessions.kw["bind"].sync_engine

    @event.listens_for(engine, "before_cursor_execute")
    def _count(_conn, _cursor, statement, *_rest):
        if "FROM test_runs" in statement:
            statements.append(statement)

    listed = await client.get(f"/api/v1/projects/{project.id}/reviews", headers=auth(viewer))
    event.remove(engine, "before_cursor_execute", _count)

    assert listed.status_code == 200, listed.text
    rows = {row["subject_id"]: row for row in listed.json()}
    facts = ("run_build_number", "run_suite_name", "run_verdict", "run_failure_count")
    assert [rows["a"][key] for key in facts] == ["412", "Checkout", "NO_GO", 4]
    assert [rows["b"][key] for key in facts] == ["413", "API", None, 2]
    assert [rows["c"][key] for key in facts] == [None, None, None, None]
    assert [rows["d"][key] for key in facts] == [None, None, None, None]
    assert "Secret" not in listed.text
    assert len(statements) == 1, "the runs of the page are read in one statement, not one per row"
    assert (await client.get(f"/api/v1/projects/{project.id}/reviews", headers=auth(outsider))).status_code in (403, 404)
    # One review read on its own carries no run facts (the list fills them).
    one = await client.get(f"/api/v1/reviews/{rows['a']['id']}", headers=auth(viewer))
    assert one.json()["run_build_number"] is None


# ── a person's verdict on one failed test ────────────────────────────────────


async def test_an_engineer_records_changes_and_clears_a_verdict(client, sessions, failure, engineer, viewer, admin):
    url = f"/api/v1/test-cases/{failure.id}/review"
    ticket = "https://jira.example.com/browse/PAY-7"

    async def verdict(person):
        answer = await client.get(url, headers=auth(person))
        return answer.status_code, answer.json()

    assert await verdict(viewer) == (200, None)
    filed = await client.put(url, json={"state": "defect_filed", "defect_link": ticket, "note": "Seen twice"},
                             headers=auth(engineer))
    assert (filed.status_code, filed.json()["reviewed_by_full_name"], filed.json()["defect_link"]) == (
        200, "Enna Gineer", ticket)
    changed = await client.put(url, json={"state": "reproducible"}, headers=auth(engineer))
    assert (changed.json()["state"], changed.json()["defect_link"], changed.json()["note"]) == (
        "reproducible", ticket, "Seen twice")
    status, seen = await verdict(admin)
    assert (status, seen["state"]) == (200, "reproducible")
    assert len(await _rows(sessions, TestExecutionReview)) == 1

    cleared = await client.delete(url, headers=auth(engineer))

    assert (cleared.status_code, await _rows(sessions, TestExecutionReview)) == (204, [])
    assert await verdict(viewer) == (200, None)


async def test_a_verdict_is_for_engineers_of_the_project(
        client, sessions, project, failure, engineer, viewer, outsider):
    await save(sessions, TestExecutionReview(
        id=uuid.uuid4(), test_case_id=failure.id, project_id=project.id, state="reviewed",
        reviewed_by_user_id=engineer.id, transitioned_at=DAY))
    url, unknown = f"/api/v1/test-cases/{failure.id}/review", f"/api/v1/test-cases/{uuid.uuid4()}/review"
    body = {"state": "false_positive"}

    refused = [
        (await client.request(method, target, json=payload, headers=auth(person))).status_code
        for person, target in ((viewer, url), (outsider, url), (engineer, unknown))
        for method, payload in (("PUT", body), ("DELETE", None))]

    assert refused == [403, 403, 403, 403, 404, 404]
    assert (await client.get(url, headers=auth(outsider))).status_code == 403
    assert (await client.get(unknown, headers=auth(viewer))).status_code == 404
    without_link = await client.put(url, json={"state": "defect_filed", "defect_link": " "}, headers=auth(engineer))
    assert without_link.status_code == 400
    assert [(row.state, row.reviewed_by_user_id) for row in await _rows(sessions, TestExecutionReview)] == [
        ("reviewed", engineer.id)]


# ── the health of a run ──────────────────────────────────────────────────────


async def test_the_health_of_a_run_lists_its_worst_test_first(client, sessions, project, run, viewer, outsider):
    other = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="8", status="PASSED", created_at=DAY))
    for name, score, violations in (
            ("tidy", 91, []), ("sleeps", 40, [{"pattern": "sleep", "severity": "critical"}]), ("so-so", 70, ["retry"])):
        await save(sessions, TestHealthRecommendation(
            id=uuid.uuid4(), test_run_id=run.id, test_case_id=uuid.uuid4(), test_name=name, health_score=score,
            violations=violations, critical_count=len(violations), warning_count=0))

    async def health(person, run_id):
        return await client.get(f"/api/v1/runs/{run_id}/test-health", headers=auth(person))

    body = (await health(viewer, run.id)).json()
    assert [(finding["test_name"], finding["health_score"]) for finding in body["findings"]] == [
        ("sleeps", 40), ("so-so", 70), ("tidy", 91)]
    assert (body["total_analyzed"], body["with_violations"], body["avg_health_score"]) == (3, 2, 67.0)
    unread = (await health(viewer, other.id)).json()
    assert (unread["total_analyzed"], unread["avg_health_score"], unread["findings"]) == (0, None, [])
    assert [(await health(person, run_id)).status_code for person, run_id in (
        (outsider, run.id), (viewer, uuid.uuid4()))] == [404, 404]


async def test_flaky_coaching_of_an_unknown_project_is_not_found_and_queues_nothing(client, admin, monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.recompute_flaky_scores, "apply_async", lambda **kwargs: queued.append(kwargs))
    url = f"/api/v1/projects/{uuid.uuid4()}/flaky-coach"

    assert (await client.get(url, headers=auth(admin))).status_code == 404
    assert (await client.post(f"{url}/refresh", headers=auth(admin))).status_code == 404
    assert queued == []
