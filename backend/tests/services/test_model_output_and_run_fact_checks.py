"""Checks on what came in: a model's answer, a run's numbers, a step's parameters, a cached analysis.

Each of these decides whether something doubtful is believed. The rows, the evaluation samples and the Chroma
collections are real; the model, Redis and the embedding provider are not.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from app.agents import ingestion_agent
from app.db import postgres as pg
from app.models.postgres import AIEvalBaseline, AIEvalDataset, AIEvalGateRun, AIEvalRun, TestAttachment
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.models.postgres import TestStep as StepRow
from app.services import chroma_collections, observed_performance, prompt_registry, release_phase_generator, semantic_cache
from app.services.agent_eval_samples import CAPABILITY_EVAL_SAMPLES
from app.services.analysis_cache_retention import purge_project_analysis_caches
from app.services.embedding_function import EmbedderSpec
from app.services.run_evidence_bundle import MAX_METRIC_COUNT, build_run_metric_snapshot
from app.services.run_input_fingerprint import detect_run_input_drift, run_input_fingerprint
from app.services.runs_service import get_test_steps_tree
from app.services.tier_comparison_service import score_output
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions
from tests.regression.test_observed_performance import FakeRedis as PerformanceRedis

# ── a smaller model's answer against the label ───────────────────────────────


@pytest.mark.parametrize(
    ("capability", "output", "correct", "valid"),
    [
        # A category may sit under any of its usual names, at any depth, in any case.
        ("triage", {"category": "product_defect"}, True, True),
        ("triage", {"result": {"Failure_Category": "PRODUCT_DEFECT"}}, True, True),
        ("triage", {"category": "flaky", "note": {"category": "product_defect"}}, False, True),
        ("triage", {"answer": "product_defect"}, False, False),
        ("triage", "product_defect", False, False),
        ("test_health", {"schema_version": 1, "status": "complete", "semantic_class": "product_defect"}, True, True),
        ("test_health", {"schema_version": 1, "status": "complete", "semantic_class": "flaky"}, False, True),
        ("test_health", {"schema_version": 1, "status": "complete"}, False, True),
        ("test_health", {"status": "complete", "semantic_class": "product_defect"}, False, False),
        ("test_health", ["complete"], False, False),
    ],
)
def test_an_answer_is_valid_when_readable_and_correct_when_it_matches(capability, output, correct, valid):
    assert score_output(CAPABILITY_EVAL_SAMPLES[capability][0], output) == (correct, valid)


@pytest.mark.parametrize(
    "content",
    [
        # Cut in the middle of a word, around a part that is not text.
        [{"type": "text", "text": '{"phases": [{"name": "U'}, {"type": "thinking", "thinking": "hm"}, 'AT"}]}'],
        '{"phases": [{"name": "UAT"}]}',
    ],
)
async def test_a_draft_is_read_from_a_reply_in_parts_as_from_plain_text(monkeypatch, content):
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content=content)), model_label="small-model")
    monkeypatch.setattr(release_phase_generator, "get_llm", AsyncMock(return_value=model))
    context = release_phase_generator.DraftContext.from_config({"analysis_mode": "llm"}, project_id=str(uuid.uuid4()))

    draft = await release_phase_generator.draft_phases(context, "# Smoke testing\nRun it.")

    assert (draft["source"], [phase["name"] for phase in draft["phases"]]) == ("llm", ["UAT"])


@pytest.mark.parametrize("content", [None, [{"type": "thinking", "thinking": '{"phases": [{"name": "UAT"}]}'}]])
async def test_a_reply_without_an_answer_leaves_the_draft_read_from_the_headings(monkeypatch, content):
    model = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content=content)), model_label="small-model")
    monkeypatch.setattr(release_phase_generator, "get_llm", AsyncMock(return_value=model))
    context = release_phase_generator.DraftContext.from_config({"analysis_mode": "llm"}, project_id=str(uuid.uuid4()))

    draft = await release_phase_generator.draft_phases(context, "# Smoke testing\nRun it.")

    assert (draft["source"], draft["model_name"], draft["fallback_reason"]) == ("rules", None, "llm_unparsable")
    assert [phase["name"] for phase in draft["phases"]] == ["Smoke testing"]


async def test_a_prompt_attestation_leaves_its_gate_run_on_record(monkeypatch):
    async with sqlite_sessions(AIEvalBaseline, AIEvalDataset, AIEvalGateRun, AIEvalRun) as maker:
        monkeypatch.setattr(pg, "AsyncSessionLocal", maker)

        result = await prompt_registry._online_gate_result("change-7")

        async with maker() as db:
            [stored] = (await db.execute(select(AIEvalGateRun))).scalars()
    # There is no evaluation dataset here, so nothing was measured: that is not a pass.
    assert (str(stored.id), stored.change_id, stored.status) == (result["gate_run_id"], "change-7", "fail")
    assert result["status"] == "fail"
    assert stored.manifest["prompt_versions"] == prompt_registry.registry_versions()


# ── a run's own numbers ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("metric", "reported", "used", "flag"),
    [
        ("failed_tests", -3, 0, "failed_tests_negative"),
        ("failed_tests", True, 0, "failed_tests_invalid"),
        ("failed_tests", MAX_METRIC_COUNT, MAX_METRIC_COUNT, None),
        ("failed_tests", MAX_METRIC_COUNT + 1, MAX_METRIC_COUNT, "failed_tests_out_of_range"),
        ("pass_rate", 100.0, 100.0, None),
        ("pass_rate", 100.1, 100.0, "pass_rate_out_of_range"),
        ("pass_rate", -0.1, 0.0, "pass_rate_negative"),
        # Not a number: the rate is worked out from the counts instead (3 of 4).
        ("pass_rate", float("nan"), 75.0, "pass_rate_invalid"),
    ],
)
def test_an_impossible_metric_is_limited_and_reported_as_an_error(metric, reported, used, flag):
    counts = {"total_tests": 4, "passed_tests": 3, "failed_tests": 1, "broken_tests": 0, "skipped_tests": 0, "unknown_tests": 0}

    snapshot = build_run_metric_snapshot({
        "test_run_id": "run-1", "test_run_data": {**counts, "pass_rate": 75.0, metric: reported},
    })

    own_flags = {f["code"]: f["severity"] for f in snapshot["quality_flags"] if f["code"] in {
        f"{metric}_{problem}" for problem in ("negative", "invalid", "out_of_range")}}
    assert snapshot["values"][metric] == used
    assert own_flags == ({flag: "error"} if flag else {})


@pytest.fixture
async def run(monkeypatch):
    """A stored run with one failed, one broken and one passed result, and what ingestion saw of it."""
    accept_str_uuids(monkeypatch)
    run_id = uuid.uuid4()
    async with sqlite_sessions(CaseRow, RunRow) as maker:
        monkeypatch.setattr(pg, "AsyncSessionLocal", maker)
        monkeypatch.setattr(ingestion_agent, "AsyncSessionLocal", maker)
        async with maker() as db:
            db.add(RunRow(id=run_id, project_id=uuid.uuid4(), build_number="42", status="FAILED", total_tests=3,
                          passed_tests=1, failed_tests=1, broken_tests=1))
            db.add_all(CaseRow(id=uuid.uuid4(), test_run_id=run_id, test_name=status, test_fingerprint=status, status=status)
                       for status in ("FAILED", "BROKEN", "PASSED"))
            await db.commit()
        seen = run_input_fingerprint(*await ingestion_agent.IngestionAgent()._extract_run_data(str(run_id)))
        yield SimpleNamespace(maker=maker, id=run_id, state={"run_input_fingerprint": seen, "test_run_id": str(run_id)})


@pytest.mark.parametrize(
    ("changed", "code"),
    [
        (None, None),
        (update(RunRow).values(failed_tests=2), "run_inputs_changed_mid_pipeline"),
        (update(RunRow).values(duration_ms=5), None),
        (update(CaseRow).where(CaseRow.status == "PASSED").values(status="SKIPPED"), None),
        # Same counts, another failing test: the stages before and after looked at different failures.
        (update(CaseRow).where(CaseRow.status == "BROKEN").values(status="PASSED"), "run_inputs_changed_mid_pipeline"),
    ],
)
async def test_a_run_that_changed_while_it_was_analysed_is_reported(run, changed, code):
    if changed is not None:
        async with run.maker() as db:
            await db.execute(changed.execution_options(synchronize_session=False))
            await db.commit()
    flag = await detect_run_input_drift(run.state)
    assert (flag and flag["code"]) == code
    assert flag is None or flag["severity"] == "warning"


async def test_a_check_that_could_not_look_says_so_and_one_with_nothing_to_compare_is_silent(run, monkeypatch):
    assert await detect_run_input_drift({**run.state, "test_run_id": str(uuid.uuid4())}) is None  # deleted meanwhile

    def refuse():
        raise ConnectionError("host db-7 is down")

    monkeypatch.setattr(pg, "AsyncSessionLocal", refuse)
    flag = await detect_run_input_drift(run.state)
    assert (flag["code"], flag["severity"]) == ("run_input_drift_unverified", "warning")
    assert "ConnectionError" in flag["detail"] and "db-7" not in flag["detail"]
    assert await detect_run_input_drift({**run.state, "run_input_fingerprint": None}) is None


async def test_the_parameters_of_a_step_are_masked_when_it_is_read():
    run_id, case_id, canonical = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    stored = [
        {"name": "browser", "value": "firefox"},
        {"name": "session", "value": "s-1", "mode": "MASKED"},
        {"name": "session", "value": "s-2", "masked": True},
        {"mode": "hidden", "hint": "none"},
        {"api_key": "k-1", "note": "ask ada.tester@example.com"},
        "session=s-3",
    ]
    async with sqlite_sessions(CaseRow, StepRow, TestAttachment) as maker, maker() as db:
        db.add(CaseRow(id=case_id, test_run_id=run_id, test_name="t", test_fingerprint="t", status="PASSED",
                       canonical_test_case_id=canonical))
        db.add_all(StepRow(canonical_test_case_id=canonical, ordinal=i, name=f"step {i}", status="PASSED", parameters=value)
                   for i, value in enumerate(stored))
        await db.flush()
        tree = await get_test_steps_tree(db, run_id, case_id)

    assert [step["parameters"] for step in tree["steps"]] == [
        {"name": "browser", "value": "firefox"},
        {"name": "session", "value": None, "mode": "MASKED", "masked": True},
        {"name": "session", "value": None, "masked": True},
        {"mode": "hidden", "hint": "none", "masked": True},
        {"api_key": "[REDACTED]", "note": "ask [REDACTED_EMAIL]"},
        None,
    ]


# ── old cached analyses of a retired embedder ────────────────────────────────


@pytest.mark.parametrize("execute", [True, False])
async def test_expired_analyses_go_from_a_retired_embedders_cache_that_can_no_longer_be_used(monkeypatch, fake_redis, execute):
    """The deployment left OpenAI embeddings and went offline: nothing can embed for that cache any more."""
    chromadb = pytest.importorskip("chromadb")
    from chromadb.config import Settings

    project_id = str(uuid.uuid4())
    active = chroma_collections.LEGACY_GENERATION
    retired = chroma_collections.Generation("", EmbedderSpec("openai", "text-embedding-3-small"))
    never_used = chroma_collections.Generation("", EmbedderSpec("openai", "text-embedding-3-large"))
    monkeypatch.setattr(chroma_collections, "current_generations", AsyncMock(
        return_value=chroma_collections.Generations(active, None, (never_used, retired))))
    monkeypatch.setattr("app.services.ai_config_resolver.get_effective_ai_config", AsyncMock(
        return_value={"offline_mode": True, "openai_api_key": None}))
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake_redis)
    client = chromadb.EphemeralClient(Settings(anonymized_telemetry=False))
    monkeypatch.setattr(semantic_cache, "_get_chroma_client", AsyncMock(return_value=client))

    names = [chroma_collections.collection_name("ai_analysis_cache", project_id=project_id, generation=generation)
             for generation in (active, retired)]
    try:
        for name in names:
            client.create_collection(name, embedding_function=None).add(
                ids=["old", "fresh"], embeddings=[[0.1, 0.2], [0.2, 0.1]],
                metadatas=[{"cached_at": "2026-01-01T00:00:00+00:00"}, {"cached_at": "2026-06-01T00:00:00+00:00"}])

        await purge_project_analysis_caches(project_id, cutoff=datetime(2026, 3, 1, tzinfo=timezone.utc), execute=execute)

        left = [sorted(client.get_collection(name, embedding_function=None).get()["ids"]) for name in names]
    finally:
        for name in names:
            client.delete_collection(name)
    assert left == [["fresh"], ["fresh"]] if execute else [["fresh", "old"], ["fresh", "old"]]


# ── measured latency on its way to Redis ─────────────────────────────────────


async def test_latencies_keep_flowing_after_an_outage_and_the_last_ones_survive_a_shutdown(monkeypatch):
    asleep, wake, redis = asyncio.Event(), asyncio.Event(), PerformanceRedis()
    stores = [ConnectionError("redis is down"), redis, redis]

    async def sleep(seconds):
        assert seconds == observed_performance.FLUSH_SECONDS
        asleep.set()
        await wake.wait()
        wake.clear()

    def get_redis():
        store = stores.pop(0)
        if isinstance(store, Exception):
            raise store
        return store

    async def next_flush():
        asleep.clear()
        wake.set()
        await asyncio.wait_for(asleep.wait(), 5)

    monkeypatch.setattr(observed_performance, "asyncio",
                        SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError))
    monkeypatch.setattr("app.db.redis_client.get_redis", get_redis)
    monkeypatch.setattr(observed_performance, "_latency", {})
    monkeypatch.setattr(observed_performance, "_slow", {})
    loop = asyncio.create_task(observed_performance.flush_loop())
    await asyncio.wait_for(asleep.wait(), 5)

    observed_performance.record_latency("runs.list", 5, now=0)
    await next_flush()  # Redis is away; the process and the counts are kept
    await next_flush()
    first = json.dumps(redis.h)
    observed_performance.record_latency("runs.list", 5, now=0)
    loop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await loop

    assert first == json.dumps({"perf:lat:0": {"runs.list|0": "1"}})
    assert redis.h == {"perf:lat:0": {"runs.list|0": "2"}}


async def test_an_outage_during_a_shutdown_does_not_turn_the_stop_into_an_error(monkeypatch):
    asked = []

    def away():
        asked.append("the last flush")
        raise ConnectionError("redis is down")

    monkeypatch.setattr("app.db.redis_client.get_redis", away)
    loop = asyncio.create_task(observed_performance.flush_loop())
    await asyncio.sleep(0)  # it starts and waits for the first interval
    loop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await loop
    assert asked == ["the last flush"]
