"""Who a case of a test plan run can be assigned to, and who may record its result (TM-5 X5).

A case can be assigned to an active member of the project who may record
results there: a tester or above, by the lower of the account's role and the
role in the project, like every write. Accounts for services, agents and the
project's default QA lead are not people and are left out.

An unassigned case takes a result from every tester. One that is assigned
takes it from the person it is assigned to, and from a QA engineer or above.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import Permission, assigned_roles, effective_grants, granted, user_roles
from app.models.postgres import ProjectMember, TestPlanRun, TestPlanRunItem, User, UserRole
from app.services import test_plan_run_vocab as vocab


def shown_name(user: Any) -> str:
    """The person's name, else the username; never an e-mail address."""
    return (user.full_name or "").strip() or str(user.username)


def _may_execute(user: User, member: ProjectMember) -> bool:
    try:
        roles = user_roles(user)
        if UserRole.ADMIN in roles:
            return True
        grants = effective_grants(roles, assigned_roles(member.role, member.additional_roles), is_write=True)
    except ValueError:      # a role this version does not know
        return False
    return granted(grants, Permission.TESTPLAN_EXECUTE)


async def assignable_people(
    db: AsyncSession, project_id: uuid.UUID, *, only: Optional[uuid.UUID] = None,
) -> list[dict[str, Any]]:
    """The people a case can be assigned to, by name; with ``only``, that person if they are one of them."""
    statement = (
        select(User, ProjectMember)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .where(
            ProjectMember.project_id == project_id, User.is_active.is_(True),
            User.is_synthetic.is_(False), User.is_service_account.is_(False),
        )
    )
    if only is not None:
        statement = statement.where(User.id == only)
    rows = (await db.execute(statement)).all()
    people = [
        {"id": user.id, "name": shown_name(user), "username": user.username}
        for user, member in rows if _may_execute(user, member)
    ]
    return sorted(people, key=lambda person: (str(person["name"]).lower(), str(person["username"])))


async def records_for_others(db: AsyncSession, project_id: uuid.UUID, actor: User) -> bool:
    """Whether ``actor`` may record a result on a case assigned to somebody else: a QA engineer or above."""
    from app.core.deps import holds_role_for_project_write  # noqa: PLC0415

    return await holds_role_for_project_write(db, actor, project_id, UserRole.QA_ENGINEER)


async def record_refusal(
    db: AsyncSession, item: TestPlanRunItem, project_id: uuid.UUID, actor: User,
) -> Optional[str]:
    """Why ``actor`` cannot record a result on the case, or None: it is assigned to somebody else."""
    if item.assigned_to_id is None or item.assigned_to_id == actor.id:
        return None
    if await records_for_others(db, project_id, actor):
        return None
    assignee = await db.get(User, item.assigned_to_id)
    return vocab.ASSIGNED_TO_ANOTHER.format(name=shown_name(assignee) if assignee is not None else "someone else")


async def require_may_record(
    db: AsyncSession, item: TestPlanRunItem, project_id: uuid.UUID, actor: User,
) -> None:
    refusal = await record_refusal(db, item, project_id, actor)
    if refusal is not None:
        raise HTTPException(status_code=403, detail=refusal)


async def plan_item_assignees(
    db: AsyncSession, plan_id: uuid.UUID, project_id: uuid.UUID, reader: User,
) -> dict[uuid.UUID, dict[str, Any]]:
    """Who the plan's cases are assigned to in its newest run, by plan item; a case with nobody is left out.

    ``record_refusal`` is why ``reader`` cannot record a result on it, or None.
    """
    newest = (
        select(TestPlanRun.id).where(TestPlanRun.plan_id == plan_id)
        .order_by(TestPlanRun.number.desc()).limit(1).scalar_subquery()
    )
    rows = (
        await db.execute(
            select(TestPlanRunItem.plan_item_id, User.id, name_column(User).label("name"))
            .join(User, User.id == TestPlanRunItem.assigned_to_id)
            .where(TestPlanRunItem.run_id == newest, TestPlanRunItem.plan_item_id.is_not(None))
        )
    ).all()
    if not rows:
        return {}
    any_case = await records_for_others(db, project_id, reader)
    return {
        row.plan_item_id: {
            "assigned_to_id": row.id, "assigned_to_name": row.name,
            "record_refusal": None if any_case or row.id == reader.id else vocab.ASSIGNED_TO_ANOTHER.format(name=row.name),
        }
        for row in rows
    }


async def unassign_removed_member(db: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Take the cases a person was still to run off them: they left the project. Closed runs keep theirs."""
    item = TestPlanRunItem
    open_runs = select(TestPlanRun.id).where(TestPlanRun.project_id == project_id, TestPlanRun.state == vocab.OPEN)
    freed = await db.execute(
        update(item)
        .where(item.assigned_to_id == user_id, item.status == vocab.NOT_RUN, item.run_id.in_(open_runs))
        .values(assigned_to_id=None, assigned_by_id=None, assigned_at=None)
        .execution_options(synchronize_session=False)
    )
    return int(getattr(freed, "rowcount", 0) or 0)


def name_column(user: Any) -> Any:
    """``shown_name`` in SQL."""
    return func.coalesce(func.nullif(user.full_name, ""), user.username)
