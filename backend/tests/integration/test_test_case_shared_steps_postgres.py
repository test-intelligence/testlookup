"""TM-6 L2 against real PostgreSQL, through the real test-management router: steps that test cases share.

* a QA engineer writes shared steps; a change of their text is a new version, which changes no test case;
* a test case takes them whole, at a version, and keeps them until it is updated; a bulk update makes a new
  version of each case, and a case that reads the same as before is not "edited since its approval";
* a test run, the exports, a clone, the history, a comparison and a restore read the steps in full;
* a file that was exported imports back with its shared steps, and a file from elsewhere with its own steps;
* shared steps that something names are kept as removed, also while somebody saves a case with them.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app.core.test_library_vocab import IMPORT_WARN_OWNER
from app.models.postgres import (
    ManagedTestCase,
    SharedStepBlock,
    SharedStepVersion,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as CaseVersionRow,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.services import feature_flags
from app.services import shared_step_service as service
from app.services import shared_step_vocab as vocab
from app.services.test_management_service import update_managed_test_case
from tests.integration.plan_run_world import add, call, client, plan_run_world, start
from tests.integration.plan_run_world import case as made_case
from tests.integration.plan_run_world import plan as made_plan

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

LOGIN = [("Open the login page", "The form is shown"), ("Sign in as a customer", "The account opens")]
LONGER = [*LOGIN, ("Close the welcome message", None)]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        flags = SimpleNamespace(on=True)
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            if key == vocab.FLAG:
                return flags.on
            return True if key in ("test_baselines", "test_case_custom_fields") else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.shared = flags
        yield made


def text_of(steps):
    return [{"action": action, "expected_result": expected} for action, expected in steps]


def own(*actions):
    return [{"step_number": number, "action": action, "expected_result": None}
            for number, action in enumerate(actions, start=1)]


def used(block, steps=LOGIN, version=None):
    """The steps of a block as a form sends them."""
    return [{"step_number": 1, "action": action, "expected_result": expected, "shared_block_id": block["id"],
             "shared_block_version": version or block["version"]} for action, expected in steps]


def numbered(*groups):
    return [{**step, "step_number": number} for number, step in enumerate((s for g in groups for s in g), start=1)]


async def shared(world, name="Log in", steps=LOGIN, *, by=None, expect=201, project=None, **more):
    return await call(world, "POST", "/shared-steps", user=by or world.enzo, expect=expect, json={
        "project_id": str((project or world.project).id), "name": name, "steps": text_of(steps), **more,
    })


async def change(world, block, *, by=None, expect=200, **body):
    if isinstance(body.get("steps"), list):
        body["steps"] = text_of(body["steps"])
    return await call(world, "PATCH", f"/shared-steps/{block['id']}", user=by or world.enzo, expect=expect,
                      json={"expected_version": block["version"], **body})


async def seen(world, block, *, by=None, expect=200):
    return await call(world, "GET", f"/shared-steps/{block['id']}", user=by or world.vera, expect=expect)


async def listed(world, *, by=None, expect=200):
    return await call(world, "GET", "/shared-steps", user=by or world.vera, expect=expect,
                      params={"project_id": str(world.project.id)})


async def new_case(world, title, steps, *, by=None, expect=201, **more):
    return await call(world, "POST", "/cases", user=by or world.tess, expect=expect, json={
        "project_id": str(world.project.id), "title": title, "steps": steps, **more,
    })


async def save(world, case_id, *, by=None, expect=200, **body):
    current = await one(world, case_id)
    return await call(world, "PATCH", f"/cases/{case_id}", user=by or world.tess, expect=expect,
                      json={"expected_version": current["version"], **body})


async def one(world, case_id):
    return await call(world, "GET", f"/cases/{case_id}", user=world.vera)


async def bulk(world, block, *case_ids, by=None, expect=200, project=None):
    return await call(world, "POST", "/cases/bulk", user=by or world.tess, expect=expect, json={
        "project_id": str((project or world.project).id), "case_ids": [str(one) for one in case_ids],
        "action": "update_shared_steps", "shared_block_id": block["id"],
    })


async def compared(world, case_id, before, after):
    answer = await call(world, "GET", f"/cases/{case_id}/diff", user=world.vera, params={"from": before, "to": after})
    return answer["changes"]


def actions(case):
    return [step["action"] for step in case["steps"]]


def links(case):
    return [step.get("shared_block_version") for step in case["steps"]]


async def audits(world):
    async with world.factory() as session:
        found = await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.entity_type == vocab.ENTITY,
        ).order_by(AuditRow.created_at, AuditRow.id))
        return found.scalars().all()


async def approved(world, case_id):
    """Approved in a project that reviews its test cases."""
    async with world.factory() as session:
        await session.execute(text("UPDATE projects SET require_case_review = true WHERE id = :id"),
                              {"id": world.project.id})
        await session.execute(text("UPDATE managed_test_cases SET status = 'approved' WHERE id = :id"), {"id": case_id})
        await session.commit()


async def exported(world, fmt, **params):
    async with client(world, world.vera) as http:
        response = await http.get("/api/v1/test-management/cases/export/v2", params={
            "project_id": str(world.project.id), "format": fmt, **params,
        })
    assert response.status_code == 200, response.text
    return response.content


def table(body):
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))


def sheet(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


async def upload(world, rows, *, project=None, by=None, **params):
    return await call(
        world, "POST", "/cases/import", user=by or world.tess,
        params={"project_id": str((project or world.project).id),
                **{key: str(value).lower() for key, value in params.items()}},
        files={"file": ("cases.csv", sheet(rows))},
    )


# ── the shared steps of a project ────────────────────────────────────────────


async def test_an_engineer_writes_shared_steps_and_everybody_reads_them(world):
    made = await shared(world, "  Log   in ", [*LOGIN, ("  ", "left out")], description=" For every signed-in test. ")
    assert (made["name"], made["version"], made["step_count"]) == ("Log in", 1, 2)
    assert (made["used_by"], made["outdated"], made["test_cases"]) == (0, 0, [])
    assert made["description"] == "For every signed-in test."
    assert made["steps"] == [
        {"step_number": 1, "action": "Open the login page", "expected_result": "The form is shown"},
        {"step_number": 2, "action": "Sign in as a customer", "expected_result": "The account opens"},
    ]
    await shared(world, "Add to basket", [("Open a product", None)])
    answer = await listed(world)
    assert [item["name"] for item in answer["items"]] == ["Add to basket", "Log in"]
    assert (answer["max_blocks"], answer["items"][1]["updated_by_name"]) == (500, "TM5 Engineer")
    assert await seen(world, made) == made

    taken = await shared(world, "LOG IN", expect=409)
    assert taken["detail"] == vocab.TAKEN.format(name="Log in")
    assert (await shared(world, " ", expect=422))["detail"] == vocab.NAME_EMPTY
    assert (await shared(world, "Nothing", [(" ", None)], expect=422))["detail"] == vocab.NO_STEPS
    assert (await shared(world, "Long", [("Wait", None)] * 51, expect=422))["detail"] == vocab.STEPS_TOO_MANY

    for person in (world.vera, world.tess, world.outsider):
        await shared(world, "Mine", by=person, expect=403)
        await change(world, made, by=person, expect=403, name="Mine")
        await call(world, "DELETE", f"/shared-steps/{made['id']}", user=person, expect=403)
    await listed(world, by=world.outsider, expect=403)
    await seen(world, made, by=world.outsider, expect=403)
    await seen(world, {"id": str(uuid.uuid4())}, expect=404)
    assert (await call(world, "GET", "/shared-steps", user=world.vera, expect=422))["detail"] == vocab.NEEDS_PROJECT


async def test_other_text_is_a_new_version_and_another_name_is_not(world):
    made = await shared(world)
    named = await change(world, made, name="Sign in", description="")
    assert (named["name"], named["version"], named["description"]) == ("Sign in", 1, None)
    longer = await change(world, named, steps=LONGER, change_summary=" The welcome message is new. ")
    assert (longer["version"], longer["step_count"]) == (2, 3)
    # The same text again, with spaces around it: nothing to save.
    same = await change(world, longer, steps=[(f" {action} ", expected) for action, expected in LONGER])
    assert same["version"] == 2

    history = await call(world, "GET", f"/shared-steps/{made['id']}/versions", user=world.vera)
    assert await call(world, "GET", f"/shared-steps/{made['id']}/versions?limit=1", user=world.vera) == history[:1]
    assert [(one["version"], one["change_summary"], one["changed_by_name"], len(one["steps"])) for one in history] == [
        (2, "The welcome message is new.", "TM5 Engineer", 3), (1, None, "TM5 Engineer", 2),
    ]
    stale = await change(world, made, steps=LOGIN, expect=409)
    assert stale["detail"] == vocab.STALE
    await shared(world, "Log in")                                          # the old name is free
    assert (await change(world, longer, name="log in", expect=409))["detail"] == vocab.TAKEN.format(name="Log in")

    rows = await audits(world)
    assert [row.action for row in rows] == ["created", "updated", "updated", "created"]
    assert (rows[1].old_values, rows[1].new_values) == ({"name": "Log in"}, {"name": "Sign in"})
    assert rows[2].old_values == {"name": "Sign in", "version": 1, "steps": 2}
    assert rows[2].new_values == {"name": "Sign in", "version": 2, "steps": 3}


async def test_the_flag_hides_them_and_the_cases_keep_theirs(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    world.shared.on = False
    for method, path, body in (
        ("GET", f"/shared-steps?project_id={world.project.id}", None), ("GET", f"/shared-steps/{made['id']}", None),
        ("GET", f"/shared-steps/{made['id']}/versions", None),
        ("PATCH", f"/shared-steps/{made['id']}", {"expected_version": 1}), ("DELETE", f"/shared-steps/{made['id']}", None),
        ("POST", "/shared-steps", {"project_id": str(world.project.id), "name": "X", "steps": text_of(LOGIN)}),
    ):
        refused = await call(world, method, path, user=world.lena, expect=404, **({"json": body} if body else {}))
        assert refused["detail"] == vocab.OFF
    assert (await new_case(world, "Another", used(made), expect=404))["detail"] == vocab.OFF
    assert (await bulk(world, made, case["id"], expect=404))["detail"] == vocab.OFF
    # The case that has them can still be edited.
    edited = await save(world, case["id"], steps=numbered(used(made), own("Pay by card")))
    assert (actions(edited)[-1], links(edited)) == ("Pay by card", [1, 1, None])
    assert edited["shared_steps"][0]["name"] == "Log in"


# ── in a test case ───────────────────────────────────────────────────────────


async def test_a_case_takes_shared_steps_whole_and_in_their_own_text(world):
    made = await shared(world)
    plain = await new_case(world, "Guest checkout", own("Open the shop"))
    assert plain["shared_steps"] is None
    assert plain["steps"] == own("Open the shop")                          # no new keys on a step of its own

    case = await new_case(world, "Pay by card", numbered(own("Open the shop"), used(made), own("Pay"), used(made)))
    assert actions(case) == [
        "Open the shop", "Open the login page", "Sign in as a customer", "Pay", "Open the login page",
        "Sign in as a customer",
    ]
    assert [step["step_number"] for step in case["steps"]] == [1, 2, 3, 4, 5, 6]
    assert case["steps"][1]["shared_block_id"] == made["id"] and links(case) == [None, 1, 1, None, 1, 1]
    assert case["shared_steps"] == [{
        "id": made["id"], "name": "Log in", "version": 1, "step_count": 2, "current_version": 1, "removed": False,
    }]
    assert (await seen(world, made))["test_cases"] == [
        {"id": case["id"], "title": "Pay by card", "status": "draft", "version": 1, "uses_versions": [1], "outdated": False},
    ]

    changed = numbered(used(made, [LOGIN[0], ("Sign in as an admin", "The account opens")]))
    assert (await new_case(world, "Changed", changed, expect=422))["detail"] == vocab.CHANGED_IN_CASE.format(name="Log in")
    assert (await new_case(world, "Half", used(made)[:1], expect=422))["detail"] == vocab.CHANGED_IN_CASE.format(name="Log in")
    unknown = {"id": str(uuid.uuid4()), "version": 1}
    assert (await new_case(world, "Unknown", used(unknown), expect=422))["detail"] == vocab.UNKNOWN
    refused = await new_case(world, "Future", used(made, version=7), expect=422)
    assert refused["detail"] == vocab.VERSION_UNKNOWN.format(name="Log in", version=7)
    half = [{key: value for key, value in step.items() if key != "shared_block_version"} for step in used(made)]
    assert vocab.HALF_A_LINK in json.dumps(await new_case(world, "Half a link", half, expect=422))

    other = await shared(world, by=world.outsider, project=world.other)
    assert (await new_case(world, "Foreign", used(other), expect=422))["detail"] == vocab.UNKNOWN


async def test_a_change_waits_until_the_case_is_updated(world):
    made = await shared(world)
    first = await new_case(world, "Pay by card", numbered(used(made), own("Pay"), used(made)))
    second = await new_case(world, "Read the invoice", numbered(used(made), own("Open the invoice")))
    third = await new_case(world, "Guest checkout", own("Open the shop"))
    newer = await change(world, made, steps=LONGER)
    assert (newer["used_by"], newer["outdated"]) == (2, 2)
    assert links(await one(world, first["id"])) == [1, 1, None, 1, 1]      # nothing moved by itself
    assert (await one(world, first["id"]))["shared_steps"][0]["current_version"] == 2

    answer = await bulk(world, newer, first["id"], third["id"], uuid.uuid4())
    assert [(row["outcome"], row["version"]) for row in answer["results"]] == [
        ("changed", 2), ("unchanged", 1), ("not_found", None),
    ]
    updated = await one(world, first["id"])
    assert links(updated) == [2, 2, 2, None, 2, 2, 2]
    assert [step["step_number"] for step in updated["steps"]] == [1, 2, 3, 4, 5, 6, 7]
    assert actions(updated)[2:4] == ["Close the welcome message", "Pay"]
    assert (await seen(world, newer))["outdated"] == 1
    items = (await listed(world))["items"]
    assert (items[0]["used_by"], items[0]["outdated"]) == (2, 1)
    assert (await bulk(world, newer, first["id"]))["unchanged"] == 1

    history = await call(world, "GET", f"/cases/{first['id']}/history", user=world.vera)
    assert history[0]["change_summary"] == 'Bulk edit: shared steps "Log in" → v2'
    assert [[use["version"] for use in version["shared_steps"]] for version in history] == [[2], [1]]
    [steps] = await compared(world, first["id"], 1, 2)
    assert steps["field"] == "steps"
    assert steps["shared_steps"] == [{"name": "Log in", "before": 1, "after": 2}]
    assert steps["steps"][0] == {
        "position": 3, "kind": "changed", "part": "action", "before": "Pay", "after": "Close the welcome message",
    }

    back = await call(world, "POST", f"/cases/{first['id']}/restore", json={"version": 1, "expected_version": 2})
    assert (links(back), back["version"]) == ([1, 1, None, 1, 1], 3)
    # A case may stay on the older version while it is edited, and may go back to one.
    await save(world, second["id"], steps=numbered(used(made), own("Open the invoice", "Read it")))
    assert links(await one(world, second["id"])) == [1, 1, None, None]

    for person in (world.vera, world.outsider):
        await bulk(world, newer, first["id"], by=person, expect=403)
    foreign = await shared(world, by=world.outsider, project=world.other)
    assert (await bulk(world, foreign, first["id"], expect=422))["detail"] == vocab.NOT_FOUND


async def test_a_retired_case_has_nothing_to_update(world):
    """It cannot be edited, so it is not offered; reinstated, it is."""
    made = await shared(world)
    states = {}
    for status in ("draft", "deprecated", "archived"):
        case = await new_case(world, f"Pay, {status}", numbered(used(made), own("Pay")))
        async with world.factory() as session:
            await session.execute(text("UPDATE managed_test_cases SET status = :status WHERE id = :id"),
                                  {"id": case["id"], "status": status})
            await session.commit()
        states[case["id"]] = status
    newer = await change(world, made, steps=LONGER)
    assert (newer["used_by"], newer["outdated"]) == (3, 1)
    assert {states[one_["id"]]: one_["outdated"] for one_ in newer["test_cases"]} == {
        "draft": True, "deprecated": False, "archived": False,
    }
    assert [(row["used_by"], row["outdated"]) for row in (await listed(world))["items"]] == [(3, 1)]


async def test_only_other_text_counts_as_an_edit_since_the_approval(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    await approved(world, case["id"])
    unlinked = await save(world, case["id"], steps=[
        {key: value for key, value in step.items() if not key.startswith("shared_")} for step in case["steps"]
    ])
    assert (links(unlinked), unlinked["version"], unlinked["shared_steps"]) == ([None, None, None], 2, None)
    assert (unlinked["status"], unlinked["edited_after_approval"]) == ("approved", False)
    [change_] = [one for one in await compared(world, case["id"], 1, 2) if one["field"] == "steps"]
    assert (change_["steps"], change_["shared_steps"]) == ([], [{"name": "Log in", "before": 1, "after": None}])

    linked = await save(world, case["id"], steps=case["steps"])
    assert (links(linked), linked["edited_after_approval"]) == ([1, 1, None], False)
    newer = await change(world, made, steps=LONGER)
    await bulk(world, newer, case["id"])
    after = await one(world, case["id"])
    assert (after["status"], after["edited_after_approval"], links(after)) == ("approved", True, [2, 2, 2, None])


async def test_a_run_a_clone_and_a_template_have_the_steps_in_full(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    plan_id, _none = await made_plan(world)
    await add(world, plan_id, uuid.UUID(case["id"]))
    run = await start(world, plan_id)
    newer = await change(world, made, steps=LONGER)
    await bulk(world, newer, case["id"])
    [item] = (await call(world, "GET", f"/plan-runs/{run['id']}/items"))["items"]
    shown = await call(world, "GET", f"/plan-runs/{run['id']}/items/{item['id']}")
    assert [(step["step_number"], step["action"], step["shared_block_version"]) for step in shown["steps"]] == [
        (1, "Open the login page", 1), (2, "Sign in as a customer", 1), (3, "Pay", None),
    ]
    assert shown["shared_steps"] == [{
        "id": made["id"], "name": "Log in", "version": 1, "step_count": 2, "current_version": 2, "removed": False,
    }]

    clone = await call(world, "POST", f"/cases/{case['id']}/clone", expect=201, json={})
    assert links(clone) == [2, 2, 2, None]
    assert (await seen(world, made))["used_by"] == 2

    template = await call(world, "POST", "/case-templates", user=world.enzo, expect=201, json={
        "project_id": str(world.project.id), "name": "Signed in", "steps": numbered(used(made), own("Then")),
    })
    assert template["shared_steps"][0]["current_version"] == 2 and links(template) == [1, 1, None]
    refused = await call(world, "PATCH", f"/case-templates/{template['id']}", user=world.enzo, expect=422,
                         json={"steps": used(made, [("Something else", None), LOGIN[1]])})
    assert refused["detail"] == vocab.CHANGED_IN_CASE.format(name="Log in")
    changed = await call(world, "PATCH", f"/case-templates/{template['id']}", user=world.enzo,
                         json={"steps": used(made, LONGER, version=2)})
    assert links(changed) == [2, 2, 2]
    [again] = (await call(world, "GET", f"/case-templates?project_id={world.project.id}", user=world.vera))["items"]
    assert again["shared_steps"] == changed["shared_steps"] and again["shared_steps"][0]["version"] == 2


# ── files ────────────────────────────────────────────────────────────────────


async def test_an_exported_file_comes_back_with_its_shared_steps(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    await new_case(world, "Guest checkout", own("Open the shop"))
    document = json.loads(await exported(world, "json"))
    by_title = {item["title"]: item for item in document["cases"]}
    assert by_title["Pay by card"]["steps"][0] == {
        "step_number": 1, "action": "Open the login page", "expected_result": "The form is shown",
        "shared_block_id": made["id"], "shared_block_version": 1,
    }
    assert set(by_title["Guest checkout"]["steps"][0]) == {"step_number", "action", "expected_result"}

    rows = {row["Title"]: row for row in table(await exported(world, "csv"))}
    answer = await upload(world, list(rows.values()), mode="upsert", dry_run=False)
    assert answer["summary"]["unchanged"] == 2 and all(not row["warnings"] for row in answer["rows"])

    # Another own step: the shared ones stay shared.
    row = dict(rows["Pay by card"])
    steps = json.loads(row["Steps JSON"])
    row["Steps JSON"] = json.dumps([*steps[:2], {**steps[2], "action": "Pay by card"}])
    answer = await upload(world, [row], mode="upsert", dry_run=False)
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"]) == ("updated", [])
    assert links(await one(world, case["id"])) == [1, 1, None]

    # Other text in a shared step: the case's own from now on, and the file's row says so.
    row["Version"] = "2"
    row["Steps JSON"] = json.dumps([{**steps[0], "action": "Open the sign-in page"}, *steps[1:]])
    planned = await upload(world, [row], mode="upsert", dry_run=True)
    assert planned["rows"][0]["warnings"] == [_unshared()]
    answer = await upload(world, [row], mode="upsert", dry_run=False)
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"]) == ("updated", [_unshared()])
    after = await one(world, case["id"])
    assert (links(after), actions(after)[0]) == ([None, None, None], "Open the sign-in page")

    # A new case from the file, in this project and in another one, where its owner cannot own a case.
    fresh = {**rows["Pay by card"], "ID": "", "Version": "", "Title": "Pay by voucher"}
    fresh["Steps JSON"] = json.dumps([*steps[:2], {**steps[2], "action": "Pay by voucher"}])
    answer = await upload(world, [fresh], dry_run=False)
    assert (answer["rows"][0]["outcome"], answer["rows"][0]["warnings"]) == ("created", [])
    assert links(await one(world, answer["rows"][0]["case_id"])) == [1, 1, None]
    abroad = await upload(world, [fresh], dry_run=False, project=world.other, by=world.outsider)
    assert (abroad["rows"][0]["outcome"], abroad["rows"][0]["warnings"]) == (
        "created", [_unshared(), IMPORT_WARN_OWNER.format(value=fresh["Owner"])],
    )


def _unshared():
    from app.core.test_library_vocab import IMPORT_WARN_SHARED_STEPS

    return IMPORT_WARN_SHARED_STEPS


async def test_an_import_while_shared_steps_are_off_makes_own_steps(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    [row] = table(await exported(world, "csv"))
    world.shared.on = False
    steps = json.loads(row["Steps JSON"])
    fresh = {**row, "ID": "", "Version": "", "Title": "Pay by voucher"}
    fresh["Steps JSON"] = json.dumps([*steps[:2], {**steps[2], "action": "Pay by voucher"}])
    edited = {**row, "Steps JSON": json.dumps([*steps[:2], {**steps[2], "action": "Pay twice"}])}
    answer = await upload(world, [fresh, edited], mode="upsert", dry_run=False)
    assert [(one["outcome"], one["warnings"]) for one in answer["rows"]] == [("created", [_unshared()]), ("updated", [])]
    assert links(await one(world, case["id"])) == [1, 1, None]
    assert links(await one(world, answer["rows"][0]["case_id"])) == [None, None, None]
    # Values that are no link are not one.
    odd = {**fresh, "Title": "Odd", "Steps JSON": json.dumps([
        {"action": "One", "shared_block_id": 7, "shared_block_version": 1},
        {"action": "Two", "shared_block_id": "not an id", "shared_block_version": 10 ** 12},
        {"action": "Three", "shared_block_id": "not an id", "shared_block_version": 1},
        {"action": "Four", "shared_block_id": made["id"], "shared_block_version": True},
    ])}
    answer = await upload(world, [odd], dry_run=False)
    assert answer["rows"][0]["outcome"] == "created"
    assert links(await one(world, answer["rows"][0]["case_id"])) == [None] * 4


# ── taken off the list ───────────────────────────────────────────────────────


async def test_shared_steps_in_use_are_kept_as_removed(world):
    made = await shared(world)
    unused = await shared(world, "Add to basket", [("Open a product", None)])
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    assert await call(world, "DELETE", f"/shared-steps/{unused['id']}", user=world.enzo) == {
        "id": unused["id"], "deleted": True, "test_cases": 0,
    }
    assert await call(world, "DELETE", f"/shared-steps/{made['id']}", user=world.enzo) == {
        "id": made["id"], "deleted": False, "test_cases": 1,
    }
    async with world.factory() as session:
        assert await session.get(SharedStepBlock, uuid.UUID(unused["id"])) is None
        left = await session.scalars(select(SharedStepVersion.block_id).where(
            SharedStepVersion.block_id == uuid.UUID(unused["id"])))
        assert left.all() == []
    assert (await listed(world))["items"] == []
    for method, path in (("GET", ""), ("GET", "/versions"), ("PATCH", ""), ("DELETE", "")):
        await call(world, method, f"/shared-steps/{made['id']}{path}", user=world.enzo, expect=404,
                   **({"json": {"expected_version": 1}} if method == "PATCH" else {}))
    kept = await one(world, case["id"])
    assert (kept["shared_steps"][0]["removed"], links(kept)) == (True, [1, 1, None])
    # They stay where they are, and no other case takes them.
    await save(world, case["id"], steps=numbered(used(made), own("Pay by card")))
    refused = await new_case(world, "Another", used(made), expect=422)
    assert refused["detail"] == vocab.REMOVED.format(name="Log in")
    assert (await bulk(world, made, case["id"], expect=422))["detail"] == vocab.NOT_FOUND
    again = await shared(world)                                            # the name is free
    assert again["id"] != made["id"]
    assert [row.action for row in await audits(world)] == ["created", "created", "deleted", "deleted", "created"]


async def test_an_old_version_alone_keeps_them_too(world):
    made = await shared(world)
    case = await new_case(world, "Pay by card", numbered(used(made), own("Pay")))
    await save(world, case["id"], steps=own("Pay"))
    gone = await call(world, "DELETE", f"/shared-steps/{made['id']}", user=world.enzo)
    assert (gone["deleted"], gone["test_cases"]) == (False, 0)
    history = await call(world, "GET", f"/cases/{case['id']}/history", user=world.vera)
    assert [version["shared_steps"] and version["shared_steps"][0]["name"] for version in history] == [None, "Log in"]
    back = await call(world, "POST", f"/cases/{case['id']}/restore", json={"version": 1, "expected_version": 2})
    assert links(back) == [1, 1, None]


async def test_a_removal_waits_for_the_case_that_is_being_saved(world):
    made = await shared(world)
    case_id = await made_case(world, "Pay by card", steps=own("Pay"))
    async with world.factory() as saving, world.factory() as removing:
        await update_managed_test_case(
            saving, case_id, ManagedTestCaseUpdate(expected_version=1, steps=used(made)), world.tess,
        )
        block = await removing.get(SharedStepBlock, uuid.UUID(made["id"]))
        waiting = asyncio.create_task(service.remove(removing, block, world.enzo))
        await _until_locked(world)
        assert not waiting.done()
        await saving.commit()
        answer = await asyncio.wait_for(waiting, 10)
        await removing.commit()
    assert (answer["deleted"], answer["test_cases"]) == (False, 1)
    assert (await one(world, case_id))["shared_steps"][0]["removed"] is True


async def test_two_changes_at_once_make_one_version_and_one_refusal(world):
    made = await shared(world)
    answers = []

    async def _one(action):
        async with client(world, world.enzo) as http:
            answers.append((await http.patch(f"/api/v1/test-management/shared-steps/{made['id']}", json={
                "expected_version": 1, "steps": text_of([(action, None)]),
            })).status_code)

    await asyncio.gather(_one("First"), _one("Second"))
    assert sorted(answers) == [200, 409]
    assert len(await call(world, "GET", f"/shared-steps/{made['id']}/versions", user=world.vera)) == 2


async def _until_locked(world):
    async with world.factory() as session:
        for _ in range(200):
            waiting = await session.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"))
            await session.rollback()
            if waiting:
                return
            await asyncio.sleep(0.02)
    raise AssertionError("nothing waits for a lock")


async def test_versions_keep_the_steps_as_they_were(world):
    """The text a version was saved with is in the version: a change of the block touches no stored row."""
    made = await shared(world)
    case = await new_case(world, "Pay by card", used(made))
    async with world.factory() as session:
        before = (await session.execute(select(CaseVersionRow.steps))).scalars().all()
    await change(world, made, steps=[("Something else", None)])
    async with world.factory() as session:
        assert (await session.execute(select(CaseVersionRow.steps))).scalars().all() == before
        row = await session.get(ManagedTestCase, uuid.UUID(case["id"]))
        assert [step["action"] for step in row.steps] == [action for action, _expected in LOGIN]
