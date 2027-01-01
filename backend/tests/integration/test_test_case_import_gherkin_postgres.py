"""TM-1 I6 against real PostgreSQL: importing Gherkin ``.feature`` files.

1. Each scenario becomes a case, in the request and in the background, with its steps, background, tags and examples.
2. Importing the file again adds nothing but what is new, and says which scenarios were there. What an export of the
   cases holds is what the import made of them.
3. A scenario that cannot be imported is reported by its line, and the others are imported.
4. An import of a feature file is undone as any other.
5. Migration 0320 can be taken back while such an import is stored, and applied again (0322, which came
   after it and lists the formats anew, is taken back first and applied last, as a downgrade does it).
6. With ``mode=upsert`` a scenario that was imported before updates its case: what the file says is the file's,
   everything else stays. An update is undone as any other.
7. Several feature files come as one ``.zip``, in the request and in the background: each row says its file and line,
   and a file that cannot be read is a row of its own.
"""
from __future__ import annotations

import csv
import importlib.util
import io
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core import test_library_vocab as v
from app.services import test_case_field_vocab as field_vocab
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
from tests.integration.plan_run_world import call, edit

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

VERSIONS = Path(__file__).resolve().parents[2] / "migrations/versions"
MIGRATION = VERSIONS / "0320_test_case_import_gherkin.py"
#: It replaces the same CHECK: a downgrade takes it back before 0320.
LATER_MIGRATION = VERSIONS / "0322_test_case_import_xml.py"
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


async def test_importing_the_file_again_adds_only_what_is_new(world):
    await direct(world, FEATURE.encode(), name=NAME)
    card, outline = await stored(world, "Pay with a card"), await stored(world, "Pay with <card>")
    assert (card.external_ref, outline.external_ref) == ("gherkin:Checkout / Pay with a card", "gherkin:Checkout / Pay with <card>")
    changed = FEATURE.replace("Then the order is paid", "Then the order is paid at once") + "\n  Scenario: Pay later\n    When I wait\n"
    again = await direct(world, changed.encode(), name=NAME, expected=("created", "duplicate"))
    assert [(row["row"], row["outcome"], row["reasons"]) for row in again["rows"]] == [
        (8, "duplicate", [v.IMPORT_DUPLICATE_SCENARIO]), (14, "duplicate", [v.IMPORT_DUPLICATE_EXISTING]), (22, "created", []),
    ]
    assert [row["duplicate_of"] and row["duplicate_of"]["case_id"] for row in again["rows"]] == [str(card.id), str(outline.id), None]
    after = await stored(world, "Pay with a card")
    assert (after.version, after.steps) == (card.version, card.steps)          # without mode=upsert nothing is updated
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

    def load(path: Path):
        spec = importlib.util.spec_from_file_location(f"m_{path.name[:4]}_pg", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    module, later = load(MIGRATION), load(LATER_MIGRATION)
    done = await direct(world, FEATURE.encode(), name=NAME)

    async with world.factory() as db:                          # one transaction, never committed: others use the table
        conn = await db.connection()

        def step(of, name: str):
            def run(sync_conn) -> None:
                of.op = Operations(MigrationContext.configure(sync_conn))
                getattr(of, name)()
            return run

        async def allowed() -> str:
            return await db.scalar(text("select pg_get_constraintdef(oid) from pg_constraint where conname = 'ck_tci_format'"))

        before = await allowed()
        await conn.run_sync(step(later, "downgrade"))
        assert "gherkin" in await allowed()
        await conn.run_sync(step(module, "downgrade"))
        assert "gherkin" not in await allowed()
        kept = await db.scalar(text("select format from test_case_imports where project_id = :p"), {"p": world.project.id})
        assert kept == "csv"
        await conn.run_sync(step(module, "upgrade"))
        assert "gherkin" in await allowed() and "xml" not in await allowed()
        await conn.run_sync(step(later, "upgrade"))
        assert await allowed() == before and "gherkin" in before
        await db.rollback()
    assert done["summary"]["created"] == 2


# ── 6 ────────────────────────────────────────────────────────────────────────

CHANGED = FEATURE.replace("Then the order is paid", "Then the order is paid at once")


@pytest.mark.parametrize("background", [False, True])
async def test_a_scenario_that_was_imported_before_updates_its_case(world, background):
    await direct(world, FEATURE.encode(), name=NAME)
    before = await stored(world, "Pay with a card")
    later = CHANGED + "\n  Scenario: Pay later\n    When I wait\n"
    if background:
        check = await start(world, later.encode(), name=NAME, mode="upsert")
        assert await work(world) == ["checked"]
        told = [(row["row"], row["outcome"], row["changed_fields"]) for row in await rows(world, check["id"])]
        assert told == [(8, "update", ["steps"]), (14, "unchanged", []), (22, "create", [])]
        await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
        assert await work(world) == ["succeeded"]
        summary = (await read(world, check["id"]))["summary"]
    else:
        summary = (await direct(world, later.encode(), name=NAME, mode="upsert"))["summary"]
    assert (summary["created"], summary["updated"], summary["unchanged"]) == (1, 1, 1)

    after = await stored(world, "Pay with a card")
    assert (after.id, after.version, after.external_ref) == (before.id, before.version + 1, before.external_ref)
    assert [step["action"] for step in after.steps] == ["When I pay\n| card | Visa |", "Then the order is paid at once"]
    async with world.factory() as db:
        said = await db.scalar(text(
            "select change_summary from test_case_versions where test_case_id = :id order by version desc limit 1"
        ), {"id": after.id})
    assert said == f"Imported from {NAME} (line 8)"
    assert await count(world) == 3


async def test_the_update_leaves_what_the_file_cannot_say(world):
    await direct(world, FEATURE.encode(), name=NAME)
    card, outline = await stored(world, "Pay with a card"), await stored(world, "Pay with <card>")
    steps = [dict(step) for step in card.steps]
    steps[0]["expected_result"] = "The card is asked for"
    await edit(world, card.id, steps=steps, priority="critical", test_type="regression", expected_result="Paid", feature_area="Shop")
    await edit(world, outline.id, parameters=[{"name": "card", "value": "Visa | Amex", "mode": "masked", "masked": True}])

    same = await direct(world, FEATURE.encode(), name=NAME, mode="upsert", dry_run="true", expected=("unchanged",))
    assert [row["outcome"] for row in same["rows"]] == ["unchanged", "unchanged"]

    done = await direct(world, CHANGED.replace("| Amex |", "| Amex |\n      | Maestro |").encode(), name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"]] == [("updated", ["steps"]), ("updated", ["test_data"])]
    after = await stored(world, "Pay with a card")
    assert [(step["action"], step["expected_result"]) for step in after.steps] == [
        ("When I pay\n| card | Visa |", "The card is asked for"), ("Then the order is paid at once", ""),
    ]
    assert (after.priority, after.test_type, after.expected_result, after.feature_area) == ("critical", "regression", "Paid", "Shop")
    hidden = (await stored(world, "Pay with <card>")).parameters
    assert [(one["name"], one["value"], one["masked"]) for one in hidden] == [("card", "Visa | Amex", True)]
    assert "Maestro" not in str([row["changes"] for row in done["rows"] if "parameters" in row["changed_fields"]])


async def test_a_part_that_left_the_file_leaves_the_case(world):
    await direct(world, FEATURE.encode(), name=NAME)
    bare = "Feature: Checkout\n\n  Scenario: Pay with a card\n    When I pay\n"
    done = await direct(world, bare.encode(), name=NAME, mode="upsert")
    assert done["rows"][0]["changed_fields"] == ["preconditions", "steps", "tags"]
    after = await stored(world, "Pay with a card")
    assert (after.preconditions, after.tags, [step["action"] for step in after.steps]) == (None, [], ["When I pay"])
    # A scenario that is not in the file any more keeps its case.
    assert (await stored(world, "Pay with <card>")).status == "draft" and await count(world) == 2


async def test_a_renamed_scenario_is_a_new_case(world):
    await direct(world, FEATURE.encode(), name=NAME)
    renamed = FEATURE.replace("Scenario: Pay with a card", "Scenario: Pay by card")
    done = await direct(world, renamed.encode(), name=NAME, mode="upsert", dry_run="true", expected=("create", "unchanged"))
    assert [(row["outcome"], row["title"]) for row in done["rows"]] == [("create", "Pay by card"), ("unchanged", "Pay with <card>")]


async def test_a_retired_case_is_not_updated(world):
    await direct(world, FEATURE.encode(), name=NAME)
    card = await stored(world, "Pay with a card")
    async with world.factory() as db:
        await db.execute(text("update managed_test_cases set status = 'deprecated' where id = :id"), {"id": card.id})
        await db.commit()
    done = await direct(world, CHANGED.encode(), name=NAME, mode="upsert", dry_run="true", expected=("invalid", "unchanged"))
    assert done["rows"][0]["reasons"] == [v.IMPORT_ROW_RETIRED.format(status="deprecated")]


async def test_two_scenarios_of_one_name_are_updated_in_their_order(world):
    twice = "Feature: F\n  Scenario: Pay\n    When first\n  Scenario: Pay\n    When second\n"
    made = await direct(world, twice.encode(), name=NAME)
    assert [row["warnings"] for row in made["rows"]] == [[], [gherkin.SAME_NAME]]
    done = await direct(world, twice.replace("When second", "When later").encode(), name=NAME, mode="upsert")
    assert [(row["outcome"], row["changed_fields"]) for row in done["rows"]] == [("unchanged", []), ("updated", ["steps"])]
    async with world.factory() as db:
        refs = (await db.execute(text(
            "select external_ref, steps->0->>'action' from managed_test_cases where project_id = :p order by external_ref"
        ), {"p": world.project.id})).all()
    assert [tuple(row) for row in refs] == [("gherkin:F / Pay", "When first"), ("gherkin:F / Pay (2)", "When later")]


async def test_an_update_from_a_feature_file_is_undone(world):
    await direct(world, FEATURE.encode(), name=NAME)
    done = await imported(world, CHANGED.encode(), name=NAME, mode="upsert")
    assert done["summary"]["updated"] == 1
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    back = await stored(world, "Pay with a card")
    assert [step["action"] for step in back.steps][1] == "Then the order is paid"
    assert back.external_ref == "gherkin:Checkout / Pay with a card" and back.status == "draft"
    # The file updates it again.
    again = await direct(world, CHANGED.encode(), name=NAME, mode="upsert", dry_run="true", expected=("update", "unchanged"))
    assert [row["outcome"] for row in again["rows"]] == ["update", "unchanged"]


async def test_after_an_undo_the_file_is_imported_as_new(world):
    done = await imported(world, FEATURE.encode(), name=NAME)
    await call(world, "POST", f"/case-imports/{done['id']}/undo", user=world.lena, expect=202)
    assert await work(world) == ["succeeded"]
    again = await direct(world, FEATURE.encode(), name=NAME, mode="upsert")
    assert [row["outcome"] for row in again["rows"]] == ["created", "created"]
    assert await count(world) == 4


# ── 7 ────────────────────────────────────────────────────────────────────────

LOGIN = "Feature: Login\n  Scenario: Sign in\n    Given a user\n"
BROKEN = "Feature: Broken\n  Scenario: One\n    Given x\n  and then some\n"
ZIP = "features.zip"


def zipped(files: dict[str, str | bytes]) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return packed.getvalue()


FILES = {"shop/checkout.feature": FEATURE, "login.feature": LOGIN, "README.md": "# features", "node_modules/x/y.feature": LOGIN}


async def test_a_zip_of_feature_files_is_imported_in_the_request(world):
    done = await direct(world, zipped(FILES), name=ZIP)
    assert (done["format"], done["file_name"], done["summary"]["created"]) == ("gherkin", ZIP, 3)
    assert [(row["row"], row["title"], row["source_file"], row["source_line"]) for row in done["rows"]] == [
        (1, "Sign in", "login.feature", 2), (2, "Pay with a card", "shop/checkout.feature", 8),
        (3, "Pay with <card>", "shop/checkout.feature", 14),
    ]
    assert done["headers"]["ignored"] == ["Feature description", "2 other files"]
    assert (await stored(world, "Sign in")).suite_name == "Login"

    one_file = await direct(world, FEATURE.encode(), name=NAME, expected=("duplicate",))     # however it comes
    assert [row["reasons"] for row in one_file["rows"]] == [[v.IMPORT_DUPLICATE_EXISTING]] * 2
    assert [row["source_file"] for row in one_file["rows"]] == [None, None]


async def test_a_scenario_that_two_files_of_a_zip_have_is_the_same_as_the_row_before(world):
    """The rows of a zip are rows 1, 2, 3 and not lines: the second file's scenario is the same as ROW 1."""
    done = await direct(world, zipped({"a/login.feature": LOGIN, "b/login.feature": LOGIN}), name=ZIP,
                        dry_run="true", expected=("create", "duplicate"))
    assert [(row["row"], row["outcome"], row["source_file"], row["source_line"], row["reasons"]) for row in done["rows"]] == [
        (1, "create", "a/login.feature", 2, []),
        (2, "duplicate", "b/login.feature", 2, [v.IMPORT_DUPLICATE_ROW.format(row=1)]),
    ]
    assert done["rows"][1]["duplicate_of"]["row"] == 1
    # In ONE file the same two are told apart by their lines.
    twice = LOGIN + "\n  Scenario: Sign in\n    Given a user\n"
    one = await direct(world, twice.encode(), name=NAME, dry_run="true", expected=("create", "duplicate"))
    assert [row["reasons"] for row in one["rows"]] == [[], [v.IMPORT_DUPLICATE_LINE.format(row=2)]]


async def test_a_file_that_is_not_read_says_only_that(world):
    """A project can ask for a field on every new case. A file is no case: its row does not say that the field is missing."""
    await call(world, "POST", "/case-fields", user=world.lena, expect=201,
               json={"project_id": str(world.project.id), "name": "Ticket", "type": "text", "required": True})
    done = await direct(world, zipped({"broken.feature": BROKEN, "login.feature": LOGIN}), name=ZIP, dry_run="true",
                        expected=("invalid",))
    reason = gherkin.NOT_READABLE.format(problems="Line 4: 'and then some' is not expected here.")
    assert [(row["source_file"], row["reasons"]) for row in done["rows"]] == [
        ("broken.feature", [reason]), ("login.feature", [field_vocab.required_sentence(["Ticket"])]),
    ]


async def test_a_zip_is_imported_in_the_background_and_its_report_names_the_files(world):
    files = {**FILES, "broken.feature": BROKEN, "twice/login.feature": LOGIN.replace("Given a user", "Given another user")}
    check = await start(world, zipped(files), name=ZIP)
    [kept] = world.store.objects.values()
    assert kept[:2] == b"PK" and list(world.store.types.values()) == ["application/zip"]     # stored as what it is
    assert await work(world) == ["checked"]
    reason = gherkin.NOT_READABLE.format(problems="Line 4: 'and then some' is not expected here.")
    told = [(row["row"], row["outcome"], row["source_file"], row["source_line"], row["reasons"], row["warnings"])
            for row in await rows(world, check["id"])]
    assert told == [
        (1, "invalid", "broken.feature", None, [reason], []),
        (2, "create", "login.feature", 2, [], []),
        (3, "create", "shop/checkout.feature", 8, [], []),
        (4, "create", "shop/checkout.feature", 14, [], []),
        (5, "create", "twice/login.feature", 2, [], [gherkin.SAME_NAME]),
    ]
    await call(world, "POST", f"/case-imports/{check['id']}/apply", expect=202)
    assert await work(world) == ["succeeded"]
    assert (await read(world, check["id"]))["summary"]["created"] == await count(world) == 4

    report = await call(world, "GET", f"/case-imports/{check['id']}/report")
    lines = list(csv.DictReader(io.StringIO(report.text.lstrip("\ufeff"))))
    assert [(line["Row"], line["Outcome"], line["File"], line["Line"]) for line in lines] == [
        ("1", "invalid", "broken.feature", ""), ("2", "created", "login.feature", "2"),
        ("3", "created", "shop/checkout.feature", "8"), ("4", "created", "shop/checkout.feature", "14"),
        ("5", "created", "twice/login.feature", "2"),
    ]


async def test_a_zip_imported_again_updates_the_scenarios_that_changed(world):
    await direct(world, zipped(FILES), name=ZIP)
    later = {**FILES, "shop/checkout.feature": CHANGED, "new/later.feature": "Feature: Later\n  Scenario: Wait\n    When I wait\n"}
    seen = await direct(world, zipped(later), name=ZIP, expected=("create", "duplicate"), dry_run="true")
    assert [(row["outcome"], row["reasons"]) for row in seen["rows"]] == [
        ("duplicate", [v.IMPORT_DUPLICATE_EXISTING]), ("create", []), ("duplicate", [v.IMPORT_DUPLICATE_SCENARIO]),
        ("duplicate", [v.IMPORT_DUPLICATE_EXISTING]),
    ]
    done = await direct(world, zipped(later), name=ZIP, mode="upsert")
    assert [(row["source_file"], row["outcome"]) for row in done["rows"]] == [
        ("login.feature", "unchanged"), ("new/later.feature", "created"),
        ("shop/checkout.feature", "updated"), ("shop/checkout.feature", "unchanged"),
    ]
    card = await stored(world, "Pay with a card")
    async with world.factory() as db:
        said = await db.scalar(text(
            "select change_summary from test_case_versions where test_case_id = :id order by version desc limit 1"
        ), {"id": card.id})
    assert said == f"Imported from {ZIP} (shop/checkout.feature, line 8)"


async def test_a_zip_that_cannot_be_imported_is_refused(world):
    params = {"project_id": str(world.project.id), "dry_run": "true"}

    async def refused(content: bytes, expect: int, name: str = ZIP):
        return (await call(world, "POST", "/cases/import", params=params, files={"file": (name, content)}, expect=expect))["detail"]

    assert await refused(b"Feature: F\n", 400) == v.IMPORT_NOT_A_FILE
    assert await refused(zipped({"README.md": "x"}), 422) == v.IMPORT_ARCHIVE_NO_FEATURE
    assert await refused(zipped({"a.feature": "Feature: A\n"}), 422) == v.IMPORT_ARCHIVE_NO_SCENARIO
    half = "#" + "x" * (v.IMPORT_MAX_FEATURE_BYTES // 2) + "\n" + LOGIN
    assert await refused(zipped({"a.feature": half, "b.feature": half}), 422) == {
        "code": "import_too_large", "message": v.IMPORT_ARCHIVE_TOO_LARGE,
    }
    await start(world, b"Feature: F\n", name=ZIP, expect=400)                  # the background import asks the same
    assert world.store.objects == {}

    check = await start(world, zipped({"README.md": "x"}), name=ZIP)
    assert await work(world) == ["failed"]
    assert v.IMPORT_ARCHIVE_NO_FEATURE in (await read(world, check["id"]))["error"]

