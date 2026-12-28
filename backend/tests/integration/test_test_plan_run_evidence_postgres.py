"""TM-5 X4 against real PostgreSQL and a file store on disk: files on a result of a test plan run.

* whoever may record the result attaches files to it while the run is open; every member downloads them;
* a download is written to the settings audit log, and answers an attachment;
* a file of another type, over the limit, or that the malware scanner refuses is not stored;
* the result and the case timeline list the files, with who attached them;
* a file goes with its result: the nightly task removes what a deleted plan left in the store, and a full reset
  hands the keys to the cleanup.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
import uuid

import pytest
from sqlalchemy import delete, func, select

from app.core.config import settings
from app.db.storage import LocalStorageProvider
from app.models.postgres import (
    SettingsAuditLog,
    TestCaseAuditLog as AuditRow,
    TestPlan as PlanRow,
    TestPlanRunEvidence as FileRow,
)
from app.services import malware_scan, project_reset_stores, storage_accounting_service
from app.services import test_evidence_service as evidence
from app.services import test_evidence_vocab as words
from app.worker import test_evidence_runner
from tests.integration.plan_run_world import BASE, call, client, plan, plan_run_world, record, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
LOG = b"12:00:01 payment refused\n"


@pytest.fixture
async def world(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "LOCAL_STORAGE_PATH", str(tmp_path / "store"))
    store = LocalStorageProvider()
    monkeypatch.setattr(evidence, "get_storage_provider", lambda: store)
    monkeypatch.setattr(test_evidence_runner, "get_storage_provider", lambda: store)
    async with plan_run_world(monkeypatch) as made:
        made.store = store
        yield made


async def failed(world, *, title="Pay by card", user=None):
    """A run with a failed result: ``(plan id, run, run item id, result id)``."""
    plan_id, _cases = await plan(world, title)
    run = await start(world, plan_id)
    [item] = (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]
    await record(world, run["id"], item["id"], status="failed", user=user, notes="The page stays white")
    [result] = (await detail(world, run, item["id"]))["results"]
    return plan_id, run, item["id"], result["id"]


async def detail(world, run, item_id, *, user=None):
    return await call(world, "GET", f"/plan-runs/{run['id']}/items/{item_id}", user=user)


async def attach(world, run, result_id, name="shot.png", content=PNG, *, user=None, expect=201):
    return await call(
        world, "POST", f"/plan-runs/{run['id']}/results/{result_id}/files", user=user, expect=expect,
        files={"file": (name, content)},
    )


async def stored(world):
    return sorted(found["Key"] for found in await world.store.list_objects(words.PREFIX))


async def test_a_tester_attaches_a_file_and_every_member_reads_it(world):
    _plan_id, run, item_id, result_id = await failed(world)
    made = await attach(world, run, result_id, "Zahlung fehlgeschlagen ä.png")
    assert (made["file_name"], made["media_type"], made["size_bytes"], made["scan_status"]) == (
        "Zahlung fehlgeschlagen ä.png", "image/png", len(PNG), "not_scanned",
    )
    assert (made["uploaded_by_name"], made["uploaded_by_id"]) == ("TM5 Tester", str(world.tess.id))
    await attach(world, run, result_id, "server.log", LOG)

    shown = await detail(world, run, item_id, user=world.vera)
    [result] = shown["results"]
    assert [file["file_name"] for file in result["files"]] == ["Zahlung fehlgeschlagen ä.png", "server.log"]
    assert result["files"][0] == {**made, "can_remove": False}
    assert made["can_remove"] is True
    assert shown["file_rules"] == {
        "extensions": sorted(words.TYPES), "max_bytes": settings.EVIDENCE_MAX_FILE_BYTES, "per_result": words.FILES_MAX,
    }
    assert await stored(world) == sorted(f"test-evidence/{world.project.id}/{file['id']}" for file in result["files"])

    answer = await call(world, "GET", f"/plan-runs/{run['id']}/files/{made['id']}", user=world.vera)
    assert answer.content == PNG
    assert answer.headers["content-type"] == "image/png"
    assert answer.headers["content-disposition"].startswith('attachment; filename="Zahlung fehlgeschlagen _.png"')
    assert (answer.headers["cache-control"], answer.headers["x-content-type-options"]) == ("no-store", "nosniff")
    assert answer.headers["content-length"] == str(len(PNG))

    async with world.factory() as session:
        [row] = (await session.execute(
            select(SettingsAuditLog).where(SettingsAuditLog.actor_id == world.vera.id))).scalars().all()
        assert row.action == "test_evidence_downloaded"
        assert str(world.project.id) in row.setting_key
        assert {"format=png", "rows=1", f"subject=file:{made['id']}", "via=session"} <= set(row.changed_fields)
        audits = (await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.action == "file_attached",
        ).order_by(AuditRow.created_at))).scalars().all()
        assert [audit.new_values["file_name"] for audit in audits] == ["Zahlung fehlgeschlagen ä.png", "server.log"]
        assert audits[0].new_values["sha256"] == hashlib.sha256(PNG).hexdigest()
        assert audits[0].entity_type == "test_plan_item"


async def test_who_may_attach_and_who_may_remove(world):
    _plan_id, run, item_id, result_id = await failed(world)
    assert (await attach(world, run, result_id, user=world.vera, expect=403))
    assert (await attach(world, run, result_id, user=world.outsider, expect=403))
    made = await attach(world, run, result_id)
    path = f"/plan-runs/{run['id']}/files/{made['id']}"
    await call(world, "GET", path, user=world.outsider, expect=403)
    await call(world, "DELETE", path, user=world.vera, expect=403)

    # Assigned to the engineer: a tester records nothing on it any more, and attaches nothing.
    await call(world, "POST", f"/plan-runs/{run['id']}/assign", user=world.lena,
               json={"assignee_id": str(world.enzo.id), "scope": "run"})
    refused = await attach(world, run, result_id, "again.png", expect=403)
    assert "TM5 Engineer" in refused["detail"]
    theirs = await attach(world, run, result_id, "engineer.png", user=world.enzo)

    async def removable(user):
        """What the page offers to remove is what the server lets that person remove."""
        [result] = (await detail(world, run, item_id, user=user))["results"]
        return {file["file_name"] for file in result["files"] if file["can_remove"]}

    assert await removable(world.tess) == {"shot.png"}
    assert await removable(world.enzo) == await removable(world.lena) == {"shot.png", "engineer.png"}
    assert await removable(world.vera) == set()
    answer = await call(
        world, "DELETE", f"/plan-runs/{run['id']}/files/{theirs['id']}", user=world.tess, expect=403)
    assert answer["detail"] == words.NOT_YOURS
    await call(world, "DELETE", path, user=world.tess, expect=204)             # her own
    await call(world, "DELETE", path, user=world.tess, expect=404)
    extra = await attach(world, run, result_id, "more.png", user=world.lena)
    await call(world, "DELETE", f"/plan-runs/{run['id']}/files/{extra['id']}", user=world.enzo, expect=204)
    [result] = (await detail(world, run, item_id))["results"]
    assert [file["file_name"] for file in result["files"]] == ["engineer.png"]
    assert len(await stored(world)) == 1
    async with world.factory() as session:
        removed = (await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.action == "file_removed"))).scalars().all()
    assert sorted(row.old_values["file_name"] for row in removed) == ["more.png", "shot.png"]


async def test_a_file_is_reached_only_through_its_own_run(world):
    """The run in the address is the one whose access is checked: another run's file has to be a 404."""
    _plan_id, run, _item_id, result_id = await failed(world)
    _plan_id, other, _other_item, _other_result = await failed(world, title="Refund")
    made = await attach(world, run, result_id)
    through_other = f"/plan-runs/{other['id']}/files/{made['id']}"
    assert (await call(world, "GET", through_other, user=world.lena, expect=404))["detail"] == words.FILE_NOT_FOUND
    assert (await call(world, "DELETE", through_other, user=world.lena, expect=404))["detail"] == words.FILE_NOT_FOUND
    assert (await attach(world, other, result_id, user=world.lena, expect=404))["detail"] == words.RESULT_NOT_FOUND
    assert len(await stored(world)) == 1


async def test_a_closed_run_keeps_its_files_as_they_are(world):
    _plan_id, run, _item_id, result_id = await failed(world)
    made = await attach(world, run, result_id)
    await call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.lena)
    sentence = words.CLOSED_NO_FILES.format(name="Run 1")
    assert (await attach(world, run, result_id, "late.png", expect=409))["detail"] == sentence
    path = f"/plan-runs/{run['id']}/files/{made['id']}"
    assert (await call(world, "DELETE", path, expect=409))["detail"] == sentence
    assert (await call(world, "GET", path)).content == PNG
    assert len(await stored(world)) == 1


@pytest.mark.parametrize("name, content, status, sentence", [
    ("run.exe", b"MZ", 422, words.TYPE_NOT_ALLOWED.format(file="run.exe", types=words.allowed_types())),
    ("page.html", b"<script>", 422, words.TYPE_NOT_ALLOWED.format(file="page.html", types=words.allowed_types())),
    ("shot.png", b"MZ\x90", 422, words.NOT_WHAT_IT_SAYS.format(file="shot.png", extension="PNG")),
    ("empty.log", b"", 422, words.EMPTY.format(file="empty.log")),
    ("big.log", b"x" * 2049, 413, words.TOO_LARGE.format(file="big.log", limit="2 KB")),
])
async def test_a_file_that_is_refused_is_not_stored(world, monkeypatch, name, content, status, sentence):
    monkeypatch.setattr(settings, "EVIDENCE_MAX_FILE_BYTES", 2048)
    _plan_id, run, _item_id, result_id = await failed(world)
    assert (await attach(world, run, result_id, name, content, expect=status))["detail"] == sentence
    assert await stored(world) == []


async def test_the_malware_scanner_decides_before_anything_is_stored(world, monkeypatch):
    _plan_id, run, _item_id, result_id = await failed(world)
    answers = {"clean.log": "stream: OK", "bad.log": "stream: Eicar-Test-Signature FOUND"}
    asked = []

    async def _clamd(reader, writer):
        assert await reader.readexactly(10) == b"zINSTREAM\0"
        content = b""
        while size := int.from_bytes(await reader.readexactly(4), "big"):
            content += await reader.readexactly(size)
        asked.append(content)
        writer.write(answers[content.decode()].encode() + b"\0")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(_clamd, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(settings, "MALWARE_SCAN_ADDRESS", f"127.0.0.1:{port}")
    assert malware_scan.address() == ("127.0.0.1", port)
    try:
        made = await attach(world, run, result_id, "clean.log", b"clean.log")
        assert made["scan_status"] == "clean"
        refused = await attach(world, run, result_id, "bad.log", b"bad.log", expect=422)
        assert refused["detail"] == words.MALWARE.format(file="bad.log", signature="Eicar-Test-Signature")
        assert asked == [b"clean.log", b"bad.log"]
    finally:
        server.close()
        await server.wait_closed()
    # The scanner is gone: nothing goes in unchecked.
    refused = await attach(world, run, result_id, "clean.log", b"clean.log", expect=503)
    assert refused["detail"] == words.SCANNER_DOWN.format(file="clean.log")
    assert len(await stored(world)) == 1


async def test_a_result_holds_ten_files_however_they_arrive(world, monkeypatch):
    monkeypatch.setattr(words, "FILES_MAX", 3)
    _plan_id, run, _item_id, result_id = await failed(world)
    async with client(world, world.tess) as http:
        answers = await asyncio.gather(*(
            http.post(f"{BASE}/plan-runs/{run['id']}/results/{result_id}/files", files={"file": (f"{n}.png", PNG)})
            for n in range(4)
        ))
    assert sorted(answer.status_code for answer in answers) == [201, 201, 201, 409]
    assert next(a.json()["detail"] for a in answers if a.status_code == 409) == words.TOO_MANY.format(limit=3)
    # The one that lost the race left no file behind.
    assert len(await stored(world)) == 3


async def test_a_file_that_storage_cannot_take_or_give_back(world, monkeypatch):
    _plan_id, run, _item_id, result_id = await failed(world)
    made = await attach(world, run, result_id)
    await world.store.delete_object(f"test-evidence/{world.project.id}/{made['id']}")
    path = f"/plan-runs/{run['id']}/files/{made['id']}"
    assert (await call(world, "GET", path, expect=502))["detail"] == words.FILE_UNREADABLE
    async with world.factory() as session:       # nothing was downloaded, so nothing is written down
        assert await session.scalar(select(func.count()).select_from(SettingsAuditLog).where(
            SettingsAuditLog.actor_id == world.tess.id)) == 0

    async def _refuse(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(world.store, "put_object", _refuse)
    assert (await attach(world, run, result_id, "b.png", expect=502))["detail"] == words.NOT_STORED.format(file="b.png")
    async with world.factory() as session:
        assert await session.scalar(select(func.count()).select_from(FileRow).where(
            FileRow.project_id == world.project.id)) == 1


async def test_the_case_timeline_lists_the_files(world):
    _plan_id, run, item_id, result_id = await failed(world)
    made = await attach(world, run, result_id, "server.log", LOG)
    case_id = (await detail(world, run, item_id))["test_case_id"]
    answer = await call(world, "GET", f"/cases/{case_id}/timeline", params={"kinds": "plan_execution"})
    [entry] = answer["items"]
    assert entry["files"] == [
        {"id": made["id"], "file_name": "server.log", "media_type": "text/plain", "size_bytes": len(LOG)},
    ]
    assert entry["link"]["plan_run_id"] == run["id"]


async def test_the_flag_off_hides_the_files_too(world):
    _plan_id, run, _item_id, result_id = await failed(world)
    made = await attach(world, run, result_id)
    world.flag.on = False
    await attach(world, run, result_id, expect=404)
    await call(world, "GET", f"/plan-runs/{run['id']}/files/{made['id']}", expect=404)


async def test_the_nightly_task_removes_only_files_without_a_result(world):
    plan_id, run, _item_id, result_id = await failed(world)
    await attach(world, run, result_id)
    _other_plan, other_run, _other_item, other_result = await failed(world, title="Refund")
    kept = await attach(world, other_run, other_result)
    prefix = words.project_prefix(world.project.id)
    young = f"{prefix}{uuid.uuid4()}"
    # A project whose slug is "test-evidence" drops its builds here: not this task's business.
    build = "test-evidence/runs/build-7/upload_complete.json"
    for key in (young, build):
        await world.store.put_object(key, b"x")
    async with world.factory() as session:
        await session.execute(delete(PlanRow).where(PlanRow.id == plan_id))
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(FileRow).where(
            FileRow.project_id == world.project.id)) == 1
    two_days_ago = time.time() - 48 * 3600
    for found in await world.store.list_objects(words.PREFIX):
        if found["Key"] != young:
            os.utime(world.store._get_full_path(found["Key"]), (two_days_ago, two_days_ago))
    report = await test_evidence_runner.run_sweep(world.factory)
    assert report == {"looked_at": 2, "without_a_result": 1, "removed": 1, "failed": 0, "unused_case_files": 0}
    assert await stored(world) == sorted([build, young, f"{prefix}{kept['id']}"])


async def test_a_full_reset_and_the_storage_page_know_the_files(world):
    _plan_id, run, _item_id, result_id = await failed(world)
    made = await attach(world, run, result_id)
    key = f"test-evidence/{world.project.id}/{made['id']}"
    async with world.factory() as session:
        assert await project_reset_stores.evidence_keys(session, world.project.id) == [key]
        assert await project_reset_stores.evidence_keys(session, world.other.id) == []
    footprint = await storage_accounting_service._object_storage_footprint(world.project.id, [], world.store)
    assert (footprint.items, footprint.bytes_) == (1, len(PNG))
