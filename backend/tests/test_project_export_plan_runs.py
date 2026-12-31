"""Project archives — the export side of Include test plan runs.

The fake session of ``test_project_export_service`` serves rows per table; the archive is the real
``build_archive`` output, signed and read back. The round trip against PostgreSQL is in
``tests/integration/test_project_import_postgres.py``.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.models.schemas import ProjectDataOptions
from app.services import project_export_service as svc
from app.services import project_export_vocab as vocab
from app.services.project_export_entities import (
    CATALOG_TABLES,
    LEFT_OUT_WITH_PLAN_RUNS,
    PLAN_RUN_TABLES,
    PLAN_RUNS_UNTICKED_REASONS,
    exported_columns,
    plan,
    spec_for,
)
from app.services.project_export_scrub import TEXT_PASS_EXEMPT
from tests import test_project_export_service as base
from tests.test_project_export_service import FakeStorage, RecordingSession, _CountingSession, _run, _seed, _zip

signing = base.signing                    # the fixture of that module, under its own name

TOKEN = "ghp" + "_" + "SENTINELghpTokenXyzzyQwertyPlughWxyz"
COMMIT = "9f2c4e7a1b3d5f6078a9b0c1d2e3f4a5b6c7d8e9"
WHEN = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
RESULT_COLUMNS = {"execution_status", "executed_by_id", "executed_at", "execution_notes", "actual_duration_minutes",
                  "executed_case_version"}


def _lines(archive: Any, name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in archive.read(name).decode().splitlines()]


def _with_runs() -> tuple[Any, dict[str, list[dict[str, Any]]], list[tuple], dict[str, uuid.UUID]]:
    """The export seed + one plan with one item, an environment, and a run with an item, a result and two steps."""
    project, rows, users = _seed()
    alice, bob = users[0][0], users[1][0]
    case_id = rows["managed_test_cases"][0]["id"]
    ids = {name: uuid.uuid4() for name in ("plan", "plan_item", "env", "run", "item", "result", "set", "audit", "case_run")}
    rows["test_plans"] = [{"id": ids["plan"], "project_id": project.id, "name": "Regression", "status": "active",
                           "version": 1, "created_by_id": alice}]
    rows["test_plan_items"] = [{
        "id": ids["plan_item"], "plan_id": ids["plan"], "test_case_id": case_id, "order_index": 0,
        "execution_status": "failed", "executed_by_id": bob, "executed_at": WHEN,
        "execution_notes": "Declined with " + TOKEN, "actual_duration_minutes": 12, "executed_case_version": 2,
        "test_case_result_id": ids["case_run"],
    }]
    rows["test_environments"] = [{"id": ids["env"], "project_id": project.id, "name": "Staging", "type": "staging",
                                  "created_by_id": alice, "created_at": WHEN, "updated_at": WHEN}]
    rows["test_plan_runs"] = [{
        "id": ids["run"], "project_id": project.id, "plan_id": ids["plan"], "number": 1, "name": "Run on Staging",
        "state": "open", "source": "person", "plan_version": 1, "release_id": None, "release_name": None,
        "build": COMMIT, "environment_id": ids["env"], "environment_name": "Staging", "matrix_id": ids["set"],
        "created_by_id": alice, "created_at": WHEN, "closed_by_id": None, "closed_at": None,
    }]
    rows["test_plan_run_items"] = [{
        "id": ids["item"], "run_id": ids["run"], "plan_item_id": ids["plan_item"], "test_case_id": case_id,
        "case_version": 2, "case_title": "Login works", "suite_name": "Suite 0", "order_index": 0, "status": "failed",
        "executed_by_id": bob, "executed_at": WHEN, "result_count": 1, "assigned_to_id": bob,
        "assigned_by_id": alice, "assigned_at": WHEN,
    }]
    rows["test_plan_run_results"] = [{
        "id": ids["result"], "run_item_id": ids["item"], "number": 1, "status": "failed",
        "notes": "Declined with " + TOKEN, "duration_minutes": 12, "case_version": 2, "recorded_by_id": bob,
        "recorded_at": WHEN, "source": "person", "audit_log_id": ids["audit"],
    }]
    rows["test_plan_run_step_results"] = [
        {"id": uuid.uuid4(), "result_id": ids["result"], "step_number": 1, "status": "passed", "note": None},
        {"id": uuid.uuid4(), "result_id": ids["result"], "step_number": 2, "status": "failed", "note": "saw " + TOKEN},
    ]
    return project, rows, users, ids


# ── without the option: nothing of a run travels ────────────────────────────

@pytest.mark.parametrize("options", [None, ProjectDataOptions(), {"include_plan_runs": False}])
def test_without_the_option_no_run_travels_and_the_plan_items_carry_no_result(signing: Any, options: Any) -> None:
    project, rows, users, ids = _with_runs()
    db, storage = _CountingSession(rows, users, counts={"test_plan_run_evidence": 4}), FakeStorage()

    _run(db, project, storage, sign_db=RecordingSession({}), options=options)

    archive = _zip(storage)
    manifest = json.loads(archive.read("manifest.json"))
    assert set(manifest["entities"]) == set(CATALOG_TABLES)
    assert not any(name.startswith(f"entities/{table}/") for name in archive.namelist() for table in PLAN_RUN_TABLES)
    assert set(PLAN_RUN_TABLES) <= set(manifest["excluded"]["audit_or_activity"])
    assert manifest["left_out"] == {}                      # the evidence is not counted: the results are not there
    (item,) = _lines(archive, "entities/test_plan_items/part-0001.jsonl")
    assert not (RESULT_COLUMNS | {"test_case_result_id"}) & set(item)
    # the environments are setup: they travel with every archive
    (environment,) = _lines(archive, "entities/test_environments/part-0001.jsonl")
    assert (environment["name"], environment["type"], environment["created_by_id"]) == ("Staging", "staging", str(users[0][0]))
    whole = "".join(archive.read(name).decode("utf-8", "replace") for name in archive.namelist())
    assert str(ids["run"]) not in whole and COMMIT not in whole
    assert "the runs of test plans" in " ".join(archive.read("README.txt").decode().split())


# ── with it ─────────────────────────────────────────────────────────────────

def test_the_option_writes_every_run_item_result_and_step_after_the_catalog(signing: Any) -> None:
    project, rows, users, ids = _with_runs()
    alice, bob = users[0][0], users[1][0]
    counts = {"test_signatures": 2, "test_plan_run_evidence": 3, "test_plan_run_result_defects": 1}
    db, storage = _CountingSession(rows, users, counts=counts), FakeStorage()

    _run(db, project, storage, sign_db=RecordingSession({}), options=ProjectDataOptions(include_plan_runs=True))

    archive = _zip(storage)
    names = archive.namelist()
    parts = [f"entities/{table}/part-0001.jsonl" for table in ("test_plan_items", "test_environments", *PLAN_RUN_TABLES)]
    order = [names.index(name) for name in (*parts, "directory/users.jsonl")]
    assert order == sorted(order)                           # parents first, the runs after the catalog
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["schema_version"] == vocab.SCHEMA_VERSION == 5 and "history" not in manifest
    assert set(manifest["entities"]) == set(CATALOG_TABLES) | set(PLAN_RUN_TABLES)
    assert {table: manifest["entities"][table]["rows"] for table in PLAN_RUN_TABLES} == {
        "test_plan_runs": 1, "test_plan_run_items": 1, "test_plan_run_results": 1, "test_plan_run_step_results": 2,
    }
    listed = {table for tables in manifest["excluded"].values() for table in tables}
    assert not set(PLAN_RUN_TABLES) & listed and {"test_plan_run_evidence", "test_plan_run_result_defects"} <= listed
    assert manifest["left_out"] == counts

    (run,) = _lines(archive, "entities/test_plan_runs/part-0001.jsonl")
    assert run["build"] == COMMIT and run["matrix_id"] == str(ids["set"]) and run["environment_id"] == str(ids["env"])
    assert (run["name"], run["state"], run["created_by_id"]) == ("Run on Staging", "open", str(alice))
    (item,) = _lines(archive, "entities/test_plan_run_items/part-0001.jsonl")
    assert item["assigned_to_id"] == str(bob) and item["executed_by_id"] == str(bob)
    assert not {"assigned_by_id", "assigned_at"} & set(item)            # who assigned it stays with the assignment
    (result,) = _lines(archive, "entities/test_plan_run_results/part-0001.jsonl")
    assert "audit_log_id" not in result and str(ids["audit"]) not in archive.read(parts[4]).decode()
    assert result["notes"].startswith("Declined with ") and "SENTINEL" not in result["notes"]
    steps = _lines(archive, "entities/test_plan_run_step_results/part-0001.jsonl")
    assert [(step["step_number"], step["status"]) for step in steps] == [(1, "passed"), (2, "failed")]
    assert "SENTINEL" not in json.dumps(steps) and "[REDACTED]" in steps[1]["note"]
    # the plan item shows the newest run: its result travels too, all but the pointer into the run history
    (plan_item,) = _lines(archive, "entities/test_plan_items/part-0001.jsonl")
    assert RESULT_COLUMNS <= set(plan_item) and "test_case_result_id" not in plan_item
    assert plan_item["execution_status"] == "failed" and "SENTINEL" not in plan_item["execution_notes"]
    assert str(ids["case_run"]) not in archive.read(parts[0]).decode()
    # the people the runs name are in the directory
    assert {line["username"] for line in _lines(archive, "directory/users.jsonl")} == {"alice", "bob"}
    readme = " ".join(archive.read("README.txt").decode().split())
    assert "Test plan runs (chosen at export with Include test plan runs)" in readme
    assert "the runs of test plans and the files" not in readme and "A run that is open arrives open." in readme


def test_the_counts_of_what_stays_are_per_project_and_only_asked_with_the_runs() -> None:
    project_id = uuid.uuid4()

    async def counted(plan_runs: bool) -> list[str]:
        db = _CountingSession({}, counts={})
        await svc.left_out_counts(db, project_id, plan_runs=plan_runs)
        return [str(stmt.compile(dialect=postgresql.dialect())) for stmt in db.statements]

    import asyncio

    plain, with_runs = asyncio.run(counted(False)), asyncio.run(counted(True))
    assert len(plain) == 1 and "FROM test_signatures" in plain[0]
    assert len(with_runs) == 3
    evidence, links = with_runs[1], with_runs[2]
    assert "FROM test_plan_run_evidence" in evidence and "WHERE test_plan_run_evidence.project_id = " in evidence
    # a defect link has no project of its own: it is counted through its result, item and run
    assert "FROM test_plan_run_result_defects" in links and "test_plan_run_result_defects.result_id IN" in links
    for step in ("test_plan_run_results.run_item_id IN", "test_plan_run_items.run_id IN", "test_plan_runs.project_id = "):
        assert step in links, step
    assert set(svc._LEFT_OUT_PARENTS) == {t for t in LEFT_OUT_WITH_PLAN_RUNS if "project_id" not in svc._table(t).c}
    assert all(reason in vocab.SKIP_REASONS for reason in LEFT_OUT_WITH_PLAN_RUNS.values())


def test_the_lists_of_what_an_archive_leaves_out() -> None:
    plain = svc.excluded_by_reason()
    assert set(PLAN_RUNS_UNTICKED_REASONS) <= set(plain["audit_or_activity"])
    chosen = svc.excluded_by_reason(include_plan_runs=True)
    assert not set(PLAN_RUN_TABLES) & {table for tables in chosen.values() for table in tables}
    assert "test_case_reviews" in chosen["per_user_state"]            # one option does not bring the other
    both = svc.excluded_by_reason(include_plan_runs=True, include_reviews=True)
    assert "per_user_state" not in both or "test_case_reviews" not in both["per_user_state"]
    extra = svc.manifest_extra(project_name="P", project_slug="p", stats={}, include_plan_runs=True)
    assert extra["excluded"] == chosen


def test_the_readme_of_each_choice() -> None:
    plain = svc.readme_text(history=False)
    chosen = svc.readme_text(history=False, plan_runs=True)
    assert chosen.endswith(svc.PLAN_RUNS_README_TEXT) and svc._RUNS_STAY in plain and svc._RUNS_STAY not in chosen
    assert svc._RUNS_TRAVEL in chosen and svc._RUNS_TRAVEL in svc.readme_text(history=True, plan_runs=True)
    everything = svc.readme_text(history=True, members=True, reviews=True, plan_runs=True)
    assert everything.endswith(svc.MEMBERS_README_TEXT + svc.REVIEWS_README_TEXT + svc.PLAN_RUNS_README_TEXT)
    assert all(len(line) <= 110 for line in svc.PLAN_RUNS_README_TEXT.splitlines())


# ── what the scrub leaves alone ─────────────────────────────────────────────

def test_names_statuses_and_build_labels_travel_as_typed_and_free_text_is_scrubbed() -> None:
    from app.services.project_export_scrub import scrub_row, scrub_text

    assert scrub_text(COMMIT) == "[REDACTED]"               # why a build label is exempt: a commit reads as a token
    run = scrub_row(spec_for("test_plan_runs"), {"build": COMMIT, "name": "Nightly " + COMMIT, "release_name": "2026.11"})
    assert run == {"build": COMMIT, "name": "Nightly " + COMMIT, "release_name": "2026.11"}
    for table in ("test_environments", *PLAN_RUN_TABLES):
        columns = set(exported_columns(spec_for(table), schema_version=5))
        assert TEXT_PASS_EXEMPT[table] <= columns, table
    # the free text a person types into a result is never exempt
    assert "notes" not in TEXT_PASS_EXEMPT["test_plan_run_results"]
    assert "note" not in TEXT_PASS_EXEMPT["test_plan_run_step_results"]
    result = scrub_row(spec_for("test_plan_run_results"), {"notes": "token " + TOKEN, "status": "failed"})
    assert "SENTINEL" not in result["notes"] and result["status"] == "failed"


def test_the_plan_of_each_choice() -> None:
    assert [spec.table for spec in plan(include_plan_runs=True)][-4:] == list(PLAN_RUN_TABLES)
    assert not set(PLAN_RUN_TABLES) & {spec.table for spec in plan()}
    assert "test_environments" in {spec.table for spec in plan()}
