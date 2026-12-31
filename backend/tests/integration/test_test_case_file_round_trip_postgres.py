"""TM-1 I1 / I2, TM-2 E1 against PostgreSQL at head (migration 0317): a case file out and back in.

Real routes, real rows:

* a file nobody edited changes nothing, in every format the import reads,
  whatever the cases hold (text that looks like a formula, tags with a comma, a
  type from before the rules, a masked parameter, a shared requirement key with
  a ``;``, a retired requirement, an archived case);
* the dry run shows both sides of each change and names who changed a case the
  file is behind;
* ``Owner``, ``External Ref`` and ``Requirements`` are set in both modes, with
  one version, one audit row and one row in the feed;
* ``apply_status`` is an administrator's only, saves a version and an audit row
  per case and makes nobody the approver; a review or a signature still decides;
* one case of a project has an external ref, whoever asks and however fast.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.core import test_library_vocab as v
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectActivityEvent,
    Requirement,
    TestCaseAuditLog as AuditRow,
    TestCaseRequirementLink as LinkRow,
    TestCaseVersion as VersionRow,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.services import feature_flags, test_case_lifecycle_service
from app.services.test_case_lifecycle_service import import_status
from app.services.test_management_service import update_managed_test_case
from tests.integration.plan_run_world import STEPS, call, case, client, plan_run_world, user

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

FLAGS = ("test_case_folders", "test_case_custom_fields", "test_case_requirement_traceability", "shared_test_steps")


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        real = feature_flags.is_enabled
        made.on = set(FLAGS)

        async def _is_enabled(key, **kwargs):
            return key in made.on if key in FLAGS else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.admin = user(uuid.uuid4().hex[:12], "admin", UserRole.ADMIN)
        async with made.factory() as session:
            session.add(made.admin)
            await session.commit()
        try:
            yield made
        finally:
            async with made.factory() as session:
                await session.execute(delete(AuditRow).where(AuditRow.project_id == made.project.id))
                await session.execute(delete(Project).where(Project.id == made.project.id))
                await session.execute(delete(User).where(User.id == made.admin.id))
                await session.commit()


async def exported(world, fmt="csv", *, by=None):
    async with client(world, by or world.tess) as http:
        answer = await http.get("/api/v1/test-management/cases/export/v2",
                                params={"project_id": str(world.project.id), "format": fmt})
    assert answer.status_code == 200, answer.text
    return answer.content


async def upload(world, content, *, name="cases.csv", by=None, expect=200, mode="upsert", dry_run=True, **params):
    body = content if isinstance(content, bytes) else content.encode("utf-8")
    return await call(world, "POST", "/cases/import", user=by or world.tess, expect=expect, params={
        "project_id": str(world.project.id), "mode": mode, "dry_run": str(dry_run).lower(),
        **{key: str(value).lower() for key, value in params.items()},
    }, files={"file": (name, body)})


def edited(content: bytes, edit) -> bytes:
    """The CSV with ``edit({title: row})`` applied; the rows it returns, if any, come after the others."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    rows = list(reader)
    more = edit({row["Title"]: row for row in rows}) or []
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=reader.fieldnames, restval="", quoting=csv.QUOTE_ALL)
    writer.writeheader()
    writer.writerows([*rows, *more])
    return out.getvalue().encode("utf-8")


async def stored(world, case_id):
    async with world.factory() as session:
        return await session.get(ManagedTestCase, uuid.UUID(str(case_id)))


async def rows_of(world, model, *where, order=None):
    async with world.factory() as session:
        found = await session.execute(select(model).where(*where).order_by(order if order is not None else model.id))
        return found.scalars().all()


async def links(world, case_id):
    rows = await rows_of(world, LinkRow, LinkRow.test_case_id == case_id, order=LinkRow.requirement_key_norm)
    return [(row.requirement_key, row.link_type) for row in rows]


async def audits(world, case_id, *, since=0):
    """The actions recorded for a case, oldest first.

    The rows that one request writes share a time, because the column's default is the start of the transaction, and
    the database may return rows of one time in either order. Among themselves they come here by name.
    """
    rows = await rows_of(world, AuditRow, AuditRow.entity_id == case_id, order=AuditRow.created_at)
    return [action for _at, action in sorted((row.created_at, row.action) for row in rows)][since:]


async def feed(world):
    rows = await rows_of(world, ProjectActivityEvent, ProjectActivityEvent.project_id == world.project.id,
                         order=ProjectActivityEvent.occurred_at)
    return [row.event_type for row in rows]


async def awkward(world):
    """Cases with everything that a careless reader of the file would take for an edit."""
    for name, type_, options in (("Browser", "single_choice", ["Chrome", "Firefox"]), ("Expert", "user", None)):
        await call(world, "POST", "/case-fields", user=world.lena, expect=201, json={
            "project_id": str(world.project.id), "name": name, "type": type_, **({"options": options} if options else {}),
        })
    made = [await case(world, title) for title in ("=SUM(A1) formula", "From before the rules", "Archived one", "Plain")]
    formula, old, archived, plain = made
    async with world.factory() as session:
        first = await session.get(ManagedTestCase, formula)
        first.objective, first.preconditions = "+1 item", "Line one\r\nline two  "
        first.tags, first.feature_area = ["pay, by card", "@smoke"], "'quoted"
        first.parameters = [{"name": "password", "value": "s3cret-value", "mode": "masked", "masked": True},
                            {"name": "city", "value": "=Rome", "mode": None, "masked": False}]
        first.steps = [{"step_number": 1, "action": "=1+1", "expected_result": "2\nor two"}]
        first.custom_fields = {"browser": "Chrome", "expert": str(world.vera.id)}
        first.external_ref = "testrail:C12"
        first.assignee_id = world.enzo.id
        second = await session.get(ManagedTestCase, old)
        second.test_type, second.severity, second.title = "Weird Type!", "whatever", "ab"
        (await session.get(ManagedTestCase, archived)).status = "archived"
        await session.commit()
    for key, how in (("REQ-1", "verifies"), ("A;B", "partially_verifies"), ("Pay (related)", "verifies"), ("OLD-1", "related")):
        await call(world, "POST", f"/cases/{formula}/requirements", expect=201,
                   json={"requirement_key": key, "link_type": how})
    async with world.factory() as session:
        gone = (await session.execute(select(Requirement).where(
            Requirement.project_id == world.project.id, Requirement.key_norm == "OLD-1"))).scalar_one()
        gone.status = "retired"
        await session.commit()
    return formula, old, archived, plain


# ── a file nobody edited ─────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt, name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
async def test_a_file_nobody_edited_changes_nothing(world, fmt, name):
    made = await awkward(world)
    before = [await stored(world, one) for one in made]
    trail = [await audits(world, one) for one in made]
    content = await exported(world, fmt)
    assert b"s3cret-value" not in content

    for dry_run in (True, False):
        answer = await upload(world, content, name=name, dry_run=dry_run)
        assert {row["outcome"] for row in answer["rows"]} == {"unchanged"}, answer["rows"]
        assert [(row["reasons"], row["warnings"], row["changed_fields"]) for row in answer["rows"]] == [([], [], [])] * 4
        assert answer["summary"]["unchanged"] == 4 and answer["headers"]["unknown"] == []
    status = await upload(world, content, name=name, by=world.admin, dry_run=False, apply_status=True)
    assert {row["outcome"] for row in status["rows"]} == {"unchanged"}

    after = [await stored(world, one) for one in made]
    assert [one.version for one in after] == [one.version for one in before]
    assert [await audits(world, one) for one in made] == trail and "test_case.imported" not in await feed(world)


async def test_the_workbook_has_the_steps_to_read_on_a_second_sheet(world):
    formula, *_ = await awkward(world)
    book = load_workbook(io.BytesIO(await exported(world, "xlsx-v2")))
    assert book.sheetnames == ["Test Cases", v.STEPS_SHEET]
    steps = [[cell.value for cell in row] for row in book[v.STEPS_SHEET]]
    assert steps[0] == list(v.STEPS_SHEET_HEADERS)
    assert [str(formula), "'=SUM(A1) formula", 1, "'=1+1", "2\nor two"] in steps
    assert len(steps) == 1 + 1 + 3 * len(STEPS)


async def test_the_json_carries_the_owner_the_reference_and_the_requirements(world):
    formula, _old, _archived, plain = await awkward(world)
    cases = {one["id"]: one for one in json.loads(await exported(world, "json"))["cases"]}
    first = cases[str(formula)]
    assert (first["owner"], first["external_ref"]) == (world.enzo.username, "testrail:C12")
    assert [(one["key"], one["link_type"]) for one in first["requirements"]] == [
        ("A;B", "partially_verifies"), ("OLD-1", "related"), ("Pay (related)", "verifies"), ("REQ-1", "verifies")]
    assert (cases[str(plain)]["external_ref"], cases[str(plain)]["requirements"]) == (None, [])
    world.on.discard("test_case_requirement_traceability")
    assert all("requirements" not in one for one in json.loads(await exported(world, "json"))["cases"])


# ── what an edit does ────────────────────────────────────────────────────────


async def test_the_dry_run_shows_both_sides_and_the_apply_is_one_version(world):
    formula, *_ = await awkward(world)
    before = await stored(world, formula)
    trail, told = len(await audits(world, formula)), await feed(world)

    def edit(rows):
        row = rows["'=SUM(A1) formula"]
        row.update({"Priority": "high", "Owner": world.tess.email.upper(), "External Ref": " TestRail: C99 ",
                    "Requirements": "req-1 (related); NEW-7; OLD-1 (related)", "Field: Browser": "Firefox",
                    "Folder path": "Checkout/Cards"})
        steps = json.loads(row["Steps JSON"])
        steps[0]["expected_result"] = "Three"
        row["Steps JSON"] = json.dumps(steps)
        parameters = json.loads(row["Parameters JSON"])
        parameters[1]["value"] = "Oslo"
        row["Parameters JSON"] = json.dumps(parameters)

    content = edited(await exported(world), edit)
    dry = await upload(world, content)
    row = next(one for one in dry["rows"] if one["case_id"] == str(formula))
    assert (row["outcome"], row["reasons"], row["warnings"]) == ("update", [], [])
    assert row["changed_fields"] == ["custom_fields", "external_ref", "folder_path", "owner", "parameters", "priority",
                                     "requirement_links", "steps"]
    shown = {one["field"]: one for one in row["changes"]}
    assert (shown["priority"]["before"], shown["priority"]["after"]) == ("medium", "high")
    assert (shown["owner"]["before"], shown["owner"]["after"]) == (world.enzo.username, world.tess.email.upper())
    assert (shown["external_ref"]["before"], shown["external_ref"]["after"]) == ("testrail:C12", "testrail:C99")
    assert (shown["folder_path"]["before"], shown["folder_path"]["after"]) == (None, "Checkout/Cards")
    assert [(one["part"], one["before"], one["after"]) for one in shown["steps"]["steps"]] == [
        ("expected_result", "2\nor two", "Three")]
    assert [(one["name"], one["before"], one["after"]) for one in shown["parameters"]["parameters"]] == [
        ("city", "=Rome", "Oslo")]
    assert [(one["requirement_key"], one["kind"]) for one in shown["requirement_links"]["requirement_links"]] == [
        ("A;B", "removed"), ("Pay (related)", "removed"), ("req-1", "changed"), ("NEW-7", "added")]
    assert [(one["name"], one["before"], one["after"]) for one in shown["custom_fields"]["custom_fields"]] == [
        ("Browser", "Chrome", "Firefox")]
    assert "s3cret-value" not in json.dumps(dry) and dry["new_folders"] == ["Checkout", "Checkout/Cards"]
    assert (await stored(world, formula)).version == before.version and await links(world, formula) == [
        ("A;B", "partially_verifies"), ("OLD-1", "related"), ("Pay (related)", "verifies"), ("REQ-1", "verifies")]

    applied = await upload(world, content, dry_run=False)
    assert (applied["summary"]["updated"], applied["summary"]["unchanged"]) == (1, 3)
    after = await stored(world, formula)
    assert (after.version, after.priority, after.external_ref, after.assignee_id) == (
        before.version + 1, "high", "testrail:C99", world.tess.id)
    assert [one["value"] for one in after.parameters] == ["s3cret-value", "Oslo"]
    wanted = [("NEW-7", "verifies"), ("OLD-1", "related"), ("req-1", "related")]
    assert await links(world, formula) == wanted
    newest = (await rows_of(world, VersionRow, VersionRow.test_case_id == formula, order=VersionRow.version))[-1]
    assert (newest.version, newest.change_type, newest.changed_by_id) == (after.version, "imported", world.tess.id)
    assert newest.change_summary == f"Imported from cases.csv (row {row['row']})"
    assert [(one["requirement_key"], one["link_type"]) for one in newest.requirement_links] == wanted
    assert newest.external_ref == "testrail:C99"
    (entry,) = await rows_of(world, AuditRow, AuditRow.entity_id == formula, AuditRow.action == "updated")
    assert entry.details == newest.change_summary
    # the edit is one row in the trail, the move and each link have their own, and the feed has one for the file
    trail_now = (await audits(world, formula))[trail:]
    assert sorted(trail_now) == ["moved"] + ["requirement_linked"] * 2 + ["requirement_unlinked"] * 3 + ["updated"]
    assert sorted(await feed(world)) == sorted([*told, "test_case.imported"])


async def test_a_conflict_says_who_changed_the_case_and_the_file_wins_nothing(world):
    changed, vanished = await case(world, "Changed later"), await case(world, "Changed by a deleted account")
    content = await exported(world)
    for one in (changed, vanished):
        await call(world, "PATCH", f"/cases/{one}", user=world.enzo, json={"expected_version": 1, "priority": "critical"})
    async with world.factory() as session:
        # Only the account of the change is gone: who saved the version before it is not the one to name.
        await session.execute(VersionRow.__table__.update().where(
            VersionRow.test_case_id == vanished, VersionRow.version == 2).values(changed_by_id=None))
        await session.commit()
    for dry_run in (True, False):
        answer = await upload(world, content, dry_run=dry_run)
        rows = {row["case_id"]: row for row in answer["rows"]}
        assert {row["outcome"] for row in rows.values()} == {"conflict"}
        assert rows[str(changed)]["reasons"] == [v.IMPORT_ROW_CONFLICT_BY.format(name="TM5 Engineer", current=2, expected=1)]
        assert rows[str(vanished)]["reasons"] == [v.IMPORT_ROW_CONFLICT.format(current=2, expected=1)]
        assert rows[str(changed)]["changes"] is None
    assert (await stored(world, changed)).priority == "critical"


async def test_a_change_between_the_dry_run_and_the_lock_is_a_conflict_too(world, monkeypatch):
    from app.services import test_case_import_service as service

    one = await case(world, "Raced")
    links_only, status_only = await case(world, "Links only"), await case(world, "Status only")

    def edit(rows):
        rows["Raced"]["Priority"] = "high"
        rows["Links only"]["Requirements"], rows["Status only"]["Status"] = "REQ-1", "approved"

    content = edited(await exported(world), edit)
    real = service._apply_updates

    async def _after_another_edit(db, *args):
        for raced in (one, links_only, status_only):
            await call(world, "PATCH", f"/cases/{raced}", user=world.enzo, json={"expected_version": 1, "priority": "low"})
        return await real(db, *args)

    monkeypatch.setattr(service, "_apply_updates", _after_another_edit)
    answer = await upload(world, content, by=world.admin, apply_status=True, dry_run=False)
    assert {row["case_id"] for row in answer["rows"]} == {str(one), str(links_only), str(status_only)}
    for row in answer["rows"]:
        assert (row["outcome"], row["changed_fields"], row["changes"]) == ("conflict", [], None), row["title"]
        assert row["reasons"] == [v.IMPORT_ROW_CONFLICT_BY.format(name="TM5 Engineer", current=2, expected=1)]
    assert (await stored(world, one)).priority == "low"
    assert await links(world, links_only) == [] and (await stored(world, status_only)).status == "draft"


async def test_an_owner_cell_can_be_emptied_and_a_stranger_owns_nothing(world):
    given, kept, own = await case(world, "Given away"), await case(world, "Kept"), await case(world, "Own")
    async with world.factory() as session:
        for one in (given, kept):
            (await session.get(ManagedTestCase, one)).assignee_id = world.enzo.id
        await session.commit()

    def edit(rows):
        rows["Given away"]["Owner"] = ""
        rows["Kept"]["Owner"] = world.outsider.username
        rows["Own"]["Owner"] = ""                      # nobody is assigned: the author owns it, and still does

    answer = await upload(world, edited(await exported(world), edit), dry_run=False)
    rows = {row["case_id"]: row for row in answer["rows"]}
    assert (rows[str(given)]["outcome"], rows[str(given)]["changed_fields"]) == ("updated", ["owner"])
    assert (rows[str(kept)]["outcome"], rows[str(kept)]["warnings"]) == (
        "unchanged", [v.IMPORT_WARN_OWNER.format(value=world.outsider.username)])
    assert rows[str(own)]["outcome"] == "unchanged"
    assert (await stored(world, given)).assignee_id is None and (await stored(world, kept)).assignee_id == world.enzo.id


async def test_new_rows_take_an_owner_a_reference_and_requirements(world):
    taken = await case(world, "Has a reference", external_ref="testrail:C1")
    content = "\r\n".join([
        "Title,Owner,External Ref,Requirements",
        f"Brand new,{world.enzo.username},testrail:C2,REQ-1; REQ-2 (partially verifies)",
        "Same reference as a case,,TESTRAIL:C1,",
        "Same reference as a row,,testrail:C2,",
        "Not a reference,,just text,",
        "Not a key,," + "," + "x" * 201,
        "Stranger,nobody-here,,",
    ])
    dry = await upload(world, content, mode="create")
    assert [row["outcome"] for row in dry["rows"]] == ["create", "duplicate", "duplicate", "invalid", "invalid", "create"]
    assert dry["rows"][1]["duplicate_of"]["case_id"] == str(taken) and dry["rows"][2]["duplicate_of"]["row"] == 2
    assert dry["rows"][1]["reasons"] == [v.IMPORT_DUPLICATE_REF.format(ref="testrail:C1")]
    assert dry["rows"][2]["reasons"] == [v.IMPORT_DUPLICATE_REF_ROW.format(ref="testrail:C2", row=2)]
    assert (dry["rows"][3]["reasons"], dry["rows"][4]["reasons"]) == ([v.EXTERNAL_REF_INVALID], [v.IMPORT_ROW_REQUIREMENTS])
    assert dry["rows"][5]["warnings"] == [v.IMPORT_WARN_OWNER.format(value="nobody-here")]

    applied = await upload(world, content, mode="create", dry_run=False)
    assert [row["outcome"] for row in applied["rows"]][::5] == ["created", "created"]
    new = await stored(world, applied["rows"][0]["case_id"])
    assert (new.assignee_id, new.external_ref, new.status, new.version) == (world.enzo.id, "testrail:C2", "draft", 1)
    assert await links(world, new.id) == [("REQ-1", "verifies"), ("REQ-2", "partially_verifies")]


async def test_a_retired_requirement_is_refused_in_the_dry_run(world):
    linked = await case(world, "Linked")
    await call(world, "POST", "/requirements", user=world.lena, expect=201,
               json={"project_id": str(world.project.id), "key": "GONE-1"})
    async with world.factory() as session:
        (await session.execute(select(Requirement).where(
            Requirement.project_id == world.project.id))).scalar_one().status = "retired"
        await session.commit()
    content = edited(await exported(world), lambda rows: (
        rows["Linked"].update({"Requirements": "GONE-1"}), [{"Title": "New one", "Requirements": "gone-1"}])[1])
    answer = await upload(world, content)
    assert [(row["outcome"], row["reasons"]) for row in answer["rows"]] == [
        ("invalid", ["GONE-1 is retired. Restore the requirement to link test cases to it."]),
        ("invalid", ["gone-1 is retired. Restore the requirement to link test cases to it."])]
    assert await links(world, linked) == []


async def test_a_reference_can_move_only_when_its_case_let_it_go(world):
    first, second = await case(world, "First", external_ref="testrail:C1"), await case(world, "Second")

    def edit(rows):
        rows["First"]["External Ref"], rows["Second"]["External Ref"] = "testrail:C5", "testrail:C5"

    answer = await upload(world, edited(await exported(world), edit))
    outcomes = {row["case_id"]: (row["outcome"], row["reasons"]) for row in answer["rows"]}
    numbers = {row["case_id"]: row["row"] for row in answer["rows"]}
    earlier, later = sorted((str(first), str(second)), key=numbers.get)
    assert outcomes[earlier] == ("update", [])
    assert outcomes[later] == ("invalid", [v.IMPORT_DUPLICATE_REF_ROW.format(ref="testrail:C5", row=numbers[earlier])])
    taken = await upload(world, edited(
        await exported(world), lambda rows: rows["Second"].update({"External Ref": "testrail:C1"})))
    row = next(one for one in taken["rows"] if one["case_id"] == str(second))
    assert row["reasons"] == [v.EXTERNAL_REF_TAKEN.format(ref="testrail:C1", title="First")]


async def test_while_the_requirement_links_are_off_the_column_is_unknown(world):
    one = await case(world, "Linked")
    await call(world, "POST", f"/cases/{one}/requirements", expect=201, json={"requirement_key": "REQ-1"})
    content = edited(await exported(world), lambda rows: rows["Linked"].update({"Requirements": ""}))
    world.on.discard("test_case_requirement_traceability")
    answer = await upload(world, content, dry_run=False)
    assert (answer["headers"]["unknown"], answer["rows"][0]["outcome"]) == (["Requirements"], "unchanged")
    assert await links(world, one) == [("REQ-1", "verifies")]


async def test_the_steps_column_of_an_existing_case_says_why_it_is_not_applied(world):
    await case(world, "Stepped")
    answer = await upload(world, edited(await exported(world), lambda rows: rows["Stepped"].update({"Steps": "1. Other"})))
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"]) == ("unchanged", [v.IMPORT_WARN_STEPS_V1])


# ── the status of the file (D1) ──────────────────────────────────────────────


async def test_only_an_administrator_imports_a_status(world):
    await case(world, "Waiting")
    content = edited(await exported(world), lambda rows: rows["Waiting"].update({"Status": "Approved"}))
    for person in (world.tess, world.lena):
        for dry_run in (True, False):
            answer = await upload(world, content, by=person, expect=403, dry_run=dry_run, apply_status=True)
            assert answer["detail"] == v.IMPORT_STATUS_ADMIN
    # and without the option nobody does, an administrator neither
    answer = await upload(world, content, by=world.admin, dry_run=False)
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"], answer["apply_status"]) == (
        "unchanged", [v.IMPORT_WARN_STATUS_UPDATE.format(value="Approved")], False)


async def test_the_migration_gives_each_case_its_status_and_records_it(world, monkeypatch):
    announced = []

    async def _announce(_db, changed, *, previous_status, action, changed_at):
        announced.append((changed.title, previous_status, changed.status, action))

    monkeypatch.setattr(test_case_lifecycle_service.webhooks, "case_status_changed", _announce)
    approve, retire, wake = [await case(world, title) for title in ("Approve", "Retire", "Wake")]
    async with world.factory() as session:
        (await session.get(ManagedTestCase, wake)).status = "archived"
        await session.commit()
    trail = {one: len(await audits(world, one)) for one in (approve, retire, wake)}

    def edit(rows):
        rows["Approve"].update({"Status": "Approved", "Priority": "high"})
        rows["Retire"]["Status"], rows["Wake"]["Status"] = "deprecated", "draft"
        return [{"Title": "Came from the other tool", "Status": "active"}, {"Title": "And a draft", "Status": "Draft"},
                {"Title": "Unknown status", "Status": "Design"}, {"Title": "In review there", "Status": "under review"}]

    content = edited(await exported(world), edit)
    dry = await upload(world, content, by=world.admin, apply_status=True)
    rows = {row["title"]: row for row in dry["rows"]}
    assert dry["apply_status"] and "Status" in dry["headers"]["recognised"]
    assert (rows["Approve"]["outcome"], rows["Approve"]["changed_fields"], rows["Approve"]["new_status"]) == (
        "update", ["priority", "status"], "approved")
    assert {one["field"]: (one["before"], one["after"]) for one in rows["Retire"]["changes"]} == {
        "status": ("draft", "deprecated")}
    assert rows["Came from the other tool"]["new_status"] == "active" and rows["And a draft"]["new_status"] is None
    assert rows["Unknown status"]["warnings"] == [v.IMPORT_WARN_STATUS_UNKNOWN.format(value="Design")]
    assert rows["In review there"]["warnings"] == [v.IMPORT_WARN_STATUS_REVIEW.format(value="under review")]
    assert all(row["reasons"] == [] for row in dry["rows"])

    applied = await upload(world, content, by=world.admin, apply_status=True, dry_run=False)
    assert (applied["summary"]["updated"], applied["summary"]["created"]) == (3, 4), applied["rows"]
    # A new case is announced by the import's own event, with the others it created.
    assert sorted(announced) == [("Approve", "draft", "approved", "status_imported"),
                                 ("Retire", "draft", "deprecated", "status_imported"),
                                 ("Wake", "archived", "draft", "status_imported")]
    first = await stored(world, approve)
    assert (first.status, first.priority, first.version, first.approved_by_id, first.approved_at) == (
        "approved", "high", 3, None, None)
    assert (await audits(world, approve))[trail[approve]:] == ["status_imported", "updated"]    # one time: by name
    (row,) = await rows_of(world, AuditRow, AuditRow.entity_id == approve, AuditRow.action == "status_imported")
    assert (row.actor_id, row.old_values, row.new_values) == (world.admin.id, {"status": "draft"}, {"status": "approved"})
    assert row.reason == v.IMPORT_STATUS_REASON.format(file="cases.csv", row=rows["Approve"]["row"])
    assert row.policy_snapshot == {"rule": "import_migration"}
    second = await stored(world, retire)
    assert (second.status, second.version, second.deprecated_by_id) == ("deprecated", 2, world.admin.id)
    assert (await audits(world, retire))[trail[retire]:] == ["status_imported"]
    assert (await stored(world, wake)).status == "draft"
    by_title = {row["title"]: row["case_id"] for row in applied["rows"]}
    new = await stored(world, by_title["Came from the other tool"])
    assert (new.status, new.version, new.approved_by_id) == ("active", 2, None)
    assert await audits(world, new.id) == ["created", "status_imported"]
    assert (await stored(world, by_title["Unknown status"])).status == "draft"
    again = await upload(world, edited(await exported(world), lambda _rows: None), by=world.admin, apply_status=True)
    assert again["summary"]["unchanged"] == 7


async def test_a_review_or_a_signature_still_decides(world):
    reviewed, plain = await case(world, "In review"), await case(world, "Plain")
    await call(world, "POST", f"/cases/{reviewed}/request-review", json={})
    content = edited(await exported(world), lambda rows: [one.update({"Status": "approved"}) for one in rows.values()] and None)
    answer = await upload(world, content, by=world.admin, apply_status=True, dry_run=False)
    rows = {row["case_id"]: row for row in answer["rows"]}
    assert (rows[str(reviewed)]["outcome"], rows[str(reviewed)]["warnings"]) == (
        "unchanged", [v.IMPORT_WARN_STATUS_IN_REVIEW])
    assert (await stored(world, plain)).status == "approved"

    async with world.factory() as session:
        (await session.get(Project, world.project.id)).require_electronic_signatures = True
        await session.commit()
    signed = "Title,Status\r\nSigned elsewhere,approved\r\nOut of use there,deprecated\r\nTurned down there,rejected\r\n"
    answer = await upload(world, signed, by=world.admin, mode="create", apply_status=True, dry_run=False)
    assert [(row["outcome"], row["new_status"]) for row in answer["rows"]] == [
        ("created", None), ("created", "deprecated"), ("created", None)]
    assert answer["rows"][0]["warnings"] == [v.IMPORT_WARN_STATUS_SIGNATURE.format(value="approved")]
    assert answer["rows"][2]["warnings"] == [v.IMPORT_WARN_STATUS_SIGNATURE.format(value="rejected")]
    # The change itself refuses too: a setting that is turned on while a file is imported still counts.
    async with world.factory() as session:
        row = await session.get(ManagedTestCase, uuid.UUID(answer["rows"][0]["case_id"]))
        by = await session.get(User, world.admin.id)
        with pytest.raises(HTTPException) as refused:
            await import_status(session, row, "approved", by, reason="x", announce=False)
        assert refused.value.status_code == 403 and row.status == "draft"
        # So does a review that began, and a case can never be put into one.
        started = await session.get(ManagedTestCase, reviewed)
        with pytest.raises(HTTPException) as refused:
            await import_status(session, started, "deprecated", by, reason="x", announce=False)
        assert (refused.value.status_code, refused.value.detail) == (409, v.IMPORT_WARN_STATUS_IN_REVIEW)
        assert started.status == "review_requested"
        with pytest.raises(ValueError):
            await import_status(session, row, "under_review", by, reason="x", announce=False)


async def test_a_pull_requests_review_decides_too(world):
    drafted = await case(world, "Drafted for a pull request")
    async with world.factory() as session:
        (await session.get(ManagedTestCase, drafted)).pr_draft_decision = "accepted"
        await session.commit()
    content = edited(await exported(world), lambda rows: rows["Drafted for a pull request"].update({"Status": "approved"}))
    answer = await upload(world, content, by=world.admin, apply_status=True, dry_run=False)
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"]) == ("unchanged", [v.IMPORT_WARN_STATUS_IN_REVIEW])
    assert (await stored(world, drafted)).status == "draft"


async def test_each_imported_status_brings_its_own_facts_and_clears_the_others(world):
    one = await case(world, "Moved about")
    facts = ("needs_update_reason", "deprecation_reason", "deprecated_by_id", "archived_by_id")
    async with world.factory() as session:
        row, by = await session.get(ManagedTestCase, one), await session.get(User, world.admin.id)
        found = {}
        for status in ("needs_update", "deprecated", "active", "archived", "draft"):
            await import_status(session, row, status, by, reason="from the file", announce=False)
            found[status] = {fact: getattr(row, fact) for fact in facts if getattr(row, fact) is not None}
            assert (row.deprecated_at is not None, row.archived_at is not None) == (status == "deprecated", status == "archived")
    assert found == {
        "needs_update": {"needs_update_reason": "from the file"},
        "deprecated": {"deprecation_reason": "from the file", "deprecated_by_id": world.admin.id},
        "active": {}, "archived": {"archived_by_id": world.admin.id}, "draft": {},
    }


# ── one case has a reference ─────────────────────────────────────────────────


async def test_two_cases_cannot_have_one_reference(world):
    first = await case(world, "First", external_ref=" TestRail :C1 ")
    assert (await stored(world, first)).external_ref == "testrail:C1"
    taken = await call(world, "POST", "/cases", expect=409, json={
        "project_id": str(world.project.id), "title": "Second", "external_ref": "testrail:C1"})
    assert taken["detail"] == v.EXTERNAL_REF_TAKEN.format(ref="testrail:C1", title="First")
    bad = await call(world, "POST", "/cases", expect=422, json={
        "project_id": str(world.project.id), "title": "Second", "external_ref": "C1"})
    assert v.EXTERNAL_REF_INVALID in json.dumps(bad)
    second = await case(world, "Second")
    await call(world, "PATCH", f"/cases/{second}", expect=409, json={"expected_version": 1, "external_ref": "TESTRAIL:C1"})
    same = await call(world, "PATCH", f"/cases/{first}", json={"expected_version": 1, "external_ref": "testrail:C1"})
    assert same["external_ref"] == "testrail:C1"
    cleared = await call(world, "PATCH", f"/cases/{first}", json={"expected_version": same["version"], "external_ref": ""})
    assert cleared["external_ref"] is None
    moved = await call(world, "PATCH", f"/cases/{second}", json={"expected_version": 1, "external_ref": "testrail:C1"})
    assert moved["external_ref"] == "testrail:C1"
    found = await call(world, "GET", "/cases", params={"project_id": str(world.project.id), "search": "C1"})
    assert [item["title"] for item in found["items"]] == ["Second"]
    other = await call(world, "POST", "/cases", user=world.outsider, expect=201, json={
        "project_id": str(world.other.id), "title": "Another project", "external_ref": "testrail:C1"})
    assert other["external_ref"] == "testrail:C1"


async def test_two_requests_at_the_same_moment_get_one_reference_and_one_refusal(world, monkeypatch):
    from app.services import test_case_external_ref as refs

    async def _looked_a_moment_ago(*_args, **_kwargs):
        return None                                  # both looked before the other was saved

    monkeypatch.setattr(refs, "require_free", _looked_a_moment_ago)

    async def _create(title):
        async with client(world, world.tess) as http:
            answer = await http.post("/api/v1/test-management/cases", json={
                "project_id": str(world.project.id), "title": title, "external_ref": "jira:QA-1"})
        return answer.status_code, answer.json().get("detail")

    answers = sorted(await asyncio.gather(_create("One of two"), _create("Two of two")), key=lambda one: one[0])
    assert answers == [(201, None), (409, v.EXTERNAL_REF_TAKEN_RACE.format(ref="jira:QA-1"))]

    async def _edit(case_id):
        async with client(world, world.tess) as http:
            answer = await http.patch(f"/api/v1/test-management/cases/{case_id}", json={
                "expected_version": 1, "external_ref": "jira:QA-2"})
        return answer.status_code, answer.json().get("detail")

    both = [await case(world, title) for title in ("One to edit", "Two to edit")]
    answers = sorted(await asyncio.gather(*map(_edit, both)), key=lambda one: one[0])
    assert answers == [(200, None), (409, v.EXTERNAL_REF_TAKEN_RACE.format(ref="jira:QA-2"))]


async def test_an_edit_from_a_file_keeps_the_rules_of_an_edit_on_the_page(world):
    one = await case(world, "Ruled")
    async with world.factory() as session:
        with pytest.raises(HTTPException) as refused:
            await update_managed_test_case(
                session, uuid.UUID(str(one)), ManagedTestCaseUpdate(expected_version=1, priority="whatever"),
                await session.get(User, world.tess.id), change_type="imported")
    assert refused.value.status_code == 422 and "priority must be" in refused.value.detail


async def test_a_copy_and_an_old_version_leave_the_reference_where_it_is(world):
    one = await case(world, "Original", external_ref="testrail:C1")
    await call(world, "PATCH", f"/cases/{one}", json={"expected_version": 1, "external_ref": "testrail:C2"})
    copy = await call(world, "POST", f"/cases/{one}/clone", expect=201, json={})
    assert (await stored(world, copy["id"])).external_ref is None
    await call(world, "POST", f"/cases/{one}/restore", json={"version": 1, "expected_version": 2})
    assert (await stored(world, one)).external_ref == "testrail:C2"
