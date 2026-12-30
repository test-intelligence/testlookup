"""Exploratory import regressions through routes, the worker and committed PostgreSQL readback.

The object store and dispatch are deterministic substitutes from import_job_world;
parsing, planning, applying, export, versioning and undo use the real application.
"""
from __future__ import annotations

import csv
import io

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.models.postgres import TestCaseRequirementLink as LinkRow
from app.services import feature_flags
from tests.integration.import_job_world import direct, import_world, read, rows, start, stored, work
from tests.integration.plan_run_world import call, case

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        real = feature_flags.is_enabled

        async def enabled(key, **kwargs):
            return True if key == "test_case_requirement_traceability" else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", enabled)
        yield made


def file_bytes(fmt, data):
    if fmt == "csv":
        text = io.StringIO(newline="")
        csv.writer(text).writerows(data)
        return text.getvalue().encode("utf-8")
    workbook = Workbook()
    for row in data:
        workbook.active.append(row)
        # Model a spreadsheet edit saved as text, not a formula with no cache.
        for cell in workbook.active[workbook.active.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


async def export_rows(world, fmt):
    answer = await call(world, "GET", "/cases/export/v2", params={
        "project_id": str(world.project.id), "format": "csv" if fmt == "csv" else "xlsx-v2",
    })
    if fmt == "csv":
        return list(csv.reader(io.StringIO(answer.content.decode("utf-8-sig"))))
    workbook = load_workbook(io.BytesIO(answer.content), read_only=True)
    try:
        return [list(row) for row in workbook.worksheets[0].iter_rows(values_only=True)]
    finally:
        workbook.close()


async def check(world, content, fmt, queued, *, mode="create"):
    name = "cases." + fmt
    if queued:
        job = await start(world, content, name=name, mode=mode)
        assert await work(world) == ["checked"]
        return await rows(world, job["id"]), job["id"]
    preview = await call(world, "POST", "/cases/import", params={
        "project_id": str(world.project.id), "dry_run": "true", "mode": mode,
    }, files={"file": (name, content)})
    return preview["rows"], None


async def apply(world, content, fmt, job_id, *, mode="create"):
    if job_id:
        await call(world, "POST", f"/case-imports/{job_id}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        assert (await read(world, job_id))["error"] is None
        return job_id
    done = await direct(world, content, name="cases." + fmt, mode=mode)
    return done.get("import_id")


@pytest.mark.parametrize("queued", [False, True], ids=["direct", "worker"])
@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
async def test_c1_c3_steps_and_severity_survive_commit_and_export(world, queued, fmt):
    content = file_bytes(fmt, [["Title", "Steps", "Severity"], ["Checkout", "Step 1: Open\r\nStep 2: Pay", "TeamRed"]])
    preview, job_id = await check(world, content, fmt, queued)
    assert preview[0]["outcome"] == "create"
    assert preview[0]["warnings"] == [
        "Severity 'TeamRed' is not one of blocker, critical, major, minor, trivial: imported as 'teamred'."
    ]
    await apply(world, content, fmt, job_id)
    saved = await stored(world, "Checkout")  # a fresh session
    assert saved.version == 1 and saved.severity == "teamred"
    assert [(step["step_number"], step["action"]) for step in saved.steps] == [(1, "Open"), (2, "Pay")]
    exported = await export_rows(world, fmt)
    assert exported[1][exported[0].index("Severity")] == "teamred"
    assert exported[1][exported[0].index("Steps")] == "Step 1: Open; Step 2: Pay"


@pytest.mark.parametrize("queued", [False, True], ids=["direct", "worker"])
@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
async def test_c2_exported_requirement_keys_survive_create_import(world, queued, fmt):
    source = await case(world, "Source case")
    expected = [("REQ-1\\", "verifies"), ("REQ-2\\\\", "verifies"), ("A\\;B", "partially_verifies"), ("REQ-4", "related")]
    for key, relation in expected:
        await call(world, "POST", f"/cases/{source}/requirements", expect=201,
                   json={"requirement_key": key, "link_type": relation})
    data = await export_rows(world, fmt)
    data[1][data[0].index("Title")] = "Imported copy"
    content = file_bytes(fmt, data)
    preview, job_id = await check(world, content, fmt, queued)
    assert preview[0]["outcome"] == "create", preview
    await apply(world, content, fmt, job_id)
    saved = await stored(world, "Imported copy")
    async with world.factory() as db:
        actual = (await db.execute(select(LinkRow.requirement_key, LinkRow.link_type).where(
            LinkRow.test_case_id == saved.id,
        ))).all()
    assert sorted(actual) == sorted(expected)


@pytest.mark.parametrize("queued", [False, True], ids=["direct", "worker"])
@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
@pytest.mark.parametrize("description", ["'Tis ready", "'=literal text"])
async def test_c4_literal_apostrophe_edit_persists_once_and_undo_restores_it(world, queued, fmt, description):
    await case(world, "Checkout", description=description)
    before = await stored(world, "Checkout")
    data = await export_rows(world, fmt)
    data[1][data[0].index("Description")] = description[1:]
    content = file_bytes(fmt, data)
    preview, job_id = await check(world, content, fmt, queued, mode="upsert")
    assert preview[0]["outcome"] == "update", preview
    assert preview[0]["changed_fields"] == ["description"]
    import_id = await apply(world, content, fmt, job_id, mode="upsert")
    after = await stored(world, "Checkout")
    assert (after.description, after.version) == (description[1:], before.version + 1)
    # An unchanged fresh export remains a no-op (including writer-added prefixes).
    unchanged = file_bytes(fmt, await export_rows(world, fmt))
    control, control_id = await check(world, unchanged, fmt, queued, mode="upsert")
    assert control[0]["outcome"] == "unchanged", control
    await apply(world, unchanged, fmt, control_id, mode="upsert")
    assert (await stored(world, "Checkout")).version == after.version
    await call(world, "POST", f"/case-imports/{import_id}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    restored = await stored(world, "Checkout")
    assert (restored.description, restored.version) == (description, after.version + 1)
