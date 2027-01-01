"""TM-1 I5 against real PostgreSQL: importing a TestRail XML export.

1. Every case of the export becomes a test case, in the request and in the background: its sections are its
   folder, its TestRail ID its reference, its references its requirement links.
2. Importing the export again adds nothing, and says which cases were there.
3. With ``mode=upsert`` a case that was imported before is updated by its TestRail ID, without an ID or a
   Version in the file. What the file has no column for stays on the test case. A text that starts with a
   quoted sign (``'+'``) is kept as TestRail has it.
4. TestRail's own columns are mapped as those of any file: an owner, a priority given as a number, a field
   of the TestRail project.
5. What is no TestRail export is refused, in the background before a row or a file is stored.
6. A TestRail import is undone as any other.
7. Migration 0322 can be taken back while such an import is stored, and applied again.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.core import test_library_vocab as v
from app.models.postgres import TestCaseFolder as Folder, TestCaseImport as ImportRecord
from app.services import feature_flags
from tests.integration.import_job_world import count, direct, import_world, imported, read, rows, start, stored, work
from tests.integration.plan_run_world import call, edit

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BACKEND = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND / "migrations/versions/0322_test_case_import_xml.py"
FIXTURES = BACKEND / "tests/fixtures/testrail"
#: As TestRail writes it: the lines of its export end in CR LF.
EXPORT = (FIXTURES / "export.xml").read_bytes().replace(b"\n", b"\r\n")
DOCUMENTED = (FIXTURES / "import_format.xml").read_bytes()
NAME = "master.xml"
FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability")
SIGN_IN = "Sign in with an account from the company directory"
JUNIT = b'<?xml version="1.0"?><testsuites><testsuite name="s" tests="1"><testcase name="t"/></testsuite></testsuites>'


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


async def imports(world) -> int:
    async with world.factory() as db:
        return int(await db.scalar(
            select(func.count()).select_from(ImportRecord).where(ImportRecord.project_id == world.project.id)) or 0)


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_every_case_of_an_export_becomes_a_test_case(world, background):
    if background:
        check = await start(world, EXPORT, name=NAME)
        assert list(world.store.types.values()) == ["application/xml"]
        assert await work(world) == ["checked"]
        assert [(row["row"], row["outcome"]) for row in await rows(world, check["id"])] == [(n, "create") for n in range(1, 7)]
        assert (await read(world, check["id"]))["new_folders"] == [
            "Administration", "Administration/Users & Roles", "Administration/Users & Roles/Groups",
            "Administration/Users & Roles/Permissions", "Prerequisites"]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        report = await read(world, check["id"])
        assert world.store.objects == {}                       # the stored file goes with the end of the import
    else:
        report = await direct(world, EXPORT, name=NAME)
    assert (report["format"], report["summary"]["created"]) == ("xml", 6)
    assert report["headers"] == {
        "recognised": ["TestRail ID", "Title", "Section", "Suite", "Type", "Priority", "References", "Mission", "Goals"],
        "ignored": [], "unknown": ["Template", "Assigned To", "Estimate", "Field: Automation Type"],
    }
    assert {one["name"]: one["reads_as"] for one in report["mapping_report"]["columns"] if one["reads_as"]} == {
        "TestRail ID": "External Ref", "Title": "Title", "Section": "Folder path", "Suite": "Suite", "Type": "Type",
        "Priority": "Priority", "References": "Requirements", "Mission": "Objective", "Goals": "Description",
    }

    first = await stored(world, SIGN_IN)
    assert (first.external_ref, first.suite_name, first.priority, first.test_type, first.status) == (
        "testrail:C3863", "Master", "medium", "other", "draft")
    assert first.objective.startswith("Find out how the sign-in page treats") and "<angle brackets>" in first.objective
    assert first.description.endswith("1. Sign in\n2. Sign out") and "\r" not in first.description
    assert (await folder_of(world, first), await linked(world, first)) == ("Administration", ["DH-22"])

    shared = await stored(world, "An editor can share a document with a group")
    assert (shared.external_ref, shared.priority, shared.test_type) == ("testrail:C3853", "critical", "security")
    assert await folder_of(world, shared) == "Administration/Users & Roles/Permissions"
    assert await linked(world, shared) == ["DH-28", "DH-44"]
    listed = await stored(world, "A group with no members is listed")
    assert (listed.test_type, listed.priority, await folder_of(world, listed)) == (
        "smoke and sanity", "high", "Administration/Users & Roles/Groups")
    bare = await stored(world, "A viewer cannot change the margins of a shared document")
    assert (bare.steps or [], bare.objective, bare.description, await linked(world, bare)) == ([], None, None, [])
    assert await count(world) == 6


async def test_without_folders_the_sections_are_the_suite(world, monkeypatch):
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        return False if key == "test_case_folders" else await real(key, **kwargs)

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    report = await direct(world, EXPORT, name=NAME)
    assert "Suite" in report["headers"]["unknown"] and "Section" in report["headers"]["recognised"]
    listed = await stored(world, "A group with no members is listed")
    assert (listed.suite_name, listed.folder_id) == ("Administration/Users & Roles/Groups", None)


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_importing_the_export_again_adds_nothing(world):
    await direct(world, EXPORT, name=NAME)
    first = await stored(world, SIGN_IN)
    again = await direct(world, EXPORT, name=NAME, expected=("duplicate",))
    assert [(row["outcome"], row["reasons"]) for row in again["rows"]] == [("duplicate", [v.IMPORT_DUPLICATE_EXISTING])] * 6
    assert again["rows"][0]["duplicate_of"]["case_id"] == str(first.id)

    renamed = EXPORT.replace(SIGN_IN.encode(), b"Sign in with a directory account")
    told = await direct(world, renamed, name=NAME, expected=("duplicate",))
    assert told["rows"][0]["reasons"] == [v.IMPORT_DUPLICATE_TOOL_CASE]
    of = told["rows"][0]["duplicate_of"]
    assert (of["case_id"], of["title"]) == (str(first.id), SIGN_IN)
    after = await stored(world, SIGN_IN)
    assert (after.version, await count(world)) == (first.version, 6)          # without mode=upsert nothing is updated


# ── 3 ────────────────────────────────────────────────────────────────────────

NEW_CASE = (b"<case><id>C3999</id><title>The installer keeps the settings of the last version</title>"
            b"<type>Regression</type><priority>High</priority><custom>"
            b"<steps_separated><step><index>1</index><content>Run the installer</content>"
            b"<expected>It finds the old version</expected></step></steps_separated></custom></case>")
#: The first case has another title and another priority (the only one with an ``<assignedto>`` after it).
LATER = (EXPORT.replace(SIGN_IN.encode(), b"Sign in with a directory account")
         .replace(b"<priority>Medium</priority>\r\n\t\t\t\t\t\t\t\t<assignedto>", b"<priority>High</priority>\r\n\t\t\t\t\t\t\t\t<assignedto>"))


def with_new_case(content: bytes) -> bytes:
    """The export with one more case, put before the last one's ``<case>``."""
    last = content.rindex(b"<case>")
    return content[:last] + NEW_CASE + content[last:]


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_a_case_that_was_imported_before_is_updated_by_its_testrail_id(world, background):
    await direct(world, EXPORT, name=NAME)
    before = await stored(world, SIGN_IN)
    await edit(world, before.id, tags=["kept"], preconditions="Written in TestLookup", feature_area="Accounts")
    before = await stored(world, SIGN_IN)
    later = with_new_case(LATER)
    assert later.count(b"<case>") == 7 and b"<priority>High</priority>\r\n\t\t\t\t\t\t\t\t<assignedto>" in later

    if background:
        check = await start(world, later, name=NAME, mode="upsert")
        assert await work(world) == ["checked"]
        told = [(row["row"], row["outcome"], row["changed_fields"]) for row in await rows(world, check["id"])]
        assert told == [(1, "update", ["priority", "title"]), *[(n, "unchanged", []) for n in range(2, 6)],
                        (6, "create", []), (7, "unchanged", [])]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        summary = (await read(world, check["id"]))["summary"]
    else:
        summary = (await direct(world, later, name=NAME, mode="upsert"))["summary"]
    assert (summary["created"], summary["updated"], summary["unchanged"]) == (1, 1, 5)

    after = await stored(world, "Sign in with a directory account")
    assert (after.id, after.version, after.external_ref, after.priority) == (
        before.id, before.version + 1, "testrail:C3863", "high")
    # What the file has no column for is the test case's own.
    assert (after.tags, after.preconditions, after.feature_area) == (["kept"], "Written in TestLookup", "Accounts")
    assert (after.objective, after.description, after.folder_id) == (before.objective, before.description, before.folder_id)
    async with world.factory() as db:
        said = await db.scalar(text(
            "select change_summary from test_case_versions where test_case_id = :id order by version desc limit 1"
        ), {"id": after.id})
    assert said == f"Imported from {NAME} (row 1)"
    new = await stored(world, "The installer keeps the settings of the last version")
    assert (new.external_ref, new.test_type, await folder_of(world, new)) == ("testrail:C3999", "regression", "Prerequisites")
    assert [(step["action"], step["expected_result"]) for step in new.steps] == [("Run the installer", "It finds the old version")]
    assert await count(world) == 7


async def test_an_update_applies_steps_with_their_expected_results(world):
    await direct(world, with_new_case(EXPORT), name=NAME)
    changed = with_new_case(EXPORT).replace(b"It finds the old version", b"It offers to keep the settings")
    done = await direct(world, changed, name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [("updated", ["steps"])]
    new = await stored(world, "The installer keeps the settings of the last version")
    assert [(step["action"], step["expected_result"]) for step in new.steps] == [("Run the installer", "It offers to keep the settings")]


async def test_a_section_that_was_renamed_in_testrail_moves_the_case(world):
    await direct(world, EXPORT, name=NAME)
    moved = EXPORT.replace(b"<name>Groups</name>", b"<name>Teams</name>")
    done = await direct(world, moved, name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [
        ("updated", ["folder_path"])]
    assert await folder_of(world, await stored(world, "A group with no members is listed")) == "Administration/Users & Roles/Teams"


async def test_a_text_that_starts_with_a_quoted_sign_is_kept_as_testrail_has_it(world):
    """An export of TestLookup writes ``'`` before a sign a spreadsheet would compute. TestRail does not, so its ``'`` stays."""
    listed = b"<title>A group with no members is listed</title>"
    assert EXPORT.count(listed) == 1
    title = "'+' adds a member to a group"
    quoted = EXPORT.replace(listed, f"<title>{title}</title>".encode())
    await direct(world, quoted, name=NAME)
    assert (await stored(world, title)).title == title
    again = await direct(world, quoted, name=NAME, mode="upsert", expected=("unchanged",))
    assert [row["outcome"] for row in again["rows"]] == ["unchanged"] * 6


async def test_a_retired_case_is_not_brought_back_by_its_testrail_id(world):
    await direct(world, EXPORT, name=NAME)
    first = await stored(world, SIGN_IN)
    async with world.factory() as db:
        await db.execute(text("update managed_test_cases set status = 'deprecated' where id = :id"), {"id": first.id})
        await db.commit()
    dry = await direct(world, LATER, name=NAME, mode="upsert", dry_run="true", expected=("invalid", "unchanged"))
    assert dry["rows"][0]["reasons"] == [v.IMPORT_ROW_RETIRED.format(status="deprecated")]
    assert [row["outcome"] for row in dry["rows"][1:]] == ["unchanged"] * 5


# ── 4 ────────────────────────────────────────────────────────────────────────


async def test_testrails_columns_are_mapped_as_those_of_any_file(world):
    owned = EXPORT.replace(b"<assignedto>Dana</assignedto>", f"<assignedto>{world.tess.username}</assignedto>".encode())
    mapping = {"columns": {"Assigned To": "Owner", "Estimate": "Test Data", "Mission": None}}
    done = await direct(world, owned, name=NAME, mapping=mapping)
    told = {one["name"]: (one["state"], one["reads_as"]) for one in done["mapping_report"]["columns"]}
    assert (told["Assigned To"], told["Estimate"], told["Mission"]) == (("mapped", "Owner"), ("mapped", "Test Data"), ("left_out", None))
    first = await stored(world, SIGN_IN)
    assert (first.assignee_id, first.test_data, first.objective) == (world.tess.id, "600", None)


async def test_a_priority_given_as_a_number_needs_the_mapping(world):
    dry = await direct(world, DOCUMENTED, name="cases.xml", dry_run="true", expected=("invalid", "create"))
    assert [(row["outcome"], row["reasons"]) for row in dry["rows"]] == [
        ("invalid", [v.IMPORT_ROW_PRIORITY]), ("create", []), ("invalid", [v.IMPORT_ROW_PRIORITY])]
    assert {(one["column"], one["value"]): one["reads_as"] for one in dry["mapping_report"]["values"]} == {
        ("Priority", "2"): None, ("Priority", "4"): None, ("Type", "Usability"): "usability", ("Type", "Regression"): "regression"}
    assert dry["headers"]["ignored"] == ["Section descriptions"]

    mapping = {"values": {"Priority": {"2": "medium", "4": "critical"}}}
    done = await direct(world, DOCUMENTED, name="cases.xml", mapping=mapping)
    assert done["summary"]["created"] == 3
    saved = await stored(world, "Pay with a saved card")
    assert (saved.priority, saved.external_ref, saved.preconditions) == ("medium", None, "A basket with one item.\nA saved card.")
    assert [(step["action"], step["expected_result"]) for step in saved.steps] == [
        ("Open the basket", "The basket lists one item"), ("Choose the saved card\nand confirm", "The order is paid"),
        ("Open the receipt", ""),
    ]
    assert (await folder_of(world, saved), await linked(world, saved)) == ("Checkout", ["REQ-1", "REQ-2"])
    new = await stored(world, "Pay with a new card")
    assert ([step["action"] for step in new.steps], new.expected_result) == (["Open the basket", "Enter the card", "Confirm"], "The order is paid")
    assert await folder_of(world, await stored(world, "Refund a paid order")) == "Checkout/Refunds - returns"


async def test_a_field_of_the_testrail_project_fills_the_custom_field_of_that_name(world):
    await call(world, "POST", "/case-fields", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Automation type", "type": "single_choice",
        "options": ["None", "Cypress", "Ranorex"],
    })
    done = await direct(world, EXPORT, name=NAME)
    assert "Field: Automation Type" in done["headers"]["recognised"]
    assert [next(iter((await stored(world, title)).custom_fields.values())) for title in (
        SIGN_IN, "An editor can share a document with a group", "A new user gets the default role")] == ["Cypress", "Ranorex", "None"]


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_an_xml_file_that_is_no_testrail_export_is_refused(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    for content, sentence in (
        (JUNIT, v.IMPORT_XML_UNKNOWN), (b"Title,Steps\nPay,Open\n", v.IMPORT_XML_UNREADABLE),
        (EXPORT[:-40], v.IMPORT_XML_UNREADABLE), (b"<suite><name>Empty</name><sections/></suite>", v.IMPORT_XML_NO_CASE),
    ):
        answer = await call(world, "POST", "/cases/import", params=params, files={"file": ("report.xml", content)}, expect=422)
        assert answer["detail"] == sentence
    assert await count(world) == 0


async def test_in_the_background_it_is_refused_before_a_row_or_a_file_is_stored(world):
    refused = await start(world, JUNIT, name="report.xml", expect=422)
    assert refused["detail"] == v.IMPORT_XML_UNKNOWN
    assert (await imports(world), world.store.objects, world.task.sent) == (0, {}, [])

    # A file whose start is a TestRail export and whose end is missing is found when it is read.
    check = await start(world, EXPORT[:-40], name=NAME)
    assert await work(world) == ["failed"]
    failed = await read(world, check["id"])
    assert failed["status"] == "failed" and v.IMPORT_XML_UNREADABLE in failed["error"]
    assert world.store.objects == {} and await count(world) == 0


# ── 6 ────────────────────────────────────────────────────────────────────────


async def test_a_testrail_import_is_undone(world):
    done = await imported(world, EXPORT, name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, done["id"]))["undo"]["deprecated"] == 6
    undone = await stored(world, SIGN_IN)
    assert (undone.status, undone.external_ref) == ("deprecated", None)
    # The TestRail IDs are free again: the same export is imported as new, and does not bring the undone cases back.
    again = await direct(world, EXPORT, name=NAME, mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["created"] * 6
    async with world.factory() as db:
        kept = (await db.execute(text(
            "select status, count(*) from managed_test_cases where project_id = :p group by status order by status"
        ), {"p": world.project.id})).all()
    assert [tuple(row) for row in kept] == [("deprecated", 6), ("draft", 6)]


# ── 7 ────────────────────────────────────────────────────────────────────────


async def test_the_migration_is_taken_back_with_such_an_import_stored_and_applied_again(world):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0322_pg", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    done = await direct(world, EXPORT, name=NAME)

    async with world.factory() as db:                          # one transaction, never committed: others use the table
        conn = await db.connection()

        def step(name: str):
            def run(sync_conn) -> None:
                module.op = Operations(MigrationContext.configure(sync_conn))
                getattr(module, name)()
            return run

        async def allowed() -> str:
            return await db.scalar(text("select pg_get_constraintdef(oid) from pg_constraint where conname = 'ck_tci_format'"))

        before = await allowed()
        assert "'xml'" in before and "'gherkin'" in before
        await conn.run_sync(step("downgrade"))
        assert "'xml'" not in await allowed() and "'gherkin'" in await allowed()
        kept = await db.scalar(text("select format from test_case_imports where project_id = :p"), {"p": world.project.id})
        assert kept == "csv"                                   # the import is still listed, and can still be undone
        await conn.run_sync(step("upgrade"))
        assert await allowed() == before
        await db.rollback()
    assert done["summary"]["created"] == 6
    async with world.factory() as db:
        assert await db.scalar(text("select format from test_case_imports where project_id = :p"), {"p": world.project.id}) == "xml"
