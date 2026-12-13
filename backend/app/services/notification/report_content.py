"""Resolve a recipient's email topics against current account and project roles.

A role assignment contributes topics alongside its additional job roles. A
project may narrow each role. The instance-role ceiling also applies to mail
leaving the app. Personal choices can only remove still-available topics.
Missing rows inherit the defaults; an empty stored list selects no topics.
"""
from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from itertools import islice

from sqlalchemy import UUID, and_, column, delete, func, literal, select, values
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.permissions import assigned_roles, normalize_role
from app.models.email_report_content import (
    SECTIONS, EmailReportContentResponse, EmailReportRoleResponse, EmailReportRolesResponse, Section,
)
from app.models.postgres import EmailReportPreference, EmailReportRolePolicy, Project, ProjectMember, User, UserRole

_COMMON = frozenset({"project", "results", "trends"})
_EXECUTION = _COMMON | {"run", "suites", "failures"}
_MANAGEMENT = _COMMON | {"release"}
CEILINGS: Mapping[UserRole, frozenset[str]] = {
    UserRole.VIEWER: _COMMON,
    UserRole.TESTER: _EXECUTION,
    UserRole.QA_ENGINEER: frozenset(SECTIONS),
    UserRole.QA_LEAD: frozenset(SECTIONS),
    UserRole.ADMIN: frozenset(SECTIONS),
    UserRole.RELEASE_MANAGER: _MANAGEMENT,
    UserRole.PROJECT_MANAGER: _MANAGEMENT,
    UserRole.PRODUCT_MANAGER: _MANAGEMENT,
    UserRole.DEVELOPER: _EXECUTION | {"ai"},
}
Pair = tuple[uuid.UUID, uuid.UUID]  # user_id, project_id
_BATCH_SIZE = 200


def _ordered(sections: Collection[str]) -> list[Section]:
    return [section for section in SECTIONS if section in sections]


def _stored(value: object) -> frozenset[str]:
    """Ignore unknown values; a malformed stored override grants nothing."""
    if not isinstance(value, list):
        return frozenset()
    return frozenset(s for s in value if isinstance(s, str) and s in SECTIONS)


@dataclass(frozen=True)
class ContentSettings:
    roles: tuple[UserRole, ...]
    available: frozenset[str]
    selected: frozenset[str]
    using_defaults: bool

    def response(self, user: User) -> EmailReportContentResponse:
        from app.core.deps import PROJECT_ADMIN_SCOPE, api_key_grant

        leads = {UserRole.ADMIN, UserRole.QA_LEAD}
        grant = api_key_grant(user)
        primary = normalize_role(user.role)
        may_edit = primary == UserRole.ADMIN or (primary in leads and self.roles[0] in leads)
        return EmailReportContentResponse(
            roles=list(self.roles), available_sections=_ordered(self.available),
            selected_sections=_ordered(self.selected), using_defaults=self.using_defaults,
            can_manage_roles=may_edit and (grant is None or grant.allows(PROJECT_ADMIN_SCOPE)),
        )


def effective_settings(
    instance: tuple[UserRole, ...], project: tuple[UserRole, ...],
    policies: Mapping[str, frozenset[str]], preference: list | None,
) -> ContentSettings:
    ceiling = frozenset().union(*(CEILINGS[r] for r in instance))
    allowed = frozenset().union(*(CEILINGS[r] & policies.get(r.value, CEILINGS[r]) for r in project))
    available = ceiling & allowed
    selected = available if preference is None else available & _stored(preference)
    return ContentSettings(project, available, selected, preference is None)


async def _role_overrides(
    db: AsyncSession, project_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, dict[str, frozenset[str]]]:
    rows = await db.execute(select(
        EmailReportRolePolicy.project_id, EmailReportRolePolicy.role, EmailReportRolePolicy.sections,
    ).where(EmailReportRolePolicy.project_id.in_(project_ids)))
    result: dict[uuid.UUID, dict[str, frozenset[str]]] = {}
    for project_id, role, sections in rows:
        result.setdefault(project_id, {})[role] = _stored(sections)
    return result


async def _settings_batch(
    db: AsyncSession, candidates: set[Pair], *, for_delivery: bool = False,
) -> dict[Pair, ContentSettings]:
    """Two bounded reads per batch; consult membership, preference and account in one query."""
    result: dict[Pair, ContentSettings] = {}
    other = aliased(User)
    # Disambiguate the actual mailbox across all projects and all accounts.
    # The index on lower(email) also covers an inactive account outside this project.
    ambiguous = select(other.id).where(
        other.id != User.id, func.lower(other.email) == func.lower(User.email),
    ).correlate(User).exists()
    pairs = iter(candidates)
    while batch := list(islice(pairs, _BATCH_SIZE)):
        requested = values(column("user_id", UUID), column("project_id", UUID)).data(batch).cte("requested")
        key = requested.c
        rows = await db.execute(
            select(
                key.user_id, key.project_id, User.role, User.additional_roles,
                ProjectMember.role, ProjectMember.additional_roles, EmailReportPreference.sections,
                ambiguous if for_delivery else literal(False),
            )
            .select_from(requested)
            .join(Project, Project.id == key.project_id)
            .join(User, User.id == key.user_id)
            .outerjoin(ProjectMember, and_(ProjectMember.user_id == key.user_id, ProjectMember.project_id == key.project_id))
            .outerjoin(EmailReportPreference, and_(
                EmailReportPreference.user_id == key.user_id, EmailReportPreference.project_id == key.project_id,
            ))
            .where(User.is_active.is_(True), User.erased_at.is_(None), User.principal_type == "human",
                   User.is_service_account.is_(False), User.is_synthetic.is_(False))
        )
        overrides = await _role_overrides(db, {pid for _, pid in batch})
        for uid, pid, primary, extra, member, member_extra, saved, shared_mailbox in rows:
            try:
                instance = assigned_roles(primary, extra)
                if member is None and instance[0] != UserRole.ADMIN:
                    continue
                project = assigned_roles(member, member_extra) if member is not None else instance
            except ValueError:
                continue
            if instance[0] not in CEILINGS or project[0] not in CEILINGS:
                continue
            result[(uid, pid)] = effective_settings(instance, project, overrides.get(pid, {}), [] if shared_mailbox else saved)
    return result


async def recipient_sections_batch(db: AsyncSession, candidates: set[Pair]) -> dict[Pair, frozenset[str]]:
    settings = await _settings_batch(db, candidates, for_delivery=True)
    return {key: value.selected for key, value in settings.items()}


async def personal_settings(db: AsyncSession, user: User, project_id: uuid.UUID) -> ContentSettings | None:
    pair = (user.id, project_id)
    return (await _settings_batch(db, {pair})).get(pair)


async def recipient_sections(db: AsyncSession, user: User, project_id: uuid.UUID) -> frozenset[str] | None:
    """None is an ineligible recipient. An empty set is an eligible, envelope-only email."""
    pair = (user.id, project_id)
    return (await recipient_sections_batch(db, {pair})).get(pair)


async def save_preference(db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID, sections: list[Section] | None) -> None:
    if sections is None:
        await db.execute(delete(EmailReportPreference).where(
            EmailReportPreference.user_id == user_id, EmailReportPreference.project_id == project_id,
        ))
        return
    stmt = insert(EmailReportPreference).values(project_id=project_id, user_id=user_id, sections=_ordered(sections))
    await db.execute(stmt.on_conflict_do_update(
        index_elements=["project_id", "user_id"], set_={"sections": stmt.excluded.sections},
    ))


async def role_matrix(db: AsyncSession, project_id: uuid.UUID) -> EmailReportRolesResponse:
    overrides = (await _role_overrides(db, [project_id])).get(project_id, {})
    return EmailReportRolesResponse(roles=[
        EmailReportRoleResponse(role=role, allowed_sections=_ordered(overrides.get(role, cap) & cap),
                                supported_sections=_ordered(cap))
        for role, cap in CEILINGS.items()
    ])


async def save_role_policy(db: AsyncSession, project_id: uuid.UUID, role: UserRole, sections: list[Section]) -> bool:
    stmt = insert(EmailReportRolePolicy).values(project_id=project_id, role=role.value, sections=_ordered(sections))
    changed = await db.execute(stmt.on_conflict_do_update(
        index_elements=["project_id", "role"], set_={"sections": stmt.excluded.sections},
        where=EmailReportRolePolicy.sections.is_distinct_from(stmt.excluded.sections),
    ).returning(EmailReportRolePolicy.role))
    return changed.scalar_one_or_none() is not None
