"""FlakySentinelAgent.run and _investigate_flaky_test against real tables.

``_detect_flaky_onset`` and ``_reconcile_recommendation`` are unit-tested in
tests/test_flaky_sentinel_onset_and_recommendation.py; this file drives the
stage itself: the project-scoped 20-row history query, the build-number lookup,
the verdict (real intermittency signals, Wilson interval, failure clustering),
the recommendation, the quarantine-policy read and the step attribution query.

The database is in-memory SQLite built from the real ORM models. Stubbed, as
true externals: the stage progress / broadcast writers and the pipeline-event
emitter; the ML model download (``model_store.sync_down``) and the trained
model itself (``FlakyConfidenceModel.predict`` -> no model, unless a test sets
a confidence); the GitHub build-change tool; ``propose_quarantine`` (it opens
its own session and reads a feature flag), recorded so the tests can see when
the agent proposes a quarantine.

Harness shims (no query is mocked): JSONB is created as JSON on SQLite, and a
``str`` id compared with a UUID column is coerced to ``uuid.UUID`` as asyncpg
does (the agent passes the analysis-dict keys, which are strings).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable
from sqlalchemy.sql import sqltypes

from app.agents import base, flaky_sentinel_agent
from app.agents.flaky_sentinel_agent import FlakySentinelAgent
from app.models.postgres import (
    CanonicalTestCase,
    Project,
    QuarantineLifecyclePolicy,
    TestCase,
    TestCaseHistory,
    TestRun,
    TestStep,
)
from app.services import flaky_quarantine_service
from app.services.ml import model_store
from app.services.workflow_step_context import workflow_step_scope


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


NOW = datetime.now(timezone.utc).replace(microsecond=0)
PIPELINE = "22222222-2222-4222-8222-222222222222"
P, F = "PASSED", "FAILED"

# Oldest -> newest. 8 of 12 failed (0.667), 7 flips over 11 gaps (volatility
# 0.64 >= 0.40), one repeated error -> "intermittent_flaky".
FLAKY = [P, F, F, P, F, F, P, F, F, P, F, F]
# Two old passes, then 20 straight failures with one error: the 20-row window
# is all FAILED -> volatility 0 -> "persistent_regression". If the window were
# not the 20 NEWEST rows it would contain the passes and flip.
REGRESSION = [P, P] + [F] * 20


@pytest.fixture(autouse=True)
def _str_uuid_binds(monkeypatch):
    original = sqltypes.Uuid.bind_processor

    def bind_processor(self, dialect):
        process = original(self, dialect)
        if process is None or not self.as_uuid:
            return process

        def coerce(value):
            if isinstance(value, str):
                value = uuid.UUID(value)
            return process(value)

        return coerce

    monkeypatch.setattr(sqltypes.Uuid, "bind_processor", bind_processor)


@pytest.fixture
async def sessions():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        # Tables only: one TestCase index uses NULLS LAST, which SQLite refuses.
        for model in (
            Project,
            TestRun,
            TestCase,
            TestCaseHistory,
            QuarantineLifecyclePolicy,
            CanonicalTestCase,
            TestStep,
        ):
            await conn.execute(CreateTable(model.__table__))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


class Externals(SimpleNamespace):
    pass


@pytest.fixture
def ext(monkeypatch, sessions):
    """Stubs for the true externals, with what they were called with."""
    e = Externals(
        build_change_calls=[], proposals=[], ml_confidence=None, build_change_error=None
    )

    class FakeBuildChanges:
        async def ainvoke(self, payload):
            e.build_change_calls.append(json.loads(payload["params_json"]))
            if e.build_change_error:
                raise e.build_change_error
            return json.dumps(
                {"change_summary": "3 commits between builds: tweak retry timeout"}
            )

    async def propose(**kwargs):
        e.proposals.append(kwargs)
        return SimpleNamespace(id=uuid.UUID(int=len(e.proposals)))

    monkeypatch.setattr(flaky_sentinel_agent, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(flaky_sentinel_agent, "fetch_build_changes", FakeBuildChanges())
    monkeypatch.setattr(model_store, "sync_down", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        flaky_sentinel_agent.FlakyConfidenceModel,
        "predict",
        staticmethod(lambda _features: e.ml_confidence),
    )
    monkeypatch.setattr(flaky_quarantine_service, "propose_quarantine", propose)
    monkeypatch.setattr(base, "emit_event", AsyncMock())
    return e


def _agent(monkeypatch) -> FlakySentinelAgent:
    agent = FlakySentinelAgent()
    for method in ("mark_stage_running", "mark_stage_done", "broadcast_progress"):
        monkeypatch.setattr(agent, method, AsyncMock())
    return agent


class World:
    def __init__(self, db):
        self.db = db

    async def project(self, slug: str) -> uuid.UUID:
        pid = uuid.uuid4()
        self.db.add(Project(id=pid, name=slug, slug=slug, is_active=True))
        await self.db.flush()
        return pid

    async def history(
        self,
        project_id,
        fingerprint: str,
        statuses: list[str],
        *,
        newest=NOW,
        error="AssertionError: expected 200 got 503",
    ) -> list[tuple[str, str]]:
        """One run per status (oldest first, one hour apart), each with a TestCase
        and its history row. Returns [(build_number, test_case_id)] oldest first."""
        out = []
        for i, status in enumerate(statuses):
            at = newest - timedelta(hours=len(statuses) - 1 - i)
            build = f"{fingerprint}-b{i}-{str(project_id)[:4]}"
            run_id = uuid.uuid4()
            self.db.add(
                TestRun(
                    id=run_id,
                    project_id=project_id,
                    build_number=build,
                    created_at=at,
                    updated_at=at,
                )
            )
            await self.db.flush()
            case_id = uuid.uuid4()
            self.db.add(
                TestCase(
                    id=case_id,
                    test_run_id=run_id,
                    test_fingerprint=fingerprint,
                    test_name=f"name::{fingerprint}",
                    suite_name="checkout",
                    status=status,
                    created_at=at,
                    error_message=error if status == F else None,
                )
            )
            await self.db.flush()
            self.db.add(
                TestCaseHistory(
                    id=uuid.uuid4(),
                    test_case_id=case_id,
                    test_run_id=run_id,
                    test_fingerprint=fingerprint,
                    status=status,
                    created_at=at,
                )
            )
            await self.db.flush()
            out.append((build, str(case_id)))
        return out


@pytest.fixture
async def world(sessions):
    async with sessions() as db:
        yield World(db)


async def _seed_flaky_and_regression(world):
    p, other = await world.project("p"), await world.project("other")
    flaky = await world.history(p, "flaky", FLAKY)
    regression = await world.history(p, "regression", REGRESSION)
    # The other project runs the same fingerprints, alternating, and more
    # recently: if its rows leaked into "regression" it would flip and read as
    # flaky; leaked into "flaky" they would change its rate and history length.
    await world.history(
        other, "regression", [P, F] * 5, newest=NOW + timedelta(minutes=30)
    )
    await world.history(other, "flaky", [P] * 10, newest=NOW + timedelta(minutes=30))
    await world.db.commit()
    return SimpleNamespace(project=p, flaky=flaky, regression=regression)


def _state(project_id, analyses: dict) -> dict:
    return {
        "pipeline_run_id": PIPELINE,
        "project_id": str(project_id),
        "analyses": analyses,
    }


# ── run(): verdicts and recommendations ──────────────────────────────────────


async def test_flaky_test_is_quarantined_and_a_persistent_failure_is_called_a_bug(
    world, ext, monkeypatch
):
    w = await _seed_flaky_and_regression(world)
    flaky_id, regression_id = w.flaky[-1][1], w.regression[-1][1]
    missing_id = str(uuid.uuid4())  # classified flaky, but no such row: skipped
    agent = _agent(monkeypatch)

    result = await agent.run(
        _state(
            w.project,
            {
                flaky_id: {"is_flaky": True},
                regression_id: {"failure_category": "FLAKY"},
                missing_id: {"is_flaky": True},
                str(uuid.uuid4()): {
                    "is_flaky": False,
                    "failure_category": "PRODUCT_BUG",
                },  # not a candidate
            },
        )
    )

    findings = {f["test_fingerprint"]: f for f in result["flaky_findings"]}
    assert set(findings) == {"flaky", "regression"}

    flaky = findings["flaky"]
    assert flaky["test_case_id"] == flaky_id and flaky["test_name"] == "name::flaky"
    assert flaky["history_length"] == 12 and flaky["failure_rate"] == 0.667
    assert flaky["is_flaky"] is True
    assert flaky["verdict"]["likely_cause_code"] == "intermittent"
    assert flaky["recommendation"].startswith("QUARANTINE")
    # Onset is the first flip of the oscillation (oldest-first index 1); the
    # build before it is the last stable one.
    assert flaky["flaky_since_build"] == w.flaky[1][0]
    assert flaky["last_stable_build"] == w.flaky[0][0]
    assert flaky["change_summary"] == "3 commits between builds: tweak retry timeout"
    assert flaky["status_history"] == FLAKY[-10:]
    assert flaky["step_attribution"] is None

    regression = findings["regression"]
    assert regression["history_length"] == 20 and regression["failure_rate"] == 1.0
    assert regression["is_flaky"] is False
    assert regression["verdict"]["likely_cause_code"] == "likely_regression"
    assert regression["recommendation"].startswith("INVESTIGATE AS BUG")
    assert (
        regression["flaky_since_build"] == "unknown"
        and regression["last_stable_build"] == "unknown"
    )
    assert regression["change_summary"] == "Build change lookup skipped."
    assert regression["quarantine_request_id"] is None

    # Build changes were looked up once, for the flaky test's onset window only.
    assert ext.build_change_calls == [
        {
            "test_fingerprint": "flaky",
            "stable_build_number": w.flaky[0][0],
            "flaky_build_number": w.flaky[1][0],
            "project_id": str(w.project),
        }
    ]
    # A quarantine is proposed for the flaky test only (rate 0.667 >= 0.20 over 12 >= 10 runs).
    (proposal,) = ext.proposals
    assert (
        proposal["test_fingerprint"] == "flaky" and proposal["project_id"] == w.project
    )
    assert (
        proposal["pass_count"],
        proposal["fail_count"],
        proposal["flip_window_size"],
    ) == (4, 8, 12)
    assert (
        proposal["flip_rate"] == 0.667
        and proposal["detection_method"] == "flaky_sentinel_agent"
    )
    assert proposal["suite_name"] == "checkout"
    assert flaky["quarantine_request_id"] == str(uuid.UUID(int=1))

    contract = result["agent_contracts"]["flaky_sentinel"]
    assert "contract_validation_error" not in contract
    assert contract["confidence"] == 85
    assert [r["id"] for r in contract["evidence_refs"]] == [flaky_id, regression_id]
    agent.mark_stage_done.assert_awaited_once_with(
        PIPELINE, result_data={"flaky_investigated": 2}
    )
    (decision,) = agent._stage_decisions[PIPELINE]
    assert decision["chosen"] == "investigate"
    assert decision["context"] == {"candidates": 3, "investigated": 3, "capped": False}


async def test_a_confident_ml_not_flaky_overrides_the_heuristics(
    world, ext, monkeypatch
):
    w = await _seed_flaky_and_regression(world)
    ext.ml_confidence = 0.1  # at or below the skeptic bound (0.30)

    result = await _agent(monkeypatch).run(
        _state(w.project, {w.flaky[-1][1]: {"is_flaky": True}})
    )

    (finding,) = result["flaky_findings"]
    assert finding["is_flaky"] is False
    assert finding["verdict"]["likely_cause_code"] == "likely_regression"
    assert finding["recommendation"].startswith("INVESTIGATE AS BUG")
    assert ext.proposals == []


@pytest.mark.parametrize(
    "pattern,rate,prefix",
    [
        (
            [P, F, P, F, P, F, P, F, P, F, P, F],
            0.5,
            "INVESTIGATE URGENTLY",
        ),  # 0.5 is not > 0.5
        (
            [P, P, P, F, P, P, P, F, P, P, P, F],
            0.25,
            "MONITOR -- flaky",
        ),  # 0.25 is not > 0.25
    ],
)
async def test_flaky_recommendation_follows_the_failure_rate(
    world, ext, monkeypatch, pattern, rate, prefix
):
    p = await world.project("p")
    rows = await world.history(p, "t", pattern)
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(_state(p, {rows[-1][1]: {"is_flaky": True}}))
    )["flaky_findings"]

    assert finding["is_flaky"] is True and finding["failure_rate"] == rate
    assert finding["recommendation"].startswith(prefix)
    assert (
        len(ext.proposals) == 1
    )  # both rates are >= the 0.20 default floor over 12 runs


async def test_the_project_policy_raises_the_quarantine_bar(world, ext, monkeypatch):
    w = await _seed_flaky_and_regression(world)
    world.db.add(
        QuarantineLifecyclePolicy(
            project_id=w.project,
            detection_min_runs=15,
            detection_flip_rate_threshold=0.2,
        )
    )
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(
            _state(w.project, {w.flaky[-1][1]: {"is_flaky": True}})
        )
    )["flaky_findings"]

    assert finding["recommendation"].startswith("QUARANTINE")  # still the advice...
    assert (
        ext.proposals == [] and finding["quarantine_request_id"] is None
    )  # ...but 12 runs < 15


async def test_short_history_is_reported_as_insufficient(world, ext, monkeypatch):
    p = await world.project("p")
    rows = await world.history(p, "new_test", [P, F])
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(_state(p, {rows[-1][1]: {"is_flaky": True}}))
    )["flaky_findings"]

    assert finding == {
        "test_case_id": rows[-1][1],
        "test_name": "name::new_test",
        "flaky_since": "insufficient history",
        "recommendation": "MONITOR -- insufficient history to determine onset",
    }
    assert ext.build_change_calls == [] and ext.proposals == []


# ── run(): scope and the build-change lookup ─────────────────────────────────


async def test_no_flaky_candidates_skips_the_stage(ext, monkeypatch):
    agent = _agent(monkeypatch)

    result = await agent.run(
        _state(uuid.uuid4(), {str(uuid.uuid4()): {"failure_category": "PRODUCT_BUG"}})
    )

    assert result["flaky_findings"] == []
    (decision,) = agent._stage_decisions[PIPELINE]
    assert decision["chosen"] == "skip_no_candidates"
    assert "none of 1 analysis/analyses" in decision["rationale"]
    agent.mark_stage_done.assert_awaited_once_with(
        PIPELINE, result_data={"flaky_investigated": 0}
    )


async def test_more_than_ten_candidates_are_capped_and_the_cap_is_recorded(
    ext, monkeypatch
):
    agent = _agent(monkeypatch)
    analyses = {str(uuid.uuid4()): {"is_flaky": True} for _ in range(12)}

    result = await agent.run(_state(uuid.uuid4(), analyses))

    assert result["flaky_findings"] == []  # none of the ids exist
    (decision,) = agent._stage_decisions[PIPELINE]
    assert decision["context"] == {"candidates": 12, "investigated": 10, "capped": True}
    assert "(capped, 2 not examined)" in decision["rationale"]


@pytest.mark.parametrize("mode", ["tool_not_allowed", "tool_fails"])
async def test_build_change_lookup_is_skipped_when_blocked_or_failing(
    world, ext, monkeypatch, mode
):
    w = await _seed_flaky_and_regression(world)
    agent = _agent(monkeypatch)
    state = _state(w.project, {w.flaky[-1][1]: {"is_flaky": True}})

    if mode == "tool_not_allowed":
        with workflow_step_scope("flaky_step", allowed_tools=["something_else"]):
            result = await agent.run(state)
        assert ext.build_change_calls == []
    else:
        ext.build_change_error = RuntimeError("github unreachable")
        result = await agent.run(state)
        assert len(ext.build_change_calls) == 1

    (finding,) = result["flaky_findings"]
    assert finding["change_summary"] == "Build change lookup skipped."
    assert finding["flaky_since_build"] == w.flaky[1][0]  # onset is still reported


async def test_the_first_failing_step_is_attributed(world, ext, monkeypatch):
    w = await _seed_flaky_and_regression(world)
    canonical = uuid.uuid4()
    world.db.add(
        CanonicalTestCase(
            id=canonical,
            project_id=w.project,
            test_suite_id=uuid.uuid4(),
            test_fingerprint="flaky",
            test_name="name::flaky",
        )
    )
    await world.db.flush()
    for ordinal, name, status in (
        (1, "Given a cart", P),
        (2, "Then the total is 3", F),
        (3, "And tax", F),
    ):
        world.db.add(
            TestStep(
                id=uuid.uuid4(),
                canonical_test_case_id=canonical,
                ordinal=ordinal,
                depth=0,
                name=name,
                keyword="Then",
                status=status,
                expected_value="3" if ordinal == 2 else None,
                actual_value="2" if ordinal == 2 else None,
            )
        )
    # Another project's catalog row for the same fingerprint must not be used.
    other = await world.project("elsewhere")
    world.db.add(
        CanonicalTestCase(
            id=uuid.uuid4(),
            project_id=other,
            test_suite_id=uuid.uuid4(),
            test_fingerprint="flaky",
            test_name="name::flaky",
        )
    )
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(
            _state(w.project, {w.flaky[-1][1]: {"is_flaky": True}})
        )
    )["flaky_findings"]

    attribution = finding["step_attribution"]
    assert attribution["has_failing_step"] is True
    assert (attribution["ordinal"], attribution["step_name"]) == (
        2,
        "Then the total is 3",
    )
    assert attribution["failing_step_count"] == 2 and attribution["total_steps"] == 3


async def test_a_skipped_run_is_no_evidence(world, ext, monkeypatch):
    """Failed every time it ran, skipped in every other run: a bug to fix, with nothing to put away."""
    p = await world.project("p")
    rows = await world.history(p, "t", [F, "SKIPPED"] * 11 + [F])
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(_state(p, {rows[-1][1]: {"is_flaky": True}}))
    )["flaky_findings"]

    assert (finding["history_length"], finding["failure_rate"]) == (12, 1.0)
    assert finding["is_flaky"] is False
    assert finding["flaky_since_build"] == "unknown"
    assert finding["recommendation"].startswith("INVESTIGATE AS BUG")


async def test_a_flaky_label_without_failures_in_history_is_only_monitored(
    world, ext, monkeypatch
):
    """The classifier called it flaky, but this project's history never failed:
    not enough evidence, so neither quarantine nor bug -- monitor."""
    p = await world.project("p")
    rows = await world.history(p, "t", [P] * 6)
    await world.db.commit()

    (finding,) = (
        await _agent(monkeypatch).run(_state(p, {rows[-1][1]: {"is_flaky": True}}))
    )["flaky_findings"]

    assert finding["failure_rate"] == 0.0 and finding["is_flaky"] is False
    assert finding["verdict"]["likely_cause_code"] == "insufficient_data"
    assert finding["recommendation"].startswith("MONITOR -- not enough evidence")
    assert ext.proposals == [] and ext.build_change_calls == []
