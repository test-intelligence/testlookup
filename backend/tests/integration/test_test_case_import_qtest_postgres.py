"""TM-1 I5 against real PostgreSQL: importing the Excel workbook that qTest Manager exports test cases to.

1. Every case of the workbook becomes a test case, in the request and in the background: its ID is its
   reference, the module of its sheet its folder, the rows of its steps its steps, its requirements its
   requirement links, qTest's priority ``Urgent`` a critical one. The answer says whose export the file is,
   and each row says which sheet and row of the workbook its case starts at.
2. The same cases merged into one sheet, with the name on every row, are the same cases.
3. Importing the workbook again adds nothing, and says which cases were there.
4. With ``mode=upsert`` a case that was imported before is updated by its qTest ID, without an ID or a
   Version column of TestLookup in the file. What the file has no column for stays on the test case.
5. qTest's own columns and words are mapped as those of any file. A status of qTest is no status of a test
   case: it is never applied, and the row says so.
6. A spreadsheet of test cases stays a spreadsheet. An ``.xls`` workbook, the ``.zip`` that qTest downloads,
   and a workbook with far more cells than its cases fill are refused with what to do.
7. A qTest import is undone as any other.
"""
from __future__ import annotations

import io
import zipfile
from typing import Any, Sequence

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.core import test_library_vocab as v
from app.models.postgres import TestCaseFolder as Folder
from app.services import feature_flags
from app.services import test_case_import_file as reader
from app.services import test_case_import_job_vocab as job_vocab
from tests import qtest_workbooks as w
from tests.integration.import_job_world import count, direct, import_world, imported, read, rows, start, stored, work
from tests.integration.plan_run_world import call, edit

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NAME = "Test Cases.xlsx"
FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability")
HOME, SEARCH, PAY, BASKET = "Open the home page", "Search a product", "Pay by card", "A basket without steps"
TITLES = (HOME, SEARCH, PAY, BASKET)
#: Where each case starts in the workbook: what a row of the answer says beside its number.
PLACES = ["MD-2 Homepage, row 2", "MD-2 Homepage, row 5", "MD-3 Checkout, row 2", "MD-3 Checkout, row 4"]
#: What each row says beside its outcome: qTest's status, which is not applied, and what a step or a text lacks.
NEW, BASELINED = (v.IMPORT_WARN_STATUS.format(value=value) for value in ("New", "Baselined"))
WARNINGS = [[NEW, v.IMPORT_TOOL_NO_STEP_TEXT], [NEW], [BASELINED, v.IMPORT_TOOL_PICTURE], [NEW]]
NO_NAME = "Sheet Notes (its first row has no Name column)"


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return True if key in FLAGS else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        yield made


async def folder_of(world, case) -> str | None:
    async with world.factory() as db:
        return await db.scalar(select(Folder.path).where(Folder.id == case.folder_id))


async def linked(world, case) -> list[str]:
    found = await call(world, "GET", f"/cases/{case.id}/requirements")
    return sorted(one["requirement_key"] for one in (found["items"] if isinstance(found, dict) else found))


def steps_of(case) -> list[tuple[str, str]]:
    return [(step["action"], step["expected_result"]) for step in case.steps or []]


def changed(cases: Sequence[Sequence[Any]], number: str, **own: Any) -> list[list[Any]]:
    """The rows with other cells on the first row of the case of this ID."""
    out = [list(row) for row in cases]
    [first] = [row for row in out if row[1] == number]
    for column, value in own.items():
        first[w.COLUMNS.index(column.replace("_", " "))] = value
    return out


def modules(homepage: Sequence[Sequence[Any]] = w.HOMEPAGE, checkout: Sequence[Sequence[Any]] = w.CHECKOUT) -> bytes:
    """A workbook with a sheet for each of the two modules."""
    return w.book({"MD-2 Homepage": [w.COLUMNS, *homepage], "MD-3 Checkout": [w.COLUMNS, *checkout]})


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_every_case_of_a_workbook_becomes_a_test_case(world, background):
    if background:
        check = await start(world, w.EXPORT, name=NAME)
        assert list(world.store.types.values()) == [job_vocab.MEDIA_TYPES["xlsx"]]
        assert await work(world) == ["checked"]
        told = await rows(world, check["id"])
        assert [(row["row"], row["outcome"]) for row in told] == [(n, "create") for n in range(1, 5)]
        assert (await read(world, check["id"]))["new_folders"] == ["Checkout", "Homepage"]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        report = await read(world, check["id"])
        assert world.store.objects == {}                       # the stored file goes with the end of the import
    else:
        report = await direct(world, w.EXPORT, name=NAME)
        told = report["rows"]
    assert [row["warnings"] for row in told] == WARNINGS
    # A case is a run of rows of one sheet: its row says where that run starts.
    assert [(row["row"], row["title"], row["source_file"], row["source_line"]) for row in told] == [
        (number, title, place, None) for number, (title, place) in enumerate(zip(TITLES, PLACES, strict=True), start=1)]
    assert (report["format"], report["summary"]["created"]) == ("xlsx", 4)
    assert report["headers"] == {
        "recognised": ["Name", "Id", "Type", "Description", "Precondition", "Requirements", "Priority", "Test Steps", "Module"],
        "ignored": ["Status", "Test Step Attachment", NO_NAME],
        "unknown": ["Attachments", "Version (qTest)", "Assigned To", "Field: Browser"],
    }
    # Whose export the workbook is, what each of qTest's columns was read as, and what its words for a priority
    # were read as: the same in the request and in the stored record of a background import.
    assert report["mapping_report"]["tool"] == "qTest"
    assert {one["name"]: one["reads_as"] for one in report["mapping_report"]["columns"] if one["reads_as"]} == {
        "Name": "Title", "Id": "External Ref", "Type": "Type", "Description": "Description", "Precondition": "Preconditions",
        "Requirements": "Requirements", "Priority": "Priority", "Test Steps": "Steps JSON", "Module": "Folder path",
    }
    assert {one["value"]: (one["reads_as"], one["rows"]) for one in report["mapping_report"]["values"]
            if one["column"] == "Priority"} == {
        "Urgent": ("critical", 1), "Undecided": ("medium", 1), "Medium": ("medium", 1), "Low": ("low", 1)}

    home = await stored(world, HOME)
    assert (home.external_ref, home.priority, home.status, home.test_type) == ("qtest:TC-7", "critical", "draft", "manual")
    assert (home.description, home.preconditions) == ("The home page opens.\n- signed out\n- signed in", "A browser")
    # The third row of its steps has an expected result and no text: it is left out, and the row says so.
    assert steps_of(home) == [
        ("Go to the shop", "The home page is shown"), ("Choose Sign in", "The sign-in form is shown\nThe basket is kept")]
    assert (await folder_of(world, home), await linked(world, home)) == ("Homepage", ["RQ-7", "RQ-8"])
    # Nobody mapped who the case is assigned to, so nobody owns it: a qTest user is not guessed to be one here.
    assert home.assignee_id is None

    search = await stored(world, SEARCH)
    assert (search.external_ref, search.priority, await folder_of(world, search)) == ("qtest:TC-8", "medium", "Homepage")
    assert steps_of(search) == [("Type 'lamp'", "Lamps are listed")]
    pay = await stored(world, PAY)
    assert (pay.external_ref, pay.priority, await folder_of(world, pay), await linked(world, pay)) == (
        "qtest:TC-12", "medium", "Checkout", ["RQ-9"])
    assert steps_of(pay) == [("Choose Card", "The card form is shown"), ("Pay", "The order is paid")]
    basket = await stored(world, BASKET)
    assert (basket.external_ref, basket.priority, basket.steps or []) == ("qtest:TC-13", "low", [])
    assert await count(world) == 4


async def test_without_folders_and_requirement_links_the_module_is_the_suite(world, monkeypatch):
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        return False if key in ("test_case_folders", "test_case_requirement_traceability") else await real(key, **kwargs)

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    report = await direct(world, w.EXPORT, name=NAME)
    assert "Requirements" in report["headers"]["unknown"] and "Module" in report["headers"]["recognised"]
    home = await stored(world, HOME)
    assert (home.suite_name, home.folder_id) == ("Homepage", None)


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_the_cases_merged_into_one_sheet_are_the_same_cases(world):
    report = await direct(world, w.ONE_SHEET, name=NAME)
    assert (report["mapping_report"]["tool"], report["summary"]["created"]) == ("qTest", 4)
    assert [(row["title"], row["source_file"]) for row in report["rows"]] == list(zip(
        TITLES, ["Test Cases, row 2", "Test Cases, row 5", "Test Cases, row 6", "Test Cases, row 8"], strict=True))
    home = await stored(world, HOME)
    assert steps_of(home) == [
        ("Go to the shop", "The home page is shown"), ("Choose Sign in", "The sign-in form is shown\nThe basket is kept")]
    # One sheet that is no module's names no folder.
    assert (home.external_ref, home.folder_id) == ("qtest:TC-7", None)
    # It is the same cases as the workbook with a sheet for each module: that one adds nothing after it.
    again = await direct(world, w.EXPORT, name=NAME, expected=("duplicate",))
    assert [row["outcome"] for row in again["rows"]] == ["duplicate"] * 4
    assert await count(world) == 4


# ── 3 ────────────────────────────────────────────────────────────────────────


async def test_importing_the_workbook_again_adds_nothing(world):
    await direct(world, w.EXPORT, name=NAME)
    first = await stored(world, HOME)
    again = await direct(world, w.EXPORT, name=NAME, expected=("duplicate",))
    assert [(row["outcome"], row["reasons"]) for row in again["rows"]] == [("duplicate", [v.IMPORT_DUPLICATE_EXISTING])] * 4
    assert again["rows"][0]["duplicate_of"]["case_id"] == str(first.id)

    told = await direct(world, modules(homepage=changed(w.HOMEPAGE, "TC-7", Name="Open the start page")), name=NAME,
                        expected=("duplicate",))
    assert told["rows"][0]["reasons"] == [v.IMPORT_DUPLICATE_TOOL_CASE]
    of = told["rows"][0]["duplicate_of"]
    assert (of["case_id"], of["title"]) == (str(first.id), HOME)
    after = await stored(world, HOME)
    assert (after.version, await count(world)) == (first.version, 4)          # without mode=upsert nothing is updated


# ── 4 ────────────────────────────────────────────────────────────────────────

#: The first case has another name and another priority, and the module has one more case.
LATER = modules(homepage=[
    *changed(w.HOMEPAGE, "TC-7", Name="Open the start page", Priority="Low"),
    *w.case("Sort the products", "TC-20", [("Choose Price", "The cheapest product is first")], Priority="Urgent"),
])


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_a_case_that_was_imported_before_is_updated_by_its_qtest_id(world, background):
    await direct(world, w.EXPORT, name=NAME)
    before = await stored(world, HOME)
    await edit(world, before.id, objective="Written in TestLookup", severity="major")
    before = await stored(world, HOME)

    if background:
        check = await start(world, LATER, name=NAME, mode="upsert")
        assert await work(world) == ["checked"]
        told = [(row["row"], row["outcome"], row["changed_fields"]) for row in await rows(world, check["id"])]
        assert told == [(1, "update", ["priority", "title"]), (2, "unchanged", []), (3, "create", []),
                        (4, "unchanged", []), (5, "unchanged", [])]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        summary = (await read(world, check["id"]))["summary"]
    else:
        summary = (await direct(world, LATER, name=NAME, mode="upsert"))["summary"]
    assert (summary["created"], summary["updated"], summary["unchanged"]) == (1, 1, 3)

    after = await stored(world, "Open the start page")
    assert (after.id, after.version, after.external_ref, after.priority) == (before.id, before.version + 1, "qtest:TC-7", "low")
    # What the file has no column for is the test case's own; what it has a column for is the file's.
    assert (after.objective, after.severity) == ("Written in TestLookup", "major")
    assert (after.description, after.preconditions, after.folder_id, steps_of(after)) == (
        before.description, before.preconditions, before.folder_id, steps_of(before))
    new = await stored(world, "Sort the products")
    assert (new.external_ref, new.priority, steps_of(new), await folder_of(world, new)) == (
        "qtest:TC-20", "critical", [("Choose Price", "The cheapest product is first")], "Homepage")
    assert await count(world) == 5


async def test_a_step_that_was_changed_in_qtest_changes_the_steps(world):
    await direct(world, w.EXPORT, name=NAME)
    later = [list(row) for row in w.CHECKOUT]
    later[1][w.STEP + 2] = "The order is paid, and a receipt is sent"
    done = await direct(world, modules(checkout=later), name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [("updated", ["steps"])]
    assert steps_of(await stored(world, PAY)) == [
        ("Choose Card", "The card form is shown"), ("Pay", "The order is paid, and a receipt is sent")]


async def test_a_case_that_was_moved_to_another_module_moves(world):
    await direct(world, w.EXPORT, name=NAME)
    search = [row for row in w.HOMEPAGE if row[1] == "TC-8"]
    moved = modules(homepage=[row for row in w.HOMEPAGE if row[1] != "TC-8"], checkout=[*w.CHECKOUT, *search])
    done = await direct(world, moved, name=NAME, mode="upsert")
    assert [(row["title"], row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [
        (SEARCH, "updated", ["folder_path"])]
    assert await folder_of(world, await stored(world, SEARCH)) == "Checkout"


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_qtests_columns_and_words_are_mapped_as_those_of_any_file(world):
    owned = modules(homepage=changed(w.HOMEPAGE, "TC-7", Assigned_To=world.tess.username))
    mapping = {"columns": {"Assigned To": "Owner", "Version (qTest)": "Objective", "Description": None},
               "values": {"Priority": {"Urgent": "high", "Low": "medium"}}}
    done = await direct(world, owned, name=NAME, mapping=mapping)
    told = {one["name"]: (one["state"], one["reads_as"]) for one in done["mapping_report"]["columns"]}
    assert (told["Assigned To"], told["Version (qTest)"], told["Description"]) == (
        ("mapped", "Owner"), ("mapped", "Objective"), ("left_out", None))
    words = {one["value"]: (one["reads_as"], one["mapped"]) for one in done["mapping_report"]["values"] if one["column"] == "Priority"}
    assert (words["Urgent"], words["Low"], words["Undecided"]) == (("high", True), ("medium", True), ("medium", False))
    home = await stored(world, HOME)
    assert (home.assignee_id, home.objective, home.description, home.priority) == (world.tess.id, "1.0", None, "high")
    assert (await stored(world, BASKET)).priority == "medium"               # the mapping wins over qTest's own word


async def test_somebody_who_is_no_testlookup_user_is_a_warning_and_not_a_refusal(world):
    done = await direct(world, w.EXPORT, name=NAME, mapping={"columns": {"Assigned To": "Owner"}})
    assert done["summary"]["created"] == 4
    assert any("mira" in warning for warning in done["rows"][0]["warnings"])
    assert done["rows"][1]["warnings"] == [NEW]                             # a case that is assigned to nobody
    assert (await stored(world, HOME)).assignee_id is None


async def test_a_field_of_the_qtest_project_fills_the_custom_field_of_that_name(world):
    await call(world, "POST", "/case-fields", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Browser", "type": "single_choice", "options": ["Chrome", "Firefox"],
    })
    done = await direct(world, w.EXPORT, name=NAME)
    assert "Field: Browser" in done["headers"]["recognised"] and "Field: Browser" not in done["headers"]["unknown"]
    assert [list(((await stored(world, title)).custom_fields or {}).values()) for title in (HOME, PAY, SEARCH)] == [
        ["Chrome"], ["Firefox"], []]


async def test_a_status_of_qtest_is_not_a_status_of_a_test_case_even_for_an_administrator(world):
    done = await direct(world, w.EXPORT, name=NAME, by=world.admin, apply_status="true")
    assert "Status" in done["headers"]["recognised"]
    for row, value in zip(done["rows"], ("New", "New", "Baselined", "New"), strict=True):
        assert v.IMPORT_WARN_STATUS_UNKNOWN.format(value=value) in row["warnings"]
        assert v.IMPORT_WARN_STATUS.format(value=value) not in row["warnings"]
    assert [(await stored(world, title)).status for title in TITLES] == ["draft"] * 4


# ── 6 ────────────────────────────────────────────────────────────────────────


def spreadsheet(header: Sequence[str], *cases: Sequence[Any]) -> bytes:
    return w.book({"Sheet1": [list(header), *cases]})


async def test_a_spreadsheet_of_test_cases_stays_a_spreadsheet(world):
    """Its columns are TestLookup's: nothing in it says qTest, so nothing of it is read as qTest's."""
    plain = spreadsheet(["Title", "Priority", "Steps", "External Ref"], ["Pay an order", "high", "Open the basket", "alm:7781"],
                        ["Refund an order", "low", "Open the order", ""])
    report = await direct(world, plain, name="cases.xlsx")
    assert (report["mapping_report"]["tool"], report["format"], report["summary"]["created"]) == (None, "xlsx", 2)
    assert [(row["row"], row["source_file"]) for row in report["rows"]] == [(2, None), (3, None)]
    # A reference is stored as the file has it: no tool's name is put before it.
    assert (await stored(world, "Pay an order")).external_ref == "alm:7781"

    # A workbook with a Name column and no mark of qTest has no title column: it is asked to be mapped.
    named = spreadsheet(["Name", "Priority"], ["Pay an order twice", "high"])
    refused = await call(world, "POST", "/cases/import", expect=422, files={"file": ("names.xlsx", named)},
                         params={"project_id": str(world.project.id), "dry_run": "true"})
    assert refused["detail"]["message"] == v.IMPORT_NO_TITLE_COLUMN
    assert refused["detail"]["mapping_report"].get("tool") is None
    assert [one["name"] for one in refused["detail"]["mapping_report"]["columns"]] == ["Name", "Priority"]
    assert await count(world) == 2


async def test_an_xls_workbook_is_refused_with_what_to_do(world):
    """qTest can export the older format too: it is not read, and the refusal says how to get one that is."""
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    for route in ("/cases/import", "/case-imports"):
        answer = await call(world, "POST", route, params=params, files={"file": ("Test Cases.xls", b"\xd0\xcf\x11\xe0")}, expect=400)
        assert answer["detail"] == v.IMPORT_XLS
    assert (world.store.objects, world.task.sent, await count(world)) == ({}, [], 0)


async def test_the_zip_that_qtest_downloads_says_to_unzip_it(world):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(NAME, w.EXPORT)
    answer = await call(world, "POST", "/cases/import", expect=422, files={"file": ("qTest-export.zip", packed.getvalue())},
                        params={"project_id": str(world.project.id), "dry_run": "true"})
    assert answer["detail"] == v.IMPORT_ARCHIVE_UNZIP_FIRST
    # In the background the file is read by the worker: the import ends as failed with the same sentence.
    check = await start(world, packed.getvalue(), name="qTest-export.zip")
    assert await work(world) == ["failed"]
    assert v.IMPORT_ARCHIVE_UNZIP_FIRST in (await read(world, check["id"]))["error"]
    assert (world.store.objects, await count(world)) == ({}, 0)


def far_cell_workbook() -> bytes:
    """Four cases, and a formatted cell in the last column of row after row below them."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "MD-2 Homepage"
    for row in [w.COLUMNS, *w.HOMEPAGE]:
        sheet.append(list(row))
    for row in range(10, 10 + 2 * reader.DIRECT.rows + 2):
        sheet.cell(row=row, column=reader.XLSX_LAST_COLUMN, value=" ")
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


async def test_a_workbook_with_far_more_cells_than_its_cases_fill_is_refused_with_what_to_do(world):
    sparse = far_cell_workbook()
    assert len(sparse) < 1_000_000                            # it is a small file: only its cells are many
    answer = await call(world, "POST", "/cases/import", expect=422, files={"file": (NAME, sparse)},
                        params={"project_id": str(world.project.id), "dry_run": "true"})
    assert answer["detail"] == v.IMPORT_XLSX_TOO_SPARSE
    assert await count(world) == 0


# ── 7 ────────────────────────────────────────────────────────────────────────


async def test_a_qtest_import_is_undone(world):
    done = await imported(world, w.EXPORT, name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, done["id"]))["undo"]["deprecated"] == 4
    undone = await stored(world, HOME)
    assert (undone.status, undone.external_ref) == ("deprecated", None)
    # The IDs are free again: the same workbook is imported as new, and does not bring the undone cases back.
    again = await direct(world, w.EXPORT, name=NAME, mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["created"] * 4
