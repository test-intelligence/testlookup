"""TM-7 R1: requirement records through the real routes and statements, in memory.

A person keeps requirements, a link to a test case makes one, and the last link takes it away. Who may do what, what
is refused and what the audit log says. Row locks and the backfill are tested on PostgreSQL
(``tests/integration/test_requirements_postgres.py``).
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.postgres import KnowledgeChunk, RequirementCoverage
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseRequirementLink as LinkRow
from app.services import requirement_service as requirements
from app.services import requirement_vocab as vocab
from tests.requirement_unit_world import add, audits, call, case, link, requirement, requirement_world, stored


@pytest.fixture
async def world(monkeypatch):
    async with requirement_world(monkeypatch) as made:
        yield made


async def create(world, key, *, by=None, expect=201, project=None, **fields):
    return await call(world, "POST", "/requirements", by=by, expect=expect, json={
        "project_id": str((project or world.project).id), "key": key, **fields})


async def change(world, row, *, by=None, expect=200, **fields):
    return await call(world, "PATCH", f"/requirements/{row['id']}", by=by, expect=expect, json=fields)


async def listed(world, **params):
    found = await call(world, "GET", "/requirements", by=world.vera, params={"project_id": str(world.project.id), **params})
    return [item["key"] for item in found["items"]], found


# ── people keep them ─────────────────────────────────────────────────────────


async def test_a_lead_adds_changes_retires_and_restores_one(world):
    made = await create(
        world, " REQ-Pay-07 ", title=" Pay by\tcard ", description="  All cards. ", external_url="https://x.invalid/7")
    assert {name: made[name] for name in (
        "key", "normalized_key", "title", "description", "status", "source", "external_url", "tracker", "created_by_name",
    )} == {
        "key": "REQ-Pay-07", "normalized_key": "REQ-PAY-07", "title": "Pay by card", "description": "All cards.",
        "status": "active", "source": "manual", "external_url": "https://x.invalid/7", "tracker": None,
        "created_by_name": "Lena Lead",
    }
    assert await call(world, "GET", f"/requirements/{made['id']}", by=world.vera) == made

    changed = await change(world, made, title="", external_url=None, description="Visa only")
    assert (changed["title"], changed["external_url"], changed["description"]) == (None, None, "Visa only")
    assert (await change(world, made, description=" Visa only "))["updated_at"] == changed["updated_at"]     # no change
    assert (await change(world, made, status="retired"))["status"] == "retired"
    assert (await change(world, made, status="active"))["status"] == "active"
    assert await call(world, "DELETE", f"/requirements/{made['id']}", expect=204) is None
    assert await stored(world) == {}
    assert sorted(await audits(world)) == [
        ("created", "Requirement REQ-Pay-07 added"), ("deleted", "Requirement REQ-Pay-07 deleted"),
        ("restored", "Requirement REQ-Pay-07 restored"), ("retired", "Requirement REQ-Pay-07 retired"),
        ("updated", "Requirement REQ-Pay-07: title, description, link changed"),
    ]
    [updated] = await stored(world, AuditRow, action="updated")
    assert updated.old_values == {"title": "Pay by card", "description": "All cards.", "external_url": "https://x.invalid/7"}
    assert updated.new_values == {"title": None, "description": "Visa only", "external_url": None}


async def test_what_is_refused(world):
    made = await create(world, "REQ-1")
    assert (await create(world, "req-1", expect=409))["detail"] == vocab.EXISTS.format(key="REQ-1")
    assert (await change(world, made, expect=422))["detail"] == vocab.NOTHING_TO_CHANGE
    assert (await change(world, made, status="done", expect=422))["detail"] == vocab.STATUS_INVALID
    for address in ("javascript:alert(1)", "ftp://x.invalid/1", "https://", "https://u:p@x.invalid", "https://x.invalid/a b", "http://[x"):
        assert (await create(world, "REQ-2", external_url=address, expect=422))["detail"] == vocab.URL_INVALID
    gone = {"id": str(uuid.uuid4())}
    assert (await change(world, gone, title="x", expect=404))["detail"] == vocab.NOT_FOUND
    await create(world, "REQ-3", by=world.vera, expect=403)                      # a viewer only reads
    await change(world, made, title="x", by=world.vera, expect=403)
    await call(world, "GET", "/requirements", expect=422)                        # no project
    assert list(await stored(world)) == ["REQ-1"]


async def test_another_projects_lead_reaches_none_of_it(world):
    made = await create(world, "REQ-1")
    await create(world, "REQ-2", by=world.otto, expect=403)
    await change(world, made, title="mine", by=world.otto, expect=403)
    await call(world, "GET", f"/requirements/{made['id']}", by=world.otto, expect=403)
    await call(world, "DELETE", f"/requirements/{made['id']}", by=world.otto, expect=403)
    await call(world, "GET", "/requirements", by=world.otto, expect=403, params={"project_id": str(world.project.id)})
    # The same key in two projects is two requirements.
    await create(world, "REQ-1", by=world.otto, project=world.other)
    world.on.discard("test_case_requirement_traceability")
    await call(world, "GET", f"/requirements/{made['id']}", expect=404)
    await create(world, "REQ-3", expect=404)
    assert list(await stored(world, project_id=world.project.id)) == ["REQ-1"]


async def test_the_source_says_what_named_the_key_before(world):
    await add(world, RequirementCoverage(
        id=uuid.uuid4(), batch_id=uuid.uuid4(), project_id=world.project.id, requirement_id="req-1",
        coverage_status="covered", covered_by_case_ids=["a", "b"]))
    await add(world, KnowledgeChunk(
        id=uuid.uuid4(), project_id=world.project.id, source_id=uuid.uuid4(), vector_id="v1", chunk_index=0, is_active=True,
        requirement_id="[REQ-2]"))
    sources = {key: (await create(world, key))["source"] for key in ("REQ-1", "REQ-2", "REQ-3")}
    assert sources == {"REQ-1": "generation_batch", "REQ-2": "knowledge_source", "REQ-3": "manual"}


async def test_a_key_that_only_a_test_case_named_is_taken_over(world):
    pay = await case(world, "Pay")
    made = await requirement(world, "REQ-1", source="test_case", title="From the case", description="Kept")
    await link(world, pay, "REQ-1")                          # from before records: it points to none
    taken = await create(world, "req-1", title="From the lead")
    assert (taken["id"], taken["key"], taken["source"]) == (str(made.id), "REQ-1", "manual")
    assert (taken["title"], taken["description"]) == ("From the lead", "Kept")          # nothing was typed for it
    [held] = await stored(world, LinkRow)
    assert held.requirement_id == made.id


async def test_a_change_makes_a_record_of_a_link_one_that_stays(world):
    made = await requirement(world, "REQ-1", source="test_case")
    assert (await change(world, {"id": made.id}, title="Pay"))["source"] == "manual"


async def test_one_that_a_test_case_links_is_not_deleted(world):
    made = await create(world, "REQ-1")
    for title in ("Pay", "Refund"):
        await link(world, await case(world, title), "req-1", "related")
    refused = await call(world, "DELETE", f"/requirements/{made['id']}", expect=409)
    assert refused["detail"] == vocab.STILL_LINKED.format(count="2 test cases", key="REQ-1")
    assert list(await stored(world)) == ["REQ-1"]


async def test_the_list_filters_counts_links_and_pages(world):
    await requirement(world, "REQ-1", title="Pay by card")
    await requirement(world, "REQ-2", tracker_title="Refund 50%", tracker="jira", tracker_checked_at=world.t0)
    await requirement(world, "REQ-3", status="retired", title="Pay by fax")
    await requirement(world, "REQ-9", project=world.other, title="Pay the bank")
    old = await case(world, "Old", status="deprecated")
    await link(world, old, "REQ-1")
    await link(world, await case(world, "New"), "REQ-1", "related")

    keys, found = await listed(world)
    assert (keys, found["total"], found["pages"]) == (["REQ-1", "REQ-2", "REQ-3"], 3, 1)
    # A retired case's link counts: it is what a deletion is refused for.
    assert [(item["linked_cases"], item["title"], item["status"]) for item in found["items"]] == [
        (2, "Pay by card", "active"), (0, "Refund 50%", "active"), (0, "Pay by fax", "retired")]
    assert (await listed(world, status="retired"))[0] == ["REQ-3"]
    assert (await listed(world, q="PAY"))[0] == ["REQ-1", "REQ-3"]
    assert (await listed(world, q="50%"))[0] == ["REQ-2"] and (await listed(world, q="5_%"))[0] == []
    assert (await listed(world, q="q-2"))[0] == ["REQ-2"]                        # a part of the key
    assert (await listed(world, q="[]"))[0] == []                                # words that make no key
    keys, second = await listed(world, page=2, size=2)
    assert (keys, second["total"], second["pages"]) == (["REQ-3"], 3, 2)
    refused = await call(world, "GET", "/requirements", expect=422, params={"project_id": str(world.project.id), "status": "x"})
    assert refused["detail"] == vocab.STATUS_INVALID


# ── a link makes one ─────────────────────────────────────────────────────────


async def ensure(world, key, *, title=None):
    async with world.maker() as db:
        row = await requirements.ensure_for_link(
            db, world.project.id, key=key, normalized=key.upper(), title=title, actor_id=world.lena.id)
        await db.commit()
        return row


async def test_a_link_makes_the_record_once_and_gives_it_its_first_title(world):
    waiting = await link(world, await case(world, "Pay"), "REQ-1")
    made = await ensure(world, "req-1")
    assert (made.key, made.key_norm, made.source, made.created_by_id) == ("req-1", "REQ-1", "test_case", world.lena.id)
    assert [(row.id, row.requirement_id) for row in await stored(world, LinkRow)] == [(waiting.id, made.id)]
    assert (await ensure(world, "REQ-1", title="Pay by card")).id == made.id
    assert (await ensure(world, "REQ-1", title="Another title")).title == "Pay by card"
    assert len(await stored(world)) == 1

    await requirement(world, "REQ-2")                                            # a person's own: a link gives it no title
    assert (await ensure(world, "REQ-2", title="From a link")).title is None
    await requirement(world, "REQ-3", status="retired")
    with pytest.raises(HTTPException) as refused:
        await ensure(world, "REQ-3")
    assert (refused.value.status_code, refused.value.detail) == (409, vocab.RETIRED_KEY.format(key="REQ-3"))


async def test_the_last_link_takes_away_only_the_record_that_links_made(world):
    kept = await link(world, await case(world, "Pay"), "REQ-1")
    for key, source in (("REQ-1", "test_case"), ("REQ-2", "test_case"), ("REQ-3", "manual")):
        await requirement(world, key, source=source)
    async with world.maker() as db:
        for key in ("REQ-1", "REQ-2", "REQ-3", "REQ-4"):
            await requirements.drop_unused(db, world.project.id, key)
        await db.commit()
    assert sorted(await stored(world)) == ["REQ-1", "REQ-3"] and kept.requirement_key == "REQ-1"


async def test_the_backfill_is_told_how_many_links_wait(world):
    made = await requirement(world, "REQ-1")
    await link(world, await case(world, "Pay"), "REQ-1", requirement_id=made.id)
    await link(world, await case(world, "Refund"), "REQ-2")
    async with world.maker() as db:
        assert await requirements.links_without_record(db) == {"links": 2, "without_record": 1}
