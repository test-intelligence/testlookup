"""The test library's server reads and writes (W13 "test-library").

Included by ``routers/test_management.py`` AFTER the cases router, so every
route here is under ``/api/v1/test-management``:

- ``GET /health`` — library health over the whole library (TCL-03); writes nothing.
- ``GET /cases/{case_id}/timeline`` — one timeline per authored case (TCL-05).
- ``POST /cases/import`` — CSV / XLSX / Gherkin import, a dry run by default (TCL-04).
- ``GET`` / ``POST /cases/{case_id}/requirements``, ``DELETE /cases/{case_id}/requirements/{requirement_link_id}``,
  ``GET /traceability/gaps`` — requirement links behind their flag (TCL-06); the records and the matrix are in
  ``test_management_requirements``.

Every QUERY ``project_id`` goes through ``resolve_project_scope`` FIRST; every
``{case_id}`` route depends on ``require_case_access``. The services are
commit-free: the writes here commit in their handler.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    TESTCASE_WRITE_SCOPE,
    get_current_active_user,
    require_role,
    resolve_project_scope,
    takes_narrow_scope,
)
from app.core.test_library_vocab import (
    HEALTH_NEEDS_PROJECT_SENTENCE,
    IMPORT_MODE_INVALID,
    IMPORT_MODES,
    IMPORT_STATUS_ADMIN,
    TIMELINE_KIND_INVALID,
    TIMELINE_KINDS,
    TIMELINE_LIMIT_DEFAULT,
    TIMELINE_LIMIT_MAX,
    TRACEABILITY_NEEDS_PROJECT,
    TRACEABILITY_OFF,
)
from app.db.postgres import get_db
from app.models.postgres import ManagedTestCase, Requirement, User, UserRole
from app.models.schemas import (
    LibraryHealthResponse,
    RequirementLinkCreate,
    RequirementLinkListResponse,
    RequirementLinkRead,
    TestCaseImportResponse,
    TestCaseTimelineResponse,
    TraceabilityGapsResponse,
)
from app.routers.test_management_shared import require_case_access
from app.services.requirement_traceability_service import (
    add_link,
    link_read,
    list_links,
    remove_link,
    traceability_enabled,
    traceability_gaps,
)
from app.services.shared_step_service import shared_steps_enabled
from app.services.test_case_field_service import active_fields
from app.services.test_case_folder_service import folders_enabled
from app.services.test_case_import_file import mapping_of, read_bounded
from app.services.test_case_import_service import import_cases
from app.services.test_case_timeline_service import case_timeline
from app.services.test_library_health_service import library_health
from app.services.test_management_metrics_service import emit_staged_test_management_metrics

router = APIRouter()


@router.get("/health", response_model=LibraryHealthResponse)
async def get_library_health(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Library health for ONE project (All Projects has none: 422 with the sentence)."""
    if project_id is None:
        raise HTTPException(status_code=422, detail=HEALTH_NEEDS_PROJECT_SENTENCE)
    await resolve_project_scope(db, current_user, str(project_id))
    include_requirements = await traceability_enabled(db, project_id=project_id, user=current_user)
    return await library_health(
        db,
        project_id=project_id,
        now=datetime.now(timezone.utc),
        include_requirements=include_requirements,
    )


@router.get("/cases/{case_id}/timeline", response_model=TestCaseTimelineResponse)
async def get_test_case_timeline(
    case_id: uuid.UUID,
    kinds: Optional[List[str]] = Query(None),
    cursor: Optional[str] = Query(None, max_length=512),
    limit: int = Query(TIMELINE_LIMIT_DEFAULT, ge=1, le=TIMELINE_LIMIT_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    case: ManagedTestCase = Depends(require_case_access),
):
    """The case's timeline (TCL-05): newest first, keyset-paged by ``cursor``."""
    requested = list(dict.fromkeys(k.strip() for k in (kinds or []) if k and k.strip()))
    if any(k not in TIMELINE_KINDS for k in requested):
        raise HTTPException(status_code=422, detail=TIMELINE_KIND_INVALID)
    from app.services.test_plan_run_service import runs_enabled  # noqa: PLC0415

    runs = await runs_enabled(db, project_id=case.project_id, user=current_user)
    return await case_timeline(db, case, kinds=requested, cursor=cursor, limit=limit, runs=runs)


# ── TCL-04: import from CSV / Excel ──────────────────────────────────────────


_instance_admin = require_role(UserRole.ADMIN)


async def _require_status_import(user: User) -> None:
    """What an administrator's route asks, for the one option of a TESTER's route that needs it."""
    try:
        await _instance_admin(user)
    except HTTPException:
        raise HTTPException(status_code=403, detail=IMPORT_STATUS_ADMIN) from None


@router.post("/cases/import", response_model=TestCaseImportResponse)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def import_test_cases(
    project_id: uuid.UUID = Query(...),
    dry_run: bool = Query(True),
    mode: str = Query("create"),
    apply_status: bool = Query(False),
    file: UploadFile = File(...),
    mapping: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """A dry run by default (nothing written); ``dry_run=false`` creates every valid row as a Draft.

    ``mode=upsert`` (TM-1 I1) also updates the case of THIS project that a row's
    ``ID`` names, when the row's ``Version`` is the case's current version; a
    row without an ``ID`` is created as before. The default ``mode=create``
    ignores ``ID`` and ``Version``. A row that reads as an export would write its
    case now is ``unchanged``; every other one lists both sides of each change.

    ``Status`` is reported and not applied. ``apply_status=true`` applies it
    too, for a move from another tool: an administrator only, one version and
    one audit row per case, and nobody becomes the approver. A status that a
    review or a signature decides stays as it is, and the row says so.

    ``Owner`` (a username or an email address) and ``External Ref``
    (``testrail:C1234``, one case of a project has it) are set in both modes,
    and ``Requirements`` (``REQ-1; REQ-2 (related)``) while requirement links are on.

    With folders on, the ``Folder path`` column (``Checkout/Payments``) puts each
    case in its folder. The dry run lists the folders the project does not have
    as ``new_folders``; the import adds them. A ``Field: <name>`` column sets
    that custom field, and a new case needs a value for the required ones.
    Steps that ``Steps JSON`` says are shared stay so where they read as the
    project's shared steps do, and become the case's own elsewhere.

    ``mapping`` (TM-1 I4), a JSON object in the form, says what the file's own
    names are read as: ``{"columns": {"Case name": "Title", "Reviewer": null},
    "values": {"Priority": {"Must have": "high"}, "Type": {"Automated check":
    "regression"}}}``. ``null`` leaves a column out. ``mapping_report`` in the
    answer lists the file's columns, its priorities and types, and the columns
    one can be read as. A file without a Title column is a 422
    ``import_no_title_column`` with that report, so that one can be chosen.

    A Gherkin file (``.feature``, TM-1 I6) has no columns: each scenario is a
    row, and its number is the line it starts on. Its lines become steps, a
    ``Background`` the preconditions, tags the tags, the examples of a scenario
    outline parameters and test data, the feature the suite and a rule the
    objective. ``mapping`` and ``apply_status`` have nothing to act on in it.

    Several feature files come as one ``.zip``: every ``.feature`` file in it is
    read, whatever folder it is in (not those in ``node_modules`` or in a folder
    whose name starts with a dot). Rows are then numbered over all the files,
    and ``source_file`` and ``source_line`` say where each is from. A file that
    cannot be read is a row of its own (``invalid``); the others are imported.

    A scenario is found again by the names of its feature, rule and scenario,
    kept as the case's External Ref (``gherkin:Checkout / Pay by card``). With
    ``mode=create`` a scenario that has a case is a ``duplicate``. With
    ``mode=upsert`` its case is updated: title, suite, objective, preconditions,
    description, steps, parameters, test data and tags are what the file says
    now, and everything else on the case stays.

    A TestRail XML export (``.xml``, TM-1 I5; what TestRail's Export to XML
    writes) is read as a sheet with TestRail's own columns, a row for each
    case. ``Title``, ``Type``, ``Priority``, ``Preconditions`` and ``Expected
    Result`` are read by their names. ``TestRail ID`` is read as External Ref
    (``testrail:C3863``), ``Section`` (the path of the case's sections,
    ``Administration/Users``) as Folder path with folders on and as Suite
    without them, ``Suite`` as Suite, ``Steps`` as Steps JSON (separated steps
    with their expected results, or a step for each line of steps written as
    one text), ``Mission`` as Objective, ``Goals`` as Description and
    ``References`` as Requirements while requirement links are on. A field of
    the TestRail project comes as ``Field: <name>`` and is read when the project
    has a custom field of that name. Every other column is listed as unknown,
    and ``mapping`` can say what to read it as, as for any file. Only a column
    that some case has something in is there. A type TestLookup cannot keep as
    written is read without the characters that stop it (``Smoke & Sanity`` as
    ``smoke and sanity``); a priority it does not know needs ``mapping``.
    Section descriptions are not imported, and the answer says so.

    A Zephyr Scale XML export (what Export to XML writes on its list of test
    cases) is read the same way, with Zephyr Scale's own columns. ``Priority``,
    ``Objective`` and ``Test Data`` are read by their names. ``Key`` is read as
    External Ref (``zephyr-scale:SHOP-T12``), ``Name`` as Title, ``Folder`` as
    Folder path with folders on and as Suite without them, ``Component`` as
    Feature Area, ``Labels`` as Tags, ``Precondition`` as Preconditions,
    ``Steps`` as Steps JSON (the steps with their expected results, or a step
    for each line of a script written as one text) and ``Coverage`` (the keys of
    the issues a case covers) as Requirements while requirement links are on.
    The data of the steps comes as one text in ``Test Data``. A custom field
    comes as ``Field: <name>``; anything else a case holds is a column of its
    own, listed as unknown. Zephyr Scale keeps its texts as HTML: they are read
    as plain text, and a picture is left out with a warning on its row. Its
    priority ``Normal`` is read as ``medium`` unless ``mapping`` says otherwise.

    Xray's tests (Jira Server and Data Center) are read from Jira's own XML
    export of issues (Export, XML on a list of issues). ``Key`` is read as
    External Ref (``jira:SHOP-12``), ``Summary`` as Title, ``Test Repository
    Path`` as Folder path with folders on and as Suite without them, ``Test
    Type`` as Type, ``Component`` as Feature Area, ``Labels`` as Tags,
    ``Steps`` as Steps JSON (Xray's manual steps, or a step for each line of a
    Cucumber scenario) and ``Coverage`` (the keys of the issues a test is
    linked to as testing) as Requirements while requirement links are on.
    ``Description`` and ``Priority`` are read by their names, and Jira's
    priorities ``Highest``, ``Lowest``, ``Blocker``, ``Major``, ``Minor`` and
    ``Trivial`` as ``critical``, ``low``, ``critical``, ``high``, ``low`` and
    ``low`` unless ``mapping`` says otherwise. An issue of the file that is no
    test is left out, and the answer says so. The steps of Zephyr Squad are
    read from the same export. Xray for Jira Cloud keeps its steps outside
    Jira's issues: a file from there gives the cases without steps, and the
    answer says that it has none.

    A qTest workbook of test cases (``.xlsx``; Export test cases in qTest
    Manager, saved as an Excel workbook when the download is ``.xls``) is told
    by what it holds: a ``Name`` column and no ``Title`` column, with a column
    of test steps, ids like ``TC-7`` or a sheet for each module. Its rows are
    folded: a case's own fields are on its first row and each further row is a
    step. Every sheet that names a ``Name`` column is read. ``Id`` is read as
    External Ref (``qtest:TC-7``), ``Name`` as Title, the module (the name of
    the sheet, ``MD-2 Homepage``) as Folder path with folders on and as Suite
    without them, ``Precondition`` as Preconditions, ``Requirements`` (or
    ``Requirement Ids``) as Requirements while requirement links are on and
    the step columns as Steps JSON. ``Type``, ``Description`` and ``Priority``
    are read by their names, and qTest's priorities ``Urgent`` and
    ``Undecided`` as ``critical`` and ``medium`` unless ``mapping`` says
    otherwise. qTest's ``Version`` comes as ``Version (qTest)`` and is never
    the version an update compares. A row of the answer says which sheet and
    row its case starts on. An ``.xls`` file is refused (400) with the way on.

    A case of any of these tools is found again by its ID there. With ``mode=create``
    a case that was imported before is a ``duplicate``. With ``mode=upsert`` its
    test case is updated with what the file says now, in the columns the file
    has; it needs no ``ID`` or ``Version``. ``mapping_report.tool`` says whose
    export the file is.
    """
    await resolve_project_scope(db, current_user, str(project_id))   # FIRST: before the body is read
    mode = mode.strip().lower() if isinstance(mode, str) else "create"
    if mode not in IMPORT_MODES:
        raise HTTPException(status_code=422, detail=IMPORT_MODE_INVALID)
    apply_status = apply_status is True
    if apply_status:
        await _require_status_import(current_user)
    read_by = mapping_of(mapping if isinstance(mapping, str) else None)
    content = await read_bounded(file)
    result = await import_cases(db, project_id=project_id, actor=current_user,
                                file_name=file.filename or "upload", content=content, dry_run=dry_run,
                                mode=mode, folders=await folders_enabled(db, project_id=project_id, user=current_user),
                                custom=await active_fields(db, project_id, current_user),
                                shared=await shared_steps_enabled(db, project_id=project_id, user=current_user),
                                requirements=await traceability_enabled(db, project_id=project_id, user=current_user),
                                apply_status=apply_status, mapping=read_by)
    if not dry_run and result["summary"]["created"] + result["summary"].get("updated", 0) > 0:
        await db.commit()
        await emit_staged_test_management_metrics(db)
    return result


# ── TCL-06: a test case's requirement links (behind their flag) ──────────────


async def _require_traceability(db: AsyncSession, project_id: uuid.UUID, user: User) -> None:
    if not await traceability_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=TRACEABILITY_OFF)


@router.get("/cases/{case_id}/requirements", response_model=RequirementLinkListResponse)
async def list_case_requirements(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    case: ManagedTestCase = Depends(require_case_access),
):
    """The case's manual requirement links, oldest first."""
    await _require_traceability(db, case.project_id, current_user)
    items = await list_links(db, case)
    return {"items": items, "total": len(items)}


@router.post(
    "/cases/{case_id}/requirements", response_model=RequirementLinkRead, status_code=status.HTTP_201_CREATED,
)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def add_case_requirement(
    case_id: uuid.UUID,
    payload: RequirementLinkCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    """Link a requirement key to the case (TESTER+); records ``test_case.requirement_linked``."""
    await _require_traceability(db, case.project_id, current_user)
    link = await add_link(db, case, payload, current_user)
    await db.commit()
    await db.refresh(link)
    record = await db.get(Requirement, link.requirement_id) if link.requirement_id else None
    name = (current_user.full_name or "").strip() or (current_user.username or "").strip() or None
    return link_read(link, name, record)


@router.delete(
    "/cases/{case_id}/requirements/{requirement_link_id}", status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_case_requirement(
    case_id: uuid.UUID,
    requirement_link_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    """Unlink one of THIS case's requirement links (TESTER+); records ``test_case.requirement_unlinked``."""
    await _require_traceability(db, case.project_id, current_user)
    await remove_link(db, case, requirement_link_id, current_user)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/traceability/gaps", response_model=TraceabilityGapsResponse)
async def get_traceability_gaps(
    project_id: Optional[uuid.UUID] = Query(None),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's uncovered requirements, paged, and the cases linking none."""
    if project_id is None:
        raise HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
    await resolve_project_scope(db, current_user, str(project_id))
    await _require_traceability(db, project_id, current_user)
    return await traceability_gaps(db, project_id=project_id, page=page, size=size)
