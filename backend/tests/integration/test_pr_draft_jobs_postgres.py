"""PostgreSQL claims and replay safety with the smallest worker pool."""

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import (
    AgentRun,
    ChangeDelivery,
    ChangeRequestSettings,
    ChangeSnapshot,
    GenerationBatch,
)
from app.routers.change_requests import router
from app.services import (
    change_snapshots as snapshots,
    llm_circuit_breaker,
    pr_draft_jobs as jobs,
    pr_draft_model as model,
    pr_draft_queue as queue,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.services.test_pr_draft_generation import answer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def response(content):
    return SimpleNamespace(
        content=content,
        usage_metadata={"input_tokens": 130, "output_tokens": 51, "total_tokens": 181},
    )


async def age(w, seconds=60):
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.updated_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)


@pytest.fixture
async def job(ready, monkeypatch):
    w = ready
    engine = create_async_engine(
        os.environ["TESTLOOKUP_POSTGRES_TEST_DSN"],
        pool_size=1,
        max_overflow=0,
        pool_timeout=1,
    )
    w.worker = async_sessionmaker(engine, expire_on_commit=False)
    w.config = dict(
        provider="openai",
        model="gpt-4o-mini",
        max_tokens=4096,
        temperature=0.2,
        openai_api_key="fake",
    )
    monkeypatch.setattr(
        model.ai_config_resolver,
        "get_effective_ai_config",
        AsyncMock(return_value=w.config),
    )
    monkeypatch.setattr(model.llm_pricing, "_overrides", lambda: [])
    monkeypatch.setattr(
        jobs.pr_draft_material.defect_jira_service,
        "resolve_jira_config",
        AsyncMock(return_value={"enabled": False}),
    )
    monkeypatch.setattr(
        jobs.pr_draft_persistence.faithfulness,
        "_feature_enabled",
        AsyncMock(return_value=False),
    )

    async def read(repository, number):
        assert (repository, number) == ("acme/demo", 11)
        assert engine.pool.checkedout() == 0
        return w.source

    w.read = AsyncMock(side_effect=read)
    monkeypatch.setattr(
        jobs.github_change_source,
        "for_project",
        AsyncMock(return_value=SimpleNamespace(read=w.read)),
    )

    async def complete(messages):
        assert engine.pool.checkedout() == 0
        assert model.budget.current_cost_scope() == str(w.pid)
        assert [m.type for m in messages] == ["system", "human"]
        return response(json.dumps(answer()))

    w.inner = SimpleNamespace(ainvoke=AsyncMock())
    w.llm = model.llm_factory.BudgetedLLM(
        w.inner, provider="openai", model="gpt-4o-mini"
    )
    w.call = AsyncMock(side_effect=complete)
    monkeypatch.setattr(w.llm, "ainvoke", w.call)
    monkeypatch.setattr(model.llm_factory, "get_llm", AsyncMock(return_value=w.llm))
    try:
        await age(w)
        yield w
    finally:
        await engine.dispose()


async def snapshot(w):
    async with w.sessions() as db:
        return await db.get(ChangeSnapshot, w.snapshot)


async def ledger(w):
    async with w.sessions() as db:
        return (await db.scalars(select(AgentRun).filter_by(project_id=w.pid))).one()


async def test_runs_once_on_single_connection_and_commits_usage(job):
    w = job
    assert await jobs.run_one(w.worker) == "drafted"
    assert await jobs.run_one(w.worker) == "idle"
    row = await snapshot(w)
    assert row.state == "drafted" and not row.generation_deadline
    w.call.assert_awaited_once()
    assert not model.budget.current_cost_scope()
    run = await ledger(w)
    assert run.status == "completed" and run.tokens == 181 and run.cost_usd > 0
    assert run.usage_status == "reported"
    assert run.prompt_registry_digest and "gpt-4o-mini" in run.summary
    assert queue.get_prompt(jobs.generation.PROMPT).version_tag in run.summary
    async with w.sessions() as db:
        batch = (
            await db.scalars(select(GenerationBatch).filter_by(project_id=w.pid))
        ).one()
        assert batch.change_snapshot_id == row.id and batch.change_attempt == 1


async def test_debounce_and_concurrent_project_claims(job):
    w = job
    await age(w, 0)
    assert await jobs.run_one(w.worker) == "idle"
    await age(w)
    async with w.sessions.begin() as db:
        other = await snapshots.observe(
            db,
            w.pid,
            w.source.change.model_copy(
                update={
                    "number": 12,
                    "url": "https://github.com/acme/demo/pull/12",
                }
            ),
        )
        other.updated_at = datetime.now(timezone.utc) - timedelta(seconds=40)
    claims = await asyncio.gather(*(queue.claim(w.sessions) for _ in range(5)))
    assert [x.snapshot for x in claims if x] == [w.snapshot]
    assert await queue.claim(w.sessions) is None
    w.call.assert_not_awaited()


@pytest.mark.parametrize("step", ["fetching", "ready", "generating", "after_call"])
async def test_worker_loss_recovers_without_replay(job, step):
    w = job
    if step == "fetching":
        async with w.sessions.begin() as db:
            row = await db.get(ChangeSnapshot, w.snapshot)
            row.state = "received"
        await age(w)
    if step in ("fetching", "ready"):
        assert await queue.claim(w.worker)
    else:
        if step == "after_call":
            w.call.side_effect = [response("invalid"), asyncio.CancelledError()]
        else:
            w.call.side_effect = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            await jobs.run_one(w.worker)
    assert (await snapshot(w)).state == ("generating" if step == "after_call" else step)
    assert await jobs.run_one(w.worker) == "idle"
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.generation_deadline = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert await jobs.run_one(w.worker) == "idle"
    row = await snapshot(w)
    assert row.state == "failed" and row.reason == queue.INTERRUPTED
    assert not row.generation_deadline
    assert "usage unavailable" in (await ledger(w)).summary
    assert w.call.await_count == {"generating": 1, "after_call": 2}.get(step, 0)


async def test_commit_seen_by_reread_supersedes_before_call(job):
    w = job
    w.source = w.source.model_copy(
        update={
            "change": w.source.change.model_copy(update={"head_sha": "7" * 40}),
        }
    )
    assert await jobs.run_one(w.worker) == "stale"
    row = await snapshot(w)
    assert row.state == "superseded" and not row.generation_deadline
    assert await jobs.run_one(w.worker) == "idle"
    w.call.assert_not_awaited()


async def deliver(w):
    async with w.sessions.begin() as db:
        policy = await db.get(ChangeRequestSettings, w.pid)
        db.add(
            ChangeDelivery(
                project_id=w.pid,
                target_hash=policy.target_hash,
                number=11,
                delivery_hash="a" * 64,
                body_hash="b" * 64,
            )
        )


async def test_unprocessed_webhook_defers_claim(job):
    await deliver(job)
    assert await jobs.run_one(job.worker) == "idle"
    job.read.assert_not_awaited()
    job.call.assert_not_awaited()


async def test_unprocessed_webhook_between_validation_and_invoke_stops_call(
    job, monkeypatch
):
    w = job
    read_config = model.ai_config_resolver.get_effective_ai_config

    async def refresh(**kwargs):
        if read_config.await_count == 2:
            await deliver(w)
        return w.config

    read_config.side_effect = refresh
    assert await jobs.run_one(w.worker) == "stale"
    w.call.assert_not_awaited()


async def test_unknown_price_refused_before_github_or_llm(job):
    w = job
    w.config["model"] = "gpt-6.3-astra"
    assert await jobs.run_one(w.worker) == "unpriced"
    assert (await snapshot(w)).reason == model.UNPRICED
    assert (await ledger(w)).usage_status == "no_calls"
    w.read.assert_not_awaited()
    w.call.assert_not_awaited()


async def test_budget_gate_is_project_scoped_no_inner_invocation(job, monkeypatch):
    w = job
    monkeypatch.delattr(w.llm, "ainvoke")
    monkeypatch.setattr(llm_circuit_breaker, "require_available", AsyncMock())

    async def refuse(*args, **kwargs):
        assert model.budget.current_cost_scope() == str(w.pid)
        raise model.budget.CostCapExceeded("private budget details")

    monkeypatch.setattr(model.budget, "reserve", refuse)
    assert await jobs.run_one(w.worker) == "budget"
    row = await snapshot(w)
    assert row.state == "failed" and row.reason == "Budget reached"
    assert "private" not in (await ledger(w)).summary
    w.inner.ainvoke.assert_not_awaited()


async def test_invalid_contract_twice_is_terminal_and_metered(job):
    w = job
    w.call.side_effect = [response("private"), response("private")]
    assert await jobs.run_one(w.worker) == "invalid"
    assert await jobs.run_one(w.worker) == "idle"
    row = await snapshot(w)
    assert row.reason == jobs.generation.INVALID and not row.generation_deadline
    run = await ledger(w)
    assert "private" not in run.summary and run.tokens == 362


@pytest.mark.parametrize("state", ["failed", "skipped", "drafted", "no_tests"])
async def test_manual_retry_is_pinned_and_survives_duplicate_requests(job, state):
    w = job
    w.app.include_router(router)
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.state = state
        row.reason = "Budget reached" if state == "failed" else None
        path = f"/api/v1/projects/{w.pid}/change-requests/{row.change_request_id}"
    retry = (await w.client.get(path)).json()["retry"]
    assert retry == {"snapshot_id": str(w.snapshot), "revision": w.revision}
    post = path + "/generate"
    w.actor = w.tester
    assert (await w.client.get(path)).json()["retry"] is None
    assert (await w.client.post(post, json=retry)).status_code == 403
    w.actor = w.limited
    assert (await w.client.post(post, json=retry)).status_code in {403, 409}
    w.actor = w.lead
    stale = {**retry, "revision": w.revision + 1}
    assert (await w.client.post(post, json=stale)).status_code == 409
    replies = await asyncio.gather(*(w.client.post(post, json=retry) for _ in range(2)))
    assert sorted(r.status_code for r in replies) == [202, 409]
    row = await snapshot(w)
    assert row.attempt == 2 and row.revision > w.revision and not row.reason
    assert not (await w.client.get(path)).json()["retry"]
    assert await jobs.run_one(w.worker) == "idle"
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"
    run = await ledger(w)
    assert "attempt 2" in run.summary
    assert (await w.client.post(post, json=retry)).status_code == 409
    w.call.assert_awaited_once()


async def test_timeout_keeps_unknown_usage_distinct_from_a_refused_call(job):
    job.call.side_effect = TimeoutError("sensitive detail")
    assert await jobs.run_one(job.worker) == "timeout"
    run = await ledger(job)
    assert "usage unavailable" in run.summary and "no calls" not in run.summary
    assert run.usage_status == "unknown"
    assert "sensitive" not in run.summary
    assert await jobs.run_one(job.worker) == "idle"
    job.call.assert_awaited_once()


async def test_same_head_rebase_keeps_lease_until_previous_worker_exits(job):
    w = job

    async def rebase(messages):
        async with w.sessions.begin() as db:
            row = await snapshots.observe(
                db, w.pid, w.source.change.model_copy(update={"base_sha": "e" * 40})
            )
            assert row.generation_deadline and row.attempt == 2
        await age(w)
        assert await queue.claim(w.sessions) is None
        return response(json.dumps(answer()))

    w.call.side_effect = rebase
    assert await jobs.run_one(w.worker) == "stale"
    row = await snapshot(w)
    assert row.state == "received" and not row.generation_deadline
    assert "attempt 1" in (await ledger(w)).summary
    assert "base_sha" not in (await ledger(w)).summary


async def test_config_change_between_calls_stops_correction(job):
    w = job

    async def switch(messages):
        w.config["model"] = "unpriced"
        return response("bad")

    w.call.side_effect = switch
    assert await jobs.run_one(w.worker) == "unpriced"
    assert (await ledger(w)).tokens == 181
    w.call.assert_awaited_once()


async def test_rollback_if_success_ledger_fails_does_not_leave_drafts(job, monkeypatch):
    w = job
    real = queue.write_agent_run_row

    async def write(db, **kwargs):
        if kwargs["status"] == "completed":
            raise RuntimeError("private details")
        return await real(db, **kwargs)

    monkeypatch.setattr(queue, "write_agent_run_row", write)
    assert await jobs.run_one(w.worker) == "error"
    assert (await snapshot(w)).state == "failed"
    run = await ledger(w)
    assert run.status == "failed" and "private" not in run.summary
    async with w.sessions() as db:
        assert not await db.scalar(
            select(GenerationBatch.id).filter_by(project_id=w.pid)
        )


async def test_change_during_optional_scoring_never_persists(job, monkeypatch):
    w = job
    monkeypatch.setattr(
        jobs.pr_draft_persistence.faithfulness,
        "_feature_enabled",
        AsyncMock(return_value=True),
    )

    async def score(messages):
        assert model.budget.current_cost_scope() == str(w.pid)
        if w.call.await_count == 1:
            return response(json.dumps(answer()))
        async with w.sessions.begin() as db:
            await snapshots.observe(
                db, w.pid, w.source.change.model_copy(update={"head_sha": "e" * 40})
            )
        return response('{"score": 1}')

    w.call.side_effect = score
    assert await jobs.run_one(w.worker) == "stale"
    assert w.call.await_count == 2
    assert (await snapshot(w)).state == "superseded"
    assert (await ledger(w)).tokens == 362
    async with w.sessions() as db:
        assert not await db.scalar(
            select(GenerationBatch.id).filter_by(project_id=w.pid)
        )
