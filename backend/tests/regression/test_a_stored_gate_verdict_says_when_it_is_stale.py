"""A stored release verdict says whether the release's runs have changed since.

A stored verdict is read back, not recomputed. A GO decided on Monday still
read GO after Tuesday's failing run was linked to the release, and nothing
said the verdict no longer covered the release.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from app.models.postgres import Project, Release, TestRun
from app.services import release_gate_service as gate
from app.services import release_rollup_service as rollup


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture
async def world():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        for table in (Project.__table__, Release.__table__, TestRun.__table__):
            await conn.execute(CreateTable(table))
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        project, other = (Project(id=uuid.uuid4(), name=n, slug=n) for n in ("alpha", "beta"))
        db.add_all([project, other])
        await db.flush()
        release = Release(id=uuid.uuid4(), project_id=project.id, name="1.0")
        db.add(release)
        await db.flush()

        async def run(*, in_release: bool = True, owner=project) -> uuid.UUID:
            row = TestRun(id=uuid.uuid4(), project_id=owner.id, build_number="1",
                          primary_release_id=release.id if in_release else None)
            db.add(row)
            await db.commit()
            return row.id

        yield SimpleNamespace(db=db, release=release, other=other, run=run)
    await engine.dispose()


async def test_a_verdict_on_the_runs_the_release_still_has_is_not_stale(world):
    decided = [await world.run(), await world.run()]
    assert await gate.gate_staleness(world.db, world.release.id, [str(r) for r in decided]) == {
        "stale": False, "runs_added_since": 0, "runs_removed_since": 0,
    }


async def test_a_run_linked_since_makes_it_stale(world):
    decided = [await world.run()]
    await world.run()
    await world.run()
    assert await gate.gate_staleness(world.db, str(world.release.id), [str(decided[0])]) == {
        "stale": True, "runs_added_since": 2, "runs_removed_since": 0,
    }


async def test_a_counted_run_that_is_gone_makes_it_stale(world):
    kept = await world.run()
    deleted = uuid.uuid4()
    assert await gate.gate_staleness(world.db, world.release.id, [str(kept), str(deleted)]) == {
        "stale": True, "runs_added_since": 0, "runs_removed_since": 1,
    }


async def test_runs_outside_the_release_or_its_project_are_not_counted(world):
    decided = [await world.run()]
    await world.run(in_release=False)
    await world.run(owner=world.other)   # a link into another project is never part of the verdict
    assert (await gate.gate_staleness(world.db, world.release.id, [str(decided[0])]))["stale"] is False


@pytest.mark.parametrize("recorded", [None, [], "not-a-list"])
async def test_a_verdict_that_recorded_no_runs_cannot_say(world, recorded):
    await world.run()
    assert await gate.gate_staleness(world.db, world.release.id, recorded) == {
        "stale": None, "runs_added_since": None, "runs_removed_since": None,
    }


async def test_a_verdict_decided_on_a_truncated_set_cannot_say(world, monkeypatch):
    monkeypatch.setattr(rollup, "MAX_RUNS", 2)
    decided = [str(await world.run()), str(await world.run())]
    assert (await gate.gate_staleness(world.db, world.release.id, decided))["stale"] is None


async def test_the_stored_gate_carries_the_three_fields(world, monkeypatch):
    counted = await world.run()
    await world.run()
    decision = SimpleNamespace(
        id=uuid.uuid4(), policy_id=None, verdict="GO", blocking_reasons=[], status_rollup={"passed": 5},
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc), denominator=5, evidence_count=5,
        attribution_mix={}, run_ids=[str(counted)], ingestion_complete=True, incomplete_runs={},
    )

    async def current_decision(_db, _release_id):
        return decision

    monkeypatch.setattr(gate.decisions, "current_decision", current_decision)

    out = await gate.current_gate(world.db, world.release.id)

    assert (out["verdict"], out["from_snapshot"]) == ("GO", True)
    assert (out["stale"], out["runs_added_since"], out["runs_removed_since"]) == (True, 1, 0)
