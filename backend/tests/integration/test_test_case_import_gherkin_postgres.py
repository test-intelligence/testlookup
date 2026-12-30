"""TM-1 I6 against real PostgreSQL: importing a Gherkin ``.feature`` file.

1. Each scenario becomes a case, in the request and in the background, with its steps, background, tags and examples.
2. Importing the file again adds nothing but what is new, and says which scenarios were there. What an export of the
   cases holds is what the import made of them.
3. A scenario that cannot be imported is reported by its line, and the others are imported.
4. An import of a feature file is undone as any other.
5. Migration 0320 can be taken back while such an import is stored, and applied again.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core import test_library_vocab as v
from app.services import test_case_import_gherkin as gherkin
from app.services import test_case_import_job_vocab as vocab
from tests.integration.import_job_world import (
    count,
    direct,
    edited,
    exported,
    import_world,
    imported,
    read,
    rows,
    start,
    stored,
    work,
)
from tests.integration.plan_run_world import call

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MIGRATION = Path(__file__).resolve().parents[2] / "migrations/versions/0320_test_case_import_gherkin.py"
NAME = "checkout.feature"
FEATURE = """\
@payments
Feature: Checkout
  As a customer I want to pay.

  Background:
    Given a full basket

  Scenario: Pay with a card
    When I pay
      | card | Visa |
    Then the order is paid

  @new
  Scenario Outline: Pay with <card>
    When I pay with <card>

    Examples:
      | card |
      | Visa |
      | Amex |
"""
MORE = FEATURE + """
  Scenario: No
    Given a name that is too short

  Scenario: Pay with a card
    When I pay
      | card | Visa |
    Then the order is paid
"""


@pytest.fixture
async def world(monkeypatch):
    async with import_world(monkeypatch) as made:
        yield made


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("background", [False, True])
async def test_each_scenario_becomes_a_case(world, background):
    if background:
        done = await imported(world, FEATURE.encode(), name=NAME)
        assert world.store.objects == {}                       # the stored file goes with the end of the import
        report = done
        assert (done["format"], done["mapping_report"], done["summary"]["created"]) == ("gherkin", None, 2)
    else:
        report = await direct(world, FEATURE.encode(), name=NAME)
        assert (report["format"], report["mapping_report"], report["summary"]["created"]) == ("gherkin", None, 2)
    assert report["headers"] == {
        "recognised": ["Feature", "Background", "Scenario", "Steps", "Examples", "Tags"],
        "ignored": ["Feature description"], "unknown": [],
    }

    card = await stored(world, "Pay with a card")
    assert (card.suite_name, card.preconditions, card.tags) == ("Checkout", "Given a full basket", ["payments"])
    assert (card.priority, card.test_type, card.status) == ("medium", "functional", "draft")
    assert [step["action"] for step in card.steps] == ["When I pay\n| card | Visa |", "Then the order is paid"]
    outline = await stored(world, "Pay with <card>")
    assert outline.tags == ["payments", "new"] and outline.test_data == "| card |\n| Visa |\n| Amex |"
    assert [(one["name"], one["value"]) for one in outline.parameters] == [("card", "Visa | Amex")]


async def test_a_mapping_that_a_client_sends_along_does_nothing(world):
    mapping = {"columns": {"Case Name": "Title"}, "values": {"Priority": {"Must have": "critical"}}}
    done = await direct(world, FEATURE.encode(), name=NAME, mapping=mapping)
    assert (done["summary"]["created"], done["mapping_report"]) == (2, None)


# ── 2 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["create", "upsert"])
async def test_importing_the_file_again_adds_only_what_is_new(world, mode):
    await direct(world, FEATURE.encode(), name=NAME)
    changed = FEATURE.replace("Then the order is paid", "Then the order is paid at once")
    again = await direct(world, changed.encode(), name=NAME, mode=mode, expected=("created", "duplicate"))
    assert [(row["row"], row["outcome"]) for row in again["rows"]] == [(8, "created"), (14, "duplicate")]
    assert again["rows"][1]["duplicate_of"]["case_id"] == str((await stored(world, "Pay with <card>")).id)
    assert await count(world) == 3


async def test_an_export_of_the_imported_cases_goes_back_in_without_a_change(world):
    """Tables, doc strings and several values of a parameter pass through every column of the export."""
    await direct(world, FEATURE.encode(), name=NAME)
    again = await direct(world, edited(await exported(world)), mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["unchanged", "unchanged"], again["rows"]


# ── 3 ────────────────────────────────────────────────────────────────────────


async def test_a_scenario_that_cannot_be_imported_is_reported_by_its_line(world):
    check = await start(world, MORE.encode(), name=NAME)
    assert await work(world) == ["checked"]
    told = {row["row"]: (row["outcome"], row["reasons"]) for row in await rows(world, check["id"])}
    assert told == {
        8: ("create", []), 14: ("create", []), 22: ("invalid", [v.IMPORT_ROW_SCENARIO_NAME]),
        25: ("duplicate", [v.IMPORT_DUPLICATE_LINE.format(row=8)]),
    }
    await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, check["id"]))["summary"]["created"] == await count(world) == 2


async def test_a_file_that_is_no_feature_file_is_refused_with_the_line(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}
    answer = await call(world, "POST", "/cases/import", params=params, files={"file": (NAME, b"Title\nPay\n")}, expect=422)
    problems = "Line 1: 'Title' is not expected here. Line 2: 'Pay' is not expected here."
    assert answer["detail"] == gherkin.NOT_READABLE.format(problems=problems)

    check = await start(world, b"Title\nPay\n", name=NAME)
    assert await work(world) == ["failed"]
    failed = await read(world, check["id"])
    assert failed["status"] == "failed" and problems in failed["error"]


async def test_a_feature_file_too_large_to_parse_is_refused_in_the_background_too(world):
    check = await start(world, b"#" * (vocab.JOB_MAX_FEATURE_BYTES + 1), name=NAME)
    assert await work(world) == ["failed"]
    assert vocab.SENTENCES["feature_too_large"] in (await read(world, check["id"]))["error"]


# ── 4 ────────────────────────────────────────────────────────────────────────


async def test_an_import_of_a_feature_file_is_undone(world):
    done = await imported(world, FEATURE.encode(), name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, done["id"]))["undo"]["deprecated"] == 2
    assert (await stored(world, "Pay with a card")).status == "deprecated"


# ── 5 ────────────────────────────────────────────────────────────────────────


async def test_the_migration_is_taken_back_with_such_an_import_stored_and_applied_again(world):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0320_pg", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    done = await direct(world, FEATURE.encode(), name=NAME)

    async with world.factory() as db:                          # one transaction, never committed: others use the table
        conn = await db.connection()

        def step(name: str) -> None:
            def run(sync_conn) -> None:
                module.op = Operations(MigrationContext.configure(sync_conn))
                getattr(module, name)()
            return run

        async def allowed() -> str:
            return await db.scalar(text("select pg_get_constraintdef(oid) from pg_constraint where conname = 'ck_tci_format'"))

        before = await allowed()
        await conn.run_sync(step("downgrade"))
        assert "gherkin" not in await allowed()
        kept = await db.scalar(text("select format from test_case_imports where project_id = :p"), {"p": world.project.id})
        assert kept == "csv"
        await conn.run_sync(step("upgrade"))
        assert await allowed() == before and "gherkin" in before
        await db.rollback()
    assert done["summary"]["created"] == 2
