"""TM-6 L2 through the real routes, in memory: shared steps, their versions, and the test cases that have them.

What only PostgreSQL has (two people at once, locks) is tested in
``tests/integration/test_test_case_shared_steps_postgres.py``.
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.core.deps import get_current_active_user, get_db
from app.core.test_library_vocab import IMPORT_WARN_SHARED_STEPS
from app.models.postgres import ManagedTestCase, SharedStepBlock
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.routers import test_management
from app.services import shared_step_service as service
from app.services import shared_step_vocab as vocab
from app.services.test_management_service import _definition_changed
from tests.requirement_unit_world import requirement_world

PREFIX = "/api/v1/test-management"
LOGIN = [{"action": "Open the sign-in page", "expected_result": "The form is shown"}, {"action": "Sign in"}]
LONGER = [*LOGIN, {"action": "Close the welcome message"}]


@pytest.fixture
async def world(monkeypatch):
    async with requirement_world(monkeypatch) as made:
        made.on |= {vocab.FLAG}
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


async def shared(world, name="Log in", steps=None, *, expect=201, by=None, project=None, **more):
    return await call(world, "POST", "/shared-steps", expect=expect, by=by, json={
        "project_id": str((project or world.project).id), "name": name, "steps": LOGIN if steps is None else steps, **more})


async def change(world, block, *, expect=200, **body):
    return await call(world, "PATCH", f"/shared-steps/{block['id']}", expect=expect,
                      json={"expected_version": block["version"], **body})


async def listed(world, *, by=None, expect=200):
    return await call(world, "GET", "/shared-steps", by=by or world.vera, expect=expect,
                      params={"project_id": str(world.project.id)})


def used(block, steps=None, version=None):
    return [{**step, "shared_block_id": block["id"], "shared_block_version": version or block["version"]}
            for step in (block["steps"] if steps is None else steps)]


def numbered(*steps):
    return [{**step, "step_number": number} for number, step in enumerate(steps, start=1)]


async def new_case(world, *steps, expect=201, title="Pay by card", **more):
    return await call(world, "POST", "/cases", expect=expect, json={
        "project_id": str(world.project.id), "title": title, "steps": numbered(*steps), **more})


async def save(world, case, *, expect=200, **body):
    return await call(world, "PATCH", f"/cases/{case['id']}", expect=expect, json={"expected_version": case["version"], **body})


async def bulk(world, block_id, *cases, expect=200):
    return await call(world, "POST", "/cases/bulk", expect=expect, json={
        "project_id": str(world.project.id), "case_ids": [case["id"] for case in cases],
        "action": "update_shared_steps", **({} if block_id is None else {"shared_block_id": block_id})})


def links(case):
    return [step.get("shared_block_version") for step in case["steps"]]


async def audits(world, entity=vocab.ENTITY):
    async with world.maker() as db:
        rows = (await db.execute(select(AuditRow).where(AuditRow.entity_type == entity))).scalars().all()
    return [(row.action, row.old_values, row.new_values) for row in sorted(rows, key=lambda row: row.created_at)]


async def count(world, model):
    async with world.maker() as db:
        return len((await db.execute(select(model.id))).all())


# ── the shared steps of a project ────────────────────────────────────────────


async def test_shared_steps_and_their_versions(world):
    made = await shared(world, "  Log   in ", description=" For every shop ")
    assert (made["name"], made["description"], made["version"], made["step_count"]) == ("Log in", "For every shop", 1, 2)
    assert (made["updated_by_name"], made["test_cases"]) == ("Lena Lead", [])
    assert made["steps"][1] == {"step_number": 2, "action": "Sign in", "expected_result": None}

    same = await change(world, made, name="Log in", description="For every shop", steps=LOGIN)
    assert same["version"] == 1
    renamed = await change(world, made, name="LOG IN", description=None)
    assert (renamed["name"], renamed["description"], renamed["version"]) == ("LOG IN", None, 1)
    newer = await change(world, renamed, steps=LONGER, change_summary=" The message is new ")
    assert (newer["version"], newer["step_count"]) == (2, 3)
    assert (await change(world, renamed, name="Sign in", expect=409))["detail"] == vocab.STALE

    versions = await call(world, "GET", f"/shared-steps/{made['id']}/versions", by=world.vera)
    assert [(one["version"], len(one["steps"]), one["change_summary"], one["changed_by_name"]) for one in versions] == [
        (2, 3, "The message is new", "Lena Lead"), (1, 2, None, "Lena Lead")]
    assert len(await call(world, "GET", f"/shared-steps/{made['id']}/versions?limit=1")) == 1

    assert await audits(world) == [
        ("created", None, {"name": "Log in", "version": 1, "steps": 2}),
        ("updated", {"name": "Log in", "description": "For every shop"}, {"name": "LOG IN", "description": None}),
        ("updated", {"name": "LOG IN", "version": 1, "steps": 2}, {"name": "LOG IN", "version": 2, "steps": 3}),
    ]


async def test_what_is_not_saved(world, monkeypatch):
    made = await shared(world)
    assert (await shared(world, "LOG IN", expect=409))["detail"] == vocab.TAKEN.format(name="Log in")
    assert (await shared(world, " ", expect=422))["detail"] == vocab.NAME_EMPTY
    assert (await shared(world, "Empty", [{"action": " "}], expect=422))["detail"] == vocab.NO_STEPS
    out = await shared(world, "Log out", [{"action": "Log out"}])
    assert (await change(world, out, name="log in", expect=409))["detail"] == vocab.TAKEN.format(name="Log in")
    assert (await change(world, out, name="", steps=[], expect=422))["detail"]
    await shared(world, by=world.otto, project=world.other)
    monkeypatch.setattr(vocab, "MAX_BLOCKS", 3)
    await shared(world, "Pay")                                              # the other project's do not count
    assert (await shared(world, "One more", expect=422))["detail"] == vocab.TOO_MANY
    assert [(item["name"], item["version"]) for item in (await listed(world))["items"]] == [
        ("Log in", 1), ("Log out", 1), ("Pay", 1)]
    assert made["version"] == 1


async def test_who_may_do_what(world):
    made = await shared(world)
    for method, path, body in (
        ("POST", "", {"project_id": str(world.project.id), "name": "Mine", "steps": LOGIN}),
        ("PATCH", f"/{made['id']}", {"expected_version": 1, "name": "Mine"}), ("DELETE", f"/{made['id']}", None),
    ):
        await call(world, method, f"/shared-steps{path}", by=world.vera, expect=403, json=body)
        if path:
            await call(world, method, f"/shared-steps{path}", by=world.otto, expect=403, json=body)
    await call(world, "GET", f"/shared-steps/{made['id']}", by=world.otto, expect=403)
    await listed(world, by=world.otto, expect=403)
    assert (await call(world, "GET", f"/shared-steps/{uuid.uuid4()}", expect=404))["detail"] == vocab.NOT_FOUND
    assert (await call(world, "GET", "/shared-steps", expect=422))["detail"] == vocab.NEEDS_PROJECT
    world.on.clear()
    assert (await listed(world, expect=404))["detail"] == vocab.OFF
    await call(world, "GET", f"/shared-steps/{made['id']}", expect=404)


# ── the test cases that have them ────────────────────────────────────────────


async def test_a_change_waits_until_the_test_cases_are_updated(world):
    made = await shared(world)
    first = await new_case(world, *used(made), {"action": "Pay"}, *used(made))
    second = await new_case(world, *used(made), title="Read the invoice")
    retired = await new_case(world, *used(made), title="Pay by cheque")
    async with world.maker() as db:
        await db.execute(update(ManagedTestCase).where(ManagedTestCase.id == uuid.UUID(retired["id"])).values(status="deprecated"))
        await db.commit()
    assert first["shared_steps"] == [{
        "id": made["id"], "name": "Log in", "version": 1, "step_count": 2, "current_version": 1, "removed": False}]

    newer = await change(world, made, steps=LONGER)
    assert (newer["used_by"], newer["outdated"]) == (3, 2)
    assert [(one["title"], one["uses_versions"], one["outdated"]) for one in newer["test_cases"]] == [
        ("Pay by card", [1], True), ("Pay by cheque", [1], False), ("Read the invoice", [1], True)]

    answer = await bulk(world, made["id"], first, second)
    assert (answer["changed"], [row["version"] for row in answer["results"]]) == (2, [2, 2])
    updated = await call(world, "GET", f"/cases/{first['id']}")
    assert (links(updated), [step["step_number"] for step in updated["steps"]]) == ([2, 2, 2, None, 2, 2, 2], [1, 2, 3, 4, 5, 6, 7])
    assert (await bulk(world, made["id"], first))["unchanged"] == 1
    assert [(item["used_by"], item["outdated"]) for item in (await listed(world))["items"]] == [(3, 0)]

    changes = (await call(world, "GET", f"/cases/{first['id']}/diff", params={"from": 1, "to": 2}))["changes"]
    [steps] = [one for one in changes if one["field"] == "steps"]
    assert steps["shared_steps"] == [{"name": "Log in", "before": 1, "after": 2}]
    history = await call(world, "GET", f"/cases/{first['id']}/history")
    assert [[use["version"] for use in version["shared_steps"]] for version in history] == [[2], [1]]


async def test_a_test_case_with_two_versions_is_still_to_update(world):
    made = await shared(world)
    newer = await change(world, made, steps=LONGER)
    case = await new_case(world, *used(made), *used(newer))
    assert [(use["version"], use["current_version"]) for use in case["shared_steps"]] == [(1, 2), (2, 2)]
    [row] = (await call(world, "GET", f"/shared-steps/{made['id']}"))["test_cases"]
    assert (row["uses_versions"], row["outdated"]) == ([1, 2], True)


async def test_a_bulk_update_names_shared_steps_of_the_project(world):
    foreign = await shared(world, by=world.otto, project=world.other)
    case = await new_case(world, {"action": "Pay"})
    for block_id in (foreign["id"], str(uuid.uuid4())):
        assert (await bulk(world, block_id, case, expect=422))["detail"] == vocab.NOT_FOUND
    await bulk(world, None, case, expect=422)
    world.on.clear()
    assert (await bulk(world, foreign["id"], case, expect=404))["detail"] == vocab.OFF


async def test_the_steps_of_a_test_case_are_checked(world):
    made = await shared(world)
    other_text = used(made, [{"action": "Open another page"}, LOGIN[1]])
    assert (await new_case(world, *other_text, expect=422))["detail"] == vocab.CHANGED_IN_CASE.format(name="Log in")
    assert (await new_case(world, *used(made, version=7), expect=422))["detail"] == vocab.VERSION_UNKNOWN.format(
        name="Log in", version=7)
    foreign = await shared(world, by=world.otto, project=world.other)
    for unknown in ({**made, "id": str(uuid.uuid4())}, foreign):
        assert (await new_case(world, *used(unknown), expect=422))["detail"] == vocab.UNKNOWN
    half = {"action": "Sign in", "shared_block_id": made["id"]}
    assert vocab.HALF_A_LINK in json.dumps(await new_case(world, half, expect=422))

    case = await new_case(world, *used(made), {"action": "Pay"})
    unlinked = await save(world, case, steps=numbered(*LOGIN, {"action": "Pay"}))
    assert (links(unlinked), unlinked["shared_steps"], unlinked["version"]) == ([None, None, None], None, 2)

    has = await new_case(world, *used(made), {"action": "Pay"}, title="Pay by phone")
    world.on.clear()
    assert (await save(world, unlinked, steps=case["steps"], expect=404))["detail"] == vocab.OFF
    assert links(await save(world, has, steps=numbered(*used(made), {"action": "Pay twice"}))) == [1, 1, None]
    kept = await new_case(world, {"action": "Pay"})
    assert links(kept) == [None]


async def test_deleted_shared_steps_stay_in_the_cases_that_have_them(world):
    made, unused = await shared(world), await shared(world, "Log out", [{"action": "Log out"}])
    case = await new_case(world, *used(made), {"action": "Pay"})
    gone = await call(world, "DELETE", f"/shared-steps/{unused['id']}")
    assert (gone["deleted"], gone["test_cases"]) == (True, 0)
    kept = await call(world, "DELETE", f"/shared-steps/{made['id']}")
    assert (kept["deleted"], kept["test_cases"]) == (False, 1)
    assert ((await listed(world))["items"], await count(world, SharedStepBlock)) == ([], 1)
    assert [entry[0] for entry in await audits(world)] == ["created", "created", "deleted", "deleted"]
    for method in ("PATCH", "DELETE"):
        await call(world, method, f"/shared-steps/{made['id']}", expect=404, json={"expected_version": 1, "name": "Back"})
    assert (await call(world, "GET", f"/shared-steps/{made['id']}", expect=404))["detail"] == vocab.NOT_FOUND

    now = await call(world, "GET", f"/cases/{case['id']}")
    assert (links(now), now["shared_steps"][0]["removed"]) == ([1, 1, None], True)
    edited = await save(world, now, steps=numbered(*used(made), {"action": "Pay twice"}))     # it may keep them
    assert links(edited) == [1, 1, None]
    assert (await new_case(world, *used(made), expect=422))["detail"] == vocab.REMOVED.format(name="Log in")
    assert (await shared(world))["version"] == 1                                              # the name is free again


async def test_deleted_shared_steps_are_kept_for_an_earlier_version(world):
    made = await shared(world)
    case = await new_case(world, *used(made))
    await save(world, case, steps=numbered({"action": "Pay"}))
    gone = await call(world, "DELETE", f"/shared-steps/{made['id']}")
    assert (gone["deleted"], gone["test_cases"], await count(world, SharedStepBlock)) == (False, 0, 1)
    history = await call(world, "GET", f"/cases/{case['id']}/history")
    assert [version["shared_steps"] and version["shared_steps"][0]["name"] for version in history] == [None, "Log in"]
    back = await call(world, "POST", f"/cases/{case['id']}/restore", json={"version": 1, "expected_version": 2})
    assert (links(back), back["shared_steps"][0]["removed"]) == ([1, 1], True)


def test_steps_that_become_shared_with_the_same_text_change_no_definition():
    own = numbered(*LOGIN)
    held = SimpleNamespace(steps=[{**step, "shared_block_id": "x", "shared_block_version": 1} for step in own])
    assert not _definition_changed(held, {"steps": own})
    assert _definition_changed(held, {"steps": own[:1]})


async def test_somebody_else_was_faster(world, monkeypatch):
    """What is stored is read again under the lock, and what the database refuses reads as a name that is taken."""
    made = await shared(world)
    async with world.maker() as db:
        block = await db.get(SharedStepBlock, uuid.UUID(made["id"]))
        monkeypatch.setattr(service, "_held", _nothing)
        for attempt in (service.change(db, block, {"expected_version": 1}, world.lena), service.remove(db, block, world.lena)):
            with pytest.raises(HTTPException) as refused:
                await attempt
            assert (refused.value.status_code, refused.value.detail) == (404, vocab.GONE)
    monkeypatch.undo()
    async with world.maker() as db:
        db.add(SharedStepBlock(id=uuid.UUID(made["id"]), project_id=world.project.id, name="LOG IN", name_key="log in"))
        with pytest.raises(HTTPException) as refused:
            await service._flushed(db, "LOG IN")
        assert (refused.value.status_code, refused.value.detail) == (409, vocab.TAKEN.format(name="LOG IN"))


async def _nothing(*_args, **_kwargs):
    return None


# ── files ────────────────────────────────────────────────────────────────────


async def test_a_file_carries_shared_steps_and_brings_them_back(world):
    made = await shared(world)
    case = await new_case(world, *used(made), {"action": "Pay"})
    params = {"project_id": str(world.project.id)}
    content = await call(world, "GET", "/cases/export/v2", raw=True, params={**params, "format": "csv"})
    assert f'""shared_block_id"": ""{made["id"]}""'.encode() in content or b"shared_block_id" in content

    async def imported(body, **more):
        return await call(world, "POST", "/cases/import", params={**params, "dry_run": "false", **more},
                          files={"file": ("cases.csv", body, "text/csv")})

    renamed = content.replace(b"Pay by card", b"Pay by phone")
    answer = await imported(renamed)
    assert (answer["summary"]["created"], answer["rows"][0]["warnings"]) == (1, [])
    copy = await call(world, "GET", f"/cases/{answer['rows'][0]['case_id']}")
    assert links(copy) == [1, 1, None]

    other = content.replace(b"Pay by card", b"Pay by post").replace(b"Open the sign-in page", b"Open another page")
    answer = await imported(other)
    assert answer["rows"][0]["warnings"] == [IMPORT_WARN_SHARED_STEPS]
    assert links(await call(world, "GET", f"/cases/{answer['rows'][0]['case_id']}")) == [None, None, None]
    assert links(await call(world, "GET", f"/cases/{case['id']}")) == [1, 1, None]

    async def taken(name):
        [row] = (await imported(content.replace(b"Pay by card", name)))["rows"]
        return row["warnings"], links(await call(world, "GET", f"/cases/{row['case_id']}"))

    own = ([IMPORT_WARN_SHARED_STEPS], [None, None, None])
    world.on.clear()
    assert await taken(b"Pay by cheque") == own                          # off: no test case may start to have them
    world.on.add(vocab.FLAG)
    await call(world, "DELETE", f"/shared-steps/{made['id']}")
    assert await taken(b"Pay by cash") == own                            # deleted, the same
    changed = await imported(content.replace(b'""Pay""', b'""Pay twice""'), mode="upsert")
    assert (changed["summary"]["updated"], changed["rows"][0]["warnings"]) == (1, [])
    now = await call(world, "GET", f"/cases/{case['id']}")               # the one that has them keeps them
    assert (links(now), now["steps"][2]["action"]) == ([1, 1, None], "Pay twice")


async def test_a_file_that_updates_test_cases_says_when_shared_steps_become_their_own(world):
    """And says nothing where the steps stay as they are."""
    made = await shared(world)
    await new_case(world, *used(made), title="Has them")
    await new_case(world, *LOGIN, title="Its own")
    params = {"project_id": str(world.project.id)}
    content = await call(world, "GET", "/cases/export/v2", raw=True, params={**params, "format": "csv"})
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    for row in rows:
        steps = json.loads(row["Steps JSON"])
        for step in steps:
            if row["Title"] == "Has them":
                del step["shared_block_id"], step["shared_block_version"]
            else:
                step |= {"shared_block_id": str(uuid.uuid4()), "shared_block_version": 1}
        if row["Title"] == "Has them":
            steps[0]["action"] = "Open another page"
        row["Steps JSON"] = json.dumps(steps)
    out = io.StringIO()
    writer = csv.DictWriter(out, rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    answer = await call(world, "POST", "/cases/import", params={**params, "dry_run": "false", "mode": "upsert"},
                        files={"file": ("cases.csv", out.getvalue().encode(), "text/csv")})
    assert {row["title"]: (row["outcome"], row["warnings"]) for row in answer["rows"]} == {
        "Has them": ("updated", [IMPORT_WARN_SHARED_STEPS]), "Its own": ("unchanged", [])}
