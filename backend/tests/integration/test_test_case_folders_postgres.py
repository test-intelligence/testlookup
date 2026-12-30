"""TM-6 L1 and L5 and TM-9 B6 against real PostgreSQL, through the real test-management router.

* a tester builds a tree of folders, renames and moves them; a QA engineer
  deletes one, and no case is lost;
* a case sits in one folder beside its suite; putting it in another is audited,
  and saves no version;
* the case list, the exports, the import, a baseline and a background export
  read the same folder;
* folders are made from the suites on request, and the dry run writes nothing;
* a case and a plan are cloned as a new draft that says what it came from.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select

from app.models.postgres import (
    ManagedTestCase,
    ProjectActivityEvent,
    TestCaseAuditLog as AuditRow,
    TestCaseFolder as FolderRow,
    TestCaseVersion as CaseVersionRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestSuite as SuiteRow,
)
from app.services import feature_flags
from app.services import test_case_folder_service as service
from app.services import test_case_folder_vocab as vocab
from tests.integration.plan_run_world import add, call, case, client, plan, plan_run_world

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        flags = SimpleNamespace(on=True, baselines=True)
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            if key == vocab.FLAG:
                return flags.on
            return flags.baselines if key == "test_baselines" else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.folders = flags
        yield made


async def folder(world, name, parent=None, *, by=None, expect=201, project=None):
    return await call(world, "POST", "/folders", user=by or world.tess, expect=expect, json={
        "project_id": str((project or world.project).id), "name": name, "parent_id": parent and str(parent),
    })


async def tree(world, *, by=None, expect=200, project=None):
    return await call(world, "GET", "/folders", user=by or world.vera, expect=expect,
                      params={"project_id": str((project or world.project).id)})


async def paths(world, project=None):
    return [item["path"] for item in (await tree(world, by=world.outsider if project else None, project=project))["items"]]


async def put(world, folder_id, *case_ids, by=None, expect=200, **body):
    return await call(world, "POST", "/cases/bulk", user=by or world.tess, expect=expect, json={
        "project_id": str(world.project.id), "case_ids": [str(one) for one in case_ids], "action": "move_to_folder",
        "folder_id": folder_id and str(folder_id), **body,
    })


async def listed(world, *, by=None, expect=200, **params):
    answer = await call(world, "GET", "/cases", user=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id), **{name: str(value) for name, value in params.items()},
    })
    return sorted(item["title"] for item in answer["items"]) if expect == 200 else answer


async def stored(world, case_id):
    async with world.factory() as session:
        return await session.get(ManagedTestCase, case_id)


async def audits(world, entity_type, action=None):
    async with world.factory() as session:
        found = await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.entity_type == entity_type,
            *([AuditRow.action == action] if action else []),
        ).order_by(AuditRow.created_at, AuditRow.id))
        return found.scalars().all()


async def feed(world, event_type):
    async with world.factory() as session:
        found = await session.execute(select(ProjectActivityEvent).where(
            ProjectActivityEvent.project_id == world.project.id, ProjectActivityEvent.event_type == event_type,
        ).order_by(ProjectActivityEvent.occurred_at))
        return found.scalars().all()


async def versions(world, case_id):
    async with world.factory() as session:
        return (await session.execute(
            select(CaseVersionRow).where(CaseVersionRow.test_case_id == case_id).order_by(CaseVersionRow.version)
        )).scalars().all()


async def upload(world, content, *, name="cases.csv", by=None, expect=200, **params):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return await call(
        world, "POST", "/cases/import", user=by or world.tess, expect=expect,
        params={"project_id": str(world.project.id), **{key: str(value).lower() for key, value in params.items()}},
        files={"file": (name, data)},
    )


async def exported(world, fmt, *, by=None, expect=200, **params):
    async with client(world, by or world.vera) as http:
        response = await http.get("/api/v1/test-management/cases/export/v2", params={
            "project_id": str(world.project.id), "format": fmt, **params,
        })
    assert response.status_code == expect, response.text
    return response


def table(body: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))


# ── the tree ─────────────────────────────────────────────────────────────────


async def test_a_tree_is_built_renamed_and_moved_with_what_is_in_it(world):
    checkout = await folder(world, "  Checkout ")
    pay = await folder(world, "Payments", checkout["id"])
    cards = await folder(world, "Cards", pay["id"])
    await folder(world, "Checkout later")
    assert (cards["path"], cards["depth"]) == ("Checkout/Payments/Cards", 3)
    # A parent comes before what is in it, also beside a name that sorts between the two as plain text.
    assert await paths(world) == [
        "Checkout", "Checkout/Payments", "Checkout/Payments/Cards", "Checkout later",
    ]

    renamed = await call(world, "PATCH", f"/folders/{pay['id']}", json={"name": "Paying"})
    assert renamed["path"] == "Checkout/Paying"
    assert "Checkout/Paying/Cards" in await paths(world)
    top = await call(world, "PATCH", f"/folders/{pay['id']}", json={"parent_id": None})
    assert (top["path"], top["depth"], top["parent_id"]) == ("Paying", 1, None)
    assert await paths(world) == ["Checkout", "Checkout later", "Paying", "Paying/Cards"]
    async with world.factory() as session:
        moved = await session.get(FolderRow, uuid.UUID(cards["id"]))
        assert (moved.depth, moved.path_key, moved.parent_id) == (2, "paying/cards", uuid.UUID(pay["id"]))

    # Only the capitals of a name: allowed, although the folder "is there already".
    assert (await call(world, "PATCH", f"/folders/{pay['id']}", json={"name": "PAYING"}))["path"] == "PAYING"
    rows = await audits(world, vocab.ENTITY)
    assert [row.action for row in rows] == ["created"] * 4 + ["renamed", "moved", "renamed"]
    assert (rows[5].old_values, rows[5].new_values) == ({"path": "Checkout/Paying"}, {"path": "Paying"})
    assert rows[5].details == "1 folder in it moved too"
    # Nothing was changed: nothing is written.
    await call(world, "PATCH", f"/folders/{pay['id']}", json={"name": "PAYING"})
    assert len(await audits(world, vocab.ENTITY)) == 7


async def test_what_a_tree_refuses(world):
    top = await folder(world, "One")
    taken = await folder(world, "ONE", expect=409)
    assert taken["detail"] == vocab.TAKEN.format(name="One")
    for name, reason in (
        ("  ", vocab.NAME_EMPTY), ("a/b", vocab.NAME_SLASH), ("x" * 101, vocab.NAME_TOO_LONG),
        ("a\u0007b", vocab.NAME_CONTROL),
    ):
        assert (await folder(world, name, expect=422))["detail"] == reason
    parent = top
    for level in range(2, vocab.MAX_DEPTH + 1):
        parent = await folder(world, f"Level {level}", parent["id"])
    assert (await folder(world, "Too deep", parent["id"], expect=422))["detail"] == vocab.TOO_DEEP
    # Moving counts what is below: a folder with one inside does not fit on the last level.
    pair = await folder(world, "Pair")
    await folder(world, "Inside", pair["id"])
    last_but_one = [item for item in (await tree(world))["items"] if item["depth"] == vocab.MAX_DEPTH - 1][0]
    refused = await call(world, "PATCH", f"/folders/{pair['id']}", expect=422, json={"parent_id": last_but_one["id"]})
    assert refused["detail"] == vocab.TOO_DEEP
    refused = await call(world, "PATCH", f"/folders/{top['id']}", expect=409, json={"parent_id": parent["id"]})
    assert refused["detail"] == vocab.INTO_ITSELF
    refused = await call(world, "PATCH", f"/folders/{top['id']}", expect=409, json={"parent_id": top["id"]})
    assert refused["detail"] == vocab.INTO_ITSELF
    # A parent of another project reads like one that never was.
    theirs = await folder(world, "Theirs", by=world.outsider, project=world.other)
    for wrong in (theirs["id"], str(uuid.uuid4())):
        assert (await folder(world, "Mine", wrong, expect=422))["detail"] == vocab.NOT_IN_PROJECT


async def test_who_may_change_the_tree(world):
    mine = await folder(world, "Mine")
    await folder(world, "Nope", by=world.vera, expect=403)
    await call(world, "PATCH", f"/folders/{mine['id']}", user=world.vera, expect=403, json={"name": "Nope"})
    await call(world, "DELETE", f"/folders/{mine['id']}", user=world.tess, expect=403)
    await call(world, "POST", "/folders/set-up", user=world.tess, expect=403, json={"project_id": str(world.project.id)})
    # Someone outside the project learns nothing about it.
    await tree(world, by=world.outsider, expect=403)
    for method, body in (("PATCH", {"name": "Theirs"}), ("DELETE", None)):
        await call(world, method, f"/folders/{mine['id']}", user=world.outsider, expect=403, json=body)
    answer = await call(world, "PATCH", f"/folders/{uuid.uuid4()}", expect=404, json={"name": "Nowhere"})
    assert answer["detail"] == vocab.NOT_FOUND
    assert (await call(world, "GET", "/folders", user=world.vera, expect=422))["detail"] == vocab.NEEDS_PROJECT
    world.folders.on = False
    for method, path in (("GET", f"/folders?project_id={world.project.id}"), ("DELETE", f"/folders/{mine['id']}")):
        assert (await call(world, method, path, user=world.enzo, expect=404))["detail"] == vocab.OFF


async def test_two_folders_of_one_name_at_once(world):
    """The unique path is the last word: the second one is told, and nothing else of it is kept."""
    async with client(world, world.tess) as http:
        answers = await asyncio.gather(*(
            http.post("/api/v1/test-management/folders", json={"project_id": str(world.project.id), "name": "Race"})
            for _ in range(3)
        ))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
    assert {a.json()["detail"] for a in answers if a.status_code == 409} == {vocab.TAKEN.format(name="Race")}
    assert await paths(world) == ["Race"]
    assert len(await audits(world, vocab.ENTITY)) == 1


# ── which folder a case is in ────────────────────────────────────────────────


async def test_a_case_moves_without_a_new_version(world):
    checkout, search = await folder(world, "Checkout"), await folder(world, "Search")
    first = await case(world, "Pay by card", suite_name="api", folder_id=checkout["id"])
    second = await case(world, "Pay by voucher")
    before = await stored(world, first)
    assert (str(before.folder_id), before.suite_name, before.version) == (checkout["id"], "api", 1)
    assert [str(v.folder_id) for v in await versions(world, first)] == [checkout["id"]]

    answer = await put(world, search["id"], first, second, uuid.uuid4())
    assert (answer["changed"], answer["unchanged"], answer["not_found"], answer["skipped"]) == (2, 0, 1, 0)
    after = await stored(world, first)
    assert (str(after.folder_id), after.suite_name) == (search["id"], "api")
    assert (after.version, after.status, after.updated_at) == (1, before.status, before.updated_at)
    assert len(await versions(world, first)) == 1
    rows = {row.entity_id: row for row in await audits(world, "test_case", "moved")}
    assert (rows[first].old_values, rows[first].new_values) == ({"folder": "Checkout"}, {"folder": "Search"})
    assert (rows[second].old_values, rows[second].new_values) == ({"folder": None}, {"folder": "Search"})
    assert rows[first].actor_id == world.tess.id
    (row,) = await feed(world, "test_case.bulk_changed")
    assert (row.context["change"], row.context["count"]) == ("folder → Search", 2)
    # Again: they are there already.
    again = await put(world, search["id"], first, second)
    assert (again["changed"], again["unchanged"]) == (0, 2)
    assert len(await audits(world, "test_case", "moved")) == 2

    # From the edit form: the folder alone is a move, together with a field it is a move and an edit.
    sent = await call(world, "PATCH", f"/cases/{first}", json={"folder_id": None, "expected_version": 1})
    assert (sent["folder_id"], sent["folder_path"], sent["version"]) == (None, None, 1)
    assert len(await feed(world, "test_case.updated")) == 1
    sent = await call(world, "PATCH", f"/cases/{first}", json={
        "folder_id": checkout["id"], "objective": "Money is taken", "expected_version": 1,
    })
    assert (sent["folder_path"], sent["version"]) == ("Checkout", 2)
    assert [v.folder_id and str(v.folder_id) for v in await versions(world, first)] == [checkout["id"], checkout["id"]]
    history = await call(world, "GET", f"/cases/{first}/history", user=world.vera)
    assert [entry["folder_path"] for entry in history] == ["Checkout", "Checkout"]


async def test_a_retired_case_and_a_changed_one_can_be_tidied_up(world):
    shelf = await folder(world, "Shelf")
    old = await case(world, "Old way to pay")
    async with world.factory() as session:
        (await session.get(ManagedTestCase, old)).status = "archived"
        await session.commit()
    answer = await put(world, shelf["id"], old, expected_versions={str(old): 7})
    assert [item["outcome"] for item in answer["results"]] == ["changed"]
    assert str((await stored(world, old)).folder_id) == shelf["id"]
    # The numbers of the tree are those of the list, which leaves archived cases out.
    assert (await tree(world))["items"][0]["cases"] == 0


async def test_what_a_move_refuses(world):
    mine = await case(world, "Mine")
    theirs = await folder(world, "Theirs", by=world.outsider, project=world.other)
    for wrong in (theirs["id"], str(uuid.uuid4())):
        assert (await put(world, wrong, mine, expect=422))["detail"] == vocab.NOT_IN_PROJECT
        answer = await call(world, "PATCH", f"/cases/{mine}", expect=422, json={
            "folder_id": wrong, "expected_version": 1,
        })
        assert answer["detail"] == vocab.NOT_IN_PROJECT
        answer = await call(world, "POST", "/cases", expect=422, json={
            "project_id": str(world.project.id), "title": "New one", "folder_id": wrong,
        })
        assert answer["detail"] == vocab.NOT_IN_PROJECT
    home = await folder(world, "Home")
    await put(world, home["id"], mine, by=world.vera, expect=403)
    world.folders.on = False
    assert (await put(world, home["id"], mine, expect=404))["detail"] == vocab.OFF
    answer = await call(world, "PATCH", f"/cases/{mine}", expect=404, json={
        "folder_id": home["id"], "expected_version": 1,
    })
    assert answer["detail"] == vocab.OFF
    assert (await stored(world, mine)).folder_id is None
    assert await audits(world, "test_case", "moved") == []


async def test_deleting_a_folder_loses_no_case(world):
    top = await folder(world, "Shop")
    middle = await folder(world, "Checkout", top["id"])
    inner = await folder(world, "Cards", middle["id"])
    one = await case(world, "In the middle", folder_id=middle["id"])
    two = await case(world, "In the inner one", folder_id=inner["id"])
    answer = await call(world, "DELETE", f"/folders/{middle['id']}", user=world.enzo)
    assert answer == {"deleted": 2, "cases_moved": 2, "moved_to": "Shop"}
    assert await paths(world) == ["Shop"]
    assert {str((await stored(world, one)).folder_id), str((await stored(world, two)).folder_id)} == {top["id"]}
    moved = {row.entity_id: row.old_values for row in await audits(world, "test_case", "moved")}
    assert moved == {one: {"folder": "Shop/Checkout"}, two: {"folder": "Shop/Checkout/Cards"}}
    (row,) = await audits(world, vocab.ENTITY, "deleted")
    assert (row.old_values, row.new_values) == ({"path": "Shop/Checkout"}, {"cases_moved_to": "Shop"})
    assert row.details == "1 folder in it deleted too, 2 test cases moved"
    # A version saved in a folder that is gone says so.
    history = await call(world, "GET", f"/cases/{two}/history", user=world.vera)
    assert [entry["folder_path"] for entry in history] == [vocab.DELETED_FOLDER_LABEL]
    # The top folder: its cases are in none now.
    answer = await call(world, "DELETE", f"/folders/{top['id']}", user=world.enzo)
    assert answer == {"deleted": 1, "cases_moved": 2, "moved_to": None}
    assert (await tree(world))["without_folder"] == 2
    await call(world, "DELETE", f"/folders/{top['id']}", user=world.enzo, expect=404)


async def test_a_move_and_a_deletion_at_once(world):
    """No case ends in a folder that is gone, and neither request fails for the other's sake."""
    for turn in range(4):
        target = await folder(world, f"Target {turn}")
        moving = [await case(world, f"Moving {turn}.{n}") for n in range(3)]
        async with client(world, world.enzo) as http:
            move, gone = await asyncio.gather(
                http.post("/api/v1/test-management/cases/bulk", json={
                    "project_id": str(world.project.id), "case_ids": [str(one) for one in moving],
                    "action": "move_to_folder", "folder_id": target["id"],
                }),
                http.delete(f"/api/v1/test-management/folders/{target['id']}"),
            )
        assert gone.status_code == 200, gone.text
        assert move.status_code in (200, 422), move.text
        assert {(await stored(world, one)).folder_id for one in moving} == {None}


# ── the readers ──────────────────────────────────────────────────────────────


async def test_the_list_is_filtered_by_folder(world):
    shop = await folder(world, "Shop_1")
    inner = await folder(world, "100% cards", shop["id"])
    await folder(world, "ShopX1")
    decoy = await folder(world, "Shop_1 b")
    for title, where in (
        ("At the top", shop), ("Inside", inner), ("Elsewhere", decoy), ("Loose", None),
    ):
        await case(world, title, **({"folder_id": where["id"]} if where else {}))
    assert await listed(world, folder=shop["id"]) == ["At the top", "Inside"]
    assert await listed(world, folder=shop["id"], subfolders="false") == ["At the top"]
    assert await listed(world, folder=inner["id"]) == ["Inside"]
    assert await listed(world, folder="none") == ["Loose"]
    assert await listed(world, folder=shop["id"], search="Inside") == ["Inside"]
    answer = await tree(world)
    counts = {item["name"]: (item["cases"], item["cases_below"]) for item in answer["items"]}
    assert counts == {"Shop_1": (1, 1), "100% cards": (1, 0), "Shop_1 b": (1, 0), "ShopX1": (0, 0)}
    assert (answer["without_folder"], answer["max_depth"]) == (1, 6)
    assert (await listed(world, folder="soon", expect=422))["detail"] == vocab.FILTER_INVALID
    theirs = await folder(world, "Theirs", by=world.outsider, project=world.other)
    assert (await listed(world, folder=theirs["id"], expect=422))["detail"] == vocab.NOT_IN_PROJECT
    one = (await call(world, "GET", "/cases", user=world.vera, params={
        "project_id": str(world.project.id), "folder": inner["id"],
    }))["items"][0]
    assert (one["folder_id"], one["folder_path"]) == (inner["id"], "Shop_1/100% cards")


async def test_the_exports_carry_the_folder_and_its_filter(world):
    shop = await folder(world, "Shop")
    cards = await folder(world, "=Cards", shop["id"])
    await case(world, "Pay by card", folder_id=cards["id"])
    await case(world, "Loose")
    rows = table((await exported(world, "csv")).content)
    assert list(rows[0])[-1] == "Folder path"
    assert {row["Title"]: row["Folder path"] for row in rows} == {"Pay by card": "Shop/=Cards", "Loose": ""}
    rows = table((await exported(world, "csv", folder=shop["id"])).content)
    assert [row["Title"] for row in rows] == ["Pay by card"]
    assert table((await exported(world, "csv", folder=shop["id"], subfolders="false")).content) == []
    document = json.loads((await exported(world, "json")).content)
    assert {one["title"]: one["folder_path"] for one in document["cases"]} == {"Pay by card": "Shop/=Cards", "Loose": None}
    # Without folders the files have no column for them.
    world.folders.on = False
    rows = table((await exported(world, "csv")).content)
    assert "Folder path" not in rows[0] and list(rows[0])[-3:] == ["Owner", "External Ref", "Requirements"]
    assert "folder_path" not in json.loads((await exported(world, "json")).content)["cases"][0]


async def test_an_import_puts_cases_in_folders(world):
    await folder(world, "Shop")
    file = "Title,Folder path\nPay by card,Shop / Cards\nPay by voucher,shop/cards/\nLoose,\nWrong,a/b/c/d/e/f/g\n"
    report = await upload(world, file)
    assert report["new_folders"] == ["Shop/Cards"]
    assert report["headers"]["unknown"] == []
    assert [row["outcome"] for row in report["rows"]] == ["create", "create", "create", "invalid"]
    assert report["rows"][3]["reasons"] == [f"Folder path: {vocab.TOO_DEEP}"]
    assert await paths(world) == ["Shop"]                                   # a dry run adds nothing

    done = await upload(world, file, dry_run=False)
    assert (done["summary"]["created"], done["new_folders"]) == (3, ["Shop/Cards"])
    assert await paths(world) == ["Shop", "Shop/Cards"]
    cards = (await tree(world))["items"][1]
    assert cards["cases"] == 2
    assert await listed(world, folder=cards["id"]) == ["Pay by card", "Pay by voucher"]
    assert await listed(world, folder="none") == ["Loose"]


async def test_an_import_moves_the_cases_it_names(world):
    shop = await folder(world, "Shop")
    away, stays, gone = [
        await case(world, title, folder_id=shop["id"]) for title in ("Moves", "Stays", "Taken out")
    ]
    rows = table((await exported(world, "csv")).content)
    for row in rows:
        row["Folder path"] = {"Moves": "Shop/New", "Stays": "SHOP", "Taken out": ""}[row["Title"]]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    report = await upload(world, out.getvalue(), mode="upsert")
    assert {row["title"]: (row["outcome"], row["changed_fields"]) for row in report["rows"]} == {
        "Moves": ("update", ["folder_path"]), "Stays": ("unchanged", []), "Taken out": ("update", ["folder_path"]),
    }
    done = await upload(world, out.getvalue(), mode="upsert", dry_run=False)
    assert (done["summary"]["updated"], done["summary"]["unchanged"]) == (2, 1)
    found = {one: await stored(world, one) for one in (away, stays, gone)}
    new = (await tree(world))["items"][1]
    assert [found[one].folder_id and str(found[one].folder_id) for one in (away, stays, gone)] == [new["id"], shop["id"], None]
    assert {row.version for row in found.values()} == {1}                   # a move is no edit
    assert len(await audits(world, "test_case", "moved")) == 2
    # The column is one the import does not know while folders are off.
    world.folders.on = False
    report = await upload(world, "Title,Folder path\nAnother,Shop\n")
    assert (report["headers"]["unknown"], report["new_folders"]) == (["Folder path"], [])


async def test_a_baseline_of_a_folder(world):
    shop = await folder(world, "Shop_front")
    await folder(world, "Cards", shop["id"])
    await case(world, "Front", folder_id=shop["id"])
    await case(world, "Back")
    made = await call(world, "POST", "/baselines", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Shop",
        "source": {"kind": "filter", "folder": shop["id"], "subfolders": False},
    })
    assert made["item_count"] == 1
    assert "Folder: Shop_front (without the folders below it)" in made["source_label"]
    answer = await call(world, "POST", "/baselines/preview", user=world.lena, expect=422, json={
        "project_id": str(world.project.id), "source": {"kind": "filter", "folder": str(uuid.uuid4())},
    })
    assert answer["detail"] == vocab.NOT_IN_PROJECT


# ── folders from what a library has (B6) ─────────────────────────────────────


async def test_folders_are_made_from_the_suites(world):
    shelf = await folder(world, "Shelf")
    kept = await case(world, "Filed", suite_name="api/payments", folder_id=shelf["id"])
    made = {
        title: await case(world, title, **({"suite_name": suite} if suite else {}))
        for title, suite in (
            ("One", "api/payments"), ("Two", "API/Payments"), ("Three", "web"), ("Four", None),
            ("Five", "a/b/c/d/e/f/g"),
        )
    }
    body = {"project_id": str(world.project.id)}
    report = await call(world, "POST", "/folders/set-up", user=world.enzo, json=body)
    assert report["folders"] == [
        {"path": "api/payments", "cases": 2, "new": True}, {"path": "web", "cases": 1, "new": True},
    ]
    assert (report["folders_new"], report["cases"], report["without_value"], report["dry_run"]) == (3, 3, 1, True)
    assert report["left_out"] == [{"value": "a/b/c/d/e/f/g", "cases": 1, "reason": vocab.TOO_DEEP}]
    assert await paths(world) == ["Shelf"]
    assert (await stored(world, made["One"])).folder_id is None

    done = await call(world, "POST", "/folders/set-up", user=world.enzo, json={**body, "dry_run": False})
    assert {**done, "dry_run": True} == report
    assert await paths(world) == ["api", "api/payments", "Shelf", "web"]
    by_path = {item["path"]: item for item in (await tree(world))["items"]}
    assert (by_path["api/payments"]["cases"], by_path["api"]["cases_below"]) == (2, 2)
    assert str((await stored(world, kept)).folder_id) == shelf["id"]
    after = await stored(world, made["One"])
    assert (after.suite_name, after.version) == ("api/payments", 1)
    assert len(await audits(world, "test_case", "moved")) == 3
    (row,) = await feed(world, "test_case.bulk_changed")
    assert (row.context["count"], row.context["change"]) == (3, "put in 2 folders")
    # A second time there is nothing left to do.
    again = await call(world, "POST", "/folders/set-up", user=world.enzo, json={**body, "dry_run": False})
    assert (again["cases"], again["folders_new"]) == (0, 0)
    assert len(await feed(world, "test_case.bulk_changed")) == 1
    answer = await call(world, "POST", "/folders/set-up", user=world.enzo, expect=422, json={**body, "source": "tags"})
    assert answer["detail"] == vocab.SETUP_SOURCE_INVALID


# ── clones (L5) ──────────────────────────────────────────────────────────────


async def test_a_case_is_cloned_as_a_new_draft(world):
    shop = await folder(world, "Shop")
    original = await case(
        world, "Pay by card", suite_name="api", folder_id=shop["id"], tags=["smoke"], priority="high",
        objective="Money is taken", is_automated=True, automation_status="automated",
        parameters=[{"name": "card", "value": "4111", "mode": "row", "masked": True}],
    )
    async with world.factory() as session:
        row = await session.get(ManagedTestCase, original)
        row.status, row.assignee_id = "approved", world.enzo.id
        await session.commit()
    made = await call(world, "POST", f"/cases/{original}/clone", expect=201)
    assert (made["title"], made["status"], made["version"]) == ("Copy of Pay by card", "draft", 1)
    assert (made["suite_name"], made["folder_path"], made["tags"], made["priority"]) == ("api", "Shop", ["smoke"], "high")
    assert (made["is_automated"], made["automation_status"], made["assignee_id"]) == (False, "not_automated", None)
    assert (made["cloned_from_id"], made["cloned_from_version"], made["cloned_from_title"]) == (
        str(original), 1, "Pay by card")
    assert made["parameters"][0]["value"] is None                            # masked, as everywhere
    clone = await stored(world, uuid.UUID(made["id"]))
    source = await stored(world, original)
    assert (clone.steps, clone.parameters, clone.author_id) == (source.steps, source.parameters, world.tess.id)
    assert (source.version, source.status) == (1, "approved")
    (first,) = await versions(world, clone.id)
    assert (first.change_summary, str(first.folder_id)) == ("Cloned from 'Pay by card' v1", shop["id"])
    rows = [row for row in await audits(world, "test_case", "created") if row.entity_id == clone.id]
    assert [row.new_values for row in rows] == [{"cloned_from": str(original), "cloned_from_version": 1}]
    assert [row.entity_id for row in await feed(world, "test_case.created")].count(str(clone.id)) == 1

    named = await call(world, "POST", f"/cases/{original}/clone", expect=201, json={"title": "Pay by debit card"})
    assert named["title"] == "Pay by debit card"
    await call(world, "POST", f"/cases/{original}/clone", expect=403, user=world.vera)
    await call(world, "POST", f"/cases/{original}/clone", expect=403, user=world.outsider)
    # The clone outlives its original, and then names none.
    async with world.factory() as session:
        await session.execute(delete(ManagedTestCase).where(ManagedTestCase.id == original))
        await session.commit()
    left = await call(world, "GET", f"/cases/{made['id']}", user=world.vera)
    assert (left["cloned_from_id"], left["cloned_from_title"], left["cloned_from_version"]) == (None, None, 1)


async def test_a_plan_is_cloned_with_its_cases(world):
    plan_id, held = await plan(world, "First", "Second", name="Sprint 42")
    third = await add(world, plan_id, await case(world, "Third"))
    async with world.factory() as session:
        item = await session.get(PlanItemRow, held["Second"][1])
        item.pinned_case_version, item.priority_override, item.execution_status = None, "high", "passed"
        row = await session.get(PlanRow, plan_id)
        row.status, row.executed_cases, row.passed_cases, row.tags = "active", 1, 1, ["sprint"]
        await session.commit()
    made = await call(world, "POST", f"/plans/{plan_id}/clone", expect=201)
    assert (made["name"], made["status"], made["total_cases"]) == ("Copy of Sprint 42", "draft", 3)
    assert (made["executed_cases"], made["passed_cases"], made["cloned_from_id"]) == (0, 0, str(plan_id))
    async with world.factory() as session:
        copies = (await session.execute(
            select(PlanItemRow).where(PlanItemRow.plan_id == uuid.UUID(made["id"])).order_by(PlanItemRow.order_index)
        )).scalars().all()
        original = await session.get(PlanRow, plan_id)
        assert (original.status, original.total_cases) == ("active", 3)
    assert [copy.test_case_id for copy in copies] == [held["First"][0], held["Second"][0], third[0]]
    assert [(copy.pinned_case_version, copy.priority_override) for copy in copies] == [(1, None), (None, "high"), (1, None)]
    assert {copy.execution_status for copy in copies} <= {None, "not_run"}
    assert [row.entity_id for row in await feed(world, "test_plan.created")].count(made["id"]) == 1
    named = await call(world, "POST", f"/plans/{plan_id}/clone", expect=201, json={"name": "Sprint 43"})
    assert named["name"] == "Sprint 43"
    await call(world, "POST", f"/plans/{plan_id}/clone", expect=403, user=world.vera)
    await call(world, "POST", f"/plans/{plan_id}/clone", expect=403, user=world.outsider)


async def test_a_project_without_folders_reads_as_before(world):
    """No folder, no column, no number: what the older readers get does not change."""
    world.folders.on = False
    made = await case(world, "Plain", suite_name="api")
    one = await call(world, "GET", f"/cases/{made}", user=world.vera)
    assert (one["folder_id"], one["folder_path"], one["cloned_from_id"]) == (None, None, None)
    assert await listed(world) == ["Plain"]
    async with world.factory() as session:
        assert await service.missing_paths(session, world.project.id, []) == []
        assert (await session.execute(select(func.count()).select_from(FolderRow).where(
            FolderRow.project_id == world.project.id))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(SuiteRow).where(
            SuiteRow.project_id == world.project.id))).scalar_one() == 1
