"""What the investigation tools tell the model and the reports when a lookup finds something, nothing, or is refused.

Real: the tools, the deep run's log stage and the decision report built from it, and the ingestion of an Allure folder
from the bucket. Replaced: the bucket, Splunk (counts by service, level and time, as a search head does), GitLab / GitHub
(the shared contract fake) and one Mongo collection. The host check and the credentials are covered by
``test_splunk_ocp_tools_runtime.py`` and ``test_fetch_build_changes_per_project.py``.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from app.agents.decision_report_agent import build_decision_intelligence
from app.agents.log_intelligence_agent import LogIntelligenceAgent
from app.core.config import settings
from app.db import postgres
from app.models import postgres as m
from app.models.schemas import SentinelFile
from app.services import ingestion, secret_service
from app.services.agent import _tool_observation_references
from app.services.integration_config_service import IntegrationRuntimeConfig
from app.tools import detect_log_anomaly, fetch_build_changes, fetch_stacktrace, query_splunk, reconstruct_trace
from app.tools.investigation_context import (
    InvestigationContext,
    bind_runtime_integrations,
    reset_investigation_context,
    reset_runtime_integrations,
    set_investigation_context,
)
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions
from tests.fakes.fake_integrations import FakeState, create_app
from tests.integration_world_fakes import add_project, open_world

FAILED_AT = datetime(2026, 10, 20, 10, 0)
STAMP = "2026-10-20T10:00:00Z"
PROJECT = str(uuid.uuid4())


def config(**changes: Any) -> IntegrationRuntimeConfig:
    return IntegrationRuntimeConfig(**{**dict(
        project_id=PROJECT, splunk_enabled=True, splunk_base_url="http://splunk.fake.test:8089", splunk_index="payments",
        splunk_index_source="project", ocp_enabled=False, ocp_api_url=None, ocp_default_namespace=None,
        ocp_namespace_source="environment", splunk_api_token="fake-splunk-token"), **changes})


class Splunk:
    """Log lines, searched by service, level and time window. ``status`` other than 200 refuses every search."""

    def __init__(self) -> None:
        self.lines: list[tuple[datetime, str, str, str]] = []
        self.status, self.unreachable = 200, False
        self.refuses: Callable[[str], bool] = lambda _search: False
        self.searches: list[str] = []

    def log(self, when: datetime, count: int = 1, level: str = "ERROR", service: str = "checkout", text: str = "boom") -> None:
        self.lines += [(when, level, service, text)] * count

    def answer(self, request: httpx.Request) -> httpx.Response:
        [search] = parse_qs(request.content.decode())["search"]
        self.searches.append(search)
        if self.unreachable:
            raise httpx.ConnectError("connection refused")
        if self.status != 200 or self.refuses(search):
            return httpx.Response(self.status if self.status != 200 else 503, text="refused", request=request)
        start, end = (datetime.fromisoformat(re.findall(rf'{edge}="([^"]+)"', search)[0]) for edge in ("earliest", "latest"))
        services, levels = (re.findall(rf'{term}="([^"]+)"', search) for term in ("service", "level"))
        found = [{"_time": when.isoformat(), "level": level, "service": service, "message": text, "host": "app-1"}
                 for when, level, service, text in self.lines
                 if start <= when < end and service in services and level in (levels or [level])]
        rows = [{"count": str(len(found))}] if search.endswith("stats count") else found
        return httpx.Response(200, text="\n".join(json.dumps({"result": row}) for row in rows))


@pytest.fixture
def splunk(monkeypatch):
    world = Splunk()
    client = httpx.AsyncClient(transport=httpx.MockTransport(world.answer))

    async def allowed(_url: str, **_kw: Any) -> None:
        return None

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.resilience.asyncio", SimpleNamespace(sleep=no_wait))
    for module in (detect_log_anomaly, query_splunk, reconstruct_trace):
        monkeypatch.setattr(module, "get_http_client", lambda *_scope: client)
        monkeypatch.setattr(module, "egress_block_reason", allowed)
    return world


async def ask(tool: Any, params: Any, cfg: Any = None) -> str:
    """One call of a tool that takes a JSON text, with the project's saved Splunk settings bound."""
    token = bind_runtime_integrations(cfg or config())
    try:
        return await tool.ainvoke({"params_json": params if isinstance(params, str) else json.dumps(params)})
    finally:
        reset_runtime_integrations(token)


async def rates(**params: Any) -> dict[str, Any]:
    return json.loads(await ask(detect_log_anomaly.detect_log_rate_anomaly,
                                {"service_name": "checkout", "timestamp_utc": STAMP, **params}))


# ── is the error rate unusual? ───────────────────────────────────────────────


@pytest.mark.parametrize(("now", "per_day", "spike"), [(6, 1, True), (5, 1, False), (9, 3, False), (10, 3, True)],
                         ids=["six against one", "five are too few", "exactly three times", "more than three times"])
async def test_errors_are_compared_with_the_same_ten_minutes_of_the_last_seven_days(now, per_day, spike, splunk):
    splunk.log(FAILED_AT - timedelta(minutes=5), now)
    for day in range(1, 8):
        splunk.log(FAILED_AT - timedelta(days=day, minutes=5), per_day)
    for noise in (timedelta(minutes=30), timedelta(days=2, hours=1), timedelta(days=8, minutes=5)):
        splunk.log(FAILED_AT - noise, 50)
    splunk.log(FAILED_AT - timedelta(minutes=5), 50, service="search")
    told = await rates()
    errors = told["levels"]["ERROR"]
    assert (errors["current_count"], errors["baseline_avg"], told["anomaly_detected"]) == (now, per_day, spike)
    if spike:
        assert told["anomalous_levels"] == ["ERROR"], "warnings did not spike"
        assert f"ERROR: {now} vs baseline {float(per_day)}" in told["assessment"]
    else:
        assert told["assessment"] == "No anomaly detected in service 'checkout'. Log rates are within normal range."


@pytest.mark.parametrize("trouble", [{"status": 401}, {"status": 503}, {"unreachable": True}], ids=["401", "503", "down"])
async def test_a_splunk_that_refuses_every_search_is_not_a_clean_bill_of_health(trouble, splunk, monkeypatch):
    """Nothing found and nothing asked both read as 0 errors, so the rates were 'within normal range'."""
    vars(splunk).update(trouble)
    findings = await log_stage(monkeypatch)
    assert splunk.searches and findings["status"] == "failed"
    assert "within normal range" not in findings["log_summary"]


async def test_a_day_that_splunk_did_not_answer_is_no_day_without_errors(splunk):
    """Six refused days counted as days with 0 errors, so the usual nine looked like a spike."""
    splunk.log(FAILED_AT - timedelta(minutes=5), 9)
    for day in range(1, 8):
        splunk.log(FAILED_AT - timedelta(days=day, minutes=5), 9)
    splunk.refuses = lambda search: not re.search('earliest="2026-10-(19|20)', search)
    errors = (await rates())["levels"]["ERROR"]
    assert (errors["current_count"], errors["baseline_avg"], errors["anomaly_detected"]) == (9, 9.0, False)


@pytest.mark.parametrize("refused", ['level="WARN" earliest="2026-10-20', 'level="WARN" earliest="2026-10-1'],
                         ids=["the time of the failure", "every day before"])
async def test_a_level_that_was_not_measured_is_named_beside_the_one_that_was(refused, splunk):
    splunk.log(FAILED_AT - timedelta(minutes=5), 8)
    splunk.refuses = lambda search: refused in search
    told = await rates()
    assert (told["anomalous_levels"], list(told["levels"])) == (["ERROR"], ["ERROR"])
    assert told["assessment"].endswith("Not measured, because Splunk refused or did not answer: WARN.")


@pytest.mark.parametrize("cfg", [config(splunk_enabled=False), config(splunk_index="main | delete"), None],
                         ids=["switched off", "no index name", "host not allowed"])
async def test_a_count_that_may_not_be_asked_is_no_count_of_zero(cfg, splunk, monkeypatch):
    async def blocked(_url: str, **_kw: Any) -> str:
        return "private address"

    monkeypatch.setattr(detect_log_anomaly, "egress_block_reason", blocked)
    monkeypatch.setattr(detect_log_anomaly.IntegrationRuntimeConfig, "from_settings", lambda _settings: config())
    assert await detect_log_anomaly._count_splunk_events("checkout", "ERROR", STAMP, STAMP, cfg=cfg) is None
    assert splunk.searches == []


@pytest.mark.parametrize(("tool", "said"), [
    (detect_log_anomaly.detect_log_rate_anomaly, {"assessment": detect_log_anomaly.NOT_ANSWERED_ASSESSMENT}),
    (reconstruct_trace.reconstruct_distributed_trace, {"causal_summary": reconstruct_trace.NOT_ANSWERED_SUMMARY}),
], ids=["rates", "trace"])
async def test_splunk_switched_on_without_an_address_measures_nothing(tool, said, splunk):
    told = json.loads(await ask(tool, {"service_name": "checkout", "timestamp_utc": STAMP}, config(splunk_base_url=None)))
    assert told["error"] == "splunk_not_answered" and said.items() <= told.items()
    assert splunk.searches == []


async def log_stage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The deep run's log stage for one analysed failure of ``checkout`` at 10:00."""
    async def saved(_project_id: Any) -> IntegrationRuntimeConfig:
        return config()

    monkeypatch.setattr("app.services.integration_config_service.runtime_integrations_for", saved)
    stage = LogIntelligenceAgent()
    for bookkeeping in ("mark_stage_running", "mark_stage_done", "log_decision"):
        monkeypatch.setattr(stage, bookkeeping, AsyncMock())
    told = await stage.run({"pipeline_run_id": "pipe-1", "project_id": PROJECT, "failure_clusters": [], "test_run_data": {},
                            "analyses": {"tc-1": {"service_name": "checkout", "timestamp_utc": STAMP}}})
    return told["log_findings"]


async def test_the_first_errors_of_a_healthy_service_are_an_anomaly_and_can_be_stored(splunk, monkeypatch):
    splunk.log(FAILED_AT - timedelta(minutes=5), 8)
    findings = await log_stage(monkeypatch)
    assert findings["log_anomaly"]["anomalous_levels"] == ["ERROR"], "eight against none"
    assert "ANOMALY DETECTED: ERROR rate spiked in service 'checkout'" in findings["log_summary"]
    report = build_decision_intelligence({
        "pipeline_run_id": "pipe-1", "test_run_id": "run-1", "project_id": PROJECT, "failed_test_ids": ["tc-1"],
        "test_run_data": {"total_tests": 2, "passed_tests": 1, "failed_tests": 1, "pass_rate": 50.0}, "log_findings": findings})
    assert json.dumps(report, allow_nan=False), "the ratio to nothing is no number, and JSON has no Infinity"


# ── the trace around the failure ─────────────────────────────────────────────


async def test_a_trace_with_warnings_only_says_that_nothing_failed(splunk):
    splunk.log(FAILED_AT - timedelta(seconds=20), level="WARN", text="slow answer")
    splunk.log(FAILED_AT - timedelta(seconds=10), level="WARN", service="search", text="retry")
    splunk.log(FAILED_AT - timedelta(minutes=2), text="an older error")
    told = json.loads(await ask(reconstruct_trace.reconstruct_distributed_trace,
                                {"timestamp_utc": STAMP, "services": ["checkout", "search"]}))
    assert [step["message"] for step in told["trace_steps"]] == ["slow answer", "retry"]
    assert told["causal_summary"] == "No ERROR-level events found. 2 WARN events across 2 services."


@pytest.mark.parametrize("tool", [
    detect_log_anomaly.detect_log_rate_anomaly, reconstruct_trace.reconstruct_distributed_trace,
    fetch_build_changes.fetch_build_changes], ids=lambda tool: tool.name)
async def test_a_request_the_model_wrote_wrongly_is_said_and_looks_nothing_up(tool, splunk):
    told = json.loads(await ask(tool, "{service: checkout"))
    assert list(told) == ["error"] and "json" in told["error"].lower()
    assert splunk.searches == []


# ── backend errors around the failure ────────────────────────────────────────


async def backend_errors(asked: dict[str, str] | None = None, cfg: Any = None, **bound: Any) -> str:
    """``query_splunk_logs`` as the model calls it; ``bound`` changes the investigation the server bound."""
    context = InvestigationContext(**{**dict(project_id=PROJECT, run_id="run-1", test_case_id="tc-1", test_name="test_pay",
                                             service_name="checkout", timestamp=STAMP, integrations=cfg or config()), **bound})
    token = set_investigation_context(context)
    try:
        return await query_splunk.query_splunk_logs.ainvoke(
            {"service_name": context.service_name, "timestamp_utc": context.timestamp, **(asked or {})})
    finally:
        reset_investigation_context(token)


@pytest.mark.parametrize(("call", "why"), [
    ({"asked": {"service_name": "payroll"}}, "lookup denied: requested scope differs"),
    ({"asked": {"timestamp_utc": "2026-10-19T10:00:00Z"}}, "lookup denied: requested scope differs"),
    ({"cfg": config(splunk_enabled=False)}, "Splunk integration is not configured"),
    ({"cfg": config(splunk_base_url=None)}, "no Splunk base URL is configured"),
    ({"service_name": '"|"'}, "Invalid service name"),
    ({"timestamp": "yesterday"}, "invalid authorized timestamp"),
], ids=["other service", "other time", "switched off", "no address", "no usable name", "no usable time"])
async def test_a_backend_lookup_that_may_not_run_says_why_and_sends_nothing(call, why, splunk):
    assert why in await backend_errors(**call)
    assert splunk.searches == []


@pytest.mark.parametrize(("trouble", "searches", "said"), [
    ({"status": 401}, 1, "Splunk query failed: HTTP 401."), ({"status": 503}, 3, "Splunk query failed: HTTP 503."),
    ({"unreachable": True}, 3, "Splunk query failed: connection refused."),
], ids=["bad token", "busy", "down"])
async def test_a_failed_backend_lookup_is_named_and_never_cited_as_evidence(trouble, searches, said, splunk):
    vars(splunk).update(trouble)
    told = await backend_errors()
    assert told.startswith(said) and "fake-splunk-token" not in told
    assert len(splunk.searches) == searches, "only a passing trouble is tried again"
    assert _tool_observation_references([(SimpleNamespace(tool="query_splunk_logs"), told)]) == []


# ── the stack trace of the raw Allure result ─────────────────────────────────

RESULT = {
    "uuid": "5f0c-allure-result", "name": "pays by card", "status": "broken", "start": 1000, "stop": 4500,
    "statusDetails": {"message": "card service did not answer", "trace": "PaymentError at pay.py:41\n" + "x" * 4000},
    "steps": [{"name": "open the cart", "status": "passed"}, {"name": "press pay", "status": "broken"},
              {"name": "see the receipt", "status": "skipped"}],
    "attachments": [{"name": "screen", "source": "a.png"}, {"name": "log", "source": "a.txt"}],
}


@pytest.fixture
def raw_results(monkeypatch):
    """The ``raw_allure_json`` collection: whole-document upserts and equality filters."""
    stored: list[dict[str, Any]] = []

    class Collection:
        async def bulk_write(self, operations: list[Any], ordered: bool = True) -> None:
            for operation in operations:
                stored[:] = [doc for doc in stored if not operation._filter.items() <= doc.items()]
                stored.append(dict(operation._doc["$set"]))

        async def find_one(self, wanted: dict[str, Any]) -> dict[str, Any] | None:
            return next((doc for doc in stored if wanted.items() <= doc.items()), None)

    mongo = {ingestion.Collections.RAW_ALLURE_JSON: Collection()}
    monkeypatch.setattr(ingestion, "get_mongo_db", lambda: mongo)
    monkeypatch.setattr(fetch_stacktrace, "get_mongo_db", lambda: mongo)
    return stored


async def stack_trace(test_case_id: str, run_id: str = "run-1") -> str:
    token = set_investigation_context(InvestigationContext(
        project_id=PROJECT, run_id=run_id, test_case_id=test_case_id, test_name="pays by card"))
    try:
        return await fetch_stacktrace.fetch_allure_stacktrace.ainvoke({"test_case_id": test_case_id})
    finally:
        reset_investigation_context(token)


async def test_the_raw_result_gives_the_message_the_trace_and_the_step_that_broke(raw_results):
    raw_results += [{"test_case_id": "tc-1", "test_run_id": "run-1", "raw_result": RESULT},
                    {"test_case_id": "tc-2", "test_run_id": "run-1", "raw_result": {"name": "bare", "status": "failed"}}]
    told = await stack_trace("tc-1")
    assert "Test: pays by card\nStatus: broken\nDuration: 3500ms\n\nError Message:\ncard service did not answer\n" in told
    assert "PaymentError at pay.py:41" in told and "x" * 3000 not in told, "a long trace is cut"
    assert "Failed Steps:\n  - [broken] press pay\n\nAttachments: 2 attachment(s)" in told
    bare = await stack_trace("tc-2")
    assert "No error message" in bare and "(no failed steps recorded)" in bare and "No attachments" in bare


@pytest.mark.parametrize("details", [None, {}, {"message": None, "trace": None}, {"message": "", "trace": ""}])
async def test_an_error_detail_left_empty_is_said_in_words(raw_results, details):
    raw_results.append({"test_case_id": "tc-1", "test_run_id": "run-1",
                        "raw_result": {"name": "bare", "status": "failed", "statusDetails": details}})
    told = await stack_trace("tc-1")
    assert "No error message" in told and "No stack trace available" in told and "None" not in told


async def test_the_result_of_another_run_is_not_shown_for_this_one(raw_results):
    raw_results.append({"test_case_id": "tc-1", "test_run_id": "run-0", "raw_result": RESULT})
    told = await stack_trace("tc-1")
    assert told == "No Allure result found for test_case_id: tc-1"


@pytest.fixture
async def dropped(raw_results, monkeypatch):
    """The one test of a build whose Allure folder was dropped into the bucket, taken in by the real ingestion."""
    async def listed(prefix: str) -> list[dict[str, Any]]:
        return [{"Key": f"{prefix}5f0c-result.json", "Size": 900}] if prefix.endswith("allure/") else []

    async def content(_key: str) -> bytes:
        return json.dumps(RESULT).encode()

    monkeypatch.setattr(ingestion, "get_storage_provider", lambda: SimpleNamespace(list_objects=listed, get_object_content=content))
    for needs_redis in ("services.cache_service.invalidate_analytics_cache", "streams.live_fanout.publish_live_notification",
                        "services.feature_flags.is_enabled"):
        monkeypatch.setattr(f"app.{needs_redis}", AsyncMock(return_value=False))
    async with open_world() as sessions:
        monkeypatch.setattr(postgres, "get_session_factory", lambda: sessions)
        monkeypatch.setattr(postgres, "AsyncSessionLocal", postgres._session_factory_proxy, raising=False)
        project = await add_project(sessions)
        await ingestion.process_sentinel(SentinelFile(project_id=str(project), build_number="101"), "drops/101/")
        async with sessions() as db:
            [case] = (await db.execute(select(m.TestCase))).scalars().all()
        yield case


async def test_a_dropped_allure_result_is_stored_as_a_test_and_as_it_was_written(dropped, raw_results):
    assert (dropped.test_name, dropped.status, dropped.error_message) == ("pays by card", "BROKEN", "card service did not answer")
    assert dropped.stack_trace.startswith("PaymentError at pay.py:41")
    [document] = raw_results
    assert document["test_run_id"] == str(dropped.test_run_id)
    assert document["raw_result"]["steps"][1] == {"name": "press pay", "status": "broken"}


async def test_the_first_step_of_an_investigation_finds_the_trace_that_was_ingested(dropped):
    """Filed under the id of the Allure result, looked up by the id of the test's row: never found."""
    assert "PaymentError at pay.py:41" in await stack_trace(str(dropped.id), str(dropped.test_run_id))


@pytest.mark.parametrize("raw_result", ["never stored", "out of reach"])
async def test_without_its_raw_result_a_test_answers_with_what_its_row_keeps(raw_result, dropped, raw_results, monkeypatch):
    """An upload over HTTP and a live session store no raw result; the document store may also be down."""
    if raw_result == "never stored":
        raw_results.clear()
    else:
        monkeypatch.setattr(fetch_stacktrace, "get_mongo_db", document_store_down)
    told = await stack_trace(str(dropped.id), str(dropped.test_run_id))
    assert "Test: pays by card\nStatus: broken\nDuration: 3500ms\n\nError Message:\ncard service did not answer\n" in told
    assert "PaymentError at pay.py:41" in told and "x" * 3000 not in told, "a long trace is cut"


def document_store_down() -> Any:
    raise ConnectionError("document store unreachable")


async def test_a_trace_that_could_not_be_looked_up_is_no_missing_trace_and_no_evidence(raw_results, monkeypatch):
    monkeypatch.setattr(fetch_stacktrace, "get_mongo_db", document_store_down)
    told = await stack_trace("tc-1")
    assert told == "Stack trace lookup unavailable: the stored test results could not be read."
    assert _tool_observation_references([(SimpleNamespace(tool="fetch_allure_stacktrace"), told)]) == []


# ── what changed between the last good and the first flaky build ─────────────


@pytest.fixture
async def hosts(monkeypatch):
    """Two projects that both have builds 100 and 101; the flaky test's project keeps its code on GitLab."""
    aware_datetimes(monkeypatch)
    fake, project, other = FakeState(), uuid.uuid4(), uuid.uuid4()
    box = SimpleNamespace(fake=fake, project=project, down=False, refuses=False)
    contract = httpx.ASGITransport(app=create_app(fake))

    async def answer(request: httpx.Request) -> httpx.Response:
        if box.down:
            raise httpx.ConnectError("connection refused")
        if box.refuses:
            return httpx.Response(403, json={"message": "no"})
        return await contract.handle_async_request(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))

    async def allowed(_url: str, **_kw: Any) -> None:
        return None

    async def flag(name: str, *, project_id: Any = None, **_kw: Any) -> bool:
        return project_id == project

    async def secret(_db: Any, scope: str, key: str) -> str | None:
        return {("gitlab_integration", f"project:{project}:pat"): fake.gitlab_token,
                ("github_integration", f"project:{project}:pat"): "fake-gh-pat"}.get((scope, key))

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(fetch_build_changes, "get_http_client", lambda *_scope: client)
    monkeypatch.setattr(fetch_build_changes, "egress_block_reason", allowed)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", flag)
    monkeypatch.setattr(secret_service, "read_secret", secret)
    async with sqlite_sessions(m.TestRun, m.GitHubIntegration, m.GitLabIntegration) as sessions:
        monkeypatch.setattr(fetch_build_changes, "AsyncSessionLocal", sessions)
        async with sessions() as db:
            for owner, build, hour in ((other, "100", 1), (other, "101", 2), (project, "100", 9), (project, "101", 10)):
                db.add(m.TestRun(project_id=owner, build_number=build, jenkins_job="nightly",
                                 created_at=datetime(2026, 10, 20, hour, 30, tzinfo=timezone.utc)))
            await db.commit()

        async def connect(integration: Any) -> None:
            async with sessions() as db:
                db.add(integration)
                await db.commit()

        box.connect = connect
        yield box


async def changes(project: uuid.UUID) -> dict[str, Any]:
    return json.loads(await ask(fetch_build_changes.fetch_build_changes, {
        "test_fingerprint": "fp-1", "stable_build_number": "100", "flaky_build_number": "101", "project_id": str(project)}))


async def test_a_gitlab_project_gets_the_commits_between_its_own_two_builds(hosts):
    await hosts.connect(m.GitLabIntegration(project_id=hosts.project, enabled=True, base_url="https://gitlab.fake.test",
                                            project_path="group/api-gateway"))
    told = await changes(hosts.project)
    [commit] = told["commits"]
    assert (commit["message"], commit["author"]) == ("Retry upstream on 503", "Omar Haddad")
    assert told["github_status"] is None
    assert told["change_summary"] == (
        f"Found 1 commits between stable build '100' and first-flaky build '101': [{commit['sha']}] "
        "Retry upstream on 503 by Omar Haddad")


@pytest.mark.parametrize(("trouble", "asked"), [("switched off", 0), ("no such project", 1), ("down", 0)])
async def test_a_gitlab_that_cannot_be_read_gives_unavailable_commits_and_not_none(trouble, asked, hosts):
    hosts.down = trouble == "down"
    path = "group/moved-away" if trouble == "no such project" else "group/api-gateway"
    await hosts.connect(m.GitLabIntegration(project_id=hosts.project, enabled=trouble != "switched off",
                                            base_url="https://gitlab.fake.test", project_path=path))
    told = await changes(hosts.project)
    assert told["commits"] == [] and len(hosts.fake.requests) == asked
    assert "commits unavailable for this project" in told["change_summary"]


@pytest.mark.parametrize("trouble", ["down", "refuses", "blocked"])
@pytest.mark.parametrize("host", ["GitHub", "GitLab"])
async def test_a_host_that_did_not_answer_is_named_with_the_reason(host, trouble, hosts, monkeypatch):
    if trouble == "blocked":
        async def blocked(_url: str, **_kw: Any) -> str:
            return "private address"

        monkeypatch.setattr(fetch_build_changes, "egress_block_reason", blocked)
    else:
        setattr(hosts, trouble, True)
    await hosts.connect(
        m.GitHubIntegration(project_id=hosts.project, enabled=True, api_base_url="https://ghe.fake.test/api/v3",
                            repo_owner="acme", repo_name="payments", has_pat=True) if host == "GitHub" else
        m.GitLabIntegration(project_id=hosts.project, enabled=True, base_url="https://gitlab.fake.test",
                            project_path="group/api-gateway"))
    told = await changes(hosts.project)
    assert (told["github_status"], told["commits"]) == (f"{host.lower()}_not_answered", [])
    assert told["change_summary"].startswith(
        f"{host} commits unavailable for this project ({host} refused or did not answer the request for commits).")


async def test_a_github_that_refuses_the_token_is_not_a_window_without_commits(hosts):
    hosts.fake.revoked_github_tokens.add("fake-gh-pat")
    await hosts.connect(m.GitHubIntegration(project_id=hosts.project, enabled=True, api_base_url="https://ghe.fake.test/api/v3",
                                            repo_owner="acme", repo_name="payments", has_pat=True))
    told = await changes(hosts.project)
    assert [call["auth"] for call in hosts.fake.requests] == ["bad"]
    assert "No GitHub commits were found" not in told["change_summary"]
    assert (told["github_status"], told["commits"]) == ("github_not_answered", [])


@pytest.mark.parametrize("host", ["GitHub", "GitLab"])
async def test_a_window_that_was_read_and_is_empty_has_no_commits(host, hosts):
    """A GitLab project without commits in the window was told that it has no GitHub integration."""
    if host == "GitHub":
        hosts.fake.github_commits.clear()
        await hosts.connect(m.GitHubIntegration(project_id=hosts.project, enabled=True, api_base_url="https://ghe.fake.test/api/v3",
                                                repo_owner="acme", repo_name="payments", has_pat=True))
    else:
        hosts.fake.gitlab_commits.clear()
        await hosts.connect(m.GitLabIntegration(project_id=hosts.project, enabled=True, base_url="https://gitlab.fake.test",
                                                project_path="group/api-gateway"))
    told = await changes(hosts.project)
    assert [call["auth"] for call in hosts.fake.requests] == ["ok"]
    assert (told["github_status"], told["commits"]) == (None, [])
    assert told["change_summary"].startswith(f"No {host} commits were found in this window. ")
