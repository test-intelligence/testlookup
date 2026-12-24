"""What the root-cause stage reads before it classifies, how wide it fans out, and when it asks a model twice."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents import analysis_agent as mod
from app.core.config import settings
from app.models.postgres import ClassificationHint, TestCase, TestRun, User
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

P, Q = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99)


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setattr(mod, "_METADATA_CACHE", {})
    monkeypatch.setattr(mod, "_ANALYSIS_LATENCY_EWMA_BY_PROVIDER", {})
    return mod.AnalysisAgent()


# ── Asking twice ─────────────────────────────────────────────────────────────

LOW = {"confidence_score": 39, "_audit": {"analysis_mode": "llm"}}
EVIDENCE = {"error_message": "boom"}


@pytest.mark.parametrize("change, meta, expected", [
    ({}, EVIDENCE, True),
    ({"_audit": {"analysis_mode": "auto"}}, {"stack_trace": "at x"}, True),
    ({"_audit": {}, "schema_validated": False}, EVIDENCE, True),
    ({"confidence_score": 40}, EVIDENCE, False),
    ({}, {}, False),
    ({"timed_out": True}, EVIDENCE, False),
    ({"error": "x"}, EVIDENCE, False),
    ({"_routing": {"execution_path": "tiered_root_cause"}}, EVIDENCE, False),
    ({"_audit": {"analysis_mode": "rules"}}, EVIDENCE, False),
    ({"_audit": {}, "analysis_engine": "ML"}, EVIDENCE, False),
    ({"classified_by": "rules_engine"}, EVIDENCE, False),
    ({"cache_hit": True}, EVIDENCE, False),
    ({"semantic_similarity": 0.0}, EVIDENCE, False),
    ({"fallback_tier": 2}, EVIDENCE, False),
    ({"fallback_tier": 2, "schema_validated": False}, EVIDENCE, False),
])
def test_only_a_weak_answer_from_a_model_is_asked_again(agent, change, meta, expected):
    assert agent._should_retry_analysis({**LOW, **change}, meta) is expected


# ── Fan-out ──────────────────────────────────────────────────────────────────


async def fan_out(agent, monkeypatch, *, base=2, provider="openai", mode="llm", tests=100, latency=None, operator=True,
                  **state):
    monkeypatch.setattr(settings, "LLM_MAX_CONCURRENT_ANALYSES", base)
    monkeypatch.setattr(mod, "_effective_provider", lambda _state: provider)
    monkeypatch.setattr(mod, "_concurrency_set_by_operator", lambda: operator)
    monkeypatch.setattr(mod, "_ANALYSIS_LATENCY_EWMA_BY_PROVIDER", {} if latency is None else {provider: latency})
    return (await agent._resolve_adaptive_concurrency({"analysis_mode_resolved": mode, **state}, tests))["concurrency"]


@pytest.mark.parametrize("case, expected", [
    (dict(mode="rules"), 8),
    (dict(mode="rules", base=5), 16),
    (dict(mode="llm", _cost_budget_mode_override="rules"), 8),
    (dict(), 4),
    (dict(base=6), 8),
    (dict(provider="ollama", base=6), 3),
    (dict(provider="ollama", base=6, operator=False), 1),
    (dict(latency=20.0), 2),
    (dict(latency=19.9), 4),
    (dict(latency=4.0), 5),
    (dict(latency=4.0, base=4), 8),
    (dict(latency=60.0, base=1, provider="ollama"), 1),
    (dict(tests=3), 3),
    (dict(tests=0), 1),
])
async def test_fan_out_follows_the_engine_the_provider_and_its_latency(agent, monkeypatch, case, expected):
    assert await fan_out(agent, monkeypatch, **case) == expected


# ── What it reads ────────────────────────────────────────────────────────────


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(ClassificationHint, TestCase, TestRun, User) as made:
        monkeypatch.setattr(mod, "AsyncSessionLocal", made)
        yield made


class Mongo:
    """One collection; ``find`` honours ``$in`` as Mongo does."""

    def __init__(self, docs):
        self.docs = docs

    def __getitem__(self, _name):
        return self

    async def _matching(self, wanted):
        for doc in self.docs:
            if doc["test_case_id"] in wanted:
                yield doc

    def find(self, query, _projection):
        return self._matching(query["test_case_id"]["$in"])


async def seed_case(sessions, project, name="t"):
    run, case = uuid.uuid4(), uuid.uuid4()
    async with sessions() as db:
        db.add_all([TestRun(id=run, project_id=project, build_number="1", status="FAILED"),
                    TestCase(id=case, test_run_id=run, test_name=name, suite_name="s", status="BROKEN",
                             test_fingerprint=f"fp-{name}", error_message="boom", severity="critical")])
        await db.commit()
    return str(case)


async def test_metadata_joins_the_case_its_history_and_its_stack_trace(agent, sessions, monkeypatch):
    case = await seed_case(sessions, P)
    asked = []

    async def history(_db, project_id, fingerprints):
        asked.append((project_id, list(fingerprints)))
        return {"fp-t": {"pass_count": 3, "fail_count": 2}}

    monkeypatch.setattr("app.services.test_history_service.load_test_history", history)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: Mongo([
        {"test_case_id": case, "analysis": {"stack_trace": "at pay()"}},
        {"test_case_id": "someone-else", "analysis": {"stack_trace": "at other()"}}]))
    meta = await agent._fetch_test_metadata([case], P)
    assert list(meta) == [case]
    row = meta[case]
    assert (row["test_name"], row["status"], row["stack_trace"]) == ("t", "BROKEN", "at pay()")
    assert (row["historical_failure_count"], row["flakiness_data"]["pass_count"]) == (2, 3)
    assert asked == [(P, ["fp-t"])]


async def test_broken_history_and_mongo_still_give_the_error_message(agent, sessions, monkeypatch):
    async def broken(*_a, **_k):
        raise ConnectionError("down")

    def no_mongo():
        raise ConnectionError("down")

    monkeypatch.setattr("app.services.test_history_service.load_test_history", broken)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", no_mongo)
    case = await seed_case(sessions, P)
    row = (await agent._fetch_test_metadata([case], P))[case]
    assert (row["error_message"], row["stack_trace"]) == ("boom", None)


async def test_cached_metadata_is_a_private_copy_and_expires(agent, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    mod._metadata_cache_set("k", {"a": {"test_name": "t"}})
    mod._metadata_cache_get("k")["a"]["test_name"] = "changed"
    clock[0] += mod._METADATA_CACHE_TTL_SECONDS
    assert mod._metadata_cache_get("k") == {"a": {"test_name": "t"}}
    clock[0] += 0.1
    assert mod._metadata_cache_get("k") is None
    assert mod._metadata_cache_get("never") is None


async def test_a_full_cache_drops_its_oldest_entry(agent, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    for index in range(mod._METADATA_CACHE_MAX_ENTRIES + 1):
        clock[0] = index / 100
        mod._metadata_cache_set(str(index), {})
    assert len(mod._METADATA_CACHE) == mod._METADATA_CACHE_MAX_ENTRIES
    assert "0" not in mod._METADATA_CACHE


async def test_hints_are_this_projects_enabled_ones_oldest_first(agent, sessions):
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def hint(pattern, project=P, day=0, enabled=True):
        return ClassificationHint(project_id=project, match_field="error_message", pattern=pattern, enabled=enabled,
                                  category="INFRASTRUCTURE", created_at=t0 + timedelta(days=day))

    async with sessions() as db:
        db.add_all([hint("newer", day=2), hint("older", day=1), hint("off", enabled=False), hint("foreign", Q)])
        await db.commit()
    assert [h["pattern"] for h in await agent._fetch_classification_hints(str(P))] == ["older", "newer"]


async def test_no_project_or_a_broken_read_means_no_hints(agent, monkeypatch):
    def down():
        raise ConnectionError("down")

    monkeypatch.setattr(mod, "AsyncSessionLocal", down)
    for project in (None, "not-a-uuid", str(P)):
        assert await agent._fetch_classification_hints(project) == []
