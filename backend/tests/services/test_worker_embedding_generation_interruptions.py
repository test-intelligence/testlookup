"""An embedding generation build, or the clean-up of an old one, that something overtakes half-way.

``tests/test_embedding_generation_task.py`` covers the undisturbed path over a fake state row. Here the row is
real and the world moves on during the work: the administrator changes the setting again, another worker takes
over, a store fails. Replaced: ChromaDB (its in-memory fake) and the PostgreSQL keyset build.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AppSetting, SemanticReindexJob, SettingsAuditLog
from app.services import chroma_collections as cc
from app.services import embedding_index_state as eis
from app.services import semantic_search
from app.services.embedding_function import DEFAULT_EMBEDDER
from app.worker import tasks
from tests.test_embedding_generation_task import FakeClient, kc
from tests.worker_session_fakes import WorkerDb
from tests.worker_task_fakes import LockRedis

LEGACY = cc.LEGACY_GENERATION
DEMO = cc.Generation("demo", DEFAULT_EMBEDDER)
NEWER = cc.Generation("newer", DEFAULT_EMBEDDER)
LONG_AGO = "2026-01-01T00:00:00+00:00"
SUPERSEDED = {"status": "superseded", "generation_tag": DEMO.tag}


@pytest.fixture
def world(monkeypatch):
    db = WorkerDb(["app_settings", "settings_audit_log", "projects", "test_runs", "test_cases",
                   "semantic_reindex_jobs"], monkeypatch)
    box = SimpleNamespace(db=db, client=FakeClient(), built=[], queued=[], during_build=None)

    async def chroma() -> FakeClient:
        return box.client

    async def no_function(_generation: cc.Generation) -> None:
        return None

    async def build_index(session: Any, generation: cc.Generation, *, deadline: float) -> tuple[int, bool]:
        box.built.append(generation)
        return await box.during_build(session) if box.during_build else (4, True)

    monkeypatch.setattr("app.db.chroma.get_configured_chroma_client", chroma)
    monkeypatch.setattr("app.db.redis_client.get_redis", LockRedis)
    monkeypatch.setattr(cc, "embedding_function_for", no_function)
    monkeypatch.setattr(semantic_search, "build_generation_index", build_index)
    monkeypatch.setattr(semantic_search, "reset_incremental_cursor", lambda _high_water: True)
    for task in (tasks.rebuild_embedding_generation, tasks.retire_embedding_generations):
        monkeypatch.setattr(task, "apply_async", lambda kwargs=None, countdown=None, _name=task.name.rsplit(".", 1)[-1]:
                            box.queued.append((_name, kwargs or {}, countdown)))
    yield box
    db.close()


def _save(world: SimpleNamespace, state: eis.EmbeddingIndexState) -> None:
    world.db.add(AppSetting(key=eis.EMBEDDING_STATE_KEY, value=state.as_value(), is_secret_backed=False))


def _state(world: SimpleNamespace) -> eis.EmbeddingIndexState:
    (row,) = world.db.all(AppSetting)
    return eis.parse_state(row.value)


def _building(**extra: Any) -> eis.EmbeddingIndexState:
    return eis.EmbeddingIndexState(target=DEMO.as_dict(), status="building", fence=3, **extra)


async def _write(session: Any, change: Any) -> None:
    """Another process changes the state row and commits."""
    row, state = await eis.lock_state(session)
    eis.stage_state(session, row, change(state), actor_id=None)
    await session.commit()


async def _ask_for_newer(session: Any) -> None:
    """The administrator saves another embedder while the build of ``DEMO`` runs."""
    await _write(session, lambda state: eis.request_target(state, NEWER, actor_id=None, now=datetime.now(timezone.utc)))


def _assert_newer_request_is_intact(world: SimpleNamespace) -> None:
    state = _state(world)
    assert (state.target, state.fence, state.status) == (NEWER.as_dict(), 4, "building")
    assert (state.families, state.lease, state.last_error) == ({}, None, None), "no trace of the older build"
    assert state.active == LEGACY.as_dict()
    assert world.queued == [], "the older build neither goes on nor retires anything"


# ── a build that is overtaken ────────────────────────────────────────────────


def test_a_setting_changed_during_the_build_stops_it(world):
    async def changed(session: Any) -> tuple[int, bool]:
        await _ask_for_newer(session)
        return 4, True

    world.during_build = changed
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3) == SUPERSEDED
    _assert_newer_request_is_intact(world)


def test_a_setting_changed_just_before_the_switch_is_not_switched_over(world, monkeypatch):
    catch_up = cc.catch_up_family

    async def changed_during(client: Any, base: str, **kwargs: Any) -> int:
        if base == "knowledge_chunks":
            async with world.db.session() as session:
                await _ask_for_newer(session)
        return await catch_up(client, base, **kwargs)

    monkeypatch.setattr(cc, "catch_up_family", changed_during)
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3) == SUPERSEDED
    _assert_newer_request_is_intact(world)
    assert world.db.all(SettingsAuditLog) == [], "no switch is on record"


def test_a_setting_changed_as_the_slice_ran_out_does_not_leave_two_builds_running(world, monkeypatch):
    commits = []

    async def changed_after_the_first_slice() -> None:
        commits.append(1)
        if len(commits) == 2:   # 1 = the claim, 2 = the slice's progress
            async with world.db.session() as session:
                await _ask_for_newer(session)

    async def one_slice(_session: Any) -> tuple[int, bool]:
        return 2, False

    monkeypatch.setattr(cc, "GENERATION_SLICE_SECONDS", 0)
    monkeypatch.setattr(cc, "invalidate_generations_cache", changed_after_the_first_slice)
    world.during_build = one_slice
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3) == SUPERSEDED
    _assert_newer_request_is_intact(world)


def test_a_worker_that_lost_its_lease_stops_and_leaves_the_new_owner_alone(world):
    theirs = {"owner": "other-worker", "until": "2999-01-01T00:00:00+00:00"}
    progress = {"test_case_search": {"state": "running", "processed": 9, "total": 20, "cursor": 0}}

    async def taken_over(session: Any) -> tuple[int, bool]:
        await _write(session, lambda state: replace(state, lease=theirs, families=progress))
        return 4, True

    world.during_build = taken_over
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3) == SUPERSEDED
    state = _state(world)
    assert (state.lease, state.families, state.status) == (theirs, progress, "building")
    assert world.queued == []


@pytest.mark.parametrize(("until", "outcome"), [
    ("2999-01-01T00:00:00", "busy"),       # no time zone: UTC
    ("2026-01-01T00:00:00", "switched"),
    ("soon", "switched"),
    (None, "switched"),
])
def test_an_unreadable_lease_never_blocks_the_build_for_good(world, until, outcome):
    _save(world, _building(lease={"owner": "other-worker", "until": until}))
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3)["status"] == outcome
    assert _state(world).active == (DEMO if outcome == "switched" else LEGACY).as_dict()


# ── a build that is resumed ──────────────────────────────────────────────────


def test_the_next_slice_goes_on_where_the_last_one_stopped(world):
    source, target = world.client.add(kc(LEGACY)), world.client.add(kc(DEMO))
    for item in ("k1", "k2", "k3"):
        source.seed(item, f"chunk {item}", [0.5, 0.25])
    for item in ("k1", "k2"):
        target.seed(item, "copied by the last slice", [0.5, 0.25])
    _save(world, _building(families={
        "test_case_search": {"state": "done", "processed": 4, "total": 4, "cursor": 0},
        "knowledge_chunks": {"state": "running", "processed": 2, "total": 3, "cursor": 2}}))
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3)["status"] == "switched"
    assert world.built == [], "the finished family is not built again"
    assert {item: row["document"] for item, row in target.rows.items()} == {
        "k1": "copied by the last slice", "k2": "copied by the last slice", "k3": "chunk k3"}


def test_a_build_that_finds_the_index_in_use_tries_again_shortly(world):
    async def busy(_session: Any) -> tuple[int, bool]:
        raise semantic_search.GenerationIndexBusy("held by the last slice")

    world.during_build = busy
    _save(world, _building())
    outcome = tasks.rebuild_embedding_generation.run(DEMO.tag, 3)
    assert outcome == {"status": "continuing", "generation_tag": DEMO.tag, "countdown": 30}
    assert world.queued == [("rebuild_embedding_generation", {"generation_tag": DEMO.tag, "fence": 3}, 30)]
    state = _state(world)
    assert (state.status, state.last_error) == ("building", None), "busy is not a failure"
    assert state.lease["released"] is True, "the next try is not locked out"


def test_a_build_that_finds_the_index_in_use_gives_way_to_a_newer_setting(world):
    async def busy(session: Any) -> tuple[int, bool]:
        await _ask_for_newer(session)
        raise semantic_search.GenerationIndexBusy("held by the last slice")

    world.during_build = busy
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3) == SUPERSEDED
    _assert_newer_request_is_intact(world)


# ── a build that fails ───────────────────────────────────────────────────────


def test_a_failure_of_the_old_build_is_not_blamed_on_the_newer_setting(world):
    async def changed_then_broke(session: Any) -> tuple[int, bool]:
        await _ask_for_newer(session)
        raise ConnectionError("chroma went away")

    world.during_build = changed_then_broke
    _save(world, _building())
    assert tasks.rebuild_embedding_generation.run(DEMO.tag, 3)["status"] == "failed"
    _assert_newer_request_is_intact(world)


def test_a_failure_that_cannot_be_recorded_still_reads_as_stalled_later(world, monkeypatch):
    """The settings page offers a new build once the lease of a build that stopped silently has run out."""
    async def everything_broke(_session: Any) -> tuple[int, bool]:
        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise ConnectionError("postgres went away too")

        monkeypatch.setattr(eis, "stage_state", refuse)
        raise ConnectionError("chroma went away")

    world.during_build = everything_broke
    _save(world, _building())
    outcome = tasks.rebuild_embedding_generation.run(DEMO.tag, 3)
    assert outcome["status"] == "failed" and "did not answer" in outcome["error"]
    state = _state(world)
    lease_end = datetime.fromisoformat(state.lease["until"])
    assert not eis.build_is_stalled(state, now=lease_end - timedelta(seconds=1))
    assert eis.build_is_stalled(state, now=lease_end)


# ── dropping the generation that is no longer used ───────────────────────────


def _switched(world: SimpleNamespace, switched_at: Any = LONG_AGO) -> None:
    """``DEMO`` is in use, ``LEGACY`` is waiting to be dropped."""
    world.client.add(kc(LEGACY)).seed("k1", "chunk k1", [0.5, 0.25])
    world.client.add(kc(DEMO)).seed("k1", "chunk k1", [0.5, 0.25])
    _save(world, eis.EmbeddingIndexState(active=DEMO.as_dict(), fence=5,
                                         retiring=[{**LEGACY.as_dict(), "switched_at": switched_at}]))


RETRY = [("retire_embedding_generations", {}, cc.RETIRE_GRACE_SECONDS)]


@pytest.mark.parametrize(("switched_at", "dropped"), [
    ("2026-01-01T00:00:00", True),   # no time zone: UTC
    ("2999-01-01T00:00:00", False),
    ("yesterday", True),
    (None, True),
])
def test_an_unreadable_date_does_not_keep_an_old_generation_for_ever(world, switched_at, dropped):
    _switched(world, switched_at)
    tasks.retire_embedding_generations.run()
    assert (kc(LEGACY) not in world.client.collections) is dropped
    assert (_state(world).retiring == []) is dropped
    assert world.queued == ([] if dropped else RETRY)


def test_a_state_that_cannot_be_read_drops_nothing_and_is_tried_again(world):
    _switched(world)

    async def lose_the_table() -> None:
        async with world.db.engine.begin() as connection:
            await connection.run_sync(AppSetting.__table__.drop)

    world.db.run(lose_the_table())
    assert tasks.retire_embedding_generations.run() == {"status": "unreadable", "retry": True}
    assert world.client.deleted == [] and world.queued == RETRY


def test_a_generation_put_back_in_the_queue_meanwhile_gets_its_full_grace_period(world, monkeypatch):
    """It was used again and replaced again since this run read the list: readers may still hold its name."""
    catch_up, again = cc.catch_up_family, datetime.now(timezone.utc).isoformat()

    async def replaced_again(client: Any, base: str, **kwargs: Any) -> int:
        async with world.db.session() as session:
            await _write(session, lambda state: replace(
                state, retiring=[{**LEGACY.as_dict(), "switched_at": again}]))
        return await catch_up(client, base, **kwargs)

    monkeypatch.setattr(cc, "catch_up_family", replaced_again)
    _switched(world)
    assert tasks.retire_embedding_generations.run() == {"status": "retired", "dropped": 0, "retry": True}
    assert world.client.deleted == [] and world.queued == RETRY
    assert [item["switched_at"] for item in _state(world).retiring] == [again]


def test_a_drop_that_fails_is_finished_by_the_next_run(world, monkeypatch):
    def job(generation: cc.Generation) -> SemanticReindexJob:
        return SemanticReindexJob(scope_key=semantic_search.generation_scope_key(generation), status="succeeded",
                                  high_water_created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                  high_water_id=uuid.uuid4())

    _switched(world)
    world.db.add(job(LEGACY), job(DEMO))
    delete = world.client.delete_collection

    def refuse(name: str) -> None:
        raise ConnectionError("chroma went away")

    monkeypatch.setattr(world.client, "delete_collection", refuse)
    assert tasks.retire_embedding_generations.run() == {"status": "retired", "dropped": 0, "retry": True}
    assert [cc.Generation.from_dict(item) for item in _state(world).retiring] == [LEGACY]
    assert len(world.db.all(SemanticReindexJob)) == 2 and world.queued == RETRY

    monkeypatch.setattr(world.client, "delete_collection", delete)
    assert tasks.retire_embedding_generations.run() == {"status": "retired", "dropped": 1, "retry": False}
    assert _state(world).retiring == [] and set(world.client.collections) == {kc(DEMO)}
    left = [row.scope_key for row in world.db.all(SemanticReindexJob)]
    assert left == [semantic_search.generation_scope_key(DEMO)], "a later build of the dropped one starts over"
