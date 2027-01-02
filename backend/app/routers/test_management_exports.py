"""Export endpoints for test management — Excel, Word, PDF."""
from __future__ import annotations

import html
import io
import json
import re
import uuid
from typing import Any, List, Optional, Sequence

import dataclasses

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.analytics_errors import analytics_error_contract
from app.core.deps import get_current_active_user, resolve_project_scope
from app.core.test_library_vocab import EXPORT_APPENDED_HEADERS
from app.db.postgres import get_db
from app.models.postgres import ManagedTestCase, TestPlan, TestPlanItem, TestStrategy, TestSuite, User
from app.services import test_case_export_job_vocab as export_job_vocab
from app.services.analytics_meta import (
    META_HEADER,
    build_meta,
    ignored,
    meta_header,
    nothing_applied,
    query_dimensions,
)
from app.services.analytics_scope import (
    AnalyticsScope,
    ScopePolicy,
    analytics_scope,
    catalogue_suite_expr,
    catalogue_suite_sql,
    release_filter_sql,
    scoped_text,
    suite_keys,
)
from app.services.case_last_run_service import last_runs
from app.services.metrics_service import PASS_RATE_BASIS_UNIQUE_TESTS
from app.services import suite_membership_cutover as suite_cutover
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services.test_strategy_history_service import approval_sentence, strategies_read, version_sentence

logger = structlog.get_logger(__name__)

router = APIRouter()


def _check_excel_deps() -> None:
    """Verify openpyxl is available — raises 501 with clear message if not."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="Excel export is not available — the 'openpyxl' package is not installed. Run: pip install openpyxl",
        )


def _check_word_deps() -> None:
    """Verify python-docx is available."""
    try:
        import docx  # noqa: F401
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="Word export is not available — the 'python-docx' package is not installed. Run: pip install python-docx",
        )


def _check_pdf_deps() -> None:
    """Verify reportlab is available."""
    try:
        import reportlab  # noqa: F401
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="PDF export is not available — the 'reportlab' package is not installed. Run: pip install reportlab",
        )


# ── Excel export: test cases ──────────────────────────────────────────────────

#: TM-2 E4: above this many cases the export runs in the background (``routers/test_case_export_jobs.py``).
_DIRECT_CASES_MAX = export_job_vocab.DIRECT_MAX_ROWS[export_job_vocab.KIND_CASES]


def _refuse_too_many_cases(read: int) -> None:
    """422 ``export_too_large`` when the statement, limited to one row past the cap, returned that row."""
    if read > _DIRECT_CASES_MAX:
        raise HTTPException(status_code=422, detail=export_job_vocab.too_large(
            "export_too_large", export_job_vocab.KIND_CASES, None, _DIRECT_CASES_MAX,
        ))


@router.get("/cases/export/excel")
async def export_test_cases_excel(
    project_id: Optional[uuid.UUID] = None,
    # W13 TCL-01: the list's filters, so the workbook holds what the page shows.
    status: Optional[List[str]] = Query(None),
    test_type: Optional[List[str]] = Query(None),
    priority: Optional[List[str]] = Query(None),
    search: Optional[str] = None,
    owner: Optional[str] = None,
    automation: Optional[str] = None,
    requirement: Optional[str] = None,
    folder: Optional[str] = None,
    subfolders: bool = True,
    custom_field: Optional[List[str]] = Query(None),
    suite_name: Optional[str] = None,
    ai_generated: Optional[bool] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export test cases to an Excel (.xlsx) file.

    Honours the case list's filters (``status`` / ``test_type`` / ``priority``
    repeatable, ``owner``, ``automation``, ``requirement``, ``folder``,
    ``suite_name``, ``ai_generated``, the list's search) and keeps its own
    default of every status. Columns 1-18 are unchanged;
    ``ID``, ``Suite`` and ``Description`` are appended as 19-21 (an import
    reads them back; prepending would renumber the pinned columns).

    Holds at most 10,000 cases: more is ``422`` ``export_too_large`` (TM-2 E4;
    ``POST /case-exports/cases`` exports them in the background).
    """
    # A direct Python call (the export tests) leaves the Query(None) defaults.
    status = status if isinstance(status, list) else None
    test_type = test_type if isinstance(test_type, list) else None
    priority = priority if isinstance(priority, list) else None
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely. See the backend.project-scope-guard-placement
    # gate — this is the third recurrence of the class.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415
    from app.services.test_management_service import (  # noqa: PLC0415
        apply_case_list_filters,
        managed_case_search_clause,
        parse_case_list_filters,
    )

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return Response(content=b"", media_type="application/octet-stream")
    filters, _single = await parse_case_list_filters(
        db, current_user, project_id=project_id, status=status, test_type=test_type,
        priority=priority, owner=owner, automation=automation, requirement=requirement,
        folder=folder, subfolders=subfolders, custom_field=custom_field,
        suite_name=suite_name, ai_generated=ai_generated,
    )
    _check_excel_deps()
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    # Explicitly select only the columns we need — avoids breaking if a new
    # column (e.g. suite_name from migration 0013) hasn't been applied yet.
    stmt = select(
        ManagedTestCase.title,
        ManagedTestCase.status,
        ManagedTestCase.test_type,
        ManagedTestCase.priority,
        ManagedTestCase.severity,
        ManagedTestCase.feature_area,
        ManagedTestCase.objective,
        ManagedTestCase.preconditions,
        ManagedTestCase.expected_result,
        ManagedTestCase.is_automated,
        ManagedTestCase.automation_status,
        ManagedTestCase.ai_generated,
        ManagedTestCase.ai_quality_score,
        ManagedTestCase.tags,
        ManagedTestCase.steps,
        ManagedTestCase.version,
        ManagedTestCase.created_at,
        # Columns 19-21 (W13 TCL-04 reads them back on import).
        ManagedTestCase.id,
        ManagedTestCase.suite_name,
        ManagedTestCase.description,
    ).order_by(ManagedTestCase.created_at.desc())
    if project_id:
        stmt = stmt.where(ManagedTestCase.project_id == project_id)
    # The list's rule (status IN, type IN, priority IN, owner, automation,
    # requirement, folder, suite, AI); no default status exclusion: the export
    # lists every status.
    stmt = apply_case_list_filters(stmt, filters)
    if search:
        # The list's search (HON-07 + the requirement term), not the title alone.
        stmt = stmt.where(managed_case_search_clause(search, requirements=True))

    # TM-2 E4: a direct export holds at most DIRECT_MAX_ROWS cases; one row past it is read to know.
    cases = (await db.execute(stmt.limit(_DIRECT_CASES_MAX + 1))).all()
    _refuse_too_many_cases(len(cases))
    ran = await last_runs(db, [case.id for case in cases])
    logger.info("exporting_test_cases_excel", count=len(cases), project_id=str(project_id) if project_id else None)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Test Cases"

    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)

    headers = [
        "Title", "Status", "Type", "Priority", "Severity",
        "Feature Area", "Objective", "Preconditions", "Steps", "Expected Result",
        "Automated", "Automation Status", "AI Generated", "AI Quality Score",
        "Last Execution Status", "Tags", "Version", "Created At",
        # Appended, never prepended: the column-numbered export tests and any
        # sheet built on 1-18 keep their numbers.
        *EXPORT_APPENDED_HEADERS,
    ]

    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    ws.row_dimensions[1].height = 20

    for row_idx, tc in enumerate(cases, start=2):
        steps_text = ""
        if tc.steps:
            steps_text = "; ".join(
                f"Step {s.get('step_number', i+1)}: {s.get('action', '')}"
                for i, s in enumerate(tc.steps)
            )
        tags_text = ", ".join(tc.tags) if tc.tags else ""

        ws.cell(row=row_idx, column=1, value=_excel_text(tc.title))
        ws.cell(row=row_idx, column=2, value=_excel_text(tc.status))
        ws.cell(row=row_idx, column=3, value=_excel_text(tc.test_type))
        ws.cell(row=row_idx, column=4, value=_excel_text(tc.priority))
        ws.cell(row=row_idx, column=5, value=_excel_text(tc.severity))
        ws.cell(row=row_idx, column=6, value=_excel_text(tc.feature_area or ""))
        ws.cell(row=row_idx, column=7, value=_excel_text(tc.objective or ""))
        ws.cell(row=row_idx, column=8, value=_excel_text(tc.preconditions or ""))
        ws.cell(row=row_idx, column=9, value=_excel_text(steps_text))
        ws.cell(row=row_idx, column=10, value=_excel_text(tc.expected_result or ""))
        ws.cell(row=row_idx, column=11, value="Yes" if tc.is_automated else "No")
        ws.cell(row=row_idx, column=12, value=_excel_text(tc.automation_status))
        ws.cell(row=row_idx, column=13, value="Yes" if tc.ai_generated else "No")
        ws.cell(row=row_idx, column=14, value=tc.ai_quality_score)
        ws.cell(row=row_idx, column=15, value=ran[tc.id].status if tc.id in ran else "")
        ws.cell(row=row_idx, column=16, value=_excel_text(tags_text))
        ws.cell(row=row_idx, column=17, value=tc.version)
        ws.cell(row=row_idx, column=18, value=tc.created_at.strftime("%Y-%m-%d") if tc.created_at else "")
        # getattr: a hand-built row (the export tests' SimpleNamespace) may not carry them.
        case_id = getattr(tc, "id", None)
        ws.cell(row=row_idx, column=19, value=_excel_text(str(case_id) if case_id else ""))
        ws.cell(row=row_idx, column=20, value=_excel_text(getattr(tc, "suite_name", None) or ""))
        ws.cell(row=row_idx, column=21, value=_excel_text(getattr(tc, "description", None) or ""))

    # Auto-fit column widths
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 50)

    buf = io.BytesIO()
    wb.save(buf)

    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=test-cases.xlsx"},
    )


# ── Lossless (v2) export: Excel, CSV, JSON (TM-2 E1) ─────────────────────────

@router.get("/cases/export/v2")
async def export_test_cases_v2(
    format: str = Query("xlsx-v2"),
    project_id: Optional[uuid.UUID] = None,
    status: Optional[List[str]] = Query(None),
    test_type: Optional[List[str]] = Query(None),
    priority: Optional[List[str]] = Query(None),
    search: Optional[str] = None,
    owner: Optional[str] = None,
    automation: Optional[str] = None,
    requirement: Optional[str] = None,
    folder: Optional[str] = None,
    subfolders: bool = True,
    custom_field: Optional[List[str]] = Query(None),
    suite_name: Optional[str] = None,
    ai_generated: Optional[bool] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export test cases without losing step detail: ``format`` is ``xlsx-v2``, ``csv`` or ``json``.

    The same rows and filters as ``/cases/export/excel``. Columns 1-21 are that
    workbook's; ``Test Data``, ``Steps JSON`` (every step's action AND expected
    result), ``Parameters JSON`` (a masked value is never written), ``Owner``
    (a username) and ``External Ref`` follow. The import reads them all back.
    The requirements, the folder and the project's own fields come last, while
    the project has them on. The workbook has a second sheet with one step per
    row, to read.

    Holds at most 10,000 cases: more is ``422`` ``export_too_large`` (TM-2 E4;
    ``POST /case-exports/cases`` exports them in the background).
    """
    from app.core.test_library_vocab import EXPORT_V2_FORMAT_INVALID, EXPORT_V2_FORMATS  # noqa: PLC0415
    from app.services import test_case_export_service as export_service  # noqa: PLC0415
    from app.services.requirement_traceability_service import traceability_enabled  # noqa: PLC0415
    from app.services.test_case_field_service import active_fields  # noqa: PLC0415
    from app.services.test_case_folder_service import folders_enabled  # noqa: PLC0415
    from app.services.test_management_service import (  # noqa: PLC0415
        apply_case_list_filters,
        managed_case_search_clause,
        parse_case_list_filters,
    )

    status = status if isinstance(status, list) else None
    test_type = test_type if isinstance(test_type, list) else None
    priority = priority if isinstance(priority, list) else None
    fmt = format.strip().lower() if isinstance(format, str) else "xlsx-v2"
    # The project-scope check comes first, as on the v1 export (F-042).
    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if fmt not in EXPORT_V2_FORMATS:
        raise HTTPException(status_code=422, detail=EXPORT_V2_FORMAT_INVALID)
    if scoped_project_id is None and allowed is not None:
        return Response(content=b"", media_type="application/octet-stream")
    filters, _single = await parse_case_list_filters(
        db, current_user, project_id=project_id, status=status, test_type=test_type,
        priority=priority, owner=owner, automation=automation, requirement=requirement,
        folder=folder, subfolders=subfolders, custom_field=custom_field,
        suite_name=suite_name, ai_generated=ai_generated,
    )
    if fmt == "xlsx-v2":
        _check_excel_deps()
    stmt = export_service.case_export_statement()
    if project_id:
        stmt = stmt.where(ManagedTestCase.project_id == project_id)
    stmt = apply_case_list_filters(stmt, filters)
    if search:
        stmt = stmt.where(managed_case_search_clause(search, requirements=True))
    found = (await db.execute(stmt.limit(_DIRECT_CASES_MAX + 1))).all()
    _refuse_too_many_cases(len(found))
    records = await export_service.case_records(
        db, found, folders=await folders_enabled(db, project_id=project_id, user=current_user),
        fields=await active_fields(db, project_id, current_user),
        requirements=await traceability_enabled(db, project_id=project_id, user=current_user),
    )
    logger.info("exporting_test_cases_v2", count=len(records), format=fmt,
                project_id=str(project_id) if project_id else None)
    return Response(
        content=export_service.render(fmt, records, project_id=project_id),
        media_type=export_service.MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f"attachment; filename={export_service.FILE_NAMES[fmt]}"},
    )


# ── Word/PDF export helpers ───────────────────────────────────────────────────

# XML 1.0 permits only tab, newline, and carriage return out of the C0 control
# range; every other control byte is forbidden. python-docx (via lxml) and
# openpyxl both reject them outright — a single stray control character in
# stored plan/case/strategy text (a bad import, mangled AI output) turned an
# authorized Word or Excel export into a 500. That is the same "malformed
# stored metadata must not break the download the reader believes" class
# already hardened for the PDF exporters; drop the offending bytes so the
# document still renders. Tab/newline/CR are legal and preserved.
_XML_INVALID_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _strip_control_chars(text: str) -> str:
    return _XML_INVALID_CONTROL_CHARS.sub("", text)


def _excel_text(value: str) -> str:
    """Force formula-looking stored text to remain inert workbook data, and
    drop XML-invalid control characters openpyxl rejects outright."""
    value = _strip_control_chars(value)
    if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _safe(value) -> str:
    if value is None:
        return ""
    return _strip_control_chars(str(value))


def _list_to_str(items) -> str:
    if not items:
        return ""
    if isinstance(items, list):
        return "\n".join(f"• {str(i)}" for i in items)
    return str(items)


def _pdf_text(value) -> str:
    """Escape free text before passing it to reportlab Paragraph."""
    return html.escape(_safe(value)).replace("\n", "<br/>")


def _normalize_list(value) -> list:
    """Best-effort normalization for AI-generated JSON fields."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return [value]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
            if isinstance(parsed, dict):
                return [parsed]
        except (json.JSONDecodeError, ValueError):
            pass
        lines = [line.strip("-* \t") for line in raw.splitlines() if line.strip()]
        return lines or [raw]
    return [value]


def _normalize_dict_list(value) -> list[dict]:
    normalized: list[dict] = []
    for item in _normalize_list(value):
        if isinstance(item, dict):
            normalized.append(item)
        else:
            normalized.append({"value": item})
    return normalized


# ── Word export: test plan ────────────────────────────────────────────────────

@router.get("/plans/{plan_id}/export/word")
async def export_test_plan_word(
    plan_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export a test plan to a Word (.docx) document."""
    _check_word_deps()
    from docx import Document
    from docx.shared import RGBColor

    plan = (await db.execute(select(TestPlan).where(TestPlan.id == plan_id))).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")
    # Fetched by primary key alone, behind nothing but an authenticated
    # session -- so this export was a cross-tenant IDOR that rendered the
    # whole document (every case title, step and expected result) into a
    # downloadable file. ``require_plan_access`` in test_management_shared
    # exists for exactly this class and says so; the plans router applies
    # it to all seven of its routes, this module applied it to none.
    await resolve_project_scope(db, current_user, str(plan.project_id))

    items_result = await db.execute(
        select(TestPlanItem, ManagedTestCase)
        .join(ManagedTestCase, TestPlanItem.test_case_id == ManagedTestCase.id)
        .where(TestPlanItem.plan_id == plan_id)
        .order_by(TestPlanItem.order_index)
    )
    items = items_result.all()

    logger.info("exporting_plan_word", plan_id=str(plan_id), item_count=len(items))

    doc = Document()

    # Title
    title = doc.add_heading(_safe(plan.name), level=0)
    title.runs[0].font.color.rgb = RGBColor(0x1E, 0x40, 0xAF)

    doc.add_paragraph(f"Status: {_safe(plan.status)}")
    if plan.description:
        doc.add_paragraph(_safe(plan.description))
    if plan.objective:
        doc.add_heading("Objective", level=2)
        doc.add_paragraph(_safe(plan.objective))

    # Schedule
    if plan.planned_start_date or plan.planned_end_date:
        doc.add_heading("Schedule", level=2)
        sched_para = doc.add_paragraph()
        if plan.planned_start_date:
            sched_para.add_run(f"Planned Start: {plan.planned_start_date.strftime('%Y-%m-%d')}  ")
        if plan.planned_end_date:
            sched_para.add_run(f"Planned End: {plan.planned_end_date.strftime('%Y-%m-%d')}")

    # Summary
    doc.add_heading("Summary", level=2)
    summary = doc.add_paragraph()
    summary.add_run(f"Total Cases: {plan.total_cases}   ")
    summary.add_run(f"Executed: {plan.executed_cases}   ")
    summary.add_run(f"Passed: {plan.passed_cases}   ")
    summary.add_run(f"Failed: {plan.failed_cases}   ")
    summary.add_run(f"Blocked: {plan.blocked_cases}")

    # Test cases table
    if items:
        doc.add_heading("Test Cases", level=2)
        table = doc.add_table(rows=1, cols=6)
        table.style = "Light Shading"
        hdr = table.rows[0].cells
        for i, txt in enumerate(["#", "Title", "Priority", "Type", "Status", "Execution Status"]):
            hdr[i].text = txt
            hdr[i].paragraphs[0].runs[0].bold = True

        for idx, (item, tc) in enumerate(items, start=1):
            row_cells = table.add_row().cells
            row_cells[0].text = str(idx)
            row_cells[1].text = _safe(tc.title)
            row_cells[2].text = _safe(item.priority_override or tc.priority)
            row_cells[3].text = _safe(tc.test_type)
            row_cells[4].text = _safe(tc.status)
            row_cells[5].text = _safe(item.execution_status)

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=test-plan-{plan_id}.docx"},
    )


# ── PDF export: test plan ─────────────────────────────────────────────────────

@router.get("/plans/{plan_id}/export/pdf")
async def export_test_plan_pdf(
    plan_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export a test plan to a PDF document."""
    _check_pdf_deps()
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    plan = (await db.execute(select(TestPlan).where(TestPlan.id == plan_id))).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")
    # Fetched by primary key alone, behind nothing but an authenticated
    # session -- so this export was a cross-tenant IDOR that rendered the
    # whole document (every case title, step and expected result) into a
    # downloadable file. ``require_plan_access`` in test_management_shared
    # exists for exactly this class and says so; the plans router applies
    # it to all seven of its routes, this module applied it to none.
    await resolve_project_scope(db, current_user, str(plan.project_id))

    items_result = await db.execute(
        select(TestPlanItem, ManagedTestCase)
        .join(ManagedTestCase, TestPlanItem.test_case_id == ManagedTestCase.id)
        .where(TestPlanItem.plan_id == plan_id)
        .order_by(TestPlanItem.order_index)
    )
    items = items_result.all()

    logger.info("exporting_plan_pdf", plan_id=str(plan_id), item_count=len(items))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=20*mm, bottomMargin=20*mm)
    styles = getSampleStyleSheet()

    heading_style = ParagraphStyle("Heading1", parent=styles["Heading1"], textColor=colors.HexColor("#1E40AF"), spaceAfter=6)
    heading2_style = ParagraphStyle("Heading2", parent=styles["Heading2"], textColor=colors.HexColor("#1E3A5F"), spaceAfter=4)
    body_style = styles["Normal"]

    story = [
        Paragraph(_pdf_text(plan.name), heading_style),
        Paragraph(
            _pdf_text(
                f"Status: {_safe(plan.status)} | Total Cases: {plan.total_cases}"
            ),
            body_style,
        ),
        Spacer(1, 6*mm),
    ]

    if plan.description:
        story += [
            Paragraph("Description", heading2_style),
            Paragraph(_pdf_text(plan.description), body_style),
            Spacer(1, 4*mm),
        ]

    if plan.objective:
        story += [
            Paragraph("Objective", heading2_style),
            Paragraph(_pdf_text(plan.objective), body_style),
            Spacer(1, 4*mm),
        ]

    # Execution summary
    story += [
        Paragraph("Execution Summary", heading2_style),
        Paragraph(
            f"Executed: {plan.executed_cases} / {plan.total_cases} | "
            f"Passed: {plan.passed_cases} | Failed: {plan.failed_cases} | Blocked: {plan.blocked_cases}",
            body_style,
        ),
        Spacer(1, 6*mm),
    ]

    if items:
        story.append(Paragraph("Test Cases", heading2_style))
        table_data = [["#", "Title", "Priority", "Type", "Exec Status"]]
        for idx, (item, tc) in enumerate(items, start=1):
            table_data.append([
                str(idx),
                (_safe(tc.title)[:60] + "…") if len(_safe(tc.title)) > 60 else _safe(tc.title),
                _safe(item.priority_override or tc.priority),
                _safe(tc.test_type),
                _safe(item.execution_status),
            ])

        tbl = Table(table_data, colWidths=[10*mm, 85*mm, 25*mm, 25*mm, 30*mm])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A5F")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(tbl)

    doc.build(story)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=test-plan-{plan_id}.pdf"},
    )


async def _signature_lines(db: AsyncSession, strategy: TestStrategy) -> list[str]:
    """The electronic signatures on the strategy's approvals, newest first (TM-4 A5)."""
    rows = await signatures.signature_rows(db, signature_vocab.STRATEGY, [strategy.id])
    return [signatures.sentence(row) for row in rows]


# ── Word export: test strategy ────────────────────────────────────────────────

@router.get("/strategies/{strategy_id}/export/word")
async def export_test_strategy_word(
    strategy_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export a test strategy to a Word (.docx) document."""
    _check_word_deps()
    from docx import Document
    from docx.shared import RGBColor

    strategy = (await db.execute(select(TestStrategy).where(TestStrategy.id == strategy_id))).scalar_one_or_none()
    if not strategy:
        raise HTTPException(status_code=404, detail="Test strategy not found")
    # Fetched by primary key alone, behind nothing but an authenticated
    # session -- so this export was a cross-tenant IDOR that rendered the
    # whole document (every case title, step and expected result) into a
    # downloadable file. ``require_plan_access`` in test_management_shared
    # exists for exactly this class and says so; the plans router applies
    # it to all seven of its routes, this module applied it to none.
    await resolve_project_scope(db, current_user, str(strategy.project_id))

    logger.info("exporting_strategy_word", strategy_id=str(strategy_id))

    doc = Document()
    title = doc.add_heading(_safe(strategy.name), level=0)
    title.runs[0].font.color.rgb = RGBColor(0x1E, 0x40, 0xAF)
    # TM-3 V2: the version number, its display name, and which version is approved.
    approval = (await strategies_read(db, [strategy]))[strategy.id]
    doc.add_paragraph(_safe(version_sentence(strategy)))
    doc.add_paragraph(_safe(approval_sentence(strategy, approval)))
    for line in await _signature_lines(db, strategy):
        doc.add_paragraph(_safe(line))

    sections = [
        ("Objective", strategy.objective),
        ("Scope", strategy.scope),
        ("Out of Scope", strategy.out_of_scope),
        ("Test Approach", strategy.test_approach),
        ("Automation Approach", strategy.automation_approach),
        ("Defect Management", strategy.defect_management),
    ]
    for heading, content in sections:
        if content:
            doc.add_heading(heading, level=2)
            doc.add_paragraph(_safe(content))

    entry_criteria = _normalize_list(strategy.entry_criteria)
    if entry_criteria:
        doc.add_heading("Entry Criteria", level=2)
        for criterion in entry_criteria:
            doc.add_paragraph(_safe(criterion), style="List Bullet")

    exit_criteria = _normalize_list(strategy.exit_criteria)
    if exit_criteria:
        doc.add_heading("Exit Criteria", level=2)
        for criterion in exit_criteria:
            doc.add_paragraph(_safe(criterion), style="List Bullet")

    test_types = _normalize_dict_list(strategy.test_types)
    if test_types:
        doc.add_heading("Test Types", level=2)
        table = doc.add_table(rows=1, cols=4)
        table.style = "Light Shading"
        hdr = table.rows[0].cells
        for i, txt in enumerate(["Type", "Priority", "Tools", "Coverage Target"]):
            hdr[i].text = txt
            hdr[i].paragraphs[0].runs[0].bold = True
        for tt in test_types:
            row_cells = table.add_row().cells
            row_cells[0].text = _safe(tt.get("type") or tt.get("value"))
            row_cells[1].text = _safe(tt.get("priority"))
            row_cells[2].text = _safe(tt.get("tools"))
            coverage_target = tt.get("coverage_target_pct", "")
            row_cells[3].text = f"{coverage_target}%" if coverage_target not in ("", None) else ""

    risk_assessment = _normalize_dict_list(strategy.risk_assessment)
    if risk_assessment:
        doc.add_heading("Risk Assessment", level=2)
        table = doc.add_table(rows=1, cols=4)
        table.style = "Light Shading"
        hdr = table.rows[0].cells
        for i, txt in enumerate(["Risk", "Likelihood", "Impact", "Mitigation"]):
            hdr[i].text = txt
            hdr[i].paragraphs[0].runs[0].bold = True
        for risk in risk_assessment:
            row_cells = table.add_row().cells
            row_cells[0].text = _safe(risk.get("risk") or risk.get("value"))
            row_cells[1].text = _safe(risk.get("likelihood"))
            row_cells[2].text = _safe(risk.get("impact"))
            row_cells[3].text = _safe(risk.get("mitigation"))

    environments = _normalize_dict_list(strategy.environments)
    if environments:
        doc.add_heading("Environments", level=2)
        for env in environments:
            if "name" in env or "type" in env or "purpose" in env:
                doc.add_paragraph(
                    f"{_safe(env.get('name'))} ({_safe(env.get('type'))}) - {_safe(env.get('purpose'))}",
                    style="List Bullet",
                )
            else:
                doc.add_paragraph(_safe(env.get("value")), style="List Bullet")

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=test-strategy-{strategy_id}.docx"},
    )


# ── PDF export: test strategy ─────────────────────────────────────────────────

@router.get("/strategies/{strategy_id}/export/pdf")
async def export_test_strategy_pdf(
    strategy_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Export a test strategy to a PDF document."""
    _check_pdf_deps()
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    strategy = (await db.execute(select(TestStrategy).where(TestStrategy.id == strategy_id))).scalar_one_or_none()
    if not strategy:
        raise HTTPException(status_code=404, detail="Test strategy not found")
    # Fetched by primary key alone, behind nothing but an authenticated
    # session -- so this export was a cross-tenant IDOR that rendered the
    # whole document (every case title, step and expected result) into a
    # downloadable file. ``require_plan_access`` in test_management_shared
    # exists for exactly this class and says so; the plans router applies
    # it to all seven of its routes, this module applied it to none.
    await resolve_project_scope(db, current_user, str(strategy.project_id))

    logger.info("exporting_strategy_pdf", strategy_id=str(strategy_id))

    buf = io.BytesIO()
    doc_pdf = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=20*mm, bottomMargin=20*mm)
    styles = getSampleStyleSheet()
    heading1 = ParagraphStyle("H1", parent=styles["Heading1"], textColor=colors.HexColor("#1E40AF"), spaceAfter=6)
    heading2 = ParagraphStyle("H2", parent=styles["Heading2"], textColor=colors.HexColor("#1E3A5F"), spaceAfter=4)
    body = styles["Normal"]

    approval = (await strategies_read(db, [strategy]))[strategy.id]
    story = [
        Paragraph(_pdf_text(strategy.name), heading1),
        Paragraph(_pdf_text(version_sentence(strategy)), body),
        Paragraph(_pdf_text(approval_sentence(strategy, approval)), body),
        *(Paragraph(_pdf_text(line), body) for line in await _signature_lines(db, strategy)),
        Spacer(1, 6*mm),
    ]

    text_sections = [
        ("Objective", strategy.objective),
        ("Scope", strategy.scope),
        ("Out of Scope", strategy.out_of_scope),
        ("Test Approach", strategy.test_approach),
        ("Automation Approach", strategy.automation_approach),
        ("Defect Management", strategy.defect_management),
    ]
    for heading, content in text_sections:
        if content:
            story += [Paragraph(_pdf_text(heading), heading2), Paragraph(_pdf_text(content), body), Spacer(1, 4*mm)]

    entry_criteria = _normalize_list(strategy.entry_criteria)
    if entry_criteria:
        story.append(Paragraph("Entry Criteria", heading2))
        for c in entry_criteria:
            story.append(Paragraph(_pdf_text(f"• {c}"), body))
        story.append(Spacer(1, 4*mm))

    exit_criteria = _normalize_list(strategy.exit_criteria)
    if exit_criteria:
        story.append(Paragraph("Exit Criteria", heading2))
        for c in exit_criteria:
            story.append(Paragraph(_pdf_text(f"• {c}"), body))
        story.append(Spacer(1, 4*mm))

    risk_assessment = _normalize_dict_list(strategy.risk_assessment)
    if risk_assessment:
        story.append(Paragraph("Risk Assessment", heading2))
        risk_data = [["Risk", "Likelihood", "Impact", "Mitigation"]]
        for risk in risk_assessment:
            risk_data.append([
                _safe(risk.get("risk") or risk.get("value")),
                _safe(risk.get("likelihood")),
                _safe(risk.get("impact")),
                _safe(risk.get("mitigation")),
            ])
        tbl = Table(risk_data, colWidths=[50*mm, 25*mm, 25*mm, 60*mm])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A5F")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story += [tbl, Spacer(1, 4*mm)]

    doc_pdf.build(story)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=test-strategy-{strategy_id}.pdf"},
    )


# ── Test Suites: list suites and their test cases ─────────────────────────────

#: VIZ-202: the catalogue's scope. It has no window (lifetime counts, declared
#: in ``meta.ignored_filters``); ``release_id`` keeps the runs of those
#: releases, ``suite_name`` keeps those suites.
_SUITES_SCOPE = ScopePolicy(default_days=None)
#: The trend's suite is its path segment, so the query-string suite filter is
#: not declared; one sent anyway is reported in ``meta.ignored_filters``.
_SUITE_TREND_SCOPE = ScopePolicy(default_days=30, max_days=365, suites=False)


def order_suites(suites):
    """Largest suite first; suites of the SAME size by name.

    The rows arrive in whatever order Postgres returned them, which is not
    guaranteed without an ORDER BY. Sorting on the size alone left tied
    suites in that order, so they could swap places between two loads of the
    same page, and CI's parity golden failed at random (PR #165,
    2026-09-24). The name makes the order total.
    """
    return sorted(suites, key=lambda s: (-s["test_count"], s["suite_name"] or ""))


@router.get("/suites")
@analytics_error_contract
async def list_test_suites_in_scope(
    response: Response,
    scope: AnalyticsScope = Depends(analytics_scope(_SUITES_SCOPE)),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Return test suites grouped by suite_name, combining automation test_cases
    (from ingested runs) and manually authored managed_test_cases.

    ``release_id`` / ``suite_name`` repeat (OR within each). A release keeps
    the suites and counts of runs in those releases (manual cases, which never
    ran in a release, are then left out); a suite name keeps those suites
    (trimmed, case-insensitive). The body stays a JSON list, so a bounded
    summary of the analytics envelope (ids and counts, no names, <= 2 KB;
    ``analytics_meta.header_summary``) travels in the ``X-Analytics-Meta``
    header (VIZ-204).
    """
    rows = await list_test_suites(
        project_id=scope.project_id, db=db, current_user=current_user,
        release_id=scope.release_arg, suite_name=scope.suite_arg,
    )
    if scope.project_id is None and scope.allowed_project_ids is not None:
        meta = await build_meta(
            db, nothing_applied(scope), measured=False,
            reason="The suite catalogue is per project: select a project.",
        )
    else:
        meta = await build_meta(
            db, scope, pass_rate_basis=PASS_RATE_BASIS_UNIQUE_TESTS, measured=True,
        )
    response.headers[META_HEADER] = meta_header(meta)
    return rows


async def list_test_suites(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    release_id: Any = None,
    suite_name: Any = None,
):
    """
    Return test suites grouped by suite_name, combining automation test_cases
    (from ingested runs) and manually authored managed_test_cases.

    The body of ``GET /suites`` (``list_test_suites_in_scope`` resolves the
    scope and adds the envelope). ``release_id`` / ``suite_name`` default to
    no filter, so a direct caller gets the unscoped catalogue as before.
    """
    from app.core.deps import get_accessible_project_ids
    accessible = await get_accessible_project_ids(db, current_user)
    if project_id is not None:
        # Verify access to the explicitly-requested project. Previously a
        # provided project_id skipped the accessible-projects gate (only the
        # no-project_id path was guarded), letting any authenticated user read
        # another tenant's suite catalog via ?project_id=<foreign-uuid>.
        if accessible is not None and project_id not in accessible:
            raise HTTPException(
                status_code=403, detail="You do not have access to this project"
            )
    elif accessible is not None:
        # Non-admin, all-projects view: this query path has no accessible-set
        # fan-out, so return empty rather than an unfiltered cross-tenant list.
        return []
    from sqlalchemy import text as sa_text

    # Automation test cases — catalog view, not execution view.
    #
    # Bug history: the prior implementation counted ``COUNT(*)`` over the
    # join of ``test_cases × test_runs``. ``test_cases`` has one row per
    # (logical test, run), so a suite of 10 unique tests run 3 times
    # surfaced as ``test_count=30`` and ``passed_count=27`` — the page
    # label "test suites" implies unique tests, not per-execution counts.
    # Fix: use ``DISTINCT ON (test_fingerprint)`` ordered by
    # ``tr.created_at DESC`` so each logical test contributes exactly
    # one row (its most recent execution). ``passed_count`` /
    # ``failed_count`` then read as "of the N unique tests in this
    # suite, how many last ran green/red" — which is the snapshot the
    # Test Management page actually wants.
    #
    # ``last_run_id`` is the latest run that carried one of the suite's
    # own tests -- used by the per-suite review action to target the
    # most recent run of the suite.
    auto_where = "AND tr.project_id = :project_id" if project_id else ""
    auto_params: dict = {"project_id": project_id} if project_id else {}
    # VIZ-202: the release narrows every automation source to its runs --
    # the snapshot, the last run id and the no-rows fallback alike. Appended
    # only when asked, so the unfiltered statements are unchanged.
    release_where = release_filter_sql(auto_params, release_id)
    auto_where = f"{auto_where} {release_where}".strip() if release_where else auto_where
    # Each test lands in exactly ONE suite: its EFFECTIVE suite, the shared
    # ``effective_suite_sql()`` every analytics query groups by (the run
    # label for live_stream rows, whose SDKs stamp the class name on each
    # event; the row's own suite otherwise). D-60 / S-E-6 (2026-11-21): the
    # former "Path A / Path B" union filed EVERY test of a run under the
    # run's dominant ``primary_suite_name`` as well, so a multi-suite upload
    # whose dominant suite was checkout listed checkout with the whole
    # run's tests, passes and failures (25 tests for a 10-test suite) --
    # Bug 2026-05-20 again, which /coverage had already fixed. A row with no
    # suite of its own (legacy rows, from before ingestion filled the
    # default suite) still falls to the run label, as Path A filed it and
    # ``compute_suite_history`` counts it, so no test leaves the catalogue.
    effective_suite = catalogue_suite_sql()
    auto_query = scoped_text(f"""
        WITH effective AS (
            SELECT
                {effective_suite} AS suite_name,
                tc.test_fingerprint,
                tc.status,
                tr.id AS run_id,
                tr.created_at AS run_created_at
            FROM test_cases tc
            JOIN test_runs tr ON tc.test_run_id = tr.id
            WHERE tc.test_fingerprint IS NOT NULL
              {auto_where}
        ),
        latest_per_test AS (
            SELECT DISTINCT ON (test_fingerprint, suite_name)
                suite_name,
                test_fingerprint,
                status,
                run_id,
                run_created_at
            FROM effective
            WHERE suite_name IS NOT NULL
            ORDER BY test_fingerprint, suite_name, run_created_at DESC
        )
        SELECT
            suite_name,
            COUNT(*) AS test_count,
            COUNT(*) FILTER (WHERE status = 'PASSED') AS passed_count,
            COUNT(*) FILTER (WHERE status = 'FAILED') AS failed_count,
            MAX(run_created_at) AS last_run_at,
            -- The suite's latest run is the latest of its tests' latest
            -- runs: same attribution as the counts, so it never names a
            -- run in which none of the suite's own tests ran.
            (array_agg(run_id ORDER BY run_created_at DESC, run_id DESC))[1] AS last_run_id
        FROM latest_per_test
        GROUP BY suite_name
    """, auto_params)
    auto_rows = (await db.execute(auto_query, auto_params)).fetchall()

    # Live-stream gap fallback: surface suites that exist in ``test_runs``
    # via ``primary_suite_name`` but whose per-test rows didn't land in
    # ``test_cases``. Without this, a user-reported bug recurs where a
    # suite (e.g. "Realistic TestNG client examples") is visible on /runs
    # and /coverage but invisible on /test-management because the catalog
    # SQL above only reads from test_cases. Same root cause as the
    # live-stream path skipping ingestion_pipeline.finalize_run, which
    # left its suites unlinked — and the same union-fallback pattern used in
    # services/summary_report_service._per_suite_breakdown_window.
    run_aggregate_where = "AND tr.project_id = :project_id" if project_id else ""
    if release_where:
        run_aggregate_where = f"{run_aggregate_where} {release_where}"
    # Pick the latest run per (project, suite_key) inline with
    # ``array_agg(... ORDER BY ...)[1]`` instead of a correlated subquery.
    # The previous shape — ``(SELECT tr3.id ... WHERE tr3.suite_key =
    # tr.primary_suite_name)`` — referenced the raw ungrouped column
    # ``tr.primary_suite_name`` from the outer GROUP BY's expression
    # ``NULLIF(TRIM(tr.primary_suite_name), '')``. Postgres rejected
    # that with ``GroupingError: subquery uses ungrouped column``,
    # and because the failure poisoned the surrounding transaction,
    # every later query in this handler ALSO 500'd with
    # ``InFailedSQLTransactionError`` — including ``list_suite_owners``
    # which is the one users saw fail in the trace.
    run_aggregate_query = scoped_text(f"""
        SELECT
            NULLIF(TRIM(tr.primary_suite_name), '') AS suite_name,
            COALESCE(SUM(tr.total_tests),  0) AS test_count,
            COALESCE(SUM(tr.passed_tests), 0) AS passed_count,
            -- FAILED *or* BROKEN, per the canonical rule. Latent rather
            -- than observed: this fallback only fires for runs carrying no
            -- test_cases rows at all, and no such run on the measured
            -- deployment had a BROKEN result. Same class as the release
            -- metrics fixed alongside this.
            COALESCE(SUM(tr.failed_tests), 0)
              + COALESCE(SUM(tr.broken_tests), 0) AS failed_count,
            MAX(tr.created_at) AS last_run_at,
            (array_agg(tr.id ORDER BY tr.created_at DESC))[1] AS last_run_id
        FROM test_runs tr
        WHERE tr.primary_suite_name IS NOT NULL
          AND TRIM(tr.primary_suite_name) <> ''
          AND NOT EXISTS (
              SELECT 1 FROM test_cases tc2
              WHERE tc2.test_run_id = tr.id
          )
          {run_aggregate_where}
        GROUP BY NULLIF(TRIM(tr.primary_suite_name), '')
        HAVING NULLIF(TRIM(tr.primary_suite_name), '') IS NOT NULL
    """, auto_params)
    # Wrap in a SAVEPOINT so any future SQL failure (older deployment
    # missing a column, dialect quirk, etc.) is isolated from the outer
    # transaction. Without this, a thrown query leaves the session in
    # ``InFailedSQLTransactionError`` for every subsequent statement in
    # the handler. ``db.begin_nested()`` issues ``SAVEPOINT``;
    # SQLAlchemy auto-rollbacks the savepoint on exception. The outer
    # transaction (owned by ``get_db``) stays clean. Reference pattern:
    # ``services/release_linker.py``.
    try:
        async with db.begin_nested():
            run_aggregate_rows = (await db.execute(
                run_aggregate_query, auto_params,
            )).fetchall()
    except Exception as exc:
        logger.warning(
            "test_runs.primary_suite_name fallback failed, skipping",
            error=str(exc),
        )
        run_aggregate_rows = []

    # Manual managed test cases (suite_name added in migration 0013). An
    # authored case is not a run result: it is counted as ``authored_count``
    # only, never in ``test_count`` (the pass-rate denominator) and its
    # creation time is never a "last run" (D-59, 2026-11-21: one new case
    # moved checkout's pass rate from 92.3 to 90.9 and its last run to now).
    manual_where = "AND project_id = :project_id" if project_id else ""
    manual_params: dict = {"project_id": project_id} if project_id else {}
    manual_query = sa_text(f"""
        SELECT
            suite_name,
            COUNT(*) AS authored_count
        FROM managed_test_cases
        WHERE suite_name IS NOT NULL AND suite_name != ''
          AND status NOT IN ('deprecated', 'archived')
          {manual_where}
        GROUP BY suite_name
    """)
    manual_rows: Sequence[Any] = []
    try:
        if release_where:
            # Authored cases never ran in a release: a release-scoped catalogue
            # holds what ran in it, so they are outside it (not dropped).
            pass
        else:
            async with db.begin_nested():
                manual_rows = (await db.execute(manual_query, manual_params)).fetchall()
    except Exception as exc:
        # SAVEPOINT-scoped, see comment on the run_aggregate try-block.
        # Without the savepoint, an error here (e.g. older deployment
        # without the suite_name column) would poison the outer
        # transaction and cascade into a 500 on the next query.
        logger.warning("managed_test_cases.suite_name not available, skipping manual suites", error=str(exc))
        manual_rows = []

    # Merge sources by suite_name. The two run sources (per-test rows, and
    # the run-level fallback for suites without them) give the run
    # statistics; the manual source gives ``authored_count`` alone.
    merged: dict[str, dict] = {}
    for row in auto_rows:
        merged[row.suite_name] = {
            "suite_name": row.suite_name,
            "test_count": row.test_count,
            "authored_count": 0,
            "passed_count": row.passed_count,
            "failed_count": row.failed_count,
            "last_run_at": row.last_run_at,
            "last_run_id": row.last_run_id,
        }
    # Run-aggregate fallback rows. Skip suites already covered by
    # ``auto_rows`` — those have authoritative per-test data and a
    # double-count from the run-level sum would be wrong.
    for row in run_aggregate_rows:
        if not row.suite_name or row.suite_name in merged:
            continue
        merged[row.suite_name] = {
            "suite_name": row.suite_name,
            "test_count": int(row.test_count or 0),
            "authored_count": 0,
            "passed_count": int(row.passed_count or 0),
            "failed_count": int(row.failed_count or 0),
            "last_run_at": row.last_run_at,
            "last_run_id": row.last_run_id,
        }
    for row in manual_rows:
        authored = int(row.authored_count or 0)
        if row.suite_name in merged:
            merged[row.suite_name]["authored_count"] += authored
        else:
            # A manual-only suite: nothing ran, so no test count, no pass
            # rate and no last run (``None``, never the case's created_at).
            merged[row.suite_name] = {
                "suite_name": row.suite_name,
                "test_count": 0,
                "authored_count": authored,
                "passed_count": 0,
                "failed_count": 0,
                "last_run_at": None,
                "last_run_id": None,
            }

    # TCL-07: a first-class suite nobody has reported yet (made on /suites or
    # the Suites tab) is listed at once as an ``empty`` row, so it does not
    # wait for its first ingest. One project, no release filter (a release's
    # catalogue holds what ran in it); the default suite is the catch-all for
    # tests ingested without a name, never "waiting for its first run". A
    # FOURTH statement after the manual one, in its own SAVEPOINT like its
    # siblings: a hand-built session scripted for three answers meets
    # StopAsyncIteration here and the catalogue degrades to today's. Only the
    # ADDED rows carry ``empty`` / ``suite_id`` (aggregated rows are
    # byte-identical: the analytics parity golden compares them key for key).
    if project_id is not None and not release_where:
        try:
            async with db.begin_nested():
                first_class = (await db.execute(
                    select(TestSuite.id, TestSuite.name, TestSuite.created_at)
                    .where(TestSuite.project_id == project_id, TestSuite.is_default.is_(False))
                )).all()
        except Exception as exc:
            logger.warning("first_class_suites_unavailable", error_type=type(exc).__name__)
            first_class = []
        known = {(name or "").strip().lower() for name in merged}
        for first_class_id, first_class_name, _created_at in first_class:
            key = (first_class_name or "").strip().lower()
            if not key or key in known:
                continue
            merged[first_class_name] = {
                "suite_name": first_class_name,
                "test_count": 0,
                "authored_count": 0,
                "passed_count": 0,
                "failed_count": 0,
                "last_run_at": None,
                "last_run_id": None,
                "empty": True,
                "suite_id": str(first_class_id),
            }
            known.add(key)

    wanted = suite_keys(suite_name)
    if wanted:
        # VIZ-202: the requested suites, matched the way every analytics
        # suite filter matches (trimmed, case-insensitive) -- on the bucket
        # names this catalogue already built.
        merged = {
            name: row for name, row in merged.items()
            if (name or "").strip().lower() in wanted
        }

    # Bulk-resolve owners (migration 0076) so each row carries its resolved
    # owner alongside aggregate counts. Falls back to project.manager_user_id.
    owner_map: dict[str, dict] = {}
    if project_id:
        from app.services.suite_review_service import list_suite_owners

        owner_map = await list_suite_owners(
            db, project_id, [s["suite_name"] for s in merged.values()]
        )

    # Cumulative history (run_count + total_passed/failed/skipped/broken)
    # comes from the shared service so every suite-bearing page reads the
    # same shape. The snapshot fields above (test_count, passed_count,
    # failed_count) keep their original "of the unique tests in this suite,
    # how many last ran red/green" semantics — additive, not a replacement.
    from app.services.suite_history_service import compute_suite_history
    history_kwargs = {"release_id": release_id} if release_where else {}
    history_map = await compute_suite_history(
        db,
        project_id=project_id,
        suite_names=[s["suite_name"] for s in merged.values()] or None,
        days=None,
        **history_kwargs,
    )

    result = order_suites(merged.values())
    logger.info("listing_test_suites", count=len(result), project_id=str(project_id) if project_id else None)

    return [
        {
            "suite_name": s["suite_name"],
            # Tests that ran (their latest result counts below) ...
            "test_count": s["test_count"],
            # ... and authored (managed) cases, not Deprecated / Archived:
            # never part of the run statistics (D-59).
            "authored_count": s["authored_count"],
            "passed_count": s["passed_count"],
            "failed_count": s["failed_count"],
            "last_run_at": s["last_run_at"].isoformat() if s["last_run_at"] else None,
            "last_run_id": str(s["last_run_id"]) if s["last_run_id"] else None,
            # None, not 0.0, when no test has a pass or fail result: every
            # latest result skipped (a quarantined suite), or the suite never
            # ran. The suites list drew "0.0 %" beside "0 failing" for one.
            # The denominator is ``test_count``: tests that ran, never
            # authored cases.
            "pass_rate": (
                round(s["passed_count"] / s["test_count"] * 100, 1)
                if s["test_count"] > 0 and (s["passed_count"] + s["failed_count"]) > 0
                else None
            ),
            # Cumulative aggregates (lifetime, all runs).
            "run_count": history_map.get(s["suite_name"], {}).get("run_count", 0),
            "total_executions": history_map.get(s["suite_name"], {}).get("total_tests", 0),
            "total_passed": history_map.get(s["suite_name"], {}).get("passed_count", 0),
            "total_failed": history_map.get(s["suite_name"], {}).get("failed_count", 0),
            "total_skipped": history_map.get(s["suite_name"], {}).get("skipped_count", 0),
            "total_broken": history_map.get(s["suite_name"], {}).get("broken_count", 0),
            "owner_user_id": owner_map.get(s["suite_name"], {}).get("owner_user_id"),
            "owner_email": owner_map.get(s["suite_name"], {}).get("owner_email"),
            "owner_full_name": owner_map.get(s["suite_name"], {}).get("owner_full_name"),
            "owner_is_fallback": owner_map.get(s["suite_name"], {}).get("is_fallback", False),
            # TCL-07: only an added (first-class, never reported) row carries
            # these two keys; an aggregated row has neither (absent = False).
            **({"empty": True, "suite_id": s["suite_id"]} if s.get("empty") else {}),
        }
        for s in result
    ]


@router.get("/suites/{suite_name}/trend")
@analytics_error_contract
async def get_suite_trend_in_scope(
    suite_name: str,
    request: Request,
    scope: AnalyticsScope = Depends(analytics_scope(_SUITE_TREND_SCOPE)),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Per-day trend points for one suite over the time window.

    ``release_id`` repeats (OR) and keeps the runs of those releases. The
    suite is the path segment; a ``suite_name`` query parameter cannot widen
    or narrow it and is reported in ``meta.ignored_filters``.
    """
    body = await get_suite_trend(
        suite_name=suite_name, project_id=scope.project_id, days=scope.window_days,
        db=db, current_user=current_user, release_id=scope.release_arg,
    )
    declared = []
    if "suite" in query_dimensions(request.query_params):
        declared.append(ignored(
            "suite",
            "This trend is for the suite named in the path; the suite_name "
            "query parameter does not change it.",
        ))
    # The suite this route applied is its path segment, so the envelope is
    # built with it applied; the ignored QUERY suite is declared afterwards
    # (declaring it to ``build_meta`` would remove the applied path suite).
    applied = dataclasses.replace(scope, suite_names=(suite_name,))
    if scope.project_id is None and scope.allowed_project_ids is not None:
        meta = await build_meta(
            db, nothing_applied(applied), measured=False,
            reason="A suite trend is per project (suite names collide across projects): select a project.",
        )
    else:
        meta = await build_meta(db, applied)
    meta["ignored_filters"].extend(declared)
    return {**body, "meta": meta}


async def get_suite_trend(
    suite_name: str,
    project_id: Optional[uuid.UUID] = Query(None),
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    release_id: Any = None,
):
    """Per-day trend points for one suite over the time window.

    Returns ``{suite_name, days, points: [{date, run_count, total_tests,
    passed_count, failed_count, skipped_count, broken_count}]}``. Empty
    days are emitted with all-zero counts so the chart x-axis stays
    continuous.

    Powers the trend chart on /coverage/suite and the sparkline on
    /test-management Test Suites. Single source of truth lives in
    ``services/suite_history_service.compute_suite_trend`` so /suites
    /reports/summary can adopt the same shape later.
    """
    from app.core.deps import get_accessible_project_ids
    accessible = await get_accessible_project_ids(db, current_user)
    if project_id is not None:
        # Verify access to the explicitly-requested project — a provided
        # project_id previously skipped the gate (only the no-project_id path
        # was guarded), leaking another tenant's suite trend.
        if accessible is not None and project_id not in accessible:
            raise HTTPException(
                status_code=403, detail="You do not have access to this project"
            )
    elif accessible is not None:
        # Cross-project trend is meaningless — a suite name can collide
        # across projects, so we 200 with an empty trend rather than
        # surface a misleading cross-tenant aggregate.
        return {"suite_name": suite_name, "days": days, "points": []}

    from app.services.suite_history_service import compute_suite_trend
    trend_kwargs = {"release_id": release_id} if release_id is not None else {}
    points = await compute_suite_trend(
        db,
        project_id=project_id,
        suite_name=suite_name,
        days=days,
        **trend_kwargs,
    )
    return {
        "suite_name": suite_name,
        "days": days,
        "points": points,
    }


@router.get("/suites/{suite_name}/cases")
async def get_suite_test_cases(
    suite_name: str,
    project_id: Optional[uuid.UUID] = Query(None),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=500),
    # ``limit`` kept for one release as a back-compat shim: clients on
    # the old single-list shape still passed ``limit=100``. When
    # present and > 0 we honour it as the page size; new callers
    # should send ``page`` + ``size`` instead.
    limit: Optional[int] = Query(None, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Paginated test cases for a suite, merging automation runs +
    managed cases. Returns ``{items, total, page, pages, size}``.

    Each automated test belongs to one suite, as in the suite catalogue.
    An explicit live session label takes precedence. Otherwise the test's
    own suite wins, with the run label as a fallback for missing suites.
    """
    if limit is not None:
        size = limit
    empty_page = {"items": [], "total": 0, "page": page, "pages": 0, "size": size}
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely. See the backend.project-scope-guard-placement
    # gate — this is the third recurrence of the class.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return empty_page
    from sqlalchemy import ARRAY, UUID, DateTime, String, cast, column, func, literal, true, union_all

    from app.models.postgres import TestCase, TestRun

    # Automation test cases — aggregate by fingerprint so each unique test
    # collapses to one row carrying its execution count and most-recent run
    # date. Latest-run row wins for status/duration/class via DISTINCT ON.
    suite = catalogue_suite_expr()
    suite_key = (suite_name or "").strip().lower()
    base = (
        select(
            TestCase.id,
            TestCase.test_fingerprint,
            TestCase.test_name,
            suite.label("suite_name"),
            TestCase.status,
            TestCase.duration_ms,
            TestCase.class_name,
            TestCase.package_name,
            # Carry the run id through to the response so the
            # frontend can deep-link each row to
            # ``/runs/<run_id>/tests/<test_case_id>``.
            TestCase.test_run_id.label("test_run_id"),
            TestRun.project_id,
            TestRun.created_at.label("run_created_at"),
        )
        .join(TestRun, TestCase.test_run_id == TestRun.id)
        .where(func.lower(func.coalesce(suite, "")) == suite_key)
    )
    if project_id:
        base = base.where(TestRun.project_id == project_id)
    base_sq = base.subquery()

    counts_sq = (
        select(
            base_sq.c.test_fingerprint.label("fp"),
            func.count().label("execution_count"),
            func.max(base_sq.c.run_created_at).label("last_execution_at"),
        )
        .group_by(base_sq.c.test_fingerprint)
        .subquery()
    )
    # Total before pagination — counts unique fingerprints in scope.
    auto_total_q = select(func.count()).select_from(
        select(counts_sq.c.fp).subquery()
    )
    auto_total = int((await db.execute(auto_total_q)).scalar() or 0)

    # Manual managed test cases — same case-insensitive trim match as
    # the suites list endpoint so a suite typed as "Smoke" matches a
    # managed-case row stored as " smoke" (trailing space, user typo)
    # without forcing the operator to fix the data.
    manual_keys_q = (
        select(ManagedTestCase.id, ManagedTestCase.created_at)
        .where(func.lower(func.trim(ManagedTestCase.suite_name)) == suite_key)
    )
    if project_id:
        manual_keys_q = manual_keys_q.where(ManagedTestCase.project_id == project_id)
    manual_keys = (await db.execute(manual_keys_q)).all()
    # Of every manual case, not only the page's: the last run decides the page.
    ran = await last_runs(db, [manual.id for manual in manual_keys])

    # One order over both sources, cut to the page once: newest execution
    # first, a manual case that never ran at its creation. Paging each source
    # on its own and trimming the merged rows dropped the trimmed ones. The
    # tests of one run share their time, and PostgreSQL orders equal rows anew
    # for each OFFSET, so (source, key), which no two rows share, decides then.
    manual_sq = (
        func.unnest(
            literal([manual.id for manual in manual_keys], ARRAY(UUID(as_uuid=True))),
            literal(
                [ran[manual.id].executed_at if manual.id in ran else manual.created_at for manual in manual_keys],
                ARRAY(DateTime(timezone=True)),
            ),
        )
        .table_valued(column("id", UUID(as_uuid=True)), column("sort_at", DateTime(timezone=True)))
        .render_derived(name="manual")
    )
    rows_sq = union_all(
        select(
            literal("automation").label("source"),
            counts_sq.c.fp.label("key"),
            counts_sq.c.last_execution_at.label("sort_at"),
            counts_sq.c.execution_count,
        ),
        select(literal("manual"), cast(manual_sq.c.id, String), manual_sq.c.sort_at, literal(0)),
    ).subquery()
    page_rows = (await db.execute(
        select(rows_sq)
        .order_by(rows_sq.c.sort_at.desc().nulls_last(), rows_sq.c.source, rows_sq.c.key)
        .offset((page - 1) * size)
        .limit(size)
    )).all()

    fingerprints = [row.key for row in page_rows if row.source == "automation"]
    latest_q = (
        select(base_sq)
        .where(
            # Named here too: projects with the same test share its fingerprint.
            base_sq.c.project_id == project_id if project_id else true(),
            base_sq.c.test_fingerprint.in_(fingerprints),
        )
        .distinct(base_sq.c.test_fingerprint)
        # Two runs can start at one instant: the id says which one is shown.
        .order_by(base_sq.c.test_fingerprint, base_sq.c.run_created_at.desc(), base_sq.c.id.desc())
    )
    latest = {row.test_fingerprint: row for row in await db.execute(latest_q)} if fingerprints else {}
    manual_ids = [uuid.UUID(row.key) for row in page_rows if row.source == "manual"]
    manual_q = select(ManagedTestCase).where(ManagedTestCase.id.in_(manual_ids))
    manual_cases = {str(case.id): case for case in (await db.execute(manual_q)).scalars().all()} if manual_ids else {}

    result: list[dict[str, Any]] = []
    for entry in page_rows:
        if entry.source == "automation":
            row = latest.get(entry.key)
            if row is None:  # its run was deleted since the page was read
                continue
            last_exec = entry.sort_at
            result.append({
                "id": str(row.id),
                "test_name": row.test_name,
                "suite_name": row.suite_name,
                "status": row.status,
                "duration_ms": row.duration_ms,
                "class_name": row.class_name,
                "package_name": row.package_name,
                "test_run_id": str(row.test_run_id) if row.test_run_id else None,
                "created_at": last_exec.isoformat() if last_exec else None,
                "execution_count": int(entry.execution_count or 0),
                "last_execution_at": last_exec.isoformat() if last_exec else None,
                "source": "automation",
            })
        else:
            manual_tc = manual_cases.get(entry.key)
            if manual_tc is None:
                continue
            last = ran.get(manual_tc.id)
            result.append({
                "id": str(manual_tc.id),
                "test_name": manual_tc.title,
                "suite_name": manual_tc.suite_name,
                "status": last.status if last else manual_tc.status,
                "duration_ms": None,
                "class_name": manual_tc.feature_area,
                "package_name": None,
                "created_at": manual_tc.created_at.isoformat() if manual_tc.created_at else None,
                "execution_count": last.executions if last else 0,
                "last_execution_at": last.executed_at.isoformat() if last else None,
                "source": "manual",
                # W28 TCM-02: ``status`` above prefers the last execution's result,
                # so Link Suite reads the lifecycle state here (approved / active
                # are linked by default; deprecated / archived never).
                "lifecycle_status": manual_tc.status,
            })

    total = auto_total + len(manual_keys)
    pages = -(-total // size) if size > 0 else 0
    return {
        "items": result,
        "total": total,
        "page": page,
        "pages": pages,
        "size": size,
    }


# ── Suite Membership Traceability (TS-5) ──────────────────────────────────────
#
# W25d HYG-04 (the cutover): each handler resolves scope FIRST (unchanged), then
# asks ONE question, ``suite_cutover.legacy_model_active(db)`` (the flag
# ``suite_membership_legacy_writes``, seeded ON). ON → today's legacy query,
# verbatim and inline below; OFF (after the guarded cutover) → the canonical read
# from ``services/suite_membership_cutover.py``, which answers the SAME keys in
# the same order. Paths, parameters, roles and shapes are unchanged.


@router.get("/suites/{suite_name}/membership")
async def get_suite_membership(
    suite_name: str,
    project_id: Optional[uuid.UUID] = Query(None),
    status: Optional[str] = Query(None, pattern="^(active|deleted|needs_review)$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Return current suite membership records from the traceability model."""
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely. See the backend.project-scope-guard-placement
    # gate — this is the third recurrence of the class.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return []
    if not await suite_cutover.legacy_model_active(db):
        return await suite_cutover.canonical_membership(
            db, suite_name=suite_name, project_id=project_id, status=status,
        )
    from app.models.postgres import SuiteMembership

    stmt = select(SuiteMembership).where(SuiteMembership.suite_name == suite_name)
    if project_id:
        stmt = stmt.where(SuiteMembership.project_id == project_id)
    if status:
        stmt = stmt.where(SuiteMembership.status == status)
    else:
        stmt = stmt.where(SuiteMembership.status == "active")
    stmt = stmt.order_by(SuiteMembership.test_name)

    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(m.id),
            "suite_name": m.suite_name,
            "test_fingerprint": m.test_fingerprint,
            "test_name": m.test_name,
            "class_name": m.class_name,
            "source": m.source,
            "status": m.status,
            "review_tag": m.review_tag,
            "last_seen_run_id": str(m.last_seen_run_id) if m.last_seen_run_id else None,
            "first_seen_run_id": str(m.first_seen_run_id) if m.first_seen_run_id else None,
            "managed_test_case_id": str(m.managed_test_case_id) if m.managed_test_case_id else None,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]


@router.get("/suites/{suite_name}/changes")
async def get_suite_changes(
    suite_name: str,
    run_id: Optional[uuid.UUID] = Query(None),
    project_id: Optional[uuid.UUID] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Return suite membership change events, optionally filtered by run."""
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely. See the backend.project-scope-guard-placement
    # gate — this is the third recurrence of the class.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return []
    if not await suite_cutover.legacy_model_active(db):
        return await suite_cutover.canonical_changes(
            db, suite_name=suite_name, project_id=project_id, run_id=run_id, limit=limit,
        )
    from app.models.postgres import SuiteMembershipEvent

    stmt = select(SuiteMembershipEvent).where(SuiteMembershipEvent.suite_name == suite_name)
    if project_id:
        stmt = stmt.where(SuiteMembershipEvent.project_id == project_id)
    if run_id:
        stmt = stmt.where(SuiteMembershipEvent.run_id == run_id)
    stmt = stmt.order_by(SuiteMembershipEvent.created_at.desc()).limit(limit)

    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(e.id),
            "suite_name": e.suite_name,
            "test_fingerprint": e.test_fingerprint,
            "test_name": e.test_name,
            "event_type": e.event_type,
            "run_id": str(e.run_id) if e.run_id else None,
            "old_values": e.old_values,
            "new_values": e.new_values,
            "details": e.details,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rows
    ]


@router.get("/suites/{suite_name}/deleted")
async def get_suite_deleted(
    suite_name: str,
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Return deleted/needs_review members from the <suite>-deleted bucket."""
    from app.models.postgres import SuiteMembership

    # ``project_id`` here is an optional *filter*, not a scope check -- omitting
    # it returned every tenant's rows (test_fingerprint, test_name, class_name,
    # status, review_tag, run ids). Suite names like "api" and "smoke" collide
    # across tenants by construction. Both immediate siblings resolve scope and
    # carry a comment calling this "the third recurrence of the class".
    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return []
    if not await suite_cutover.legacy_model_active(db):
        return await suite_cutover.canonical_deleted(db, suite_name=suite_name, project_id=project_id)

    deleted_bucket = f"{suite_name}-deleted"
    stmt = select(SuiteMembership).where(
        SuiteMembership.suite_name == deleted_bucket,
    )
    if project_id:
        stmt = stmt.where(SuiteMembership.project_id == project_id)
    stmt = stmt.order_by(SuiteMembership.updated_at.desc())

    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(m.id),
            "original_suite": suite_name,
            "test_fingerprint": m.test_fingerprint,
            "test_name": m.test_name,
            "class_name": m.class_name,
            "status": m.status,
            "review_tag": m.review_tag,
            "deleted_at_run_id": str(m.deleted_at_run_id) if m.deleted_at_run_id else None,
            "last_seen_run_id": str(m.last_seen_run_id) if m.last_seen_run_id else None,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
