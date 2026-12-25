"""Evaluation datasets, their history lists, and the quality dashboard."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.postgres import (
    AgentPipelineRun,
    AIAnalysis,
    AIEvalDataset,
    AIEvalGateRun,
    AIEvalReviewerQuality,
    AIEvalRun,
    AIFeedback,
    ModelVersion,
    UserRole,
)
from app.services.agent_capability_registry import get_capability
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

EVAL = "/api/v1/ai-eval"
AT = datetime(2026, 5, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(AIEvalDataset, AIEvalGateRun, AIEvalReviewerQuality, AIEvalRun, AIFeedback, AIAnalysis,
                        ModelVersion, AgentPipelineRun) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


async def _feedback(sessions, *, days_ago, rating="incorrect", manifest="a" * 64, corrected="PRODUCT_BUG"):
    analysis = await save(sessions, AIAnalysis(
        id=uuid.uuid4(), test_case_id=uuid.uuid4(), failure_category="INFRASTRUCTURE", confidence_score=70,
        root_cause_summary="the pod restarted", backend_error_found=False, pod_issue_found=True, is_flaky=False,
        requires_human_review=False, routing_metadata={"analysis_mode": "llm"}))
    return await save(sessions, AIFeedback(
        id=uuid.uuid4(), analysis_id=analysis.id, test_case_id=analysis.test_case_id, rating=rating, source="manual",
        corrected_category=corrected, exported=False, eval_manifest_checksum=manifest,
        created_at=datetime.now(timezone.utc) - timedelta(days=days_ago)))


async def test_a_dataset_from_feedback_holds_only_old_labels_with_provenance(client, sessions, admin, lead):
    path = f"{EVAL}/datasets/from-feedback?name=June"
    await _feedback(sessions, days_ago=3)                    # still held out
    await _feedback(sessions, days_ago=30, manifest=None)    # no provenance
    await _feedback(sessions, days_ago=30, rating="partially_correct")
    assert (await client.post(path, headers=auth(admin))).status_code == 404
    kept = await _feedback(sessions, days_ago=30)
    assert (await client.post(path, headers=auth(lead))).status_code == 403

    created = await client.post(path, headers=auth(admin))

    assert created.status_code == 201, created.text
    assert (created.json()["name"], created.json()["item_count"]) == ("June", 1)
    async with sessions() as db:
        [item] = (await db.get(AIEvalDataset, uuid.UUID(created.json()["id"]))).items
    assert item["metadata"]["feedback_id"] == str(kept.id)
    assert item["expected_output"] == {"failure_category": "PRODUCT_BUG", "correct": False}
    assert item["input"]["failure_category"] == "INFRASTRUCTURE"


async def test_datasets_are_created_listed_by_task_and_deleted(client, sessions, admin, lead):
    made = {}
    for name, task in (("one", "classification"), ("two", "root_cause")):
        response = await client.post(f"{EVAL}/datasets", headers=auth(admin), json={
            "name": name, "task_type": task, "items": [{"input": {}, "expected_output": {}}] * 2})
        assert (response.status_code, response.json()["item_count"]) == (201, 2), response.text
        made[name] = response.json()["id"]
    listed = await client.get(f"{EVAL}/datasets?task_type=root_cause", headers=auth(lead))
    assert [d["id"] for d in listed.json()] == [made["two"]]
    target = f"{EVAL}/datasets/{made['one']}"
    assert (await client.delete(target, headers=auth(lead))).status_code == 403
    assert (await client.delete(target, headers=auth(admin))).status_code == 204
    assert (await client.delete(target, headers=auth(admin))).status_code == 404
    left = await client.get(f"{EVAL}/datasets", headers=auth(lead))
    assert [d["id"] for d in left.json()] == [made["two"]]


async def test_golden_datasets_are_seeded_once(client, sessions, admin, lead):
    path = f"{EVAL}/golden-datasets/seed"
    assert (await client.post(path, headers=auth(lead))).status_code == 403
    first, second = [(await client.post(path, headers=auth(admin))).json() for _ in range(2)]
    assert first["total"] == len(first["seeded"]) > 0 and second == {"seeded": [], "total": 0}
    listed = (await client.get(f"{EVAL}/datasets", headers=auth(lead))).json()
    assert sorted(d["name"] for d in listed) == sorted(first["seeded"])


async def _gate(sessions, project, day, **values):
    row = await save(sessions, AIEvalGateRun(**{
        "id": uuid.uuid4(), "change_id": f"c{day}", "status": "PASS", "manifest_checksum_sha256": "a" * 64,
        "manifest": {}, "gate_results": [], "blocking_gates": [], "version_changes": [], "project_id": project.id,
        "gate_type": "tier_comparison", "agent_id": "root_cause_analysis", "evaluated_at": AT + timedelta(days=day),
        **values}))
    return str(row.id)


async def test_tier_comparisons_are_one_projects_newest_first(client, sessions, project, lead):
    old, new = await _gate(sessions, project, 1), await _gate(sessions, project, 2)
    summary = await _gate(sessions, project, 3, agent_id="summary")
    release = await _gate(sessions, project, 4, gate_type=None)
    other = await make_project(sessions)
    await _gate(sessions, other, 5)
    path = f"{EVAL}/tier-comparison/runs?project_id={project.id}"

    async def _get(query=""):
        body = (await client.get(path + query, headers=auth(lead))).json()
        return [r["id"] for r in body["items"]], body["total"]

    assert await _get() == ([summary, new, old], 3)
    assert await _get("&limit=1") == ([summary], 3)
    assert await _get("&agent_id=root_cause_analysis") == ([new, old], 2)
    stack = (await client.get(f"{EVAL}/agent-stack-release-gate/runs?change_id=c4&status=PASS", headers=auth(lead)))
    assert ([r["id"] for r in stack.json()["items"]], stack.json()["total"]) == ([release], 1)
    none = await client.get(f"{EVAL}/agent-stack-release-gate/runs?status=FAIL", headers=auth(lead))
    assert none.json() == {"items": [], "total": 0}


async def test_reviewer_quality_is_one_projects_newest_first(client, sessions, project, lead):
    async def _quality(owner, day, agent):
        row = await save(sessions, AIEvalReviewerQuality(
            id=uuid.uuid4(), project_id=owner.id, agent_id=agent, source="scheduled", status="measured",
            manifest_checksum_sha256="a" * 64, window_started_at=AT, window_ended_at=AT, mutation_observations=[],
            clean_observations=[], human_outcomes=[], metrics=[], regressions=[], semantic_sample_counts={},
            clean_sample_count=0, human_outcome_count=0, auto_disable_eligible=False, auto_disable_applied=False,
            false_flag_rate=0.25, evaluated_at=AT + timedelta(days=day)))
        return str(row.id)

    reviewer = get_capability("reviewer").capability_id
    old, new = await _quality(project, 1, reviewer), await _quality(project, 2, reviewer)
    await _quality(project, 3, "someone_else")
    await _quality(await make_project(sessions), 4, reviewer)
    path = f"{EVAL}/reviewer-quality/runs?project_id={project.id}"
    body = (await client.get(path, headers=auth(lead))).json()
    assert ([r["id"] for r in body["items"]], body["total"]) == ([new, old], 2)
    assert body["items"][0]["false_flag_rate"] == 0.25
    page = (await client.get(f"{path}&limit=1", headers=auth(lead))).json()
    assert ([r["id"] for r in page["items"]], page["total"]) == ([new], 2)


@pytest.mark.parametrize("report", ["tier-comparison", "reviewer-quality"])
async def test_another_projects_history_is_refused(client, sessions, project, report):
    path = f"{EVAL}/{report}/runs?project_id={project.id}"
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    for user in (outsider, engineer):
        assert (await client.get(path, headers=auth(user))).status_code == 403


async def test_the_dashboard_adds_up_feedback_runs_and_provenance(client, sessions, project, lead):
    await _feedback(sessions, days_ago=1, rating="correct", corrected=None)
    await _feedback(sessions, days_ago=1, rating="partially_correct", corrected=None)
    await _feedback(sessions, days_ago=60)
    dataset = await save(sessions, AIEvalDataset(
        id=uuid.uuid4(), name="d", task_type="classification", items=[], item_count=0, is_active=True))
    now = datetime.now(timezone.utc)
    runs = [await save(sessions, AIEvalRun(
        id=uuid.uuid4(), dataset_id=dataset.id, model_name="m", task_type="classification", accuracy=0.5,
        total_items=2, correct_items=1, fallback_used=False, metric_kind="accuracy", status="completed",
        scored_items=2, unscored_items=0, error_items=0, items_capped=False, evaluated_at=now - timedelta(hours=n)))
        for n in range(12)]
    await save(sessions, AgentPipelineRun(
        id=uuid.uuid4(), test_run_id=uuid.uuid4(), workflow_type="offline", status="completed", created_at=now,
        execution_metadata={}, spawn_depth=0, review_policy="human_required"))

    response = await client.get(f"{EVAL}/dashboard?days=30", headers=auth(lead))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["agreement"]["total_feedback"], body["agreement"]["agreement_rate"]) == (2, 0.75)
    assert body["feedback_summary"]["total_feedback"] == 3
    assert [r["id"] for r in body["recent_eval_runs"]] == [str(r.id) for r in runs[:10]]
    assert (body["eval_provenance"]["total_runs"], body["eval_provenance"]["has_unresolvable_checksums"]) == (1, True)
    assert body["label_health"]["human_label_total"] == 2
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    assert (await client.get(f"{EVAL}/dashboard", headers=auth(engineer))).status_code == 403
