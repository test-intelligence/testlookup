"""Test case templates: what a new test case can start from (TM-6 L5).

The New Test Case form fills itself in from a template and the case is then
saved like any other, so a case keeps no link to one. A template needs no value
for a required field: that is asked for when the case is saved.

Behind the same flag as the custom fields. Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestCaseTemplate, User
from app.services import shared_step_service as shared_steps
from app.services import test_case_field_service as field_service
from app.services import test_case_field_vocab as vocab
from app.services.test_management_audit_service import audit_event

_ENTITY = vocab.TEMPLATE_ENTITY

_T = TestCaseTemplate
#: What a template fills in, beside the custom fields.
CONTENT: tuple[str, ...] = (
    "description", "test_type", "priority", "preconditions", "steps", "expected_result", "tags",
)


def _clean_name(value: str) -> str:
    name = " ".join((value or "").split())
    if not name:
        raise HTTPException(status_code=422, detail=vocab.TEMPLATE_NAME_EMPTY)
    if len(name) > vocab.NAME_MAX:
        raise HTTPException(status_code=422, detail=vocab.TEMPLATE_NAME_LONG)
    return name


def _kept(field: str, value: Any) -> Any:
    """Empty text and an empty list are "not filled in"; steps without an action are left out, as in a case."""
    if isinstance(value, str):
        return value.strip() or None
    if field == "steps" and isinstance(value, list):
        steps = [step for step in value if str(step.get("action") or "").strip()]
        return [{**step, "step_number": number} for number, step in enumerate(steps, start=1)] or None
    if field == "tags" and isinstance(value, list):
        return list(dict.fromkeys(tag.strip() for tag in value if tag.strip())) or None
    return value


async def _name_free(db: AsyncSession, project_id: uuid.UUID, name: str, besides: Optional[uuid.UUID] = None) -> None:
    taken = (
        await db.execute(select(_T.id, _T.name).where(_T.project_id == project_id, _T.name_key == vocab.name_key(name)))
    ).first()
    if taken is not None and taken.id != besides:
        raise HTTPException(status_code=409, detail=vocab.TEMPLATE_TAKEN.format(name=taken.name))


async def _flushed(db: AsyncSession, name: str) -> None:
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail=vocab.TEMPLATE_TAKEN.format(name=name)) from None


async def listed(db: AsyncSession, project_id: uuid.UUID) -> list[TestCaseTemplate]:
    """The project's templates by name."""
    return list((
        await db.execute(select(_T).where(_T.project_id == project_id).order_by(_T.name_key))
    ).scalars().all())


async def shown(db: AsyncSession, templates: Sequence[TestCaseTemplate]) -> list[dict[str, Any]]:
    """The templates as they are answered, each with the shared steps it names."""
    blocks = await shared_steps.named_in(db, [template.steps for template in templates])
    return [
        {**{name: getattr(template, name) for name in ("id", "project_id", "name", "created_at", "updated_at")},
         **{name: getattr(template, name) for name in (*CONTENT, "custom_fields")},
         "shared_steps": shared_steps.named_of(template.steps, blocks) or None}
        for template in templates
    ]


async def create(db: AsyncSession, project_id: uuid.UUID, sent: Mapping[str, Any], actor: User) -> TestCaseTemplate:
    name = _clean_name(sent["name"])
    # Two requests cannot both take the last free place.
    await field_service.lock_project(db, project_id)
    count = (await db.execute(select(func.count()).select_from(_T).where(_T.project_id == project_id))).scalar_one()
    if count >= vocab.MAX_TEMPLATES:
        raise HTTPException(status_code=422, detail=vocab.TEMPLATE_TOO_MANY)
    await _name_free(db, project_id, name)
    fields = await field_service.held_fields(db, project_id)
    content = {field: _kept(field, sent.get(field)) for field in CONTENT}
    content["steps"] = await shared_steps.checked_steps(db, project_id, content["steps"], None, actor)
    template = TestCaseTemplate(
        id=uuid.uuid4(), project_id=project_id, name=name, name_key=vocab.name_key(name), created_by_id=actor.id,
        custom_fields=await field_service.template_values(
            db, project_id, fields, None, sent.get("custom_fields") or {},
        ),
        **content,
    )
    db.add(template)
    await _flushed(db, name)
    await audit_event(
        db, _ENTITY, template.id, project_id, "created", actor, new_values={"name": name},
    )
    return template


async def change(db: AsyncSession, template: TestCaseTemplate, sent: Mapping[str, Any], actor: User) -> TestCaseTemplate:
    """Save what was sent; the rest stays. ``custom_fields`` replaces all of the template's values."""
    # The fields first: a field's removal holds them and then takes its value out of the templates.
    fields = await field_service.held_fields(db, template.project_id)
    current = (
        await db.execute(
            select(_T).where(_T.id == template.id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.TEMPLATE_NOT_FOUND)
    was = current.name
    changed: list[str] = []
    if sent.get("name") is not None:
        name = _clean_name(sent["name"])
        if name != current.name:
            await _name_free(db, current.project_id, name, besides=current.id)
            current.name, current.name_key = name, vocab.name_key(name)
            changed.append("name")
    content = {field: _kept(field, sent[field]) for field in CONTENT if field in sent}
    if content.get("steps"):
        content["steps"] = await shared_steps.checked_steps(
            db, current.project_id, content["steps"], current.steps, actor,
        )
    for field, value in content.items():
        if value != getattr(current, field):
            setattr(current, field, value)
            changed.append(field)
    if "custom_fields" in sent:
        values = await field_service.template_values(
            db, current.project_id, fields, current.custom_fields, sent["custom_fields"] or {},
        )
        if values != current.custom_fields:
            current.custom_fields = values
            changed.append("custom_fields")
    if not changed:
        return current
    await _flushed(db, current.name)
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "updated", actor,
        old_values={"name": was}, new_values={"name": current.name, "changed": sorted(changed)},
    )
    await db.refresh(current)
    return current


async def remove(db: AsyncSession, template: TestCaseTemplate, actor: User) -> None:
    """Delete a template. The cases made from it stay as they are."""
    await audit_event(
        db, _ENTITY, template.id, template.project_id, "deleted", actor,
        old_values={"name": template.name},
    )
    await db.delete(template)
    await db.flush()
