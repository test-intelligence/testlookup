"""Committed PostgreSQL races and project lifecycle, with self-owned rows."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import ChangeRequest, ChangeRequestSettings, ChangeSnapshot, Project, RetentionHold
from app.services import change_snapshots as snapshots
from app.services import operational_retention, project_reset_service, subject_erasure_service
from app.services.change_source import Change, ChangedFile, FetchedChange

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def change(**overrides):
    data = dict(
        provider="github",
        repository="example/repo",
        number=9,
        head_sha="a" * 40,
        base_sha="b" * 40,
        base_branch="main",
        title="Fix password=veryprivateword",
        author_login="Octo",
        is_fork=False,
        state="open",
        url="https://github.com/example/repo/pull/9",
    )
    return Change(**(data | overrides))


@pytest.fixture
async def projects():
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    ids = (uuid4(), uuid4())
    try:
        async with sessions.begin() as db:
            for pid in ids:
                db.add(Project(id=pid, name=str(pid), slug=f"changes-{pid}"))
        yield sessions, *ids
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(Project).where(Project.id.in_(ids)))
        await engine.dispose()


async def test_parallel_webhook_and_poll_share_one_row_and_one_worker_claim(projects):
    sessions, pid, other = projects
    barrier = asyncio.Barrier(2)

    async def event(repo):
        async with sessions.begin() as db:
            await barrier.wait()
            row = await snapshots.observe(db, pid, change(repository=repo))
            return row.id, row.revision

    first, second = await asyncio.gather(event("Example/Repo"), event("example/repo"))
    assert first == second
    sid, revision = first
    async with sessions.begin() as db:
        assert await db.scalar(select(func.count()).select_from(ChangeRequest).filter_by(project_id=pid)) == 1
        assert (
            await db.scalar(
                select(func.count())
                .select_from(ChangeSnapshot)
                .join(ChangeRequest)
                .where(ChangeRequest.project_id == pid)
            )
            == 1
        )
        assert (await snapshots.observe(db, other, change())).id != sid
        with pytest.raises(snapshots.StaleSnapshot):
            await snapshots.advance(db, other, sid, revision, "fetching")

    async def claim():
        async with sessions.begin() as db:
            await barrier.wait()
            try:
                await snapshots.advance(db, pid, sid, revision, "fetching")
                return True
            except snapshots.StaleSnapshot:
                return False

    assert sorted(await asyncio.gather(claim(), claim())) == [False, True]


async def test_eligibility_rebase_force_push_and_stale_results(projects):
    sessions, pid, _ = projects
    async with sessions.begin() as db:
        row = await snapshots.observe(db, pid, change(state="draft"))
        sid = row.id
        assert (row.state, row.reason) == ("skipped", "draft")
        row = await snapshots.observe(db, pid, change())
        assert row.id == sid and (row.state, row.attempt) == ("received", 2)
        row = await snapshots.advance(db, pid, sid, row.revision, "fetching")
        old_revision = row.revision
        with pytest.raises(snapshots.StaleSnapshot):
            await snapshots.advance(
                db, pid, sid, old_revision, "ready", fetched=FetchedChange(change=change(is_fork=True))
            )
        rebased = change(base_sha="c" * 40)
        row = await snapshots.observe(db, pid, rebased)
        assert (row.id, row.state, row.attempt) == (sid, "received", 3)
        with pytest.raises(snapshots.StaleSnapshot):
            await snapshots.advance(
                db, pid, sid, old_revision, "ready", fetched=FetchedChange(change=change())
            )
        current = await snapshots.observe(db, pid, change(head_sha="d" * 40))
        assert current.id != sid and row.state == "superseded"
        row = await snapshots.observe(db, pid, change())
        assert row.id == sid and row.attempt == 4 and current.state == "superseded"
        closed = await snapshots.observe(db, pid, change(state="closed", closed_at=NOW))
        with pytest.raises(snapshots.StaleSnapshot):
            await snapshots.advance(db, pid, sid, closed.revision, "received", manual=True)
        assert (await snapshots.observe(db, pid, change())).state == "received"


async def test_persist_only_redacted_metadata_and_retry_explicitly(projects):
    sessions, pid, _ = projects
    async with sessions.begin() as db:
        row = await snapshots.observe(db, pid, change())
        sid = row.id
        await snapshots.advance(db, pid, sid, row.revision, "fetching")
        with pytest.raises(ValueError, match="reason"):
            await snapshots.advance(db, pid, sid, row.revision, "failed")
        await snapshots.advance(db, pid, sid, row.revision, "failed", reason="access denied")
        assert (await snapshots.observe(db, pid, change())).state == "failed"
        await snapshots.advance(db, pid, sid, row.revision, "received", manual=True)
        await snapshots.advance(db, pid, sid, row.revision, "fetching")
        fetched = FetchedChange(
            change=change(),
            description="private description",
            files=(
                ChangedFile(path="a.py", digest="e" * 64, content="private content", patch="private patch"),
                ChangedFile(path="b.bin", omitted="binary"),
            ),
        )
        await snapshots.advance(db, pid, sid, row.revision, "ready", fetched=fetched)
        await snapshots.advance(db, pid, sid, row.revision, "generating")
        await snapshots.advance(db, pid, sid, row.revision, "drafted")
    async with sessions.begin() as db:
        row = await snapshots.observe(db, pid, change())
        assert row.state == "drafted" and row.attempt == 2
        assert row.files == [{"path": "a.py", "digest": "e" * 64, "omitted": None}]
        assert row.omitted_files == [{"path": "b.bin", "digest": None, "omitted": "binary"}]
        assert "veryprivateword" not in (await db.get(ChangeRequest, row.change_request_id)).title
        await snapshots.advance(db, pid, sid, row.revision, "ready", manual=True)
        assert row.attempt == 3
        assert (await snapshots.observe(db, pid, change(base_branch="release"))).files == []


async def test_expiry_excludes_live_and_held_projects_and_respects_boundary(projects):
    sessions, pid, other = projects
    cutoff = NOW - timedelta(days=60)
    async with sessions() as db:  # roll back the global sweep
        db.add(RetentionHold(project_id=other, entity_type="project", reason="under review"))
        expired = await snapshots.observe(db, pid, change(state="merged", closed_at=cutoff))
        recent = await snapshots.observe(
            db, pid, change(number=10, state="closed", closed_at=cutoff + timedelta(seconds=1))
        )
        live = await snapshots.observe(db, pid, change(number=11))
        held = await snapshots.observe(db, other, change(state="closed", closed_at=cutoff))
        counts = await operational_retention.purge(db, now=NOW)
        assert counts["change_requests"] >= 1
        assert await db.scalar(select(ChangeRequest.id).filter_by(id=expired.change_request_id)) is None
        remaining = set(
            await db.scalars(
                select(ChangeSnapshot.id).where(
                    ChangeSnapshot.id.in_([expired.id, recent.id, live.id, held.id])
                )
            )
        )
        assert remaining == {recent.id, live.id, held.id}


async def test_author_erasure_survives_refresh_and_project_pseudonymisation(projects):
    sessions, pid, other = projects
    async with sessions() as db:
        project = await db.get(Project, other)
        project.pseudonymise_commit_authors = True
        await db.flush()
        row = await snapshots.observe(db, pid, change())
        anon = await snapshots.observe(db, other, change())
        assert (await db.get(ChangeRequest, anon.change_request_id)).author_login != "Octo"
        person = subject_erasure_service.Identity(uuid4(), "octo", "someone@example.org", None)
        counts = await subject_erasure_service._rewrite_values(db, person, "erased")
        assert counts["change_requests.author_login"] >= 1
        await snapshots.observe(db, pid, change())
        request = await db.get(ChangeRequest, row.change_request_id)
        assert request.author_login is None and request.login_erased


async def test_full_reset_and_project_deletion_remove_their_own_rows(projects):
    sessions, pid, other = projects
    async with sessions.begin() as db:
        config = ChangeRequestSettings(project_id=pid)
        db.add_all([config, ChangeRequestSettings(project_id=other)])
        first = await snapshots.observe(db, pid, change())
        second = await snapshots.observe(db, other, change())
        assert not config.enabled and not config.comment_enabled and config.max_cases == 8
        assert config.excluded_paths == [] and "dependabot[bot]" in config.excluded_bots
    async with sessions() as db:
        await project_reset_service.reset_project(db, project_id=pid, mode="full", confirmation_name=str(pid))
    async with sessions.begin() as db:
        assert await db.get(ChangeRequestSettings, pid) is None
        assert await db.get(ChangeSnapshot, first.id) is None
        assert await db.get(ChangeSnapshot, second.id) is not None
        await db.execute(delete(Project).where(Project.id == other))
        assert await db.get(ChangeRequestSettings, other) is None
        assert await db.scalar(select(ChangeSnapshot.id).filter_by(id=second.id)) is None


async def test_invalid_case_limit_rejected_by_database(projects):
    sessions, pid, _ = projects
    with pytest.raises(IntegrityError):
        async with sessions.begin() as db:
            db.add(ChangeRequestSettings(project_id=pid, max_cases=9))
