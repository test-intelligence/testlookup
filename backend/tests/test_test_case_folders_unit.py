"""TM-6 L1, L5 and TM-9 B6 through the real routes, in memory: folders of the test case library, and clones.

What only PostgreSQL has (two people at once, locks, what a deleted row leaves behind) is tested in
``tests/integration/test_test_case_folders_postgres.py``.
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.deps import get_current_active_user, get_db
from app.core.test_library_vocab import FOLDER_HEADER, REQUIREMENTS_HEADER
from app.models.postgres import (
    ManagedTestCase, ProjectMember, TestCaseFolder, TestCaseVersion, TestPlan, TestPlanItem, User, UserRole,
)
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.routers import test_management
from app.services import test_case_export_service as export_service
from app.services import test_case_folder_service as service
from app.services import test_case_folder_vocab as vocab
from app.services.test_case_export_job_service import clean_filters
from tests.requirement_unit_world import add, case, requirement_world

PREFIX = "/api/v1/test-management"
SHOP = "7d1f2c1e-0000-4000-8000-000000000001"


@pytest.fixture
async def world(monkeypatch):
    async with requirement_world(monkeypatch) as made:
        made.on |= {vocab.FLAG, "test_baselines"}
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
    return answer.content if raw else answer.json()


async def folder(world, name, parent=None, *, expect=201, by=None, project=None):
    return await call(world, "POST", "/folders", by=by, expect=expect, json={
        "project_id": str((project or world.project).id), "name": name, "parent_id": parent})


async def tree(world):
    return await call(world, "GET", "/folders", by=world.vera, params={"project_id": str(world.project.id)})


async def paths(world):
    return [item["path"] for item in (await tree(world))["items"]]


async def listed(world, *, expect=200, **params):
    answer = await call(world, "GET", "/cases", expect=expect, params={"project_id": str(world.project.id), **params})
    return sorted(item["title"] for item in answer["items"]) if expect == 200 else answer["detail"]


async def move(world, folder_id, *cases, expect=200):
    return await call(world, "POST", "/cases/bulk", expect=expect, json={
        "project_id": str(world.project.id), "case_ids": [str(one.id) for one in cases], "action": "move_to_folder",
        "folder_id": folder_id})


async def rows(world, model, *where):
    async with world.maker() as db:
        return list((await db.execute(select(model).where(*where))).scalars())


async def row(world, one):
    return (await rows(world, ManagedTestCase, ManagedTestCase.id == one.id))[0]


# ── the words ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("written, stored", [
    ("Shop / Cards", "Shop/Cards"), ("/Shop//Cards/", "Shop/Cards"), ("  Shop ", "Shop"), ("", ""), (" / ", ""),
])
def test_a_written_path(written, stored):
    assert "/".join(vocab.split_path(written)) == stored


@pytest.mark.parametrize("name, reason", [
    ("", vocab.NAME_EMPTY), ("a/b", vocab.NAME_SLASH), ("a\u0007b", vocab.NAME_CONTROL), ("x" * 101, vocab.NAME_TOO_LONG),
])
def test_a_name_that_is_refused(name, reason):
    with pytest.raises(vocab.FolderNameError) as refused:
        vocab.clean_name(name)
    assert str(refused.value) == reason


# ── the tree ─────────────────────────────────────────────────────────────────


async def test_a_tree_is_built_changed_and_taken_apart(world):
    shop = await folder(world, " Shop ")
    pay = await folder(world, "Payments", shop["id"])
    cards = await folder(world, "Cards", pay["id"])
    assert (cards["path"], cards["depth"], cards["parent_id"]) == ("Shop/Payments/Cards", 3, pay["id"])
    one = await case(world, "Pay by card", folder_id=uuid.UUID(cards["id"]))
    two = await case(world, "Pay by cheque", folder_id=uuid.UUID(pay["id"]))

    assert (await call(world, "PATCH", f"/folders/{pay['id']}", json={"name": "Paying"}))["path"] == "Shop/Paying"
    assert (await call(world, "PATCH", f"/folders/{pay['id']}", json={"parent_id": None}))["depth"] == 1
    assert await paths(world) == ["Paying", "Paying/Cards", "Shop"]
    counts = {item["path"]: (item["depth"], item["cases"], item["cases_below"]) for item in (await tree(world))["items"]}
    assert counts == {"Paying": (1, 1, 1), "Paying/Cards": (2, 1, 0), "Shop": (1, 0, 0)}
    # What is not a change writes nothing.
    await call(world, "PATCH", f"/folders/{pay['id']}", json={"name": "Paying"})
    await call(world, "PATCH", f"/folders/{pay['id']}", json={"parent_id": shop["id"]})

    assert await call(world, "DELETE", f"/folders/{pay['id']}") == {"deleted": 2, "cases_moved": 2, "moved_to": "Shop"}
    assert await paths(world) == ["Shop"]
    assert {str((await row(world, item)).folder_id) for item in (one, two)} == {shop["id"]}
    assert (await call(world, "DELETE", f"/folders/{shop['id']}"))["moved_to"] is None
    assert (await tree(world))["without_folder"] == 2
    log = await rows(world, AuditRow, AuditRow.entity_type == vocab.ENTITY)
    assert sorted(entry.action for entry in log) == ["created"] * 3 + ["deleted"] * 2 + ["moved"] * 2 + ["renamed"]
    assert {entry.details for entry in log if entry.action == "deleted"} == {
        "1 folder in it deleted too, 2 test cases moved", "2 test cases moved"}
    assert {entry.details for entry in log if entry.action in ("moved", "renamed")} == {"1 folder in it moved too"}


async def test_the_numbers_and_the_order_of_the_tree(world):
    shop = await folder(world, "Shop")
    later = await folder(world, "Shop later")
    pay, cards = await folder(world, "Pay", shop["id"]), await folder(world, "Cards", shop["id"])
    old = await folder(world, "Old", cards["id"])
    for title, where, status in (
        ("A", pay, "active"), ("B", pay, "draft"), ("C", cards, "active"), ("D", old, "active"), ("E", later, "active"),
        # Not in the list unless they are asked for, so not in the numbers.
        ("F", old, "archived"), ("G", old, "deprecated"), ("H", None, "archived"),
    ):
        await case(world, title, status=status, folder_id=where and uuid.UUID(where["id"]))
    answer = await tree(world)
    # "Shop later" sorts before "Shop/Pay" as text; what is in Shop still comes first.
    assert [(item["path"], item["cases"], item["cases_below"]) for item in answer["items"]] == [
        ("Shop", 0, 4), ("Shop/Cards", 1, 1), ("Shop/Cards/Old", 1, 0), ("Shop/Pay", 2, 0), ("Shop later", 1, 0)]
    assert answer["without_folder"] == 0


async def test_what_the_tree_refuses(world, monkeypatch):
    top = await folder(world, "One")
    assert (await folder(world, "ONE", expect=409))["detail"] == vocab.TAKEN.format(name="One")
    assert (await folder(world, "a/b", expect=422))["detail"] == vocab.NAME_SLASH
    assert (await folder(world, "Lost", str(uuid.uuid4()), expect=422))["detail"] == vocab.NOT_IN_PROJECT
    parent = top
    for level in range(2, vocab.MAX_DEPTH + 1):
        parent = await folder(world, f"Level {level}", parent["id"])
    assert (await folder(world, "Seven", parent["id"], expect=422))["detail"] == vocab.TOO_DEEP
    for target in (top["id"], parent["id"]):
        answer = await call(world, "PATCH", f"/folders/{top['id']}", expect=409, json={"parent_id": target})
        assert answer["detail"] == vocab.INTO_ITSELF
    pair = await folder(world, "Pair")
    await folder(world, "In it", pair["id"])
    fifth = next(item for item in (await tree(world))["items"] if item["depth"] == vocab.MAX_DEPTH - 1)
    answer = await call(world, "PATCH", f"/folders/{pair['id']}", expect=422, json={"parent_id": fifth["id"]})
    assert answer["detail"] == vocab.TOO_DEEP
    monkeypatch.setattr(vocab, "MAX_FOLDERS", len(await paths(world)))
    assert (await folder(world, "One more", expect=422))["detail"] == vocab.TOO_MANY
    # A folder set-up that would pass the limit says so in its dry run, and makes nothing.
    await case(world, "Pay", suite_name="One more")
    for dry_run in (True, False):
        answer = await call(world, "POST", "/folders/set-up", expect=422, json={
            "project_id": str(world.project.id), "dry_run": dry_run})
        assert answer["detail"] == vocab.TOO_MANY
    monkeypatch.setattr(vocab, "PATH_KEY_MAX", 10)
    assert (await folder(world, "x" * 11, expect=422))["detail"] == vocab.PATH_TOO_LONG
    with pytest.raises(vocab.FolderNameError, match=vocab.PATH_TOO_LONG):
        vocab.split_path("x" * 11)


async def test_a_path_that_grows_too_long_below_a_renamed_folder(world, monkeypatch):
    top = await folder(world, "a")
    await folder(world, "b" * 40, top["id"])
    monkeypatch.setattr(vocab, "PATH_KEY_MAX", 50)
    answer = await call(world, "PATCH", f"/folders/{top['id']}", expect=422, json={"name": "c" * 20})
    assert answer["detail"] == vocab.PATH_TOO_LONG


async def test_who_may_do_what(world):
    mine = await folder(world, "Mine")
    await folder(world, "No", by=world.vera, expect=403)
    await call(world, "DELETE", f"/folders/{mine['id']}", by=world.vera, expect=403)
    await call(world, "DELETE", f"/folders/{mine['id']}", by=world.otto, expect=403)
    # A tester builds the tree; taking it apart and filling it in one go is for a QA engineer.
    tess = await add(world, User(id=uuid.uuid4(), email="tess@example.invalid", username="tess", hashed_password="x",
                                 role=UserRole.TESTER, is_active=True))
    await add(world, ProjectMember(user_id=tess.id, project_id=world.project.id, role="TESTER"))
    hers = await folder(world, "Hers", by=tess)
    await call(world, "PATCH", f"/folders/{hers['id']}", by=tess, json={"name": "Hers too"})
    await call(world, "DELETE", f"/folders/{hers['id']}", by=tess, expect=403)
    await call(world, "POST", "/folders/set-up", by=tess, expect=403, json={"project_id": str(world.project.id)})
    assert (await call(world, "PATCH", f"/folders/{uuid.uuid4()}", expect=404, json={"name": "x"}))["detail"] == vocab.NOT_FOUND
    assert (await call(world, "GET", "/folders", expect=422))["detail"] == vocab.NEEDS_PROJECT
    world.on.discard(vocab.FLAG)
    for method, path in (("GET", f"/folders?project_id={world.project.id}"), ("DELETE", f"/folders/{mine['id']}")):
        assert (await call(world, method, path, expect=404))["detail"] == vocab.OFF


# ── cases in folders ─────────────────────────────────────────────────────────


async def test_a_move_is_not_an_edit(world):
    shop, shelf = await folder(world, "Shop"), await folder(world, "Shelf")
    one = await case(world, "One", suite_name="api", updated_at=world.t0)
    two = await case(world, "Two", status="archived")
    answer = await move(world, shop["id"], one, two)
    assert (answer["changed"], answer["unchanged"]) == (2, 0)
    after = await row(world, one)
    assert (str(after.folder_id), after.suite_name, after.version, after.status) == (shop["id"], "api", 1, "active")
    worked_on = after.updated_at
    assert worked_on.replace(tzinfo=None) == world.t0.replace(tzinfo=None)
    assert (await move(world, shop["id"], one))["unchanged"] == 1
    log = await rows(world, AuditRow, AuditRow.entity_type == "test_case", AuditRow.action == "moved")
    assert sorted((entry.old_values["folder"], entry.new_values["folder"]) for entry in log if entry.entity_id == one.id) == [
        (None, "Shop")]

    alone = await call(world, "PATCH", f"/cases/{one.id}", json={"folder_id": shelf["id"], "expected_version": 1})
    assert (alone["folder_path"], alone["version"]) == ("Shelf", 1)
    assert (await row(world, one)).updated_at == worked_on
    both = await call(world, "PATCH", f"/cases/{one.id}", json={
        "folder_id": None, "objective": "Money is taken", "expected_version": 1})
    assert (both["folder_id"], both["folder_path"], both["version"]) == (None, None, 2)
    assert (await move(world, str(uuid.uuid4()), one, expect=422))["detail"] == vocab.NOT_IN_PROJECT
    world.on.discard(vocab.FLAG)
    assert (await move(world, shop["id"], one, expect=404))["detail"] == vocab.OFF
    # Out of a folder is allowed all the same: it is where every case is without them.
    assert (await move(world, None, one))["unchanged"] == 1


async def test_the_history_says_where_a_case_was(world):
    shop = await folder(world, "Shop")
    made = await call(world, "POST", "/cases", expect=201, json={
        "project_id": str(world.project.id), "title": "Pay by card", "folder_id": shop["id"]})
    await call(world, "PATCH", f"/cases/{made['id']}", json={
        "folder_id": None, "objective": "Money is taken", "expected_version": 1})

    async def where():
        found = await call(world, "GET", f"/cases/{made['id']}/history")
        return {entry["version"]: entry["folder_path"] for entry in found}

    assert await where() == {1: "Shop", 2: None}
    await call(world, "DELETE", f"/folders/{shop['id']}")
    assert await where() == {1: vocab.DELETED_FOLDER_LABEL, 2: None}


async def test_a_new_case_starts_in_a_folder(world):
    shop = await folder(world, "Shop")
    body = {"project_id": str(world.project.id), "title": "Pay by card"}
    made = await call(world, "POST", "/cases", expect=201, json={**body, "folder_id": shop["id"]})
    assert (made["folder_id"], made["folder_path"]) == (shop["id"], "Shop")
    (version,) = await rows(world, TestCaseVersion, TestCaseVersion.test_case_id == uuid.UUID(made["id"]))
    assert str(version.folder_id) == shop["id"]
    theirs = await folder(world, "Theirs", by=world.otto, project=world.other)
    for wrong in (str(uuid.uuid4()), theirs["id"]):
        answer = await call(world, "POST", "/cases", expect=422, json={**body, "folder_id": wrong})
        assert answer["detail"] == vocab.NOT_IN_PROJECT
        answer = await call(world, "PATCH", f"/cases/{made['id']}", expect=422, json={"folder_id": wrong, "expected_version": 1})
        assert answer["detail"] == vocab.NOT_IN_PROJECT
        one = SimpleNamespace(id=made["id"])
        assert (await move(world, wrong, one, expect=422))["detail"] == vocab.NOT_IN_PROJECT


async def test_the_list_filter(world):
    shop = await folder(world, "Shop")
    cards = await folder(world, "Cards", shop["id"])
    later = await folder(world, "Shop later")
    for title, where in (("Top", shop), ("Inside", cards), ("Loose", None), ("Another folder's", later)):
        await case(world, title, folder_id=where and uuid.UUID(where["id"]))
    assert await listed(world, folder=shop["id"]) == ["Inside", "Top"]
    assert await listed(world, folder=shop["id"], subfolders="false") == ["Top"]
    assert await listed(world, folder="none") == ["Loose"]
    # A row that comes from automation is in no folder, so it is no answer to this question, and the answer says so.
    answer = await call(world, "GET", "/cases", params={
        "project_id": str(world.project.id), "folder": "none", "include_automation": "true"})
    assert (answer["total"], answer["automation_rows_excluded"]) == (1, True)
    assert await listed(world, folder="shop", expect=422) == vocab.FILTER_INVALID
    assert await listed(world, folder=str(uuid.uuid4()), expect=422) == vocab.NOT_IN_PROJECT
    # An administrator may list every project's cases at once, but not by folder.
    admin = await add(world, User(id=uuid.uuid4(), email="ada@example.invalid", username="ada", hashed_password="x",
                                  role=UserRole.ADMIN, is_active=True))
    answer = await call(world, "GET", "/cases", by=admin, expect=422, params={"folder": "none"})
    assert answer["detail"] == vocab.FILTER_NEEDS_PROJECT


async def test_a_baseline_of_one_folder(world):
    shop = await folder(world, "Shop")
    await case(world, "Front", folder_id=uuid.UUID(shop["id"]))
    await case(world, "Back")
    for source, said in (
        ({"folder": shop["id"], "subfolders": True}, "Folder: Shop"),
        ({"folder": shop["id"], "subfolders": False}, "Folder: Shop (without the folders below it)"),
        ({"folder": "none"}, "Folder: none"),
    ):
        preview = await call(world, "POST", "/baselines/preview", json={
            "project_id": str(world.project.id), "source": {"kind": "filter", **source}})
        assert (preview["count"], preview["source_label"].endswith(said)) == (1, True), preview["source_label"]


def test_a_filter_kept_for_later():
    """An export job and a saved view keep the folder, and whether what is below it counts."""
    assert clean_filters({"folder": SHOP, "subfolders": False, "search": " "}) == {"folder": SHOP, "subfolders": False}
    assert clean_filters({"folder": SHOP, "subfolders": True}) == {"folder": SHOP}
    assert clean_filters({"subfolders": False}) == {}


# ── files ────────────────────────────────────────────────────────────────────


async def _file(world, fmt, **params):
    return await call(world, "GET", "/cases/export/v2", raw=True, params={
        "project_id": str(world.project.id), "format": fmt, **params})


async def test_the_exports_end_with_the_folder(world):
    shop = await folder(world, "Shop")
    cards = await folder(world, "Cards", shop["id"])
    await case(world, "Pay by card", folder_id=uuid.UUID(cards["id"]))
    await case(world, "Loose")
    lines = list(csv.DictReader(io.StringIO((await _file(world, "csv")).decode("utf-8-sig"))))
    assert tuple(lines[0]) == (*export_service.V2_HEADERS, REQUIREMENTS_HEADER, FOLDER_HEADER)
    assert {line["Title"]: line[FOLDER_HEADER] for line in lines} == {"Pay by card": "Shop/Cards", "Loose": ""}
    assert b"Loose" not in await _file(world, "csv", folder=shop["id"])

    jsonschema = pytest.importorskip("jsonschema")
    published = Path(__file__).resolve().parents[2] / "contracts/test-management/test-cases-export.v1.schema.json"
    check = jsonschema.Draft202012Validator(json.loads(published.read_text(encoding="utf-8")))
    document = json.loads(await _file(world, "json"))
    check.validate(document)
    assert {one["title"]: one["folder_path"] for one in document["cases"]} == {"Pay by card": "Shop/Cards", "Loose": None}
    world.on.discard(vocab.FLAG)
    document = json.loads(await _file(world, "json"))
    check.validate(document)
    assert "folder_path" not in document["cases"][0]


async def _upload(world, content, **params):
    return await call(world, "POST", "/cases/import", files={"file": ("cases.csv", content.encode())}, params={
        "project_id": str(world.project.id), **{name: str(value).lower() for name, value in params.items()}})


async def test_an_import_makes_the_folders_it_names(world):
    await folder(world, "Shop")
    content = "Title,Folder path\nPay by card,Shop / Cards\nPay by voucher,SHOP/cards\nLoose,\nWrong,a/b/c/d/e/f/g\n"
    report = await _upload(world, content)
    assert (report["new_folders"], await paths(world)) == (["Shop/Cards"], ["Shop"])
    assert report["rows"][3]["reasons"] == [f"Folder path: {vocab.TOO_DEEP}"]
    done = await _upload(world, content, dry_run=False)
    assert (done["summary"]["created"], done["new_folders"]) == (3, ["Shop/Cards"])
    assert [(item["path"], item["cases"]) for item in (await tree(world))["items"]] == [("Shop", 0), ("Shop/Cards", 2)]

    # Update: the folder of a case that is there already, by its id.
    lines = list(csv.DictReader(io.StringIO((await _file(world, "csv")).decode("utf-8-sig"))))
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(lines[0]))
    writer.writeheader()
    writer.writerows({**line, FOLDER_HEADER: "Shop" if line["Title"] == "Loose" else line[FOLDER_HEADER]} for line in lines)
    done = await _upload(world, out.getvalue(), mode="upsert", dry_run=False)
    assert {line["title"]: (line["outcome"], line["changed_fields"]) for line in done["rows"]} == {
        "Pay by card": ("unchanged", []), "Pay by voucher": ("unchanged", []), "Loose": ("updated", ["folder_path"])}
    (moved,) = await rows(world, ManagedTestCase, ManagedTestCase.title == "Loose")
    assert (await service_path(world, moved), moved.version) == ("Shop", 1)

    world.on.discard(vocab.FLAG)
    report = await _upload(world, "Title,Folder path\nAnother,Shop\n")
    assert (report["headers"]["unknown"], report["new_folders"]) == ([FOLDER_HEADER], [])


async def service_path(world, one):
    async with world.maker() as db:
        return (await service.paths_of(db, [one.folder_id])).get(one.folder_id)


# ── folders from what the cases have (B6) ────────────────────────────────────


async def test_folders_from_the_suites_and_from_the_feature_areas(world, monkeypatch):
    for title, suite, area in (
        ("One", "api/pay", "Payments"), ("Two", "API/Pay", None), ("Three", "web", "Payments"), ("Four", None, None),
        ("Five", "a/b/c/d/e/f/g", None),
    ):
        await case(world, title, suite_name=suite, feature_area=area)
    kept = await folder(world, "By hand")
    await case(world, "Six", suite_name="web", folder_id=uuid.UUID(kept["id"]))
    body = {"project_id": str(world.project.id)}
    monkeypatch.setattr(vocab, "SETUP_MAX_CASES", 4)
    answer = await call(world, "POST", "/folders/set-up", expect=422, json=body)
    assert answer["detail"] == vocab.SETUP_TOO_MANY.format(count="5")
    monkeypatch.setattr(vocab, "SETUP_MAX_CASES", 5)
    areas = await call(world, "POST", "/folders/set-up", json={**body, "source": "feature_area"})
    assert areas["folders"] == [{"path": "Payments", "cases": 2, "new": True}]
    report = await call(world, "POST", "/folders/set-up", json=body)
    assert (report["dry_run"], report["folders_new"], report["cases"], report["without_value"]) == (True, 3, 3, 1)
    assert report["left_out"] == [{"value": "a/b/c/d/e/f/g", "cases": 1, "reason": vocab.TOO_DEEP}]
    assert await paths(world) == ["By hand"]
    done = await call(world, "POST", "/folders/set-up", json={**body, "dry_run": False})
    assert {**done, "dry_run": True} == report
    counts = {item["path"].lower(): item["cases"] for item in (await tree(world))["items"]}
    # What somebody put in a folder stays there.
    assert counts == {"api": 0, "api/pay": 2, "by hand": 1, "web": 1}
    answer = await call(world, "POST", "/folders/set-up", expect=422, json={**body, "source": "tags"})
    assert answer["detail"] == vocab.SETUP_SOURCE_INVALID


# ── clones ───────────────────────────────────────────────────────────────────


async def test_a_case_is_cloned_without_what_belongs_to_the_original(world):
    shop = await folder(world, "Shop")
    original = await case(
        world, "Pay by card", status="approved", version=4, suite_name="api", folder_id=uuid.UUID(shop["id"]),
        tags=["smoke"], is_automated=True, automation_status="automated", assignee_id=world.lena.id)
    made = await call(world, "POST", f"/cases/{original.id}/clone", expect=201)
    assert (made["title"], made["status"], made["version"], made["folder_path"]) == ("Copy of Pay by card", "draft", 1, "Shop")
    assert (made["tags"], made["suite_name"]) == (["smoke"], "api")
    assert (made["is_automated"], made["automation_status"], made["assignee_id"]) == (False, "not_automated", None)
    assert (made["cloned_from_id"], made["cloned_from_version"], made["cloned_from_title"]) == (
        str(original.id), 4, "Pay by card")
    named = await call(world, "POST", f"/cases/{original.id}/clone", expect=201, json={"title": "Pay by debit card"})
    assert named["title"] == "Pay by debit card"
    long = await case(world, "x" * 500)
    assert len((await call(world, "POST", f"/cases/{long.id}/clone", expect=201))["title"]) == 500
    await call(world, "POST", f"/cases/{original.id}/clone", by=world.vera, expect=403)


async def test_a_plan_is_cloned_with_its_cases_and_without_its_results(world):
    one, two = await case(world, "One"), await case(world, "Two")
    plan = await add(world, TestPlan(id=uuid.uuid4(), project_id=world.project.id, name="Sprint 42", status="active",
                                     total_cases=2, executed_cases=1, passed_cases=1, version=3))
    await add(world, TestPlanItem(plan_id=plan.id, test_case_id=two.id, order_index=1, pinned_case_version=None),
              TestPlanItem(plan_id=plan.id, test_case_id=one.id, order_index=0, pinned_case_version=1,
                           priority_override="high", execution_status="passed"))
    made = await call(world, "POST", f"/plans/{plan.id}/clone", expect=201)
    assert (made["name"], made["status"], made["total_cases"], made["executed_cases"]) == ("Copy of Sprint 42", "draft", 2, 0)
    assert made["cloned_from_id"] == str(plan.id)
    copies = sorted(await rows(world, TestPlanItem, TestPlanItem.plan_id == uuid.UUID(made["id"])),
                    key=lambda item: item.order_index)
    assert [(item.test_case_id, item.pinned_case_version, item.priority_override) for item in copies] == [
        (one.id, 1, "high"), (two.id, None, None)]
    assert {item.execution_status for item in copies} <= {None, "not_run"}
    assert (await call(world, "POST", f"/plans/{plan.id}/clone", expect=201, json={"name": "Next"}))["name"] == "Next"


async def test_a_folder_row_is_the_projects_own(world):
    """The list, the counts and the filter of one project never see another one's folders."""
    theirs = await folder(world, "Theirs", by=world.otto, project=world.other)
    assert await paths(world) == []
    assert await listed(world, folder=theirs["id"], expect=422) == vocab.NOT_IN_PROJECT
    assert len(await rows(world, TestCaseFolder)) == 1
