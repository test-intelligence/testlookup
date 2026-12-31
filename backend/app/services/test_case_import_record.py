"""What is kept of an import of test cases (TM-1 I3, I7): one row per import, one per row of its file.

Every import that changed a case is recorded, the direct one in its own
transaction and the background one batch by batch. The rows are the report a
person downloads and what an undo works from.

Stage-only: the caller commits.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence, cast

from sqlalchemy import Table, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.credential_context import REQUEST_CREDENTIAL_CTX
from app.models.postgres import TestCaseImport, TestCaseImportRow, User
from app.services import test_case_import_job_vocab as vocab
from app.services.csv_safe import CSV_BOM, csv_line

if TYPE_CHECKING:
    from app.services.test_case_import_file import ParsedImport
    from app.services.test_case_import_service import Judged, Run, Written

_JOB, _ROW = TestCaseImport, TestCaseImportRow
#: What a result says beside its row, outcome, title and case: kept as one JSON object, empty values left out.
_DETAILS = ("reasons", "warnings", "duplicate_of", "changed_fields", "changes", "new_status", "source_file",
            "source_line")
#: Rows a report reads from the database at a time.
_REPORT_PAGE = 2_000


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── writing ──────────────────────────────────────────────────────────────────


def row_values(import_id: uuid.UUID, result: Mapping[str, Any], written: "Optional[Written]" = None) -> dict[str, Any]:
    details = {key: result[key] for key in _DETAILS if result.get(key)}
    return {
        "import_id": import_id,
        "row_number": result["row"],
        "outcome": result["outcome"],
        "title": (result.get("title") or None) and str(result["title"])[:500],
        "case_id": result.get("case_id"),
        "details": json.loads(json.dumps(details, default=str)),
        "version_before": written.version_before if written is not None else None,
        "version_after": written.version_after if written is not None else None,
        "facts": written.facts if written is not None else {},
    }


async def save_rows(db: AsyncSession, import_id: uuid.UUID, results: Sequence[Mapping[str, Any]],
                    written: "Mapping[int, Written]") -> None:
    """The rows as they are now; a row that the check wrote before is replaced."""
    if not results:
        return
    table = cast(Table, _ROW.__table__)
    stmt = insert(table)
    kept = ("outcome", "title", "case_id", "details", "version_before", "version_after", "facts")
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[table.c.import_id, table.c.row_number],
            set_={name: stmt.excluded[name] for name in kept},
        ),
        [row_values(import_id, result, written.get(result["row"])) for result in results],
    )


def header_report(parsed: "ParsedImport", new_folders: Sequence[str], count: Optional[int] = None) -> dict[str, Any]:
    return {
        "headers": parsed.headers(),
        "mapping_report": parsed.mapping_report(),
        "new_folders": list(new_folders[: vocab.NEW_FOLDERS_LISTED]),
        "new_folders_count": len(new_folders) if count is None else count,
    }


async def record_direct(db: AsyncSession, run: "Run", parsed: "ParsedImport", judged: "Judged",
                        written: "Mapping[int, Written]", *, actor: Any, file_bytes: int) -> uuid.UUID:
    """The record of a direct import that changed a case, its one row in the feed and its webhook; its id."""
    from app.services import test_case_import_service as imports

    now, counts = _now(), imports.outcome_counts(judged.results)
    kind, credential_id = REQUEST_CREDENTIAL_CTX.get() or (None, None)
    job = _JOB(
        id=uuid.uuid4(), project_id=run.project_id, requested_by_id=getattr(actor, "id", None),
        kind=vocab.KIND_IMPORT, background=False, status=vocab.SUCCEEDED, file_name=run.file_name,
        format=parsed.format, mode=run.options.mode, apply_status=run.options.apply_status,
        mapping=run.options.mapping.stored(),
        total_rows=len(judged.results), done_rows=len(judged.results),
        last_row=judged.results[-1]["row"] if judged.results else 0, counts=counts,
        report=header_report(parsed, judged.new_folders), file_bytes=file_bytes,
        credential_kind=kind, credential_id=credential_id, requested_at=now, started_at=now, finished_at=now,
    )
    db.add(job)
    await db.flush()
    await save_rows(db, job.id, judged.results, written)
    await imports.announce(
        db, project_id=run.project_id, actor=actor, file_name=run.file_name, import_id=job.id, counts=counts,
        updating=bool(judged.updates),
    )
    return job.id


async def counts_of(db: AsyncSession, import_id: uuid.UUID) -> dict[str, int]:
    """The import's rows by outcome, counted."""
    rows = await db.execute(
        select(_ROW.outcome, func.count()).where(_ROW.import_id == import_id).group_by(_ROW.outcome)
    )
    return {outcome: int(count) for outcome, count in rows.all()}


async def undo_counts_of(db: AsyncSession, import_id: uuid.UUID) -> dict[str, int]:
    """What undoing did, by outcome, over every undo of the import."""
    rows = await db.execute(
        select(_ROW.undo_outcome, func.count())
        .where(_ROW.import_id == import_id, _ROW.undo_outcome.is_not(None)).group_by(_ROW.undo_outcome)
    )
    return {outcome: int(count) for outcome, count in rows.all()}


async def mark_not_reached(db: AsyncSession, import_id: uuid.UUID, status: str) -> None:
    """The rows a stopped import did not come to: they still say what the check found, which did not happen."""
    note = vocab.ROW_NOT_REACHED.get(status)
    if note is None:
        return
    await db.execute(
        update(_ROW)
        .where(_ROW.import_id == import_id, _ROW.outcome.in_(vocab.PLANNED_OUTCOMES))
        .values(outcome=vocab.SKIPPED, details={"reasons": [note]})
        .execution_options(synchronize_session=False)
    )


# ── reading ──────────────────────────────────────────────────────────────────


def summary_of(job: TestCaseImport) -> dict[str, int]:
    """The import's ``ImportSummary``. For an applied background import, ``create`` and ``update`` are what
    the check found, as a direct apply counts the rows it attempted."""
    counts = dict(job.counts or {})
    checked = dict((job.report or {}).get("checked") or {})
    planned = {
        "create": checked.get("create", counts.get("create", 0) + counts.get("created", 0)),
        "update": checked.get("update", counts.get("update", 0) + counts.get("updated", 0)),
    }
    rows = job.total_rows if job.total_rows is not None else job.done_rows
    return {
        "rows": int(rows or 0), **planned,
        **{name: int(counts.get(name, 0)) for name in ("duplicate", "invalid", "created", "unchanged", "conflict",
                                                       "updated", "skipped")},
    }


def changed_count(counts: Optional[Mapping[str, int]]) -> int:
    return sum(int((counts or {}).get(outcome, 0)) for outcome in vocab.CHANGED_OUTCOMES)


async def names_of(db: AsyncSession, user_ids: Iterable[Optional[uuid.UUID]]) -> dict[uuid.UUID, str]:
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    rows = await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(wanted)))
    return {user_id: ((full_name or "").strip() or username) for user_id, full_name, username in rows.all()}


async def latest_undos(db: AsyncSession, import_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, TestCaseImport]:
    """The newest undo of each import that has one."""
    if not import_ids:
        return {}
    rows = await db.execute(
        select(_JOB).where(_JOB.undoes_id.in_(list(import_ids)), _JOB.kind == vocab.KIND_UNDO)
        .order_by(_JOB.requested_at)
    )
    return {job.undoes_id: job for job in rows.scalars() if job.undoes_id is not None}


def _facts(job: TestCaseImport, names: Mapping[uuid.UUID, str]) -> dict[str, Any]:
    report = job.report or {}
    return {
        "id": job.id,
        "project_id": job.project_id,
        "kind": job.kind,
        "background": job.background,
        "status": job.status,
        "file_name": job.file_name,
        "format": job.format,
        "mode": job.mode,
        "apply_status": job.apply_status,
        "requested_by_id": job.requested_by_id,
        "requested_by": names.get(job.requested_by_id) if job.requested_by_id else None,
        "requested_at": job.requested_at,
        "finished_at": job.finished_at,
        "total_rows": job.total_rows,
        "done_rows": job.done_rows,
        "cancelling": job.cancel_requested_at is not None and job.status in vocab.LIVE_STATUSES,
        "headers": report.get("headers") or {"recognised": [], "ignored": [], "unknown": []},
        "mapping_report": report.get("mapping_report"),
        "new_folders": report.get("new_folders") or [],
        "new_folders_count": int(report.get("new_folders_count") or 0),
        "error_code": job.error_code,
        "error": job.error,
    }


def _undo_facts(job: TestCaseImport, names: Mapping[uuid.UUID, str]) -> dict[str, Any]:
    counts = job.counts or {}
    return {
        "id": job.id,
        "status": job.status,
        "requested_by": names.get(job.requested_by_id) if job.requested_by_id else None,
        "requested_at": job.requested_at,
        "finished_at": job.finished_at,
        "total_rows": job.total_rows,
        "done_rows": job.done_rows,
        "cancelling": job.cancel_requested_at is not None and job.status in vocab.LIVE_STATUSES,
        "error": job.error,
        **{outcome: int(counts.get(outcome, 0)) for outcome in vocab.UNDO_OUTCOMES},
    }


async def to_read(db: AsyncSession, jobs: Sequence[TestCaseImport]) -> list[dict[str, Any]]:
    """Each import as the API answers it, with its latest undo. Never the storage key."""
    undos = await latest_undos(db, [job.id for job in jobs])
    names = await names_of(db, [job.requested_by_id for job in (*jobs, *undos.values())])
    answers: list[dict[str, Any]] = []
    for job in jobs:
        undo = undos.get(job.id)
        answers.append({
            **_facts(job, names),
            "summary": summary_of(job),
            "undo": _undo_facts(undo, names) if undo is not None else None,
            "can_undo": undo_refusal(job, undo) is None,
        })
    return answers


def undo_refusal(job: TestCaseImport, undo: Optional[TestCaseImport]) -> Optional[str]:
    """Why this import cannot be undone now, as a ``SENTENCES`` code; ``None`` when it can.

    An undo that was cancelled or stopped can be started again: it goes on with
    the cases that are left."""
    if job.kind != vocab.KIND_IMPORT:
        return "undo_not_import"
    if job.status not in vocab.FINAL_STATUSES:
        return "undo_not_finished"
    if not changed_count(job.counts):
        return "undo_nothing"
    if undo is not None and undo.status in vocab.LIVE_STATUSES:
        return "import_running"
    if undo is not None and undo.status == vocab.SUCCEEDED:
        return "undo_done"
    return None


async def listed(db: AsyncSession, project_id: uuid.UUID, *, limit: int, offset: int) -> tuple[list[TestCaseImport], int]:
    """The project's imports, newest first, with how many there are. A check is not one of them."""
    where = (_JOB.project_id == project_id, _JOB.kind == vocab.KIND_IMPORT)
    total = int((await db.execute(select(func.count()).select_from(_JOB).where(*where))).scalar_one())
    rows = await db.execute(
        select(_JOB).where(*where).order_by(_JOB.requested_at.desc(), _JOB.id).limit(limit).offset(offset)
    )
    return list(rows.scalars()), total


async def open_check(db: AsyncSession, project_id: uuid.UUID, user_id: Any) -> Optional[TestCaseImport]:
    """The person's own newest check that is in progress or waits to be applied."""
    rows = await db.execute(
        select(_JOB).where(
            _JOB.project_id == project_id, _JOB.kind == vocab.KIND_CHECK, _JOB.requested_by_id == user_id,
            _JOB.status.in_((*vocab.LIVE_STATUSES, vocab.CHECKED)),
        ).order_by(_JOB.requested_at.desc()).limit(1)
    )
    return rows.scalar_one_or_none()


def to_row(row: TestCaseImportRow) -> dict[str, Any]:
    details = row.details or {}
    return {
        "row": row.row_number, "outcome": row.outcome, "title": row.title, "case_id": row.case_id,
        "reasons": details.get("reasons") or [], "warnings": details.get("warnings") or [],
        "duplicate_of": details.get("duplicate_of"), "changed_fields": details.get("changed_fields") or [],
        "changes": details.get("changes"), "new_status": details.get("new_status"),
        "source_file": details.get("source_file"), "source_line": details.get("source_line"),
        "undo_outcome": row.undo_outcome, "undo_note": row.undo_note,
    }


async def rows_of(db: AsyncSession, import_id: uuid.UUID, *, outcome: Optional[str] = None, after: int = 0,
                  limit: int) -> list[TestCaseImportRow]:
    """The import's rows after row ``after`` of the file, in the file's order."""
    stmt = select(_ROW).where(_ROW.import_id == import_id, _ROW.row_number > after)
    if outcome is not None:
        stmt = stmt.where(_ROW.outcome == outcome)
    return list((await db.execute(stmt.order_by(_ROW.row_number).limit(limit))).scalars())


#: ``File`` and ``Line`` are filled for an import of several feature files: where the row's scenario is.
REPORT_HEADER = ("Row", "Outcome", "Title", "Test case ID", "Reasons", "Warnings", "Changed fields", "New status",
                 "Undo", "Undo note", "File", "Line")


async def report_csv(db: AsyncSession, import_id: uuid.UUID) -> tuple[str, int]:
    """The import's report: one line per row of its file, formula-safe; and how many rows there are."""
    lines, after = [CSV_BOM + csv_line(REPORT_HEADER)], 0
    while True:
        page = await rows_of(db, import_id, after=after, limit=_REPORT_PAGE)
        for row in page:
            told = to_row(row)
            of = told["duplicate_of"] or {}
            lines.append(csv_line((
                told["row"], told["outcome"], told["title"] or "", told["case_id"] or of.get("case_id") or "",
                " ".join(told["reasons"]), " ".join(told["warnings"]), ", ".join(told["changed_fields"]),
                told["new_status"] or "", told["undo_outcome"] or "", told["undo_note"] or "",
                told["source_file"] or "", told["source_line"] or "",
            )))
            db.expunge(row)                                # 50,000 of them: none stays in the session
        if len(page) < _REPORT_PAGE:
            return "".join(lines), len(lines) - 1
        after = page[-1].row_number


async def written_rows(db: AsyncSession, import_id: uuid.UUID,
                       up_to: int) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Case id -> row, for a resumed import: the cases it wrote, and every case that an ``ID`` cell named, in
    the rows it is done with (``up_to``: the rows after it still hold what the check found)."""
    rows = await db.execute(
        select(_ROW.case_id, _ROW.row_number, _ROW.outcome)
        .where(_ROW.import_id == import_id, _ROW.row_number <= up_to, _ROW.case_id.is_not(None))
        .order_by(_ROW.row_number)
    )
    own: dict[uuid.UUID, int] = {}
    named: dict[uuid.UUID, int] = {}
    for case_id, number, outcome in rows.all():
        if outcome in vocab.CHANGED_OUTCOMES:
            own.setdefault(case_id, number)
        if outcome != "created":
            named.setdefault(case_id, number)
    return own, named

