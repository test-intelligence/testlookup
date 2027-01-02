"""A rerun changes the verdict, without turning a flaky pass into a clean one."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import postgres as pg
from app.services.flaky_score_service import MIN_OBSERVATIONS, score_project
from tests.integration.test_live_session_endings_postgres_redis import (
    _finish,
    _open,
    _persist,
    _send,
    _test,
    api as api,
    infra as infra,
    pipeline as pipeline,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def _batch(infra, pipeline, build, *statuses):
    async with infra.sessions.begin() as db:
        run = await pipeline.create_run_from_payload(
            db, project_id=str(infra.project), build_number=build, ingestion_source="sdk",
        )
        results = [_test("checkout", status, class_name="Shop", suite_name="Cart") for status in statuses]
        assert await pipeline.ingest_test_results(db, run, results) == 1
    await pipeline.finalize_run(str(run.id), str(infra.project), build, run_ai=False)
    return run.id


@pytest.mark.parametrize("delivery", ["batch", "close", "event"])
@pytest.mark.parametrize("first,last", [("FAILED", "PASSED"), ("PASSED", "FAILED")])
async def test_latest_result_keeps_rerun_evidence(infra, api, pipeline, delivery, first, last):
    if delivery == "batch":
        run_id = await _batch(infra, pipeline, "same-build", first)
        assert await _batch(infra, pipeline, "same-build", last) == run_id
        # Redelivery of the winning outcome cannot erase the evidence or add a retry.
        assert await _batch(infra, pipeline, "same-build", last) == run_id
    else:
        opened = await _open(api, infra)
        for status in (first, last, last):
            await _send(api, opened, _test("checkout", status, class_name="Shop", suite_name="Cart"))
        await _finish(api, opened, delivery)
        run_id = await _persist(infra, pipeline, opened)

    run = (await api.get(f"runs/{run_id}")).json()
    passed = int(last == "PASSED")
    assert (run["status"], run["total_tests"], run["passed_tests"], run["failed_tests"]) == (
        last, 1, passed, 1 - passed,
    )
    [case] = (await api.get(f"runs/{run_id}/tests")).json()["items"]
    path = f"runs/{run_id}/tests/{case['id']}"
    [point] = (await api.get(f"{path}/history")).json()["history"]
    detail = (await api.get(f"{path}/rich-detail")).json()
    for item in (case, (await api.get(path)).json(), detail, detail["execution"], point):
        assert item["status"] == last
        assert item["previous_status"] == first
        assert item["is_flaky_run"] is True and item["retry_count"] == 1
    assert run["passed_after_failure_tests"] == passed
    assert run["failed_after_pass_tests"] == 1 - passed

    # A retry contributes once to the score, not an extra run to its denominator.
    async with infra.sessions() as db:
        [score] = await score_project(db, infra.project)
        assert score.observation_count == 1 and score.components["retry_rate"] == 1
        assert not score.is_scored
    for i in range(MIN_OBSERVATIONS - 1):
        await _batch(infra, pipeline, f"reference-{i}", last)
    async with infra.sessions() as db:
        [score] = await score_project(db, infra.project)
        assert score.observation_count == MIN_OBSERVATIONS
        assert score.components["retry_rate"] == pytest.approx(1 / MIN_OBSERVATIONS)
        assert score.components["result_volatility"] == 0
        assert score.score == pytest.approx(score.weights["retry_rate"] / MIN_OBSERVATIONS)


async def test_single_report_duplicates_keep_worst_outcome(infra, pipeline):
    run_id = await _batch(infra, pipeline, "same-report", "FAILED", "PASSED")
    async with infra.sessions() as db:
        [case] = (await db.scalars(select(pg.TestCase).where(pg.TestCase.test_run_id == run_id))).all()
        assert case.status == "FAILED"
        assert not case.retry_count and not case.is_flaky_run


async def test_live_repeats_in_one_batch_keep_the_failure(infra, api, pipeline):
    opened = await _open(api, infra)
    await _send(api, opened, _test("checkout", "BROKEN"), _test("checkout", "PASSED"))
    await _finish(api, opened, "close")
    run_id = await _persist(infra, pipeline, opened)
    [case] = (await api.get(f"runs/{run_id}/tests")).json()["items"]
    assert case["status"] == "PASSED" and case["previous_status"] == "BROKEN"
    assert case["is_flaky_run"] is True and case["retry_count"] == 1
