"""Which failing tests a "suspect commits" question is about (``commit_attribution_service.rank_suspects``).

The commits are ranked by the files the chosen tests touch. Asked about one test, one cluster or the whole run,
the answer must rest on exactly those tests: a wrong set names the wrong person's commit first.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models.postgres import FailureCluster, RunCommitRange
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import commit_attribution_service as attribution
from tests.integration_world_fakes import T0, add_project, add_run, open_world

PAYMENTS, WEB = "a" * 40, "b" * 40


def cluster(run, name: str, members, *, minutes: int, pipeline=None) -> FailureCluster:
    return FailureCluster(test_run_id=run, cluster_id=name, label=name, member_test_ids=members,
                          pipeline_run_id=pipeline, created_at=T0 + timedelta(minutes=minutes))


@pytest.fixture
async def world():
    """A run where a payments test failed and a cart test broke, and two commits: payments, then web."""
    async with open_world() as maker:
        project = await add_project(maker)
        other = await add_run(maker, project, {"elsewhere": ("FAILED", "x")}, minutes=-60)
        run = await add_run(maker, project, {
            "pay": ("FAILED", "x"), "cart": ("BROKEN", "x"), "docs": ("PASSED", None), "off": ("SKIPPED", None),
        }, ci_repo="acme/shop")
        first, second = uuid.uuid4(), uuid.uuid4()
        async with maker() as db:
            for fingerprint, where in {"pay": "services.payments.ChargeTest", "cart": "web.CartTest",
                                       "docs": "docs.GuideTest", "elsewhere": "services.payments.ChargeTest"}.items():
                await db.execute(update(CaseRow).where(CaseRow.test_fingerprint == fingerprint).values(class_name=where))
            ids = dict((await db.execute(select(CaseRow.test_fingerprint, CaseRow.id))).all())
            db.add(RunCommitRange(run_id=run, project_id=project, source="supplied", commits=[
                {"sha": PAYMENTS, "files": ["services/payments/charge.py"]}, {"sha": WEB, "files": ["web/cart.ts"]},
            ]))
            db.add_all([
                cluster(run, "old", [str(ids["cart"])], minutes=1, pipeline=first),
                cluster(run, "pay", ["not-an-id", str(ids["pay"])], minutes=2, pipeline=second),
                cluster(run, "nobody", ["not-an-id"], minutes=2, pipeline=second),
                cluster(other, "foreign", [str(ids["elsewhere"])], minutes=3, pipeline=uuid.uuid4()),
            ])
            await db.commit()
        yield SimpleNamespace(maker=maker, run=run, other=other)


async def ask(world, run=None, **about) -> dict:
    async with world.maker() as db:
        return await attribution.rank_suspects(db, await db.get(RunRow, run or world.run), **about)


@pytest.mark.parametrize(("about", "suspect"), [
    ({"fingerprint": "pay"}, PAYMENTS), ({"fingerprint": "cart"}, WEB), ({"cluster_id": "pay"}, PAYMENTS),
], ids=["one test", "another test", "a cluster"])
async def test_the_commit_that_touched_the_asked_tests_files_comes_first(world, about, suspect):
    answer = await ask(world, **about)

    assert (answer["available"], answer["target_test_count"], answer["has_location_signal"]) == (True, 1, True)
    top = answer["suspects"][0]
    assert (top["sha"], top["rationale"]["overlap_score"] > 0) == (suspect, True)
    assert answer["suspects"][1]["rationale"]["overlap_score"] == 0
    assert top["commit_url"] == f"https://github.com/acme/shop/commit/{suspect}"


async def test_without_a_choice_every_failed_and_broken_test_of_the_run_counts(world):
    answer = await ask(world)

    assert answer["target_test_count"] == 2
    assert all(row["rationale"]["overlap_score"] > 0 for row in answer["suspects"])


@pytest.mark.parametrize("about", [
    {"fingerprint": "elsewhere"}, {"cluster_id": "foreign"}, {"cluster_id": "gone"}, {"cluster_id": "nobody"},
    {"cluster_id": "old"},
], ids=["a test of another run", "a cluster of another run", "an unknown cluster", "a cluster without tests",
        "a cluster of an earlier analysis"])
async def test_a_question_about_nothing_in_this_run_points_at_nobody(world, about):
    """The list is still there, newest first, but says it has no location to go by."""
    answer = await ask(world, **about)

    assert (answer["target_test_count"], answer["has_location_signal"]) == (0, False)
    assert [row["sha"] for row in answer["suspects"]] == [WEB, PAYMENTS]
    assert {row["rationale"]["overlap_score"] for row in answer["suspects"]} == {0}


async def test_a_run_without_a_commit_range_says_so(world):
    answer = await ask(world, world.other, fingerprint="elsewhere")

    assert (answer["available"], answer["reason"], answer["suspects"]) == (False, "no_commit_range", [])
