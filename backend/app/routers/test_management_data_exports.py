"""Test-management data as files (TM-2 E2, E3, E5): version history, a plan's results, requirement links.

Every route checks project access before it reads, records the download in
``settings_audit_log`` (never in the audit trail of the catalogue) and commits
that record before the first byte, so a download that cannot be recorded is
not served. The serializers are in ``services/test_management_data_export.py``.
"""
from __future__ import annotations

import uuid
from typing import Any, List, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_current_active_user,
    require_role,
    resolve_project_scope,
    resolve_release_query_scope,
)
from app.db.postgres import get_db
from app.models.postgres import ManagedTestCase, TestBaseline, TestCaseVersion, TestPlan, TestPlanRun, User, UserRole
from app.routers.test_management_shared import require_baseline_access, require_case_access, require_plan_access
from app.services import download_audit
from app.services import test_management_data_export as data_export
from app.services import test_plan_run_vocab as run_vocab

logger = structlog.get_logger(__name__)

router = APIRouter()

#: The plan results are a spreadsheet first (the story): ``xlsx`` and ``csv`` by path, like ``/export/word``.
PLAN_RESULT_FORMATS: tuple[str, ...] = ("xlsx", "csv")


async def _send(
    db: AsyncSession, table: data_export.Table, fmt: str, *, action: str, project_id: Any, actor: User,
    subject: Optional[str] = None,
) -> Response:
    """Render, record the download (committed before the first byte), answer with the file."""
    body = data_export.render(table, fmt)
    db.add(download_audit.test_data_download_row(
        action=action, project_id=project_id, actor=actor, fmt=fmt, rows=len(table.rows), subject=subject,
    ))
    await db.commit()
    logger.info("test_management_data_exported", kind=table.kind, format=fmt, rows=len(table.rows),
                project_id=str(project_id) if project_id else None)
    return Response(
        content=body,
        media_type=data_export.MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{data_export.file_name(table, fmt)}"',
            "Cache-Control": "no-store",
        },
    )


def _excel_ready(fmt: str) -> None:
    if fmt == "xlsx":
        from app.routers.test_management_exports import _check_excel_deps  # noqa: PLC0415

        _check_excel_deps()


# ── version history (E2) ─────────────────────────────────────────────────────


@router.get("/cases/history/export")
async def export_test_case_history_bulk(
    project_id: Optional[uuid.UUID] = None,
    format: str = Query("csv"),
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
    current_user: User = Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)),
):
    """Every saved version of the cases the list's filters select, one row per version (``QA_LEAD`` or higher).

    One project per file (422 without ``project_id``). ``format`` is ``csv``,
    ``xlsx`` or ``json``. More than 50,000 versions is ``422``
    ``export_too_large`` with the count, never a shortened file (TM-2 E4:
    ``POST /case-exports/history`` exports them in the background).

    An API key limited to one project exports that project's history and is
    refused any other project (403). A key with a scope list still needs
    ``project:admin``, as on every ``QA_LEAD`` route.
    """
    from app.services.test_management_service import (  # noqa: PLC0415
        apply_case_list_filters,
        managed_case_search_clause,
        parse_case_list_filters,
    )

    # Scope first (F-042): a non-member naming a project is refused before anything is read.
    await resolve_project_scope(db, current_user, str(project_id) if project_id else None)
    if project_id is None:
        raise HTTPException(status_code=422, detail=data_export.HISTORY_NEEDS_PROJECT)
    fmt = data_export.export_format(format)
    # A direct Python call (the tests) leaves the Query(None) defaults.
    status = status if isinstance(status, list) else None
    test_type = test_type if isinstance(test_type, list) else None
    priority = priority if isinstance(priority, list) else None
    filters, _single = await parse_case_list_filters(
        db, current_user, project_id=project_id, status=status, test_type=test_type,
        priority=priority, owner=owner, automation=automation, requirement=requirement,
        folder=folder, subfolders=subfolders, custom_field=custom_field,
        suite_name=suite_name, ai_generated=ai_generated,
    )
    _excel_ready(fmt)
    statement = data_export.history_statement().where(ManagedTestCase.project_id == project_id)
    statement = apply_case_list_filters(statement, filters)
    if isinstance(search, str) and search:
        statement = statement.where(managed_case_search_clause(search, requirements=True))
    table = await data_export.history_table(db, statement, project_id=project_id)
    return await _send(db, table, fmt, action=download_audit.TEST_HISTORY_DOWNLOADED,
                       project_id=project_id, actor=current_user)


@router.get("/cases/{case_id}/history/export")
async def export_test_case_history(
    case_id: uuid.UUID,
    format: str = Query("csv"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    case: ManagedTestCase = Depends(require_case_access),
):
    """Every saved version of one case, oldest first: what changed, who saved it, the writer and the summary.

    Open to every member of the case's project, like the History panel, and
    not limited to its 100 newest versions. ``format`` is ``csv``, ``xlsx`` or ``json``.
    """
    fmt = data_export.export_format(format)
    _excel_ready(fmt)
    statement = data_export.history_statement().where(TestCaseVersion.test_case_id == case.id)
    table = await data_export.history_table(db, statement, project_id=case.project_id, case_id=case.id)
    return await _send(db, table, fmt, action=download_audit.TEST_HISTORY_DOWNLOADED,
                       project_id=case.project_id, actor=current_user, subject=f"case:{case.id}")


# ── plan results (E3) ────────────────────────────────────────────────────────


async def _plan_results(
    db: AsyncSession, plan: TestPlan, user: User, fmt: str, run_id: Optional[uuid.UUID] = None,
) -> Response:
    _excel_ready(fmt)
    from app.services import test_plan_run_service as runs  # noqa: PLC0415
    from app.services.test_plan_run_store import latest_run  # noqa: PLC0415

    if isinstance(run_id, uuid.UUID):       # one run of this plan (TM-5 X8)
        await runs.require_runs(db, plan.project_id, user)
        run = await db.get(TestPlanRun, run_id)
        if run is None or run.plan_id != plan.id:
            raise HTTPException(status_code=404, detail=run_vocab.NOT_FOUND)
        table = await data_export.plan_run_results_table(db, plan, run_id=run.id)
        return await _send(db, table, fmt, action=download_audit.PLAN_RESULTS_DOWNLOADED,
                           project_id=plan.project_id, actor=user, subject=f"plan_run:{run.id}")
    # TM-5: with test plan runs on, every result of every run. A plan without a run yet has only its items' results.
    if await runs.runs_enabled(db, project_id=plan.project_id, user=user) and await latest_run(db, plan.id):
        table = await data_export.plan_run_results_table(db, plan)
    else:
        table = await data_export.plan_results_table(db, plan)
    return await _send(db, table, fmt, action=download_audit.PLAN_RESULTS_DOWNLOADED,
                       project_id=plan.project_id, actor=user, subject=f"plan:{plan.id}")


@router.get("/plans/{plan_id}/export/xlsx")
async def export_test_plan_results_xlsx(
    plan_id: uuid.UUID,
    run_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    plan: TestPlan = Depends(require_plan_access),
):
    """A plan's results as a workbook: one row per item with the case, the version its result ran
    against, the result, the tester, the date, the notes and the duration. With ``run_id``, one run's."""
    return await _plan_results(db, plan, current_user, "xlsx", run_id)


@router.get("/plans/{plan_id}/export/csv")
async def export_test_plan_results_csv(
    plan_id: uuid.UUID,
    run_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    plan: TestPlan = Depends(require_plan_access),
):
    """A plan's results as CSV: the same rows and columns as ``/export/xlsx``."""
    return await _plan_results(db, plan, current_user, "csv", run_id)


# ── requirement links (E5) ───────────────────────────────────────────────────


@router.get("/traceability/export")
async def export_traceability(
    project_id: Optional[uuid.UUID] = Query(None),
    format: str = Query("csv"),
    release_id: Optional[uuid.UUID] = Query(None),
    baseline_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's requirements and the cases linked to each: key, title, state, case, link type, last result.

    Needs requirement traceability on for the project (404 otherwise, like the
    Traceability tab's reads). ``format`` is ``csv``, ``xlsx`` or ``json``.
    With ``release_id`` only results of that release's closed runs count; with
    ``baseline_id`` the links are those of the baseline's frozen cases, and only
    results of the frozen versions count. Without test plan runs the result
    columns are empty.
    """
    from app.core.test_library_vocab import TRACEABILITY_NEEDS_PROJECT, TRACEABILITY_OFF  # noqa: PLC0415
    from app.services.requirement_traceability_service import traceability_enabled  # noqa: PLC0415

    project_id = project_id if isinstance(project_id, uuid.UUID) else None
    if project_id is None:
        raise HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
    await resolve_project_scope(db, current_user, str(project_id))
    if not await traceability_enabled(db, project_id=project_id, user=current_user):
        raise HTTPException(status_code=404, detail=TRACEABILITY_OFF)
    fmt = data_export.export_format(format)
    _excel_ready(fmt)
    from app.services import test_plan_run_service as runs  # noqa: PLC0415

    release_id = release_id if isinstance(release_id, uuid.UUID) else None
    if release_id is not None:
        await resolve_release_query_scope(db, str(release_id), current_user)
    table = await data_export.traceability_table(
        db, project_id=project_id, with_results=await runs.runs_enabled(db, project_id=project_id, user=current_user),
        release_id=release_id,
        baseline_id=baseline_id if isinstance(baseline_id, uuid.UUID) else None,
    )
    return await _send(db, table, fmt, action=download_audit.TRACEABILITY_DOWNLOADED,
                       project_id=project_id, actor=current_user)


# ── a baseline (TM-3 V3) ─────────────────────────────────────────────────────


@router.get("/baselines/{baseline_id}/export")
async def export_test_baseline(
    baseline_id: uuid.UUID,
    format: str = Query("csv"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    baseline: TestBaseline = Depends(require_baseline_access),
):
    """A baseline's cases: one row each with the frozen version, how it read and what became of it since.

    ``format`` is ``csv``, ``xlsx`` or ``json``; the JSON document also carries
    the baseline's name, release, source and content digest.
    """
    fmt = data_export.export_format(format)
    _excel_ready(fmt)
    table = await data_export.baseline_table(db, baseline)
    return await _send(db, table, fmt, action=download_audit.TEST_BASELINE_DOWNLOADED,
                       project_id=baseline.project_id, actor=current_user, subject=f"baseline:{baseline.id}")
