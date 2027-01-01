"""Regression tests for AI Agents & Workflows Audit P1/P2 fixes (#1041, #1042, #1045, #1046, #1048, #1049, #1050, #1054, #1056)."""
from __future__ import annotations

import inspect
from collections import defaultdict

import pytest

from app.agents import workflow as wf
from app.agents.fixer.state import FixCandidate
from app.agents.fixer.workflow import _build_spec
from app.agents.investigator import workflow as inv_wf
from app.services import llm_circuit_breaker as breaker
from app.tools import embed_and_cluster as ec


class _FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = defaultdict(dict)
        self.values: dict[str, str] = {}

    async def hget(self, key, field):
        return self.hashes[key].get(field)

    async def hset(self, key, mapping=None, **kwargs):
        self.hashes[key].update({str(k): str(v) for k, v in (mapping or kwargs).items()})
        return 1

    async def set(self, key, value, *, ex=None, nx=False):
        del ex
        if nx and key in self.values:
            return False
        self.values[key] = str(value)
        return True

    async def expire(self, key, ttl):
        del key, ttl
        return True


# ── #1041: PipelineCancelled caught before generic Exception ─────────────────


def test_pipelines_handle_pipeline_cancelled_before_generic_exception():
    for fn in (wf.run_offline_pipeline, wf.run_deep_pipeline):
        src = inspect.getsource(fn)
        idx_cancel = src.rfind("except PipelineCancelled")
        idx_exc = src.rfind("except Exception as exc:")
        assert idx_cancel != -1
        assert idx_exc != -1
        assert idx_cancel < idx_exc
        assert '"pipeline_cancelled"' in src


# ── #1042 & #1054: provider_policy_audit preserved & stage_quality degraded ──


def test_mark_pipeline_done_preserves_provider_policy_audit_and_stage_quality():
    src = inspect.getsource(wf._mark_pipeline_done)
    assert '"provider_policy_audit"' in src
    assert 'get("stage_quality") == "degraded"' in src


# ── #1045: HALF_OPEN recovers when probe_key expires ─────────────────────────


@pytest.mark.asyncio
async def test_circuit_breaker_half_open_recovers_after_probe_expires(monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr(breaker, "get_redis", lambda: redis)
    scope = breaker.scope_for("ollama", "http://local:11434")
    # Circuit is HALF_OPEN, but probe_key has expired (not in redis.values)
    redis.hashes[scope.state_key]["state"] = breaker._STATE_HALF_OPEN

    # First caller wins the new probe lease instead of waiting 480s
    assert await breaker.LLMCircuitBreaker.is_available("ollama", "http://local:11434") is True
    # Concurrent second caller sees active probe_key and is rejected
    assert await breaker.LLMCircuitBreaker.is_available("ollama", "http://local:11434") is False


# ── #1049: Fixer _build_spec forwards runner_cfg limits ──────────────────────


def test_fixer_build_spec_forwards_runner_cfg_limits():
    cand = FixCandidate(
        test_fingerprint="fp1",
        test_name="tests/test_a.py::test_x",
        suite_name="suite",
        flip_rate=0.5,
        flip_window_size=10,
    )
    spec = _build_spec(
        cand,
        "patch",
        {
            "runner_image": "python:3.12-slim",
            "timeout_s": 120,
            "cpus": 2.0,
            "memory": "2g",
            "allow_network_egress": True,
            "env_allowlist": ["FOO", "BAR"],
        },
        reruns=3,
        ghctx={"default_branch": "develop", "pat": "tok"},
    )
    assert spec.timeout_s == 120
    assert spec.cpus == 2.0
    assert spec.memory == "2g"
    assert spec.allow_network_egress is True
    assert spec.env_allowlist == ("FOO", "BAR")


# ── #1050: Investigator cluster query not capped at 200 when scoped ──────────


def test_investigator_gather_bundle_only_limits_unscoped_queries():
    src = inspect.getsource(inv_wf._gather_bundle)
    assert "if scoped_member_ids is None:" in src
    assert "stmt = stmt.limit(_MAX_FAILURE_ROWS)" in src


# ── #1056: embed_and_cluster handles duplicate identical error messages ──────


def test_cluster_from_neighbours_unique_ids_for_identical_errors():
    errors = ["ConnectionRefusedError: port 5432"] * 4
    ids = [f"{i}_{__import__('hashlib').md5(e.encode()).hexdigest()[:12]}" for i, e in enumerate(errors)]
    assert len(set(ids)) == 4
    clusters = ec._cluster_from_neighbours(
        ids,
        [ids for _ in ids],
        [[0.0, 0.0, 0.0, 0.0] for _ in ids],
    )
    assert clusters == [[0, 1, 2, 3]]
