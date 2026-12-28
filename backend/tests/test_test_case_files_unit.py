"""TM-6 L4 through the real routes, in memory: files on test cases, and the nightly task that clears unused ones.

What only PostgreSQL has (a file held while a test case is saved with it) is tested in
``tests/integration/test_test_case_files_postgres.py``.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.core.config import settings
from app.core.deps import get_current_active_user, get_db
from app.db.storage import LocalStorageProvider
from app.models.postgres import SettingsAuditLog
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseFile as FileRow
from app.routers import test_management
from app.services import test_case_file_service as service
from app.services import test_case_file_vocab as vocab
from app.services import test_evidence_service as evidence
from app.worker import test_evidence_runner as runner
from tests.requirement_unit_world import requirement_world

PREFIX = "/api/v1/test-management"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 24


@pytest.fixture
async def world(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "LOCAL_STORAGE_PATH", str(tmp_path / "store"))
    store = LocalStorageProvider()
    monkeypatch.setattr(evidence, "get_storage_provider", lambda: store)
    monkeypatch.setattr(runner, "get_storage_provider", lambda: store)
    async with requirement_world(monkeypatch) as made:
        made.on |= {vocab.FLAG}
        made.store = store
        yield made


@pytest.fixture(scope="module", autouse=True)
def api():
    """One application for the module: putting the routes together takes longer than a request."""
    app = FastAPI()
    app.include_router(test_management.router)
    call.app = app
    yield
    del call.app


async def call(world, method, path, *, by=None, expect=200, raw=False, **kwargs):
    async def _db():
        async with world.maker() as db:
            yield db

    call.app.dependency_overrides[get_db] = _db
    call.app.dependency_overrides[get_current_active_user] = lambda: by or world.lena
    async with AsyncClient(transport=ASGITransport(app=call.app), base_url="http://t") as client:
        answer = await client.request(method, f"{PREFIX}{path}", **kwargs)
    assert answer.status_code == expect, answer.text
    return answer if raw else answer.json()


async def sent(world, name="basket.png", content=PNG, *, by=None, expect=201, project=None):
    return await call(world, "POST", "/case-files", by=by, expect=expect, files={"file": (name, content)},
                      data={"project_id": str((project or world.project).id)})


async def new_case(world, *files, expect=201, title="Pay by card"):
    return await call(world, "POST", "/cases", expect=expect, json={
        "project_id": str(world.project.id), "title": title, "file_ids": [file["id"] for file in files]})


async def save(world, case, *files, expect=200):
    return await call(world, "PATCH", f"/cases/{case['id']}", expect=expect, json={
        "expected_version": case["version"], "file_ids": [file["id"] for file in files]})


def names(case):
    return [file["file_name"] for file in case["files"] or []]


async def aged(world, *, days=2):
    """Every file was sent that long ago."""
    async with world.maker() as db:
        await db.execute(update(FileRow).values(uploaded_at=datetime.now(timezone.utc) - timedelta(days=days)))
        await db.commit()


async def rows(world):
    async with world.maker() as db:
        return {str(row.id): row for row in (await db.execute(select(FileRow))).scalars().all()}


async def test_a_file_is_sent_then_saved_with_the_test_case(world):
    rules = await call(world, "GET", "/case-files/rules", by=world.vera, params={"project_id": str(world.project.id)})
    assert (rules["per_case"], rules["max_bytes"], "png" in rules["extensions"]) == (10, settings.EVIDENCE_MAX_FILE_BYTES, True)

    basket, cards = await sent(world), await sent(world, "cards.csv", b"number\n4111\n")
    assert {key: basket[key] for key in ("file_name", "media_type", "size_bytes", "scan_status", "uploaded_by_name")} == {
        "file_name": "basket.png", "media_type": "image/png", "size_bytes": len(PNG), "scan_status": "not_scanned",
        "uploaded_by_name": "Lena Lead"}
    row = (await rows(world))[basket["id"]]
    assert row.storage_key == f"test-case-files/{world.project.id}/{row.id}"
    assert await world.store.get_object_content(row.storage_key) == PNG

    case = await new_case(world, cards, basket)
    assert (names(case), case["file_ids"]) == (["cards.csv", "basket.png"], [cards["id"], basket["id"]])
    assert (await save(world, case, cards, basket))["version"] == 1        # the same files: nothing changed
    fewer = await save(world, case, basket)
    assert (names(fewer), fewer["version"]) == (["basket.png"], 2)
    none = await save(world, fewer)
    assert (none["files"], none["file_ids"], none["version"]) == (None, None, 3)
    history = await call(world, "GET", f"/cases/{case['id']}/history")
    assert [names(version) for version in history] == [[], ["basket.png"], ["cards.csv", "basket.png"]]
    async with world.maker() as db:
        audited = (await db.execute(select(AuditRow).where(AuditRow.action == "updated"))).scalars().all()
    said = sorted((row.new_values["files"] for row in audited if "files" in row.new_values), key=len)
    assert said == [[], ["basket.png"]]
    [change] = (await call(world, "GET", f"/cases/{case['id']}/diff", params={"from": 1, "to": 2}))["changes"]
    assert (change["field"], change["files"]) == ("file_ids", [{"file_name": "cards.csv", "kind": "removed"}])

    back = await call(world, "POST", f"/cases/{case['id']}/restore", json={"version": 1, "expected_version": 3})
    assert names(back) == ["cards.csv", "basket.png"]
    assert (await call(world, "POST", f"/cases/{case['id']}/clone", expect=201, json={}))["file_ids"] == case["file_ids"]


async def test_a_download_is_a_file_and_is_recorded(world):
    basket = await sent(world, "Käse basket.png")
    answer = await call(world, "GET", f"/case-files/{basket['id']}", by=world.vera, raw=True)
    assert (answer.content, answer.headers["content-type"]) == (PNG, "image/png")
    assert answer.headers["content-disposition"].startswith("attachment; ")
    assert (answer.headers["x-content-type-options"], answer.headers["cache-control"]) == ("nosniff", "no-store")
    async with world.maker() as db:
        [entry] = (await db.execute(select(SettingsAuditLog))).scalars().all()
    assert (entry.action, entry.actor_id) == ("test_case_file_downloaded", world.vera.id)


async def test_what_is_refused(world, monkeypatch):
    assert "cannot be attached" in (await sent(world, "run.exe", b"MZ", expect=422))["detail"]
    await sent(world, by=world.vera, expect=403)
    await sent(world, by=world.otto, expect=403)
    basket = await sent(world)
    await call(world, "GET", f"/case-files/{basket['id']}", by=world.otto, expect=403)
    assert (await call(world, "GET", f"/case-files/{uuid.uuid4()}", expect=404))["detail"] == vocab.NOT_FOUND
    assert (await call(world, "GET", "/case-files/rules", expect=422))["detail"] == vocab.NEEDS_PROJECT

    foreign = await sent(world, by=world.otto, project=world.other)
    for file in (foreign, {"id": str(uuid.uuid4())}):
        assert (await new_case(world, file, expect=422))["detail"] == vocab.UNKNOWN
    monkeypatch.setattr(vocab, "FILES_MAX", 1)
    other = await sent(world)
    assert (await new_case(world, basket, other, expect=422))["detail"] == "A test case has at most 1 files."

    monkeypatch.setattr(vocab, "FILES_MAX", 2)
    case = await new_case(world, basket, other)
    world.on.clear()
    assert (await sent(world, expect=404))["detail"] == vocab.OFF
    assert (await call(world, "GET", f"/case-files/{basket['id']}", expect=404))["detail"] == vocab.OFF
    fewer = await save(world, case, other)                                # off: one can still be taken off
    assert fewer["file_ids"] == [other["id"]]
    assert (await save(world, fewer, other, basket, expect=404))["detail"] == vocab.OFF
    back = await call(world, "POST", f"/cases/{case['id']}/restore", json={"version": 1, "expected_version": 2})
    assert back["file_ids"] == case["file_ids"]                           # and an earlier version brings it back


async def test_a_file_whose_row_is_not_saved_leaves_the_store(world, monkeypatch):
    async def _fails(*_args, **_kwargs):
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(service, "keep", _fails)
    with pytest.raises(RuntimeError):
        await sent(world)
    assert await world.store.list_objects(vocab.PREFIX) == []


async def test_the_nightly_task_keeps_what_a_case_or_a_version_has(world, monkeypatch):
    now, before, never = await sent(world, "now.png"), await sent(world, "before.png"), await sent(world, "never.png")
    case = await new_case(world, now, before)
    await save(world, case, now)
    assert await runner.forget_unused_case_files(world.maker) == 0        # sent today: a form may still be open
    await aged(world)
    assert await runner.forget_unused_case_files(world.maker) == 1
    assert set(await rows(world)) == {now["id"], before["id"]}

    monkeypatch.setattr(runner, "_stored_at", lambda _moment: 0.0)
    report = await runner.run_sweep(world.maker)
    assert (report["removed"], report["unused_case_files"], report["failed"]) == (1, 0, 0)
    left = {item["Key"].rsplit("/", 1)[1] for item in await world.store.list_objects(vocab.PREFIX)}
    assert left == {now["id"], before["id"]} and never["id"] not in left


async def test_a_file_saved_after_the_first_look_stays(world, monkeypatch):
    file = await sent(world)
    await aged(world)
    looks = iter([set(), {file["id"]}])

    async def _named(_db):
        return next(looks)

    monkeypatch.setattr(runner, "_named_by_cases", _named)
    assert await runner.forget_unused_case_files(world.maker) == 0
    assert set(await rows(world)) == {file["id"]}


def test_ids_are_read_once_each_and_in_order():
    first, second = uuid.uuid4(), uuid.uuid4()
    assert vocab.ids_of([first, str(second), str(first)]) == [str(first), str(second)]
    assert (vocab.ids_of(None), vocab.ids_of("abc")) == ([], [])
    assert vocab.ids_in([[first], None, [second]]) == {str(first), str(second)}
