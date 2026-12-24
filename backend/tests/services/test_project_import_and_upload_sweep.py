# ruff: noqa: F811 - pytest fixtures imported from the import tests are requested by name
"""A project import that does not go to plan, and the uploads it leaves behind.

An archive is refused before anything is written, a job that is gone is never reported as done, and the hourly
janitor removes only what no import can still need. The archives are real ZIP files that ``run_import`` proves;
the import's session, MongoDB and storage record what reaches them. The janitor works on real job rows.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import Project, ProjectDataJob
from app.services import project_export_vocab as vocab
from app.services.project_export_service import sweep
from app.services.project_import_service import ProjectImportFailed, run_import
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions
from tests.test_project_import_history import FakeStorage as ObjectStorage
from tests.test_project_import_history import World, _index_line, _run_refused, build_history_archive
from tests.test_project_import_service import (  # noqa: F401 - the fixtures are used by name
    _actor,
    _answers,
    _imported_history,
    _ImportSession,
    _suite,
    build_archive,
    history_world,
    import_world,
)

NOW = datetime(2026, 8, 2, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
UPLOAD = "project-imports/x.zip"


def _catalog() -> bytes:
    return build_archive({"test_suites": [_suite()]})


async def _run(session, *, storage=None, key=UPLOAD, **options):
    """``run_import`` for one job; returns the report and the (done, total) the job's card showed."""
    tables = []

    async def on_table(done, total):
        tables.append((done, total))

    job = SimpleNamespace(id=uuid.uuid4(), project_name=None, storage_key=key, options=None)
    report = await run_import(session, job=job, storage=storage, actor=_actor(), now=NOW, on_table=on_table, **options)
    return report, tables


# ── the uploaded file ────────────────────────────────────────────────────────


async def test_a_job_that_never_got_its_upload_is_interrupted_and_nothing_is_read():
    session, storage = _ImportSession(_answers()), ObjectStorage()

    with pytest.raises(ProjectImportFailed) as failure:
        await _run(session, storage=storage, key=None)

    assert failure.value.code == "interrupted"
    assert (storage.reads, session.statements) == ([], [])


async def test_an_assembled_upload_of_exactly_the_limit_is_imported_and_stays_open_for_the_worker(import_world, monkeypatch):
    archive = _catalog()
    monkeypatch.setattr(vocab, "IMPORT_ARCHIVE_MAX_BYTES", len(archive))
    session, spool = _ImportSession(_answers()), io.BytesIO(archive)

    report, _ = await _run(session, spool=spool)

    assert report.inserted["test_suites"] == 1
    assert (session.job_row.status, session.job_row.bytes) == ("succeeded", len(archive))
    # The worker assembled the parts into this file and closes it itself.
    assert not spool.closed


async def test_an_assembled_upload_one_byte_over_the_limit_is_refused_unread(import_world, monkeypatch):
    archive = _catalog()
    monkeypatch.setattr(vocab, "IMPORT_ARCHIVE_MAX_BYTES", len(archive) - 1)
    session, spool = _ImportSession(_answers()), io.BytesIO(archive)

    with pytest.raises(ProjectImportFailed) as failure:
        await _run(session, spool=spool)

    assert failure.value.code == "upload_too_large_history"
    assert session.statements == []
    assert not spool.closed


# ── what the job shows while it runs, and at its end ─────────────────────────


async def test_the_job_learns_the_projects_name_before_the_first_row_is_written(import_world):
    session, told = _ImportSession(_answers()), []

    async def on_manifest(name, total):
        told.append((name, total, list(session.writes)))

    _, tables = await _run(session, storage=ObjectStorage({UPLOAD: _catalog()}), on_manifest=on_manifest)

    total = tables[-1][1]
    assert told == [("Payment Service", total, [])]
    assert tables == [(done, total) for done in range(1, total + 1)]


async def test_a_history_import_counts_its_catalog_and_its_runs_each_to_their_own_end(history_world):
    session, progress = _ImportSession(_answers()), {}
    session.job_row = SimpleNamespace(options={})

    async def on_progress(phase, done, total):
        progress.setdefault(phase, []).append((done, total))

    async def on_ledger(_ledger):
        return None

    _, tables = await _run(
        session, storage=ObjectStorage({UPLOAD: build_history_archive(World())}),
        mongo=history_world.mongo, on_ledger=on_ledger, on_progress=on_progress,
    )

    assert list(progress) == ["catalog", "runs", "documents", "objects"]
    catalog, runs = progress["catalog"][-1][1], progress["runs"][-1][1]
    # Table 1 is the project row itself: it is written before the loop that reports.
    assert progress["catalog"] == [(done, catalog) for done in range(2, catalog + 1)]
    assert progress["runs"] == [(done, runs) for done in range(1, runs + 1)]
    assert catalog + runs == tables[-1][1]


async def test_an_import_without_history_shows_no_phases(import_world):
    progress = []

    async def on_progress(*step):
        progress.append(step)

    await _run(_ImportSession(_answers()), storage=ObjectStorage({UPLOAD: _catalog()}), on_progress=on_progress)

    assert progress == []


async def test_an_import_whose_job_is_gone_fails_so_that_its_project_is_rolled_back(import_world):
    session = _ImportSession(_answers())
    session.job_row = None

    with pytest.raises(ProjectImportFailed) as failure:
        await _run(session, storage=ObjectStorage({UPLOAD: _catalog()}))

    assert failure.value.code == "interrupted"
    assert "INSERT" in session.writes


# ── the list of stored files in a history archive ────────────────────────────


@pytest.mark.parametrize(
    "damage",
    [
        {"bytes": -1}, {"bytes": True}, {"bytes": "45"}, {"bytes": vocab.OBJECT_MAX_BYTES + 1},
        {"sha256": "A" * 64}, {"sha256": "a" * 63}, {"sha256": None},
        {"content_type": 5}, {"content_type": "json"}, {"content_type": "text/html\r\nX-Served-By: other"},
        {"member": None}, {"run_id": 7}, {"root": None}, {"suffix": ["allure", "r1-result.json"]},
        # A line several times longer than any the exporter writes: it is never read whole.
        {"suffix": "a/" * 9000 + "r1-result.json"},
    ],
    ids=lambda damage: "-".join(f"{key}={str(value)[:20]!r}" for key, value in damage.items()),
)
async def test_an_index_line_with_a_damaged_field_is_refused_before_any_store_is_written(damage):
    world = World()

    refused, session, mongo, storage, calls = await _run_refused(
        build_history_archive(world, index=[_index_line(world, **damage)])
    )

    assert refused.code == "tampered"
    assert "an object index line is not valid" in refused.message
    assert (session.writes, mongo.writes, storage.puts, calls) == ([], [], [], [])


@pytest.mark.parametrize(
    "line",
    [b"\xff\xfe\x00\n", b'{"member": \n', b"7\n",
     b'["member", "run_id", "root", "suffix", "bytes", "sha256", "content_type"]\n'],
    ids=["not text", "cut off", "a number", "the field names only"],
)
async def test_an_index_that_is_not_json_objects_is_refused_before_any_store_is_written(line):
    refused, session, mongo, storage, calls = await _run_refused(
        build_history_archive(World(), extra_members={"objects/index/part-0001.jsonl": line})
    )

    assert refused.code == "tampered"
    assert "an object index line is not valid" in refused.message
    assert (session.writes, mongo.writes, storage.puts, calls) == ([], [], [], [])


@pytest.mark.parametrize(
    ("listed", "stored"), [(None, "application/octet-stream"), ("image/svg+xml", "image/svg+xml")]
)
async def test_a_stored_file_keeps_its_type_or_becomes_plain_bytes(history_world, monkeypatch, listed, stored):
    types = []

    class TypedStorage(ObjectStorage):
        async def put_object_stream(self, key, fileobj, *, size, content_type="", bucket=None):
            types.append(content_type)
            await super().put_object_stream(key, fileobj, size=size, content_type=content_type, bucket=bucket)

    history_world.storage_cls = TypedStorage
    world = World()
    # The largest file an import accepts is exactly this one.
    monkeypatch.setattr(vocab, "OBJECT_MAX_BYTES", len(world.object))

    report, _, storage = await _imported_history(
        history_world, build_history_archive(world, index=[_index_line(world, content_type=listed)])
    )

    assert report.history.objects == 1
    assert types == [stored]
    assert list(storage.objects.values()) == [world.object]


# ── the hourly sweep of uploads in parts ─────────────────────────────────────


def _part(owner, number=1) -> str:
    return f"project-imports/parts/{owner}/part-{number:04d}"


class PartStore:
    """Object storage by key -> last change. It can refuse one owner's parts, or fail to list the parts at all."""

    def __init__(self):
        self.objects, self.refuses, self.listing_down = {}, set(), False

    async def list_objects(self, prefix, bucket=None):
        if self.listing_down and prefix == vocab.STORAGE_PREFIX_IMPORT_PARTS:
            raise ConnectionError("the listing timed out")
        return [{"Key": key, "LastModified": at} for key, at in self.objects.items() if key.startswith(prefix)]

    async def delete_prefix(self, prefix, bucket=None):
        if any(str(owner) in prefix for owner in self.refuses):
            raise ConnectionError("the delete timed out")
        gone = [key for key in self.objects if key.startswith(prefix)]
        for key in gone:
            del self.objects[key]
        return len(gone)

    async def delete_object(self, key, bucket=None):
        self.objects.pop(key, None)


@pytest.fixture
async def janitor(monkeypatch):
    aware_datetimes(monkeypatch)
    async with sqlite_sessions(ProjectDataJob, Project) as sessions:
        async with sessions() as db:
            project = Project(name="Payments", slug="payments")
            db.add(project)
            await db.commit()
        yield SimpleNamespace(sessions=sessions, store=PartStore(), project_id=project.id)


async def _job(janitor, status, *, age=3 * HOUR, parts_age=2 * HOUR, **values):
    """An import that was uploaded in parts, its first part still in storage."""
    async with janitor.sessions() as db:
        job = ProjectDataJob(kind="import", status=status, requested_at=NOW - age, client_token=uuid.uuid4(), **values)
        db.add(job)
        await db.commit()
    janitor.store.objects[_part(job.id)] = NOW - parts_age
    return job.id


async def _sweep(janitor, *keys, **options):
    async with janitor.sessions() as db:
        out = await sweep(db, janitor.store, now=NOW, mongo=object(), **options)
        await db.commit()
    return tuple(out[key] for key in keys)


async def _state(janitor, job_id):
    async with janitor.sessions() as db:
        row = (await db.execute(
            select(ProjectDataJob.status, ProjectDataJob.error_code).where(ProjectDataJob.id == job_id)
        )).one()
    return tuple(row)


async def test_an_abandoned_upload_is_closed_only_when_its_parts_are_gone(janitor):
    day = vocab.UPLOAD_STALE_HOURS * HOUR
    abandoned = await _job(janitor, "uploading", age=day, upload={"parts": 2, "received": [1]})
    still_open = await _job(janitor, "uploading", age=day - timedelta(minutes=1))
    counts = ("uploads_interrupted", "interrupted_import", "remove_failed")

    janitor.store.refuses = {abandoned}
    assert await _sweep(janitor, *counts) == (0, 0, 1)
    # Closed now, nothing would ever come back for the parts it still has.
    assert await _state(janitor, abandoned) == ("uploading", None)

    janitor.store.refuses = set()
    assert await _sweep(janitor, *counts) == (1, 1, 0)
    assert await _state(janitor, abandoned) == ("failed", "interrupted")
    assert await _state(janitor, still_open) == ("uploading", None)
    assert list(janitor.store.objects) == [_part(still_open)]


async def test_a_storage_that_cannot_list_the_parts_does_not_stop_the_rest_of_the_sweep(janitor):
    abandoned = await _job(janitor, "uploading", age=30 * HOUR)
    finished = await _job(janitor, "failed", cleanup={"project_id": str(janitor.project_id)})
    counts = ("uploads_interrupted", "parts_removed", "ledgers_cleared")

    janitor.store.listing_down = True
    assert await _sweep(janitor, *counts) == (1, 0, 1)
    assert await _state(janitor, abandoned) == ("failed", "interrupted")
    assert list(janitor.store.objects) == [_part(finished)]

    janitor.store.listing_down = False
    assert await _sweep(janitor, *counts) == (0, 1, 0)
    assert janitor.store.objects == {}


async def test_only_old_parts_that_no_import_can_still_need_are_removed(janitor):
    ttl = vocab.IMPORT_UPLOAD_TTL_HOURS * HOUR
    keep = "project-imports/parts/.keep"
    janitor.store.objects[keep] = NOW - 90 * HOUR
    done = await _job(janitor, "succeeded", parts_age=ttl)
    just_done = await _job(janitor, "succeeded", parts_age=ttl - timedelta(seconds=1))
    waiting = [await _job(janitor, status, parts_age=9 * HOUR) for status in ("uploading", "queued", "running")]
    vanished, undated = uuid.uuid4(), uuid.uuid4()
    janitor.store.objects |= {_part(done, 2): NOW, _part(vanished): NOW - ttl, _part(undated): None}

    assert await _sweep(janitor, "parts_removed", "remove_failed", "strays_removed") == (2, 0, 0)

    assert set(janitor.store.objects) == {_part(just_done), *map(_part, waiting), _part(undated), keep}


async def test_parts_that_cannot_be_removed_are_counted_and_hold_nobody_else_up(janitor):
    stuck, other = uuid.UUID(int=1), uuid.UUID(int=2)
    janitor.store.objects = {_part(stuck): NOW - 2 * HOUR, _part(other): NOW - 2 * HOUR}
    janitor.store.refuses = {stuck}

    assert await _sweep(janitor, "parts_removed", "remove_failed") == (1, 1)
    assert list(janitor.store.objects) == [_part(stuck)]

    janitor.store.refuses = set()
    assert await _sweep(janitor, "parts_removed", "remove_failed") == (1, 0)


async def test_a_long_backlog_is_worked_off_in_portions(janitor):
    older, newer = [await _job(janitor, "uploading", age=age) for age in (50 * HOUR, 40 * HOUR)]

    assert await _sweep(janitor, "uploads_interrupted", limit=1) == (1,)
    assert (await _state(janitor, older), await _state(janitor, newer)) == (("failed", "interrupted"), ("uploading", None))

    assert await _sweep(janitor, "uploads_interrupted", limit=1) == (1,)
    assert await _state(janitor, newer) == ("failed", "interrupted")
