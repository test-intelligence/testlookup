"""The tags the AI analysis leaves on tests and runs (``auto_tagging_service.auto_tag_after_analysis``).

They are filters on the runs and tests pages. The outcome tags are in ``test_duplicate_and_suite_sync_rows.py``.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from app.models.postgres import AIAnalysis
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services.auto_tagging_service import auto_tag_after_analysis
from tests.integration_world_fakes import add_project, add_run, open_world


@pytest.fixture
async def world():
    async with open_world() as maker:
        yield maker, await add_project(maker, "Ours")


async def analysed(maker, project, verdicts: dict, tags: dict | None = None, **fields) -> uuid.UUID:
    """A run whose tests carry the given ``(category, is_flaky)`` verdicts; None is a test nobody analysed."""
    run = await add_run(maker, project, {name: ("FAILED", "x") for name in verdicts}, **fields)
    async with maker() as db:
        for case in (await db.execute(select(CaseRow).where(CaseRow.test_run_id == run))).scalars().all():
            case.tags = (tags or {}).get(case.test_fingerprint)
            verdict = verdicts[case.test_fingerprint]
            if verdict is not None:
                category, flaky = verdict
                db.add(AIAnalysis(test_case_id=case.id, failure_category=category, is_flaky=flaky))
        await db.commit()
    return run


async def tags_of(maker, run) -> tuple[list, dict]:
    async with maker() as db:
        cases = (await db.execute(select(CaseRow).where(CaseRow.test_run_id == run))).scalars().all()
        return (await db.get(RunRow, run)).tags or [], {case.test_fingerprint: case.tags or [] for case in cases}


async def tag(maker, run) -> dict:
    async with maker() as db:
        counts = await auto_tag_after_analysis(db, run)
        await db.commit()
    return counts


async def test_tests_and_their_run_carry_the_verdicts_signals(world):
    maker, project = world
    run = await analysed(maker, project, {
        "bug": ("PRODUCT_BUG", False), "both": ("PRODUCT_BUG", True), "flaky": ("ENVIRONMENT", True),
        "plain": ("TEST_DEFECT", False), "unread": None,
    }, tags={"bug": ["smoke"]})
    other = await analysed(maker, project, {"bug": ("PRODUCT_BUG", True)}, minutes=5)

    counts = await tag(maker, run)

    assert counts == {"flaky": 2, "regression": 2, "duplicate": 0, "run_tags": 2}
    assert await tags_of(maker, run) == (["flaky_content", "regression_detected"], {
        "bug": ["smoke", "regression"], "both": ["flaky", "regression"], "flaky": ["flaky"], "plain": [], "unread": [],
    })
    assert await tags_of(maker, other) == ([], {"bug": []}), "another run was tagged"


async def test_a_second_analysis_of_the_run_adds_nothing_twice(world):
    maker, project = world
    run = await analysed(maker, project, {"both": ("PRODUCT_BUG", True)})
    async with maker() as db:
        await db.execute(update(RunRow).where(RunRow.id == run).values(tags=["nightly"]))
        await db.commit()
    await tag(maker, run)
    before = await tags_of(maker, run)

    counts = await tag(maker, run)

    assert counts["regression"] == 0, "a test that was already marked was counted as new"
    assert before == (["nightly", "flaky_content", "regression_detected"], {"both": ["flaky", "regression"]})
    assert await tags_of(maker, run) == before


@pytest.mark.parametrize(("verdicts", "run_tags"), [
    ({"a": ("TEST_DEFECT", True), "b": ("ENVIRONMENT", False)}, ["flaky_content"]),
    ({"a": ("PRODUCT_BUG", False)}, ["regression_detected"]),
    ({"a": ("TEST_DEFECT", False), "b": (None, None)}, []),
    ({"a": None}, []),
], ids=["only flaky", "only a product bug", "neither", "nothing analysed"])
async def test_a_run_carries_only_the_signals_its_tests_have(world, verdicts, run_tags):
    maker, project = world
    run = await analysed(maker, project, verdicts)

    counts = await tag(maker, run)

    assert (await tags_of(maker, run))[0] == run_tags
    assert counts["run_tags"] == len(run_tags)


async def test_an_unknown_run_is_no_error(world):
    maker, _project = world
    assert await tag(maker, uuid.uuid4()) == {"flaky": 0, "regression": 0, "duplicate": 0, "run_tags": 0}
