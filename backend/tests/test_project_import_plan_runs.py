"""Project archives — the import side of Include test plan runs.

``run_import`` on the recording session of ``test_project_import_service``; what reaches the database is read
from the rows handed to ``_insert_batch``. The foreign keys and CHECKs of the run tables are PostgreSQL's:
``tests/integration/test_project_import_postgres.py`` has the round trip.
"""
from __future__ import annotations

import datetime as dt
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.schemas import ProjectDataSkip
from app.services import project_export_vocab as vocab
from app.services import project_import_service as svc
from app.services.project_export_entities import DERIVED_ID_TABLES, PLAN_RUN_TABLES, spec_for
from tests import test_project_import_service as base
from tests.test_project_import_service import (
    FakeStorage,
    _actor,
    _answers,
    _assert_nothing_written,
    _ctx,
    _ImportSession,
    _preflight,
    _refused,
    _suite,
    build_archive,
)

import_world = base.import_world          # the fixture of that module, under its own name

V5 = {"schema_version": 5}
WHEN = "2026-12-01T09:30:00+00:00"


def _id() -> str:
    return str(uuid.uuid4())


def _world() -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """A plan with one live case, an environment, two runs started together and a third alone; the first run has
    the live case (failed, then passed, with steps) and a case that was deleted since."""
    ids = {name: _id() for name in (
        "case", "gone", "plan", "plan_item", "env", "run_1", "run_2", "run_3", "set", "item_1", "item_gone",
        "item_2", "item_3", "failed", "passed", "skipped", "alice", "bob",
    )}
    suite = _suite()
    item = {"case_version": 2, "suite_name": "Checkout", "order_index": 0, "status": "not_run", "result_count": 0}
    run = {"plan_id": ids["plan"], "state": "closed", "source": "person", "plan_version": 1, "created_at": WHEN,
           "closed_at": WHEN, "environment_id": ids["env"], "environment_name": "Staging", "matrix_id": ids["set"],
           "created_by_id": ids["alice"], "closed_by_id": ids["bob"], "build": "9f2c4e7a1b3d5f6078a9b0c1d2e3f4a5b6c7d8e9"}
    result = {"case_version": 2, "recorded_at": WHEN, "source": "person", "recorded_by_id": ids["bob"]}
    rows = {
        "test_suites": [suite],
        "managed_test_cases": [{"id": ids["case"], "title": "Pays", "test_suite_id": suite["id"]}],
        "test_plans": [{"id": ids["plan"], "name": "Release plan", "total_cases": 9}],
        "test_plan_items": [{"id": ids["plan_item"], "plan_id": ids["plan"], "test_case_id": ids["case"],
                             "execution_status": "passed", "executed_at": WHEN, "executed_by_id": ids["bob"],
                             "execution_notes": "ok", "executed_case_version": 2}],
        "test_environments": [{"id": ids["env"], "name": "Staging", "type": "staging", "created_by_id": ids["alice"]}],
        "test_plan_runs": [
            {**run, "id": ids["run_1"], "number": 1, "name": "Run 1"},
            {**run, "id": ids["run_2"], "number": 2, "name": "Run 2"},
            {**run, "id": ids["run_3"], "number": 3, "name": "Run 3", "state": "open", "closed_at": None,
             "closed_by_id": None, "matrix_id": None, "environment_id": None, "environment_name": None},
        ],
        "test_plan_run_items": [
            {**item, "id": ids["item_1"], "run_id": ids["run_1"], "plan_item_id": ids["plan_item"],
             "test_case_id": ids["case"], "case_title": "Pays", "status": "passed", "result_count": 2,
             "executed_at": WHEN, "executed_by_id": ids["bob"]},
            {**item, "id": ids["item_gone"], "run_id": ids["run_1"], "plan_item_id": None, "test_case_id": ids["gone"],
             "case_title": "Refunds", "order_index": 1, "status": "skipped", "result_count": 1},
            {**item, "id": ids["item_2"], "run_id": ids["run_2"], "plan_item_id": ids["plan_item"],
             "test_case_id": ids["case"], "case_title": "Pays"},
            {**item, "id": ids["item_3"], "run_id": ids["run_3"], "plan_item_id": _id(),
             "test_case_id": ids["case"], "case_title": "Pays", "assigned_to_id": ids["bob"]},
        ],
        "test_plan_run_results": [
            {**result, "id": ids["failed"], "run_item_id": ids["item_1"], "number": 1, "status": "failed", "notes": "402"},
            {**result, "id": ids["passed"], "run_item_id": ids["item_1"], "number": 2, "status": "passed"},
            {**result, "id": ids["skipped"], "run_item_id": ids["item_gone"], "number": 1, "status": "skipped",
             "source": "import", "recorded_by_id": None},
        ],
        "test_plan_run_step_results": [
            {"id": _id(), "result_id": ids["failed"], "step_number": 1, "status": "passed"},
            {"id": _id(), "result_id": ids["failed"], "step_number": 2, "status": "failed", "note": "declined"},
        ],
    }
    return rows, ids


async def _imported(blob: bytes) -> tuple[Any, Any]:
    """``run_import`` on the recording session; the job row takes the archive's format, as an import job's does."""
    session = _ImportSession(_answers())
    session.job_row = SimpleNamespace(options={})
    job = SimpleNamespace(id=uuid.uuid4(), project_name=None, storage_key="project-imports/x.zip")

    async def on_table(done: int, total: int) -> None:
        return None

    report = await svc.run_import(
        session, job=job, storage=FakeStorage(blob), actor=_actor(),
        now=dt.datetime.now(dt.timezone.utc), on_table=on_table,
    )
    assert session.job_row.options == {"schema_version": 5}
    return report, session


@pytest.fixture
def inserted(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict[str, Any]]]:
    """Every row handed to ``_insert_batch``, per table, in order (the real batch still runs)."""
    seen: dict[str, list[dict[str, Any]]] = {}
    real = svc._insert_batch

    async def recording(db: Any, table: Any, rows: list[dict[str, Any]]) -> None:
        seen.setdefault(table.name, []).extend(dict(row) for row in rows)
        await real(db, table, rows)

    monkeypatch.setattr(svc, "_insert_batch", recording)
    return seen


# ── which archive carries them ──────────────────────────────────────────────

@pytest.mark.parametrize(("schema_version", "entities", "expected"), [
    (5, ["projects", "test_plan_runs"], True), (5, ["test_plan_run_step_results"], True),
    (5, ["test_plan_run_items"], True),
    (5, ["projects", "test_plans", "test_environments"], False), (5, [], False),
    (4, ["test_plan_runs"], False), (4, list(PLAN_RUN_TABLES), False),       # 0.2.0 wrote 4, and never a run
    (3, ["test_plan_runs"], False), (1, list(PLAN_RUN_TABLES), False),
])
def test_an_archive_has_plan_runs_when_its_format_knows_them_and_it_lists_one(schema_version, entities, expected):
    assert svc.archive_has_plan_runs(schema_version, entities) is expected
    assert vocab.PLAN_RUNS_SCHEMA_VERSION == 5 == vocab.SCHEMA_VERSION


def test_the_preflight_reads_the_choice_from_the_manifest():
    rows, _ids = _world()
    pre = _preflight(build_archive(rows, manifest_patch=V5))
    assert pre.has_plan_runs and not pre.has_history and not pre.has_reviews
    assert {table: pre.rows[table] for table in PLAN_RUN_TABLES} == {
        "test_plan_runs": 3, "test_plan_run_items": 4, "test_plan_run_results": 3, "test_plan_run_step_results": 2}
    plain = {table: found for table, found in rows.items() if table not in PLAN_RUN_TABLES}
    plain["test_plan_items"] = [{k: v for k, v in plain["test_plan_items"][0].items() if not k.startswith("exec")}]
    assert not _preflight(build_archive(plain, manifest_patch=V5)).has_plan_runs


def _world_with(table: str, **extra: Any) -> dict[str, list[dict[str, Any]]]:
    """The world with ``extra`` on the first row of ``table``."""
    rows, _ids = _world()
    rows[table] = [{**rows[table][0], **extra}, *rows[table][1:]]
    return rows


def _run_row(**extra: Any) -> dict[str, Any]:
    return {"id": _id(), "plan_id": _id(), "number": 1, "name": "Run 1", "state": "open", "source": "person",
            "plan_version": 1, "created_at": WHEN, **extra}


_REFUSALS = [
    ("runs-in-the-format-of-0.2.0", lambda: build_archive({"test_plan_runs": [_run_row()]}, manifest_patch={"schema_version": 4}),
     "unknown_entity", "contains test_plan_runs"),
    ("runs-in-format-1", lambda: build_archive({"test_plan_run_items": [{"id": _id(), "run_id": _id()}]}),
     "unknown_entity", "contains test_plan_run_items"),
    ("a-plan-result-without-the-runs", lambda: build_archive(
        {"test_plan_items": [{"id": _id(), "plan_id": _id(), "test_case_id": _id(), "execution_status": "passed"}]},
        manifest_patch=V5), "unknown_column", "test_plan_items.execution_status"),
    ("a-pointer-into-the-run-history", lambda: build_archive(
        {"test_plan_runs": [_run_row()],
         "test_plan_items": [{"id": _id(), "plan_id": _id(), "test_case_id": _id(), "test_case_result_id": _id()}]},
        manifest_patch=V5), "unknown_column", "test_plan_items.test_case_result_id"),
    ("who-assigned-a-case", lambda: build_archive(_world_with("test_plan_run_items", assigned_by_id=_id()),
                                                  manifest_patch=V5),
     "unknown_column", "test_plan_run_items.assigned_by_id"),
    ("an-audit-row-of-the-source", lambda: build_archive(_world_with("test_plan_run_results", audit_log_id=_id()),
                                                         manifest_patch=V5),
     "unknown_column", "test_plan_run_results.audit_log_id"),
    # the files of a result travel only in an archive made with the attached files, which says so in its manifest
    ("the-files-of-a-result", lambda: build_archive(
        {"test_plan_runs": [_run_row()], "test_plan_run_evidence": [{"id": _id(), "result_id": _id()}]},
        manifest_patch=V5), "tampered", "the attached files block is missing"),
    ("the-files-of-a-result-without-the-runs", lambda: build_archive(
        {"test_plan_run_evidence": [{"id": _id(), "result_id": _id()}]},
        manifest_patch={**V5, "attached_files": {"count": 0, "bytes": 0, "skipped": []}}),
     "unknown_entity", "contains test_plan_run_evidence"),
    ("the-defects-of-a-result", lambda: build_archive(
        {"test_plan_runs": [_run_row()], "test_plan_run_result_defects": [{"result_id": _id(), "defect_id": _id()}]},
        manifest_patch=V5), "unknown_entity", "contains test_plan_run_result_defects"),
    ("a-status-that-is-no-status", lambda: build_archive(
        {"test_plan_runs": [_run_row(number="one")]}, manifest_patch=V5), "invalid_row", "test_plan_runs row 1"),
]


@pytest.mark.parametrize(("builder", "code", "fragment"), [r[1:] for r in _REFUSALS], ids=[r[0] for r in _REFUSALS])
async def test_what_a_run_archive_may_not_carry_is_refused_before_any_write(builder, code, fragment):
    failure, session, calls = await _refused(builder())
    assert failure.code == code and fragment in failure.message, failure.message
    _assert_nothing_written(session, calls)


# ── the copy ────────────────────────────────────────────────────────────────

async def test_the_runs_arrive_under_ids_of_the_copy_with_every_reference_followed(import_world, inserted):
    rows, ids = _world()
    left_out = {"test_signatures": 1, "test_plan_run_evidence": 2, "test_plan_run_result_defects": 1}
    report, session = await _imported(build_archive(rows, manifest_patch={**V5, "left_out": left_out}))

    assert {table: report.inserted[table] for table in PLAN_RUN_TABLES} == {
        "test_plan_runs": 3, "test_plan_run_items": 4, "test_plan_run_results": 3, "test_plan_run_step_results": 2}
    order = list(dict.fromkeys(s.split()[2] for s in session.statements if s.startswith("INSERT INTO test_")))
    wanted = ["test_plans", "test_plan_items", "test_environments", *PLAN_RUN_TABLES]
    assert [table for table in order if table in wanted] == wanted            # parents first

    source_ids = set(ids.values())
    for table in ("test_environments", *PLAN_RUN_TABLES):
        assert not {str(row["id"]) for row in inserted[table]} & source_ids, table
    plan_id = inserted["test_plans"][0]["id"]
    plan_item_id = inserted["test_plan_items"][0]["id"]
    case_id = inserted["managed_test_cases"][0]["id"]
    env_id = inserted["test_environments"][0]["id"]
    runs = {row["number"]: row for row in inserted["test_plan_runs"]}
    assert {row["plan_id"] for row in runs.values()} == {plan_id}
    assert [runs[n]["environment_id"] for n in (1, 2, 3)] == [env_id, env_id, None]
    assert {row["project_id"] for row in runs.values()} == {inserted["test_plans"][0]["project_id"]}
    # runs started together are still one set, under an id of the copy's own
    assert runs[1]["matrix_id"] == runs[2]["matrix_id"] and isinstance(runs[1]["matrix_id"], uuid.UUID)
    assert str(runs[1]["matrix_id"]) != ids["set"] and runs[3]["matrix_id"] is None
    assert runs[1]["build"] == "9f2c4e7a1b3d5f6078a9b0c1d2e3f4a5b6c7d8e9" and runs[3]["state"] == "open"

    items = {(row["run_id"], row["order_index"]): row for row in inserted["test_plan_run_items"]}
    first, gone = items[(runs[1]["id"], 0)], items[(runs[1]["id"], 1)]
    second, third = items[(runs[2]["id"], 0)], items[(runs[3]["id"], 0)]
    assert first["test_case_id"] == second["test_case_id"] == third["test_case_id"] == case_id
    assert first["plan_item_id"] == second["plan_item_id"] == plan_item_id and gone["plan_item_id"] is None
    assert third["plan_item_id"] is None                       # a plan item the archive does not hold
    # a case deleted since keeps a place: an id of the copy's own, never the source's and no case of the copy
    assert isinstance(gone["test_case_id"], uuid.UUID) and str(gone["test_case_id"]) != ids["gone"]
    assert gone["test_case_id"] != case_id
    # nobody is assigned, and who assigned is not even read
    assert third["assigned_to_id"] is None and "assigned_by_id" not in third and "assigned_at" not in third

    results = {(row["run_item_id"], row["number"]): row for row in inserted["test_plan_run_results"]}
    assert set(results) == {(first["id"], 1), (first["id"], 2), (gone["id"], 1)}
    assert [results[key]["status"] for key in sorted(results, key=lambda k: (k[0] != first["id"], k[1]))] == [
        "failed", "passed", "skipped"]
    assert all("audit_log_id" not in row for row in results.values())
    steps = inserted["test_plan_run_step_results"]
    assert {row["result_id"] for row in steps} == {results[(first["id"], 1)]["id"]}
    assert [(row["step_number"], row["status"]) for row in steps] == [(1, "passed"), (2, "failed")]

    # the plan item shows the newest run's result, and the plan's counters are recomputed from the items
    plan_item = inserted["test_plan_items"][0]
    assert plan_item["execution_status"] == "passed" and "test_case_result_id" not in plan_item
    updates = [i for i, s in enumerate(session.statements) if s.startswith("UPDATE test_plans")]
    item_insert = next(i for i, s in enumerate(session.statements) if s.startswith("INSERT INTO test_plan_items"))
    assert len(updates) == 1 and updates[0] > item_insert

    cleared = {(c.entity, c.column, c.reason): c.count for c in report.cleared}
    assert cleared[("test_plan_run_items", "assigned_to_id", "assignment")] == 1
    assert cleared[("test_plan_run_items", "plan_item_id", "row_unresolved")] == 1
    # nobody of the archive has an account here: the names are emptied and counted, the rows stay
    assert cleared[("test_plan_run_results", "recorded_by_id", "user_not_found")] == 2
    assert cleared[("test_plan_runs", "closed_by_id", "user_not_found")] == 2
    assert report.skipped == [
        ProjectDataSkip(entity="test_plan_run_evidence", column=None, reason="evidence_file", count=2),
        ProjectDataSkip(entity="test_plan_run_result_defects", column=None, reason="defect_link", count=1),
        ProjectDataSkip(entity="test_signatures", column=None, reason="signature", count=1),
    ]
    assert not any("test_plan_run_evidence" in sql or "test_plan_run_result_defects" in sql for sql in session.statements)


async def test_an_archive_without_the_runs_keeps_the_plan_as_never_run(import_world, inserted):
    rows, _ids = _world()
    plain = {table: found for table, found in rows.items() if table not in PLAN_RUN_TABLES}
    plain["test_plan_items"] = [{k: v for k, v in plain["test_plan_items"][0].items() if not k.startswith("exec")}]
    report, session = await _imported(build_archive(plain, manifest_patch=V5))

    assert not set(PLAN_RUN_TABLES) & set(inserted) and report.inserted["test_environments"] == 1
    assert all(report.inserted.get(table, 0) == 0 for table in PLAN_RUN_TABLES)
    assert "execution_status" not in inserted["test_plan_items"][0]          # the column default: not_run
    assert not any(s.startswith("UPDATE test_plans") for s in session.statements)


# ── ids that are computed, not remembered ───────────────────────────────────

def test_the_largest_tables_get_ids_computed_from_the_source_and_nothing_is_kept():
    assert DERIVED_ID_TABLES == frozenset({
        "test_plan_run_items", "test_plan_run_results", "test_plan_run_step_results",
        "test_case_files", "test_plan_run_evidence",        # tests/test_project_import_files.py
    })
    ctx, other = _ctx(), _ctx()
    run_src, run_new, item_src, result_src = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ctx.remap["test_plan_runs"] = {run_src: run_new}
    item = svc.transform_row(ctx, spec_for("test_plan_run_items"), {
        "id": item_src, "run_id": run_src, "test_case_id": uuid.uuid4(), "case_title": "Pays", "status": "not_run"})
    result = svc.transform_row(ctx, spec_for("test_plan_run_results"), {
        "id": result_src, "run_item_id": item_src, "number": 1, "status": "passed"})
    step = svc.transform_row(ctx, spec_for("test_plan_run_step_results"), {
        "id": uuid.uuid4(), "result_id": result_src, "step_number": 1, "status": "passed"})
    assert item["run_id"] == run_new and result["run_item_id"] == item["id"] and step["result_id"] == result["id"]
    assert item["id"] == ctx.derived_id(item_src) == ctx.ref("test_plan_run_items", str(item_src)) != item_src
    assert ctx.derived_id(item_src) != other.derived_id(item_src)             # another import, another id
    assert ctx.derived_id(item_src) != ctx.derived_id(result_src)
    assert ctx.derived_id(None) is None and ctx.derived_id("not-a-uuid") is None
    assert not set(ctx.remap) & DERIVED_ID_TABLES                             # no lookup table is built for them
    # an item of a run the archive does not hold is left out and counted, as any row without its parent
    orphan = svc.transform_row(ctx, spec_for("test_plan_run_items"), {
        "id": uuid.uuid4(), "run_id": uuid.uuid4(), "test_case_id": uuid.uuid4(), "case_title": "x", "status": "not_run"})
    assert orphan is None and ctx.skipped[("test_plan_run_items", "run_id", "row_unresolved")] == 1


def test_a_run_set_id_is_the_copys_own_and_the_same_for_every_run_of_the_set():
    ctx = _ctx()
    plan_src, set_src = uuid.uuid4(), uuid.uuid4()
    ctx.remap["test_plans"] = {plan_src: uuid.uuid4()}
    rows = [svc.transform_row(ctx, spec_for("test_plan_runs"), {
        "id": uuid.uuid4(), "plan_id": plan_src, "number": n, "name": f"Run {n}", "matrix_id": matrix,
    }) for n, matrix in ((1, set_src), (2, set_src), (3, None), (4, uuid.uuid4()))]
    first, second, alone, other = (row["matrix_id"] for row in rows)
    assert first == second != set_src and alone is None and other not in (first, set_src, None)
    assert ctx.run_sets[set_src] == first and len(ctx.run_sets) == 2


@pytest.mark.parametrize(("block", "expected"), [
    ({"test_plan_run_evidence": 2, "test_plan_run_result_defects": 1, "test_signatures": 3},
     {"test_plan_run_evidence": 2, "test_plan_run_result_defects": 1, "test_signatures": 3}),
    ({"test_plan_run_evidence": 0, "test_plan_run_result_defects": "1"}, {}),
    ({"test_plan_runs": 4, "test_case_files": 2}, {}),
])
def test_what_stayed_behind_is_read_only_for_the_tables_that_always_stay(block, expected):
    assert svc._left_out({"left_out": block}) == expected
    assert vocab.SKIP_REASONS["evidence_file"] == "a file attached to a result stays with the project it was added in"
    assert vocab.SKIP_REASONS["defect_link"] == "a defect is a ticket in the source project's tracker"
