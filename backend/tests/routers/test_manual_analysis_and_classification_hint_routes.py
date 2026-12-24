"""``/api/v1/analyze`` and ``/api/v1/projects/{id}/classification-hints``: a person asks why a test failed.

A lead's rule names the category before any engine runs. The answer says that it came from the rule, and stops saying
so when a later answer did not. What an analysis reads on the side (corrections, history, the configured mode) may
fail without failing the analysis. Everybody on the project may read the rules and try one out; a lead changes them.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.postgres import (
    AIAnalysis,
    AIFeedback,
    ClassificationHint,
    ProjectActivityEvent,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from app.routers import analyze
from app.services import analysis_corrections, analysis_router, cache_service, test_history_service
from app.services import classification_hint_service as hint_service
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

ANALYZE = "/api/v1/analyze"
REFUSED_CONNECTION = "java.net.ConnectException: Connection refused: ledger:5432"


@pytest.fixture
async def sessions():
    async with database(RunRow, CaseRow, AIAnalysis, AIFeedback, ClassificationHint) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    project, other = await make_project(sessions), await make_project(sessions)
    return SimpleNamespace(
        project=project, other=other, hints=f"/api/v1/projects/{project.id}/classification-hints",
        lead=await make_user(sessions, UserRole.QA_LEAD, project, full_name="Priya Nair"),
        engineer=await make_user(sessions, UserRole.QA_ENGINEER, project),
        viewer=await make_user(sessions, UserRole.VIEWER, project),
        stranger=await make_user(sessions, UserRole.QA_LEAD, other))


@pytest.fixture(autouse=True)
async def kept(monkeypatch, fake_redis):
    """The deployment is set to the rules engine; the version history (PostgreSQL SQL) is recorded."""
    versions = []

    async def _version(_db, snapshot, *, trigger, actor_user_id, mongo):
        versions.append((snapshot.failure_category, trigger, actor_user_id))

    async def _bumped(_project_id):
        return None

    await fake_redis.set("config:analysis_mode", "rules")
    monkeypatch.setattr(analysis_router, "_remember_configured_mode", lambda _mode: None)
    monkeypatch.setattr(analyze, "get_mongo_db", lambda: None)
    monkeypatch.setattr(analyze, "stage_analysis_version", _version)
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", _bumped)
    return versions


async def _case(sessions, project, error=REFUSED_CONNECTION, **values):
    now = datetime.now(timezone.utc)
    run = RunRow(id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED", created_at=now, start_time=now)
    case = CaseRow(**{"id": uuid.uuid4(), "test_run_id": run.id, "test_name": "pays by card", "test_fingerprint": "fp",
                      "suite_name": "checkout", "status": "FAILED", "error_message": error, "created_at": now, **values})
    await save(sessions, run, case)
    return case


def _hint(project, pattern="ledger:5432", category="AUTOMATION_DEFECT", **values):
    return ClassificationHint(**{
        "id": uuid.uuid4(), "project_id": project.id, "match_field": "error_message", "pattern": pattern,
        "category": category, "enabled": True, "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc), **values})


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.scalars(select(model))).all()


# -- one failure, analysed by hand --------------------------------------------------------------------------------


async def test_an_answer_names_the_rule_it_came_from_until_a_later_one_did_not(client, sessions, team, kept):
    rule = await save(sessions, _hint(team.project, created_by=team.lead.id), _hint(team.other, "refused", "TEST_DATA"))
    case = await _case(sessions, team.project)
    body = {"test_case_id": str(case.id)}

    ruled = (await client.post(ANALYZE, json=body, headers=auth(team.engineer))).json()

    assert (ruled["failure_category"], ruled["confidence_why"]["confidence_basis"]) == ("AUTOMATION_DEFECT", "project_hint")
    origin = ruled["provenance"]
    assert (origin["mode_used"], origin["hint_id"], origin["hint_pattern"], origin["hint_set_by"]) == (
        "hint", str(rule.id), "ledger:5432", "Priya Nair")
    stored = (await client.get(f"{ANALYZE}/{case.id}", headers=auth(team.engineer))).json()
    assert (stored["failure_category"], stored["provenance"]["confidence_basis"]) == ("AUTOMATION_DEFECT", "project_hint")

    switched_off = await client.patch(f"{team.hints}/{rule.id}", json={"enabled": False}, headers=auth(team.lead))
    assert switched_off.status_code == 200, switched_off.text
    engine = (await client.post(ANALYZE, json=body, headers=auth(team.engineer))).json()

    assert (engine["failure_category"], engine["provenance"]["mode_used"]) == ("INFRASTRUCTURE", "rules")
    stored = (await client.get(f"{ANALYZE}/{case.id}", headers=auth(team.engineer))).json()
    assert stored["provenance"]["confidence_basis"] != "project_hint"
    assert [stored["provenance"][key] for key in ("hint_id", "hint_pattern", "hint_set_by")] == [None, None, None]
    assert len(await _rows(sessions, AIAnalysis)) == 1
    assert kept == [("AUTOMATION_DEFECT", "manual_analyze", team.engineer.id),
                    ("INFRASTRUCTURE", "manual_analyze", team.engineer.id)]


def _engine(monkeypatch, *, tools=0):
    """The engine replaced: what it was given, and a fixed verdict that used ``tools`` tools."""
    given = {}

    async def _classify(**kwargs):
        given.update(kwargs)
        return {
            "root_cause_summary": "The ledger was down.", "failure_category": "INFRASTRUCTURE", "is_flaky": False,
            "confidence_score": 70, "recommended_actions": ["Restart it."], "backend_error_found": True,
            "pod_issue_found": False, "evidence_references": [{"source": "error_message", "excerpt": "refused"}],
            "tools_used": [f"tool_{n}" for n in range(tools)], "llm_provider": "rules", "llm_model": "rules",
            "_routing": {"mode_used": "rules"},
        }

    monkeypatch.setattr(analysis_router, "classify_test", _classify)
    return given


@pytest.mark.parametrize(("module", "reader", "given_as"), [
    (analysis_corrections, "get_corrections_for_fingerprints", None),
    (test_history_service, "load_test_history", "history"),
    (analysis_router, "resolve_effective_analysis_mode", "mode"),
])
async def test_an_analysis_goes_on_without_what_it_could_not_read(
    client, sessions, team, monkeypatch, module, reader, given_as,
):
    given = _engine(monkeypatch)
    case = await _case(sessions, team.project)
    body = {"test_case_id": str(case.id)}
    await client.post(ANALYZE, json=body, headers=auth(team.engineer))
    assert (given["mode"], given["history"]["fail_count"]) == ("rules", 1)  # what it reads when it can

    async def _down(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("the connection was closed"))

    monkeypatch.setattr(module, reader, _down)
    answer = await client.post(ANALYZE, json=body, headers=auth(team.engineer))

    assert answer.status_code == 200 and answer.json()["root_cause_summary"] == "The ledger was down."
    assert {key for key in ("mode", "history") if given[key] is None} == ({given_as} if given_as else set())


@pytest.mark.parametrize(("tools", "depth", "by_a_model"), [
    (0, "fast_path", False), (1, "standard", True), (3, "standard", True), (4, "deep", True)])
async def test_an_answer_says_how_deep_the_investigation_went(client, sessions, team, monkeypatch, tools, depth, by_a_model):
    _engine(monkeypatch, tools=tools)
    case = await _case(sessions, team.project)
    why = (await client.post(ANALYZE, json={"test_case_id": str(case.id)}, headers=auth(team.engineer))).json()[
        "confidence_why"]
    assert (why["investigation_depth"], why["is_llm_inference"], why["evidence_count"], why["data_sources"]) == (
        depth, by_a_model, 1, ["error_message"])


@pytest.mark.parametrize("who", ["viewer", "stranger"])
async def test_an_analysis_needs_an_engineer_of_the_project(client, sessions, team, monkeypatch, who):
    given = _engine(monkeypatch)
    case = await _case(sessions, team.project)
    headers = auth(getattr(team, who))
    answers = [
        await client.post(ANALYZE, json={"test_case_id": str(case.id)}, headers=headers),
        await client.get(f"{ANALYZE}/{case.id}", headers=headers),
        await client.get(f"{ANALYZE}/{case.id}/triage-evidence", headers=headers)]
    assert [answer.status_code for answer in answers] == [403, 403, 403]
    assert given == {} and await _rows(sessions, AIAnalysis) == []


async def test_evidence_is_shown_for_a_failed_or_broken_test_only(client, sessions, team):
    answers = {}
    for status in ("FAILED", "BROKEN", "PASSED", "SKIPPED"):
        case = await _case(sessions, team.project, status=status)
        answers[status] = await client.get(f"{ANALYZE}/{case.id}/triage-evidence", headers=auth(team.engineer))
    assert {status: answer.status_code for status, answer in answers.items()} == {
        "FAILED": 200, "BROKEN": 200, "PASSED": 422, "SKIPPED": 422}
    assert answers["PASSED"].json()["detail"] == "Triage evidence is limited to failed or broken tests"
    assert answers["FAILED"].headers["Cache-Control"] == "private, no-store"
    unknown = await client.get(f"{ANALYZE}/{uuid.uuid4()}/triage-evidence", headers=auth(team.engineer))
    assert unknown.status_code == 404


# -- a project's own rules --------------------------------------------------------------------------------------------


async def test_a_member_reads_the_projects_rules_oldest_first(client, sessions, team):
    await save(sessions, _hint(team.project, "second", created_at=datetime(2026, 12, 2, tzinfo=timezone.utc)),
               _hint(team.project, "first", enabled=False, created_by=team.lead.id), _hint(team.other, "theirs"))

    listed = (await client.get(team.hints, headers=auth(team.viewer))).json()

    assert (listed["total"], listed["max_hints"]) == (2, 50)
    assert [(h["pattern"], h["enabled"], h["created_by_name"]) for h in listed["items"]] == [
        ("first", False, "Priya Nair"), ("second", True, None)]
    assert (await client.get(team.hints, headers=auth(team.stranger))).status_code == 403


async def test_a_rule_can_be_tried_on_the_projects_recent_failures_without_saving_it(client, sessions, team):
    long_ago = datetime.now(timezone.utc) - timedelta(days=31)
    for project, values in (
        (team.project, {"test_name": "pays by card"}), (team.project, {"status": "BROKEN", "test_name": "refunds"}),
        (team.project, {"status": "PASSED"}), (team.project, {"created_at": long_ago}),
        (team.project, {"error": "AssertionError: expected 3"}), (team.other, {}),
    ):
        await _case(sessions, project, **values)

    async def _tried(**params):
        return await client.get(f"{team.hints}/preview", params=params, headers=auth(team.viewer))

    found = (await _tried(match_field="error_message", pattern="LEDGER:5432")).json()

    assert (found["matched"], found["sampled"], found["lookback_days"]) == (2, 3, 30)
    assert {example["test_name"] for example in found["examples"]} == {"pays by card", "refunds"}
    assert (await _tried(match_field="error_message", pattern="no such text")).json()["matched"] == 0
    refused = await _tried(match_field="stack_trace", pattern="ledger")
    assert (refused.status_code, refused.json()["detail"]) == (422, hint_service.MATCH_FIELD_INVALID)
    assert await _rows(sessions, ClassificationHint) == []


async def test_a_lead_changes_and_deletes_a_rule_and_both_are_on_record(client, sessions, team):
    rule = await save(sessions, _hint(team.project, note="ask the ledger team"))
    url = f"{team.hints}/{rule.id}"

    changed = (await client.patch(url, json={"category": "INFRASTRUCTURE", "note": None}, headers=auth(team.lead))).json()
    assert (changed["category"], changed["note"], changed["pattern"]) == ("INFRASTRUCTURE", None, "ledger:5432")
    unchanged = await client.patch(url, json={"category": "INFRASTRUCTURE"}, headers=auth(team.lead))
    assert unchanged.status_code == 200
    gone = await client.delete(url, headers=auth(team.lead))

    assert (gone.status_code, gone.content) == (204, b"") and await _rows(sessions, ClassificationHint) == []
    again = await client.delete(url, headers=auth(team.lead))
    assert (again.status_code, again.json()["detail"]) == (404, hint_service.HINT_NOT_FOUND)
    events = {event.event_type: event for event in await _rows(sessions, ProjectActivityEvent)}
    assert sorted(events) == ["classification_hint.deleted", "classification_hint.updated"]
    assert len(await _rows(sessions, ProjectActivityEvent)) == 2
    assert {(e.project_id, e.actor_id, e.entity_id) for e in events.values()} == {
        (team.project.id, team.lead.id, str(rule.id))}
    before = {kind.rsplit(".")[-1]: event.diff["before"] for kind, event in events.items()}
    assert before["updated"] == {"category": "AUTOMATION_DEFECT", "note": "ask the ledger team"}
    assert before["deleted"]["pattern"] == "ledger:5432"


@pytest.mark.parametrize("who", ["engineer", "viewer", "stranger"])
async def test_only_a_lead_of_the_project_changes_its_rules(client, sessions, team, who):
    rule = await save(sessions, _hint(team.project))
    headers = auth(getattr(team, who))
    url = f"{team.hints}/{rule.id}"
    assert (await client.patch(url, json={"enabled": False}, headers=headers)).status_code == 403
    assert (await client.delete(url, headers=headers)).status_code == 403
    assert [(h.id, h.enabled) for h in await _rows(sessions, ClassificationHint)] == [(rule.id, True)]


async def test_a_lead_cannot_reach_another_projects_rule_through_their_own_project(client, sessions, team):
    theirs = await save(sessions, _hint(team.other))
    url = f"{team.hints}/{theirs.id}"
    for answer in (await client.patch(url, json={"enabled": False}, headers=auth(team.lead)),
                   await client.delete(url, headers=auth(team.lead))):
        assert (answer.status_code, answer.json()["detail"]) == (404, hint_service.HINT_NOT_FOUND)
    assert [h.enabled for h in await _rows(sessions, ClassificationHint)] == [True]
    assert await _rows(sessions, ProjectActivityEvent) == []


async def test_a_rule_cannot_become_the_copy_of_another(client, sessions, team, monkeypatch):
    async with sessions() as db:  # the index migration 0216 creates
        await db.execute(text("CREATE UNIQUE INDEX uq_classification_hints_project_rule "
                              "ON classification_hints (project_id, match_field, lower(pattern))"))
        await db.commit()
    first, second = _hint(team.project, "ledger"), _hint(team.project, "gateway")
    await save(sessions, first, second)
    url = f"{team.hints}/{second.id}"

    refused = await client.patch(url, json={"pattern": "LEDGER"}, headers=auth(team.lead))

    assert (refused.status_code, refused.json()["detail"]) == (409, hint_service.DUPLICATE_HINT)
    assert {h.pattern for h in await _rows(sessions, ClassificationHint)} == {"ledger", "gateway"}
    assert await _rows(sessions, ProjectActivityEvent) == []

    async def _another_constraint(*_args, **_kwargs):
        raise IntegrityError("UPDATE", {}, Exception('violates check constraint "ck_classification_hints_category"'))

    monkeypatch.setattr(hint_service, "update_hint", _another_constraint)
    with pytest.raises(IntegrityError):  # a fault, not "this rule already exists"
        await client.patch(url, json={"pattern": "queue"}, headers=auth(team.lead))
