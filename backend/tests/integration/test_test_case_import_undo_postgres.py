"""TM-1 I7 against real PostgreSQL: undoing an import of test cases.

1. The cases the import created are deprecated and those it changed get their earlier version back, each with
   its own audit row; one row in the feed. A direct import is undone the same way.
2. Everything the file changed goes back: content, tags, custom text, owner, folder, external ref, links and,
   for an administrator, the status.
3. A case that was changed after the import is left as it is, and the report says why.
4. After it the corrected file can be imported: the external refs are free again.
5. A QA lead's step; an import that set statuses is an administrator's. Each refusal has its own sentence.
6. A cancelled undo keeps what it did and can be started again; it runs on a pool of 1 + 1.
"""
from __future__ import annotations

import csv
import io

import pytest
from sqlalchemy import select, text

from app.models.postgres import ManagedTestCase, Project, ProjectActivityEvent, TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseVersion as VersionRow
from app.services import feature_flags
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_undo_service as undoing
from tests.integration.import_job_world import (
    ImportRecord,
    cases,
    count,
    csv_file,
    direct,
    edited,
    exported,
    import_world,
    imported,
    read,
    rows,
    start,
    stored,
    work,
)
from tests.integration.plan_run_world import call, case as make_case, edit

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability", "shared_test_steps")
FACTS = ("Title", "Steps", "Priority", "External Ref", "Folder path", "Owner", "Requirements", "Tags")


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return True if key in FLAGS else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        yield made


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(vocab, "UNDO_BATCH_ROWS", 5)


async def undo(world, import_id, *, by=None, expect: int = 202):
    return await call(world, "POST", f"/case-imports/{import_id}/undo", user=by or world.lena, expect=expect)


async def undone(world, import_id, *, by=None):
    await undo(world, import_id, by=by)
    assert await work(world) == ["succeeded"]
    return await read(world, import_id)


async def audits(world, case_id) -> list[AuditRow]:
    async with world.factory() as db:
        return list((await db.execute(
            select(AuditRow).where(AuditRow.entity_id == case_id).order_by(AuditRow.created_at)
        )).scalars())


def _edit_export(content, fmt, column, value):
    """Edit one cell in the actual exported CSV/workbook, retaining ID and Version."""
    if fmt == "csv":
        found = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
        found[0][column] = value
        return edited(found)
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content))
    sheet = book.worksheets[0]
    index = [cell.value for cell in sheet[1]].index(column) + 1
    cell = sheet.cell(2, index, value)
    cell.data_type = "s"  # an edited text cell, including text beginning with '='; never a calculated formula
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
@pytest.mark.parametrize("fmt,name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
@pytest.mark.parametrize("description", ["'Tis ready", "'=literal"])
async def test_c4_literal_apostrophe_edit_commits_once_and_undo_restores_it(world, background, fmt, name, description):
    await make_case(world, "Checkout", description=description)
    original = await call(world, "GET", "/cases/export/v2", params={"project_id": str(world.project.id), "format": fmt})
    content = _edit_export(original.content, fmt, "Description", description[1:])
    preview = await call(world, "POST", "/cases/import", files={"file": (name, content)},
                         params={"project_id": str(world.project.id), "mode": "upsert"})
    assert preview["rows"][0]["outcome"] == "update"
    assert preview["rows"][0]["changed_fields"] == ["description"]
    save = imported if background else direct
    answer = await save(world, content, name=name, mode="upsert")
    assert answer["summary"]["updated"] == 1
    import_id = answer["id"] if background else answer["import_id"]
    now = await stored(world, "Checkout")
    assert (now.description, now.version) == (description[1:], 2)
    again = await direct(world, content, name=name, mode="upsert")
    assert again["summary"]["unchanged"] == 1
    assert (await stored(world, "Checkout")).version == 2
    assert (await undone(world, import_id))["undo"]["restored"] == 1
    restored = await stored(world, "Checkout")
    assert (restored.description, restored.version) == (description, 3)


@pytest.mark.parametrize("fmt,name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
async def test_c4_writer_added_prefix_and_untouched_literal_are_unchanged(world, fmt, name):
    await make_case(world, "Checkout", description="=formula text", objective="'Tis ready")
    original = await call(world, "GET", "/cases/export/v2", params={"project_id": str(world.project.id), "format": fmt})
    for content in (original.content, _edit_export(original.content, fmt, "Description", "=formula text")):
        answer = await direct(world, content, name=name, mode="upsert")
        assert answer["summary"]["unchanged"] == 1
    case = await stored(world, "Checkout")
    assert (case.version, case.description, case.objective) == (1, "=formula text", "'Tis ready")


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
@pytest.mark.parametrize("fmt,name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
async def test_c2_exported_links_persist_exactly_after_create_import(world, background, fmt, name):
    from app.models.postgres import TestCaseRequirementLink as Link

    case_id = await make_case(world, "Original")
    wanted = [("REQ-1\\", "verifies"), ("REQ-2\\\\", "partially_verifies"),
              ("A;B", "related"), ("Path\\part;end\\", "verifies")]
    for key, link_type in wanted:
        await call(world, "POST", f"/cases/{case_id}/requirements", expect=201,
                   json={"requirement_key": key, "link_type": link_type})
    original = await call(world, "GET", "/cases/export/v2", params={"project_id": str(world.project.id), "format": fmt})
    content = _edit_export(original.content, fmt, "Title", "Imported")
    save = imported if background else direct
    assert (await save(world, content, name=name))["summary"]["created"] == 1
    copied = await stored(world, "Imported")
    async with world.factory() as db:
        links = (await db.execute(select(Link.requirement_key, Link.link_type).where(Link.test_case_id == copied.id))).all()
    assert sorted(map(tuple, links)) == sorted(wanted)


# ── 1, 2 ─────────────────────────────────────────────────────────────────────


async def test_an_undo_retires_the_new_cases_and_restores_the_changed_ones(world):
    await direct(world, csv_file([
        ("Pay by card", "Open the basket", "high", "testrail:C1", "Shop/Basket", world.enzo.username, "REQ-1", "smoke"),
        ("Pay by invoice", "Open", "low", "", "", "", "", ""),
        ("Left alone", "Open", "low", "", "", "", "", ""),
    ], header=FACTS))
    before = {title: await stored(world, title) for title in ("Pay by card", "Pay by invoice", "Left alone")}
    file = await exported(world)
    for row in file:
        if row["Title"] == "Pay by card":
            row |= {"Title": "Pay by any card", "Steps": "Step 1: Open the shop", "Priority": "critical",
                    "External Ref": "testrail:C9", "Folder path": "Checkout", "Owner": "", "Requirements": "REQ-2;REQ-3",
                    "Tags": "smoke, cards"}
        if row["Title"] == "Pay by invoice":
            row["Priority"] = "medium"
    file.append({**dict.fromkeys(file[0], ""), "Title": "Pay by voucher", "Steps": "Open", "Priority": "high"})
    done = await imported(world, edited(file), mode="upsert", name="second.csv")
    assert (done["summary"]["created"], done["summary"]["updated"], done["summary"]["unchanged"]) == (1, 2, 1)
    changed = await stored(world, "Pay by any card")
    assert (changed.external_ref, changed.assignee_id, changed.version) == ("testrail:C9", None, 2)
    assert changed.folder_id != before["Pay by card"].folder_id

    answer = await undone(world, done["id"])
    assert answer["undo"]["status"] == "succeeded" and answer["can_undo"] is False
    assert {key: answer["undo"][key] for key in ("deprecated", "restored", "skipped", "total_rows", "done_rows")} == {
        "deprecated": 1, "restored": 2, "skipped": 0, "total_rows": 3, "done_rows": 3}
    assert answer["undo"]["requested_by"] == world.lena.full_name

    now = await stored(world, "Pay by card")
    was = before["Pay by card"]
    for name in ("id", "title", "steps", "priority", "external_ref", "folder_id", "assignee_id", "tags", "status",
                 "dup_fingerprint"):
        assert getattr(now, name) == getattr(was, name), name
    assert now.version == 3
    assert "REQ-1" in str(await call(world, "GET", f"/cases/{now.id}/requirements"))
    assert "REQ-2" not in str(await call(world, "GET", f"/cases/{now.id}/requirements"))
    assert (await stored(world, "Pay by invoice")).priority == "low"
    left = await stored(world, "Left alone")
    assert (left.version, left.status) == (before["Left alone"].version, before["Left alone"].status)
    voucher = await stored(world, "Pay by voucher")
    assert voucher.status == "deprecated"

    last = (await audits(world, voucher.id))[-1]
    assert (last.actor_id, last.old_values["status"], last.new_values["status"]) == (world.lena.id, "draft", "deprecated")
    assert last.reason == "Undo of the import of second.csv"
    assert {row.actor_id for row in await audits(world, now.id)} == {world.tess.id, world.lena.id}
    async with world.factory() as db:
        versions = (await db.execute(select(VersionRow).where(VersionRow.test_case_id == now.id)
                                     .order_by(VersionRow.version))).scalars().all()
        [event] = (await db.execute(select(ProjectActivityEvent).where(
            ProjectActivityEvent.project_id == world.project.id,
            ProjectActivityEvent.actor_id == world.lena.id))).scalars().all()
    assert [row.version for row in versions] == [1, 2, 3]
    assert (versions[-1].change_type, versions[-1].change_summary) == ("restored", "Undo of the import of second.csv")
    assert (event.event_type, event.entity_label) == ("test_case.import_undone", "second.csv")
    assert event.context == {"count": 3, "deprecated": 1, "restored": 2, "skipped": 0}
    outcomes = {row["title"]: (row["outcome"], row["undo_outcome"]) for row in await rows(world, done["id"])}
    assert outcomes == {"Pay by any card": ("updated", "restored"), "Pay by invoice": ("updated", "restored"),
                        "Left alone": ("unchanged", None), "Pay by voucher": ("created", "deprecated")}


async def test_a_direct_import_is_undone_too_and_the_corrected_file_goes_in(world):
    wrong = await direct(world, csv_file([(*cases(1)[0], "testrail:C1"), (*cases(1, "Other")[0], "testrail:C2")],
                                         header=("Title", "Steps", "Priority", "External Ref")))
    answer = await undone(world, wrong["import_id"])
    assert (answer["undo"]["deprecated"], answer["background"]) == (2, False)
    [first, _] = await rows(world, wrong["import_id"])
    assert first["undo_note"] == vocab.UNDO_REF_NOTE.format(ref="testrail:C1")
    right = await direct(world, csv_file([(*cases(1)[0], "testrail:C1")], header=("Title", "Steps", "Priority", "External Ref")))
    assert right["summary"]["created"] == 1, right["rows"]
    assert await count(world, ManagedTestCase.status == "deprecated") == 2


async def test_an_administrators_import_of_statuses_goes_back_with_them(world):
    await direct(world, csv_file(cases(2)))
    file = await exported(world, by=world.admin)
    file[0]["Status"] = "active"
    done = await direct(world, edited(file), by=world.admin, mode="upsert", apply_status="true")
    title = file[0]["Title"]
    assert (await stored(world, title)).status == "active"
    refused = await undo(world, done["import_id"], expect=403)
    assert refused["detail"] == {"code": "undo_admin", "message": vocab.SENTENCES["undo_admin"]}
    answer = await undone(world, done["import_id"], by=world.admin)
    assert answer["undo"]["restored"] == 1
    assert (await stored(world, title)).status == "draft"


# ── 3 ────────────────────────────────────────────────────────────────────────


async def test_what_was_changed_after_the_import_stays(world):
    await direct(world, csv_file(cases(3)))
    file = await exported(world)
    for row in file:
        row["Priority"] = "low"
    file.append({**dict.fromkeys(file[0], ""), "Title": "New", "Steps": "Open", "Priority": "high"})
    file.append({**dict.fromkeys(file[0], ""), "Title": "Retired", "Steps": "Open", "Priority": "high"})
    done = await direct(world, edited(file), mode="upsert")
    touched, gone, new = [await stored(world, title) for title in ("Case 00001", "Case 00002", "New")]
    retired = await stored(world, "Retired")
    await edit(world, touched.id, title="Case 00001, reviewed")
    await edit(world, new.id, description="Somebody worked on it")
    await call(world, "POST", f"/cases/{retired.id}/transition", user=world.lena, json={
        "action": "deprecate", "expected_version": 1, "reason": "Replaced"})
    async with world.factory() as db:
        await db.delete(await db.get(ManagedTestCase, gone.id))
        await db.commit()
    answer = await undone(world, done["import_id"])
    assert (answer["undo"]["restored"], answer["undo"]["deprecated"], answer["undo"]["skipped"]) == (1, 0, 4)
    notes = {row["title"]: row["undo_note"] for row in await rows(world, done["import_id"])}
    assert notes["Case 00001"] == vocab.UNDO_CHANGED.format(current=3, left=2)
    assert notes["New"] == vocab.UNDO_CHANGED.format(current=2, left=1)
    assert notes["Case 00002"] == vocab.UNDO_GONE
    assert notes["Retired"] == vocab.UNDO_ALREADY_RETIRED.format(status="deprecated")
    assert notes["Case 00003"] is None
    assert (await stored(world, "Case 00001, reviewed")).priority == "low"
    assert (await stored(world, "New")).status == "draft"


async def test_a_folder_and_links_that_were_changed_since_stay(world):
    """Neither saves a version of the case, so the version alone does not tell that somebody changed them."""
    header = ("Title", "Steps", "Priority", "Folder path", "Requirements")
    await direct(world, csv_file([("Pay", "Open", "high", "Shop", "REQ-1"), ("Other", "Open", "high", "Elsewhere", "")],
                                 header=header))
    file = await exported(world)
    for row in file:
        if row["Title"] == "Pay":
            row |= {"Priority": "low", "Folder path": "Checkout", "Requirements": "REQ-2"}
    done = await direct(world, edited(file), mode="upsert")
    case, elsewhere = await stored(world, "Pay"), (await stored(world, "Other")).folder_id
    await edit(world, case.id, folder_id=str(elsewhere))
    await call(world, "POST", f"/cases/{case.id}/requirements", json={"requirement_key": "REQ-3"}, expect=201)
    assert (await stored(world, "Pay")).version == 2
    answer = await undone(world, done["import_id"])
    assert (answer["undo"]["restored"], answer["undo"]["skipped"]) == (1, 0)
    [note] = [row["undo_note"] for row in await rows(world, done["import_id"], outcome="updated")]
    for name in ("folder_id", "requirement_links"):
        assert vocab.UNDO_KEPT_FACT.format(label=vocab.FACT_LABELS[name], why=vocab.UNDO_FACT_CHANGED) in note
    now = await stored(world, "Pay")
    assert (now.priority, now.folder_id) == ("high", elsewhere)
    links = str(await call(world, "GET", f"/cases/{case.id}/requirements"))
    assert "REQ-2" in links and "REQ-3" in links and "REQ-1" not in links


async def test_one_fact_that_cannot_go_back_does_not_stop_the_rest(world):
    header = ("Title", "Steps", "Priority", "External Ref", "Owner")
    await direct(world, csv_file([("Pay", "Open", "high", "testrail:C1", world.enzo.username)], header=header))
    file = await exported(world)
    file[0] |= {"External Ref": "testrail:C2", "Owner": "", "Priority": "low"}
    done = await direct(world, edited(file), mode="upsert")
    await direct(world, csv_file([("Other", "Open", "high", "testrail:C1", "")], header=header))
    from app.models.postgres import ProjectMember

    async with world.factory() as db:
        await db.delete((await db.execute(select(ProjectMember).where(
            ProjectMember.project_id == world.project.id, ProjectMember.user_id == world.enzo.id))).scalar_one())
        await db.commit()
    answer = await undone(world, done["import_id"])
    [row] = await rows(world, done["import_id"])
    assert answer["undo"]["restored"] == 1
    assert "External Ref: not put back." in row["undo_note"] and "Owner: not put back." in row["undo_note"]
    now = await stored(world, "Pay")
    assert (now.priority, now.external_ref, now.assignee_id) == ("high", "testrail:C2", None)


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_who_may_undo_and_when(world):
    done = await direct(world, csv_file(cases(2)))
    import_id = done["import_id"]
    for person in (world.tess, world.enzo, world.vera):
        await undo(world, import_id, by=person, expect=403)
    await undo(world, import_id, by=world.outsider, expect=404)
    running = await start(world, csv_file(cases(1, "Other")))
    assert (await undo(world, import_id, expect=409))["detail"]["code"] == "import_running"
    await call(world, "POST", f"/case-imports/{running['id']}/cancel")
    assert await work(world) == ["skipped"]
    await undo(world, import_id)
    again = await undo(world, import_id, expect=409)
    assert again["detail"]["code"] in ("import_running", "undo_done")
    refused = await start(world, csv_file(cases(1, "Other")), expect=409)
    assert refused["detail"]["code"] == "import_running"
    assert await work(world) == ["succeeded"]
    again = await undo(world, import_id, expect=409)
    assert again["detail"] == {"code": "undo_done", "message": vocab.SENTENCES["undo_done"]}
    async with world.factory() as db:
        [undo_id] = (await db.execute(select(ImportRecord.id).where(
            ImportRecord.project_id == world.project.id, ImportRecord.kind == "undo"))).scalars().all()
    hidden = await read(world, undo_id, by=world.lena, expect=404)        # it is read with its import
    assert hidden["detail"]["code"] == "import_not_found"


async def test_an_import_that_is_not_over_or_changed_nothing_has_nothing_to_undo(world):
    await direct(world, csv_file(cases(1)))
    same = await imported(world, csv_file(cases(1)))
    assert same["can_undo"] is False
    refused = await undo(world, same["id"], expect=409)
    assert refused["detail"] == {"code": "undo_nothing", "message": vocab.SENTENCES["undo_nothing"]}
    check = await start(world, csv_file(cases(1, "Other")), by=world.lena)
    assert await work(world) == ["checked"]
    assert (await undo(world, check["id"], expect=409))["detail"]["code"] == "undo_not_import"
    await call(world, "POST", f"/case-imports/{check['id']}/apply", user=world.lena, expect=202)
    refused = await undo(world, check["id"], expect=409)
    assert refused["detail"] == {"code": "undo_not_finished", "message": vocab.SENTENCES["undo_not_finished"]}


# ── 6 ────────────────────────────────────────────────────────────────────────


async def test_a_cancelled_undo_goes_on_where_it_stopped(world, small, monkeypatch):
    done = await direct(world, csv_file(cases(12)))
    import_id, real, seen = done["import_id"], undoing.undo_changes, []

    async def _undo(db, **kwargs):
        seen.append(1)
        if len(seen) == 2:
            answer = await call(world, "POST", f"/case-imports/{import_id}/cancel", user=world.lena)
            assert answer["undo"]["cancelling"] is True
        await real(db, **kwargs)

    monkeypatch.setattr(undoing, "undo_changes", _undo)
    await undo(world, import_id)
    assert await work(world) == ["cancelled"]
    answer = await read(world, import_id)
    assert (answer["undo"]["status"], answer["undo"]["deprecated"], answer["can_undo"]) == ("cancelled", 10, True)
    assert await count(world, ManagedTestCase.status == "deprecated") == 10
    answer = await undone(world, import_id)
    assert (answer["undo"]["deprecated"], answer["undo"]["total_rows"], answer["can_undo"]) == (12, 2, False)
    assert await count(world, ManagedTestCase.status == "deprecated") == 12


async def test_an_undo_stops_when_its_requester_is_no_lead_any_more(world, small, monkeypatch):
    from app.models.postgres import ProjectMember

    done = await direct(world, csv_file(cases(12)))
    real, seen = undoing.undo_changes, []

    async def _undo(db, **kwargs):
        await real(db, **kwargs)
        seen.append(1)
        async with world.factory() as other:
            (await other.execute(select(ProjectMember).where(
                ProjectMember.project_id == world.project.id, ProjectMember.user_id == world.lena.id,
            ))).scalar_one().role = "TESTER"
            await other.commit()

    monkeypatch.setattr(undoing, "undo_changes", _undo)
    await undo(world, done["import_id"])
    assert await work(world) == ["failed"] and seen == [1]
    answer = await read(world, done["import_id"], by=world.admin)
    assert (answer["undo"]["status"], answer["undo"]["deprecated"], answer["can_undo"]) == ("failed", 5, True)
    assert answer["undo"]["error"] == vocab.SENTENCES["requester_gone"]
    assert await count(world, ManagedTestCase.status == "deprecated") == 5


async def test_one_case_that_fails_does_not_stop_the_others(world, monkeypatch):
    done = await direct(world, csv_file(cases(3)))
    second = await stored(world, "Case 00002")
    real = undoing.lifecycle.transition

    async def _transition(db, case_id, *args, **kwargs):
        if case_id == second.id:
            await db.execute(text("SELECT 1 / 0"))
        return await real(db, case_id, *args, **kwargs)

    monkeypatch.setattr(undoing.lifecycle, "transition", _transition)
    answer = await undone(world, done["import_id"])
    assert (answer["undo"]["deprecated"], answer["undo"]["skipped"]) == (2, 1)
    notes = {row["title"]: row["undo_note"] for row in await rows(world, done["import_id"])}
    assert notes["Case 00002"] == "The database refused the change."
    assert (await stored(world, "Case 00002")).status == "draft"


async def test_a_deleted_project_takes_its_imports_with_it(world):
    done = await direct(world, csv_file(cases(1)))
    async with world.factory() as db:
        await db.delete(await db.get(Project, world.project.id))
        await db.commit()
    await read(world, done["import_id"], by=world.admin, expect=404)
