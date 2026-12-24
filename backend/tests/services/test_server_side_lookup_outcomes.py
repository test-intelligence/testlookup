"""The log and cluster evidence the server collects before it asks the model: what is kept, and what a failure costs."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import AgentPipelineRun
from app.models.postgres import TestCase as CaseRow
from app.services import agent, evidence_artifact_service, ocp_client
from app.services.integration_evidence import gather_server_side_lookups
from app.tools import query_splunk
from app.tools.investigation_context import InvestigationContext
from tests.integration_world_fakes import add_project, add_run, open_world

LOGS = f"{query_splunk.SPLUNK_FOUND_PREFIX} ===\nERROR pool exhausted"
EVENTS = f"{ocp_client.OCP_FOUND_PREFIX}checkout-1\nOOMKilled"
WHEN = "2026-11-02T10:00:00Z"
FAILURE = {"project_id": "p1", "run_id": "r1", "test_case_id": "t1", "test_name": "pays", "service_name": "checkout",
           "timestamp": WHEN, "ocp_pod_name": "checkout-1", "ocp_namespace": "shop"}


@pytest.fixture
def systems(monkeypatch):
    """Both systems are set up in the environment. ``answers`` is what each one says, ``asked`` who was asked for what."""
    for name, value in {"AI_OFFLINE_MODE": False, "SPLUNK_ENABLED": True, "SPLUNK_BASE_URL": "https://splunk.example",
                        "SPLUNK_INDEX": "main", "OCP_ENABLED": True, "OCP_API_URL": "https://ocp.example"}.items():
        monkeypatch.setattr(settings, name, value)
    answers, asked = {"logs": LOGS, "pod": EVENTS}, []

    def system(name):
        async def answer(*given, **named):
            asked.append((name, *(value for value in given if isinstance(value, str))))
            if isinstance(answers[name], Exception):
                raise answers[name]
            return answers[name]
        return answer

    monkeypatch.setattr(query_splunk, "splunk_correlation", system("logs"))
    monkeypatch.setattr(ocp_client, "analyze_pod_events", system("pod"))
    return answers, asked


async def collected(**changed) -> dict[str, str]:
    steps = await gather_server_side_lookups(InvestigationContext(**{**FAILURE, **changed}), None)
    return {step.tool: text for step, text in steps}


async def test_what_both_systems_found_is_kept_with_what_they_were_asked(systems):
    steps = await gather_server_side_lookups(InvestigationContext(**FAILURE), None)
    assert [(step.tool, json.loads(step.tool_input), text) for step, text in steps] == [
        ("query_splunk_logs", {"service_name": "checkout", "timestamp_utc": WHEN}, LOGS),
        ("analyze_openshift_pod_events", {"pod_name": "checkout-1", "namespace": "shop", "timestamp_utc": WHEN}, EVENTS),
    ]
    assert systems[1] == [("logs", "checkout", WHEN), ("pod", "checkout-1", "shop", WHEN)]


async def test_what_a_lookup_found_is_accepted_as_evidence_of_its_own_test_only(systems, monkeypatch):
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "k" * 40)
    async with open_world() as maker:
        monkeypatch.setattr(evidence_artifact_service, "AsyncSessionLocal", maker)
        project, pipeline = await add_project(maker), uuid.uuid4()
        run = await add_run(maker, project, {"pays": ("FAILED", "x"), "cart": ("FAILED", "y")})
        async with maker() as db:
            tests = dict((await db.execute(select(CaseRow.test_fingerprint, CaseRow.id))).all())
            db.add(AgentPipelineRun(id=pipeline, test_run_id=run, workflow_type="offline"))
            await db.commit()
        found = agent._tool_observation_references(
            await gather_server_side_lookups(InvestigationContext(**FAILURE), None), project_id=str(project), run_id=str(run),
            pipeline_run_id=str(pipeline), test_case_id=str(tests["pays"]))

        async def kept_for(name):
            return await evidence_artifact_service.capture_authorized_evidence_artifacts({
                "project_id": str(project), "test_run_id": str(run), "pipeline_run_id": str(pipeline),
                "analyses": {str(tests[name]): {"evidence_references": found}}})

        kept, errors = await kept_for("pays")
        assert {item["source"]: item["excerpt"] for item in kept} == {
            "query_splunk_logs": LOGS, "analyze_openshift_pod_events": EVENTS}
        assert errors == [] and await kept_for("cart") == ([], ["evidence_producer_attestation_invalid"])


async def test_one_system_that_fails_does_not_cost_the_others_evidence(systems):
    systems[0]["logs"] = ConnectionError("no route")
    assert await collected() == {"analyze_openshift_pod_events": EVENTS}


@pytest.mark.parametrize("nothing", ["No log entries were found.", "Splunk is not reachable: timeout"])
async def test_an_answer_without_findings_is_not_evidence(systems, nothing):
    systems[0]["logs"] = nothing
    systems[0]["pod"] = nothing
    assert await collected() == {}


@pytest.mark.parametrize("missing, asked", [
    ({"service_name": None}, ["pod"]), ({"service_name": "$()"}, ["pod"]), ({"ocp_pod_name": None}, ["logs"]),
    ({"ocp_namespace": None}, ["logs"]), ({"timestamp": None}, []),
])
async def test_a_system_is_asked_only_when_the_failure_names_what_to_look_for(systems, missing, asked):
    await collected(**missing)
    assert [question[0] for question in systems[1]] == asked


async def test_a_secret_in_a_log_line_does_not_reach_the_model(systems):
    systems[0]["logs"] = LOGS + " password=hunter2"
    text = (await collected())["query_splunk_logs"]
    assert "hunter2" not in text and "pool exhausted" in text


async def test_the_analysis_goes_on_without_evidence_when_nothing_can_be_set_up(systems):
    class Broken:
        def splunk_unavailable_reason(self):
            raise RuntimeError("bad settings")

    assert await gather_server_side_lookups(InvestigationContext(**FAILURE), Broken()) == []
    assert await gather_server_side_lookups(None, None) == []
    assert systems[1] == []
