"""run_investigation, its failure paths and the reaper, on real rows (in-memory SQLite).

The real graph runs: plan, five hypotheses, synthesis, the terminal write. Offline by default (no model); one
test scripts the model behind the app's own ``BudgetedLLM``. Replaced: the event emitter, the websocket
broadcast, the Mongo mirror of the ledger row and the review-request staging (its own tests).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.agents import base
from app.agents.investigator import persistence, workflow
from app.core.config import settings
from app.db import postgres
from app.models.postgres import (
    AgentChildDispatchOutbox,
    AgentInvestigation,
    AgentPipelineRun,
    AgentRun,
    AgentStageResult,
    AIAnalysis,
    FailureCluster,
    FlakyCoachResult,
    TestCase,
    TestRun,
    TestSuiteOwner,
)
from app.services.agent_planner import compute_cluster_scope_sha256
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, aware_datetimes, one_at_a_time, sqlite_sessions

P, Q, RUN = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99), uuid.UUID(int=3 << 99)
STAGES = workflow._INVESTIGATION_STAGES
BUDGET = {"max_llm_calls": 10, "max_tokens": 1_000_000, "max_cost_usd": 50.0, "max_seconds": 300}
NO_SPEND = {"ledger_version": 2, "llm_calls": 0, "tokens": 0, "cost_usd": 0.0, "seconds": 0.0, "reservations": {},
            "completed_reservations": {}}


class World:
    def __init__(self, sessions, events):
        self.sessions, self.events = sessions, events

    async def add(self, *rows):
        async with self.sessions() as db:
            db.add_all(rows)
            await db.commit()

    async def all(self, model):
        async with self.sessions() as db:
            return (await db.execute(select(model))).scalars().all()

    async def investigation(self, status="queued", **fields):
        row = AgentInvestigation(**{
            "id": uuid.uuid4(), "project_id": P, "run_id": RUN, "status": status, "budget": BUDGET, "mode": "suggest",
            "spend": dict(NO_SPEND), "hypotheses": [], "cluster_member_test_ids": [], **fields})
        await self.add(row)
        return str(row.id)

    async def read(self, investigation_id):
        async with self.sessions() as db:
            return await db.get(AgentInvestigation, uuid.UUID(investigation_id))

    async def stages(self):
        return {row.stage_name: row for row in await self.all(AgentStageResult)}


def failing(name, *, run=RUN, suite="checkout", error="AssertionError: 1 != 2", status="FAILED", **kw):
    return TestCase(id=kw.pop("id", uuid.uuid4()), test_run_id=run, test_name=name, suite_name=suite, status=status,
                    test_fingerprint=f"fp-{name}", error_message=error, **kw)


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    aware_datetimes(monkeypatch)
    events = EventLog()

    async def quiet(*_a, **_k):
        return None

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    for module in (base, workflow):
        monkeypatch.setattr(module, "emit_event", events.emit)
    monkeypatch.setattr(base.BaseAgent, "broadcast_progress", quiet)
    async def off(*_a, **_k):
        return False

    def no_redis():
        raise ConnectionError("no redis in this test")

    monkeypatch.setattr("app.db.redis_client.get_redis", no_redis)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", off)
    monkeypatch.setattr("app.services.review_request_service.stage_run_review_request", quiet)
    async with sqlite_sessions(
        AgentChildDispatchOutbox, AgentInvestigation, AgentPipelineRun, AgentRun, AgentStageResult, AIAnalysis,
        FailureCluster, FlakyCoachResult, TestCase, TestRun, TestSuiteOwner,
    ) as plain:
        sessions = one_at_a_time(plain)
        for module in (base, workflow, persistence, postgres):
            monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        w = World(sessions, events)
        await w.add(TestRun(id=RUN, project_id=P, build_number="b-1", branch="feature", status="FAILED",
                            total_tests=4, failed_tests=2))
        yield w


# ── A whole run ──────────────────────────────────────────────────────────────


async def test_an_infrastructure_outage_is_named_and_every_stage_is_recorded(world):
    await world.add(*[failing(f"t{i}", suite=f"s{i}", error="Connection refused: ECONNREFUSED") for i in range(4)])
    investigation_id = await world.investigation()
    await workflow.run_investigation(investigation_id)

    row = await world.read(investigation_id)
    assert (row.status, row.error) == ("completed", None)
    assert row.verdict["primary_cause"] == "infra"
    assert {h["id"] for h in row.hypotheses} == {"infra", "commit", "environment", "known_flaky", "regression"}
    assert {name: stage.status for name, stage in (await world.stages()).items()} == dict.fromkeys(STAGES, "completed")
    [pipeline] = await world.all(AgentPipelineRun)
    assert (pipeline.status, pipeline.workflow_type) == ("completed", "investigation")
    [ledger] = await world.all(AgentRun)
    assert (ledger.status, ledger.project_id, ledger.actions_taken) == ("completed", P, [])
    assert row.spend["llm_calls"] == 0, "offline: no model may be called"


async def test_a_second_delivery_does_not_run_it_twice(world):
    investigation_id = await world.investigation()
    await workflow.run_investigation(investigation_id)
    assert await workflow.run_investigation(investigation_id) == {"skipped": "status_completed"}
    assert len(await world.all(AgentRun)) == 1


async def test_an_unknown_investigation_is_skipped(world):
    assert await workflow.run_investigation(str(uuid.uuid4())) == {"skipped": "not_found"}
    assert await world.all(AgentPipelineRun) == []


@pytest.mark.parametrize("kind", ["another project's run", "a deleted run"])
async def test_an_investigation_may_only_read_a_run_of_its_own_project(world, kind):
    investigation_id = await world.investigation(
        **({"project_id": Q} if kind.startswith("another") else {"run_id": uuid.uuid4()}))
    assert await workflow.run_investigation(investigation_id) == {"skipped": "run_ownership_invalid"}
    row = await world.read(investigation_id)
    assert (row.status, row.verdict, row.hypotheses) == ("failed", None, [])
    assert "ownership" in row.error


async def test_a_cancelled_investigation_ends_cancelled_without_a_verdict(world):
    investigation_id = await world.investigation(cancel_requested=True)
    await workflow.run_investigation(investigation_id)
    row = await world.read(investigation_id)
    assert (row.status, row.hypotheses) == ("cancelled", [])
    assert [run.status for run in await world.all(AgentRun)] == ["cancelled"]
    [pipeline] = await world.all(AgentPipelineRun)
    assert pipeline.status == "failed" and "cancel" in pipeline.error


# ── A run that fails ─────────────────────────────────────────────────────────


async def test_a_graph_failure_is_recorded_as_failed_and_carries_no_secret(world, monkeypatch):
    async def explode(_state):
        raise RuntimeError("cannot reach db for user@example.com")

    monkeypatch.setattr(workflow, "_run_investigator_graph", explode)
    investigation_id = await world.investigation()
    with pytest.raises(RuntimeError) as raised:
        await workflow.run_investigation(investigation_id)

    row = await world.read(investigation_id)
    assert (row.status, row.verdict) == ("failed", None)
    assert row.completed_at is not None
    assert "RuntimeError" in row.error
    assert "user@example.com" not in row.error + str(raised.value)
    assert [run.status for run in await world.all(AgentRun)] == ["failed"]
    assert "completed" not in {stage.status for stage in (await world.stages()).values()}
    assert world.events.types()[-1] == "error_occurred"
    assert "pipeline_completed" not in world.events.types()


async def test_a_failure_before_the_graph_does_not_leave_it_running(world, monkeypatch):
    async def explode(*_a):
        raise ConnectionError("no database")

    monkeypatch.setattr(workflow, "_create_stage_rows", explode)
    investigation_id = await world.investigation()
    with pytest.raises(RuntimeError, match="ConnectionError"):
        await workflow.run_investigation(investigation_id)
    assert (await world.read(investigation_id)).status == "failed"


# ── The model, behind the app's own wrapper ──────────────────────────────────


@pytest.fixture
async def model(world, monkeypatch):
    """A scripted model behind BudgetedLLM; the list holds each prompt that reached it."""
    from langchain_core.language_models import FakeListChatModel

    from app.services import llm_circuit_breaker, llm_factory

    prompts = []

    class Scripted(FakeListChatModel):
        def _call(self, messages, *args, **kwargs):
            prompts.append(messages[0].content)
            return super()._call(messages, *args, **kwargs)

    async def scripted(**_kwargs):
        reply = '{"narrative": "The cluster was down."}'
        return llm_factory.BudgetedLLM(Scripted(responses=[reply]), provider="ollama", model="scripted")

    async def allowed(*_a, **_k):
        return None

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(settings, "LLM_CLUSTER_MAX_CONCURRENT", 0)
    monkeypatch.setattr(llm_factory, "get_llm", scripted)
    monkeypatch.setattr(llm_circuit_breaker, "require_available", allowed)
    monkeypatch.setattr(llm_circuit_breaker.LLMCircuitBreaker, "record_success", staticmethod(allowed))
    await world.add(*[failing(f"t{i}", suite=f"s{i}", error="ECONNREFUSED") for i in range(4)])
    return prompts


async def test_every_reservation_is_settled_when_a_run_with_a_model_ends(world, model):
    investigation_id = await world.investigation()
    await workflow.run_investigation(investigation_id)
    row = await world.read(investigation_id)
    assert (row.status, row.verdict["primary_cause"]) == ("completed", "infra")
    assert model, "the model was never asked"
    assert row.spend["reservations"] == {} and row.spend["tokens"] > 0


async def test_the_model_weighs_every_hypothesis_and_writes_the_narrative(world, model):
    investigation_id = await world.investigation()
    await workflow.run_investigation(investigation_id)
    row = await world.read(investigation_id)
    assert "The cluster was down." in row.verdict["narrative"]
    assert row.spend["llm_calls"] == len(model) == 6, "five hypotheses and the synthesis, one call each"
    [pipeline] = await world.all(AgentPipelineRun)
    assert pipeline.execution_metadata["budget_spend"]["llm_calls"] == 6, "the pipeline shows the same count"


async def test_only_calls_that_reached_the_model_are_booked(world, model, monkeypatch):
    from app.services import llm_circuit_breaker

    asked = []

    async def open_after_three(provider, base_url):
        asked.append(provider)
        if len(asked) > 3:
            raise llm_circuit_breaker.CircuitBreakerOpen(llm_circuit_breaker.scope_for(provider, base_url), 30)

    monkeypatch.setattr(llm_circuit_breaker, "require_available", open_after_three)
    investigation_id = await world.investigation()
    await workflow.run_investigation(investigation_id)
    spend = (await world.read(investigation_id)).spend
    assert len(asked) == 6 and spend["llm_calls"] == len(model) == 3
    booked = [receipt["actual_tokens"] for receipt in spend["completed_reservations"].values()]
    assert (len(booked), booked.count(0), spend["tokens"]) == (6, 3, sum(booked))


# ── Reaping ──────────────────────────────────────────────────────────────────


def ago(**kw):
    return datetime.now(timezone.utc) - timedelta(**kw)


async def test_only_an_investigation_past_its_own_budget_is_reaped(world):
    """One run-scoped investigation may be active per run, so each row gets its own run."""
    rows = {
        "stuck": dict(status="running", started_at=ago(hours=1)),
        "stuck writing": dict(status="synthesizing", started_at=ago(hours=1)),
        "long budget": dict(status="running", started_at=ago(hours=1), budget={**BUDGET, "max_seconds": 7200}),
        "fresh": dict(status="running", started_at=ago(seconds=30)),
        "waiting": dict(status="queued", created_at=ago(hours=1)),
        "done": dict(status="completed", started_at=ago(hours=1)),
    }
    ids = {name: await world.investigation(run_id=uuid.uuid4(), **fields) for name, fields in rows.items()}
    assert await workflow.reap_stale_investigations() == {"checked": 4, "reaped": 2}

    after = {name: await world.read(investigation_id) for name, investigation_id in ids.items()}
    assert {name: row.status for name, row in after.items()} == {
        "stuck": "failed", "stuck writing": "failed", "long budget": "running", "fresh": "running",
        "waiting": "queued", "done": "completed"}
    assert "lease expired" in after["stuck"].error
    assert await workflow.reap_stale_investigations() == {"checked": 2, "reaped": 0}


async def test_reaping_charges_what_a_dead_worker_had_reserved(world):
    investigation_id = await world.investigation("running", started_at=ago(hours=1))
    reservation = await persistence.reserve_investigation_budget(
        investigation_id, reservation_id="r-1", llm_calls=1, tokens=500, reserved_cost_usd=0.25)
    assert reservation.allowed
    await workflow.reap_stale_investigations()
    spend = (await world.read(investigation_id)).spend
    assert (spend["llm_calls"], spend["tokens"], spend["cost_usd"], spend["reservations"]) == (1, 500, 0.25, {})


async def test_a_reaped_investigation_stays_failed_when_its_worker_wakes_up(world):
    investigation_id = await world.investigation("failed", completed_at=ago(minutes=1), error="lease expired")
    await workflow.synthesis_node({"investigation_id": investigation_id, "pipeline_run_id": str(uuid.uuid4()),
                                   "cancelled": True, "hypotheses": [], "bundle": {}})
    assert (await world.read(investigation_id)).status == "failed"


# ── The evidence bundle ──────────────────────────────────────────────────────


async def bundle_for(world, investigation_id):
    return await workflow._gather_bundle(await world.read(investigation_id))


async def test_the_bundle_holds_this_runs_failures_and_this_projects_history(world):
    owner = uuid.uuid4()
    baseline = uuid.uuid4()
    old = failing("old")
    await world.add(
        old, failing("new", error="connect ECONNREFUSED 10.0.0.1"), failing("fine", status="PASSED"),
        failing("crash", status="BROKEN", suite="search"),
        TestRun(id=baseline, project_id=P, build_number="b-0", branch="main", status="FAILED"),
        TestRun(id=uuid.uuid4(), project_id=Q, build_number="q", branch="main", status="PASSED"),
        failing("old", run=baseline),
        AIAnalysis(test_case_id=old.id, failure_category="PRODUCT_BUG"),
        FlakyCoachResult(project_id=P, failure_rate=0.5, test_fingerprint="fp-old", test_name="old"),
        FlakyCoachResult(project_id=Q, failure_rate=0.5, test_fingerprint="fp-new", test_name="new"),
        TestSuiteOwner(project_id=P, suite_name="checkout", owner_user_id=owner),
        TestSuiteOwner(project_id=Q, suite_name="search", owner_user_id=uuid.uuid4()),
        FailureCluster(test_run_id=RUN, cluster_id="cl_001", label="refused", member_test_ids=[str(old.id)]),
        FailureCluster(test_run_id=baseline, cluster_id="cl_009", label="other run", member_test_ids=["x"]),
    )
    bundle = await bundle_for(world, await world.investigation())
    assert {f["test_name"]: f["category"] for f in bundle["failures"]} == {
        "old": "PRODUCT_BUG", "new": None, "crash": None}
    assert all("error_text" not in f for f in bundle["failures"]), "raw errors stay out of the bundle"
    counts = bundle["failure_counts"]
    assert (counts["total"], counts["failed"], counts["broken"], counts["distinct_failing_suites"]) == (3, 2, 1, 2)
    assert bundle["baseline"]["build_number"] == "b-0", "the baseline must be this project's"
    assert bundle["flaky_fingerprints"] == ["fp-old"]
    assert bundle["suite_owners"] == {"checkout": str(owner)}
    assert [(c["cluster_id"], c["size"]) for c in bundle["clusters"]] == [("cl_001", 1)]
    assert bundle["infra_keyword_matches"] == 1
    assert bundle["infra_rule_hits"][0]["test_name"] == "new"


async def test_a_missing_run_or_a_broken_source_gives_an_empty_section_not_an_error(world, monkeypatch):
    async def broken(*_a, **_k):
        raise ConnectionError("source is down")

    for name in ("_select_baseline", "_flaky_fingerprints"):
        monkeypatch.setattr(f"app.services.github_pr_comment_service.{name}", broken)
    await world.add(failing("a"))
    bundle = await bundle_for(world, await world.investigation())
    assert (bundle["baseline"], bundle["compare"], bundle["flaky_fingerprints"]) == (None, None, [])
    assert len(bundle["failures"]) == 1
    gone = await bundle_for(world, await world.investigation(run_id=uuid.uuid4()))
    assert (gone["run"], gone["failures"]) == (None, [])


@pytest.mark.parametrize("own_run", [True, False])
async def test_a_cluster_investigation_reads_only_its_cluster_and_only_in_its_own_run(world, own_run):
    parent, member, run_id = uuid.uuid4(), failing("in"), RUN if own_run else uuid.uuid4()
    cluster = FailureCluster(id=uuid.uuid4(), test_run_id=RUN, pipeline_run_id=parent, cluster_id="cl_001",
                             label="x", member_test_ids=[str(member.id)])
    digest = compute_cluster_scope_sha256(
        project_id=str(P), run_id=str(run_id), parent_pipeline_run_id=str(parent),
        failure_cluster_id=str(cluster.id), member_test_ids=[str(member.id)])
    investigation_id = await world.investigation(
        run_id=run_id, scope_type="failure_cluster", failure_cluster_id=cluster.id, cluster_scope_sha256=digest,
        parent_pipeline_run_id=parent, cluster_member_test_ids=[str(member.id)])
    await world.add(member, failing("out"), cluster)
    if own_run:
        bundle = await bundle_for(world, investigation_id)
        assert [f["test_name"] for f in bundle["failures"]] == ["in"]
        assert bundle["scope"]["member_count"] == 1
    else:
        await world.add(TestRun(id=run_id, project_id=P, build_number="b-2", status="FAILED"))
        with pytest.raises(ValueError, match="authority is unavailable"):
            await bundle_for(world, investigation_id)


def test_infra_hits_count_every_test_once_and_list_at_most_five():
    failures = [{"test_name": f"t{i}", "error_text": "ECONNREFUSED connection refused timeout"} for i in range(7)]
    matched, hits = workflow._infra_keyword_hits([*failures, {"test_name": "x", "error_text": None},
                                                  {"test_name": "y", "error_text": "expected 1 got 2"}])
    assert matched == 7
    assert [hit["test_name"] for hit in hits] == [f"t{i}" for i in range(5)]


# ── Row writers ──────────────────────────────────────────────────────────────


async def test_a_hypothesis_replaces_its_placeholder_and_no_other(world):
    pending = [{"id": "infra", "status": "pending"}, {"id": "commit", "status": "pending"}]
    one, other = await world.investigation(hypotheses=pending), await world.investigation(
        run_id=uuid.uuid4(), hypotheses=pending)
    await persistence.persist_hypothesis(one, {"id": "commit", "status": "validated"})
    await persistence.persist_hypothesis(one, {"id": "extra", "status": "validated"})
    assert [(h["id"], h["status"]) for h in (await world.read(one)).hypotheses] == [
        ("infra", "pending"), ("commit", "validated"), ("extra", "validated")]
    assert (await world.read(other)).hypotheses == pending


async def test_a_broken_progress_write_does_not_fail_the_investigation(world, monkeypatch):
    def down():
        raise ConnectionError("database went away")

    investigation_id = await world.investigation()
    monkeypatch.setattr(persistence, "AsyncSessionLocal", down)
    await persistence.persist_hypothesis(investigation_id, {"id": "infra"})
    await persistence.set_investigation_status(investigation_id, "synthesizing")
    assert await persistence.is_cancel_requested(investigation_id) is False
    assert (await world.read(investigation_id)).status == "queued"


async def test_the_first_start_time_is_kept(world):
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    investigation_id = await world.investigation()
    await persistence.set_investigation_status(investigation_id, "running", started_at=first)
    await persistence.set_investigation_status(investigation_id, "synthesizing", started_at=first + timedelta(1))
    row = await world.read(investigation_id)
    assert (row.status, row.started_at) == ("synthesizing", first)


async def test_a_reservation_from_another_project_or_run_is_refused(world):
    investigation_id = await world.investigation()
    for scope in ({"project_id": str(Q)}, {"run_id": str(uuid.uuid4())}):
        refused = await persistence.reserve_investigation_budget(
            investigation_id, reservation_id="r", llm_calls=1, tokens=1, **scope)
        assert (refused.allowed, refused.stop_reason) == (False, "budget_reservation_identity_mismatch")
    missing = await persistence.reserve_investigation_budget(
        str(uuid.uuid4()), reservation_id="r", llm_calls=1, tokens=1)
    assert missing.stop_reason == "investigation_not_found"
    assert await persistence.settle_investigation_budget(
        investigation_id, missing, actual_llm_calls=1, actual_tokens=1) is False
    assert (await world.read(investigation_id)).spend == NO_SPEND
