"""The environments a project runs its test plans on (TM-5 X6).

A project-level list of names and types. A run names one; starting a plan on
several opens one run for each. Renaming an environment renames it on its runs
too, so reports keep grouping them. Deleting one leaves its name on the runs.

Behind the same flag as the runs. Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestEnvironment, TestPlanRun, User
from app.services import test_environment_vocab as vocab
from app.services.test_management_audit_service import audit_event

_ENV = TestEnvironment


async def list_environments(db: AsyncSession, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """The project's environments by name, each with how many runs name it."""
    runs = (
        select(func.count()).where(TestPlanRun.environment_id == _ENV.id).correlate(_ENV).scalar_subquery()
    )
    rows = (
        await db.execute(
            select(_ENV, runs.label("runs")).where(_ENV.project_id == project_id)
            .order_by(func.lower(_ENV.name)).limit(vocab.MAX_PER_PROJECT)
        )
    ).all()
    return [environment_facts(row[0], runs=int(row.runs or 0)) for row in rows]


async def runs_of(db: AsyncSession, environment_id: uuid.UUID) -> int:
    """How many test plan runs name the environment."""
    named = select(func.count()).select_from(TestPlanRun).where(TestPlanRun.environment_id == environment_id)
    return int(await db.scalar(named) or 0)


def environment_facts(environment: TestEnvironment, *, runs: int = 0) -> dict[str, Any]:
    return {
        "id": environment.id, "project_id": environment.project_id, "name": environment.name,
        "type": environment.type, "runs": runs, "created_at": environment.created_at,
    }


async def project_environments(
    db: AsyncSession, project_id: uuid.UUID, ids: Sequence[uuid.UUID],
) -> list[TestEnvironment]:
    """The environments of THIS project, in the order asked for, each once; 404 when one is another project's."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    found = {
        row.id: row
        for row in (
            await db.execute(select(_ENV).where(_ENV.project_id == project_id, _ENV.id.in_(wanted)))
        ).scalars().all()
    }
    if len(found) != len(wanted):
        raise HTTPException(status_code=404, detail=vocab.NOT_IN_PROJECT)
    return [found[one] for one in wanted]


async def _refuse_taken_name(
    db: AsyncSession, project_id: uuid.UUID, name: str, *, besides: Optional[uuid.UUID] = None,
) -> None:
    taken = select(_ENV.name).where(_ENV.project_id == project_id, func.lower(_ENV.name) == func.lower(name))
    if besides is not None:
        taken = taken.where(_ENV.id != besides)
    held = (await db.execute(taken.limit(1))).scalar_one_or_none()
    if held is not None:
        raise HTTPException(status_code=409, detail=vocab.NAME_TAKEN.format(name=held))


async def create_environment(
    db: AsyncSession, project_id: uuid.UUID, actor: User, *, name: str, type: str,
) -> TestEnvironment:
    held = await db.scalar(select(func.count()).select_from(_ENV).where(_ENV.project_id == project_id))
    if (held or 0) >= vocab.MAX_PER_PROJECT:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
    await _refuse_taken_name(db, project_id, name)
    environment = TestEnvironment(
        id=uuid.uuid4(), project_id=project_id, name=name, type=type, created_by_id=actor.id,
        created_at=datetime.now(timezone.utc),
    )
    try:
        async with db.begin_nested():     # two people can add one name at once: the unique index decides
            db.add(environment)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail=vocab.NAME_TAKEN.format(name=name)) from exc
    await audit_event(
        db, "test_environment", environment.id, project_id, "created", actor,
        new_values={"name": name, "type": type}, details=f"Environment \"{name}\" added",
    )
    return environment


async def update_environment(
    db: AsyncSession, environment: TestEnvironment, changes: dict[str, Any], actor: User,
) -> TestEnvironment:
    """Change the name or the type. A new name is written on the environment's runs too."""
    before = {"name": environment.name, "type": environment.type}
    after = {**before, **{key: value for key, value in changes.items() if value is not None}}
    changed = [key for key in after if after[key] != before[key]]
    if not changed:
        return environment
    if "name" in changed:
        await _refuse_taken_name(db, environment.project_id, after["name"], besides=environment.id)
    try:
        async with db.begin_nested():
            environment.name, environment.type = after["name"], after["type"]
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail=vocab.NAME_TAKEN.format(name=after["name"])) from exc
    if "name" in changed:
        await db.execute(
            update(TestPlanRun).where(TestPlanRun.environment_id == environment.id)
            .values(environment_name=after["name"]).execution_options(synchronize_session=False)
        )
    await audit_event(
        db, "test_environment", environment.id, environment.project_id, "updated", actor,
        old_values={key: before[key] for key in changed}, new_values={key: after[key] for key in changed},
        details=f"Environment \"{after['name']}\": {', '.join(changed)} changed",
    )
    return environment


async def delete_environment(db: AsyncSession, environment: TestEnvironment, actor: User) -> None:
    """Take it off the list. Its runs keep the name."""
    await audit_event(
        db, "test_environment", environment.id, environment.project_id, "deleted", actor,
        old_values={"name": environment.name, "type": environment.type},
        details=f"Environment \"{environment.name}\" deleted",
    )
    await db.delete(environment)
    await db.flush()
