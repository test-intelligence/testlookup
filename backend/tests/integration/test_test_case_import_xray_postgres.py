"""TM-1 I5 against real PostgreSQL: importing Jira's XML export of Xray's tests.

1. Every test of the export becomes a test case, in the request and in the background: its Jira key is its
   reference, its path in the test repository its folder, its labels its tags, the issues it tests its
   requirement links, its manual steps its steps, Jira's priority ``Highest`` a critical one. The issues of
   the file that are no tests are left out, and the answer says so and whose export the file is.
2. Importing the export again adds nothing, and says which cases were there.
3. With ``mode=upsert`` a case that was imported before is updated by its key, without an ID or a Version in
   the file. What the file has no column for stays on the test case.
4. Jira's own columns and words are mapped as those of any file: the assignee, a priority, a field of the
   project. A status of Jira is no status of a test case: it is never applied, and the row says so.
5. A step text that is not XML is read as it is written. An ``<rss>`` that is no export of issues is refused,
   in the request at once and in the background before anything is stored.
6. An import of Xray's tests is undone as any other.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core import test_library_vocab as v
from app.models.postgres import TestCaseFolder as Folder, TestCaseImport as ImportRecord
from app.services import feature_flags
from tests.integration.import_job_world import count, direct, import_world, imported, read, rows, start, stored, work
from tests.integration.plan_run_world import call, edit

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures/xray"
EXPORT = (FIXTURES / "export.xml").read_bytes()
NOT_XML = (FIXTURES / "steps_not_xml.xml").read_bytes()
NAME = "SearchRequest.xml"
FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability")
RETURN, LATE, REFUND = "Return an order", "A return after 30 days is refused", "The refund reaches the card"
#: What each row of the export says beside its outcome: Jira's status, which is not applied, and what a step lacks.
TO_DO, DONE = (v.IMPORT_WARN_STATUS.format(value=value) for value in ("To Do", "Done"))
WARNINGS = [[TO_DO], [DONE], [TO_DO, v.IMPORT_TOOL_PICTURE, v.IMPORT_TOOL_NO_STEP_TEXT]]
NOT_TESTS = "Issues that are not tests: 3 (Pre-Condition, Test Set, Story)"
FEED = b'<?xml version="1.0"?><rss version="2.0"><channel><title>Shop news</title><item><title>Sale</title></item></channel></rss>'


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


def steps_of(case) -> list[tuple[str, str]]:
    return [(step["action"], step["expected_result"]) for step in case.steps or []]


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_every_test_of_an_export_becomes_a_test_case(world, background):
    if background:
        check = await start(world, EXPORT, name=NAME)
        assert list(world.store.types.values()) == ["application/xml"]
        assert await work(world) == ["checked"]
        told = await rows(world, check["id"])
        assert [(row["row"], row["outcome"]) for row in told] == [(n, "create") for n in range(1, 4)]
        assert [row["warnings"] for row in told] == WARNINGS
        assert (await read(world, check["id"]))["new_folders"] == ["Orders", "Orders/Returns"]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        report = await read(world, check["id"])
        assert world.store.objects == {}                       # the stored file goes with the end of the import
    else:
        report = await direct(world, EXPORT, name=NAME)
        assert [row["warnings"] for row in report["rows"]] == WARNINGS
    assert (report["format"], report["summary"]["created"]) == ("xml", 3)
    assert report["headers"] == {
        "recognised": ["Key", "Summary", "Test Repository Path", "Priority", "Test Type", "Component", "Labels", "Coverage",
                       "Description", "Steps", "Test Data"],
        "ignored": ["Status", "Votes and watchers", "Time tracking", "Comments", "Attachments", NOT_TESTS],
        "unknown": ["Issue Type", "Links", "Environment", "Affects Version", "Fix Version", "Assignee", "Reporter", "Resolution",
                    "Created", "Updated", "Link", "Field: Automation", "Field: Browsers", "Field: Rank",
                    "Field: Cucumber Test Type"],
    }
    # Whose export the file is, what each of Jira's columns was read as, and what its word for a priority was
    # read as: the same in the request and in the stored record of a background import.
    assert report["mapping_report"]["tool"] == "Xray"
    assert {one["name"]: one["reads_as"] for one in report["mapping_report"]["columns"] if one["reads_as"]} == {
        "Key": "External Ref", "Summary": "Title", "Test Repository Path": "Folder path", "Priority": "Priority",
        "Test Type": "Type", "Component": "Feature Area", "Labels": "Tags", "Coverage": "Requirements",
        "Description": "Description", "Steps": "Steps JSON", "Test Data": "Test Data",
    }
    assert {one["value"]: (one["reads_as"], one["rows"]) for one in report["mapping_report"]["values"]
            if one["column"] == "Priority"} == {"Highest": ("critical", 1), "Medium": ("medium", 1), "Low": ("low", 1)}

    returned = await stored(world, RETURN)
    assert (returned.external_ref, returned.priority, returned.status, returned.test_type, returned.feature_area, returned.tags) == (
        "jira:SHOP-12", "critical", "draft", "manual", "Orders, Payments", ["returns", "smoke"])
    assert returned.description == "A customer returns an order within 30 days.\n- paid by card\n- paid by voucher"
    assert steps_of(returned) == [
        ("Open the order", "The order is shown"), ("Choose Return and confirm", 'The order reads "Return requested"'),
        ("Print the label", ""),
    ]
    assert returned.test_data == "Step 2: reason: too small\nStep 3:\nprinter: A4\ntray: 2"
    # What the test is linked to as testing is what it covers; any other link of the issue is not a requirement.
    assert (await folder_of(world, returned), await linked(world, returned)) == ("Orders/Returns", ["SHOP-3", "SHOP-4"])
    # Nobody mapped the assignee, so nobody owns the case: a Jira user is not guessed to be a TestLookup user.
    assert returned.assignee_id is None

    late = await stored(world, LATE)
    assert (late.external_ref, late.priority, late.test_type, late.folder_id) == ("jira:SHOP-13", "medium", "cucumber", None)
    assert [action for action, _expected in steps_of(late)] == [
        "Given an order delivered 31 days ago", "When the customer asks to return it", "Then the return is refused"]
    refund = await stored(world, REFUND)
    assert (refund.external_ref, refund.priority, steps_of(refund)) == (
        "jira:SHOP-14", "low", [("Refund the order", "The card is credited")])
    # The precondition, the test set and the story of the file are no test cases.
    assert await count(world) == 3


async def test_without_folders_and_requirement_links_the_path_is_the_suite(world, monkeypatch):
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        return False if key in ("test_case_folders", "test_case_requirement_traceability") else await real(key, **kwargs)

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    report = await direct(world, EXPORT, name=NAME)
    assert "Coverage" in report["headers"]["unknown"] and "Test Repository Path" in report["headers"]["recognised"]
    returned = await stored(world, RETURN)
    assert (returned.suite_name, returned.folder_id) == ("Orders/Returns", None)


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_importing_the_export_again_adds_nothing(world):
    await direct(world, EXPORT, name=NAME)
    first = await stored(world, RETURN)
    again = await direct(world, EXPORT, name=NAME, expected=("duplicate",))
    assert [(row["outcome"], row["reasons"]) for row in again["rows"]] == [("duplicate", [v.IMPORT_DUPLICATE_EXISTING])] * 3
    assert again["rows"][0]["duplicate_of"]["case_id"] == str(first.id)

    renamed = EXPORT.replace(f"<summary>{RETURN}</summary>".encode(), b"<summary>Send an order back</summary>")
    assert renamed != EXPORT
    told = await direct(world, renamed, name=NAME, expected=("duplicate",))
    assert told["rows"][0]["reasons"] == [v.IMPORT_DUPLICATE_TOOL_CASE]
    of = told["rows"][0]["duplicate_of"]
    assert (of["case_id"], of["title"]) == (str(first.id), RETURN)
    after = await stored(world, RETURN)
    assert (after.version, await count(world)) == (first.version, 3)          # without mode=upsert nothing is updated


# ── 3 ────────────────────────────────────────────────────────────────────────

NEW_TEST = (b'<item><title>[SHOP-19] Exchange an order</title><key id="10119">SHOP-19</key><summary>Exchange an order</summary>'
            b'<type id="10100">Test</type><priority id="2">Major</priority><status id="10000">To Do</status></item>')
#: The first test has another summary and another priority (it is the only one with the priority Highest).
LATER = (EXPORT.replace(f"<summary>{RETURN}</summary>".encode(), b"<summary>Send an order back</summary>")
         .replace(b">Highest</priority>", b">Minor</priority>"))


def with_new_test(content: bytes) -> bytes:
    """The export with one more test, put before the first issue of it."""
    first = content.index(b"<item>")
    return content[:first] + NEW_TEST + content[first:]


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_a_test_that_was_imported_before_is_updated_by_its_key(world, background):
    await direct(world, EXPORT, name=NAME)
    before = await stored(world, RETURN)
    await edit(world, before.id, objective="Written in TestLookup", severity="major")
    before = await stored(world, RETURN)
    later = with_new_test(LATER)
    assert later.count(b"<item>") == EXPORT.count(b"<item>") + 1 and b"Highest" not in later

    if background:
        check = await start(world, later, name=NAME, mode="upsert")
        assert await work(world) == ["checked"]
        told = [(row["row"], row["outcome"], row["changed_fields"]) for row in await rows(world, check["id"])]
        assert told == [(1, "create", []), (2, "update", ["priority", "title"]), (3, "unchanged", []), (4, "unchanged", [])]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        summary = (await read(world, check["id"]))["summary"]
    else:
        summary = (await direct(world, later, name=NAME, mode="upsert"))["summary"]
    assert (summary["created"], summary["updated"], summary["unchanged"]) == (1, 1, 2)

    after = await stored(world, "Send an order back")
    assert (after.id, after.version, after.external_ref, after.priority) == (before.id, before.version + 1, "jira:SHOP-12", "low")
    # What the file has no column for is the test case's own; what it has a column for is the file's.
    assert (after.objective, after.severity) == ("Written in TestLookup", "major")
    assert (after.tags, after.feature_area, after.folder_id, after.description) == (
        ["returns", "smoke"], "Orders, Payments", before.folder_id, before.description)
    new = await stored(world, "Exchange an order")
    assert (new.external_ref, new.priority, new.steps or []) == ("jira:SHOP-19", "high", [])
    assert await count(world) == 4


async def test_a_step_that_was_changed_in_xray_changes_the_steps(world):
    await direct(world, EXPORT, name=NAME)
    changed = EXPORT.replace(b"The order is shown", b"The order and its items are shown")
    assert changed != EXPORT
    done = await direct(world, changed, name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [("updated", ["steps"])]
    assert steps_of(await stored(world, RETURN))[0] == ("Open the order", "The order and its items are shown")


# ── 4 ────────────────────────────────────────────────────────────────────────


async def test_jiras_columns_and_words_are_mapped_as_those_of_any_file(world):
    # Who an issue is assigned to is read by the username: that, or an address, is what an owner is found by.
    owned = EXPORT.replace(b'<assignee username="mira">Mira Okafor</assignee>',
                           f'<assignee username="{world.tess.username}">Tess Example</assignee>'.encode())
    assert owned != EXPORT
    mapping = {"columns": {"Assignee": "Owner", "Environment": "Preconditions", "Description": None},
               "values": {"Priority": {"Highest": "high", "Low": "medium"}}}
    done = await direct(world, owned, name=NAME, mapping=mapping)
    told = {one["name"]: (one["state"], one["reads_as"]) for one in done["mapping_report"]["columns"]}
    assert (told["Assignee"], told["Environment"], told["Description"]) == (
        ("mapped", "Owner"), ("mapped", "Preconditions"), ("left_out", None))
    words = {one["value"]: (one["reads_as"], one["mapped"]) for one in done["mapping_report"]["values"] if one["column"] == "Priority"}
    assert (words["Highest"], words["Low"], words["Medium"]) == (("high", True), ("medium", True), ("medium", False))
    returned = await stored(world, RETURN)
    assert (returned.assignee_id, returned.description, returned.priority) == (world.tess.id, None, "high")
    assert returned.preconditions
    assert (await stored(world, REFUND)).priority == "medium"               # the mapping wins over Jira's own word


async def test_an_assignee_who_is_no_testlookup_user_is_a_warning_and_not_a_refusal(world):
    done = await direct(world, EXPORT, name=NAME, mapping={"columns": {"Assignee": "Owner"}})
    assert done["summary"]["created"] == 3
    assert any("mira" in warning for warning in done["rows"][0]["warnings"])
    # An issue that nobody is assigned to names nobody: no warning about an owner.
    assert done["rows"][1]["warnings"] == [DONE]
    assert (await stored(world, RETURN)).assignee_id is None


async def test_a_field_of_the_jira_project_fills_the_custom_field_of_that_name(world):
    await call(world, "POST", "/case-fields", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Automation", "type": "single_choice",
        "options": ["Planned", "Automated", "Not applicable"],
    })
    done = await direct(world, EXPORT, name=NAME)
    assert "Field: Automation" in done["headers"]["recognised"] and "Field: Browsers" in done["headers"]["unknown"]
    assert list((await stored(world, RETURN)).custom_fields.values()) == ["Planned"]


async def test_a_status_of_jira_is_not_a_status_of_a_test_case_even_for_an_administrator(world):
    done = await direct(world, EXPORT, name=NAME, by=world.admin, apply_status="true")
    assert "Status" in done["headers"]["recognised"]
    for row, value in zip(done["rows"], ("To Do", "Done", "To Do"), strict=True):
        assert v.IMPORT_WARN_STATUS_UNKNOWN.format(value=value) in row["warnings"]
        assert v.IMPORT_WARN_STATUS.format(value=value) not in row["warnings"]
    assert [(await stored(world, title)).status for title in (RETURN, LATE, REFUND)] == ["draft"] * 3


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_a_step_text_that_is_not_xml_is_read_as_it_is_written(world):
    """Xray writes a step as it is kept: a ``<br>`` that is never closed, an ``&`` alone."""
    done = await direct(world, NOT_XML, name=NAME)
    assert (done["summary"]["created"], done["mapping_report"]["tool"]) == (2, "Xray")
    assert [row["title"] for row in done["rows"]] == ["Search & filter the orders", "Export the orders"]
    # What reads like an element inside a text is text: the step ends where its own three texts end.
    assert steps_of(await stored(world, "Search & filter the orders")) == [
        ("Open Orders & choose Filter\nType a name", "Only matching orders are listed\nThe count is shown</step> is not the end"),
        ("Clear the filter", ""),
    ]
    assert steps_of(await stored(world, "Export the orders")) == [("Choose Export > CSV", "A file is downloaded")]


async def test_an_rss_that_is_no_export_of_issues_is_refused(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    only_a_story = EXPORT[:EXPORT.index(b"<item>")] + EXPORT[EXPORT.rindex(b"<item>"):]
    assert only_a_story.count(b"<item>") == 1
    for content, sentence in (
        (FEED, v.IMPORT_XML_UNKNOWN), (EXPORT[:-40], v.IMPORT_XML_UNREADABLE), (only_a_story, v.IMPORT_XML_NO_CASE),
        (b'<!DOCTYPE rss [<!ENTITY a "b">]>' + EXPORT[EXPORT.index(b"<rss"):], v.IMPORT_XML_UNREADABLE),
    ):
        answer = await call(world, "POST", "/cases/import", params=params, files={"file": ("news.xml", content)}, expect=422)
        assert answer["detail"] == sentence
    assert await count(world) == 0


async def test_in_the_background_it_is_refused_when_the_file_is_read_and_nothing_is_kept(world):
    """Its outermost element is the one of an export, so only the reading of the whole file can tell."""
    check = await start(world, FEED, name="news.xml")
    assert await work(world) == ["failed"]
    failed = await read(world, check["id"])
    assert failed["status"] == "failed" and v.IMPORT_XML_UNKNOWN in failed["error"]
    assert world.store.objects == {} and await count(world) == 0

    # A feed that names its own namespace is refused before a row or a file is stored.
    named = FEED.replace(b'<rss version="2.0">', b'<rss version="2.0" xmlns="http://backend.userland.com/rss2">')
    assert named != FEED
    before = await imports(world)
    refused = await start(world, named, name="news.xml", expect=422)
    assert refused["detail"] == v.IMPORT_XML_UNKNOWN
    assert (await imports(world), world.store.objects, world.task.sent) == (before, {}, [])


# ── 6 ────────────────────────────────────────────────────────────────────────


async def test_an_import_of_xrays_tests_is_undone(world):
    done = await imported(world, EXPORT, name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, done["id"]))["undo"]["deprecated"] == 3
    undone = await stored(world, RETURN)
    assert (undone.status, undone.external_ref) == ("deprecated", None)
    # The keys are free again: the same export is imported as new, and does not bring the undone cases back.
    again = await direct(world, EXPORT, name=NAME, mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["created"] * 3
