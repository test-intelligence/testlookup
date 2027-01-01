"""Issue 1097. A passing suite must not supply the baseline of a different suite."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents import anomaly_agent, base
from app.models.postgres import TestRun as Run
from tests.integration.ai_history_seed import drop_project, dsn, seed_project

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("minimum", [1, 3])
async def test_stable_orders_is_not_a_regression_after_green_payments_runs(monkeypatch, minimum):
    engine = create_async_engine(dsn())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    agent = anomaly_agent.AnomalyDetectionAgent()
    monkeypatch.setattr(anomaly_agent, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(anomaly_agent.settings, "ANOMALY_MIN_HISTORY_RUNS", minimum)
    monkeypatch.setattr(anomaly_agent.settings, "ANOMALY_REGRESSION_THRESHOLD", 10.0)
    monkeypatch.setattr(base, "emit_event", AsyncMock())
    for method in ("mark_stage_running", "mark_stage_done", "broadcast_progress"):
        monkeypatch.setattr(agent, method, AsyncMock())

    project = None
    try:
        async with sessions.begin() as db:
            project = await seed_project(db)
            orders = []
            now = datetime.now(timezone.utc)
            for index, suite in enumerate(["payments"] * 3 + [" Orders ", "payments", "orders"]):
                run_id = uuid.uuid4()
                if suite != "payments":
                    orders.append(run_id)
                db.add(Run(
                    id=run_id, project_id=project, primary_suite_name=suite, branch="main",
                    build_number=str(index), created_at=now - timedelta(hours=6 - index),
                    status="PASSED" if suite == "payments" else "FAILED",
                    pass_rate=100.0 if suite == "payments" else 78.95,
                ))
        async with sessions() as db:
            first, second = orders
            baseline = agent._get_baseline_pass_rate
            assert await baseline(db, str(project), str(first), "main") == (None, [], None)
            expected = (78.95, [str(first)], str(first)) if minimum == 1 else (None, [], None)
            assert await baseline(db, str(project), str(second), "main") == expected
        result = await agent.run({
            "pipeline_run_id": str(uuid.uuid4()), "project_id": str(project), "test_run_id": str(second),
            "pass_rate": 78.95, "total_tests": 20, "branch": "main", "_cost_budget_mode_override": "rules",
        })
        assert result["errors"] == []
        assert result["is_regression"] is False
        assert not any(a["type"] == "pass_rate_regression" for a in result["anomalies"])
        assert "100%" not in result["anomaly_summary"]
    finally:
        if project is not None:
            await drop_project(sessions, project)
        await engine.dispose()
