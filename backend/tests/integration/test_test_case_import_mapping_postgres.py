"""TM-1 I4 against real PostgreSQL: importing a file that has its own column names and words.

1. A file of another tool is refused with its columns, then checked and imported with a mapping, in the request
   and in the background. The import keeps the mapping, so its second half uses the one that was checked.
2. An edited export whose columns were renamed updates its cases, and a word that means what the case has is no change.
3. A mapping that cannot be used is refused before anything is stored.
4. A mapping is saved for the project: its members read and use it, only its owner changes it, nobody outside sees it.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core import case_import_mapping as m
from app.core import test_library_vocab as v
from app.core.deps import get_current_active_user, get_db
from app.routers import saved_views
from app.services import test_case_import_job_vocab as vocab
from tests.integration.import_job_world import (
    cases,
    count,
    csv_file,
    direct,
    edited,
    exported,
    form,
    import_world,
    job,
    read,
    rows,
    start,
    stored,
    work,
)
from tests.integration.plan_run_world import call

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HEADER = ("Case Name", "Importance", "Kind", "Reviewer")
FILE = csv_file([
    ("Pay with a card", "Must have", "Automated check", "Ann"),
    ("Pay by transfer", "Should have", "Manual", "Ben"),
    ("Refund", "P1", "Smoke", ""),
], header=HEADER)
MAPPING = {
    "columns": {"Case Name": "Title", "Importance": "Priority", "Kind": "Type", "Reviewer": None},
    "values": {"Priority": {"Must have": "critical", "Should have": "medium"}, "Type": {"Automated check": "regression", "Manual": "functional"}},
}


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        yield made


async def facts(world, title: str) -> tuple[str, str]:
    case = await stored(world, title)
    return case.priority, case.test_type


# ── 1 ────────────────────────────────────────────────────────────────────────


async def test_a_file_of_another_tool_is_imported_with_a_mapping(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    refused = await call(world, "POST", "/cases/import", params=params, files={"file": ("tool.csv", FILE)}, expect=422)
    detail = refused["detail"]
    assert (detail["code"], detail["message"]) == ("import_no_title_column", v.IMPORT_NO_TITLE_COLUMN)
    assert [(one["name"], one["state"]) for one in detail["mapping_report"]["columns"]] == [(name, "unknown") for name in HEADER]

    columns_only = {"columns": MAPPING["columns"]}
    check = await call(world, "POST", "/cases/import", params=params, files={"file": ("tool.csv", FILE)}, data=form(columns_only))
    assert (check["summary"]["create"], check["summary"]["invalid"]) == (1, 2)
    refused_words = [(one["value"], one["rows"]) for one in check["mapping_report"]["values"] if one["reads_as"] is None]
    assert refused_words == [("Must have", 1), ("Should have", 1)]

    done = await direct(world, FILE, name="tool.csv", mapping=MAPPING)
    assert done["summary"]["created"] == 3 and done["headers"]["ignored"] == ["Reviewer"]
    assert await facts(world, "Pay with a card") == ("critical", "regression")
    assert await facts(world, "Pay by transfer") == ("medium", "functional")
    assert await facts(world, "Refund") == ("high", "smoke")
    kept = await job(world, done["import_id"])
    assert kept.mapping == MAPPING
    assert (await read(world, done["import_id"]))["mapping_report"] == done["mapping_report"]


async def test_a_background_import_uses_the_mapping_it_was_checked_with(world, monkeypatch):
    monkeypatch.setattr(vocab, "CHECK_BATCH_ROWS", 2)
    monkeypatch.setattr(vocab, "APPLY_BATCH_ROWS", 2)
    refused = await start(world, FILE)
    assert await work(world) == ["failed"]
    refused = await read(world, refused["id"])
    assert (refused["error_code"], refused["error"]) == ("import_no_title_column", v.IMPORT_NO_TITLE_COLUMN)
    assert [one["name"] for one in refused["mapping_report"]["columns"]] == list(HEADER)
    assert "Title" in refused["mapping_report"]["targets"] and refused["headers"]["recognised"] == []

    check = await start(world, FILE, mapping=MAPPING)
    assert await work(world) == ["checked"]
    check = await read(world, check["id"])
    assert (check["summary"]["create"], check["summary"]["invalid"]) == (3, 0)
    assert [(one["value"], one["reads_as"]) for one in check["mapping_report"]["values"]] == [
        ("Must have", "critical"), ("Should have", "medium"), ("P1", "high"),
        ("Automated check", "regression"), ("Manual", "functional"), ("Smoke", "smoke")]

    await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
    ticks = iter(range(0, 10**6, vocab.TURN_SECONDS + 1))          # every batch is a turn of its own
    assert await work(world, clock=lambda: float(next(ticks))) == ["turn_over", "turn_over", "succeeded"]
    assert {row["outcome"] for row in await rows(world, check["id"])} == {"created"}
    assert await facts(world, "Pay with a card") == ("critical", "regression")
    assert await facts(world, "Refund") == ("high", "smoke")
    assert (await read(world, check["id"]))["mapping_report"] == check["mapping_report"]


async def test_an_import_without_a_mapping_keeps_none(world):
    done = await direct(world, csv_file(cases(1)))
    assert (await job(world, done["import_id"])).mapping is None
    check = await start(world, csv_file(cases(1, "Other")), mapping={"columns": {}})
    assert (await job(world, check["id"])).mapping is None


# ── 2 ────────────────────────────────────────────────────────────────────────


async def test_an_edited_export_with_renamed_columns_updates_its_cases(world):
    await direct(world, csv_file([("Pay with a card", "Open the page", "high"), ("Refund", "Open the page", "low")]))
    words = {"high": "Must have", "low": "Later"}
    found = [
        {{"Title": "Summary", "ID": "Number", "Priority": "Importance"}.get(name, name): words.get(text, text) if name == "Priority" else text
         for name, text in row.items()}
        for row in await exported(world)
    ]
    for row in found:
        if row["Summary"] == "Refund":
            row["Importance"] = "Must have"
    mapping = {"columns": {"Summary": "Title", "Number": "ID", "Importance": "Priority"},
               "values": {"Priority": {"Must have": "high", "Later": "low"}}}
    done = await direct(world, edited(found), mode="upsert", mapping=mapping)
    outcome = {row["title"]: (row["outcome"], row["changed_fields"]) for row in done["rows"]}
    assert outcome == {"Pay with a card": ("unchanged", []), "Refund": ("updated", ["priority"])}
    assert (await stored(world, "Refund")).priority == "high" and await count(world) == 2


# ── 3 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("mapping", "sentence"), [
    ("{", m.SHAPE),
    ({"columns": {"Case Name": "Titel"}}, m.UNKNOWN_COLUMN.format(name="Titel")),
    ({"values": {"Priority": {"Must have": "urgent"}}}, m.NOT_A_PRIORITY.format(value="urgent")),
])
async def test_a_mapping_that_cannot_be_used_stores_nothing(world, mapping, sentence):
    refusal = {"code": "import_mapping_invalid", "message": sentence}
    params = {"project_id": str(world.project.id), "dry_run": "false"}
    answer = await call(world, "POST", "/cases/import", params=params, files={"file": ("tool.csv", FILE)},
                        data=form(mapping), expect=422)
    assert answer["detail"] == refusal
    assert (await start(world, FILE, mapping=mapping, expect=422))["detail"] == refusal
    assert world.store.objects == {} and world.task.sent == [] and await count(world) == 0


# ── 4 ────────────────────────────────────────────────────────────────────────


async def views(world, who, method: str, path: str = "", *, expect: int = 200, **kwargs):
    app = FastAPI()
    app.include_router(saved_views.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: who
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        response = await http.request(method, f"/api/v1/saved-views{path}", **kwargs)
    assert response.status_code == expect, response.text
    return response.json() if response.content else None


async def test_a_mapping_is_saved_for_the_project_and_used_by_its_members(world):
    project = str(world.project.id)
    body = {"project_id": project, "name": "Old tool", "page": "test_management", "is_shared": True,
            "filters": {"kind": m.MAPPING_KIND, **MAPPING}}
    made = await views(world, world.tess, "POST", json=body, expect=201)
    query = {"project_id": project, "page": "test_management"}
    listed = await views(world, world.lena, "GET", params=query)
    assert [(one["id"], one["name"], one["filters"]) for one in listed] == [
        (made["id"], "Old tool", {"kind": m.MAPPING_KIND, **MAPPING})]
    used = {key: listed[0]["filters"][key] for key in ("columns", "values")}
    assert (await direct(world, FILE, by=world.lena, mapping=used))["summary"]["created"] == 3

    refused = await views(world, world.lena, "PATCH", f"/{made['id']}", json={"name": "Mine"}, expect=403)
    assert refused["detail"] == "Only the owner can edit"
    changed = {"kind": m.MAPPING_KIND, "columns": {"Summary": "title"}}
    after = await views(world, world.tess, "PATCH", f"/{made['id']}", json={"filters": changed})
    assert after["filters"] == {"kind": m.MAPPING_KIND, "columns": {"Summary": "Title"}, "values": {}}
    part = await views(world, world.tess, "PATCH", f"/{made['id']}", json={"filters": {"columns": {"Name": "Titel"}}}, expect=422)
    assert part["detail"] == m.UNKNOWN_COLUMN.format(name="Titel")
    await views(world, world.outsider, "GET", params=query, expect=403)
    await views(world, world.tess, "POST", json={**body, "project_id": None}, expect=422)
    await views(world, world.tess, "DELETE", f"/{made['id']}", expect=204)
    assert await views(world, world.lena, "GET", params=query) == []
