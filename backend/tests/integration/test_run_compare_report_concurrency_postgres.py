"""Concurrent requests for one comparison reuse a single report and generation (#1121)."""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import ProjectActivityEvent, RunComparisonReport, TestRun as Run
from app.services import run_compare_ai_service as reports
from tests.integration.defect_w06_world import defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("timeout", [False, True], ids=["ready", "queued"])
async def test_simultaneous_report_requests_generate_once(monkeypatch, timeout):
    async with defect_world() as world:
        right = uuid.uuid4()
        async with world.sessions.begin() as db:
            db.add(Run(id=right, project_id=world.P, build_number=f"compare-{world.tag}", status="FAILED",
                       total_tests=1, failed_tests=1, primary_suite_name="checkout-api"))
            await db.flush()
            for run_id in (world.run_r, right):
                await world.case(db, run_id=run_id, test_name="test_cart", test_fingerprint="test_cart")

        # Fill all four pool slots with concurrent misses. Waiting on the
        # unique index alone would starve the separate activity session.
        start = asyncio.Barrier(4)
        generating = asyncio.Event()
        finish = asyncio.Event()
        calls = []
        dispatched = []
        read_cache = reports.get_cached_report

        async def simultaneous_miss(*args, **kwargs):
            answer = await read_cache(*args, **kwargs)
            if not generating.is_set():
                assert answer is None
                await asyncio.wait_for(start.wait(), timeout=10)
            return answer

        async def budget(project_id):
            assert project_id == world.P
            return SimpleNamespace(is_capped=lambda: False)

        async def generate(self, payload):
            calls.append(payload)
            generating.set()
            await finish.wait()
            if timeout:
                raise asyncio.TimeoutError
            return reports.build_validated_fallback_report(payload)

        monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: None)
        monkeypatch.setattr(reports, "get_cached_report", simultaneous_miss)
        monkeypatch.setattr("app.worker.tasks.generate_run_compare_report.delay", lambda **kw: dispatched.append(kw))
        monkeypatch.setattr("app.services.llm_cost_budget.check_and_apply_cap", budget)
        monkeypatch.setattr(reports.RunCompareAgent, "generate", generate)
        url = "/api/v1/runs/compare/report"
        params = {"left": str(world.run_r), "right": str(right)}
        initial = asyncio.gather(*(
            world.client.post(url, params=params, headers=world.member) for _ in range(4)
        ), return_exceptions=True)
        try:
            await asyncio.wait_for(generating.wait(), timeout=10)
            # Two more callers and the UI's read-only poll during the model call.
            pending = await asyncio.gather(
                world.client.post(url, params=params, headers=world.member),
                world.client.post(url, params=params, headers=world.member),
                world.client.get("/api/v1/runs/compare", params=params, headers=world.member),
            )
            for response in pending:
                assert response.status_code == 200
                assert response.json()["ai_report"]["status"] == "queued"
            async with world.sessions() as db:
                assert await read_cache(db, project_id=world.P, left_run_id=world.run_r,
                                        right_run_id=right, suite_name="checkout-api") is None
        finally:
            finish.set()
            responses = await initial
        assert [getattr(r, "status_code", type(r).__name__) for r in responses] == [200] * 4
        answers = [response.json()["ai_report"] for response in responses]
        expected_status = "queued" if timeout else "ready"
        assert sorted(answer["status"] for answer in answers) == ["queued"] * 3 + [expected_status]
        assert len(calls) == 1
        assert len(dispatched) == int(timeout)
        async with world.sessions() as db:
            [report] = (await db.scalars(select(RunComparisonReport).where(
                RunComparisonReport.project_id == world.P,
            ))).all()
            assert (report.left_run_id, report.right_run_id) == (world.run_r, right)
            assert (report.status, report.created_by_user_id) == (expected_status, world.member_id)
            if not timeout:
                [ready] = [answer for answer in answers if answer["status"] == "ready"]
                assert report.ai_report["executive_summary"] == ready["executive_summary"]
            events = await db.scalars(select(ProjectActivityEvent.id).where(
                ProjectActivityEvent.project_id == world.P, ProjectActivityEvent.event_type == "analysis.triggered",
            ))
            assert len(events.all()) == 1

        saved = await world.client.get("/api/v1/runs/compare", params=params, headers=world.member)
        assert saved.json()["ai_report"]["status"] == expected_status
        denied = await world.client.post(url, params=params, headers=world.outsider)
        assert denied.status_code == 403
        assert len(calls) == 1


async def test_abandoned_report_claim_releases_the_pair_for_retry():
    async with defect_world() as world:
        right = uuid.uuid4()
        async with world.sessions.begin() as db:
            db.add(Run(id=right, project_id=world.P, build_number=f"retry-{world.tag}", status="PASSED"))
        scope = dict(project_id=world.P, left_run_id=world.run_r, right_run_id=right, suite_name="Checkout")
        payload = {"data_gap": False, "detail_availability": {"left": "complete", "right": "empty"}}
        async with world.sessions() as owner, world.sessions() as retry:
            assert await reports.mark_queued(owner, **scope, compare_payload=payload) is None
            same = {**scope, "suite_name": " checkout "}
            pending = await reports.mark_queued(retry, **same, compare_payload=payload)
            assert pending["status"] == "queued"
            await owner.rollback()
            assert await reports.get_cached_report(retry, **same) is None
            assert await reports.mark_queued(retry, **same, compare_payload=payload) is None
            await retry.commit()
        async with world.sessions() as db:
            assert (await reports.get_cached_report(db, **scope))["status"] == "queued"
