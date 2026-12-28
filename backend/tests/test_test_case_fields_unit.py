"""TM-6 L3 and L5 through the real routes, in memory: a project's own fields, the values of its cases, and templates.

What only PostgreSQL has (two people at once, locks, JSONB operators, so how many cases have a value and what the
list filter finds) is tested in ``tests/integration/test_test_case_custom_fields_postgres.py``.
"""
from __future__ import annotations

import csv
import io
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import ManagedTestCase, ProjectMember, User, UserRole
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseFieldDefinition as FieldRow
from app.models.postgres import TestCaseTemplate as TemplateRow
from app.models.postgres import TestCaseVersion as VersionRow
from app.routers import test_management
from app.services import test_case_field_service as service
from app.services import test_case_field_vocab as vocab
from app.services.test_management_service import CaseListFilters
from tests.requirement_unit_world import add, case, requirement_world

PREFIX = "/api/v1/test-management"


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
    return answer.content if raw or not answer.content else answer.json()


async def field(world, name, type_="text", *, expect=201, project=None, by=None, **more):
    return await call(world, "POST", "/case-fields", expect=expect, by=by, json={
        "project_id": str((project or world.project).id), "name": name, "type": type_, **more})


async def fields(world, *, by=None, expect=200, project=None):
    return await call(world, "GET", "/case-fields", by=by or world.vera, expect=expect,
                      params={"project_id": str((project or world.project).id)})


async def standard(world):
    for name, type_, options in (
        ("Browser", "single_choice", ["Chrome", "Firefox"]), ("Areas", "multi_choice", ["Web", "API"]),
        ("Ticket", "text", None), ("Risk", "number", None), ("Review by", "date", None), ("Expert", "user", None),
    ):
        await field(world, name, type_, **({"options": options} if options else {}))


async def new_case(world, values=None, *, expect=201, **more):
    return await call(world, "POST", "/cases", expect=expect, json={
        "project_id": str(world.project.id), "title": "Pay by card", **more,
        **({} if values is None else {"custom_fields": values})})


async def save(world, case_id, *, expect=200, **body):
    version = (await row_of(world, ManagedTestCase, case_id)).version
    return await call(world, "PATCH", f"/cases/{case_id}", expect=expect, json={"expected_version": version, **body})


async def row_of(world, model, row_id):
    async with world.maker() as db:
        return await db.get(model, uuid.UUID(str(row_id)))


async def audits(world, entity):
    async with world.maker() as db:
        rows = (await db.execute(select(AuditRow).where(AuditRow.entity_type == entity))).scalars().all()
    return [(row.action, row.old_values, row.new_values) for row in sorted(rows, key=lambda row: row.created_at)]


async def filters(world, raw, *, project="shop", user=None):
    async with world.maker() as db:
        return await service.parse_filters(db, world.project.id if project == "shop" else project, raw, user or world.lena)


# ── the fields ───────────────────────────────────────────────────────────────


async def test_the_fields_of_a_project(world):
    await standard(world)
    answer = await fields(world)
    assert [(item["key"], item["position"], item["removed"]) for item in answer["items"]] == [
        (key, position, False) for position, key in enumerate(("browser", "areas", "ticket", "risk", "review_by", "expert"))]
    assert (answer["max_fields"], answer["items"][0]["options"], answer["items"][2]["options"]) == (30, ["Chrome", "Firefox"], [])

    browser = answer["items"][0]
    changed = await call(world, "PATCH", f"/case-fields/{browser['id']}", json={
        "name": " Web  browser", "options": ["Edge", "Chrome"], "help_text": " Where it runs ", "required": True})
    assert {key: changed[key] for key in ("key", "name", "options", "help_text", "required", "type")} == {
        "key": "browser", "name": "Web browser", "options": ["Edge", "Chrome"], "help_text": "Where it runs",
        "required": True, "type": "single_choice"}
    same = await call(world, "PATCH", f"/case-fields/{browser['id']}", json={"type": "single_choice", "name": "Web browser"})
    assert same == changed
    assert (await field(world, "Browser"))["key"] == "browser_2"

    order = [item["id"] for item in reversed((await fields(world))["items"])]
    body = {"project_id": str(world.project.id), "field_ids": order}
    for _ in range(2):
        ordered = await call(world, "PUT", "/case-fields/order", json=body)
        assert [item["id"] for item in ordered["items"]] == order
    for wrong in (order[1:], [*order, order[0]], [*order[1:], str(uuid.uuid4())]):
        refused = await call(world, "PUT", "/case-fields/order", expect=422, json={**body, "field_ids": wrong})
        assert refused["detail"] == vocab.ORDER_INVALID
    history = await audits(world, vocab.ENTITY)
    assert [action for action, *_ in history] == ["created"] * 6 + ["updated", "created", "reordered"]
    assert history[6][1:] == (
        {"name": "Browser", "options": ["Chrome", "Firefox"], "help_text": None, "required": False},
        {"name": "Web browser", "options": ["Edge", "Chrome"], "help_text": "Where it runs", "required": True})
    assert history[8][2]["order"][0] == "Browser" and history[8][1]["order"][0] == "Web browser"


@pytest.mark.parametrize("body, status, sentence", [
    ({"name": " "}, 422, vocab.NAME_EMPTY),
    ({"name": "TICKET"}, 409, vocab.TAKEN.format(name="Ticket")),
    ({"name": "zone"}, 409, vocab.TAKEN_REMOVED.format(name="Zone")),
    ({"name": "A", "type": "colour"}, 422, vocab.TYPE_INVALID),
    ({"name": "A", "type": "multi_choice"}, 422, vocab.OPTIONS_NEEDED),
])
async def test_a_field_that_is_not_added(world, body, status, sentence):
    await field(world, "Ticket")
    await add(world, removed(world, "Zone"))
    assert (await field(world, body.pop("name"), body.pop("type", "text"), expect=status, **body))["detail"] == sentence


def removed(world, name, **more):
    return FieldRow(**{
        "id": uuid.uuid4(), "project_id": world.project.id, "key": vocab.make_key(name, ()), "name": name,
        "name_key": name.lower(), "type": "text", "position": 9, "archived_at": world.t0, **more})


async def test_a_change_that_is_refused(world):
    ticket = await field(world, "Ticket")
    await field(world, "Risk", "number")
    path = f"/case-fields/{ticket['id']}"
    for body, status, sentence in (
        ({"type": "number"}, 422, vocab.TYPE_FIXED), ({"name": " "}, 422, vocab.NAME_EMPTY),
        ({"name": "risk"}, 409, vocab.TAKEN.format(name="Risk")), ({"options": ["x"]}, 422, vocab.OPTIONS_NOT_USED),
        ({"help_text": "x" * 301}, 422, vocab.HELP_TOO_LONG),
    ):
        assert (await call(world, "PATCH", path, expect=status, json=body))["detail"] == sentence
    assert (await fields(world))["items"][0] == ticket
    assert (await call(world, "PATCH", path, json={"name": "TICKET"}))["name"] == "TICKET"


async def test_a_removed_field_comes_back_as_the_last_one(world):
    zone = await add(world, removed(world, "Zone", position=0))
    await field(world, "Ticket")
    path = f"/case-fields/{zone.id}"
    assert (await call(world, "PATCH", path, expect=409, json={"name": "Area"}))["detail"] == vocab.REMOVED.format(name="Zone")
    back = await call(world, "PATCH", path, json={"removed": False, "name": "Area"})
    assert (back["name"], back["key"], back["removed"]) == ("Area", "zone", False)
    assert [item["name"] for item in (await fields(world))["items"]] == ["Ticket", "Area"]
    assert (await audits(world, vocab.ENTITY))[-1] == ("restored", {"name": "Zone"}, {"name": "Area"})


async def test_there_is_room_for_thirty(world):
    rows = [removed(world, f"F{n}", position=n, archived_at=None if n < 29 else world.t0) for n in range(299)]
    await add(world, *rows)
    await field(world, "The last")
    assert (await field(world, "One more", expect=422))["detail"] == vocab.TOO_MANY
    path = f"/case-fields/{rows[40].id}"
    assert (await call(world, "PATCH", path, expect=422, json={"removed": False}))["detail"] == vocab.TOO_MANY
    async with world.maker() as db:
        (await db.get(FieldRow, rows[0].id)).archived_at = world.t0
        await db.commit()
    assert (await field(world, "One more", expect=422))["detail"] == vocab.TOO_MANY_EVER
    assert (await call(world, "PATCH", path, json={"removed": False}))["removed"] is False
    assert (await audits(world, vocab.ENTITY))[-1] == ("restored", {"name": "F40"}, {"name": "F40"})


async def test_who_may_do_what(world):
    engineer = User(id=uuid.uuid4(), email="enzo@example.invalid", username="enzo", hashed_password="x",
                    role=UserRole.QA_ENGINEER, is_active=True)
    await add(world, engineer, ProjectMember(user_id=engineer.id, project_id=world.project.id, role="QA_ENGINEER"))
    ticket = await field(world, "Ticket")
    path = f"/case-fields/{ticket['id']}"
    order = {"project_id": str(world.project.id), "field_ids": [ticket["id"]]}
    for person in (world.vera, engineer, world.otto):
        await field(world, "Mine", by=person, expect=403)
        await call(world, "PATCH", path, by=person, expect=403, json={"name": "Mine"})
        await call(world, "DELETE", path, by=person, expect=403)
        await call(world, "PUT", "/case-fields/order", by=person, expect=403, json=order)
    await fields(world, by=world.otto, expect=403)
    await call(world, "PATCH", f"/case-fields/{uuid.uuid4()}", expect=404, json={"name": "Mine"})
    made = await template(world, "Smoke", by=engineer)
    for person in (world.vera, world.otto):
        await template(world, "Mine", by=person, expect=403)
        await call(world, "PATCH", f"/case-templates/{made['id']}", by=person, expect=403, json={"name": "Mine"})
        await call(world, "DELETE", f"/case-templates/{made['id']}", by=person, expect=403)
    await call(world, "GET", "/case-templates", by=world.otto, expect=403, params={"project_id": str(world.project.id)})
    await call(world, "PATCH", f"/case-templates/{uuid.uuid4()}", expect=404, json={"name": "Mine"})
    for path in ("/case-fields", "/case-templates"):
        assert (await call(world, "GET", path, expect=422))["detail"] == vocab.NEEDS_PROJECT

    world.on.discard(vocab.FLAG)
    for refused in (
        await fields(world, expect=404), await field(world, "Late", expect=404), await template(world, "Late", expect=404),
        await call(world, "PATCH", f"/case-fields/{ticket['id']}", expect=404, json={"name": "Late"}),
        await call(world, "DELETE", f"/case-templates/{made['id']}", expect=404),
    ):
        assert refused["detail"] == vocab.OFF


# ── the values of a case ─────────────────────────────────────────────────────


async def test_a_case_and_each_version_hold_the_values(world):
    await standard(world)
    values = {"browser": "Chrome", "areas": ["API", "Web"], "ticket": " PAY-1 ", "risk": 2.0, "review_by": "2027-01-31",
              "expert": str(world.vera.id)}
    kept = {**values, "areas": ["Web", "API"], "ticket": "PAY-1", "risk": 2}
    made = await new_case(world, {**values, "ticket": " PAY-1 "})
    assert made["custom_fields"] == kept and made["custom_field_people"] == {str(world.vera.id): "vera"}
    changed = await save(world, made["id"], custom_fields={"risk": None, "browser": "Firefox", "ticket": "PAY-1"})
    after = {**{key: value for key, value in kept.items() if key != "risk"}, "browser": "Firefox"}
    assert (changed["version"], changed["custom_fields"]) == (2, after)
    # The same values again: no new version.
    assert (await save(world, made["id"], custom_fields={"browser": "Firefox", "risk": None}))["version"] == 2
    async with world.maker() as db:
        saved = (await db.execute(select(VersionRow).order_by(VersionRow.version))).scalars().all()
    assert [version.custom_fields for version in saved] == [kept, after]
    history = await call(world, "GET", f"/cases/{made['id']}/history")
    assert [version["custom_field_people"] for version in history] == [{str(world.vera.id): "vera"}] * 2
    emptied = await save(world, made["id"], custom_fields=dict.fromkeys(after))
    assert emptied["custom_fields"] is None and emptied["custom_field_people"] is None


@pytest.mark.parametrize("values, sentence", [
    ({"browser": "Opera"}, vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")),
    ({"risk": 10**40}, vocab.VALUE_NUMBER_LARGE.format(name="Risk")),
    ({"colour": "red"}, vocab.UNKNOWN.format(key="colour")),
    ({"zone": "EU"}, vocab.UNKNOWN.format(key="zone")),
    ({"expert": "otto"}, vocab.VALUE_USER.format(name="Expert")),
])
async def test_a_value_that_is_refused_changes_nothing(world, values, sentence):
    await standard(world)
    await add(world, removed(world, "Zone"))
    values = {key: str(world.otto.id) if value == "otto" else value for key, value in values.items()}
    assert (await new_case(world, values, expect=422))["detail"] == sentence
    one = await case(world, "Edited")
    assert (await save(world, one.id, expect=422, custom_fields={"ticket": "PAY-1", **values}))["detail"] == sentence
    ((key, value),) = values.items()
    refused = await call(world, "POST", "/cases/bulk", expect=422, json={
        "project_id": str(world.project.id), "case_ids": [str(one.id)], "action": "set_field", "field": key, "value": value})
    assert refused["detail"] == sentence
    assert (await row_of(world, ManagedTestCase, one.id)).custom_fields is None


async def test_a_value_that_was_right_when_it_was_saved_stays(world):
    await standard(world)
    await add(world, removed(world, "Zone"))
    kept = {"zone": "EU", "browser": "Opera", "expert": str(world.otto.id)}
    one = await case(world, "From before", custom_fields=kept)
    changed = await save(world, one.id, custom_fields={**kept, "ticket": "PAY-1"})
    assert changed["custom_fields"] == {**kept, "ticket": "PAY-1"}
    refused = await save(world, one.id, expect=422, custom_fields={"zone": "US"})
    assert refused["detail"] == vocab.UNKNOWN.format(key="zone")


async def test_a_required_field(world):
    before = await case(world, "From before")
    await add(world, removed(world, "Zone", required=True))
    ticket = await field(world, "Ticket", required=True)
    await field(world, "area", "multi_choice", options=["Web"], required=True)
    assert (await new_case(world, expect=422))["detail"] == vocab.VALUES_REQUIRED.format(names="area, Ticket")
    refused = await new_case(world, {"ticket": " ", "area": ["Web"]}, expect=422)
    assert refused["detail"] == vocab.VALUE_REQUIRED.format(name="Ticket")
    made = await new_case(world, {"ticket": "PAY-1", "area": ["Web"]})
    refused = await save(world, made["id"], expect=422, custom_fields={"ticket": None})
    assert refused["detail"] == vocab.VALUE_REQUIRED.format(name="Ticket")
    assert (await save(world, before.id, title="From before, renamed"))["version"] == 2
    bulk = {"project_id": str(world.project.id), "case_ids": [made["id"]], "action": "set_field", "field": "ticket"}
    refused = await call(world, "POST", "/cases/bulk", expect=422, json={**bulk, "value": None})
    assert refused["detail"] == vocab.VALUE_REQUIRED.format(name="Ticket")
    await call(world, "PATCH", f"/case-fields/{ticket['id']}", json={"required": False})
    assert (await call(world, "POST", "/cases/bulk", json={**bulk, "value": None}))["changed"] == 1
    assert (await row_of(world, ManagedTestCase, made["id"])).custom_fields == {"area": ["Web"]}


async def test_with_the_fields_off_no_value_is_asked_for_or_taken(world):
    await field(world, "Ticket", required=True)
    made = await new_case(world, {"ticket": "PAY-1"})
    world.on.discard(vocab.FLAG)
    await new_case(world, title="No value")
    assert (await new_case(world, {"ticket": "PAY-2"}, expect=404))["detail"] == vocab.OFF
    assert (await save(world, made["id"], expect=404, custom_fields={"ticket": "PAY-2"}))["detail"] == vocab.OFF
    assert (await save(world, made["id"], title="Renamed"))["custom_fields"] == {"ticket": "PAY-1"}


async def test_the_bulk_edit_says_what_it_set(world):
    await standard(world)
    one = await case(world, "One", custom_fields={"browser": "Chrome"})
    two = await case(world, "Two")
    bulk = {"project_id": str(world.project.id), "case_ids": [str(one.id), str(two.id)], "action": "set_field"}
    for sent, changed, words in (
        ({"field": "browser", "value": "Chrome"}, 1, "Browser → Chrome"),
        ({"field": "areas", "value": ["API", "Web"]}, 2, "Areas → Web; API"),
        ({"field": "expert", "value": str(world.lena.id)}, 2, "Expert → Lena Lead"),
        ({"field": "expert", "value": None}, 2, "Expert → empty"),
    ):
        assert (await call(world, "POST", "/cases/bulk", json={**bulk, **sent}))["changed"] == changed
        async with world.maker() as db:
            saved = (await db.execute(select(VersionRow).where(VersionRow.test_case_id == two.id)
                                      .order_by(VersionRow.version.desc()))).scalars().first()
        assert saved.change_summary.endswith(words)
    assert (await row_of(world, ManagedTestCase, one.id)).custom_fields == {"browser": "Chrome", "areas": ["Web", "API"]}
    refused = await call(world, "POST", "/cases/bulk", expect=422, json={**bulk, "value": "x"})
    assert refused["detail"] == vocab.UNKNOWN.format(key="")


async def test_a_name_wins_over_the_address_of_somebody_else(world):
    # vera's address is the username of a third person.
    third = User(id=uuid.uuid4(), email="third@example.invalid", username="vera@example.invalid", hashed_password="x",
                 role=UserRole.VIEWER, is_active=True)
    gone = User(id=uuid.uuid4(), email="gone@example.invalid", username="gone", hashed_password="x",
                role=UserRole.VIEWER, is_active=False)
    chief = User(id=uuid.uuid4(), email="chief@example.invalid", username="chief", hashed_password="x",
                 role=UserRole.ADMIN, is_active=True)
    await add(world, third, gone, chief, ProjectMember(user_id=third.id, project_id=world.project.id, role="VIEWER"),
              ProjectMember(user_id=gone.id, project_id=world.project.id, role="VIEWER"))
    async with world.maker() as db:
        found = await service.people_by_text(
            db, world.project.id, [" LENA ", "vera@example.invalid", "otto", "gone", "chief", "nobody", " "])
        assert found["lena"] == str(world.lena.id) and found["chief"] == str(chief.id)
        assert found["vera@example.invalid"] == str(third.id)
        assert not {"otto", "gone", "nobody"} & set(found)
        assert await service.people_by_text(db, world.project.id, [" "]) == {}
        assert await service.assignable_people(db, world.project.id, []) == set()
        assert await service.usernames(db, []) == {}


# ── the list filter ──────────────────────────────────────────────────────────


async def test_what_the_filter_is_read_as(world):
    await standard(world)
    await add(world, removed(world, "Zone"))
    tests = await filters(world, [" browser:Chrome ", "browser:Chrome", "browser:", f"expert:{world.vera.id}", "risk:1..5"])
    assert [test.label for test in tests] == ["Browser: Chrome", "Browser: no value", "Expert: vera", "Risk: 1..5"]
    # What ran in a pipeline has no field, so the list is of the written cases alone.
    assert CaseListFilters(custom_fields=tests).authored_only and not CaseListFilters().authored_only
    for nothing in (None, [], [" "], object()):
        assert await filters(world, nothing) == ()
    for raw, sentence in (
        (["browser"], vocab.FILTER_INVALID), (["colour:red"], vocab.UNKNOWN.format(key="colour")),
        (["zone:EU"], vocab.UNKNOWN.format(key="zone")), (["risk:x"], vocab.FILTER_NUMBER.format(name="Risk")),
        ([f"ticket:{n}" for n in range(21)], vocab.FILTER_TOO_MANY),
    ):
        with pytest.raises(HTTPException) as refused:
            await filters(world, raw)
        assert (refused.value.status_code, refused.value.detail) == (422, sentence)
    with pytest.raises(HTTPException) as refused:
        await filters(world, ["browser:Chrome"], project=None)
    assert (refused.value.status_code, refused.value.detail) == (422, vocab.FILTER_NEEDS_PROJECT)
    world.on.discard(vocab.FLAG)
    with pytest.raises(HTTPException) as refused:
        await filters(world, ["browser:Chrome"])
    assert (refused.value.status_code, refused.value.detail) == (404, vocab.OFF)


async def test_the_filter_as_postgresql_reads_it(world):
    await standard(world)

    async def sql(*raw, **more):
        clause = service.filter_clause(await filters(world, list(raw)))
        written = str(clause.compile(dialect=postgresql.dialect(), **more)).replace("managed_test_cases.custom_fields", "f")
        return " ".join(written.split())

    literal = {"compile_kwargs": {"literal_binds": True}}
    assert await sql("browser:Chrome", "expert:", "browser:Firefox", **literal) == (
        "((f ->> 'browser') = 'Chrome' OR (f ->> 'browser') = 'Firefox') AND coalesce((f ? 'expert'), false) IS false")
    assert await sql("review_by:..2027-01-31", **literal) == "(f ->> 'review_by') <= '2027-01-31'"
    risk = await sql("risk:1..5", **literal)
    assert "jsonb_typeof(" in risk and "= 'number') THEN CAST((f ->> 'risk') AS NUMERIC) END >= 1.0 AND" in risk
    assert risk.endswith("AS NUMERIC) END <= 5.0")
    assert "ILIKE" in await sql("ticket:PAY") and " @> " in await sql("areas:Web")


# ── in a file ────────────────────────────────────────────────────────────────


async def test_a_file_out_and_in_again(world):
    await standard(world)
    values = {"browser": "Chrome", "areas": ["Web", "API"], "risk": 2.5, "expert": str(world.vera.id)}
    made = await new_case(world, values)
    params = {"project_id": str(world.project.id)}
    body = await call(world, "GET", "/cases/export/v2", raw=True, params={**params, "format": "csv"})
    (row,) = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    cells = {header: row[header] for header in row if header.startswith(vocab.HEADER_PREFIX)}
    assert cells == {"Field: Browser": "Chrome", "Field: Areas": "Web; API", "Field: Ticket": "", "Field: Risk": "2.5",
                     "Field: Review by": "", "Field: Expert": "vera"}
    answer = await call(world, "GET", "/cases/export/v2", params={**params, "format": "json"})
    assert [one["type"] for one in answer["custom_fields"]] == list(
        ("single_choice", "multi_choice", "text", "number", "date", "user"))
    assert answer["cases"][0]["custom_fields"] == {**values, "expert": "vera"}

    async def upload(content, **more):
        return await call(world, "POST", "/cases/import", params={**params, "dry_run": "false", **more},
                          files={"file": ("cases.csv", content.encode())})

    await upload("Title,Field: Browser,Field: Risk,Field: Expert\nFrom a file,firefox,7,VERA@example.invalid\n")
    async with world.maker() as db:
        new = (await db.execute(select(ManagedTestCase).where(ManagedTestCase.title == "From a file"))).scalar_one()
    assert new.custom_fields == {"browser": "Firefox", "risk": 7, "expert": str(world.vera.id)}
    bad = await upload(f"Title,Field: Risk\nToo long,{'9' * 5000}\n")
    assert vocab.VALUE_NUMBER_LARGE.format(name="Risk") in str(bad)
    changed = await upload(body.decode("utf-8-sig").replace("Chrome", "firefox"), mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in changed["rows"]] == [("updated", ["custom_fields"])]
    assert (await row_of(world, ManagedTestCase, made["id"])).custom_fields == {**values, "browser": "Firefox"}


# ── templates ────────────────────────────────────────────────────────────────


async def template(world, name, *, by=None, expect=201, **more):
    return await call(world, "POST", "/case-templates", by=by, expect=expect,
                      json={"project_id": str(world.project.id), "name": name, **more})


async def templates(world):
    answer = await call(world, "GET", "/case-templates", by=world.vera, params={"project_id": str(world.project.id)})
    assert answer["max_templates"] == 50
    return answer["items"]


async def test_a_template_holds_what_a_new_case_starts_from(world):
    await standard(world)
    await field(world, "Owner team", required=True)
    made = await template(
        world, "  API   check ", description=" One endpoint ", test_type="api", priority="high", preconditions=" ",
        steps=[{"step_number": 4, "action": "Send", "expected_result": "200"}, {"step_number": 5, "action": " "},
               {"step_number": 6, "action": "Read"}],
        tags=["api", " api", " "], custom_fields={"browser": "Chrome", "risk": None})
    assert (made["name"], made["description"], made["preconditions"], made["tags"]) == ("API check", "One endpoint", None, ["api"])
    assert [(step["step_number"], step["action"]) for step in made["steps"]] == [(1, "Send"), (2, "Read")]
    assert made["custom_fields"] == {"browser": "Chrome"}                # none of them is required here

    path = f"/case-templates/{made['id']}"
    changed = await call(world, "PATCH", path, json={"name": "Api check", "priority": None, "custom_fields": {"risk": 3}})
    assert (changed["name"], changed["priority"], changed["test_type"], changed["custom_fields"]) == (
        "Api check", None, "api", {"risk": 3})
    assert (await call(world, "PATCH", path, json={"tags": ["api"], "custom_fields": {"risk": 3}}))["name"] == "Api check"
    assert (await call(world, "PATCH", path, json={"custom_fields": None}))["custom_fields"] is None
    refused = await call(world, "PATCH", path, expect=422, json={"custom_fields": {"browser": "Opera"}})
    assert refused["detail"] == vocab.VALUE_CHOICE.format(name="Browser", options="Chrome, Firefox")

    await add(world, TemplateRow(id=uuid.uuid4(), project_id=world.other.id, name="Smoke", name_key="smoke"))
    await template(world, "Smoke")
    assert [one["name"] for one in await templates(world)] == ["Api check", "Smoke"]
    for body, status, sentence in (
        ({"name": "SMOKE"}, 409, vocab.TEMPLATE_TAKEN.format(name="Smoke")), ({"name": "  "}, 422, vocab.TEMPLATE_NAME_EMPTY),
        ({"name": "x" * 101}, 422, vocab.TEMPLATE_NAME_LONG),
    ):
        assert (await call(world, "PATCH", path, expect=status, json=body))["detail"] == sentence
        assert (await template(world, expect=status, **body))["detail"] == sentence
    await call(world, "DELETE", path, expect=204)
    assert [one["name"] for one in await templates(world)] == ["Smoke"]
    history = await audits(world, vocab.TEMPLATE_ENTITY)
    assert [action for action, *_ in history] == ["created", "updated", "updated", "created", "deleted"]
    assert history[1][1:] == ({"name": "API check"}, {"name": "Api check", "changed": ["custom_fields", "name", "priority"]})


async def test_a_project_has_room_for_fifty_templates(world):
    await add(world, *(TemplateRow(id=uuid.uuid4(), project_id=world.project.id, name=f"T{n}", name_key=f"t{n}")
                       for n in range(50)))
    assert (await template(world, "One more", expect=422))["detail"] == vocab.TEMPLATE_TOO_MANY
    path = f"/case-templates/{(await templates(world))[0]['id']}"
    await call(world, "DELETE", path, expect=204)
    await template(world, "One more")
