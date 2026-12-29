"""TM-7 R1, R2 and R4 and TM-9 B4 against real PostgreSQL, through the real test-management router.

* a requirement is added, changed, retired, restored and deleted by a QA lead;
  every member reads it; each write leaves one audit row;
* a test case's link makes a record for a new key, and the last link takes it
  away again unless somebody has changed it meanwhile;
* the matrix lists each requirement with its test cases, and says what closed
  runs say about it, for the project, a release or a baseline;
* the backfill gives the links from before one record per key and changes no count.
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, text, update

from app.models.postgres import (
    DataBackfill,
    GenerationBatch,
    KnowledgeChunk,
    KnowledgeSource,
    ManagedTestCase,
    ProjectMember,
    Requirement,
    RequirementCoverage,
    TestBaselineItem as BaselineItemRow,
    TestCaseAuditLog as AuditRow,
    TestCaseRequirementLink as Link,
    TestCaseVersion as CaseVersionRow,
)
from app.services import feature_flags
from app.services import requirement_matrix_service as matrices
from app.services import requirement_service as service
from app.services import requirement_traceability_service as links
from app.services import requirement_vocab as vocab
from app.worker.requirement_backfill_runner import run_requirement_backfill
from tests.integration.plan_run_world import (
    add,
    call,
    case,
    edit,
    items,
    plan,
    plan_run_world,
    record,
    start,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ON = ("test_case_requirement_traceability", "test_baselines")


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        flags = SimpleNamespace(on=True)
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return flags.on if key in ON else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        made.traceability = flags
        yield made
        async with made.factory() as session:
            await session.execute(delete(DataBackfill).where(DataBackfill.name == "requirements"))
            await session.commit()


async def requirement(world, key, *, by=None, expect=201, project=None, **fields):
    return await call(world, "POST", "/requirements", user=by or world.lena, expect=expect, json={
        "project_id": str((project or world.project).id), "key": key, **fields,
    })


async def change(world, requirement_id, *, by=None, expect=200, **fields):
    return await call(world, "PATCH", f"/requirements/{requirement_id}", user=by or world.lena, expect=expect, json=fields)


async def link(world, case_id, key, link_type="verifies", *, expect=201, **fields):
    return await call(world, "POST", f"/cases/{case_id}/requirements", expect=expect, json={
        "requirement_key": key, "link_type": link_type, **fields,
    })


async def unlink(world, case_id, link_id):
    await call(world, "DELETE", f"/cases/{case_id}/requirements/{link_id}", expect=204)


async def matrix(world, *, by=None, expect=200, **params):
    return await call(world, "GET", "/traceability/matrix", user=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id), **{name: str(value) for name, value in params.items()},
    })


async def listed(world, *, by=None, expect=200, **params):
    return await call(world, "GET", "/requirements", user=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id), **{name: str(value) for name, value in params.items()},
    })


async def rows(world, **params):
    return {item["key"]: item for item in (await matrix(world, **params))["items"]}


async def records(world, project=None):
    async with world.factory() as session:
        found = await session.execute(
            select(Requirement).where(Requirement.project_id == (project or world.project).id).order_by(Requirement.key_norm)
        )
        return {row.key: row for row in found.scalars().all()}


async def audits(world):
    async with world.factory() as session:
        return (
            await session.execute(select(AuditRow).where(
                AuditRow.project_id == world.project.id, AuditRow.entity_type == "requirement",
            ).order_by(AuditRow.created_at, AuditRow.id))
        ).scalars().all()


async def run_with(world, plan_id, results, *, close=True, **body):
    """A run of the plan with a result per title, closed."""
    run = await start(world, plan_id, **body)
    held = await items(world, run["id"])
    for title, status in results.items():
        await record(world, run["id"], held[title]["id"], status=status, notes="Seen in the test")
    if close:
        await call(world, "POST", f"/plan-runs/{run['id']}/close", user=world.lena)
    return run


async def baseline(world, name):
    return await call(world, "POST", "/baselines", user=world.enzo, expect=201, json={
        "project_id": str(world.project.id), "name": name, "source": {"kind": "filter"},
    })


# ── records ──────────────────────────────────────────────────────────────────


async def test_a_lead_keeps_a_requirement_and_every_member_reads_it(world):
    made = await requirement(
        world, " req-pay-07 ", title="Pay by\tcard", description="  Card payments.  ",
        external_url="https://jira.example.invalid/browse/REQ-PAY-07",
    )
    assert (made["key"], made["normalized_key"], made["title"], made["description"]) == (
        "req-pay-07", "REQ-PAY-07", "Pay by card", "Card payments.")
    assert (made["status"], made["source"], made["created_by_name"], made["tracker"]) == ("active", "manual", "TM5 Lead", None)
    path = f"/requirements/{made['id']}"
    assert await call(world, "GET", path, user=world.vera) == made

    refused = await requirement(world, "REQ-pay-07", expect=409)
    assert refused["detail"] == vocab.EXISTS.format(key="req-pay-07")
    changed = await change(world, made["id"], title="Pay by card or invoice", description=None)
    assert (changed["title"], changed["description"], changed["external_url"]) == (
        "Pay by card or invoice", None, made["external_url"])
    assert await change(world, made["id"], title="Pay by card or invoice") == changed     # nothing to do, no audit row
    assert (await change(world, made["id"], status="retired"))["status"] == "retired"
    assert (await change(world, made["id"], status="active"))["status"] == "active"
    await call(world, "DELETE", path, user=world.lena, expect=204)
    await call(world, "GET", path, user=world.vera, expect=404)

    left = await audits(world)
    assert [row.action for row in left] == ["created", "updated", "retired", "restored", "deleted"]
    assert [row.details for row in left[:2]] == [
        "Requirement req-pay-07 added", "Requirement req-pay-07: title, description changed"]
    assert left[1].old_values == {"title": "Pay by card", "description": "Card payments."}
    assert left[2].new_values == {"status": "retired"} and left[4].old_values["title"] == "Pay by card or invoice"


async def test_what_is_refused(world):
    made = await requirement(world, "REQ-1")
    for person in (world.tess, world.enzo, world.vera):
        await requirement(world, "REQ-2", by=person, expect=403)
        await change(world, made["id"], by=person, title="x", expect=403)
        await call(world, "DELETE", f"/requirements/{made['id']}", user=person, expect=403)
    for url in ("javascript:alert(1)", "ftp://x.example/1", "https://", "https://u:p@x.example/1", "https://x.example/a b"):
        assert (await change(world, made["id"], external_url=url, expect=422))["detail"] == vocab.URL_INVALID
    assert (await change(world, made["id"], status="done", expect=422))["detail"] == vocab.STATUS_INVALID
    assert (await change(world, made["id"], expect=422))["detail"] == vocab.NOTHING_TO_CHANGE
    await change(world, made["id"], key="REQ-9", expect=422)                      # the key cannot change
    for key in ("   ", "REQ\n1"):
        await requirement(world, key, expect=422)
    assert (await matrix(world, coverage="most", expect=422))["detail"] == vocab.LINK_STATE_INVALID
    assert (await matrix(world, result="green", expect=422))["detail"] == vocab.RESULT_STATE_INVALID
    await matrix(world, size=101, expect=422)
    assert (await listed(world, status="done", expect=422))["detail"] == vocab.STATUS_INVALID
    await listed(world, size=101, expect=422)
    await call(world, "GET", "/requirements", user=world.vera, expect=422)       # a project is needed
    assert list(await records(world)) == ["REQ-1"]


async def test_another_project_is_closed_and_so_is_the_flag(world):
    made = await requirement(world, "REQ-1")
    path = f"/requirements/{made['id']}"
    await call(world, "GET", path, user=world.outsider, expect=403)
    await change(world, made["id"], by=world.outsider, title="Mine", expect=403)
    await call(world, "DELETE", path, user=world.outsider, expect=403)
    await matrix(world, by=world.outsider, expect=403)
    await listed(world, by=world.outsider, expect=403)
    await requirement(world, "REQ-X", by=world.outsider, expect=403)
    await requirement(world, "REQ-X", project=world.other, expect=403)
    unknown = f"/requirements/{uuid.uuid4()}"
    assert (await call(world, "GET", unknown, expect=404))["detail"] == vocab.NOT_FOUND
    await matrix(world, release_id=world.foreign_release.id, expect=403)          # of a project this person cannot see
    async with world.factory() as session:
        session.add(ProjectMember(user_id=world.vera.id, project_id=world.other.id, role="VIEWER"))
        await session.commit()
    assert (await matrix(world, release_id=world.foreign_release.id, expect=404))["detail"] == vocab.RELEASE_NOT_FOUND
    assert (await matrix(world, baseline_id=uuid.uuid4(), expect=404))["detail"] == vocab.BASELINE_NOT_FOUND
    world.traceability.on = False
    for method, target, body in (("GET", path, None), ("PATCH", path, {"title": "x"}), ("DELETE", path, None)):
        answer = await call(world, method, target, user=world.lena, expect=404, **({"json": body} if body else {}))
        assert answer["detail"].startswith("Requirement")
    await matrix(world, expect=404)
    await listed(world, expect=404)
    await requirement(world, "REQ-2", expect=404)


async def test_the_source_says_where_a_key_was_known_from(world):
    async with world.factory() as session:
        batch = GenerationBatch(id=uuid.uuid4(), project_id=world.project.id)
        source = KnowledgeSource(
            id=uuid.uuid4(), project_id=world.project.id, source_type="confluence", title="Spec",
            canonical_url=f"https://kb.example.invalid/{uuid.uuid4()}",
        )
        session.add_all([batch, source])
        await session.flush()
        for key in ("REQ-B", "REQ-BOTH"):
            session.add(RequirementCoverage(
                batch_id=batch.id, project_id=world.project.id, requirement_id=key, covered_by_case_ids=[1]))
        session.add_all([
            KnowledgeChunk(
                source_id=source.id, project_id=world.project.id, vector_id=uuid.uuid4().hex, chunk_index=number,
                requirement_id=key, is_active=True,
            )
            for number, key in enumerate(("[REQ-K]", "REQ-BOTH"))
        ])
        await session.commit()
    before = await matrix(world)
    assert {item["key"]: (item["requirement_id"], item["sources"]) for item in before["items"]} == {
        "REQ-B": (None, ["generation_batch"]), "[REQ-K]": (None, ["knowledge_source"]),
        "REQ-BOTH": (None, ["generation_batch", "knowledge_source"]),
    }
    for key, expected in (("REQ-B", "generation_batch"), ("REQ-K", "knowledge_source"), ("REQ-BOTH", "knowledge_source"),
                          ("REQ-M", "manual")):
        assert (await requirement(world, key))["source"] == expected
    after = await rows(world)
    assert after["REQ-K"]["sources"] == ["record", "knowledge_source"] and len(after) == 4
    # A retired requirement counts nowhere, though the knowledge source still names it.
    await change(world, after["REQ-K"]["requirement_id"], status="retired")
    assert sorted(await rows(world)) == ["REQ-B", "REQ-BOTH", "REQ-M"]


# ── links ────────────────────────────────────────────────────────────────────


async def test_a_link_makes_the_record_and_the_last_one_takes_it_away(world):
    pay, refund = await case(world, "Pay by card"), await case(world, "Refund")
    first = await link(world, pay, "req-1", requirement_title="Payments")
    found = (await records(world))["req-1"]
    assert (found.source, found.title, found.created_by_id, str(found.id)) == (
        "test_case", "Payments", world.tess.id, first["requirement_id"])
    second = await link(world, refund, "REQ-1", "related", requirement_title="Money")
    assert (second["requirement_id"], second["requirement_title"]) == (first["requirement_id"], "Payments")
    await unlink(world, pay, first["id"])
    assert list(await records(world)) == ["req-1"]
    await unlink(world, refund, second["id"])
    assert await records(world) == {}
    assert await audits(world) == []                        # the links' own rows say who and when

    # Changed by hand it is a requirement of the project, and stays.
    kept = await link(world, pay, "REQ-2")
    assert (await change(world, kept["requirement_id"], title="Refunds"))["source"] == "manual"
    await unlink(world, pay, kept["id"])
    assert (await rows(world))["REQ-2"]["coverage"] == "no_link"

    # Adding the key a case already links takes the record over, with its title.
    linked = await link(world, pay, "REQ-3", requirement_title="From the case")
    added = await requirement(world, "req-3", description="Written by the lead")
    assert (added["id"], added["key"], added["title"], added["source"]) == (
        linked["requirement_id"], "REQ-3", "From the case", "manual")
    assert (await requirement(world, "REQ-3", expect=409))["detail"] == vocab.EXISTS.format(key="REQ-3")


async def test_a_retired_requirement_takes_no_link_and_a_linked_one_is_not_deleted(world):
    pay = await case(world, "Pay by card")
    made = await requirement(world, "REQ-1", title="Payments")
    held = await link(world, pay, "req-1")
    assert held["requirement_title"] == "Payments"
    refused = await call(world, "DELETE", f"/requirements/{made['id']}", user=world.lena, expect=409)
    assert refused["detail"] == vocab.STILL_LINKED.format(count="1 test case", key="REQ-1")
    await change(world, made["id"], status="retired")
    refund = await case(world, "Refund")
    assert (await link(world, refund, "REQ-1", expect=409))["detail"] == vocab.RETIRED_KEY.format(key="REQ-1")
    listed = await call(world, "GET", f"/cases/{pay}/requirements", user=world.vera)
    assert [(one["requirement_title"], one["requirement_status"]) for one in listed["items"]] == [("Payments", "retired")]
    assert await rows(world) == {}


async def test_the_records_are_listed_by_status_with_every_link(world):
    pay, old = await case(world, "Pay"), await case(world, "Old")
    held = {key: await requirement(world, key, title=title) for key, title in (
        ("REQ-1", "Pay by card"), ("REQ-2", "Refund 100% of it"), ("REQ-3", None))}
    await link(world, pay, "REQ-3")
    await link(world, old, "REQ-3")
    async with world.factory() as session:
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.id == old).values(status="deprecated"))
        batch = GenerationBatch(id=uuid.uuid4(), project_id=world.project.id)
        session.add(batch)
        await session.flush()                             # only a batch names REQ-9: it has no record, so it is not listed
        session.add(RequirementCoverage(
            batch_id=batch.id, project_id=world.project.id, requirement_id="REQ-9", covered_by_case_ids=[]))
        await session.commit()
    await change(world, held["REQ-1"]["id"], status="retired")

    everything = await listed(world)
    assert [(one["key"], one["title"], one["status"], one["linked_cases"]) for one in everything["items"]] == [
        ("REQ-1", "Pay by card", "retired", 0), ("REQ-2", "Refund 100% of it", "active", 0), ("REQ-3", None, "active", 2)]
    assert (everything["total"], everything["pages"]) == (3, 1) and everything["items"][0]["id"] == held["REQ-1"]["id"]
    assert [one["key"] for one in (await listed(world, status="retired"))["items"]] == ["REQ-1"]
    assert [one["key"] for one in (await listed(world, status="active", page=2, size=1))["items"]] == ["REQ-3"]
    assert [one["key"] for one in (await listed(world, q="CARD"))["items"]] == ["REQ-1"]
    assert [one["key"] for one in (await listed(world, q="req-2"))["items"]] == ["REQ-2"]
    assert [one["key"] for one in (await listed(world, q="100%"))["items"]] == ["REQ-2"]
    assert (await listed(world, q="_"))["total"] == 0     # a wildcard is a character here


async def test_linking_and_unlinking_at_once_never_loses_the_record(world):
    cases = [await case(world, f"Case {number}") for number in range(4)]
    first = await link(world, cases[0], "REQ-1")
    await asyncio.gather(unlink(world, cases[0], first["id"]), *(link(world, one, "req-1") for one in cases[1:]))
    async with world.factory() as session:
        held = (await session.execute(select(Link.requirement_id).where(Link.project_id == world.project.id))).scalars().all()
    made = await records(world)
    assert len(made) == 1 and set(held) == {next(iter(made.values())).id} and len(held) == 3
    # And the same new key from several people at once is one record.
    await asyncio.gather(*(link(world, one, "REQ-NEW") for one in cases))
    assert len(await records(world)) == 2


# ── the matrix ───────────────────────────────────────────────────────────────


async def test_the_matrix_says_what_closed_runs_say(world):
    plan_id, cases = await plan(world, "Pay", "Refund", "Receipt", "Export", "Login")
    ids = {title: made[0] for title, made in cases.items()}
    for title, key, kind in (
        ("Pay", "REQ-1", "verifies"), ("Refund", "REQ-1", "partially_verifies"), ("Receipt", "REQ-1", "related"),
        ("Refund", "REQ-2", "partially_verifies"), ("Export", "REQ-3", "verifies"), ("Receipt", "REQ-4", "related"),
        ("Login", "REQ-10", "verifies"),
    ):
        await link(world, ids[title], key, kind)
    await requirement(world, "REQ-5", title="Nobody tests this")
    await run_with(world, plan_id, {"Login": "failed"}, close=False)
    before = await matrix(world)
    assert [item["key"] for item in before["items"]] == ["REQ-1", "REQ-2", "REQ-3", "REQ-4", "REQ-5", "REQ-10"]
    assert before["results"] == {"measured": True, "reason": None, "closed_runs": 0}
    assert {item["key"]: item["result"] for item in before["items"]} == {
        "REQ-1": "not_run", "REQ-2": "not_run", "REQ-3": "not_run", "REQ-4": "not_covered", "REQ-5": "not_covered",
        "REQ-10": "not_run",
    }
    await run_with(world, plan_id, {"Pay": "passed", "Refund": "passed", "Receipt": "failed", "Export": "blocked", "Login": "skipped"})
    answer = await matrix(world)
    found = {item["key"]: item for item in answer["items"]}
    assert {key: item["result"] for key, item in found.items()} == {
        "REQ-1": "verified", "REQ-2": "partly_verified", "REQ-3": "blocked", "REQ-4": "not_covered",
        "REQ-5": "not_covered", "REQ-10": "not_run",                # a skipped case and an open run say nothing
    }
    assert {key: item["coverage"] for key, item in found.items()} == {
        "REQ-1": "verified", "REQ-2": "partly_verified", "REQ-3": "verified", "REQ-4": "related_only",
        "REQ-5": "no_link", "REQ-10": "verified",
    }
    assert answer["summary"] == {
        "requirements": 6, "coverage": {"no_link": 1, "related_only": 1, "partly_verified": 1, "verified": 3},
        "result": {"failed": 0, "blocked": 1, "not_covered": 2, "not_run": 1, "partly_verified": 1, "verified": 1},
    }
    first = found["REQ-1"]
    assert (first["linked_cases"], first["covering_cases"], first["result_counts"]) == (
        3, 2, {"failed": 0, "blocked": 0, "passed": 2, "not_run": 0})
    # The failed one first, though a related case decides nothing.
    assert [(cell["title"], cell["link_type"], cell["result"]) for cell in first["cases"]] == [
        ("Receipt", "related", "failed"), ("Pay", "verifies", "passed"), ("Refund", "partially_verifies", "passed")]
    assert first["cases"][1]["run"]["name"] == "Run 2" and found["REQ-10"]["cases"][0]["run"] is None

    # The newest result speaks: a later failure, then a later pass.
    await run_with(world, plan_id, {"Pay": "failed"})
    assert (await rows(world))["REQ-1"]["result"] == "failed"
    await run_with(world, plan_id, {"Pay": "passed"})
    assert (await rows(world))["REQ-1"]["result"] == "verified"
    # Both measures agree with the older statement.
    summary = await call(world, "GET", "/traceability/gaps", user=world.vera, params={"project_id": str(world.project.id)})
    assert (summary["summary"]["known"], summary["summary"]["verified"]) == (6, 3)


async def test_filters_pages_and_totals(world):
    pay = await case(world, "Pay")
    for number in range(1, 13):
        await requirement(world, f"REQ-{number}", title="Payment rule" if number % 2 else "Refund rule")
    await link(world, pay, "REQ-3")
    page = await matrix(world, page=2, size=5)
    assert [item["key"] for item in page["items"]] == [f"REQ-{number}" for number in range(6, 11)]
    assert (page["total"], page["pages"], page["page"], page["size"]) == (12, 3, 2, 5)
    assert (await matrix(world, page=9))["items"] == []
    assert [item["key"] for item in (await matrix(world, coverage="verified"))["items"]] == ["REQ-3"]
    assert (await matrix(world, result="not_covered"))["total"] == 11
    assert (await matrix(world, q="refund"))["total"] == 6
    assert sorted(await rows(world, q="req-1")) == ["REQ-1", "REQ-10", "REQ-11", "REQ-12"]
    one = await matrix(world, key="req-1")                # the key itself, not what it is a part of
    assert ([item["key"] for item in one["items"]], one["total"], one["summary"]["requirements"]) == (["REQ-1"], 1, 12)
    assert (await matrix(world, key="REQ-99"))["items"] == []
    nothing = await matrix(world, q="50%")
    assert (nothing["total"], nothing["summary"]["requirements"], nothing["reason"]) == (0, 12, None)


async def test_a_release_counts_its_own_runs_and_the_worst_environment(world):
    plan_id, cases = await plan(world, "Pay")
    await link(world, cases["Pay"][0], "REQ-1")
    release = str(world.release.id)
    staging, test = [
        (await call(world, "POST", "/environments", user=world.lena, expect=201, json={
            "project_id": str(world.project.id), "name": name, "type": "test"}))["id"]
        for name in ("Staging", "Test")
    ]
    await run_with(world, plan_id, {"Pay": "passed"})
    assert (await rows(world))["REQ-1"]["result"] == "verified"
    inside = await matrix(world, release_id=release)
    assert (inside["items"][0]["result"], inside["results"]["closed_runs"]) == ("not_run", 0)
    assert inside["release"] == {"id": release, "name": "Release 2.4"}

    await run_with(world, plan_id, {"Pay": "failed"}, release_id=release, environment_ids=[staging])
    await run_with(world, plan_id, {"Pay": "passed"}, release_id=release, environment_ids=[test])
    cell = (await rows(world, release_id=release))["REQ-1"]["cases"][0]
    assert (cell["result"], cell["run"]["environment"], cell["run"]["environments"]) == ("failed", "Staging", 2)
    assert (await rows(world))["REQ-1"]["result"] == "verified"             # without a release the newest result speaks
    await run_with(world, plan_id, {"Pay": "passed"}, release_id=release, environment_ids=[staging])
    assert (await rows(world, release_id=release))["REQ-1"]["result"] == "verified"


async def test_a_baseline_keeps_its_links_and_its_versions(world):
    plan_id, cases = await plan(world, "Pay", "Refund")
    pay, refund = cases["Pay"][0], cases["Refund"][0]
    held = await link(world, pay, "REQ-1")                  # saves no version of the case
    await link(world, refund, "REQ-OLD")
    await run_with(world, plan_id, {"Pay": "passed", "Refund": "passed"})
    frozen = await baseline(world, "Sprint 42")
    await unlink(world, pay, held["id"])
    await link(world, pay, "REQ-2")
    await edit(world, pay, title="Pay by any card")
    later, _none = await plan(world, name="Sprint 43")      # a plan runs the version its cases had when they were added
    await add(world, later, pay)
    await run_with(world, later, {"Pay by any card": "failed"})

    today = await rows(world)
    assert (sorted(today), today["REQ-2"]["result"]) == (["REQ-2", "REQ-OLD"], "failed")
    then = await matrix(world, baseline_id=frozen["id"])
    found = {item["key"]: item for item in then["items"]}
    assert {key: (item["coverage"], item["result"]) for key, item in found.items()} == {
        "REQ-1": ("verified", "verified"),                  # the link of then, the result of the frozen version
        "REQ-2": ("no_link", "not_covered"), "REQ-OLD": ("verified", "verified"),
    }
    assert found["REQ-1"]["cases"][0]["version"] == 1 and then["baseline"]["name"] == "Sprint 42"
    assert then["cases_without_recorded_links"] == 0

    # A baseline from before 0310 is read by its versions, and says what it cannot know.
    async with world.factory() as session:
        await session.execute(update(BaselineItemRow).where(BaselineItemRow.baseline_id == uuid.UUID(frozen["id"])).values(requirement_links=None))
        await session.execute(update(CaseVersionRow).where(CaseVersionRow.test_case_id == refund).values(requirement_links=None))
        await session.commit()
    older = await matrix(world, baseline_id=frozen["id"])
    assert older["cases_without_recorded_links"] == 1
    assert {item["key"]: item["coverage"] for item in older["items"]} == {"REQ-2": "no_link", "REQ-OLD": "no_link"}

    # A requirement retired since is not in it either.
    async with world.factory() as session:
        await session.execute(delete(BaselineItemRow).where(BaselineItemRow.test_case_id == refund))
        await session.commit()
    again = await baseline(world, "Sprint 43")
    await change(world, today["REQ-2"]["requirement_id"], status="retired")
    assert "REQ-2" not in await rows(world, baseline_id=again["id"])


async def test_the_export_holds_what_the_matrix_shows(world):
    plan_id, cases = await plan(world, "Pay", "Refund")
    pay = cases["Pay"][0]
    await requirement(world, "REQ-1", title="Pay by card", external_url="https://tracker.example/1")
    await requirement(world, "REQ-9", title="Nobody tests this")
    await link(world, pay, "REQ-1")
    # The title is the requirement's own, as on the page, whatever the link was given.
    await link(world, cases["Refund"][0], "REQ-1", "partially_verifies", requirement_title="Old words")
    run = await run_with(world, plan_id, {"Pay": "failed"}, release_id=str(world.release.id))
    frozen = await baseline(world, "Sprint 42")

    async def exported(expect=200, **params):
        return await call(world, "GET", "/traceability/export", user=world.vera, expect=expect, params={
            "project_id": str(world.project.id), "format": "json", **params})

    document = await exported()
    shown = [(row["requirement_key"], row["requirement_title"], row["case_title"], row["requirement_result"], row["result"],
              row["run_number"], row["release"], row["case_version"], row["linked_by"] is not None) for row in document["rows"]]
    assert shown == [
        ("REQ-1", "Pay by card", "Pay", "failed", "failed", run["number"], "Release 2.4", 1, True),
        ("REQ-1", "Pay by card", "Refund", "failed", None, None, None, 1, True),
        ("REQ-9", "Nobody tests this", None, "not_covered", None, None, None, None, False),
    ]
    assert (document["rows"][0]["requirement_url"], document["rows"][0]["requirement_status"]) == ("https://tracker.example/1", "active")
    assert document["requirement_results"] == {
        "failed": 1, "blocked": 0, "not_covered": 1, "not_run": 0, "partly_verified": 0, "verified": 0}

    # A later pass outside the release changes the project's answer and not the release's.
    await run_with(world, plan_id, {"Pay": "passed"})
    assert [row["result"] for row in (await exported())["rows"]] == ["passed", None, None]
    inside = await exported(release_id=str(world.release.id))
    assert [row["result"] for row in inside["rows"]] == ["failed", None, None] and inside["release"]["name"] == "Release 2.4"

    # For a baseline: the links and versions of then. A link added since is not in it.
    await link(world, pay, "REQ-9")
    then = await exported(baseline_id=frozen["id"])
    assert [(row["requirement_key"], row["case_title"], row["state"]) for row in then["rows"]] == [
        ("REQ-1", "Pay", "verified"), ("REQ-1", "Refund", "verified"), ("REQ-9", None, "no_link")]
    assert then["baseline"]["name"] == "Sprint 42"
    await exported(expect=404, baseline_id=str(uuid.uuid4()))
    await exported(expect=403, release_id=str(uuid.uuid4()))      # unknown and forbidden answer alike

    # A retired requirement's link is still listed, and says so. Without runs there is no result at all.
    held = (await records(world))["REQ-1"]
    await change(world, str(held.id), status="retired")
    world.flag.on = False
    document = await exported()
    assert [(row["requirement_key"], row["requirement_status"], row["state"], row["requirement_result"], row["result"])
            for row in document["rows"]] == [
        ("REQ-1", "retired", None, None, None), ("REQ-1", "retired", None, None, None), ("REQ-9", "active", "verified", None, None)]
    assert {(row["requirement_title"], row["requirement_url"]) for row in document["rows"][:2]} == {
        ("Pay by card", "https://tracker.example/1")}
    assert "requirement_results" not in document


async def test_without_runs_only_the_links_are_counted(world):
    pay = await case(world, "Pay")
    await link(world, pay, "REQ-1")
    world.flag.on = False
    answer = await matrix(world)
    assert answer["results"] == {"measured": False, "reason": vocab.RUNS_OFF, "closed_runs": None}
    assert (answer["summary"]["result"], answer["items"][0]["result"], answer["items"][0]["coverage"]) == (None, None, "verified")
    assert answer["items"][0]["cases"][0]["result"] is None


async def test_a_retired_or_unreviewed_case_covers_nothing(world):
    pay = await case(world, "Pay")
    await link(world, pay, "REQ-1")
    async with world.factory() as session:
        await session.execute(update(ManagedTestCase).where(ManagedTestCase.id == pay).values(status="deprecated"))
        await session.commit()
    item = (await rows(world))["REQ-1"]
    assert (item["coverage"], item["result"], item["linked_cases"], item["cases"]) == ("no_link", "not_covered", 0, [])


async def test_a_requirement_with_many_cases_counts_them_all(world):
    async with world.factory() as session:
        cases = [
            ManagedTestCase(
                id=uuid.uuid4(), project_id=world.project.id, title=f"Case {number:02}", status="active", version=1,
                priority="medium", severity="major", test_type="functional", is_automated=False,
                automation_status="not_automated", ai_generated=False,
            )
            for number in range(vocab.CASES_PER_REQUIREMENT + 5)
        ]
        session.add_all(cases)
        await session.flush()
        session.add_all([
            Link(project_id=world.project.id, test_case_id=one.id, requirement_key="REQ-1", requirement_key_norm="REQ-1",
                 link_type="verifies")
            for one in cases
        ])
        await session.commit()
    item = (await rows(world))["REQ-1"]
    assert (item["linked_cases"], len(item["cases"]), item["cases"][0]["title"]) == (55, 50, "Case 00")


async def test_the_statements_read_through_indexes(world):
    """No table scan is needed for the links of a project, the runs' results or the records."""
    async with world.factory() as session:
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        for statement in (
            matrices.coverage_statement(world.project.id, release_id=None, baseline_id=None, with_results=True),
            matrices.cases_statement(
                world.project.id, ["REQ-1"], release_id=None, baseline_id=uuid.uuid4(), with_results=True, limit=50),
            links.records_statement(world.project.id),
        ):
            sql = str(statement.compile(dialect=session.bind.dialect, compile_kwargs={"literal_binds": True}))
            scanned = "\n".join((await session.execute(text("EXPLAIN " + sql.replace(":", r"\:")))).scalars().all())
            assert "Seq Scan" not in scanned, scanned


# ── the backfill ─────────────────────────────────────────────────────────────


async def test_the_backfill_gives_each_key_one_record_and_changes_no_count(world):
    pay, refund = await case(world, "Pay"), await case(world, "Refund")
    for one, key, title, kind in (
        (pay, "req-1", None, "verifies"), (refund, "REQ-1", "Payments", "related"), (pay, "REQ-2", None, "related"),
        (refund, "REQ-3", "Exports", "verifies"),
    ):
        await link(world, one, key, kind, **({"requirement_title": title} if title else {}))
    async with world.factory() as session:                  # as they were before 0310
        await session.execute(update(Link).where(Link.project_id == world.project.id).values(requirement_id=None))
        await session.execute(delete(Requirement).where(Requirement.project_id == world.project.id))
        await session.commit()
    gaps = {"user": world.vera, "params": {"project_id": str(world.project.id)}}
    before = (await call(world, "GET", "/traceability/gaps", **gaps), await matrix(world))
    assert {item["requirement_id"] for item in before[1]["items"]} == {None}

    async with world.factory() as session:
        assert (await service.links_without_record(session))["without_record"] >= 4
        one = await service.backfill_batch(session, batch_size=1)       # a stop after any batch leaves it usable
        await session.commit()
    assert one == {"links": 1, "requirements": 1}
    report = await run_requirement_backfill(world.factory, batch_size=2)
    assert (report["waiting"], report["written"] >= 3) == (0, True)
    made = await records(world)
    assert {key: (row.title, row.source, row.created_by_id) for key, row in made.items()} == {
        "req-1": ("Payments", "test_case", world.tess.id), "REQ-2": (None, "test_case", world.tess.id),
        "REQ-3": ("Exports", "test_case", world.tess.id),
    }
    async with world.factory() as session:
        pointed = (
            await session.execute(
                select(Link.requirement_key_norm, Requirement.key_norm)
                .join(Requirement, Requirement.id == Link.requirement_id).where(Link.project_id == world.project.id)
            )
        ).all()
        assert len(pointed) == 4 and all(mine == theirs for mine, theirs in pointed)
    after = (await call(world, "GET", "/traceability/gaps", **gaps), await matrix(world))
    assert after[0] == before[0] and after[1]["summary"] == before[1]["summary"]
    again = await run_requirement_backfill(world.factory)
    assert (again["written"], again["waiting"]) == (0, 0)


async def test_the_backfill_leaves_a_link_somebody_is_changing(world):
    pay = await case(world, "Pay")
    held = await link(world, pay, "REQ-1")
    async with world.factory() as session:
        await session.execute(update(Link).where(Link.id == uuid.UUID(held["id"])).values(requirement_id=None))
        await session.commit()
    async with world.factory() as busy, world.factory() as session:
        await busy.execute(select(Link).where(Link.id == uuid.UUID(held["id"])).with_for_update())
        assert await service.backfill_batch(session) == {"links": 0, "requirements": 0}
        await session.rollback()
        await busy.rollback()
    async with world.factory() as session:
        assert await service.backfill_batch(session) == {"links": 1, "requirements": 0}     # its record is there
        await session.commit()
        count = await session.scalar(select(func.count()).select_from(Link).where(Link.requirement_id.is_(None)))
    assert count == 0
