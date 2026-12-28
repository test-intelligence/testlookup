"""TM-6 L3 and the templates of L5 against real PostgreSQL, through the real test-management router.

* a QA lead sets up the project's fields; the others read them;
* a case has values of them, saved with every version: an edit, a restore, a
  clone and the history carry them;
* the case list, a baseline, a background export and the exports read the same
  filter, and a file that was exported imports back as it was;
* a field with values is kept as removed and can be brought back; one without
  is deleted, also while somebody saves a case with a value of it;
* a template prefills a case, and loses the values of a field that is removed.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.postgres import (
    ManagedTestCase,
    TestCaseAuditLog as AuditRow,
    TestCaseFieldDefinition as FieldRow,
    TestCaseTemplate as TemplateRow,
    TestCaseVersion as CaseVersionRow,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.services import feature_flags
from app.services import test_case_field_service as service
from app.services import test_case_field_vocab as vocab
from app.services import test_case_template_service as template_service
from app.services.test_management_service import update_managed_test_case
from tests.integration.plan_run_world import STEPS, call, case, client, plan_run_world

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CONTRACT = Path(__file__).resolve().parents[3] / "contracts/test-management/test-cases-export.v1.schema.json"


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        flags = SimpleNamespace(on=True)
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            if key == vocab.FLAG:
                return flags.on
            return True if key in ("test_baselines", "test_case_folders") else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.fields = flags
        yield made


async def field(world, name, type_="text", *, by=None, expect=201, project=None, **more):
    return await call(world, "POST", "/case-fields", user=by or world.lena, expect=expect, json={
        "project_id": str((project or world.project).id), "name": name, "type": type_, **more,
    })


async def fields(world, *, by=None, expect=200, **params):
    return await call(world, "GET", "/case-fields", user=by or world.vera, expect=expect,
                      params={"project_id": str(world.project.id), **params})


async def standard(world):
    """One field of each type; the browser and the area have a value list."""
    made = {}
    for name, type_, options in (
        ("Browser", "single_choice", ["Chrome", "Firefox", "Safari"]), ("Areas", "multi_choice", ["Web", "API", "App"]),
        ("Ticket", "text", None), ("Risk", "number", None), ("Review by", "date", None), ("Expert", "user", None),
    ):
        made[name] = await field(world, name, type_, **({"options": options} if options else {}))
    return made


async def save(world, case_id, *, by=None, expect=200, **body):
    async with world.factory() as session:
        version = (await session.get(ManagedTestCase, case_id)).version
    return await call(world, "PATCH", f"/cases/{case_id}", user=by or world.tess, expect=expect,
                      json={"expected_version": version, **body})


async def stored(world, case_id):
    async with world.factory() as session:
        return await session.get(ManagedTestCase, case_id)


async def versions(world, case_id):
    async with world.factory() as session:
        return (await session.execute(
            select(CaseVersionRow).where(CaseVersionRow.test_case_id == case_id).order_by(CaseVersionRow.version)
        )).scalars().all()


async def listed(world, *wanted, by=None, expect=200, **params):
    answer = await call(world, "GET", "/cases", user=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id), "custom_field": list(wanted), **params,
    })
    return sorted(item["title"] for item in answer["items"]) if expect == 200 else answer["detail"]


async def audits(world, entity_type):
    async with world.factory() as session:
        found = await session.execute(select(AuditRow).where(
            AuditRow.project_id == world.project.id, AuditRow.entity_type == entity_type,
        ).order_by(AuditRow.created_at, AuditRow.id))
        return found.scalars().all()


async def exported(world, fmt, *, path="/cases/export/v2", by=None, expect=200, **params):
    async with client(world, by or world.vera) as http:
        response = await http.get(f"/api/v1/test-management{path}", params={
            "project_id": str(world.project.id), "format": fmt, **params,
        })
    assert response.status_code == expect, response.text
    return response.content


async def upload(world, content, *, expect=200, **params):
    return await call(
        world, "POST", "/cases/import", user=world.tess, expect=expect,
        params={"project_id": str(world.project.id), **{key: str(value).lower() for key, value in params.items()}},
        files={"file": ("cases.csv", content.encode("utf-8") if isinstance(content, str) else content)},
    )


def table(body: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))


# ── the fields of a project ──────────────────────────────────────────────────


async def test_a_lead_sets_up_the_fields_and_everybody_reads_them(world):
    made = await standard(world)
    assert [made[name]["key"] for name in made] == ["browser", "areas", "ticket", "risk", "review_by", "expert"]
    assert (made["Browser"]["options"], made["Ticket"]["options"]) == (["Chrome", "Firefox", "Safari"], [])
    answer = await fields(world)
    assert [item["name"] for item in answer["items"]] == list(made) and answer["max_fields"] == 30
    assert {item["cases"] for item in answer["items"]} == {None}

    order = [made[name]["id"] for name in ("Ticket", "Browser", "Areas", "Risk", "Review by", "Expert")]
    ordered = await call(world, "PUT", "/case-fields/order", user=world.lena,
                         json={"project_id": str(world.project.id), "field_ids": order})
    assert [item["name"] for item in ordered["items"]][:3] == ["Ticket", "Browser", "Areas"]
    refused = await call(world, "PUT", "/case-fields/order", user=world.lena, expect=422,
                         json={"project_id": str(world.project.id), "field_ids": order[1:]})
    assert refused["detail"] == vocab.ORDER_INVALID

    renamed = await call(world, "PATCH", f"/case-fields/{made['Browser']['id']}", user=world.lena, json={
        "name": "Web browser", "options": ["Chrome", "Edge"], "help_text": " The one it was written for. ",
    })
    assert (renamed["key"], renamed["name"], renamed["options"]) == ("browser", "Web browser", ["Chrome", "Edge"])
    assert renamed["help_text"] == "The one it was written for."
    assert (await field(world, "BROWSER"))["key"] == "browser_2"          # the name is free, the key is not
    # Nothing was changed: nothing is written.
    await call(world, "PATCH", f"/case-fields/{made['Browser']['id']}", user=world.lena, json={"name": "Web browser"})
    rows = await audits(world, vocab.ENTITY)
    assert [row.action for row in rows] == ["created"] * 6 + ["reordered", "updated", "created"]
    assert rows[7].old_values == {"name": "Browser", "options": ["Chrome", "Firefox", "Safari"], "help_text": None}

    for person, status in ((world.vera, 403), (world.tess, 403), (world.enzo, 403), (world.outsider, 403)):
        await field(world, "Mine", by=person, expect=status)
        await call(world, "PATCH", f"/case-fields/{made['Risk']['id']}", user=person, expect=status, json={"name": "X"})
        await call(world, "DELETE", f"/case-fields/{made['Risk']['id']}", user=person, expect=status)
    await fields(world, by=world.outsider, expect=403)
    await call(world, "PATCH", f"/case-fields/{uuid.uuid4()}", user=world.lena, expect=404, json={"name": "X"})
    assert (await call(world, "GET", "/case-fields", expect=422))["detail"] == vocab.NEEDS_PROJECT
    world.fields.on = False
    assert (await fields(world, expect=404))["detail"] == vocab.OFF
    assert (await field(world, "Late", expect=404))["detail"] == vocab.OFF


@pytest.mark.parametrize("body, status, sentence", [
    ({"name": "  "}, 422, vocab.NAME_EMPTY),
    ({"name": "x" * 101}, 422, vocab.NAME_TOO_LONG),
    ({"name": "ticket"}, 409, vocab.TAKEN.format(name="Ticket")),
    ({"name": "A", "type": "colour"}, 422, vocab.TYPE_INVALID),
    ({"name": "A", "type": "single_choice"}, 422, vocab.OPTIONS_NEEDED),
    ({"name": "A", "type": "single_choice", "options": ["x", "X"]}, 422, vocab.OPTION_TWICE.format(option="X")),
    ({"name": "A", "type": "multi_choice", "options": ["x;y"]}, 422, vocab.OPTION_SEPARATOR),
    ({"name": "A", "options": ["x"]}, 422, vocab.OPTIONS_NOT_USED),
    ({"name": "A", "help_text": "x" * 301}, 422, vocab.HELP_TOO_LONG),
])
async def test_a_field_that_is_refused(world, body, status, sentence):
    await field(world, "Ticket")
    refused = await field(world, body.pop("name"), body.pop("type", "text"), expect=status, **body)
    assert refused["detail"] == sentence
    assert [item["name"] for item in (await fields(world))["items"]] == ["Ticket"]


async def test_the_thirtieth_place_goes_to_one_of_two_people(world):
    async with world.factory() as session:
        session.add_all([
            FieldRow(project_id=world.project.id, key=f"f{number}", name=f"F{number}", name_key=f"f{number}",
                     type="text", position=number)
            for number in range(vocab.MAX_FIELDS - 1)
        ])
        await session.commit()

    async def add(name):
        async with world.factory() as session:
            try:
                await service.create(session, world.project.id, world.lena, name=name, type_="text", options=None,
                                     required=False, help_text=None)
                await asyncio.sleep(0.2)
                await session.commit()
            except HTTPException as refused:
                return refused.detail
            return None

    assert sorted([str(one) for one in await asyncio.gather(add("Left"), add("Right"))]) == sorted(["None", vocab.TOO_MANY])
    assert len((await fields(world))["items"]) == vocab.MAX_FIELDS


# ── the values of a case ─────────────────────────────────────────────────────


async def test_a_case_keeps_its_values_with_every_version(world):
    await standard(world)
    made = await call(world, "POST", "/cases", expect=201, json={
        "project_id": str(world.project.id), "title": "Pay by card", "steps": STEPS, "custom_fields": {
            "browser": "Chrome", "areas": ["API", "Web"], "ticket": "  PAY-1 ", "risk": 3.0, "review_by": "2027-01-31",
            "expert": str(world.enzo.id),
        },
    })
    first = {"browser": "Chrome", "areas": ["Web", "API"], "ticket": "PAY-1", "risk": 3, "review_by": "2027-01-31",
             "expert": str(world.enzo.id)}
    assert made["custom_fields"] == first
    assert made["custom_field_people"] == {str(world.enzo.id): "TM5 Engineer"}
    case_id = uuid.UUID(made["id"])

    # What is left out stays, a null empties, and what the case has already is no change.
    changed = await save(world, case_id, custom_fields={"browser": "Safari", "ticket": None, "risk": 3})
    second = {**{key: value for key, value in first.items() if key != "ticket"}, "browser": "Safari"}
    assert (changed["custom_fields"], changed["version"]) == (second, 2)
    same = await save(world, case_id, custom_fields={"browser": "Safari", "ticket": ""})
    assert same["version"] == 2
    kept = await versions(world, case_id)
    assert [one.custom_fields for one in kept] == [first, second]
    assert kept[1].changed_fields == ["custom_fields"] and "custom_fields" in kept[0].changed_fields

    history = await call(world, "GET", f"/cases/{case_id}/history", user=world.vera)
    assert [one["custom_fields"]["browser"] for one in history] == ["Safari", "Chrome"]
    assert history[1]["custom_field_people"] == {str(world.enzo.id): "TM5 Engineer"}
    compared = await call(world, "GET", f"/cases/{case_id}/diff", user=world.vera, params={"from": 1, "to": 2})
    assert [(change["label"], change["custom_fields"]) for change in compared["changes"]] == [("Custom fields", [
        {"key": "browser", "name": "Browser", "before": "Chrome", "after": "Safari"},
        {"key": "ticket", "name": "Ticket", "before": "PAY-1", "after": None},
    ])]

    back = await call(world, "POST", f"/cases/{case_id}/restore", json={"version": 1, "expected_version": 2})
    assert (back.get("case") or back)["custom_fields"] == first
    clone = await call(world, "POST", f"/cases/{case_id}/clone", expect=201, json={"title": "Pay by card again"})
    assert clone["custom_fields"] == first
    usage = {item["key"]: item["cases"] for item in (await fields(world, usage=True))["items"]}
    assert usage == dict.fromkeys(first, 2)


@pytest.mark.parametrize("values, sentence", [
    ({"browser": "Opera"}, vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox, Safari")),
    ({"areas": "Web"}, vocab.VALUE_CHOICES.format(name="Areas", options="Web, API, App")),
    ({"areas": ["Web", "Desk"]}, vocab.VALUE_CHOICES.format(name="Areas", options="Web, API, App")),
    ({"ticket": 7}, vocab.VALUE_TEXT.format(name="Ticket")),
    ({"ticket": "x" * 2001}, vocab.VALUE_TEXT_LONG.format(name="Ticket")),
    ({"risk": "3"}, vocab.VALUE_NUMBER.format(name="Risk")),
    ({"risk": True}, vocab.VALUE_NUMBER.format(name="Risk")),
    ({"review_by": "31.01.2027"}, vocab.VALUE_DATE.format(name="Review by")),
    ({"review_by": "2027-02-30"}, vocab.VALUE_DATE.format(name="Review by")),
    ({"expert": "nobody"}, vocab.VALUE_USER.format(name="Expert")),
    ({"colour": "red"}, vocab.UNKNOWN.format(key="colour")),
])
async def test_a_value_that_is_refused(world, values, sentence):
    await standard(world)
    body = {"project_id": str(world.project.id), "title": "Refused", "custom_fields": values}
    assert (await call(world, "POST", "/cases", expect=422, json=body))["detail"] == sentence
    case_id = await case(world, "Edited")
    assert (await save(world, case_id, expect=422, custom_fields=values))["detail"] == sentence
    bulk = {"project_id": str(world.project.id), "case_ids": [str(case_id)], "action": "set_field",
            "field": next(iter(values)), "value": next(iter(values.values()))}
    assert (await call(world, "POST", "/cases/bulk", expect=422, json=bulk))["detail"] == sentence
    assert (await stored(world, case_id)).custom_fields is None


async def test_only_somebody_of_the_project_can_be_named(world):
    await field(world, "Expert", "user")
    body = {"project_id": str(world.project.id), "title": "Named"}
    refused = await call(world, "POST", "/cases", expect=422,
                         json={**body, "custom_fields": {"expert": str(world.outsider.id)}})
    assert refused["detail"] == vocab.VALUE_USER.format(name="Expert")
    made = await call(world, "POST", "/cases", expect=201, json={**body, "custom_fields": {"expert": str(world.enzo.id)}})
    # Somebody who left: the case keeps the name until it is changed.
    async with world.factory() as session:
        await session.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": world.enzo.id})
        await session.commit()
    kept = await save(world, uuid.UUID(made["id"]), title="Named still", custom_fields={"expert": str(world.enzo.id)})
    assert kept["custom_field_people"] == {str(world.enzo.id): "TM5 Engineer"}


async def test_a_required_field_is_asked_for_when_a_case_is_made(world):
    before = await case(world, "From before")
    made = await field(world, "Ticket", required=True)
    await field(world, "Area", "multi_choice", options=["Web"], required=True)
    body = {"project_id": str(world.project.id), "title": "New"}
    refused = await call(world, "POST", "/cases", expect=422, json=body)
    assert refused["detail"] == vocab.VALUES_REQUIRED.format(names="Area, Ticket")
    refused = await call(world, "POST", "/cases", expect=422,
                         json={**body, "custom_fields": {"ticket": " ", "area": ["Web"]}})
    assert refused["detail"] == vocab.VALUE_REQUIRED.format(name="Ticket")
    new = await call(world, "POST", "/cases", expect=201,
                     json={**body, "custom_fields": {"ticket": "PAY-1", "area": ["Web"]}})
    new_id = uuid.UUID(new["id"])
    assert (await save(world, new_id, expect=422, custom_fields={"ticket": None}))["detail"] == \
        vocab.VALUE_REQUIRED.format(name="Ticket")
    # A case from before is not refused for having none, nor is its clone.
    assert (await save(world, before, title="From before, renamed"))["version"] == 2
    await call(world, "POST", f"/cases/{before}/clone", expect=201, json={"title": "Cloned"})
    # Off: nothing is asked for, a value is refused, and what there is stays.
    world.fields.on = False
    await call(world, "POST", "/cases", expect=201, json={**body, "title": "Off"})
    refused = await call(world, "POST", "/cases", expect=404, json={**body, "custom_fields": {"ticket": "PAY-2"}})
    assert refused["detail"] == vocab.OFF
    assert (await save(world, new_id, expect=404, custom_fields={"ticket": "PAY-3"}))["detail"] == vocab.OFF
    assert (await save(world, new_id, title="New, renamed"))["custom_fields"] == {"ticket": "PAY-1", "area": ["Web"]}
    world.fields.on = True
    await call(world, "PATCH", f"/case-fields/{made['id']}", user=world.lena, json={"required": False})
    assert (await save(world, new_id, custom_fields={"ticket": None}))["custom_fields"] == {"area": ["Web"]}


async def test_an_option_that_is_gone_stays_until_the_field_is_edited(world):
    made = await field(world, "Areas", "multi_choice", options=["Web", "API", "App"])
    case_id = await case(world, "Old area", custom_fields={"areas": ["Web", "App"]})
    await call(world, "PATCH", f"/case-fields/{made['id']}", user=world.lena, json={"options": ["API", "Web"]})
    assert (await save(world, case_id, custom_fields={"areas": ["App", "API"]}))["custom_fields"] == {"areas": ["API", "App"]}
    assert (await save(world, case_id, custom_fields={"areas": ["API"]}))["custom_fields"] == {"areas": ["API"]}
    refused = await save(world, case_id, expect=422, custom_fields={"areas": ["App"]})
    assert refused["detail"] == vocab.VALUE_CHOICES.format(name="Areas", options="API, Web")


async def test_a_field_is_set_for_many_cases_at_once(world):
    await standard(world)
    one, two = await case(world, "One"), await case(world, "Two", custom_fields={"browser": "Safari", "risk": 1})
    body = {"project_id": str(world.project.id), "case_ids": [str(one), str(two)], "action": "set_field",
            "field": "browser"}
    done = await call(world, "POST", "/cases/bulk", json={**body, "value": "Safari"})
    assert (done["changed"], done["unchanged"]) == (1, 1)
    assert (await versions(world, one))[-1].change_summary.endswith("Browser → Safari")
    assert ((await stored(world, one)).custom_fields, (await stored(world, two)).custom_fields) == (
        {"browser": "Safari"}, {"browser": "Safari", "risk": 1})
    emptied = await call(world, "POST", "/cases/bulk", json={**body, "value": None})
    assert emptied["changed"] == 2 and (await stored(world, one)).custom_fields is None
    named = await call(world, "POST", "/cases/bulk", json={**body, "field": "expert", "value": str(world.enzo.id)})
    assert named["changed"] == 2 and (await versions(world, one))[-1].change_summary.endswith("Expert → TM5 Engineer")
    missing = await call(world, "POST", "/cases/bulk", expect=422, json={**body, "field": None, "value": "x"})
    assert missing["detail"] == vocab.UNKNOWN.format(key="")


# ── the filter ───────────────────────────────────────────────────────────────


async def test_the_list_filters_by_every_type_of_field(world):
    await standard(world)
    enzo = str(world.enzo.id)
    await case(world, "One", custom_fields={"browser": "Chrome", "areas": ["Web", "API"], "ticket": "PAY-100%",
                                            "risk": 2, "review_by": "2027-01-31", "expert": enzo})
    await case(world, "Two", custom_fields={"browser": "Safari", "areas": ["App"], "ticket": "pay-7", "risk": 10.5,
                                            "review_by": "2027-03-01"})
    await case(world, "Three")
    for wanted, titles in {
        ("browser:Chrome",): ["One"], ("browser:Chrome", "browser:Safari"): ["One", "Two"], ("browser:chrome",): [],
        ("areas:API",): ["One"], ("areas:App", "areas:Web"): ["One", "Two"], ("areas:Web", "browser:Safari"): [],
        ("ticket:pay-",): ["One", "Two"], ("ticket:0%",): ["One"], ("ticket:%",): ["One"],
        ("risk:2",): ["One"], ("risk:2..",): ["One", "Two"], ("risk:3..11",): ["Two"], ("risk:..2.0",): ["One"],
        ("review_by:2027-01-31",): ["One"], ("review_by:2027-02-01..2027-12-31",): ["Two"],
        ("review_by:..2027-02-01",): ["One"], (f"expert:{enzo}",): ["One"],
        ("browser:",): ["Three"], ("expert:",): ["Three", "Two"], ("browser:", "browser:Chrome"): ["One", "Three"],
    }.items():
        assert await listed(world, *wanted) == titles, wanted
    assert await listed(world, "risk:2..", search="Two") == ["Two"]
    for wanted, sentence in {
        "browser": vocab.FILTER_INVALID, ":x": vocab.FILTER_INVALID, "colour:red": vocab.UNKNOWN.format(key="colour"),
        "risk:high": vocab.FILTER_NUMBER.format(name="Risk"), "risk:..": vocab.FILTER_NUMBER.format(name="Risk"),
        "review_by:soon": vocab.FILTER_DATE.format(name="Review by"), "expert:enzo": vocab.FILTER_USER.format(name="Expert"),
    }.items():
        assert await listed(world, wanted, expect=422) == sentence
    world.fields.on = False
    assert await listed(world, "browser:Chrome", expect=404) == vocab.OFF


async def test_a_value_of_another_kind_does_not_break_the_number_filter(world):
    """A row written around the rules (an old import, a script) is skipped, not an error for the whole list."""
    await field(world, "Risk", "number")
    await case(world, "Good", custom_fields={"risk": 4})
    bad = await case(world, "Bad")
    async with world.factory() as session:
        await session.execute(
            text("UPDATE managed_test_cases SET custom_fields = '{\"risk\": \"high\"}' WHERE id = :id"), {"id": bad})
        await session.commit()
    assert await listed(world, "risk:1..9") == ["Good"]


async def test_a_baseline_and_a_view_and_the_exports_read_the_same_filter(world):
    await standard(world)
    await case(world, "One", custom_fields={"browser": "Chrome", "expert": str(world.enzo.id)})
    await case(world, "Two", custom_fields={"browser": "Safari"})
    wanted = ["browser:Chrome", f"expert:{world.enzo.id}"]
    baseline = await call(world, "POST", "/baselines", user=world.lena, expect=201, json={
        "project_id": str(world.project.id), "name": "Chrome", "source": {"kind": "filter", "custom_field": wanted},
    })
    assert baseline["item_count"] == 1
    assert baseline["source_label"] == "Browser: Chrome, Expert: TM5 Engineer"
    assert [row["Title"] for row in table(await exported(world, "csv", custom_field=wanted))] == ["One"]
    history = await exported(world, "csv", path="/cases/history/export", by=world.lena, custom_field=wanted)
    assert {row["Title"] for row in table(history)} == {"One"}


# ── the exports and the import ───────────────────────────────────────────────


async def test_an_export_holds_the_values_and_imports_back_as_it_was(world):
    import jsonschema

    await standard(world)
    await case(world, "One", custom_fields={"browser": "Chrome", "areas": ["Web", "API"], "ticket": "=1+1", "risk": 2.5,
                                            "review_by": "2027-01-31", "expert": str(world.enzo.id)})
    await case(world, "Two")
    sheet = await exported(world, "csv")
    rows = {row["Title"]: row for row in table(sheet)}
    own = {name: value for name, value in rows["One"].items() if name.startswith("Field: ")}
    assert own == {
        "Field: Browser": "Chrome", "Field: Areas": "Web; API", "Field: Ticket": "'=1+1", "Field: Risk": "2.5",
        "Field: Review by": "2027-01-31", "Field: Expert": world.enzo.username,
    }
    assert list(rows["One"])[-6:] == list(own) and set(rows["Two"][name] for name in own) == {""}

    document = json.loads(await exported(world, "json"))
    jsonschema.validate(document, json.loads(CONTRACT.read_text(encoding="utf-8")))
    assert document["custom_fields"][0] == {"key": "browser", "name": "Browser", "type": "single_choice"}
    values = {one["title"]: one["custom_fields"] for one in document["cases"]}
    assert values == {"One": {"browser": "Chrome", "areas": ["Web", "API"], "ticket": "=1+1", "risk": 2.5,
                              "review_by": "2027-01-31", "expert": world.enzo.username}, "Two": {}}

    unchanged = await upload(world, sheet, mode="upsert")
    assert [row["outcome"] for row in unchanged["rows"]] == ["unchanged", "unchanged"], unchanged
    edited = sheet.decode("utf-8-sig").replace("Web; API", "app;WEB").replace(world.enzo.username, world.lena.email.upper())
    answer = await upload(world, edited, mode="upsert")
    assert [row["changed_fields"] for row in answer["rows"] if row["outcome"] == "update"] == [["custom_fields"]]
    await upload(world, edited, mode="upsert", dry_run=False)
    async with world.factory() as session:
        one = (await session.execute(select(ManagedTestCase).where(
            ManagedTestCase.project_id == world.project.id, ManagedTestCase.title == "One"))).scalar_one()
    assert (one.custom_fields["areas"], one.custom_fields["expert"]) == (["Web", "App"], str(world.lena.id))
    world.fields.on = False
    assert not any(name.startswith("Field: ") for name in table(await exported(world, "csv"))[0])


async def test_a_file_sets_the_fields_of_new_cases(world):
    await field(world, "Browser", "single_choice", options=["Chrome", "Safari"], required=True)
    await field(world, "Risk", "number")
    sheet = "Title,Field: browser,FIELD: Risk\nOne,chrome,3\nTwo,Opera,3\nThree,,1\nFour,Safari,high\n"
    answer = await upload(world, sheet)
    reasons = {row["title"]: row["reasons"] for row in answer["rows"]}
    assert reasons == {
        "One": [], "Two": [vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Safari")],
        "Three": [vocab.VALUE_REQUIRED.format(name="Browser")], "Four": [vocab.VALUE_NUMBER.format(name="Risk")],
    }
    await upload(world, "Title,Field: browser,FIELD: Risk\nOne,chrome,3\n", dry_run=False)
    async with world.factory() as session:
        made = (await session.execute(
            select(ManagedTestCase).where(ManagedTestCase.project_id == world.project.id))).scalar_one()
    assert made.custom_fields == {"browser": "Chrome", "risk": 3}


# ── a field that goes ────────────────────────────────────────────────────────


async def test_a_field_with_values_is_kept_and_comes_back(world):
    made = await standard(world)
    case_id = await case(world, "One", custom_fields={"browser": "Chrome", "risk": 1})
    await save(world, case_id, custom_fields={"risk": None})              # the value is in a saved version alone
    remove = [await call(world, "DELETE", f"/case-fields/{made[name]['id']}", user=world.lena)
              for name in ("Browser", "Risk", "Ticket")]
    assert remove == [{"deleted": False, "cases": 1}, {"deleted": False, "cases": 0}, {"deleted": True, "cases": 0}]
    removed = {item["name"]: item["removed"] for item in (await fields(world))["items"]}
    assert removed == {"Browser": True, "Risk": True, "Areas": False, "Review by": False, "Expert": False}
    assert await listed(world, "browser:Chrome", expect=422) == vocab.UNKNOWN.format(key="browser")
    refused = await save(world, case_id, expect=422, custom_fields={"browser": "Safari"})
    assert refused["detail"] == vocab.UNKNOWN.format(key="browser")
    # The case is edited as before and keeps the value; the history still knows the field's name.
    edited = await save(world, case_id, title="One, renamed", custom_fields={"areas": ["Web"], "browser": "Chrome"})
    assert edited["custom_fields"] == {"browser": "Chrome", "areas": ["Web"]}
    compared = await call(world, "GET", f"/cases/{case_id}/diff", params={"from": 1, "to": 2})
    assert compared["changes"][0]["custom_fields"][0]["name"] == "Risk"
    assert not any(name in ("Field: Browser", "Field: Risk") for name in table(await exported(world, "csv"))[0])

    again = await field(world, "browser", expect=409)
    assert again["detail"] == vocab.TAKEN_REMOVED.format(name="Browser")
    renamed = await call(world, "PATCH", f"/case-fields/{made['Browser']['id']}", user=world.lena, expect=409,
                         json={"name": "Old browser"})
    assert renamed["detail"] == vocab.REMOVED.format(name="Browser")
    back = await call(world, "PATCH", f"/case-fields/{made['Browser']['id']}", user=world.lena, json={"removed": False})
    assert (back["removed"], back["position"]) == (False, 6)
    assert await listed(world, "browser:Chrome") == ["One, renamed"]
    actions = [row.action for row in await audits(world, vocab.ENTITY)][6:]
    assert actions == ["removed", "removed", "deleted", "restored"]


async def test_a_field_is_not_deleted_under_a_case_that_is_being_saved(world):
    made = await field(world, "Browser")
    case_id = await case(world, "One")

    async def edit():
        async with world.factory() as session:
            await update_managed_test_case(
                session, case_id, ManagedTestCaseUpdate(expected_version=1, custom_fields={"browser": "Chrome"}),
                world.tess,
            )
            started.set()
            await asyncio.sleep(0.3)
            await session.commit()

    async def remove():
        await started.wait()
        async with world.factory() as session:
            answer = await service.remove(session, await session.get(FieldRow, uuid.UUID(made["id"])), world.lena)
            await session.commit()
            return answer

    started = asyncio.Event()
    _saved, removed = await asyncio.wait_for(asyncio.gather(edit(), remove()), 20)
    assert removed == {"deleted": False, "cases": 1}


async def test_a_case_is_not_saved_with_a_value_of_a_field_that_was_just_deleted(world):
    made = await field(world, "Browser")
    case_id = await case(world, "One")

    async def remove():
        async with world.factory() as session:
            answer = await service.remove(session, await session.get(FieldRow, uuid.UUID(made["id"])), world.lena)
            started.set()
            await asyncio.sleep(0.3)
            await session.commit()
            return answer

    async def edit():
        await started.wait()
        return await save(world, case_id, expect=422, custom_fields={"browser": "Chrome"})

    started = asyncio.Event()
    removed, refused = await asyncio.wait_for(asyncio.gather(remove(), edit()), 20)
    assert removed == {"deleted": True, "cases": 0}
    assert refused["detail"] == vocab.UNKNOWN.format(key="browser")


# ── templates ────────────────────────────────────────────────────────────────


async def template(world, name, *, by=None, expect=201, **more):
    return await call(world, "POST", "/case-templates", user=by or world.enzo, expect=expect,
                      json={"project_id": str(world.project.id), "name": name, **more})


async def templates(world, *, by=None, expect=200):
    return await call(world, "GET", "/case-templates", user=by or world.vera, expect=expect,
                      params={"project_id": str(world.project.id)})


async def test_a_template_is_made_changed_and_deleted(world):
    await standard(world)
    await field(world, "Owner team", required=True)
    made = await template(world, "  API   check ", description="For the API", priority="high", tags=["api", "api", " "],
                          steps=[{"step_number": 9, "action": "Send the request", "expected_result": "200"},
                                 {"step_number": 10, "action": " "}],
                          custom_fields={"areas": ["API"], "ticket": " "})
    assert (made["name"], made["priority"], made["tags"]) == ("API check", "high", ["api"])
    assert [(step["step_number"], step["action"]) for step in made["steps"]] == [(1, "Send the request")]
    assert made["custom_fields"] == {"areas": ["API"]}                    # a required field is asked for later
    assert (await template(world, "api CHECK", expect=409))["detail"] == vocab.TEMPLATE_TAKEN.format(name="API check")
    assert (await template(world, " ", expect=422))["detail"] == vocab.TEMPLATE_NAME_EMPTY
    refused = await template(world, "Other", expect=422, custom_fields={"browser": "Opera"})
    assert refused["detail"] == vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox, Safari")

    path = f"/case-templates/{made['id']}"
    changed = await call(world, "PATCH", path, user=world.enzo, json={"name": "API", "custom_fields": {"risk": 2}})
    assert (changed["custom_fields"], changed["tags"]) == ({"risk": 2}, ["api"])
    assert changed["updated_at"] >= made["updated_at"]
    assert [item["name"] for item in (await templates(world))["items"]] == ["API"]
    for person, status in ((world.vera, 403), (world.tess, 403), (world.outsider, 403)):
        await template(world, "Mine", by=person, expect=status)
        await call(world, "PATCH", path, user=person, expect=status, json={"name": "X"})
        await call(world, "DELETE", path, user=person, expect=status)
    await templates(world, by=world.outsider, expect=403)
    world.fields.on = False
    assert (await templates(world, expect=404))["detail"] == vocab.OFF
    world.fields.on = True
    await call(world, "DELETE", path, user=world.enzo, expect=204)
    assert (await templates(world))["items"] == []
    assert [row.action for row in await audits(world, vocab.TEMPLATE_ENTITY)] == ["created", "updated", "deleted"]


async def test_a_template_loses_the_value_of_a_field_that_goes(world):
    made = await standard(world)
    await template(world, "Both", custom_fields={"browser": "Chrome", "risk": 1})
    await template(world, "One", custom_fields={"browser": "Safari"})
    before = {item["name"]: item["updated_at"] for item in (await templates(world))["items"]}
    assert (await call(world, "DELETE", f"/case-fields/{made['Browser']['id']}", user=world.lena))["deleted"] is True
    items = (await templates(world))["items"]
    assert {item["name"]: item["custom_fields"] for item in items} == {"Both": {"risk": 1}, "One": None}
    assert {item["name"]: item["updated_at"] for item in items} == before
    async with world.factory() as session:
        kinds = await session.execute(select(TemplateRow.name).where(
            TemplateRow.project_id == world.project.id, TemplateRow.custom_fields.is_(None)))
        assert kinds.scalars().all() == ["One"]


async def test_a_template_is_changed_while_a_field_of_it_is_removed(world):
    """Both hold the fields first, so neither waits for the other for ever."""
    made = await field(world, "Browser")
    await field(world, "Risk", "number")
    one = await template(world, "One", custom_fields={"browser": "Chrome"})

    async def change():
        async with world.factory() as session:
            row = await session.get(TemplateRow, uuid.UUID(one["id"]))
            await template_service.change(session, row, {"custom_fields": {"browser": "Safari", "risk": 2}}, world.enzo)
            started.set()
            await asyncio.sleep(0.3)
            await session.commit()

    async def remove():
        await started.wait()
        async with world.factory() as session:
            await service.remove(session, await session.get(FieldRow, uuid.UUID(made["id"])), world.lena)
            await session.commit()

    started = asyncio.Event()
    await asyncio.wait_for(asyncio.gather(change(), remove()), 20)
    assert [item["custom_fields"] for item in (await templates(world))["items"]] == [{"risk": 2}]
