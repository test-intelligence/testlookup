"""The failing tests the chat names for a run (``failure_detail``), read from stored rows.

It exists because summaries said "3 tests failed" and could not say which. So every failure of the run must be
there or be counted as left out, and an unanalysed failure must not look like a classified one.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from app.models.postgres import AIAnalysis
from app.models.postgres import TestCase as CaseRow
from app.services.failure_detail_service import failure_detail, format_for_prompt
from tests.integration_world_fakes import add_project, add_run, open_world

NOTHING = {"suite": None, "failures": [], "returned": 0, "total": 0, "truncated": False}


@pytest.fixture
async def run():
    """Four failures: two analysed (40 % and 90 %), one analysed at 0 %, one never analysed."""
    async with open_world() as maker:
        project = await add_project(maker)
        rid = await add_run(maker, project, {
            "bare": ("FAILED", "  "), "guess": ("BROKEN", "x" * 500), "sure": ("FAILED", " Expected 3, got 2\n"),
            "clueless": ("FAILED", "boom"), "fine": ("PASSED", None), "off": ("SKIPPED", "not today"),
        }, primary_suite_name="checkout")
        await add_run(maker, project, {"elsewhere": ("FAILED", "another run")}, minutes=5)
        async with maker() as db:
            ids = dict((await db.execute(
                select(CaseRow.test_fingerprint, CaseRow.id).where(CaseRow.test_run_id == rid))).all())
            await db.execute(update(CaseRow).where(CaseRow.id == ids["guess"]).values(suite_name=" payments "))
            db.add_all([
                AIAnalysis(test_case_id=ids["guess"], failure_category="FLAKY", confidence_score=40, is_flaky=True,
                           root_cause_summary=" "),
                AIAnalysis(test_case_id=ids["sure"], failure_category="PRODUCT_BUG", confidence_score=90,
                           is_flaky=False, root_cause_summary=" The total is rounded. "),
                AIAnalysis(test_case_id=ids["clueless"], confidence_score=0),
            ])
            await db.commit()
        yield SimpleNamespace(maker=maker, id=rid, ids=ids)


async def detail(run, rid=None, **options) -> dict:
    async with run.maker() as db:
        return await failure_detail(db, rid or run.id, **options)


async def test_every_failure_of_the_run_is_named_the_surest_finding_first(run):
    found = await detail(run)

    assert [f["test_name"] for f in found["failures"]] == ["test_sure", "test_guess", "test_clueless", "test_bare"]
    assert (found["suite"], found["returned"], found["total"], found["truncated"]) == ("checkout", 4, 4, False)
    assert found["failures"][0] == {
        "test_case_id": str(run.ids["sure"]), "test_name": "test_sure", "suite": "checkout", "status": "FAILED",
        "error_message": "Expected 3, got 2", "failure_category": "PRODUCT_BUG", "confidence_score": 90,
        "root_cause_summary": "The total is rounded.", "is_flaky": False,
    }


async def test_a_failure_nobody_analysed_is_not_given_a_category(run):
    *_, clueless, bare = (await detail(run))["failures"]

    assert (bare["failure_category"], bare["confidence_score"], bare["root_cause_summary"], bare["is_flaky"]) == (
        None, None, None, None)
    assert bare["error_message"] is None
    assert (clueless["failure_category"], clueless["confidence_score"]) == (None, 0)


async def test_a_tests_own_suite_wins_and_long_errors_are_cut(run):
    guess = (await detail(run))["failures"][1]

    assert (guess["suite"], guess["status"], guess["is_flaky"]) == ("payments", "BROKEN", True)
    assert len(guess["error_message"]) == 400
    assert guess["root_cause_summary"] is None


@pytest.mark.parametrize(("limit", "shown"), [(3, 3), (4, 4), (0, 1)])
async def test_a_shortened_list_says_how_many_there_are(run, limit, shown):
    found = await detail(run, limit=limit)

    assert (len(found["failures"]), found["returned"], found["total"]) == (shown, shown, 4)
    assert found["truncated"] is (shown < 4)


async def test_no_run_or_no_database_gives_an_empty_answer_not_an_error(run):
    """The second says that it is no answer, so that the chat does not report a run without failures."""
    assert await detail(run, uuid.uuid4()) == NOTHING
    down = SimpleNamespace(execute=AsyncMock(side_effect=ConnectionError("database is away")))
    unread = await failure_detail(down, run.id)
    assert unread == {**NOTHING, "unavailable": True}
    assert format_for_prompt(NOTHING) == "Failing tests: none recorded for this run."
    assert "could not be read" in format_for_prompt(unread) and "none recorded" not in format_for_prompt(unread)
