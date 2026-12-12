"""Latest-analysis acceptance and its release projection stay atomic on PostgreSQL.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests.integration.ai_history_seed import (
    drop_project,
    dsn,
    seed_analysis,
    seed_project,
    seed_run,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def engine():
    value = create_async_engine(dsn(), pool_size=1, max_overflow=0)
    yield value
    await value.dispose()


@pytest.fixture
async def factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def world(factory):
    from app.models.postgres import TestCase
    from app.services.failure_category_sync import SOURCE_CORROBORATED

    async with factory() as db:
        project_id = await seed_project(db, "analysis-retry-projection")
        run_id, case_ids = await seed_run(
            db,
            project_id,
            1,
            fingerprints=["checkout-card-history"],
        )
        test_case = await db.get(TestCase, case_ids[0])
        test_case.failure_category = "FLAKY"
        test_case.failure_category_source = SOURCE_CORROBORATED
        await seed_analysis(
            db,
            test_case.id,
            failure_category="FLAKY",
            root_cause_summary="Ordered run history confirms intermittent failures.",
            confidence_score=82,
            is_flaky=True,
            routing_metadata={
                "analysis_mode": "rules",
                "release_category_status": "trusted",
                "release_flakiness_status": "history_derived",
            },
        )
        await db.commit()
    yield SimpleNamespace(project_id=project_id, run_id=run_id, case_id=case_ids[0])
    await drop_project(factory, project_id)


async def test_failed_retry_preserves_latest_rows_and_release_count(
    world,
    factory,
    monkeypatch,
):
    from app.agents import analysis_agent as analysis_module
    from app.models.postgres import AIAnalysis, TestCase
    from app.services import ai_history_service, cache_service
    from app.services.run_release_signals import load_run_release_signals

    monkeypatch.setattr(analysis_module, "AsyncSessionLocal", factory)
    monkeypatch.setattr(
        ai_history_service,
        "stage_analysis_versions",
        AsyncMock(),
    )
    monkeypatch.setattr("app.db.mongo.get_mongo_db", MagicMock())
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", AsyncMock())

    await analysis_module.AnalysisAgent()._batch_upsert_analyses({
        str(world.case_id): {
            "root_cause_summary": "Analysis service was unavailable.",
            "failure_category": "UNKNOWN",
            "confidence_score": 0,
            "is_flaky": True,
            "requires_human_review": True,
            "error": "configured model unavailable",
            "_audit": {
                "analysis_mode": None,
                "fallback_from": "llm",
                "fallback_reason": "model unavailable",
            },
        }
    })

    async with factory() as db:
        analysis = (
            await db.execute(
                select(AIAnalysis).where(AIAnalysis.test_case_id == world.case_id)
            )
        ).scalar_one()
        test_case = await db.get(TestCase, world.case_id)
        signals = await load_run_release_signals(
            db,
            world.run_id,
            world.project_id,
        )

    assert analysis.failure_category == "FLAKY"
    assert analysis.root_cause_summary.startswith("Ordered run history")
    assert analysis.confidence_score == 82
    assert analysis.is_flaky is True
    assert test_case.failure_category == "FLAKY"
    assert test_case.failure_category_source == "corroborated"
    assert signals["blocking_failures"] == 0


async def test_unverified_automated_flaky_result_cannot_exempt_release(
    world,
    factory,
    monkeypatch,
):
    from app.agents import analysis_agent as analysis_module
    from app.models.postgres import AIAnalysis, TestCase
    from app.services import ai_history_service, cache_service
    from app.services.run_release_signals import load_run_release_signals

    monkeypatch.setattr(analysis_module, "AsyncSessionLocal", factory)
    monkeypatch.setattr(ai_history_service, "stage_analysis_versions", AsyncMock())
    monkeypatch.setattr("app.db.mongo.get_mongo_db", MagicMock())
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", AsyncMock())

    await analysis_module.AnalysisAgent()._batch_upsert_analyses({
        str(world.case_id): {
            "root_cause_summary": "The classifier tentatively labelled this intermittent.",
            "failure_category": "FLAKY",
            "confidence_score": 90,
            "is_flaky": True,
            "classified_by": "rules_engine",
            "requires_human_review": False,
        }
    })

    async with factory() as db:
        analysis = (
            await db.execute(
                select(AIAnalysis).where(AIAnalysis.test_case_id == world.case_id)
            )
        ).scalar_one()
        test_case = await db.get(TestCase, world.case_id)
        signals = await load_run_release_signals(db, world.run_id, world.project_id)

    assert analysis.failure_category == "FLAKY"
    assert analysis.is_flaky is False
    assert analysis.requires_human_review is True
    assert test_case.failure_category == "UNKNOWN"
    assert test_case.failure_category_source == "analysis"
    assert signals["blocking_failures"] == 1


async def test_history_confirmed_automated_flaky_result_can_exempt_release(
    world,
    factory,
    monkeypatch,
):
    from app.agents import analysis_agent as analysis_module
    from app.models.postgres import AIAnalysis, TestCase
    from app.services import ai_history_service, cache_service
    from app.services.run_release_signals import load_run_release_signals
    from app.services.test_history_service import summarise_history

    monkeypatch.setattr(analysis_module, "AsyncSessionLocal", factory)
    monkeypatch.setattr(ai_history_service, "stage_analysis_versions", AsyncMock())
    monkeypatch.setattr("app.db.mongo.get_mongo_db", MagicMock())
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", AsyncMock())
    history = summarise_history([
        {"status": "PASSED"},
        {"status": "FAILED", "error_message": "AssertionError: total differed"},
        {"status": "PASSED"},
        {"status": "FAILED", "error_message": "AssertionError: total differed"},
    ])

    await analysis_module.AnalysisAgent()._batch_upsert_analyses({
        str(world.case_id): {
            "root_cause_summary": "Ordered history confirms intermittent failures.",
            "failure_category": "FLAKY",
            "confidence_score": 82,
            "is_flaky": False,
            "classified_by": "rules_engine",
            "requires_human_review": False,
            "flakiness_data": history,
        }
    })

    async with factory() as db:
        analysis = (
            await db.execute(
                select(AIAnalysis).where(AIAnalysis.test_case_id == world.case_id)
            )
        ).scalar_one()
        test_case = await db.get(TestCase, world.case_id)
        signals = await load_run_release_signals(db, world.run_id, world.project_id)

    assert analysis.failure_category == "FLAKY"
    assert analysis.is_flaky is True
    assert analysis.requires_human_review is False
    assert test_case.failure_category == "FLAKY"
    assert test_case.failure_category_source == "corroborated"
    assert signals["blocking_failures"] == 0
