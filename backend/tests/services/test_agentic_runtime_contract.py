"""The runtime view of a pipeline (``GET /agents/pipelines/{id}/agentic-runtime``): what it holds and what it refuses.

First from stored rows to the JSON a client gets: the real route, projection and stage bookkeeping of ``BaseAgent`` on
SQLite. Then a valid answer with one broken link or number: the contract refuses it, so no client ever draws a graph
that does not hang together. ``test_agentic_runtime.py`` covers how stages become tasks.
"""
from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.agents import base
from app.agents.base import BaseAgent
from app.models import postgres as m
from app.models.agentic_runtime import AgenticRunV1
from app.services.agentic_runtime_service import build_agentic_run_projection
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

START = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
VERIFIED = {"status": "degraded", "checks": [{"stage": "summary", "codes": ["missing", "late"]}, {"stage": "triage", "codes": []}]}


# ── from the rows to the answer ──────────────────────────────────────────────


@pytest.fixture
async def desk(monkeypatch, fake_redis):
    accept_str_uuids(monkeypatch)
    async with database(m.TestRun, m.AgentPipelineRun, m.AgentStageResult, m.AgentInvestigation) as sessions:
        async with running_app(sessions, monkeypatch, fake_redis) as client:
            project = await make_project(sessions)
            run = await save(sessions, m.TestRun(id=uuid.uuid4(), project_id=project.id, build_number="b-1", status="FAILED",
                                                 created_at=START))
            viewer = await make_user(sessions, m.UserRole.VIEWER, project)

            async def pipeline(**values: Any) -> m.AgentPipelineRun:
                return await save(sessions, m.AgentPipelineRun(**{
                    "id": uuid.uuid4(), "test_run_id": run.id, "workflow_type": "offline", "status": "running",
                    "started_at": START, "created_at": START, "spawn_depth": 0, "review_policy": "human_required",
                    "execution_metadata": {}, **values}))

            async def view(row: m.AgentPipelineRun) -> dict[str, Any]:
                answer = await client.get(f"/api/v1/agents/pipelines/{row.id}/agentic-runtime", headers=auth(viewer))
                assert answer.status_code == 200, answer.text
                return answer.json()

            yield SimpleNamespace(sessions=sessions, pipeline=pipeline, view=view)


async def test_what_the_verifier_stored_reaches_the_client_unchanged(desk):
    row = await desk.pipeline(status="completed", completed_at=START + timedelta(minutes=3), execution_metadata={
        "workflow_verification": VERIFIED, "decision_report_verification": {"status": "passed", "repairs": []}})
    answer = await desk.view(row)
    assert answer["terminal_outcome"]["workflow_verification"] == VERIFIED
    assert answer["terminal_outcome"]["decision_report_verification"] == {"status": "passed", "repairs": []}
    assert AgenticRunV1.model_validate(answer).model_dump(mode="json") == answer, "a client can store it and read it again"


class _Summary(BaseAgent):
    stage_name = "summary"

    async def run(self, state: dict) -> dict:  # pragma: no cover - only its bookkeeping is used
        raise NotImplementedError


@pytest.mark.xfail(strict=True, reason=(
    "BUG: mark_stage_running gives a step that runs again (retry asked by the reviewer, resumed pipeline) a new start but "
    "keeps the end of its first run; the end is then before the start, the runtime contract refuses its own rows and "
    "GET .../agentic-runtime answers 500 ('Could not load the pipeline graph') until the second run is over"))
async def test_a_step_that_runs_a_second_time_is_shown_as_running(desk, monkeypatch):
    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(base, "AsyncSessionLocal", desk.sessions)
    monkeypatch.setattr(base, "emit_event", quiet)
    row = await desk.pipeline()
    await save(desk.sessions, m.AgentStageResult(pipeline_run_id=row.id, stage_name="summary", status="pending", attempt=1))
    agent = _Summary()
    await agent.mark_stage_running(str(row.id))
    await agent.mark_stage_done(str(row.id), result_data={"executive_summary": "One test failed."})
    assert [task["status"] for task in (await desk.view(row))["tasks"]] == ["running", "completed"]
    await agent.mark_stage_running(str(row.id))
    [_root, task] = (await desk.view(row))["tasks"]
    assert (task["status"], task["completed_at"]) == ("running", None)


# ── an answer that does not hang together ────────────────────────────────────


@pytest.fixture(scope="module")
def answer() -> dict[str, Any]:
    end = START + timedelta(minutes=5)
    stage = SimpleNamespace(
        stage_name="summary", status="completed", route_rationale=None, skipped_reason=None, input_tokens=2, output_tokens=3,
        llm_calls_count=1, cost_usd=0.01, started_at=START, completed_at=end, error=None, result_data={})
    pipeline = SimpleNamespace(
        id=uuid.UUID(int=1), test_run_id=uuid.UUID(int=2), workflow_type="offline", status="completed", started_at=START,
        completed_at=end, error=None, execution_metadata={"workflow_verification": VERIFIED})
    document = build_agentic_run_projection(pipeline, [stage]).model_dump(mode="json")
    task = document["tasks"][1]["task_id"]
    document["findings"] = [{"finding_id": "f1", "task_id": task, "kind": "hypothesis", "statement": "The pool is full.",
                             "classification": "inference"}]
    document["evidence"] = [{"evidence_id": "e1", "task_id": task, "kind": "log", "label": "pool.log"}]
    return document


def test_a_view_cannot_be_changed_by_the_code_that_reads_it(answer):
    outcome = AgenticRunV1.model_validate(answer).terminal_outcome
    with pytest.raises(TypeError):
        outcome.workflow_verification["checks"][0]["codes"] = ()
    assert outcome.workflow_verification["checks"][0]["codes"] == ("missing", "late")
    with pytest.raises(ValidationError):
        outcome.status = "failed"


BEFORE = (START - timedelta(seconds=1)).isoformat()


@pytest.mark.parametrize(("path", "value", "reason"), [
    (("tasks", 1, "task_id"), "pipeline:00000000-0000-0000-0000-000000000001", "task_id values must be unique"),
    (("root_task_id",), "pipeline:other", "root_task_id must identify a materialized task"),
    (("tasks", 1, "parent_task_id"), "pipeline:other", "task parent links must resolve"),
    (("findings", 0, "task_id"), "pipeline:other", "finding task links must resolve"),
    (("evidence", 0, "task_id"), "pipeline:other", "evidence task links must resolve"),
    (("completed_at",), BEFORE, "completed_at cannot precede started_at"),
    (("tasks", 1, "completed_at"), BEFORE, "completed_at cannot precede started_at"),
    (("tasks", 1, "stop_reason"), None, "terminal task status requires stop_reason"),
    (("tasks", 1, "usage", "total_tokens"), 6, "total_tokens must equal input_tokens"),
    (("tasks", 1, "usage", "input_tokens"), -2, "greater than or equal to 0"),
    (("tasks", 1, "status"), "stuck", "Input should be"),
])
def test_an_answer_with_a_broken_link_or_number_is_refused(path, value, reason, answer):
    changed = target = deepcopy(answer)
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    AgenticRunV1.model_validate(answer)
    with pytest.raises(ValidationError, match=reason):
        AgenticRunV1.model_validate(changed)
