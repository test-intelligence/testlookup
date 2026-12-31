"""What the tests of background imports and of undoing one share (TM-1 I3, I7).

Not a test module: ``test_test_case_import_jobs_postgres.py`` and
``test_test_case_import_undo_postgres.py`` import from it. The project, its
people and the calls are ``plan_run_world``'s. The object store is in memory,
and the Celery task is a stand-in that refuses what the real one could not be
called with; the runner, the routes and the database are the real ones.
"""
from __future__ import annotations

import csv
import inspect
import io
import json
import uuid
from contextlib import asynccontextmanager
from typing import Any, Iterable, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import ManagedTestCase, TestCaseImport as ImportRecord, TestCaseImportRow as ImportRow, User, UserRole
from app.worker import test_case_import_runner as runner
from tests.integration.plan_run_world import call, dsn, plan_run_world, user

HEADER = ("Title", "Steps", "Priority")


class Task:
    """The Celery task in place of the broker. Celery checks a task's arguments inside ``apply_async``, so a
    mocked send that did not would hide a mismatch."""

    def __init__(self) -> None:
        self.sent: list[uuid.UUID] = []
        self.countdowns: list[int] = []
        self.down = False

    def apply_async(self, args: Any = (), kwargs: Any = None, countdown: int = 0) -> None:
        from app.worker.tasks import import_test_cases_job

        if self.down:
            raise ConnectionError("the broker is down")
        bound = inspect.signature(import_test_cases_job.run).bind(*args, **(kwargs or {}))
        self.sent.append(uuid.UUID(bound.arguments["job_id"]))
        self.countdowns.append(countdown)


class Store:
    """The object store, in memory."""

    def __init__(self) -> None:
        self.objects: dict[tuple, bytes] = {}
        self.types: dict[tuple, str] = {}                  # what each object was stored as
        self.down = False

    async def put_object_stream(self, key, stream, *, size, content_type="application/octet-stream", bucket=None):
        if self.down:
            raise ConnectionError("the object store is unreachable")
        content = stream.read()
        assert len(content) == size
        self.objects[(bucket, key)] = content
        self.types[(bucket, key)] = content_type

    async def get_object_content(self, key, bucket=None):
        return self.objects[(bucket, key)]

    async def delete_object(self, key, bucket=None):
        if self.down:
            raise ConnectionError("the object store is unreachable")
        self.objects.pop((bucket, key), None)
        self.types.pop((bucket, key), None)


@asynccontextmanager
async def import_world(monkeypatch):
    """``plan_run_world`` with an administrator, the store, the task, and a factory on a worker's pool of 1 + 1."""
    from app.db import storage as app_storage

    async with plan_run_world(monkeypatch) as world:
        world.store, world.task = Store(), Task()
        monkeypatch.setattr(app_storage, "get_storage_provider", lambda: world.store)
        monkeypatch.setattr(runner, "_task", lambda: world.task)
        world.admin = user(uuid.uuid4().hex[:12], "admin", UserRole.ADMIN)
        pool = create_async_engine(dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
        world.worker = async_sessionmaker(pool, expire_on_commit=False, autoflush=False)
        async with world.factory() as db:
            db.add(world.admin)
            await db.commit()
        try:
            yield world
        finally:
            await pool.dispose()
            async with world.factory() as db:
                await db.execute(delete(ImportRecord).where(ImportRecord.project_id == world.project.id))
                await db.execute(delete(ManagedTestCase).where(ManagedTestCase.project_id == world.project.id))
                await db.execute(delete(User).where(User.id == world.admin.id))
                await db.commit()


def csv_file(rows: Iterable[Iterable[Any]], header: Iterable[str] = HEADER) -> bytes:
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue().encode("utf-8")


def cases(count: int, name: str = "Case", start: int = 1) -> list[tuple[str, str, str]]:
    return [(f"{name} {n:05d}", "Open the page", "high") for n in range(start, start + count)]


def form(mapping: Any) -> dict[str, str]:
    """The ``mapping`` of a request: a JSON object as text."""
    return {} if mapping is None else {"mapping": mapping if isinstance(mapping, str) else json.dumps(mapping)}


async def start(world, content: bytes, *, by=None, name: str = "cases.csv", expect: int = 202, project=None,
                mapping: Any = None, **params):
    return await call(
        world, "POST", "/case-imports", user=by, expect=expect, files={"file": (name, content)}, data=form(mapping),
        params={"project_id": str((project or world.project).id), **params},
    )


async def work(world, **options) -> list[str]:
    """Run the worker until nothing is left in the queue; how each turn ended."""
    outcomes = []
    while world.task.sent:
        job_id = world.task.sent.pop(0)
        outcomes.append(await runner.run_import_job(job_id, session_factory=world.worker, **options))
    return outcomes


async def read(world, import_id, *, by=None, expect: int = 200):
    return await call(world, "GET", f"/case-imports/{import_id}", user=by, expect=expect)


async def rows(world, import_id, *, by=None, **params) -> list[dict]:
    """Every row of the report, page by page."""
    found: list[dict] = []
    after: Optional[int] = 0
    while after is not None:
        page = await call(world, "GET", f"/case-imports/{import_id}/rows", user=by, params={"after": after, **params})
        found += page["rows"]
        after = page["next_after"]
    return found


async def imported(world, content: bytes, *, by=None, **params):
    """Check and apply a file in the background; the import as the API reads it."""
    check = await start(world, content, by=by, **params)
    assert await work(world) == ["checked"]
    await call(world, "POST", f"/case-imports/{check['id']}/apply", user=by, expect=202)
    assert await work(world) == ["succeeded"]
    return await read(world, check["id"], by=by)


async def direct(world, content: bytes, *, by=None, name: str = "cases.csv",
                 expected: Iterable[str] = ("created", "updated", "unchanged"), mapping: Any = None, **params):
    answer = await call(
        world, "POST", "/cases/import", user=by, files={"file": (name, content)}, data=form(mapping),
        params={"project_id": str(world.project.id), "dry_run": "false", **params},
    )
    assert {row["outcome"] for row in answer["rows"]} <= set(expected), answer["rows"]
    return answer


async def exported(world, *, by=None) -> list[dict[str, str]]:
    """The project's cases as the file a person edits and imports again."""
    answer = await call(world, "GET", "/cases/export/v2", user=by, params={"project_id": str(world.project.id), "format": "csv"})
    return list(csv.DictReader(io.StringIO(answer.text.lstrip("\ufeff"))))


def edited(found: list[dict[str, str]]) -> bytes:
    assert all(set(row) == set(found[0]) for row in found), "a column the file does not have"
    return csv_file([row.values() for row in found], header=list(found[0]))


async def stored(world, title: str) -> ManagedTestCase:
    async with world.factory() as db:
        return (await db.execute(
            select(ManagedTestCase).where(ManagedTestCase.project_id == world.project.id, ManagedTestCase.title == title)
        )).scalar_one()


async def count(world, *where) -> int:
    async with world.factory() as db:
        return int(await db.scalar(
            select(func.count()).select_from(ManagedTestCase).where(ManagedTestCase.project_id == world.project.id, *where)
        ) or 0)


async def job(world, import_id) -> ImportRecord:
    async with world.factory() as db:
        found = await db.get(ImportRecord, uuid.UUID(str(import_id)))
        assert found is not None
        return found


async def change_job(world, import_id, **values) -> None:
    async with world.factory() as db:
        found = await db.get(ImportRecord, uuid.UUID(str(import_id)))
        for name, value in values.items():
            setattr(found, name, value)
        await db.commit()


__all__ = [
    "ImportRow", "cases", "change_job", "count", "csv_file", "direct", "edited", "exported", "form", "import_world", "imported",
    "job", "json", "read", "rows", "start", "stored", "work",
]
