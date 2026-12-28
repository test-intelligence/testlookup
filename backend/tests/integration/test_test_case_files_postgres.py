"""TM-6 L4 against real PostgreSQL and a file store on disk: files on a test case.

* whoever edits a case sends a file and saves the case with it: a new version; every member opens it;
* an older version keeps the files it had, a clone and a test run have them too, and a restore brings them back;
* a download is written to the settings audit log, and answers an attachment;
* the nightly task removes the files that no case and no version names, a day after they came, and never one
  that is being saved on a case at that moment.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, text

from app.core.config import settings
from app.db.storage import LocalStorageProvider
from app.models.postgres import (
    ManagedTestCase,
    SettingsAuditLog,
    TestCaseAuditLog as AuditRow,
    TestCaseFile as FileRow,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.services import feature_flags, malware_scan, project_reset_stores, storage_accounting_service
from app.services import test_case_file_vocab as vocab
from app.services import test_evidence_service as evidence
from app.services import test_evidence_vocab as words
from app.services.test_management_service import update_managed_test_case
from app.worker import test_evidence_runner
from tests.integration.plan_run_world import add, call, plan_run_world, start
from tests.integration.plan_run_world import case as made_case
from tests.integration.plan_run_world import plan as made_plan

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
DATA = b"card;amount\n4242;10\n"


@pytest.fixture
async def world(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "LOCAL_STORAGE_PATH", str(tmp_path / "store"))
    store = LocalStorageProvider()
    monkeypatch.setattr(evidence, "get_storage_provider", lambda: store)
    monkeypatch.setattr(test_evidence_runner, "get_storage_provider", lambda: store)
    async with plan_run_world(monkeypatch) as made:
        flags = SimpleNamespace(on=True)
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return flags.on if key == vocab.FLAG else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.store, made.files = store, flags
        yield made


async def send(world, name="basket.png", content=PNG, *, by=None, expect=201, project=None):
    return await call(world, "POST", "/case-files", user=by or world.tess, expect=expect,
                      data={"project_id": str((project or world.project).id)}, files={"file": (name, content)})


async def new_case(world, title, *files, by=None, expect=201):
    return await call(world, "POST", "/cases", user=by or world.tess, expect=expect, json={
        "project_id": str(world.project.id), "title": title, "file_ids": [file["id"] for file in files],
    })


async def one(world, case_id):
    return await call(world, "GET", f"/cases/{case_id}", user=world.vera)


async def save(world, case_id, *, by=None, expect=200, **body):
    current = await one(world, case_id)
    return await call(world, "PATCH", f"/cases/{case_id}", user=by or world.tess, expect=expect,
                      json={"expected_version": current["version"], **body})


def names(shown):
    return [file["file_name"] for file in shown["files"] or []]


async def stored(world):
    return sorted(found["Key"] for found in await world.store.list_objects(vocab.PREFIX))


async def test_a_file_is_sent_and_then_saved_with_the_case(world):
    rules = await call(world, "GET", f"/case-files/rules?project_id={world.project.id}", user=world.vera)
    assert rules == {
        "extensions": sorted(words.TYPES), "max_bytes": settings.EVIDENCE_MAX_FILE_BYTES, "per_case": vocab.FILES_MAX,
    }
    picture, data = await send(world, "Körbe.png"), await send(world, "cards.csv", DATA)
    assert {key: value for key, value in picture.items() if key not in ("id", "uploaded_at")} == {
        "file_name": "Körbe.png", "media_type": "image/png", "size_bytes": len(PNG), "scan_status": "not_scanned",
        "uploaded_by_name": "TM5 Tester",
    }
    assert await stored(world) == sorted(f"test-case-files/{world.project.id}/{file['id']}" for file in (picture, data))

    case = await new_case(world, "Pay by card", picture, picture)
    assert (case["files"], case["file_ids"]) == ([picture], [picture["id"]])
    both = await save(world, case["id"], file_ids=[data["id"], picture["id"]], change_summary="The cards to use")
    assert (names(both), both["version"]) == (["cards.csv", "Körbe.png"], 2)
    # The same list again saves nothing.
    assert (await save(world, case["id"], file_ids=[data["id"], picture["id"]]))["version"] == 2
    none = await save(world, case["id"], file_ids=[])
    assert (none["files"], none["file_ids"], none["version"]) == (None, None, 3)
    plain = await new_case(world, "Guest checkout")
    assert plain["files"] is None

    history = await call(world, "GET", f"/cases/{case['id']}/history", user=world.vera)
    assert [names(version) for version in history] == [[], ["cards.csv", "Körbe.png"], ["Körbe.png"]]
    assert [version["changed_fields"] for version in history[:2]] == [["file_ids"], ["file_ids"]]
    changes = (await call(world, "GET", f"/cases/{case['id']}/diff?from=1&to=3", user=world.vera))["changes"]
    assert [(change["field"], change["label"], change["files"]) for change in changes] == [
        ("file_ids", "Files", [{"file_name": "Körbe.png", "kind": "removed"}]),
    ]
    async with world.factory() as session:
        rows = (await session.execute(select(AuditRow).where(
            AuditRow.entity_id == uuid.UUID(case["id"]), AuditRow.action == "updated",
        ).order_by(AuditRow.created_at))).scalars().all()
    assert [row.new_values["files"] for row in rows] == [["cards.csv", "Körbe.png"], []]
    assert "file_ids" not in rows[0].new_values

    back = await call(world, "POST", f"/cases/{case['id']}/restore", json={"version": 2, "expected_version": 3})
    assert names(back) == ["cards.csv", "Körbe.png"]
    clone = await call(world, "POST", f"/cases/{case['id']}/clone", expect=201, json={})
    assert names(clone) == ["cards.csv", "Körbe.png"]
    listed = await call(world, "GET", f"/cases?project_id={world.project.id}", user=world.vera)
    assert {item["title"]: names(item) for item in listed["items"]} == {
        "Pay by card": ["cards.csv", "Körbe.png"], "Copy of Pay by card": ["cards.csv", "Körbe.png"], "Guest checkout": [],
    }


async def test_every_member_opens_a_file_and_the_audit_log_says_so(world):
    made = await send(world, "Körbe.png")
    await new_case(world, "Pay by card", made)
    answer = await call(world, "GET", f"/case-files/{made['id']}", user=world.vera)
    assert answer.content == PNG and answer.headers["content-type"] == "image/png"
    assert answer.headers["content-disposition"].startswith('attachment; filename="K_rbe.png"')
    assert (answer.headers["cache-control"], answer.headers["x-content-type-options"]) == ("no-store", "nosniff")
    async with world.factory() as session:
        [row] = (await session.execute(
            select(SettingsAuditLog).where(SettingsAuditLog.actor_id == world.vera.id))).scalars().all()
    assert row.action == "test_case_file_downloaded" and str(world.project.id) in row.setting_key
    assert {"format=png", "rows=1", f"subject=file:{made['id']}", "via=session"} <= set(row.changed_fields)

    await call(world, "GET", f"/case-files/{made['id']}", user=world.outsider, expect=403)
    unknown = await call(world, "GET", f"/case-files/{uuid.uuid4()}", user=world.vera, expect=404)
    assert unknown["detail"] == vocab.NOT_FOUND
    await world.store.delete_object(f"test-case-files/{world.project.id}/{made['id']}")
    await call(world, "GET", f"/case-files/{made['id']}", user=world.vera, expect=502)
    async with world.factory() as session:
        assert len((await session.execute(
            select(SettingsAuditLog).where(SettingsAuditLog.actor_id == world.vera.id))).scalars().all()) == 1


async def test_who_sends_a_file_and_what_is_refused(world, monkeypatch):
    await send(world, by=world.vera, expect=403)
    await send(world, by=world.outsider, expect=403)
    await send(world, "page.html", b"<script>", expect=422)
    await send(world, "not-a-picture.png", b"MZ", expect=422)
    monkeypatch.setattr(settings, "EVIDENCE_MAX_FILE_BYTES", 16)
    await send(world, expect=413)
    monkeypatch.undo()


async def test_a_file_the_scanner_refuses_is_not_kept(world, monkeypatch):
    async def _found(_content):
        raise malware_scan.MalwareFound("Eicar-Test-Signature")

    monkeypatch.setattr(malware_scan, "scan", _found)
    await send(world, expect=422)
    assert await stored(world) == []
    async with world.factory() as session:
        assert (await session.execute(select(FileRow).where(FileRow.project_id == world.project.id))).all() == []


async def test_a_file_whose_row_is_not_saved_leaves_the_store(world, monkeypatch):
    from app.services import test_case_file_service as service

    async def _fails(*_args):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(service, "keep", _fails)
    with pytest.raises(RuntimeError):
        await send(world)
    assert await stored(world) == []


async def test_a_case_takes_files_of_its_own_project_and_ten_at_most(world):
    theirs = await send(world, by=world.outsider, project=world.other)
    assert (await new_case(world, "Foreign", theirs, expect=422))["detail"] == vocab.UNKNOWN
    assert (await new_case(world, "Unknown", {"id": str(uuid.uuid4())}, expect=422))["detail"] == vocab.UNKNOWN
    files = [await send(world, f"{number}.png") for number in range(11)]
    assert (await new_case(world, "Many", *files, expect=422))["detail"] == vocab.TOO_MANY.format(limit=10)
    case = await new_case(world, "Ten", *files[:10])
    assert len(case["files"]) == 10
    refused = await save(world, case["id"], file_ids=[file["id"] for file in files], expect=422)
    assert refused["detail"] == vocab.TOO_MANY.format(limit=10)


async def test_the_flag_hides_the_routes_and_the_case_keeps_its_files(world):
    made, other = await send(world), await send(world, "other.png")
    case = await new_case(world, "Pay by card", made)
    world.files.on = False
    for method, path in (("GET", f"/case-files/{made['id']}"), ("GET", f"/case-files/rules?project_id={world.project.id}")):
        assert (await call(world, method, path, user=world.lena, expect=404))["detail"] == vocab.OFF
    assert (await send(world, expect=404))["detail"] == vocab.OFF
    assert (await save(world, case["id"], file_ids=[made["id"], other["id"]], expect=404))["detail"] == vocab.OFF
    # What it has stays while other things change, and can be taken off.
    assert names(await save(world, case["id"], title="Pay by credit card", file_ids=[made["id"]])) == ["basket.png"]
    assert (await save(world, case["id"], file_ids=[]))["files"] is None


async def test_a_run_shows_the_files_of_the_version_that_is_run(world):
    made = await send(world)
    case = await new_case(world, "Pay by card", made)
    plan_id, _none = await made_plan(world)
    await add(world, plan_id, uuid.UUID(case["id"]))
    run = await start(world, plan_id)
    await save(world, case["id"], file_ids=[(await send(world, "new.png"))["id"]])
    [item] = (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]
    shown = await call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}", user=world.vera)
    assert shown["files"] == [made]


# ── what nothing names any more ──────────────────────────────────────────────


async def _aged(world, *file_ids):
    """These files came two days ago."""
    two_days_ago = time.time() - 48 * 3600
    async with world.factory() as session:
        await session.execute(text("UPDATE test_case_files SET uploaded_at = now() - interval '2 days' "
                                   "WHERE id = ANY(:ids)"), {"ids": [uuid.UUID(one) for one in file_ids]})
        await session.commit()
    for file_id in file_ids:
        path = world.store._get_full_path(f"test-case-files/{world.project.id}/{file_id}")
        os.utime(path, (two_days_ago, two_days_ago))


async def _left(world):
    async with world.factory() as session:
        return set((await session.execute(
            select(FileRow.file_name).where(FileRow.project_id == world.project.id))).scalars().all())


async def test_the_nightly_task_removes_what_no_case_and_no_version_names(world):
    on_case, on_version, on_deleted, never, young = [await send(world, f"{name}.png") for name in (
        "case", "version", "deleted", "never", "young")]
    await new_case(world, "Has it", on_case)
    had = await new_case(world, "Had it", on_version)
    await save(world, had["id"], file_ids=[])
    gone = await new_case(world, "Is deleted", on_deleted)
    async with world.factory() as session:
        await session.execute(delete(ManagedTestCase).where(ManagedTestCase.id == uuid.UUID(gone["id"])))
        await session.commit()
    await _aged(world, *(file["id"] for file in (on_case, on_version, on_deleted, never)))

    report = await test_evidence_runner.run_sweep(world.factory)
    assert await _left(world) == {"case.png", "version.png", "young.png"}
    assert (report["unused_case_files"], report["removed"], report["failed"]) == (2, 2, 0)
    assert await stored(world) == sorted(
        f"test-case-files/{world.project.id}/{file['id']}" for file in (on_case, on_version, young))
    again = await test_evidence_runner.run_sweep(world.factory)
    assert (again["unused_case_files"], again["removed"]) == (0, 0)


async def test_the_nightly_task_leaves_a_file_that_is_being_saved(world):
    made = await send(world)
    case_id = await made_case(world, "Pay by card")
    await _aged(world, made["id"])
    async with world.factory() as saving:
        await update_managed_test_case(
            saving, case_id, ManagedTestCaseUpdate(expected_version=1, file_ids=[made["id"]]), world.tess,
        )
        report = await asyncio.wait_for(test_evidence_runner.run_sweep(world.factory), 20)
        assert (report["unused_case_files"], report["removed"]) == (0, 0)
        await saving.commit()
    assert (await test_evidence_runner.run_sweep(world.factory))["unused_case_files"] == 0
    assert names(await one(world, case_id)) == ["basket.png"]


async def test_a_file_saved_on_a_case_after_the_first_look_stays(world, monkeypatch):
    made = await send(world)
    case_id = await made_case(world, "Pay by card")
    await _aged(world, made["id"])
    looks = []
    real = test_evidence_runner._named_by_cases

    async def _named(db):
        found = await real(db)
        if not looks:
            async with world.factory() as session:
                await update_managed_test_case(
                    session, case_id, ManagedTestCaseUpdate(expected_version=1, file_ids=[made["id"]]), world.tess,
                )
                await session.commit()
        looks.append(found)
        return found

    monkeypatch.setattr(test_evidence_runner, "_named_by_cases", _named)
    assert await test_evidence_runner.forget_unused_case_files(world.factory) == 0
    assert len(looks) == 2 and await _left(world) == {"basket.png"}


async def test_a_full_reset_and_the_storage_page_know_the_files(world):
    made = await send(world)
    key = f"test-case-files/{world.project.id}/{made['id']}"
    async with world.factory() as session:
        assert await project_reset_stores.evidence_keys(session, world.project.id) == [key]
        assert await project_reset_stores.evidence_keys(session, world.other.id) == []
    footprint = await storage_accounting_service._object_storage_footprint(world.project.id, [], world.store)
    assert (footprint.items, footprint.bytes_) == (1, len(PNG))
    gone = await project_reset_stores.purge(world.project.id, [], [key, f"test-case-files/{world.other.id}/{made['id']}"])
    assert json.dumps(gone)
