"""A project-bound draft author, with no interactive or API credential.

Resolve once before generation and recheck in the transaction that stages the
cases. No network calls under these locks. A change of sponsor selects a
different account, so old cases keep their original attribution.
"""

from __future__ import annotations

import secrets
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.agent_principals import (
    PRINCIPAL_AGENT,
    agent_has_expired,
    is_draft_author,
)
from app.core.deps import holds_role_for_project_write
from app.core.security import get_password_hash
from app.models.postgres import (
    GenerationBatch,
    IdentityEventType,
    ManagedTestCase,
    ProjectMember,
    TestCaseAuditLog,
    TestCaseComment,
    TestCaseReview,
    User,
    UserRole,
)
from app.services import change_request_settings as drafts, github_checks_service
from app.services.agent_principal_service import AGENT_EMAIL_DOMAIN
from app.services.sso_service import log_identity_event
from app.services.subject_erasure_service import erased_display

NAME = "TestLookup draft tests"
MODE = "pull_request"
NO_ACCESS = "The sponsor no longer has QA lead access to this project."
DISABLED = "Pull request drafting is disabled or the repository changed."
REVOKED = "The project draft author is inactive or revoked."


class DraftAuthorBlocked(RuntimeError):
    """Safe reason to show for a stopped job."""


async def check_authority(
    db: AsyncSession, project_id: UUID
) -> tuple[User, User | None]:
    """Lock and check the sponsor and any existing author without creating an account."""
    integration = await github_checks_service.get_integration(
        db, project_id, for_update=True
    )
    row = await drafts.settings_row(db, project_id, lock=True)
    if not row or not row.enabled or not integration:
        raise DraftAuthorBlocked(DISABLED)

    sponsor = (
        await db.get(User, row.sponsor_id, with_for_update=True, populate_existing=True)
        if row.sponsor_id
        else None
    )
    if not sponsor or not drafts.human_sponsor(sponsor):
        raise DraftAuthorBlocked(drafts.INACTIVE_SPONSOR)
    if sponsor.role != UserRole.ADMIN:
        await db.scalar(
            select(ProjectMember.id)
            .filter_by(user_id=sponsor.id, project_id=project_id)
            .with_for_update(read=True)
        )
    if not await holds_role_for_project_write(
        db, sponsor, project_id, UserRole.QA_LEAD
    ):
        raise DraftAuthorBlocked(NO_ACCESS)
    if not await drafts.active_for(db, integration, row):
        raise DraftAuthorBlocked(DISABLED)

    author = await db.scalar(
        select(User)
        .filter_by(pr_draft_project_id=project_id, sponsor_user_id=sponsor.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if author:
        if (
            not is_draft_author(author)
            or not author.is_active
            or author.erased_at
            or agent_has_expired(author)
        ):
            raise DraftAuthorBlocked(REVOKED)
    return sponsor, author


async def resolve_author(db: AsyncSession, project_id: UUID) -> User:
    """Lock in settings order. Concurrent first jobs share one account."""
    sponsor, author = await check_authority(db, project_id)
    if author:
        return author

    identity = uuid4()
    username = f"draft-{identity.hex}"
    author = User(
        id=identity,
        username=username,
        email=f"{username}@{AGENT_EMAIL_DOMAIN}",
        full_name=NAME,
        role=UserRole.AGENT.value,
        principal_type=PRINCIPAL_AGENT,
        pr_draft_project_id=project_id,
        sponsor_user_id=sponsor.id,
        agent_purpose="Create and retire untouched pull request drafts",
        is_synthetic=True,
        has_local_password=False,
        hashed_password=get_password_hash(secrets.token_urlsafe(32)),
    )
    db.add(author)
    await db.flush()
    await log_identity_event(
        db,
        IdentityEventType.AGENT_REGISTERED,
        user_id=author.id,
        actor_id=sponsor.id,
        actor_name=sponsor.username,
        detail={
            "name": NAME,
            "sponsor_user_id": str(sponsor.id),
            "project_id": str(project_id),
            "purpose": author.agent_purpose,
            "job_only": True,
        },
    )
    return author


async def require_batch_author(
    db: AsyncSession, batch: GenerationBatch, actor: User
) -> None:
    """Only the current job principal may stage cases for this saved PR batch."""
    if (
        not is_draft_author(actor)
        or actor.pr_draft_project_id != batch.project_id
        or batch.generation_mode != MODE
    ):
        raise DraftAuthorBlocked("The draft author does not match this project.")
    author = await resolve_author(db, batch.project_id)
    if author.id != actor.id or not await db.scalar(
        select(GenerationBatch.id).filter_by(
            id=batch.id,
            project_id=batch.project_id,
            generation_mode=MODE,
            created_by_id=author.id,
        )
    ):
        raise DraftAuthorBlocked("The draft author does not match this batch.")


async def lock_untouched(
    db: AsyncSession, project_id: UUID, case_id: UUID
) -> tuple[User, ManagedTestCase] | None:
    """Lock only a first-version, unclaimed draft from this author's PR batch."""
    author = await resolve_author(db, project_id)
    case = await db.scalar(
        select(ManagedTestCase)
        .filter_by(
            id=case_id,
            project_id=project_id,
            author_id=author.id,
            ai_generated=True,
            pr_draft_decision="pending",
            status="draft",
            version=1,
            assignee_id=None,
            reviewer_id=None,
            approved_at=None,
            last_executed_at=None,
            lifecycle_state_changed_at=None,
        )
        .where(
            ManagedTestCase.generation_batch_id.in_(
                select(GenerationBatch.id).filter_by(
                    project_id=project_id, generation_mode=MODE, created_by_id=author.id
                )
            )
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if not case:
        return None
    # Accepting without edits leaves the case at draft v1. Require affirmative
    # evidence of creation and no other events, even after an audit purge.
    events = await db.execute(
        select(TestCaseAuditLog.action, TestCaseAuditLog.actor_id)
        .filter_by(entity_type="test_case", project_id=project_id, entity_id=case_id)
        .limit(2)
    )
    if events.all() != [("ai_generated", author.id)]:
        return None
    for model in (TestCaseComment, TestCaseReview):
        if await db.scalar(select(model.id).filter_by(test_case_id=case_id).limit(1)):
            return None
    return author, case


async def author_labels(
    db: AsyncSession, cases: list[ManagedTestCase]
) -> dict[UUID, str]:
    """Resolve sponsors once per page, including assigned cases, without copying names into history."""
    ids = {case.author_id for case in cases if case.ai_generated and case.author_id}
    if not ids:
        return {}
    sponsor = aliased(User)
    rows = await db.execute(
        select(
            User.id,
            User.pr_draft_project_id,
            sponsor.full_name,
            sponsor.username,
            sponsor.erased_at,
        )
        .join(sponsor, User.sponsor_user_id == sponsor.id)
        .where(
            User.id.in_(ids),
            User.pr_draft_project_id.is_not(None),
            User.principal_type == PRINCIPAL_AGENT,
        )
    )
    labels = {
        (
            uid,
            project,
        ): f"{NAME} · Sponsored by {erased_display(erased_at=erased, name=(name or '').strip() or username)}"
        for uid, project, name, username, erased in rows
    }
    return {
        case.id: labels[(case.author_id, case.project_id)]
        for case in cases
        if case.ai_generated
        and case.author_id
        and (case.author_id, case.project_id) in labels
    }
