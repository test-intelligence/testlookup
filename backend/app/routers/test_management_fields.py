"""A project's own test case fields, and its test case templates (TM-6 L3, L5).

Behind the project's ``test_case_custom_fields`` flag: off, every route answers
404 with one sentence, after the project-access check. Every member reads.
QA_LEAD changes the fields, because a field changes every form of the project;
QA_ENGINEER changes the templates.

A case's values are the older routes': ``custom_fields`` when a case is created
or edited, ``POST /cases/bulk`` with ``set_field``, and the import.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, human_case_decision, require_role, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import TestCaseFieldDefinition, TestCaseTemplate, User, UserRole
from app.models.schemas import (
    TestCaseFieldCreate,
    TestCaseFieldDeleteResponse,
    TestCaseFieldListResponse,
    TestCaseFieldOrderRequest,
    TestCaseFieldResponse,
    TestCaseFieldUpdate,
    TestCaseTemplateCreate,
    TestCaseTemplateListResponse,
    TestCaseTemplateResponse,
    TestCaseTemplateUpdate,
)
from app.routers.test_management_shared import require_field_access, require_template_access
from app.services import test_case_field_service as fields
from app.services import test_case_field_vocab as vocab
from app.services import test_case_template_service as templates

router = APIRouter()


async def _project(db: AsyncSession, project_id: Optional[uuid.UUID], user: User) -> uuid.UUID:
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
    await resolve_project_scope(db, user, str(project_id))
    await fields.require_fields(db, project_id, user)
    return project_id


# ── fields ───────────────────────────────────────────────────────────────────


@router.get("/case-fields", response_model=TestCaseFieldListResponse)
async def list_case_fields(
    project_id: Optional[uuid.UUID] = Query(None),
    usage: bool = Query(False, description="Also count the test cases that have a value of each field."),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's own test case fields in the forms' order, removed ones included."""
    wanted = await _project(db, project_id, current_user)
    return await fields.listed(db, wanted, usage=usage is True)


# activity: none - a setting of the project, not a case; the audit log has who added the field.
@router.post("/case-fields", response_model=TestCaseFieldResponse, status_code=status.HTTP_201_CREATED)
@human_case_decision("case_field_edit")
async def create_case_field(
    payload: TestCaseFieldCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
):
    """Add a field: text, number, date, single_choice, multi_choice or user. At most 30 in use.

    A ``required`` field asks for a value when a case is created. The cases
    there are stay as they are.
    """
    await _project(db, payload.project_id, current_user)
    field = await fields.create(
        db, payload.project_id, current_user, name=payload.name, type_=payload.type, options=payload.options,
        required=payload.required, help_text=payload.help_text,
    )
    await db.commit()
    return fields.facts(field)


# activity: none - a setting of the project, not a case; the audit log has the old order and the new one.
@router.put("/case-fields/order", response_model=TestCaseFieldListResponse)
@human_case_decision("case_field_edit")
async def order_case_fields(
    payload: TestCaseFieldOrderRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
):
    """Set the order the forms show the fields in: every field in use, once."""
    await _project(db, payload.project_id, current_user)
    await fields.reorder(db, payload.project_id, payload.field_ids, current_user)
    await db.commit()
    return await fields.listed(db, payload.project_id)


# activity: none - a setting of the project, not a case; the audit log has what changed.
@router.patch("/case-fields/{field_id}", response_model=TestCaseFieldResponse)
@human_case_decision("case_field_edit")
async def update_case_field(
    payload: TestCaseFieldUpdate,
    field: TestCaseFieldDefinition = Depends(require_field_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
):
    """Rename a field, change its options, help text or whether it is required. ``removed: false`` brings one back.

    No test case changes: a case keeps a value whose option is gone until
    somebody edits it.
    """
    changed = await fields.change(db, field, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return fields.facts(changed)


# activity: none - a setting of the project, not a case; the audit log has the field that went.
@router.delete("/case-fields/{field_id}", response_model=TestCaseFieldDeleteResponse)
@human_case_decision("case_field_edit")
async def delete_case_field(
    field: TestCaseFieldDefinition = Depends(require_field_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
):
    """Take a field out of the forms, filters and exports.

    A field no saved version has a value of is deleted. Any other is kept as
    removed: the values stay in the cases' history, and it can be brought back.
    """
    answer = await fields.remove(db, field, current_user)
    await db.commit()
    return answer


# ── templates ────────────────────────────────────────────────────────────────


@router.get("/case-templates", response_model=TestCaseTemplateListResponse)
async def list_case_templates(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's test case templates, by name."""
    wanted = await _project(db, project_id, current_user)
    return {"project_id": wanted, "items": await templates.shown(db, await templates.listed(db, wanted)),
            "max_templates": vocab.MAX_TEMPLATES}


# activity: none - a template is no case; the audit log has who added it.
@router.post("/case-templates", response_model=TestCaseTemplateResponse, status_code=status.HTTP_201_CREATED)
@human_case_decision("case_template_edit")
async def create_case_template(
    payload: TestCaseTemplateCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Add a template: what a new test case starts from. At most 50 per project."""
    await _project(db, payload.project_id, current_user)
    template = await templates.create(
        db, payload.project_id, payload.model_dump(exclude={"project_id"}), current_user,
    )
    await db.commit()
    await db.refresh(template)
    return (await templates.shown(db, [template]))[0]


# activity: none - a template is no case; the audit log has what changed.
@router.patch("/case-templates/{template_id}", response_model=TestCaseTemplateResponse)
@human_case_decision("case_template_edit")
async def update_case_template(
    payload: TestCaseTemplateUpdate,
    template: TestCaseTemplate = Depends(require_template_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Change a template. What is left out stays; ``custom_fields`` replaces all of its values."""
    changed = await templates.change(db, template, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return (await templates.shown(db, [changed]))[0]


# activity: none - a template is no case; the audit log has the one that went.
@router.delete("/case-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
@human_case_decision("case_template_edit")
async def delete_case_template(
    template: TestCaseTemplate = Depends(require_template_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Delete a template. The test cases made from it stay as they are."""
    await templates.remove(db, template, current_user)
    await db.commit()
