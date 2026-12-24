"""Which service, at which time, the log step asks Prometheus about when no analysis names one.

The step falls back to what the failing tests stored: one question per failure cluster, else one for the run. Real: the
step and the test rows (SQLite). Scripted: the metrics tool, which notes what it was asked and answers that errors rose.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents import log_intelligence_agent as module
from app.models import postgres as m
from app.services import prometheus_vocab as pv
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

NOON = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
RUN, OTHER_RUN = uuid.UUID(int=0xB1), uuid.UUID(int=0xB2)
ENDED = "2026-05-01T13:00:00+00:00"


@pytest.fixture
async def desk(monkeypatch):
    aware_datetimes(monkeypatch)
    box = SimpleNamespace(asked=[], answers={}, agent=module.LogIntelligenceAgent())

    async def ainvoke(call: dict[str, str]) -> str:
        question = json.loads(call["params_json"])
        service = question["service_name"]
        box.asked.append((service, question["timestamp_utc"][11:16]))
        if isinstance(box.answers.get(service), Exception):
            raise box.answers[service]
        if service in box.answers:
            return box.answers[service]
        return json.dumps({"outcome": "ok", "sentence": f"Errors of {service} rose.", "service": service, "series": [
            {"template_id": "error_rate", "sentence": f"Errors of {service} rose 4 times.", "ratio": 4.0, "rose": True}]})

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def settings_of(_project: Any) -> Any:
        return SimpleNamespace(name="saved settings")

    monkeypatch.setattr(module, "fetch_app_metrics", SimpleNamespace(ainvoke=ainvoke))
    monkeypatch.setattr("app.services.integration_config_service.runtime_integrations_for", settings_of)
    for name in ("mark_stage_running", "mark_stage_done", "log_decision"):
        monkeypatch.setattr(box.agent, name, quiet)
    async with sqlite_sessions(m.TestCase) as sessions:
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions)

        async def failure(number: int, service: str | None, minutes: int | None = 0, *, run: uuid.UUID = RUN) -> str:
            row = m.TestCase(
                id=uuid.UUID(int=number), test_run_id=run, test_name=f"t{number}", test_fingerprint=f"fp{number}",
                status="FAILED", service_name=service,
                finished_at=None if minutes is None else NOON + timedelta(minutes=minutes))
            async with sessions() as db:
                db.add(row)
                await db.commit()
            return str(row.id)

        async def findings(failed: list[str], *clusters: Any, **state: Any) -> dict[str, Any]:
            update = await box.agent.run({
                "pipeline_run_id": "pipeline-1", "project_id": str(uuid.UUID(int=0xA1)), "test_run_id": str(RUN),
                "test_run_data": {"completed_at": ENDED}, "failed_test_ids": failed, "failure_clusters": list(clusters),
                "analyses": {}, **state})
            assert update["log_findings"]["status"] == "not_enough_evidence", "metrics never turn into log evidence"
            return update["log_findings"]

        box.failure, box.findings = failure, findings
        yield box


def cluster(name: str, *members: str, key: str = "member_test_ids") -> dict[str, Any]:
    return {"cluster_id": name, key: list(members)}


async def test_each_cluster_is_asked_about_at_the_time_its_own_test_failed(desk):
    silent, pays, ships = await desk.failure(1, None), await desk.failure(2, "payments", 5), await desk.failure(3, "shipping", 7)
    found = await desk.findings([ships, pays, silent], cluster("c2", ships), cluster("c1", pays, silent, key="test_ids"))
    assert desk.asked == [("payments", "12:05"), ("shipping", "12:07")], "clusters in the order of their names"
    assert found["metrics_summary"] == "Errors of payments rose.; Errors of shipping rose."
    assert found["app_metrics"]["service"] == "payments"
    assert [(ref["ref_id"], ref["strength"]) for ref in found["evidence_refs"]] == [
        ("payments:error_rate", "strong"), ("shipping:error_rate", "strong")]


async def test_a_question_is_asked_once_and_at_most_three_are_asked(desk):
    tests = [await desk.failure(n, service) for n, service in enumerate(("a", "a", "b", "c", "d"), start=1)]
    await desk.findings(tests, *[cluster(f"c{n}", test) for n, test in enumerate(tests)])
    assert [service for service, _ in desk.asked] == ["a", "b", "c"]
    assert len(desk.asked) == pv.CLUSTERS_QUERIED_MAX


async def test_only_the_first_five_clusters_are_looked_at(desk):
    silent, fifth, sixth = await desk.failure(1, None), await desk.failure(2, "fifth"), await desk.failure(3, "sixth")
    await desk.findings([silent, sixth, fifth], cluster("c6", sixth), cluster("c5", fifth), *[cluster(f"c{n}", silent) for n in range(1, 5)])
    assert [service for service, _ in desk.asked] == ["fifth"]


@pytest.mark.parametrize("clusters", [(), ("not a cluster",), (cluster("c1"),), (cluster("c1", str(uuid.UUID(int=99))),)],
                         ids=["none", "unreadable", "empty", "of unknown tests"])
async def test_without_a_usable_cluster_the_first_failure_that_names_a_service_speaks_for_the_run(clusters, desk):
    silent, ships, pays = await desk.failure(1, None), await desk.failure(2, "shipping", 7), await desk.failure(3, "payments", 5)
    found = await desk.findings([silent, "not-an-id", pays, ships], *clusters)
    assert desk.asked == [("payments", "12:05")] and found["metrics_summary"] == "Errors of payments rose."


async def test_a_test_without_an_end_is_asked_about_at_the_end_of_the_run(desk):
    pays = await desk.failure(1, "payments", None)
    await desk.findings([pays])
    assert desk.asked == [("payments", "13:00")]
    found = await desk.findings([pays], test_run_data={})
    assert len(desk.asked) == 1 and found["metrics_summary"] == pv.OUTCOME_SENTENCES["no_context"]


@pytest.mark.parametrize("why", ["another run", "no run", "nothing failed", "no database"])
async def test_nothing_is_asked_when_no_failure_of_this_run_names_a_service(why, desk, monkeypatch):
    failed, state = [await desk.failure(1, "payments", run=OTHER_RUN if why == "another run" else RUN)], {}
    if why == "no run":
        state = {"test_run_id": "latest"}
    elif why == "nothing failed":
        failed = []
    elif why == "no database":
        def unreachable() -> Any:
            raise ConnectionError("connection refused")

        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", unreachable)
    found = await desk.findings(failed, **state)
    assert desk.asked == [] and "evidence_refs" not in found
    assert found["metrics_summary"] == found["app_metrics"]["sentence"] == pv.OUTCOME_SENTENCES["no_context"]


# ── what the answers are worth ───────────────────────────────────────────────


@pytest.mark.parametrize(("measured", "worth"), [
    ({"ratio": 3.0, "rose": True}, [("strong", 70)]), ({"ratio": 2.9, "rose": True}, [("medium", 50)]),
    ({"ratio": None, "rose": True}, [("medium", 50)]), ({"ratio": 1.0, "rose": False}, [("weak", 15)]),
    ({"ratio": None, "rose": False}, []),
], ids=["three times", "less", "from nothing", "steady", "no baseline"])
async def test_a_metric_counts_by_how_much_it_rose_and_not_at_all_without_a_baseline(measured, worth, desk):
    desk.answers["payments"] = json.dumps({"outcome": "ok", "sentence": "Read.", "service": "payments", "series": [
        {"template_id": "error_rate", "sentence": "Errors.", **measured}]})
    found = await desk.findings([await desk.failure(1, "payments")])
    assert [(ref["strength"], ref["contribution"]) for ref in found.get("evidence_refs", [])] == worth


@pytest.mark.parametrize(("answer", "sentence"), [
    (ConnectionError("prometheus down"), module.METRICS_LOOKUP_FAILED), ("<html>", module.METRICS_LOOKUP_FAILED),
    ('{"outcome": "made up"}', module.METRICS_LOOKUP_FAILED), ('{"error": "bad time"}', pv.OUTCOME_SENTENCES["no_context"]),
], ids=["down", "not JSON", "unknown outcome", "refused"])
async def test_metrics_that_cannot_be_read_are_said_to_be_missing_and_the_next_service_is_still_asked(answer, sentence, desk):
    pays, ships = await desk.failure(1, "payments"), await desk.failure(2, "shipping")
    desk.answers["payments"] = answer
    found = await desk.findings([pays, ships], cluster("c1", pays), cluster("c2", ships))
    assert found["metrics_summary"] == f"{sentence}; Errors of shipping rose."
    assert [ref["ref_id"] for ref in found["evidence_refs"]] == ["shipping:error_rate"]


async def test_a_cluster_whose_logs_cannot_be_read_does_not_cost_the_next_one_its_evidence(desk, monkeypatch):
    async def investigate(service: str, *_a: Any) -> dict[str, Any]:
        if service == "payments":
            raise TimeoutError("splunk")
        return {"status": "complete", "log_summary": "Shipping ran out of connections.",
                "evidence_refs": [{"source": "log_anomaly", "ref_id": "shipping", "strength": "strong"}]}

    monkeypatch.setattr(desk.agent, "investigate", investigate)
    update = await desk.agent.run({
        "pipeline_run_id": "pipeline-1", "project_id": str(uuid.UUID(int=0xA1)), "test_run_id": str(RUN),
        "test_run_data": {}, "failed_test_ids": ["a", "b"], "failure_clusters": [cluster("c1", "a"), cluster("c2", "b")],
        "analyses": {"a": {"service_name": "payments", "failed_at": ENDED}, "b": {"service_name": "shipping", "failed_at": ENDED}}})
    found = update["log_findings"]
    assert [(item["cluster_id"], item["status"]) for item in found["cluster_findings"]] == [("c1", "failed"), ("c2", "complete")]
    assert found["status"] == "failed" and "Shipping ran out of connections." in found["log_summary"]
    assert ("log_anomaly", "shipping") in [(ref["source"], ref["ref_id"]) for ref in found["evidence_refs"]]
