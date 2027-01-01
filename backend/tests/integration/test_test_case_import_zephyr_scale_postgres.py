"""TM-1 I5 against real PostgreSQL: importing a Zephyr Scale XML export.

1. Every case of the export becomes a test case, in the request and in the background: its key is its
   reference, its folder its folder, its labels its tags, its issues its requirement links, its formatted
   texts plain text, its priority ``Normal`` a medium one. The answer says whose export the file is.
2. The example file of SmartBear's documentation is imported whole.
3. Importing the export again adds nothing, and says which cases were there.
4. With ``mode=upsert`` a case that was imported before is updated by its key, without an ID or a Version in
   the file. What the file has no column for stays on the test case.
5. Zephyr Scale's own columns and words are mapped as those of any file: the owner, a priority, a field of
   the project; an administrator applies its statuses.
6. A ``<project>`` that is no Zephyr Scale export is refused: in the request at once, in the background when
   the file is read, with nothing kept.
7. A Zephyr Scale import is undone as any other.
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

FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures/zephyr_scale"
EXPORT = (FIXTURES / "export.xml").read_bytes()
DOCUMENTED = (FIXTURES / "documented.xml").read_bytes()
NAME = "atm-exporter.xml"
FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability")
PAY = "Pay an order by card"
DECLINED = "A declined card is explained"
WRONG_PASSWORD = "Sign in with a wrong password"
TWICE = "Pay an order twice"
#: What each row of the export says beside its outcome: a status that is not applied, the picture in a step.
APPROVED, DEPRECATED = (v.IMPORT_WARN_STATUS.format(value=value) for value in ("Approved", "Deprecated"))
WARNINGS = [[APPROVED, v.IMPORT_TOOL_PICTURE], [], [DEPRECATED], []]
POM = b'<?xml version="1.0"?><project><modelVersion>4.0.0</modelVersion><artifactId>shop</artifactId></project>'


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
async def test_every_case_of_an_export_becomes_a_test_case(world, background):
    if background:
        check = await start(world, EXPORT, name=NAME)
        assert list(world.store.types.values()) == ["application/xml"]
        assert await work(world) == ["checked"]
        told = await rows(world, check["id"])
        assert [(row["row"], row["outcome"]) for row in told] == [(n, "create") for n in range(1, 5)]
        assert [row["warnings"] for row in told] == WARNINGS
        assert (await read(world, check["id"]))["new_folders"] == ["Accounts", "Checkout", "Checkout/Payments"]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        report = await read(world, check["id"])
        assert world.store.objects == {}                       # the stored file goes with the end of the import
    else:
        report = await direct(world, EXPORT, name=NAME)
        assert [row["warnings"] for row in report["rows"]] == WARNINGS
    assert (report["format"], report["summary"]["created"]) == ("xml", 4)
    assert report["headers"] == {
        "recognised": ["Key", "Name", "Folder", "Priority", "Component", "Labels", "Coverage", "Objective", "Precondition",
                       "Steps", "Test Data"],
        "ignored": ["Status", "Folders with no test case"],
        "unknown": ["Owner (Zephyr Scale)", "Created By", "Created On", "Field: Automation", "Field: Browsers",
                    "Estimated Time", "Updated By", "Updated On"],
    }
    # The answer says whose export the file is, what each column was read as, and what Zephyr Scale's word for a
    # priority was read as: the same in the request and in the stored record of a background import.
    assert report["mapping_report"]["tool"] == "Zephyr Scale"
    assert {one["name"]: one["reads_as"] for one in report["mapping_report"]["columns"] if one["reads_as"]} == {
        "Key": "External Ref", "Name": "Title", "Folder": "Folder path", "Priority": "Priority", "Component": "Feature Area",
        "Labels": "Tags", "Coverage": "Requirements", "Objective": "Objective", "Precondition": "Preconditions",
        "Steps": "Steps JSON", "Test Data": "Test Data",
    }
    assert {one["value"]: (one["reads_as"], one["rows"]) for one in report["mapping_report"]["values"]} == {
        "High": ("high", 1), "Normal": ("medium", 2), "Low": ("low", 1)}

    pay = await stored(world, PAY)
    assert (pay.external_ref, pay.priority, pay.status, pay.feature_area, pay.tags) == (
        "zephyr-scale:SHOP-T1", "high", "draft", "Payments", ["Checkout", "Smoke"])
    assert pay.objective == "A card payment completes the order.\nFees & taxes are shown before paying."
    assert pay.preconditions == "- A basket with one item\n- A signed-in customer"
    assert steps_of(pay) == [
        ("Open the basket", "The basket lists one item"),
        ("Pay with the test card", "The order is confirmed:\na number is shown, and an e-mail is sent"),
        ("Open My orders (https://shop.example.invalid/orders)", ""),
    ]
    assert pay.test_data == "Step 1: Item 4410\nStep 2:\nCard ending 4242\nExpiry 12/30"
    assert (await folder_of(world, pay), await linked(world, pay)) == ("Checkout/Payments", ["SHOP-41", "SHOP-57"])
    # Nobody mapped the owner, so nobody owns the case: a Jira user is not guessed to be a TestLookup user.
    assert pay.assignee_id is None

    declined = await stored(world, DECLINED)
    assert (declined.external_ref, declined.priority, await folder_of(world, declined)) == (
        "zephyr-scale:SHOP-T2", "medium", "Checkout/Payments")
    assert [action for action, _expected in steps_of(declined)] == [
        "Pay with the card that is always declined.", "The page says that the card was declined and keeps the basket."]
    wrong = await stored(world, WRONG_PASSWORD)
    assert (wrong.external_ref, wrong.priority, await folder_of(world, wrong)) == ("zephyr-scale:SHOP-T3", "low", "Accounts")
    assert len(wrong.steps) == 3 and wrong.steps[0]["action"] == "Given a customer with an account"
    twice = await stored(world, TWICE)
    assert (twice.external_ref, twice.priority, twice.folder_id, twice.status) == ("zephyr-scale:SHOP-T4", "medium", None, "draft")
    assert [action for action, _expected in steps_of(twice)][0] == "Test Case Key: SHOP-T1"
    assert await count(world) == 4


async def test_without_folders_and_requirement_links_the_folder_is_the_suite(world, monkeypatch):
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        return False if key in ("test_case_folders", "test_case_requirement_traceability") else await real(key, **kwargs)

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    report = await direct(world, EXPORT, name=NAME)
    assert "Coverage" in report["headers"]["unknown"] and "Folder" in report["headers"]["recognised"]
    pay = await stored(world, PAY)
    assert (pay.suite_name, pay.folder_id) == ("Checkout/Payments", None)


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_the_documented_example_is_imported_whole(world):
    report = await direct(world, DOCUMENTED, name=NAME)
    assert (report["summary"]["created"], report["mapping_report"]["tool"]) == (1, "Zephyr Scale")
    assert report["headers"] == {
        "recognised": ["Name", "Priority", "Labels", "Coverage", "Objective", "Precondition", "Steps", "Test Data"],
        "ignored": ["Status"], "unknown": ["Owner (Zephyr Scale)"],
    }
    assert report["rows"][0]["warnings"] == [APPROVED, v.IMPORT_TOOL_PICTURE]
    pay = await stored(world, PAY)
    assert (pay.external_ref, pay.priority, pay.status, pay.tags) == (None, "medium", "draft", ["Checkout"])
    assert (pay.objective, pay.preconditions) == ("A card payment completes the order", "A basket with one item")
    assert steps_of(pay) == [("Open the basket", "The basket lists one item"), ("Pay with the test card", "The order is confirmed")]
    assert (pay.test_data, await linked(world, pay)) == ("Step 1: Item 4410\nStep 2: Card ending 4242", ["SHOP-41"])


# ── 3 ────────────────────────────────────────────────────────────────────────


async def test_importing_the_export_again_adds_nothing(world):
    await direct(world, EXPORT, name=NAME)
    first = await stored(world, PAY)
    again = await direct(world, EXPORT, name=NAME, expected=("duplicate",))
    assert [(row["outcome"], row["reasons"]) for row in again["rows"]] == [("duplicate", [v.IMPORT_DUPLICATE_EXISTING])] * 4
    assert again["rows"][0]["duplicate_of"]["case_id"] == str(first.id)

    renamed = EXPORT.replace(f"<name><![CDATA[{PAY}]]></name>".encode(), b"<name><![CDATA[Pay an order by credit card]]></name>")
    assert renamed != EXPORT
    told = await direct(world, renamed, name=NAME, expected=("duplicate",))
    assert told["rows"][0]["reasons"] == [v.IMPORT_DUPLICATE_TOOL_CASE]
    of = told["rows"][0]["duplicate_of"]
    assert (of["case_id"], of["title"]) == (str(first.id), PAY)
    after = await stored(world, PAY)
    assert (after.version, await count(world)) == (first.version, 4)          # without mode=upsert nothing is updated


# ── 4 ────────────────────────────────────────────────────────────────────────

NEW_CASE = (b'<testCase id="88199" key="SHOP-T9"><name><![CDATA[Refund a paid order]]></name><priority>Normal</priority>'
            b'<testScript type="steps"><steps><step index="0"><description><![CDATA[Open the order<br/>]]></description>'
            b"<expectedResult><![CDATA[Refund is offered]]></expectedResult></step></steps></testScript></testCase>")
#: The first case has another name and another priority (it is the only one with the priority High).
LATER = (EXPORT.replace(f"<name><![CDATA[{PAY}]]></name>".encode(), b"<name><![CDATA[Pay an order by credit card]]></name>")
         .replace(b"<priority><![CDATA[High]]></priority>", b"<priority><![CDATA[Normal]]></priority>"))


def with_new_case(content: bytes) -> bytes:
    """The export with one more case, put before the last one."""
    last = content.rindex(b"<testCase ")
    return content[:last] + NEW_CASE + content[last:]


@pytest.mark.parametrize("background", [False, True], ids=["direct", "background"])
async def test_a_case_that_was_imported_before_is_updated_by_its_key(world, background):
    await direct(world, EXPORT, name=NAME)
    before = await stored(world, PAY)
    await edit(world, before.id, description="Written in TestLookup", severity="major")
    before = await stored(world, PAY)
    later = with_new_case(LATER)
    assert later.count(b"<testCase ") == 5 and LATER.count(b"Normal") == EXPORT.count(b"Normal") + 1

    if background:
        check = await start(world, later, name=NAME, mode="upsert")
        assert await work(world) == ["checked"]
        told = [(row["row"], row["outcome"], row["changed_fields"]) for row in await rows(world, check["id"])]
        assert told == [(1, "update", ["priority", "title"]), (2, "unchanged", []), (3, "unchanged", []),
                        (4, "create", []), (5, "unchanged", [])]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        summary = (await read(world, check["id"]))["summary"]
    else:
        summary = (await direct(world, later, name=NAME, mode="upsert"))["summary"]
    assert (summary["created"], summary["updated"], summary["unchanged"]) == (1, 1, 3)

    after = await stored(world, "Pay an order by credit card")
    assert (after.id, after.version, after.external_ref, after.priority) == (
        before.id, before.version + 1, "zephyr-scale:SHOP-T1", "medium")
    # What the file has no column for is the test case's own; what it has a column for is the file's.
    assert (after.description, after.severity) == ("Written in TestLookup", "major")
    assert (after.tags, after.feature_area, after.folder_id, after.objective) == (
        ["Checkout", "Smoke"], "Payments", before.folder_id, before.objective)
    new = await stored(world, "Refund a paid order")
    assert (new.external_ref, new.priority, steps_of(new)) == ("zephyr-scale:SHOP-T9", "medium", [("Open the order", "Refund is offered")])
    assert await count(world) == 5


async def test_a_step_that_was_changed_in_zephyr_scale_changes_the_steps(world):
    await direct(world, EXPORT, name=NAME)
    changed = EXPORT.replace(b"The basket lists one item", b"The basket lists the item and its price")
    done = await direct(world, changed, name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [("updated", ["steps"])]
    assert steps_of(await stored(world, PAY))[0] == ("Open the basket", "The basket lists the item and its price")


async def test_a_case_that_was_moved_in_zephyr_scale_moves(world):
    await direct(world, EXPORT, name=NAME)
    moved = EXPORT.replace(b"<folder><![CDATA[/Accounts]]></folder>", b"<folder><![CDATA[/Accounts/Sign in]]></folder>")
    assert moved != EXPORT
    done = await direct(world, moved, name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"] if row["outcome"] != "unchanged"] == [
        ("updated", ["folder_path"])]
    assert await folder_of(world, await stored(world, WRONG_PASSWORD)) == "Accounts/Sign in"


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_zephyr_scales_columns_and_words_are_mapped_as_those_of_any_file(world):
    owned = EXPORT.replace(b"<owner>admin</owner>", f"<owner>{world.tess.username}</owner>".encode())
    assert owned != EXPORT
    mapping = {"columns": {"Owner (Zephyr Scale)": "Owner", "Estimated Time": "Description", "Objective": None},
               "values": {"Priority": {"Normal": "low"}}}
    done = await direct(world, owned, name=NAME, mapping=mapping)
    told = {one["name"]: (one["state"], one["reads_as"]) for one in done["mapping_report"]["columns"]}
    assert (told["Owner (Zephyr Scale)"], told["Estimated Time"], told["Objective"]) == (
        ("mapped", "Owner"), ("mapped", "Description"), ("left_out", None))
    assert {one["value"]: (one["reads_as"], one["mapped"]) for one in done["mapping_report"]["values"]}["Normal"] == ("low", True)
    pay = await stored(world, PAY)
    assert (pay.assignee_id, pay.description, pay.objective, pay.priority) == (world.tess.id, "1800", None, "high")
    # The mapping wins over Zephyr Scale's own word.
    assert [(await stored(world, title)).priority for title in (DECLINED, TWICE)] == ["low", "low"]


async def test_an_owner_who_is_no_testlookup_user_is_a_warning_and_not_a_refusal(world):
    done = await direct(world, EXPORT, name=NAME, mapping={"columns": {"Owner (Zephyr Scale)": "Owner"}})
    assert done["summary"]["created"] == 4
    assert any("admin" in warning for warning in done["rows"][0]["warnings"])
    assert (await stored(world, PAY)).assignee_id is None


async def test_a_field_of_the_zephyr_scale_project_fills_the_custom_field_of_that_name(world):
    await call(world, "POST", "/case-fields", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Automation", "type": "single_choice",
        "options": ["Planned", "Automated", "Not applicable"],
    })
    done = await direct(world, EXPORT, name=NAME)
    assert "Field: Automation" in done["headers"]["recognised"] and "Field: Browsers" in done["headers"]["unknown"]
    assert list((await stored(world, PAY)).custom_fields.values()) == ["Planned"]


async def test_an_administrator_applies_the_statuses_of_zephyr_scale(world):
    done = await direct(world, EXPORT, name=NAME, by=world.admin, apply_status="true")
    assert "Status" in done["headers"]["recognised"] and done["headers"]["ignored"] == ["Folders with no test case"]
    assert [row["warnings"] for row in done["rows"]] == [[v.IMPORT_TOOL_PICTURE], [], [], []]
    assert [(await stored(world, title)).status for title in (PAY, DECLINED, WRONG_PASSWORD, TWICE)] == [
        "approved", "draft", "deprecated", "draft"]


# ── 6 ────────────────────────────────────────────────────────────────────────


async def test_a_project_that_is_no_zephyr_scale_export_is_refused(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    for content, sentence in (
        (POM, v.IMPORT_XML_UNKNOWN), (b"<project><testcases/></project>", v.IMPORT_XML_UNKNOWN),
        (EXPORT[:-40], v.IMPORT_XML_UNREADABLE), (b"<project><testCases/></project>", v.IMPORT_XML_NO_CASE),
    ):
        answer = await call(world, "POST", "/cases/import", params=params, files={"file": ("pom.xml", content)}, expect=422)
        assert answer["detail"] == sentence
    assert await count(world) == 0


async def test_in_the_background_it_is_refused_when_the_file_is_read_and_nothing_is_kept(world):
    """Its outermost element is the one of an export, so only the reading of the whole file can tell."""
    check = await start(world, POM, name="pom.xml")
    assert await work(world) == ["failed"]
    failed = await read(world, check["id"])
    assert failed["status"] == "failed" and v.IMPORT_XML_UNKNOWN in failed["error"]
    assert world.store.objects == {} and await count(world) == 0

    # A project of another program that names its namespace is refused before a row or a file is stored.
    named = POM.replace(b"<project>", b'<project xmlns="http://maven.apache.org/POM/4.0.0">')
    before = await imports(world)
    refused = await start(world, named, name="pom.xml", expect=422)
    assert refused["detail"] == v.IMPORT_XML_UNKNOWN
    assert (await imports(world), world.store.objects, world.task.sent) == (before, {}, [])


# ── 7 ────────────────────────────────────────────────────────────────────────


async def test_a_zephyr_scale_import_is_undone(world):
    done = await imported(world, EXPORT, name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, done["id"]))["undo"]["deprecated"] == 4
    undone = await stored(world, PAY)
    assert (undone.status, undone.external_ref) == ("deprecated", None)
    # The keys are free again: the same export is imported as new, and does not bring the undone cases back.
    again = await direct(world, EXPORT, name=NAME, mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["created"] * 4
