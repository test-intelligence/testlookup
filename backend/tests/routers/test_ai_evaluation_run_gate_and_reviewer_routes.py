"""``/api/v1/ai-eval``: is the AI still as good as it was, and may this change ship?

Evaluation runs and what each replayed item said, drift between two windows, the evidence of the decision reports, the
gate in front of a prompt or model change, and the reviewer's second model, which is switched off when it adds nothing.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    AgentConfig,
    AIAnalysis,
    AIEvalBaseline,
    AIEvalDataset,
    AIEvalGateRun,
    AIEvalItemOutput,
    AIEvalReviewerQuality,
    AIEvalRun,
    AIFeedback,
    DecisionReportEvalCycle,
    ProjectActivityEvent,
    UserRole,
)
from app.services import reviewer_quality_service as reviewer
from app.services.agent_config_service import default_config
from app.services.agent_eval_samples import MutationClass
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

EVAL = "/api/v1/ai-eval"


@pytest.fixture
async def sessions():
    async with database(AgentConfig, AIAnalysis, AIEvalBaseline, AIEvalDataset, AIEvalGateRun, AIEvalItemOutput,
                        AIEvalReviewerQuality, AIEvalRun, AIFeedback, DecisionReportEvalCycle) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    project = await make_project(sessions)
    return SimpleNamespace(
        project=project, admin=await make_user(sessions, UserRole.ADMIN),
        lead=await make_user(sessions, UserRole.QA_LEAD, project),
        engineer=await make_user(sessions, UserRole.QA_ENGINEER, project),
        outsider=await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions)))


def _ago(**span) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**span)


async def _stored(sessions, model):
    async with sessions() as db:
        return (await db.scalars(select(model))).all()


# -- evaluation runs ------------------------------------------------------------------------------------------------


def _run(dataset_id, task="classification", days_ago=1, correct=8, total=10, **values):
    return AIEvalRun(**{
        "id": uuid.uuid4(), "dataset_id": dataset_id, "model_name": "m", "task_type": task, "total_items": total,
        "correct_items": correct, "accuracy": correct / total, "metric_kind": "label_agreement", "status": "completed",
        "evaluated_at": _ago(days=days_ago), "fallback_used": False, "scored_items": 0, "unscored_items": 0,
        "error_items": 0, "items_capped": False, **values})


async def test_runs_are_narrowed_by_dataset_and_task_and_the_total_follows(client, sessions, team):
    golden, june = uuid.uuid4(), uuid.uuid4()
    rows = [_run(golden, days_ago=3), _run(golden, "root_cause", days_ago=2), _run(june, days_ago=1)]
    await save(sessions, *rows)

    async def _listed(**params):
        body = (await client.get(f"{EVAL}/runs", params=params, headers=auth(team.lead))).json()
        return [rows.index(next(r for r in rows if str(r.id) == item["id"])) for item in body["items"]], body["total"]

    assert await _listed() == ([2, 1, 0], 3)
    assert await _listed(dataset_id=str(golden)) == ([1, 0], 2)
    assert await _listed(task_type="classification") == ([2, 0], 2)
    assert await _listed(task_type="classification", dataset_id=str(golden)) == ([0], 1)
    assert await _listed(task_type="classification", limit=1) == ([2], 2)
    assert (await client.get(f"{EVAL}/runs", headers=auth(team.engineer))).status_code == 403


async def test_a_replayed_item_says_why_it_was_not_scored(client, sessions, team):
    dataset = AIEvalDataset(id=uuid.uuid4(), name="June", task_type="classification", item_count=3, is_active=True,
                            items=[{"input": {"error_message": f"e{n}"}} for n in range(4)])
    run = _run(dataset.id, metric_kind="replay")

    def _item(index, code, score, status="error", output=None):
        return AIEvalItemOutput(id=uuid.uuid4(), eval_run_id=run.id, item_index=index, status=status, error_code=code,
                                expected={}, output=output, score=score)

    await save(sessions, dataset, run,
               _item(0, "item_timeout", {"seconds": 30}), _item(1, "item_timeout", {}),
               _item(2, "tier_fallback", {"error_text": "The model was being replaced."}, "unscored"),
               _item(3, None, {}, "correct", output={"failure_category": "FLAKY"}))
    url = f"{EVAL}/runs/{run.id}/items"

    body = (await client.get(url, headers=auth(team.admin))).json()

    assert [(item["input"]["error_message"], item["error_text"]) for item in body["items"]] == [
        ("e0", "The engine did not answer within 30 s."), ("e1", "The engine did not answer within unknown s."),
        ("e2", "The model was being replaced."), ("e3", None)]
    assert (body["total"], body["counts"]) == (4, {"error": 2, "unscored": 1, "correct": 1})
    errors = (await client.get(url, params={"status": "error", "limit": 1, "offset": 1}, headers=auth(team.admin))).json()
    assert ([item["item_index"] for item in errors["items"]], errors["total"]) == ([1], 2)
    assert (await client.get(url, headers=auth(team.lead))).status_code == 403  # the items hold other projects' text


async def test_drift_compares_this_window_with_the_one_before(client, sessions, team):
    dataset = uuid.uuid4()
    await save(sessions, _run(dataset, days_ago=1, correct=60, total=100), _run(dataset, days_ago=8, correct=95, total=100),
               _run(dataset, days_ago=15, correct=0, total=100), _run(dataset, "root_cause", correct=0, total=100),
               _run(dataset, correct=0, total=100, metric_kind="replay"))

    async def _drift(**params):
        return (await client.get(f"{EVAL}/drift", params=params, headers=auth(team.lead))).json()

    found = await _drift()
    assert (found["current"]["accuracy"], found["previous"]["accuracy"], found["drift"]) == (0.6, 0.95, -0.35)
    assert (found["drift_direction"], found["window_days"]) == ("degrading", 7)
    assert (await _drift(window_days=14))["previous"]["accuracy"] == 0.0
    nothing = await _drift(task_type="release_decision")
    assert (nothing["drift"], nothing["drift_direction"], nothing["current"]["eval_run_count"]) == (None, "unmeasured", 0)
    assert (await client.get(f"{EVAL}/drift?window_days=31", headers=auth(team.lead))).status_code == 422
    assert (await client.get(f"{EVAL}/drift", headers=auth(team.engineer))).status_code == 403


async def test_label_health_counts_what_people_confirmed_apart_from_what_a_model_guessed(client, sessions, team):
    def _analysis(confidence):
        return AIAnalysis(id=uuid.uuid4(), test_case_id=uuid.uuid4(), confidence_score=confidence, failure_category="FLAKY")

    judged, guessed, unsure = _analysis(90), _analysis(80), _analysis(79)
    await save(sessions, judged, guessed, unsure, *[
        AIFeedback(id=uuid.uuid4(), analysis_id=judged.id, test_case_id=judged.test_case_id, source="manual", **rating)
        for rating in ({"rating": "correct"}, {"rating": "incorrect", "corrected_category": "TEST_DATA"},
                       {"rating": "incorrect"})])

    health = (await client.get(f"{EVAL}/label-health", headers=auth(team.lead))).json()

    assert (health["human_label_total"], health["llm_pseudo_candidates"], health["human_share_of_pool"]) == (2, 1, 0.6667)
    assert health["meets_human_label_floor"] is (settings.ML_HUMAN_LABEL_FLOOR <= 2)
    assert (await client.get(f"{EVAL}/label-health", headers=auth(team.engineer))).status_code == 403


async def test_only_the_baselines_in_force_are_listed_and_by_task(client, sessions, team):
    def _baseline(task, day, **values):
        return AIEvalBaseline(id=uuid.uuid4(), task_type=task, agent_name="AnalysisAgent", prompt_version=f"v{day}",
                              created_at=datetime(2026, 11, day, tzinfo=timezone.utc), metric_kind="label_agreement",
                              **{"is_active": True, **values})

    await save(sessions, _baseline("classification", 1), _baseline("root_cause", 2), _baseline("classification", 3),
               _baseline("classification", 4, is_active=False))

    async def _versions(**params):
        rows = (await client.get(f"{EVAL}/baselines", params=params, headers=auth(team.lead))).json()
        return [row["prompt_version"] for row in rows]

    assert await _versions() == ["v3", "v2", "v1"]
    assert await _versions(task_type="classification") == ["v3", "v1"]


# -- evidence for the decision reports ----------------------------------------------------------------------------------


async def test_a_corpus_sent_by_the_caller_counts_only_where_the_deployment_allows_it(client, sessions, team, monkeypatch):
    monkeypatch.setattr(settings, "AI_REPORT_EVAL_ALLOW_CALLER_CORPUS", False)
    body = {"corpus_version": "2026-12", "reports": [{"report_id": "r-1"}], "cycle_key": "nightly-1"}
    url = f"{EVAL}/report-cycles"

    refused = await client.post(url, json=body, headers=auth(team.admin))
    assert (refused.status_code, refused.json()["detail"]) == (422, "report_eval_authoritative_source_required")
    monkeypatch.setattr(settings, "AI_REPORT_EVAL_ALLOW_CALLER_CORPUS", True)
    assert (await client.post(url, json=body, headers=auth(team.lead))).status_code == 403
    assert await _stored(sessions, DecisionReportEvalCycle) == []

    first, again = [await client.post(url, json=body, headers=auth(team.admin)) for _ in range(2)]

    assert (first.status_code, first.json()["report_count"]) == (201, 1), first.text
    assert again.json()["id"] == first.json()["id"]  # the same cycle key is the same evidence
    [row] = await _stored(sessions, DecisionReportEvalCycle)
    assert (str(row.id), row.evaluated_by, row.corpus_version) == (first.json()["id"], team.admin.id, "2026-12")


async def test_cycles_are_listed_newest_first_for_the_corpus_asked_about(client, sessions, team):
    def _cycle(version, day):
        return DecisionReportEvalCycle(
            id=uuid.uuid4(), cycle_key=f"{version}-{day}", corpus_version=version, corpus_sha256="a" * 64, report_count=1,
            status="pass", metrics={}, checks=[], unavailable_metrics=[], consecutive_passes=day,
            evaluated_at=datetime(2026, 12, day, tzinfo=timezone.utc))

    await save(sessions, _cycle("A", 1), _cycle("B", 2), _cycle("A", 3))

    async def _keys(**params):
        answer = await client.get(f"{EVAL}/report-cycles", params=params, headers=auth(team.lead))
        return [row["cycle_key"] for row in answer.json()]

    assert await _keys() == ["A-3", "B-2", "A-1"]
    assert await _keys(corpus_version="A") == ["A-3", "A-1"]
    assert await _keys(corpus_version="A", limit=1) == ["A-3"]
    assert await _keys(corpus_version="C") == []
    assert (await client.get(f"{EVAL}/report-cycles", headers=auth(team.engineer))).status_code == 403


# -- may this change ship? -----------------------------------------------------------------------------------------------


async def test_a_change_nobody_measured_does_not_pass_the_gate_and_the_answer_is_kept(client, sessions, team):
    await save(sessions, AIEvalBaseline(
        id=uuid.uuid4(), task_type="classification", agent_name="AnalysisAgent", prompt_version="v1", model_name="m1",
        baseline_accuracy=0.5, min_accuracy=0.0, min_f1=0.0, max_regression_pct=100, is_active=True,
        metric_kind="label_agreement", created_at=_ago(days=9)))
    url = f"{EVAL}/agent-stack-release-gate"
    change = {"change_id": "prompt-v2", "prompt_versions": {"AnalysisAgent": "v2"}, "model_versions": {"AnalysisAgent": "m1"}}
    assert (await client.post(url, json=change, headers=auth(team.lead))).status_code == 403

    verdict = (await client.post(url, json=change, headers=auth(team.admin))).json()

    assert verdict["status"] == "fail"
    assert [gate["task_type"] for gate in verdict["blocking_gates"]] == [
        "duplicate_detection", "release_decision", "root_cause"]  # classification has a baseline and meets it
    named = next(c for c in verdict["version_changes"] if c["task_type"] == "classification")
    assert named["prompt_version"] == {"candidate": "v2", "baseline": "v1", "changed": True}
    assert named["model_name"]["changed"] is False
    [kept] = await _stored(sessions, AIEvalGateRun)
    assert (str(kept.id), kept.change_id, kept.status, kept.evaluated_by) == (
        verdict["gate_run_id"], "prompt-v2", "fail", team.admin.id)
    assert kept.manifest_checksum_sha256 == verdict["manifest"]["manifest_checksum_sha256"]

    only = {**change, "required_gates": [{"task_type": "classification", "agent_name": "AnalysisAgent"}], "persist": False}
    passed = (await client.post(url, json=only, headers=auth(team.admin))).json()
    assert (passed["status"], passed["blocking_gates"], "gate_run_id" in passed) == ("pass", [], False)
    assert len(await _stored(sessions, AIEvalGateRun)) == 1


# -- the reviewer's second model --------------------------------------------------------------------------------------------


@pytest.fixture
async def configured(sessions, team, monkeypatch):
    """The project checks every review with a second model (``put_config`` itself is PostgreSQL's upsert)."""
    config = default_config(reviewer.REVIEWER_AGENT_ID)
    config = config.model_copy(update={"review": config.review.model_copy(update={"second_model_check": True})})
    document = config.model_dump(mode="json", exclude={"agent_id", "enabled", "mode"})
    await save(sessions, AgentConfig(
        id=uuid.uuid4(), project_id=team.project.id, agent_id=reviewer.REVIEWER_AGENT_ID, enabled=config.enabled,
        mode=config.mode, config=document, config_version=4))

    async def _put(db, project_id, updated, *, updated_by, expected_version):
        row = (await db.scalars(select(AgentConfig).where(
            AgentConfig.project_id == project_id, AgentConfig.config_version == expected_version))).one()
        row.config = updated.model_dump(mode="json", exclude={"agent_id", "enabled", "mode"})
        row.config_version, row.updated_by = expected_version + 1, updated_by
        return row

    monkeypatch.setattr(reviewer, "put_config", _put)


def _observed(project, *, per_class=30, second_model_finds=()):
    """What the reviewer found in ``per_class`` broken outputs of each semantic kind; family 4 is the second model."""
    seen = _ago(days=1).isoformat()
    return {
        "project_id": str(project.id),
        "mutations": [
            {"sample_id": f"{kind.value}-{n}", "mutation_class": kind.value, "observed_at": seen,
             "detected_families": [1, 3, *([4] if n in second_model_finds else [])]}
            for kind in reviewer.SEMANTIC_MUTATION_CLASSES for n in range(per_class)],
        "clean": [{"sample_id": f"c{n}", "observed_at": seen} for n in range(20)],
        "human_outcomes": [{"review_id": f"h{n}", "reviewer_passed": True, "human_rejected": False, "observed_at": seen}
                           for n in range(20)]}


async def _second_model(sessions):
    [row] = await _stored(sessions, AgentConfig)
    return row.config["review"]["second_model_check"], row.config_version, row.updated_by


@pytest.mark.parametrize("lowered", [False, True], ids=["as stored", "after a ceiling was lowered"])
async def test_a_second_model_that_finds_nothing_new_is_switched_off_with_the_evidence(
    client, sessions, team, configured, monkeypatch, lowered,
):
    url = f"{EVAL}/reviewer-quality"
    if lowered:
        monkeypatch.setattr(settings, "AGENT_MAX_TIMEOUT_CEILING", 10)

    kept_on = await client.post(url, json={**_observed(team.project), "auto_disable": False}, headers=auth(team.lead))
    assert (kept_on.json()["auto_disable_eligible"], kept_on.json()["auto_disable_applied"]) == (True, False)
    assert await _second_model(sessions) == (True, 4, None)
    answer = await client.post(url, json=_observed(team.project), headers=auth(team.lead))

    assert answer.status_code == 200, answer.text
    verdict = answer.json()
    assert (verdict["verdict"], verdict["auto_disable_applied"], verdict["auto_disable_config_version"]) == ("pass", True, 5)
    assert await _second_model(sessions) == (False, 5, team.lead.id)
    evidence = {str(row.id): row for row in await _stored(sessions, AIEvalReviewerQuality)}
    assert len(evidence) == 2 and evidence[verdict["reviewer_quality_id"]].auto_disable_applied is True
    logged = [e.context for e in await _stored(sessions, ProjectActivityEvent)]
    assert sorted(context["auto_disable_applied"] for context in logged) == [False, True]


@pytest.mark.parametrize("observed", [{"per_class": 29}, {"second_model_finds": range(30)}], ids=["too few", "it helps"])
async def test_a_second_model_stays_on_without_enough_evidence_against_it(
    client, sessions, team, configured, monkeypatch, observed,
):
    body = _observed(team.project, **observed)
    if "second_model_finds" in observed:  # the deterministic checks find nothing here, the second model everything
        body["mutations"] = [{**m, "detected_families": [3, 4]} for m in body["mutations"]]
    answer = (await client.post(f"{EVAL}/reviewer-quality", json=body, headers=auth(team.lead))).json()
    assert (answer["auto_disable_eligible"], answer["auto_disable_applied"]) == (False, False)
    assert await _second_model(sessions) == (True, 4, None)


async def test_observations_that_cannot_be_trusted_change_nothing(client, sessions, team, configured):
    url, good = f"{EVAL}/reviewer-quality", _observed(team.project)
    twice = {**good, "mutations": [good["mutations"][0], good["mutations"][0]]}
    name = f"{MutationClass(reviewer.SEMANTIC_MUTATION_CLASSES[0]).value}-0"
    for body, reason in (
        (twice, f"duplicate reviewer-quality observation: {name}"),
        ({**good, "agent_id": "agent.summary.v1"}, "G3 evaluates agent.reviewer.v1 only"),
        ({**good, "persist": False}, "auto_disable requires persist=true"),
    ):
        refused = await client.post(url, json=body, headers=auth(team.lead))
        assert refused.status_code == 422 and refused.json()["detail"].startswith(reason)
    assert (await client.post(url, json=good, headers=auth(team.outsider))).status_code == 403
    assert await _stored(sessions, AIEvalReviewerQuality) == [] and await _second_model(sessions) == (True, 4, None)
