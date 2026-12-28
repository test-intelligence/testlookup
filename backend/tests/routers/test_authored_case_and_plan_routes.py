"""Test Management: what a case page shows, its record, its requirements, and the plans and strategies beside it."""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    CanonicalTestCase,
    FeatureFlag,
    FlakyScore,
    ManagedTestCase,
    Requirement,
    ProjectActivityEvent,
    TestCase,
    TestCaseAuditLog,
    TestCaseComment,
    TestCaseRequirementLink,
    TestCaseReview,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanVersion,
    TestRun,
    TestStatus,
    TestStrategy,
    TestStrategyVersion,
    TestSuite,
    UserRole,
)
from app.routers import test_management_plans
from app.services import case_generation, test_case_ai_agent, test_management_ai_service
from app.worker import tasks
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

BASE = "/api/v1/test-management"
DAY = datetime(2026, 11, 3, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(
        CanonicalTestCase, FeatureFlag, FlakyScore, ManagedTestCase, Requirement, TestCase, TestCaseAuditLog, TestCaseComment,
        TestCaseRequirementLink, TestCaseReview, TestCaseVersion, TestPlan, TestPlanItem, TestPlanRun,
        TestPlanRunItem, TestPlanRunResult, TestPlanVersion, TestRun, TestStrategy, TestStrategyVersion, TestSuite,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def elsewhere(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def tester(sessions, project):
    return await make_user(sessions, UserRole.TESTER, project, full_name="Tess Ter")


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


async def _case(sessions, project, title="Refund a card", **values):
    return await save(sessions, ManagedTestCase(**{
        "id": uuid.uuid4(), "project_id": project.id, "title": title, "test_type": "functional", "priority": "high",
        "severity": "major", "status": "draft", "version": 1, "is_automated": False, "ai_generated": False,
        "automation_status": "not_automated", **values}))


async def _result(sessions, project, fingerprint, ran_at, **values):
    """One automation result in a run of its own."""
    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="7", status="FAILED", created_at=ran_at))
    return run, await save(sessions, TestCase(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "test_name": "refund", "full_name": "pay.refund",
        "test_fingerprint": fingerprint, "status": TestStatus.FAILED, **values}))


async def _by_hand(sessions, project, case, status, at):
    """A result recorded in a plan of the project, as the plan shows it."""
    plan = await save(sessions, TestPlan(id=uuid.uuid4(), project_id=project.id, name="By hand"))
    return await save(sessions, TestPlanItem(
        id=uuid.uuid4(), plan_id=plan.id, test_case_id=case.id, execution_status=status, executed_at=at))


async def _rows(sessions, model, *order):
    async with sessions() as db:
        return (await db.execute(select(model).order_by(*order))).scalars().all()


async def _reload(sessions, row):
    async with sessions() as db:
        return await db.get(type(row), row.id)


# ── the case page ────────────────────────────────────────────────────────────


async def test_a_case_linked_to_automation_shows_its_latest_result(client, sessions, project, elsewhere, viewer):
    canonical = uuid.uuid4()
    run, result = await _result(sessions, project, "fp-1", DAY, canonical_test_case_id=canonical)
    await _result(sessions, elsewhere, "fp-1", DAY + timedelta(days=2))
    case = await _case(sessions, project, test_fingerprint="fp-1")
    by_hand = await _case(sessions, project, "Refund by hand", test_fingerprint="fp-1")
    await _by_hand(sessions, project, by_hand, "passed", DAY + timedelta(days=1))

    shown = (await client.get(f"{BASE}/cases/{case.id}", headers=auth(viewer))).json()
    newer_by_hand = (await client.get(f"{BASE}/cases/{by_hand.id}", headers=auth(viewer))).json()

    assert (shown["latest_run_id"], shown["latest_test_case_id"], shown["canonical_test_case_id"]) == (
        str(run.id), str(result.id), str(canonical))
    assert (shown["last_execution_status"], shown["last_executed_at"][:10]) == ("FAILED", "2026-11-03")
    assert (newer_by_hand["latest_run_id"], newer_by_hand["last_execution_status"],
            newer_by_hand["last_executed_at"][:10]) == (str(run.id), "PASSED", "2026-11-04")


async def test_the_history_names_who_saved_a_version_and_what_ran_against_it(
        client, sessions, project, tester, viewer):
    case = await _case(sessions, project, version=2)
    secret = [{"name": "token", "value": "not-shown", "mode": "masked", "masked": True}, {"name": "env", "value": "qa"}]
    for number, author in ((1, None), (2, tester.id)):
        await save(sessions, TestCaseVersion(
            id=uuid.uuid4(), test_case_id=case.id, version=number, title=f"Refund v{number}", status="draft",
            change_type="updated", changed_by_id=author, parameters=secret, source="person" if author else None))
    plan = await save(sessions, TestPlan(id=uuid.uuid4(), project_id=project.id, name="Release 4"))
    await save(sessions, TestPlanItem(id=uuid.uuid4(), plan_id=plan.id, test_case_id=case.id, execution_status="failed",
                                      executed_at=DAY, executed_case_version=1))

    answer = await client.get(f"{BASE}/cases/{case.id}/history", headers=auth(viewer))

    newest, first = answer.json()
    assert (newest["version"], newest["changed_by_name"], newest["source"], newest["executions"]) == (
        2, "Tess Ter", "person", [])
    assert (first["version"], first["changed_by_name"]) == (1, None)
    assert [(ran["plan_name"], ran["execution_status"]) for ran in first["executions"]] == [("Release 4", "failed")]
    assert "not-shown" not in answer.text and [row["name"] for row in first["parameters"]] == ["token", "env"]


async def test_reviews_are_newest_first_and_comments_oldest_first(client, sessions, project, tester, viewer):
    case, other = await _case(sessions, project), await _case(sessions, project, "Another")
    for index, target in enumerate((case, case, other)):
        at = DAY + timedelta(days=index)
        await save(sessions, TestCaseReview(
            id=uuid.uuid4(), test_case_id=target.id, status="approved", human_notes=f"review {index}", created_at=at))
        await save(sessions, TestCaseComment(
            id=uuid.uuid4(), test_case_id=target.id, author_id=tester.id, content=f"comment {index}", created_at=at))

    reviews = (await client.get(f"{BASE}/cases/{case.id}/reviews", headers=auth(viewer))).json()
    comments = (await client.get(f"{BASE}/cases/{case.id}/comments", headers=auth(viewer))).json()

    assert [review["human_notes"] for review in reviews] == ["review 1", "review 0"]
    assert [comment["content"] for comment in comments] == ["comment 0", "comment 1"]


async def test_the_timeline_reads_newest_first_and_continues_from_its_cursor(
        client, sessions, project, tester, viewer):
    case = await _case(sessions, project)
    for index in range(2):
        await save(sessions, TestCaseComment(
            id=uuid.uuid4(), test_case_id=case.id, author_id=tester.id, content=f"comment {index}",
            created_at=DAY + timedelta(days=index)))
    await save(sessions, TestCaseReview(
        id=uuid.uuid4(), test_case_id=case.id, status="pending", requested_by_id=tester.id,
        created_at=DAY + timedelta(days=5)))
    url = f"{BASE}/cases/{case.id}/timeline"

    first = (await client.get(url, params={"kinds": "comment", "limit": 1}, headers=auth(viewer))).json()
    rest = (await client.get(url, params={"kinds": "comment", "cursor": first["next_cursor"]},
                             headers=auth(viewer))).json()

    assert [(entry["kind"], entry["detail"]) for entry in first["items"]] == [("comment", "comment 1")]
    assert [(entry["kind"], entry["detail"]) for entry in rest["items"]] == [("comment", "comment 0")]
    assert rest["next_cursor"] is None


async def test_the_record_of_a_case_is_for_members_of_its_project(client, sessions, elsewhere, viewer):
    foreign = await _case(sessions, elsewhere)

    for page in ("history", "reviews", "comments", "timeline"):
        theirs = await client.get(f"{BASE}/cases/{foreign.id}/{page}", headers=auth(viewer))
        unknown = await client.get(f"{BASE}/cases/{uuid.uuid4()}/{page}", headers=auth(viewer))
        assert (theirs.status_code, unknown.status_code) == (403, 404), page


# ── lists ────────────────────────────────────────────────────────────────────


async def test_the_case_list_without_a_project_is_empty_for_a_member_and_whole_for_an_administrator(
        client, sessions, project, elsewhere, viewer, admin):
    await _case(sessions, project, "Mine")
    await _case(sessions, elsewhere, "Theirs")

    mine = (await client.get(f"{BASE}/cases", params={"page": 2}, headers=auth(viewer))).json()
    every = (await client.get(f"{BASE}/cases", headers=auth(admin))).json()

    assert (mine["items"], mine["total"], mine["page"], mine["pages"]) == ([], 0, 2, 0)
    assert {item["title"] for item in every["items"]} == {"Mine", "Theirs"} and every["total"] == 2


async def test_the_merged_list_shows_each_automated_test_once_beside_the_authored_cases(
        client, sessions, project, elsewhere, viewer):
    await _case(sessions, project, "Refund a card", test_fingerprint="fp-1", created_at=DAY)
    linked_run, _result_row = await _result(sessions, project, "fp-1", DAY + timedelta(days=1), test_name="linked")
    await _result(sessions, project, "fp-2", DAY + timedelta(days=2), test_name="checkout (older run)")
    latest_run, latest = await _result(sessions, project, "fp-2", DAY + timedelta(days=3), test_name="checkout")
    await _result(sessions, elsewhere, "fp-3", DAY + timedelta(days=4), test_name="theirs")

    async def page(number):
        return (await client.get(f"{BASE}/cases", headers=auth(viewer), params={
            "project_id": str(project.id), "include_automation": True, "size": 1, "page": number})).json()

    first, second, third = await page(1), await page(2), await page(3)

    (automated,), (authored,) = first["items"], second["items"]
    assert (first["total"], first["pages"], third["items"]) == (2, 2, [])
    assert (automated["source"], automated["title"], automated["id"], automated["latest_run_id"]) == (
        "automation", "checkout", str(latest.id), str(latest_run.id))
    assert (authored["source"], authored["title"], authored["latest_run_id"]) == (
        "managed", "Refund a card", str(linked_run.id))


async def test_gaps_in_the_evidence_cover_the_projects_a_person_belongs_to(
        client, sessions, project, elsewhere, viewer, admin):
    await _case(sessions, project, "Never ran")
    await _by_hand(sessions, project, await _case(sessions, project, "Ran by hand"), "blocked", DAY)
    await _by_hand(sessions, project, await _case(sessions, project, "Only skipped"), "skipped", DAY)
    await _case(sessions, project, "Ran in automation", test_fingerprint="fp-1")
    await _result(sessions, project, "fp-1", DAY)
    await _case(sessions, project, "Retired", status="archived")
    await _case(sessions, elsewhere, "Theirs")
    nobody = await make_user(sessions, UserRole.VIEWER)

    async def gaps(person, **params):
        answer = await client.get(f"{BASE}/cases/evidence-gaps", params={"kind": "never_executed", **params},
                                  headers=auth(person))
        return answer.status_code, {item["title"] for item in answer.json().get("items", [])}

    assert await gaps(viewer) == (200, {"Never ran", "Only skipped"})
    assert await gaps(admin) == (200, {"Never ran", "Only skipped", "Theirs"})
    assert await gaps(admin, project_id=str(elsewhere.id)) == (200, {"Theirs"})
    assert await gaps(nobody) == (200, set())
    assert await gaps(viewer, project_id=str(elsewhere.id)) == (403, set())


async def test_the_audit_trail_is_filtered_and_kept_to_the_callers_project(
        client, sessions, project, elsewhere, viewer, admin):
    for index, (owner, entity, action) in enumerate((
            (project, "test_case", "created"), (project, "test_case", "updated"), (project, "test_plan", "created"),
            (elsewhere, "test_case", "created"))):
        await save(sessions, TestCaseAuditLog(
            id=uuid.uuid4(), entity_type=entity, entity_id=uuid.uuid4(), project_id=owner.id, action=action,
            actor_name="Tess", details=f"row {index}", created_at=DAY + timedelta(days=index)))

    async def rows(person, **params):
        answer = (await client.get(f"{BASE}/audit", params=params, headers=auth(person))).json()
        return [entry["details"] for entry in answer["items"]], answer["total"], answer["pages"]

    here = {"project_id": str(project.id)}
    assert await rows(viewer, **here) == (["row 2", "row 1", "row 0"], 3, 1)
    assert await rows(viewer, **here, entity_type="test_case", action="created") == (["row 0"], 1, 1)
    assert await rows(viewer, **here, size=2, page=2) == (["row 0"], 3, 2)
    assert await rows(viewer) == ([], 0, 0)
    assert (await rows(admin))[1] == 4
    refused = await client.get(f"{BASE}/audit", params={"project_id": str(elsewhere.id)}, headers=auth(viewer))
    assert refused.status_code == 403


# ── a review, requirements, edits ────────────────────────────────────────────


async def test_a_review_is_requested_for_an_authored_case_only(client, sessions, project, elsewhere, tester):
    case, foreign = await _case(sessions, project), await _case(sessions, elsewhere)
    _run, automation = await _result(sessions, project, "fp-2", DAY)
    _run, foreign_automation = await _result(sessions, elsewhere, "fp-2", DAY)

    async def ask(case_id):
        return await client.post(f"{BASE}/cases/{case_id}/request-review", headers=auth(tester))

    refused = {name: (await ask(case_id)).status_code for name, case_id in (
        ("another project", foreign.id), ("automation", automation.id),
        ("automation of another project", foreign_automation.id), ("unknown", uuid.uuid4()))}
    assert refused == {"another project": 403, "automation": 400, "automation of another project": 403, "unknown": 404}
    assert await _rows(sessions, TestCaseReview) == []

    asked = await ask(case.id)

    assert (asked.status_code, asked.json()["status"], asked.json()["test_case_id"]) == (200, "pending", str(case.id))
    (stored,) = await _rows(sessions, TestCaseReview)
    assert (stored.test_case_id, stored.requested_by_id) == (case.id, tester.id)
    assert (await _reload(sessions, case)).status == "review_requested"
    assert (await _reload(sessions, foreign)).status == "draft"


@pytest.fixture
async def traceability(sessions):
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="test_case_requirement_traceability", enabled_global=True,
                                     rollout_percent=100))


async def _link(sessions, case, key, at, **values):
    return await save(sessions, TestCaseRequirementLink(**{
        "id": uuid.uuid4(), "project_id": case.project_id, "test_case_id": case.id, "requirement_key": key,
        "requirement_key_norm": key.lower(), "link_type": "verifies", "created_at": at, **values}))


async def test_the_requirements_of_a_case_are_listed_and_unlinked(
        client, sessions, project, tester, viewer, traceability):
    case, sibling = await _case(sessions, project), await _case(sessions, project, "Sibling")
    newer = await _link(sessions, case, "PAY-2", DAY + timedelta(days=1))
    older = await _link(sessions, case, "PAY-1", DAY, created_by_id=tester.id, link_type="related")
    of_sibling = await _link(sessions, sibling, "PAY-1", DAY)
    url = f"{BASE}/cases/{case.id}/requirements"

    listed = (await client.get(url, headers=auth(viewer))).json()
    assert listed["total"] == 2
    assert [(link["requirement_key"], link["link_type"], link["created_by_name"]) for link in listed["items"]] == [
        ("PAY-1", "related", "Tess Ter"), ("PAY-2", "verifies", None)]

    assert (await client.delete(f"{url}/{of_sibling.id}", headers=auth(tester))).status_code == 404
    removed = await client.delete(f"{url}/{older.id}", headers=auth(tester))

    assert (removed.status_code, removed.content) == (204, b"")
    assert {link.id for link in await _rows(sessions, TestCaseRequirementLink)} == {newer.id, of_sibling.id}
    (event,) = await _rows(sessions, ProjectActivityEvent)
    assert (event.event_type, event.context["requirement_key"]) == ("test_case.requirement_unlinked", "PAY-1")


@pytest.mark.parametrize("kind", ["case", "plan", "strategy"])
async def test_an_edit_that_empties_a_name_is_refused(client, sessions, project, tester, kind):
    """The null went to a column that takes none: a 500."""
    if kind == "case":
        row = await _case(sessions, project)
        method, url, body = "PATCH", f"{BASE}/cases/{row.id}", {"title": None, "expected_version": 1}
    elif kind == "plan":
        row = await save(sessions, TestPlan(id=uuid.uuid4(), project_id=project.id, name="Release 4"))
        method, url, body = "PATCH", f"{BASE}/plans/{row.id}", {"name": None}
    else:
        row = await save(sessions, TestStrategy(id=uuid.uuid4(), project_id=project.id, name="Payments"))
        method, url, body = "PUT", f"{BASE}/strategies/{row.id}", {"name": None}

    answer = await client.request(method, url, json=body, headers=auth(tester))

    if answer.status_code != 422:
        pytest.fail(f"answered {answer.status_code}")


# ── plans and strategies ─────────────────────────────────────────────────────


async def test_a_plan_and_a_strategy_are_read_by_members_only(client, sessions, project, viewer):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    plan = await save(sessions, TestPlan(id=uuid.uuid4(), project_id=project.id, name="Release 4", tags=["rc"]))
    strategy = await save(sessions, TestStrategy(
        id=uuid.uuid4(), project_id=project.id, name="Payments", scope="Refunds"))

    for url, field, value in ((f"{BASE}/plans/{plan.id}", "tags", ["rc"]),
                              (f"{BASE}/strategies/{strategy.id}", "scope", "Refunds")):
        mine = await client.get(url, headers=auth(viewer))
        assert (mine.status_code, mine.json()["project_id"], mine.json()[field]) == (200, str(project.id), value)
        assert (await client.get(url, headers=auth(outsider))).status_code == 403
    for path in ("plans", "strategies"):
        assert (await client.get(f"{BASE}/{path}/{uuid.uuid4()}", headers=auth(viewer))).status_code == 404


async def test_a_plan_a_model_ordered_holds_every_approved_case_in_that_order(
        client, sessions, project, engineer, monkeypatch):
    asked = []

    async def _optimize(cases, constraints, *, project_id):
        asked.append(({case["title"]: case["estimated_duration_minutes"] for case in cases}, constraints, project_id))
        return {"optimization_notes": "Money first.", "optimized_order": [
            {"title": "Refund", "execution_order": 1}, {"title": "Login", "execution_order": 2}]}

    async def _model_answers(_db):
        return None

    monkeypatch.setattr(test_case_ai_agent, "ai_optimize_plan", _optimize)
    monkeypatch.setattr(test_management_plans, "_no_model_reason", _model_answers)
    for title, status, minutes in (("Login", "active", 3), ("Refund", "approved", None), ("Forgotten", "approved", 9),
                                   ("Unfinished", "draft", 1)):
        await _case(sessions, project, title, status=status, estimated_duration_minutes=minutes)

    answer = await client.post(
        f"{BASE}/plans/ai-create", headers=auth(engineer),
        json={"project_id": str(project.id), "plan_name": "Night run", "constraints": "one hour"})

    assert answer.status_code == 201
    body = answer.json()
    assert (body["name"], body["description"], body["ai_generated"], body["total_cases"], body["executed_cases"]) == (
        "Night run", "Money first.", True, 3, 0)
    assert asked == [({"Login": 3, "Refund": 5, "Forgotten": 9}, "one hour", project.id)]
    items = (await client.get(f"{BASE}/plans/{body['id']}/items", headers=auth(engineer))).json()
    assert [(item["test_case_title"], item["order_index"]) for item in items] == [
        ("Refund", 1), ("Login", 2), ("Forgotten", 999)]
    (plan,) = await _rows(sessions, TestPlan)
    assert (plan.created_by_id, plan.ai_generation_context) == (engineer.id, "one hour")
    (entry,) = await _rows(sessions, TestCaseAuditLog)
    assert (entry.entity_type, entry.entity_id, entry.action) == ("test_plan", plan.id, "ai_generated")


async def test_a_plan_that_cannot_be_queued_says_so_and_hands_no_task_out(
        client, sessions, project, engineer, monkeypatch):
    owners = []

    async def _model_answers(_db):
        return None

    async def _owner(task_id, **values):
        owners.append(task_id)

    def _broker_down(*_args):
        raise ConnectionError("broker away")

    monkeypatch.setattr(test_management_plans, "_no_model_reason", _model_answers)
    monkeypatch.setattr(test_management_ai_service, "record_ai_task_owner", _owner)
    monkeypatch.setattr(tasks.create_ai_test_plan_task, "delay", _broker_down)
    await _case(sessions, project, status="approved")

    answer = await client.post(
        f"{BASE}/plans/ai-create/async", json={"project_id": str(project.id)}, headers=auth(engineer))

    assert answer.status_code == 503 and "queue unavailable" in answer.json()["detail"]
    assert "broker away" not in answer.text and owners == []


# ── a model that did not answer ──────────────────────────────────────────────


@pytest.fixture
def model(monkeypatch):
    """The language model behind the AI calls; ``answers`` holds what it says, an exception is what it raises."""
    answers: list = []

    class _Model:
        async def ainvoke(self, _messages):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    async def _get_llm(*_args, **_kwargs):
        return _Model()

    monkeypatch.setattr(test_case_ai_agent, "get_llm", _get_llm)
    return answers


async def test_a_failed_ai_review_keeps_the_score_of_the_last_one(client, sessions, project, tester, model):
    """The failure was stored as a review with a score of 0, over the last good one."""
    case = await _case(sessions, project)
    model += ['{"quality_score": 84, "summary": "Clear steps."}', TimeoutError("model at 10.0.0.7 timed out"), "no json here"]
    review = f"{BASE}/cases/{case.id}/ai-review"
    assert (await client.post(review, headers=auth(tester))).json()["quality_score"] == 84
    for _failure in range(2):
        failed = await client.post(review, headers=auth(tester))
        assert failed.status_code == 200 and failed.json()["error"], "the page shows that the review failed"
    kept = await _reload(sessions, case)
    assert (kept.ai_quality_score, kept.ai_review_notes["summary"]) == (84, "Clear steps.")
    assert len(await _rows(sessions, TestCaseReview)) == len(await _rows(sessions, TestCaseAuditLog)) == 1


@pytest.mark.parametrize("path, body, told, table", [
    ("strategies/ai-generate", {"project_context": "A web shop"}, [(502, tasks.AI_STRATEGY_NO_ANSWER)] * 2, TestStrategy),
    ("cases/ai-generate", {"requirements": "Refunds", "persist": True},
     [(503, case_generation.UNAVAILABLE), (503, case_generation.INVALID)], ManagedTestCase),
], ids=["strategy", "test cases"])
async def test_nothing_is_saved_when_the_model_did_not_answer(
        client, sessions, project, engineer, model, path, body, told, table):
    """An empty strategy was saved, and 'no test cases' was all the answer to a failed generation."""
    model += [ConnectionError("no route to 10.0.0.7"), "I cannot do that."]
    for expected in told:
        answer = await client.post(f"{BASE}/{path}", headers=auth(engineer), json={"project_id": str(project.id), **body})
        assert (answer.status_code, answer.json()["detail"]) == expected
    assert await _rows(sessions, table) == [] == await _rows(sessions, TestCaseAuditLog)


# ── exports without their package ────────────────────────────────────────────


@pytest.mark.parametrize("package, path, named", [
    ("openpyxl", "cases/export/excel", "openpyxl"), ("docx", "plans/{plan}/export/word", "python-docx"),
    ("reportlab", "plans/{plan}/export/pdf", "reportlab")])
async def test_an_export_whose_package_is_missing_says_which(
        client, sessions, project, viewer, monkeypatch, package, path, named):
    plan = await save(sessions, TestPlan(id=uuid.uuid4(), project_id=project.id, name="Release 4"))
    monkeypatch.setitem(sys.modules, package, None)

    answer = await client.get(
        f"{BASE}/{path.format(plan=plan.id)}", params={"project_id": str(project.id)}, headers=auth(viewer))

    assert answer.status_code == 501 and f"'{named}' package is not installed" in answer.json()["detail"]
