"""Test-management data as files: version history, a plan's results, requirement links (TM-2 E2, E3, E5).

Three tables a team could read on screen but not take away:

* **Version history** (``history_table``): one row per saved version of a case,
  with what changed, who saved it, the kind of writer and the summary. For one
  case (any member) or for the cases the list's filters select (``QA_LEAD``).
* **Plan results** (``plan_results_table``): one row per plan item with the
  case, the version its recorded result ran against, the result, the tester,
  the date, the notes and the duration.
* **Requirement links** (``traceability_table``): one row per requirement and
  linked case with the link type, the requirement's verified state and (with
  test plan runs on) the case's last result, for a release or a baseline when
  one is chosen; a known requirement that nothing links is one row with no case.

Every table renders as CSV (``csv_safe``: a cell that starts like a formula is
written inert), as a workbook (the case export's cell rule) or as a JSON
document with a ``schema_version``. A selection larger than
``DATA_EXPORT_MAX_ROWS`` is refused with its count, never cut short.

Read-only: nothing here writes, flushes or commits. The routes record each
download in ``settings_audit_log`` (``download_audit.test_data_download_row``),
not in the audit trail of the catalogue.
"""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.postgres import (
    ManagedTestCase,
    TestBaseline,
    TestCaseRequirementLink,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanRunStepResult,
    User,
)
from app.services import requirement_vocab as vocab
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services.csv_safe import CSV_BOM, csv_line, filename_segment

DATA_EXPORT_FORMATS: tuple[str, ...] = ("csv", "xlsx", "json")
DATA_EXPORT_FORMAT_INVALID = "format must be one of csv, xlsx or json."
DATA_EXPORT_MAX_ROWS = 50_000
DATA_EXPORT_TOO_MANY = (
    "{count} rows match: an export holds at most 50,000. Narrow the filters and export each part."
)
DATA_EXPORT_CELL_TOO_LONG = (
    "One value is longer than an Excel cell holds (32,767 characters). Export as CSV or JSON instead."
)
HISTORY_NEEDS_PROJECT = "Choose a project: version history is exported one project at a time."
DATA_EXPORT_SCHEMA_VERSION = 1

MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
}

#: (JSON key, spreadsheet header), in file order.
HISTORY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("case_id", "Case ID"), ("title", "Title"), ("version", "Version"), ("saved_at", "Saved At"),
    ("change_type", "Change Type"), ("changed_fields", "Changed Fields"), ("changed_by", "Changed By"),
    ("changed_by_id", "Changed By ID"), ("source", "Source"), ("summary", "Summary"), ("status", "Status"),
    ("label", "Label"), ("requirements", "Requirements"),
    # TM-4 A5: last, so the columns before it keep their place.
    ("signatures", "Signatures"),
)
PLAN_RESULT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("order", "Order"), ("case_id", "Case ID"), ("title", "Title"), ("current_version", "Current Version"),
    ("pinned_version", "Pinned Version"), ("version_run", "Version Run"), ("result", "Result"), ("tester", "Tester"),
    ("executed_at", "Executed At"), ("notes", "Notes"), ("duration_minutes", "Duration (min)"),
    ("priority", "Priority"),
)
#: With test plan runs on (TM-5): one row per result, and which run it is in. The columns above keep their place.
PLAN_RUN_RESULT_COLUMNS: tuple[tuple[str, str], ...] = (
    *PLAN_RESULT_COLUMNS, ("run", "Run"), ("run_number", "Run Number"), ("run_state", "Run State"),
    ("release", "Release"), ("build", "Build"), ("environment", "Environment"), ("assigned_to", "Assigned To"),
    ("result_number", "Result Number"), ("step_results", "Step Results"),
)
TRACEABILITY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("requirement_key", "Requirement"), ("requirement_title", "Requirement Title"), ("state", "State"),
    ("sources", "Known From"), ("case_id", "Case ID"), ("case_title", "Case Title"),
    ("case_status", "Case Status"), ("link_type", "Link Type"), ("linked_by", "Linked By"),
    ("linked_at", "Linked At"),
    # TM-7: the requirement's record and what its tracker says, then what the closed test plan runs say.
    ("requirement_status", "Requirement Status"), ("requirement_url", "Requirement URL"),
    ("tracker_title", "Tracker Title"), ("tracker_status", "Tracker Status"),
    ("requirement_result", "Requirement Result"), ("result", "Last Result"), ("executed_at", "Result At"),
    ("run", "Run"), ("run_number", "Run Number"), ("environment", "Environment"), ("release", "Release"),
    ("case_version", "Case Version"),
)
#: TM-3 V3: a baseline's cases, each with the frozen version and what became of it since.
BASELINE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("test_case_id", "Case ID"), ("case_title", "Title"), ("case_version", "Frozen Version"),
    ("case_status", "Status When Frozen"), ("suite_name", "Suite"), ("current_version", "Current Version"),
    ("current_status", "Current Status"), ("state", "Since Then"),
)
#: TM-4 A5: the electronic signatures on what an export holds: a second sheet, or ``signatures`` in JSON.
SIGNATURE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signed_item", "Signed"), ("action", "Action"), ("meaning", "Meaning"), ("signer", "Signed By"),
    ("signed_at", "Signed At"), ("method", "Confirmed With"), ("content_digest", "SHA-256 of Signed Content"),
)
#: A requirement's state in the export: the gap reasons, or ``verified``.
REQUIREMENT_STATES: tuple[str, ...] = ("verified", "partly_verified", "related_only", "no_link")


@dataclass(frozen=True)
class Table:
    """One export: its JSON ``kind``, columns, rows (dicts by column key) and document facts."""

    kind: str
    columns: tuple[tuple[str, str], ...]
    rows: list[dict]
    file_stem: str
    sheet_title: str
    meta: dict = field(default_factory=dict)
    #: rows by ``SIGNATURE_COLUMNS`` key; None for an export of something nobody signs
    signatures: Optional[list[dict]] = None


def export_format(value: Any, *, allowed: Sequence[str] = DATA_EXPORT_FORMATS, default: str = "csv") -> str:
    """The requested format, lower-cased; 422 for one this export does not write.

    A direct Python call leaves FastAPI's ``Query`` default object: the default format.
    """
    fmt = value.strip().lower() if isinstance(value, str) else default
    if fmt not in allowed:
        raise HTTPException(status_code=422, detail=DATA_EXPORT_FORMAT_INVALID)
    return fmt


def _stamp(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    moment: datetime = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _name(full_name: Any, username: Any) -> Optional[str]:
    return (full_name or "").strip() or (username or "").strip() or None


def _id(value: Any) -> Optional[str]:
    return str(value) if value is not None else None


def refuse_too_many(total: int) -> None:
    if total > DATA_EXPORT_MAX_ROWS:
        raise HTTPException(status_code=422, detail=DATA_EXPORT_TOO_MANY.format(count=f"{total:,}"))


# ── version history (E2) ─────────────────────────────────────────────────────


def history_statement() -> Any:
    """Every saved version with its case and the account that saved it; the caller narrows the cases.

    Oldest case first is not promised: cases follow the list's order (newest
    first), and each case's versions run 1..n.
    """
    return (
        select(
            TestCaseVersion.test_case_id, TestCaseVersion.version, TestCaseVersion.title,
            TestCaseVersion.status, TestCaseVersion.change_type, TestCaseVersion.changed_fields,
            TestCaseVersion.change_summary, TestCaseVersion.source, TestCaseVersion.changed_by_id,
            TestCaseVersion.created_at, TestCaseVersion.label, TestCaseVersion.requirement_links,
            User.full_name, User.username, ManagedTestCase.ai_generated,
            signatures.sentence_in_sql().label("signatures"),
        )
        .select_from(TestCaseVersion)
        .join(ManagedTestCase, ManagedTestCase.id == TestCaseVersion.test_case_id)
        .outerjoin(User, User.id == TestCaseVersion.changed_by_id)
        .order_by(ManagedTestCase.created_at.desc(), TestCaseVersion.test_case_id, TestCaseVersion.version)
    )


def history_row(row: Any) -> dict:
    """One version as the export writes it. Every key is always present."""
    fields = row.changed_fields if isinstance(row.changed_fields, list) else []
    # The history panel's rule: a version saved before the writer was recorded
    # reads "ai" only for the first version of an AI-generated case.
    source = row.source or ("ai" if row.version == 1 and row.ai_generated is True else None)
    # TM-3 V5: None (an empty cell) is "not recorded", for a version saved before 0285.
    links = row.requirement_links if isinstance(row.requirement_links, list) else None
    return {
        "case_id": _id(row.test_case_id),
        "title": row.title,
        "version": row.version,
        "saved_at": _stamp(row.created_at),
        "change_type": row.change_type,
        "changed_fields": [str(name) for name in fields],
        "changed_by": _name(row.full_name, row.username),
        "changed_by_id": _id(row.changed_by_id),
        "source": source,
        "summary": row.change_summary,
        "status": row.status.value if hasattr(row.status, "value") else row.status,
        "label": row.label,
        "requirements": None if links is None else [
            f"{link.get('requirement_key')} ({link.get('link_type')})" for link in links if isinstance(link, dict)
        ],
        "signatures": getattr(row, "signatures", None),
    }


async def signature_table_rows(db: AsyncSession, entity_type: str, entity_ids: Sequence[uuid.UUID]) -> list[dict]:
    """The electronic signatures on these items as an export writes them, oldest first."""
    found = await signatures.signature_rows(db, entity_type, entity_ids, limit=DATA_EXPORT_MAX_ROWS)
    return [
        {
            "signed_item": row.entity_label, "action": row.action, "meaning": row.meaning, "signer": row.signer_name,
            "signed_at": _stamp(row.created_at), "method": signature_vocab.METHOD_LABELS[row.method],
            "content_digest": row.content_digest,
        }
        for row in reversed(found)
    ]


async def history_table(
    db: AsyncSession, statement: Any, *, project_id: Any, case_id: Optional[uuid.UUID] = None,
) -> Table:
    """The versions ``statement`` selects; 422 with the count above the cap.

    The selection of many cases (``case_id`` None) is refused as ``export_too_large``, which names the
    background export (TM-2 E4); one case's history as the plain sentence.
    """
    total = int(
        (await db.execute(select(func.count()).select_from(statement.order_by(None).subquery()))).scalar() or 0
    )
    if case_id is None and total > DATA_EXPORT_MAX_ROWS:
        from app.services import test_case_export_job_vocab as job_vocab  # noqa: PLC0415 - it imports this module

        raise HTTPException(status_code=422, detail=job_vocab.too_large(
            "export_too_large", job_vocab.KIND_HISTORY, total, DATA_EXPORT_MAX_ROWS,
        ))
    refuse_too_many(total)
    return history_table_of((await db.execute(statement)).all(), project_id=project_id, case_id=case_id)


def history_table_of(found: Sequence[Any], *, project_id: Any, case_id: Optional[uuid.UUID] = None) -> Table:
    """The history table of rows already read (the background export reads them on its own snapshot)."""
    rows = [history_row(row) for row in found]
    stem = "test-case-history" if case_id is None else f"test-case-history-{str(case_id)[:8]}"
    meta: dict = {"project_id": _id(project_id)}
    if case_id is not None:
        meta["case_id"] = str(case_id)
    return Table("testlookup.test_case_history", HISTORY_COLUMNS, rows, stem, "History", meta)


# ── plan results (E3) ────────────────────────────────────────────────────────


async def plan_results_table(db: AsyncSession, plan: TestPlan) -> Table:
    """One row per item of ``plan``, in the plan's order."""
    statement = (
        select(
            TestPlanItem.order_index, TestPlanItem.test_case_id, TestPlanItem.execution_status,
            TestPlanItem.executed_at, TestPlanItem.execution_notes, TestPlanItem.actual_duration_minutes,
            TestPlanItem.executed_case_version, TestPlanItem.pinned_case_version, TestPlanItem.priority_override,
            ManagedTestCase.title, ManagedTestCase.version, ManagedTestCase.priority,
            User.full_name, User.username,
        )
        .select_from(TestPlanItem)
        .outerjoin(ManagedTestCase, ManagedTestCase.id == TestPlanItem.test_case_id)
        .outerjoin(User, User.id == TestPlanItem.executed_by_id)
        .where(TestPlanItem.plan_id == plan.id)
        .order_by(TestPlanItem.order_index, TestPlanItem.created_at, TestPlanItem.id)
        .limit(DATA_EXPORT_MAX_ROWS + 1)
    )
    found = (await db.execute(statement)).all()
    refuse_too_many(len(found))
    rows = [
        {
            "order": number,
            "case_id": _id(row.test_case_id),
            "title": row.title,
            "current_version": row.version,
            # TM-3 V4: empty for an item from before pinning, which follows the case.
            "pinned_version": row.pinned_case_version,
            "version_run": row.executed_case_version,
            "result": row.execution_status or "not_run",
            "tester": _name(row.full_name, row.username),
            "executed_at": _stamp(row.executed_at),
            "notes": row.execution_notes,
            "duration_minutes": row.actual_duration_minutes,
            "priority": row.priority_override or row.priority,
        }
        for number, row in enumerate(found, start=1)
    ]
    return _plan_table(plan, PLAN_RESULT_COLUMNS, rows)


def _plan_table(
    plan: TestPlan, columns: tuple[tuple[str, str], ...], rows: list[dict], *, run_number: Optional[int] = None,
    signed: Optional[list[dict]] = None,
) -> Table:
    stem = "test-plan-results-" + filename_segment(plan.name, fallback=str(plan.id)[:8], max_length=40)
    if run_number is not None:
        stem += f"-run-{run_number}"
    meta = {"project_id": _id(plan.project_id), "plan_id": str(plan.id), "plan_name": plan.name,
            "plan_status": plan.status, "plan_version": plan.version}
    return Table("testlookup.test_plan_results", columns, rows, stem, "Results", meta, signed)


async def _step_results(db: AsyncSession, chosen: Any) -> dict[uuid.UUID, str]:
    """Per result of the ``chosen`` runs, what was recorded for its steps: ``1 passed; 2 failed: No card is offered``."""
    step, result, item, run = TestPlanRunStepResult, TestPlanRunResult, TestPlanRunItem, TestPlanRun
    rows = (
        await db.execute(
            select(step.result_id, step.step_number, step.status, step.note)
            .join(result, result.id == step.result_id)
            .join(item, item.id == result.run_item_id)
            .join(run, run.id == item.run_id)
            .where(chosen)
            .order_by(step.result_id, step.step_number)
        )
    ).all()
    told: dict[uuid.UUID, list[str]] = {}
    for row in rows:
        told.setdefault(row.result_id, []).append(
            f"{row.step_number} {row.status}" + (f": {row.note}" if row.note else "")
        )
    return {result_id: "; ".join(steps) for result_id, steps in told.items()}


async def plan_run_results_table(db: AsyncSession, plan: TestPlan, *, run_id: Optional[uuid.UUID] = None) -> Table:
    """One row per result of every run of ``plan`` (with ``run_id``, of that run), and one for a case that has
    not run: runs in the order they were started, cases in plan order, results oldest first."""
    run, item, result, assignee = TestPlanRun, TestPlanRunItem, TestPlanRunResult, aliased(User)
    chosen = run.plan_id == plan.id if run_id is None else and_(run.plan_id == plan.id, run.id == run_id)
    statement = (
        select(
            run.name.label("run"), run.number.label("run_number"), run.state, run.release_name, run.build,
            item.test_case_id, item.case_title, item.case_version, item.order_index,
            result.id.label("result_id"), result.number.label("result_number"), result.status, result.recorded_at, result.notes,
            result.duration_minutes, result.case_version.label("version_run"),
            ManagedTestCase.version.label("current_version"), ManagedTestCase.priority,
            TestPlanItem.priority_override, User.full_name, User.username, run.environment_name,
            assignee.full_name.label("assignee_full_name"), assignee.username.label("assignee_username"),
        )
        .select_from(run)
        .join(item, item.run_id == run.id)
        .outerjoin(result, result.run_item_id == item.id)
        .outerjoin(ManagedTestCase, ManagedTestCase.id == item.test_case_id)
        .outerjoin(TestPlanItem, TestPlanItem.id == item.plan_item_id)
        .outerjoin(User, User.id == result.recorded_by_id)
        .outerjoin(assignee, assignee.id == item.assigned_to_id)
        .where(chosen)
        .order_by(run.number, item.order_index, item.case_title, item.id, result.number)
        .limit(DATA_EXPORT_MAX_ROWS + 1)
    )
    found = (await db.execute(statement)).all()
    refuse_too_many(len(found))
    steps = await _step_results(db, chosen)
    rows = [
        {
            "order": row.order_index + 1,
            "case_id": _id(row.test_case_id),
            "title": row.case_title,
            "current_version": row.current_version,
            "pinned_version": row.case_version,
            "version_run": row.version_run,
            "result": row.status or "not_run",
            "tester": _name(row.full_name, row.username),
            "executed_at": _stamp(row.recorded_at),
            "notes": row.notes,
            "duration_minutes": row.duration_minutes,
            "priority": row.priority_override or row.priority,
            "run": row.run,
            "run_number": row.run_number,
            "run_state": row.state,
            "release": row.release_name,
            "build": row.build,
            "environment": row.environment_name,
            "assigned_to": _name(row.assignee_full_name, row.assignee_username),
            "result_number": row.result_number,
            "step_results": steps.get(row.result_id),
        }
        for row in found
    ]
    # The runs of one plan on several environments are saved side by side: the file says which one it is.
    number = found[0].run_number if run_id is not None and found else None
    run_ids = list((await db.execute(select(run.id).where(chosen))).scalars().all())
    signed = await signature_table_rows(db, signature_vocab.PLAN_RUN, run_ids)
    return _plan_table(plan, PLAN_RUN_RESULT_COLUMNS, rows, run_number=number, signed=signed)


# ── requirement links (E5) ───────────────────────────────────────────────────


async def _today_links(db: AsyncSession, project_id: uuid.UUID) -> list[dict]:
    """Every link of the project as it is now, those of retired cases too."""
    link = TestCaseRequirementLink
    statement = (
        select(
            link.requirement_key, link.requirement_key_norm, link.requirement_title, link.link_type,
            link.created_at, ManagedTestCase.id, ManagedTestCase.title, ManagedTestCase.status,
            ManagedTestCase.version, User.full_name, User.username,
        )
        .select_from(link)
        .join(ManagedTestCase, ManagedTestCase.id == link.test_case_id)
        .outerjoin(User, User.id == link.created_by_id)
        .where(link.project_id == project_id)
        .order_by(link.requirement_key_norm, ManagedTestCase.title, ManagedTestCase.id)
        .limit(DATA_EXPORT_MAX_ROWS + 1)
    )
    return [
        {
            "norm": row.requirement_key_norm, "requirement_key": row.requirement_key,
            "requirement_title": row.requirement_title, "case_id": str(row.id), "case_title": row.title,
            "case_status": row.status.value if hasattr(row.status, "value") else row.status,
            "case_version": row.version, "link_type": row.link_type,
            "linked_by": _name(row.full_name, row.username), "linked_at": _stamp(row.created_at),
        }
        for row in (await db.execute(statement)).all()
    ]


def _result_columns(cell: Optional[dict]) -> dict:
    """The result that speaks for a linked case, or nothing: then the case has none in a closed run."""
    run = (cell or {}).get("run") or {}
    return {
        "result": (cell or {}).get("result"), "executed_at": _stamp(run.get("executed_at")), "run": run.get("name"),
        "run_number": run.get("number"), "environment": run.get("environment"), "release": run.get("release_name"),
    }


async def traceability_table(
    db: AsyncSession, *, project_id: uuid.UUID, release_id: Optional[uuid.UUID] = None,
    baseline_id: Optional[uuid.UUID] = None, with_results: bool = False,
) -> Table:
    """Every requirement the project knows, one row per linked case (one row, no case, when nothing links it).

    ``state`` is the Traceability tab's: ``verified`` when a live case
    verifies the requirement, else the gap reason. A link from a deprecated or
    archived case is listed (with the case's status) and verifies nothing.

    ``requirement_result`` and the result columns come from the closed test
    plan runs, those of ``release_id`` when it is given. With ``baseline_id``
    the links are the ones its cases had when it was made, and nobody is named
    as having made them.
    """
    from app.core.test_library_vocab import REQUIREMENT_KEY_SOURCES  # noqa: PLC0415
    from app.services import requirement_matrix_service as matrices  # noqa: PLC0415
    from app.services.requirement_service import retired_facts  # noqa: PLC0415

    release = await matrices.release_of(db, project_id, release_id) if release_id else None
    baseline = await matrices.baseline_of(db, project_id, baseline_id) if baseline_id else None
    asked: dict[str, Any] = {"release_id": release_id, "baseline_id": baseline_id, "with_results": with_results}
    items, truncated = await matrices.requirements_with_coverage(db, project_id, **asked)
    known = {item["normalized_key"]: item for item in items}
    cells: list[tuple[str, dict]] = []
    if with_results or baseline is not None:
        cells = await matrices.every_cell(db, project_id, **asked, limit=DATA_EXPORT_MAX_ROWS + 1)
        refuse_too_many(len(cells))
    if baseline is None:
        found = await _today_links(db, project_id)
    else:
        found = [
            {
                "norm": norm, "requirement_key": known.get(norm, {}).get("key", norm), "requirement_title": None,
                "case_id": str(cell["test_case_id"]), "case_title": cell["title"], "case_status": cell["status"],
                "case_version": cell["version"], "link_type": cell["link_type"], "linked_by": None, "linked_at": None,
            }
            for norm, cell in cells
        ]
    refuse_too_many(len(found))
    spoken = {(norm, str(cell["test_case_id"])): cell for norm, cell in cells}
    retired = await retired_facts(db, project_id)

    def facts(norm: str) -> dict:
        """The columns every row of one requirement shares. An unknown key has no measured state: say so, don't guess."""
        item = known.get(norm) or retired.get(norm, {})
        tracker = item.get("tracker") or {}
        return {
            "state": item.get("coverage"), "sources": item.get("sources") or ["link"],
            "requirement_status": "retired" if norm in retired else "active" if item.get("requirement_id") else None,
            "requirement_url": item.get("external_url") or tracker.get("url"),
            "tracker_title": tracker.get("title"), "tracker_status": tracker.get("status"),
            "requirement_result": item.get("result"),
        }

    rows: list[dict] = []
    linked: set[str] = set()
    for row in found:
        norm = row.pop("norm")
        linked.add(norm)
        rows.append({
            **row, "requirement_title": (known.get(norm) or retired.get(norm, {})).get("title") or row["requirement_title"],
            **facts(norm),
            **_result_columns(spoken.get((norm, row["case_id"]))),
        })
    for norm, item in known.items():
        if norm not in linked:
            rows.append({
                "requirement_key": item["key"], "requirement_title": item["title"], **facts(norm),
                **dict.fromkeys(("case_id", "case_title", "case_status", "case_version", "link_type", "linked_by",
                                 "linked_at")),
                **_result_columns(None),
            })
    rows.sort(key=lambda r: ((r["requirement_key"] or "").upper(), r["case_title"] or ""))
    refuse_too_many(len(rows))
    known_from = {name: position for position, name in enumerate(REQUIREMENT_KEY_SOURCES)}
    for exported in rows:
        exported["sources"] = sorted(exported["sources"], key=lambda name: known_from.get(name, len(known_from)))
    counts = {state: 0 for state in REQUIREMENT_STATES}
    for item in items:
        counts[item["coverage"]] = counts.get(item["coverage"], 0) + 1
    meta: dict[str, Any] = {"project_id": str(project_id), "requirements": len(items), "requirement_states": counts,
                            "truncated": truncated}
    if with_results:
        meta["requirement_results"] = {
            state: sum(1 for item in items if item["result"] == state) for state in vocab.RESULT_STATES
        }
    if release is not None:
        meta["release"] = {"id": str(release.id), "name": release.name}
    if baseline is not None:
        meta["baseline"] = {"id": str(baseline.id), "name": baseline.name}
    place = baseline or release
    stem = "requirement-traceability" + (f"-{filename_segment(place.name, fallback=str(place.id)[:8])}" if place is not None else "")
    return Table("testlookup.requirement_traceability", TRACEABILITY_COLUMNS, rows, stem, "Traceability", meta)


# ── a baseline (TM-3 V3) ─────────────────────────────────────────────────────


async def baseline_table(db: AsyncSession, baseline: TestBaseline) -> Table:
    """One row per frozen case, by title; the JSON document also carries the baseline's own facts."""
    from app.services.test_baseline_service import all_items, baseline_head  # noqa: PLC0415

    rows = [{**item, "test_case_id": _id(item["test_case_id"])} for item in await all_items(db, baseline)]
    head = await baseline_head(db, baseline.id)
    meta = {
        "project_id": str(baseline.project_id),
        "baseline": {
            "id": str(baseline.id), "name": baseline.name, "description": baseline.description,
            "release": baseline.release_name, "source": baseline.source_kind, "source_label": baseline.source_label,
            "plan_version": baseline.source_plan_version, "content_digest": baseline.content_digest,
            "created_by": head["created_by_name"], "created_at": _stamp(baseline.created_at),
            "supersedes": head["supersedes_name"], "superseded_by": head["superseded_by_name"],
        },
    }
    stem = f"baseline-{filename_segment(baseline.name, fallback='cases')}"
    signed = await signature_table_rows(db, signature_vocab.BASELINE, [baseline.id])
    return Table("testlookup.test_baseline", BASELINE_COLUMNS, rows, stem, "Baseline", meta, signed)


# ── rendering ────────────────────────────────────────────────────────────────


def _cell(value: Any) -> Any:
    """A list is one cell (``a, b``); everything else is written as it is."""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return value


def to_csv(table: Table) -> bytes:
    """UTF-8 with a BOM, CRLF rows, spreadsheet-safe cells (``csv_safe``)."""
    parts = [CSV_BOM + csv_line(header for _key, header in table.columns)]
    parts.extend(csv_line(_cell(row.get(key)) for key, _header in table.columns) for row in table.rows)
    return "".join(parts).encode("utf-8")


def to_xlsx(table: Table) -> bytes:
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.active.title = table.sheet_title
    _fill_sheet(workbook.active, table.columns, table.rows)
    if table.signatures:
        _fill_sheet(workbook.create_sheet("Signatures"), SIGNATURE_COLUMNS, table.signatures)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _fill_sheet(sheet: Any, columns: tuple[tuple[str, str], ...], rows: list[dict]) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    from app.core.test_library_vocab import EXCEL_MAX_CELL_CHARS  # noqa: PLC0415
    from app.services.test_case_export_service import _excel_cell  # noqa: PLC0415

    fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    font = Font(bold=True, color="FFFFFF", size=11)
    for column, (_key, header) in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=column, value=header)
        cell.font, cell.fill = font, fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.column_dimensions[cell.column_letter].width = max(14, min(len(header) + 6, 40))
    for row_number, row in enumerate(rows, start=2):
        for column, (key, _header) in enumerate(columns, start=1):
            value = _excel_cell(_cell(row.get(key)))
            if isinstance(value, str) and len(value) > EXCEL_MAX_CELL_CHARS:
                # Never a shortened cell: the reader could not tell it from the whole text.
                raise HTTPException(status_code=422, detail=DATA_EXPORT_CELL_TOO_LONG)
            sheet.cell(row=row_number, column=column, value=value)


def to_json(table: Table, *, exported_at: Optional[datetime] = None) -> bytes:
    document = {
        "kind": table.kind,
        "schema_version": DATA_EXPORT_SCHEMA_VERSION,
        "exported_at": _stamp(exported_at or datetime.now(timezone.utc)),
        **table.meta,
        "count": len(table.rows),
        "rows": table.rows,
        **({} if table.signatures is None else {"signatures": table.signatures}),
    }
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


def render(table: Table, fmt: str) -> bytes:
    if fmt == "json":
        return to_json(table)
    if fmt == "xlsx":
        return to_xlsx(table)
    return to_csv(table)


def file_name(table: Table, fmt: str) -> str:
    return f"{table.file_stem}.{fmt}"
