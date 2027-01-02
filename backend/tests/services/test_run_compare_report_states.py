"""A saved run comparison: what a reader sees while it is queued, ready, failed or unverified."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.postgres import RunComparisonReport
from app.services import run_compare_ai_service as compare
from tests.routers.router_app import database

VERIFIED = {"data_gap": False, "detail_availability": {"left": "complete", "right": "empty"}}


@pytest.fixture
async def db():
    async with database(RunComparisonReport) as maker:
        async with maker() as session:
            yield session


@pytest.fixture
def pair():
    return {"project_id": uuid.uuid4(), "left_run_id": uuid.uuid4(), "right_run_id": uuid.uuid4(),
            "suite_name": "Smoke"}


async def _rows(db) -> list[RunComparisonReport]:
    return list((await db.execute(select(RunComparisonReport))).scalars())


async def _finish(db, report, payload=VERIFIED) -> RunComparisonReport:
    [row] = await _rows(db)
    row.status, row.ai_report, row.compare_payload = "ready", report, payload
    await db.flush()
    return row


async def test_a_queued_comparison_is_shown_as_pending_only_for_its_own_pair(db, pair):
    assert await compare.get_cached_report(db, **pair) is None
    user = uuid.uuid4()
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED, created_by_user_id=user)
    report = await compare.get_cached_report(db, **pair)
    assert (report["status"], report["confidence"], report["key_differences"]) == ("queued", 0, [])
    [row] = await _rows(db)
    assert (row.created_by_user_id, row.prompt_version) == (user, compare.PROMPT_VERSION)
    for change in ({"project_id": uuid.uuid4()}, {"suite_name": "Checkout"}, {"suite_name": None},
                   {"left_run_id": pair["right_run_id"], "right_run_id": pair["left_run_id"]}):
        assert await compare.get_cached_report(db, **{**pair, **change}) is None


async def test_a_ready_report_is_kept_when_the_same_pair_is_asked_for_again(db, pair):
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED)
    await _finish(db, {"executive_summary": "two new failures"})
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED)
    assert await compare.get_cached_report(db, **pair) == {"executive_summary": "two new failures"}


@pytest.mark.parametrize("payload", [
    {}, {"data_gap": True, "detail_availability": {"left": "complete", "right": "complete"}},
    {"data_gap": False, "detail_availability": {"left": "complete"}},
    {"data_gap": False, "detail_availability": {"left": "complete", "right": "unavailable"}}])
async def test_a_report_on_partial_inputs_is_not_served_and_is_built_again(db, pair, payload):
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED)
    await _finish(db, {"executive_summary": "built on half the results"}, payload)
    assert await compare.get_cached_report(db, **pair) is None
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED)
    [row] = await _rows(db)
    assert (row.status, row.ai_report) == ("queued", None)


async def test_a_failure_says_why_and_a_new_request_clears_it(db, pair):
    await compare.mark_failed(db, **pair, compare_payload=VERIFIED, error_message="x" * 5000)
    report = await compare.get_cached_report(db, **pair)
    assert (report["status"], report["message"]) == ("failed", "x" * 1000)
    await compare.mark_queued(db, **pair, compare_payload=VERIFIED)
    [row] = await _rows(db)
    assert (row.status, row.error_message) == ("queued", None)
    row.status = "failed"
    await db.flush()
    assert "failed" in (await compare.get_cached_report(db, **pair))["message"]


async def test_only_workers_resume_an_existing_request_and_a_late_failure_preserves_success(db, pair):
    assert await compare.mark_queued(db, **pair, compare_payload=VERIFIED) is None
    # The normalized suite, not the original spelling, identifies the claim.
    same = {**pair, "suite_name": " smoke "}
    pending = await compare.mark_queued(db, **same, compare_payload=VERIFIED)
    assert pending["status"] == "queued"
    assert await compare.mark_queued(db, **same, compare_payload=VERIFIED, resume_queued=True) is None
    ready = {"status": "ready", "executive_summary": "Smoke passed"}
    await _finish(db, ready)
    # A worker redelivery must return the completed report without another model call.
    assert await compare.generate_and_save_report(
        db, **same, compare_payload=VERIFIED, cost_budget_prechecked=True,
    ) == ready
    await compare.mark_failed(db, **same, compare_payload=VERIFIED, error_message="late failure")
    assert await compare.get_cached_report(db, **pair) == ready
