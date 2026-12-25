"""Two late steps of ``ingestion_pipeline.finalize_run``: marking quarantined tests, and telling the code host.

The mark is what takes a quarantined test out of the release gate, so it must reach the new run and only the tests
that are really held. The posts are extras: a code host that is down must not keep the run from being finished.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.postgres import FlakyQuarantineRequest
from app.models.postgres import TestCase as CaseRow
from app.services import ingestion_pipeline
from tests.integration_world_fakes import add_project, add_run, open_world

POSTS = {
    "check run": "app.services.github_checks_service.post_check_run_for_run",
    "pull request comment": "app.services.github_pr_comment_service.post_pr_summary_for_run",
    "merge request note": "app.services.gitlab_integration_service.post_mr_note_for_run",
    "commit status": "app.services.gitlab_integration_service.post_commit_status_for_run",
}


@pytest.fixture
async def world(monkeypatch):
    """The real ``finalize_run`` on SQLite. Of its isolated steps only the quarantine step runs."""
    run_step = ingestion_pipeline._run_isolated_step

    async def only_the_quarantine_step(name, step):
        return await run_step(name, step) if name == "quarantine_tagging" else True

    done = []
    monkeypatch.setattr(ingestion_pipeline, "_run_isolated_step", only_the_quarantine_step)
    monkeypatch.setattr(ingestion_pipeline, "_update_run_aggregates", AsyncMock())
    monkeypatch.setattr("app.services.run_downstream_outbox.stage_finalize_operations", AsyncMock())
    monkeypatch.setattr("app.services.run_downstream_outbox.activate_finalize_operations",
                        AsyncMock(side_effect=lambda _db, *, run_id: done.append(run_id)))
    monkeypatch.setattr("app.services.cache_service.invalidate_analytics_cache", AsyncMock())
    flag = AsyncMock(return_value=True)
    monkeypatch.setattr("app.services.flaky_quarantine_service._feature_enabled", flag)
    posts = {name: AsyncMock(return_value={"skipped": "not connected"}) for name in POSTS}
    for name, target in POSTS.items():
        monkeypatch.setattr(target, posts[name])
    async with open_world() as maker:
        monkeypatch.setattr(ingestion_pipeline, "AsyncSessionLocal", maker)
        yield SimpleNamespace(maker=maker, ours=await add_project(maker, "Ours"), theirs=await add_project(maker, "Theirs"),
                              flag=flag, posts=posts, done=done)


async def finalize(world, run: uuid.UUID) -> None:
    await ingestion_pipeline.finalize_run(str(run), str(world.ours), "7", run_ai=False)


async def tags(world, run: uuid.UUID) -> dict[str, list]:
    async with world.maker() as db:
        cases = (await db.execute(select(CaseRow).where(CaseRow.test_run_id == run))).scalars().all()
        return {case.test_fingerprint: case.tags or [] for case in cases}


async def test_a_held_test_is_marked_in_the_new_run(world):
    names = ("held", "held again", "asked for", "let go", "healthy")
    earlier = await add_run(world.maker, world.ours, {"held": ("FAILED", "x")})
    run = await add_run(world.maker, world.ours, {name: ("FAILED", "x") for name in names}, minutes=5)
    async with world.maker() as db:
        for project, name, status in (
            (world.ours, "held", "QUARANTINED"), (world.ours, "held again", "RE_QUARANTINED"),
            (world.ours, "asked for", "PROPOSED"), (world.ours, "let go", "RELEASED"),
            (world.theirs, "healthy", "QUARANTINED"),
        ):
            db.add(FlakyQuarantineRequest(project_id=project, test_fingerprint=name, test_name=name, status=status))
        case = (await db.execute(select(CaseRow).where(CaseRow.test_run_id == run, CaseRow.test_fingerprint == "held"))).scalar_one()
        case.tags = ["smoke"]
        await db.commit()
    marked = {"held": ["smoke", "quarantined"], "held again": ["quarantined"], "asked for": [], "let go": [], "healthy": []}

    await finalize(world, run)
    assert await tags(world, run) == marked
    await finalize(world, run)  # the worker may run it again
    assert await tags(world, run) == marked
    assert await tags(world, earlier) == {"held": []}, "a run from before the quarantine was changed"


async def test_nothing_is_marked_while_the_quarantine_workflow_is_off(world):
    world.flag.return_value = False
    run = await add_run(world.maker, world.ours, {"held": ("FAILED", "x")})
    async with world.maker() as db:
        db.add(FlakyQuarantineRequest(project_id=world.ours, test_fingerprint="held", test_name="held", status="QUARANTINED"))
        await db.commit()

    await finalize(world, run)

    assert await tags(world, run) == {"held": []}


@pytest.mark.parametrize("broken", [*POSTS, "all of them"])
async def test_a_code_host_that_fails_costs_only_its_own_post(world, broken):
    run = await add_run(world.maker, world.ours, {"a": ("PASSED", None)})
    for name, post in world.posts.items():
        if broken in (name, "all of them"):
            post.side_effect = RuntimeError("the code host is down")

    await finalize(world, run)

    assert {name: [call.args for call in post.await_args_list] for name, post in world.posts.items()} == {
        name: [(run,)] for name in POSTS}
    assert world.done == [run], "the run was never released to the next stage"
