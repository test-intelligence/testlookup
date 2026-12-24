"""``/api/v1/runs``: comparing two runs, and the smaller reads and exports of one run."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AccessAuditLog,
    AgentPipelineRun,
    AIAnalysis,
    AIAnalysisVersion,
    CanonicalTestCase,
    FailureCluster,
    FlakyClassifierCalibration,
    FlakyScore,
    LiveSession,
    NotificationLog,
    Release,
    ReleaseDecision,
    ReleaseTestRunLink,
    ReviewRequest,
    RunCommitRange,
    RunComparisonReport,
    RunDownstreamOutbox,
    RunIntelligenceSnapshot,
    SystemicFlakeCluster,
    SystemicFlakeClusterMember,
    TestCase,
    TestRun,
    TestStepRun,
    UserRole,
    WebhookDelivery,
)
from app.routers import run_intelligence, runs
from app.services import decision_report_service
from tests.agents.agent_sqlite import accept_str_uuids
from tests.fakes.fake_ai_history_store import FakeMongo, MongoDown
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

RUNS = "/api/v1/runs"
DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with database(
            TestRun, TestCase, AgentPipelineRun, AIAnalysis, AIAnalysisVersion, CanonicalTestCase, FailureCluster,
            FlakyClassifierCalibration, FlakyScore, LiveSession, NotificationLog, Release, ReleaseDecision,
            ReleaseTestRunLink, ReviewRequest, RunCommitRange, RunComparisonReport, RunDownstreamOutbox,
            RunIntelligenceSnapshot, SystemicFlakeCluster, SystemicFlakeClusterMember, TestStepRun,
            WebhookDelivery) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    # PostgreSQL sorts build numbers with an array expression; here the text itself is enough.
    monkeypatch.setattr(runs, "natural_build_number_key", lambda: TestRun.build_number)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def outsider(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


async def _run(sessions, project, build, *tests, **values):
    """A finished run with one row per ``(name, status)``; the day of the month is the build number."""
    failed = sum(status == "FAILED" for _name, status in tests)
    when = DAY + timedelta(days=int(build))
    run = await save(sessions, TestRun(**{
        "id": uuid.uuid4(), "project_id": project.id, "build_number": str(build), "branch": "main",
        "status": "FAILED" if failed else "PASSED", "total_tests": len(tests), "passed_tests": len(tests) - failed,
        "failed_tests": failed, "pass_rate": 100.0 * (len(tests) - failed) / (len(tests) or 1),
        "primary_suite_name": "API", "suite_names": ["API"], "ingestion_complete": True, "created_at": when,
        "end_time": when, **values}))
    if tests:
        await save(sessions, *(TestCase(
            id=uuid.uuid4(), test_run_id=run.id, test_name=name, suite_name="API", status=status,
            test_fingerprint=f"fp-{name}", created_at=when) for name, status in tests))
    return run


async def _get(client, user, path, **params):
    return await client.get(f"{RUNS}{path}", headers=auth(user), params=params)


# -- comparing two runs -----------------------------------------------------------


async def test_two_runs_are_compared_for_a_person_who_may_read_both(client, sessions, project, viewer, outsider):
    left = await _run(sessions, project, 1, ("login", "PASSED"), ("pay", "PASSED"))
    right = await _run(sessions, project, 2, ("login", "PASSED"), ("pay", "FAILED"), branch="release/2")
    answer = await _get(client, viewer, "/compare", left=str(left.id), right=str(right.id))
    assert (answer.status_code, answer.json()["new_failures"], answer.json()["selection"]) == (200, 1, None), answer.text
    of_suite = (await _get(client, viewer, "/compare", left=str(left.id), right=str(right.id), suite_name="api")).json()
    assert (of_suite["selection"]["branch"], of_suite["selection"]["branch_mismatch"]) == ("release/2", True)

    async def refused(user, first, second, **params):
        answer = await _get(client, user, "/compare", left=str(first), right=str(second), **params)
        return answer.status_code, answer.json()["detail"]

    assert await refused(viewer, left.id, left.id) == (400, "left and right must be different run ids")
    assert await refused(viewer, uuid.uuid4(), right.id) == (404, "Left run not found")
    assert await refused(viewer, left.id, uuid.uuid4()) == (404, "Right run not found")
    assert await refused(viewer, left.id, right.id, suite_name="UI") == (
        404, "Suite UI was not found in the left and right run")
    foreign = await _run(sessions, await make_project(sessions), 3, ("login", "PASSED"))
    for first, second in ((left.id, foreign.id), (foreign.id, left.id)):
        assert (await refused(viewer, first, second))[0] == 403
    assert (await refused(outsider, left.id, right.id))[0] == 403


async def test_the_latest_run_of_a_suite_is_compared_with_the_one_before_on_its_branch(
        client, sessions, project, viewer):
    first = await _run(sessions, project, 1, ("login", "PASSED"))
    alone = await _get(client, viewer, "/compare/latest", suite_name="API")
    assert (alone.status_code, "At least two completed runs" in alone.json()["detail"]) == (404, True)
    await _run(sessions, project, 2, ("login", "PASSED"), branch="other")
    latest = await _run(sessions, project, 3, ("login", "FAILED"))
    await _run(sessions, project, 4, status="IN_PROGRESS")
    shown = await _get(client, viewer, "/compare/latest", suite_name=" api ")  # the caller's only project
    assert shown.status_code == 200, shown.text
    assert (shown.json()["left"]["id"], shown.json()["right"]["id"]) == (str(first.id), str(latest.id))
    assert (shown.json()["selection"]["mode"], shown.json()["selection"]["branch"]) == ("latest_vs_previous", "main")
    assert shown.json()["regressed"] + shown.json()["new_failures"] == 1

    unknown = await _get(client, viewer, "/compare/latest", suite_name="UI")
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "No completed runs found for suite UI")
    blank = await _get(client, viewer, "/compare/latest", suite_name="  ")
    assert (blank.status_code, blank.json()["detail"]) == (400, "suite_name is required")


async def test_the_project_must_be_named_when_there_are_several(client, sessions, project, viewer):
    other = await make_project(sessions)
    both = await make_user(sessions, UserRole.VIEWER, project, other)
    for person in (both, await make_user(sessions, UserRole.ADMIN)):
        asked = await _get(client, person, "/compare/latest", suite_name="API")
        assert (asked.status_code, "project_id is required" in asked.json()["detail"]) == (400, True)
    assert (await _get(client, both, "/compare/latest", suite_name="API", project_id=str(other.id))).status_code == 404
    foreign = await _get(client, viewer, "/compare/latest", suite_name="API", project_id=str(other.id))
    assert foreign.status_code == 403


async def test_advisory_evidence_needs_two_runs_that_exist(client, sessions, project, viewer):
    run = await _run(sessions, project, 1, ("login", "PASSED"))
    for pair in ({"right": uuid.uuid4()}, {"right": run.id, "left": uuid.uuid4()}):
        missing = await _get(client, viewer, "/compare/advisory", **{side: str(value) for side, value in pair.items()})
        assert (missing.status_code, missing.json()["detail"]) == (404, "Comparison run not found")


async def test_a_run_is_measured_against_the_last_run_that_passed(client, sessions, project, viewer, outsider):
    first = await _run(sessions, project, 1, ("login", "PASSED"), ("pay", "PASSED"))
    current = await _run(sessions, project, 3, ("login", "PASSED"), ("pay", "FAILED"))
    diff = await _get(client, viewer, f"/{current.id}/baseline-diff")
    assert diff.status_code == 200, diff.text
    assert (diff.json()["baseline_build_number"], diff.json()["pass_rate_delta"], diff.json()["new_failures"]) == (
        "1", -50.0, ["pay"])
    none = await _get(client, viewer, f"/{first.id}/baseline-diff")
    assert (none.status_code, none.json()["detail"]) == (
        404, "No baseline (prior passing run) found for this project.")
    assert (await _get(client, outsider, f"/{current.id}/baseline-diff")).status_code == 404


# -- which failed runs to analyse -------------------------------------------------


async def test_failed_runs_are_offered_from_the_callers_live_projects_only(client, sessions, project, viewer, outsider):
    now = datetime.now(timezone.utc)
    gone, other = await make_project(sessions, is_active=False), await make_project(sessions)
    member = await make_user(sessions, UserRole.QA_LEAD, project, gone)
    recent = {"created_at": now - timedelta(days=1)}
    ours = [await _run(sessions, project, build, ("pay", "FAILED"), **recent) for build in (1, 2)]
    await _run(sessions, project, 3, ("pay", "PASSED"), **recent)
    old = await _run(sessions, project, 4, ("pay", "FAILED"), created_at=now - timedelta(days=40))
    await _run(sessions, gone, 5, ("pay", "FAILED"), **recent)
    theirs = await _run(sessions, other, 6, ("pay", "FAILED"), **recent)

    async def ids(user, **params):
        answer = await _get(client, user, "/failed-ids", **params)
        assert answer.status_code == 200, answer.text
        assert answer.json()["count"] == len(answer.json()["ids"])
        return answer.json()["ids"], answer.json()["truncated"]

    newest_first = [str(ours[1].id), str(ours[0].id)]
    assert await ids(member) == (newest_first, False)
    assert await ids(viewer, project_id=str(project.id)) == (newest_first, False)
    assert await ids(viewer, days=0) == ([str(old.id), *newest_first], False)
    assert await ids(viewer, limit=1) == (newest_first[:1], True)
    assert await ids(await make_user(sessions, UserRole.ADMIN)) == ([str(theirs.id), *newest_first], False)
    assert await ids(await make_user(sessions, UserRole.QA_LEAD)) == ([], False)
    for params, status in (({"project_id": str(project.id)}, 403), ({"project_id": "nightly"}, 400)):
        assert (await _get(client, outsider, "/failed-ids", **params)).status_code == status


async def test_failed_runs_already_being_analysed_are_left_out_on_request(client, sessions, project, viewer):
    now = datetime.now(timezone.utc)
    parked, just_done, done, never = [
        await _run(sessions, project, build, ("pay", "FAILED"), created_at=now - timedelta(days=1), **values)
        for build, values in ((1, {}), (2, {}), (3, {"primary_suite_name": "UI"}), (4, {}))]
    for run, status, hours in ((parked, "retry_wait", 5), (just_done, "completed", 1), (done, "completed", 5)):
        await save(sessions, AgentPipelineRun(
            id=uuid.uuid4(), test_run_id=run.id, workflow_type="deep", status=status,
            created_at=now - timedelta(hours=hours)))

    async def builds(**params):
        by_id = {str(run.id): run.build_number for run in (parked, just_done, done, never)}
        return [by_id[i] for i in (await _get(client, viewer, "/failed-ids", **params)).json()["ids"]]

    assert await builds() == ["4", "3", "2", "1"]
    assert await builds(only_pending=True) == ["4", "3"]
    assert await builds(suite_name=" Ui ") == ["3"]
    assert await builds(suite_name="api") == ["4", "3", "2", "1"]  # run 3 holds API tests too
    assert await builds(suite_name="none") == []


# -- one run ----------------------------------------------------------------------


async def test_a_run_nobody_has_is_not_found(client, sessions, monkeypatch):
    """An administrator passes the project check without the run being looked up, so each route has to say it itself."""
    monkeypatch.setattr(run_intelligence, "get_mongo_db", FakeMongo)
    run, administrator = f"{RUNS}/{uuid.uuid4()}", auth(await make_user(sessions, UserRole.ADMIN))
    answers = {tail: await client.get(run + tail, headers=administrator) for tail in (
        "", "/regression-diff", "/step-flips", "/baseline-diff", "/intelligence", "/summary", "/export", "/test-health")}
    for tail in ("/intelligence/refresh", "/recover-live", "/release"):
        answers[tail] = await client.post(run + tail, headers=administrator, json={"release_name": "2.4.0"})
    assert {tail: answer.status_code for tail, answer in answers.items()} == dict.fromkeys(answers, 404)
    assert [tail for tail, answer in answers.items() if "not found" not in answer.json()["detail"]] == []
    async with sessions() as db:
        assert (await db.execute(select(Release))).scalars().all() == []


async def test_tests_with_a_flickering_step_are_listed_for_a_run(client, sessions, project, viewer, outsider):
    earlier, later = [await _run(sessions, project, build, ("pay", "PASSED"), ("login", "PASSED")) for build in (1, 2)]
    pay, login = [await save(sessions, CanonicalTestCase(
        id=uuid.uuid4(), project_id=project.id, test_suite_id=uuid.uuid4(), test_fingerprint=f"fp-{name}",
        test_name=name))
        for name in ("pay", "login")]
    for test, run, status in ((pay, earlier, "PASSED"), (pay, later, "FAILED"), (login, earlier, "PASSED"),
                              (login, later, "PASSED")):
        await save(sessions, TestStepRun(
            id=uuid.uuid4(), canonical_test_case_id=test.id, source_test_run_id=run.id, ordinal=1, name="open the page",
            status=status))
    report = await _get(client, viewer, f"/{later.id}/step-flips")
    assert report.status_code == 200, report.text
    body = report.json()
    assert (body["tests_analyzed"], body["tests_with_flips"], body["total_flips"], body["truncated"]) == (2, 1, 1, False)
    assert [test["test_name"] for test in body["tests"]] == ["pay"]
    assert (await _get(client, outsider, f"/{later.id}/step-flips")).status_code == 404


async def test_the_work_that_follows_a_run_is_reported(client, sessions, project, viewer, outsider):
    run, path = await _run(sessions, project, 1, ("pay", "PASSED")), "/{}/downstream-status"
    assert (await _get(client, viewer, path.format(run.id))).json()["status"] == "not_scheduled"
    await save(sessions, RunDownstreamOutbox(
        id=uuid.uuid4(), run_id=run.id, project_id=project.id, operation="metrics", input_version="1", payload={},
        status="completed"))
    assert (await _get(client, viewer, path.format(run.id))).json()["status"] == "completed"
    assert (await _get(client, outsider, path.format(run.id))).status_code == 404


async def test_each_failing_test_gets_a_verdict_with_its_evidence(client, sessions, project, viewer, outsider):
    await _run(sessions, project, 1, ("pay", "PASSED"), ("login", "PASSED"))
    run = await _run(sessions, project, 2, ("pay", "FAILED"), ("login", "PASSED"))
    answer = await _get(client, viewer, f"/{run.id}/attribution")
    assert answer.status_code == 200, answer.text
    [item] = answer.json()["items"]
    assert (answer.json()["total"], item["test_name"], item["suite_name"]) == (1, "pay", "API")
    assert item["verdict"] and item["votes"] is not None
    assert (await _get(client, outsider, f"/{run.id}/attribution")).status_code == 404


async def test_a_release_link_needs_a_name(client, sessions, project):
    run, lead = await _run(sessions, project, 1, ("pay", "PASSED")), await make_user(sessions, UserRole.QA_LEAD, project)
    for body in ({}, {"release_name": "  "}, {"release_name": None}):
        refused = await client.post(f"{RUNS}/{run.id}/release", headers=auth(lead), json=body)
        assert (refused.status_code, refused.json()["detail"]) == (422, "release_name is required")
    async with sessions() as db:
        assert (await db.execute(select(Release))).scalars().all() == []


async def test_a_person_without_a_project_sees_no_run(client, sessions, project):
    await _run(sessions, project, 1, ("pay", "PASSED"))
    listed = await _get(client, await make_user(sessions, UserRole.QA_LEAD), "")
    assert (listed.status_code, listed.json()) == (200, {"items": [], "total": 0, "page": 1, "size": 20, "pages": 0})


# -- report exports ---------------------------------------------------------------


async def test_published_reports_are_listed_or_said_to_be_unavailable(client, sessions, project, viewer, monkeypatch):
    run, path = await _run(sessions, project, 1, ("pay", "PASSED")), "/{}/decision-reports"
    monkeypatch.setattr(run_intelligence, "get_mongo_db", lambda: None)

    async def _none(_mongo, _run_id, *, limit):
        return []

    monkeypatch.setattr(decision_report_service, "list_decision_report_versions", _none)
    empty = await _get(client, viewer, path.format(run.id))
    assert (empty.status_code, empty.json(), empty.headers["X-TestLookup-Review-State"]) == (200, [], "pending_review"), empty.headers

    async def _down(_mongo, _run_id, *, limit):
        raise ConnectionError("mongodb://reports.example.test:27017 refused")

    monkeypatch.setattr(decision_report_service, "list_decision_report_versions", _down)
    failed = await _get(client, viewer, path.format(run.id))
    assert (failed.status_code, failed.json()["detail"]) == (503, "decision_report_versions_unavailable")


@pytest.mark.xfail(strict=True, raises=MongoDown, reason=(
    "BUG: get_run_mode_summary reads the document store unguarded, so while the store is down the summary of a run is a "
    "500; the run's intelligence and export are answered without it, and its published reports with a 503"))
async def test_a_summary_does_not_need_the_document_store(client, sessions, project, viewer, monkeypatch):
    run, store = await _run(sessions, project, 1, ("pay", "FAILED")), FakeMongo()
    monkeypatch.setattr(run_intelligence, "get_mongo_db", lambda: store)
    unwritten = await _get(client, viewer, f"/{run.id}/summary")
    if (unwritten.status_code, unwritten.json().get("fallback_used")) != (200, True):
        pytest.fail(f"no summary without a stored one: {unwritten.text}")
    store.fail = True
    assert (await _get(client, viewer, f"/{run.id}/summary")).status_code in (200, 503)


async def test_an_export_survives_a_missing_summary_and_is_audited(client, sessions, project, viewer, monkeypatch):
    run = await _run(sessions, project, 7, ("pay", "FAILED"))
    monkeypatch.setattr(run_intelligence, "get_mongo_db", lambda: None)

    async def _intelligence(_run_id, _db, _mongo):
        return {"run": {"build_number": "7/ä"}, "structured_summary": {"executive_summary": "One test fails."}}

    async def _no_summary(*_args):
        raise RuntimeError("the summary store is down")

    monkeypatch.setattr(run_intelligence, "get_run_intelligence", _intelligence)
    monkeypatch.setattr(run_intelligence, "get_run_mode_summary", _no_summary)
    answer = await _get(client, viewer, f"/{run.id}/export")
    assert (answer.status_code, answer.json()["summary"]) == (200, "One test fails."), answer.text
    assert answer.headers["Content-Disposition"].isascii()
    async with sessions() as db:
        [audited] = (await db.execute(select(AccessAuditLog))).scalars().all()
    assert (audited.project_id, audited.actor_user_id) == (project.id, viewer.id)
