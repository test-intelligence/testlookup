"""TM-7 R2: the requirement matrix and its export through the real statements, in memory.

Which test case covers a requirement, which result speaks for it, and that a filter never changes the totals. The
links a baseline froze are JSONB: ``tests/integration/test_requirements_postgres.py`` reads those.
"""
from __future__ import annotations

import csv
import io
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.postgres import TestBaseline as BaselineRow
from app.services import requirement_matrix_service as matrices
from app.services import requirement_vocab as vocab
from app.services import test_management_data_export as exports
from tests.requirement_unit_world import add, call, case, link, plan_run, requirement, requirement_world


@pytest.fixture
async def world(monkeypatch):
    async with requirement_world(monkeypatch) as made:
        yield made


async def matrix(world, *, by=None, expect=200, **params):
    return await call(world, "GET", "/traceability/matrix", by=by or world.vera, expect=expect, params={
        "project_id": str(world.project.id), **{name: str(value) for name, value in params.items()}})


async def rows(world, **params):
    return {item["key"]: item for item in (await matrix(world, **params))["items"]}


async def table(world, **asked):
    async with world.maker() as db:
        return await exports.traceability_table(db, project_id=world.project.id, **asked)


async def test_a_requirement_is_what_its_covering_cases_did_in_closed_runs(world):
    pay, refund, receipt, export, login = [
        await case(world, title) for title in ("Pay", "Refund", "Receipt", "Export", "Login")]
    for one, key, kind in (
        (pay, "REQ-1", "verifies"), (refund, "REQ-1", "partially_verifies"), (receipt, "REQ-1", "related"),
        (refund, "REQ-2", "partially_verifies"), (export, "REQ-3", "verifies"), (receipt, "REQ-4", "related"),
        (login, "REQ-10", "verifies"),
    ):
        await link(world, one, key, kind)
    await requirement(world, "REQ-5", title="Nobody tests this")
    await plan_run(world, [(login, "failed")], state="open")
    before = await matrix(world)
    assert [(item["key"], item["result"]) for item in before["items"]] == [
        ("REQ-1", "not_run"), ("REQ-2", "not_run"), ("REQ-3", "not_run"), ("REQ-4", "not_covered"),
        ("REQ-5", "not_covered"), ("REQ-10", "not_run")]                            # people count 5 before 10
    assert before["results"] == {"measured": True, "reason": None, "closed_runs": 0}

    await plan_run(world, [(pay, "passed"), (refund, "passed"), (receipt, "failed"), (export, "blocked"), (login, "skipped")])
    answer = await matrix(world)
    found = {item["key"]: item for item in answer["items"]}
    assert {key: (item["coverage"], item["result"]) for key, item in found.items()} == {
        "REQ-1": ("verified", "verified"), "REQ-2": ("partly_verified", "partly_verified"),
        "REQ-3": ("verified", "blocked"), "REQ-4": ("related_only", "not_covered"), "REQ-5": ("no_link", "not_covered"),
        "REQ-10": ("verified", "not_run"),                                          # a skipped case says nothing
    }
    assert answer["summary"] == {
        "requirements": 6, "coverage": {"verified": 3, "partly_verified": 1, "related_only": 1, "no_link": 1},
        "result": {"failed": 0, "blocked": 1, "not_covered": 2, "not_run": 1, "partly_verified": 1, "verified": 1},
    }
    first = found["REQ-1"]
    assert (first["linked_cases"], first["covering_cases"], first["result_counts"]) == (
        3, 2, {"failed": 0, "blocked": 0, "passed": 2, "not_run": 0})
    assert [(cell["title"], cell["link_type"], cell["result"]) for cell in first["cases"]] == [
        ("Receipt", "related", "failed"), ("Pay", "verifies", "passed"), ("Refund", "partially_verifies", "passed")]
    assert first["cases"][1]["run"]["name"] == "Run 2" and found["REQ-10"]["cases"][0]["run"] is None
    assert (found["REQ-5"]["title"], found["REQ-5"]["source"], found["REQ-5"]["cases"]) == ("Nobody tests this", "manual", [])

    await plan_run(world, [(pay, "failed")])                                        # the newest result speaks
    assert (await rows(world))["REQ-1"]["result"] == "failed"
    await plan_run(world, [(pay, "passed")])
    await plan_run(world, [(pay, "failed")], minutes=0)                             # an older one, recorded late
    assert (await rows(world))["REQ-1"]["result"] == "verified"


async def test_retired_and_unreviewed_cases_and_other_projects_cover_nothing(world):
    old, draft = await case(world, "Old", status="archived"), await case(world, "Draft", pr_draft_decision="pending")
    theirs, pay = await case(world, "Theirs", project=world.other), await case(world, "Pay")
    for number, one in enumerate((old, draft, theirs, pay), start=1):
        await link(world, one, f"REQ-{number}")
    await plan_run(world, [(old, "failed"), (draft, "failed"), (theirs, "failed"), (pay, "passed")])
    for key in ("REQ-1", "REQ-2", "REQ-3"):
        await requirement(world, key)
    await requirement(world, "REQ-5", status="retired")
    await requirement(world, "REQ-6", source="test_case")                           # its links are gone: no requirement
    assert {
        key: (item["coverage"], item["linked_cases"], item["result"], len(item["cases"]))
        for key, item in (await rows(world)).items()
    } == {
        "REQ-1": ("no_link", 0, "not_covered", 0), "REQ-2": ("no_link", 0, "not_covered", 0),
        "REQ-3": ("no_link", 0, "not_covered", 0), "REQ-4": ("verified", 1, "verified", 1)}


async def test_a_filter_chooses_and_never_changes_the_totals(world):
    pay = await case(world, "Pay")
    for number in range(1, 13):
        await requirement(world, f"REQ-{number}", title="Payment rule" if number % 2 else "Refund rule")
    await link(world, pay, "REQ-3")
    page = await matrix(world, page=2, size=5)
    assert [item["key"] for item in page["items"]] == [f"REQ-{number}" for number in range(6, 11)]
    assert (page["total"], page["pages"], page["page"], page["size"]) == (12, 3, 2, 5)
    assert (await matrix(world, page=9))["items"] == []
    assert list(await rows(world, coverage="verified")) == ["REQ-3"]
    assert (await matrix(world, result="not_covered"))["total"] == 11
    assert (await matrix(world, q="refund"))["total"] == 6
    assert list(await rows(world, q="req-1")) == ["REQ-1", "REQ-10", "REQ-11", "REQ-12"]
    one = await matrix(world, key="req-1")
    assert ([item["key"] for item in one["items"]], one["total"], one["summary"]["requirements"]) == (["REQ-1"], 1, 12)
    assert (await matrix(world, coverage="covered", expect=422))["detail"] == vocab.LINK_STATE_INVALID
    assert (await matrix(world, result="passed", expect=422))["detail"] == vocab.RESULT_STATE_INVALID
    await call(world, "GET", "/traceability/matrix", expect=422)                    # no project


async def test_a_release_counts_its_own_runs_and_the_worst_environment(world):
    pay = await case(world, "Pay")
    await link(world, pay, "REQ-1")
    release = world.release
    await plan_run(world, [(pay, "passed")])
    outside = await matrix(world, release_id=release.id)
    assert (outside["items"][0]["result"], outside["results"]["closed_runs"]) == ("not_run", 0)
    assert outside["release"] == {"id": str(release.id), "name": "Release 2.4"}
    await plan_run(world, [(pay, "failed")], release=release, environment="Staging")
    await plan_run(world, [(pay, "passed")], release=release, environment="Test")
    cell = (await rows(world, release_id=release.id))["REQ-1"]["cases"][0]
    assert (cell["result"], cell["run"]["environment"], cell["run"]["environments"]) == ("failed", "Staging", 2)
    assert (await rows(world))["REQ-1"]["result"] == "verified"                     # without a release: the newest
    await plan_run(world, [(pay, "passed")], release=release, environment="STAGING")
    assert (await rows(world, release_id=release.id))["REQ-1"]["result"] == "verified"


async def test_a_release_or_a_baseline_of_another_project_is_not_shown(world):
    foreign = await add(world, BaselineRow(
        id=uuid.uuid4(), project_id=world.other.id, name="Theirs", source_kind="plan", content_digest="x", item_count=0))
    await matrix(world, release_id=world.release.id, by=world.otto, expect=403)
    await matrix(world, release_id=uuid.uuid4(), expect=403)
    assert (await matrix(world, baseline_id=foreign.id, expect=404))["detail"] == vocab.BASELINE_NOT_FOUND
    async with world.maker() as db:
        with pytest.raises(HTTPException) as refused:
            await matrices.release_of(db, world.other.id, world.release.id)
    assert (refused.value.status_code, refused.value.detail) == (404, vocab.RELEASE_NOT_FOUND)


async def test_without_plan_runs_only_the_links_are_counted(world):
    pay = await case(world, "Pay")
    await link(world, pay, "REQ-1")
    await plan_run(world, [(pay, "failed")])
    world.on.discard("test_plan_runs")
    answer = await matrix(world)
    assert answer["results"] == {"measured": False, "reason": vocab.RUNS_OFF, "closed_runs": None}
    [item] = answer["items"]
    assert (item["coverage"], item["result"], item["result_counts"], answer["summary"]["result"]) == ("verified", None, None, None)
    assert [(cell["title"], cell["result"], cell["run"]) for cell in item["cases"]] == [("Pay", None, None)]


async def test_a_long_list_of_cases_is_cut_and_counted_in_full(world, monkeypatch):
    monkeypatch.setattr(vocab, "CASES_PER_REQUIREMENT", 2)
    made = [await case(world, title) for title in ("C", "a", "B")]
    for one in made:
        await link(world, one, "REQ-1")
    await plan_run(world, [(made[0], "blocked")])
    [item] = (await matrix(world))["items"]
    assert ([cell["title"] for cell in item["cases"]], item["linked_cases"]) == (["C", "a"], 3)     # what needs a look first


async def test_a_baseline_adds_the_keys_it_froze_but_not_the_retired_ones(world, monkeypatch):
    """The frozen links themselves are read on PostgreSQL; here they are given."""
    await requirement(world, "REQ-1", title="Known today")
    await requirement(world, "REQ-3", status="retired")
    frozen = [SimpleNamespace(
        norm=norm, key=norm.lower(), title="As it was", linked=1, covering=1, verifies=True, partly=False, failed=0,
        blocked=0, passed=1, verified_by_result=True) for norm in ("REQ-2", "REQ-3")]
    async with world.maker() as db:
        real = db.execute

        async def execute(statement, *args, **kwargs):
            return SimpleNamespace(all=lambda: frozen) if statement == "frozen" else await real(statement, *args, **kwargs)

        monkeypatch.setattr(db, "execute", execute)
        monkeypatch.setattr(matrices, "coverage_statement", lambda *_args, **_kwargs: "frozen")
        items, truncated = await matrices.requirements_with_coverage(
            db, world.project.id, release_id=None, baseline_id=uuid.uuid4(), with_results=True)
    assert [(item["key"], item["coverage"], item["result"], item["title"]) for item in items] == [
        ("REQ-1", "no_link", "not_covered", "Known today"), ("req-2", "verified", "verified", "As it was")]
    assert truncated is False


# ── the export ───────────────────────────────────────────────────────────────


async def test_the_export_has_a_row_for_each_linked_case_and_each_gap(world):
    pay = await case(world, "Pay", version=3)
    old = await case(world, "Old", status="deprecated")
    await requirement(world, "REQ-1", title="Pay by card", tracker="jira", tracker_title="Card", tracker_status="Done",
                      tracker_url="https://jira.invalid/browse/REQ-1", tracker_checked_at=world.t0)
    await requirement(world, "REQ-2", title="Refund", external_url="https://x.invalid/2")
    await requirement(world, "REQ-3", title="Fax", status="retired")
    await link(world, pay, "REQ-1", created_by_id=world.lena.id)
    await link(world, old, "REQ-1", requirement_title="Typed with the link")
    await link(world, pay, "REQ-3")
    run = await plan_run(world, [(pay, "failed")], release=world.release, environment="Staging")
    made = await table(world, with_results=True)
    found = {(row["requirement_key"], row["case_title"]): row for row in made.rows}
    assert set(found) == {("REQ-1", "Pay"), ("REQ-1", "Old"), ("REQ-2", None), ("REQ-3", "Pay")}
    first = found[("REQ-1", "Pay")]
    assert {name: first[name] for name in (
        "requirement_title", "state", "requirement_status", "requirement_url", "tracker_title", "tracker_status",
        "requirement_result", "result", "run", "environment", "release", "case_version", "linked_by",
    )} == {
        "requirement_title": "Pay by card", "state": "verified", "requirement_status": "active",
        "requirement_url": "https://jira.invalid/browse/REQ-1", "tracker_title": "Card", "tracker_status": "Done",
        "requirement_result": "failed", "result": "failed", "run": run.name, "environment": "Staging",
        "release": "Release 2.4", "case_version": 3, "linked_by": "Lena Lead",
    }
    assert (found[("REQ-1", "Old")]["result"], found[("REQ-1", "Old")]["case_status"]) == (None, "deprecated")
    gap = found[("REQ-2", None)]
    assert (gap["state"], gap["requirement_url"], gap["sources"], gap["requirement_result"], gap["linked_by"]) == (
        "no_link", "https://x.invalid/2", ["record"], "not_covered", None)
    retired = found[("REQ-3", "Pay")]
    assert (retired["requirement_status"], retired["state"], retired["requirement_title"], retired["sources"]) == (
        "retired", None, "Fax", ["link"])
    assert made.meta["requirements"] == 2 and made.meta["requirement_results"]["failed"] == 1
    assert {column for column, _label in exports.TRACEABILITY_COLUMNS} == set(first)


async def test_the_export_for_a_release_says_so_and_without_runs_has_no_results(world):
    pay = await case(world, "Pay")
    await link(world, pay, "REQ-1")
    await plan_run(world, [(pay, "passed")])
    inside = await table(world, with_results=True, release_id=world.release.id)
    assert [(row["requirement_result"], row["result"]) for row in inside.rows] == [("not_run", None)]
    assert inside.meta["release"] == {"id": str(world.release.id), "name": "Release 2.4"}
    plain = await table(world)
    assert "requirement_results" not in plain.meta and plain.rows[0]["requirement_result"] is None

    # The route asks for results only when plan runs are on, and only of a release the caller may read.
    async def exported(release=world.release.id, **kwargs):
        text = await call(world, "GET", "/traceability/export", params={
            "project_id": str(world.project.id), "release_id": str(release)}, **{"by": world.vera, **kwargs})
        return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff")))) if kwargs.get("expect", 200) == 200 else None

    [row] = await exported()
    assert (row["Requirement"], row["Case Title"], row["Requirement Result"]) == ("REQ-1", "Pay", "not_run")
    world.on.discard("test_plan_runs")
    assert [row["Requirement Result"] for row in await exported()] == [""]
    await exported(by=world.otto, expect=403)
    await exported(release=uuid.uuid4(), expect=403)
