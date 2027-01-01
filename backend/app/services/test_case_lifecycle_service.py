"""Authoritative lifecycle state machine for authored test cases.

Every public helper in this module stages database mutations only.  Routers own
the transaction boundary so state, review ownership, immutable snapshots, and
audit records are committed atomically.

W28 (TCM-02, owner decision OR-04): a project may or may not require a review
before a case is Active (``projects.require_case_review``, default off).
``ALLOWED_TRANSITIONS`` is the review-ON table and is unchanged; with review
off :data:`DIRECT_TRANSITIONS` is merged in (Draft / Needs update -> Active,
Active -> Draft). Every helper takes ``review_required`` as a keyword whose
default (``True``) is today's behaviour, so a caller that does not know the
project's setting keeps the governed flow. A VIEWER changes nothing; a QA lead
or admin may approve a case they wrote, with a reason. Deprecate, Archive and
Reinstate stay QA_LEAD or above (the W28 contract's amendment).

The role every check here reads is the role that decides in the CASE'S PROJECT:
the lower of the actor's instance role and their role in that project
(:func:`load_acting_role`). The routes' own minimum in a project is TESTER, so
until this module asked, an instance QA lead who was a TESTER in a project
claimed, approved, retired and took over reviews there.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from itertools import batched
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import and_, case as sql_case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_principals import is_draft_author
from app.core.permissions import LADDER, rank_index
from app.core.refusal_wording import role_label, role_needed_detail
from app.core.test_library_vocab import IMPORT_WARN_STATUS_IN_REVIEW
from app.models.postgres import (
    ManagedTestCase,
    ProjectMember,
    TestCaseComment,
    TestCaseLifecycleState,
    TestCaseRequirementLink,
    TestCaseReview,
    TestCaseVersion,
    User,
    UserRole,
)
from app.services import test_management_webhooks as webhooks
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services.test_management_audit_service import audit_event
from app.services.test_management_metrics_service import (
    stage_test_management_counter,
)


class LifecycleAction(str, Enum):
    REQUEST_REVIEW = "request_review"
    CLAIM_REVIEW = "claim_review"
    WITHDRAW_REVIEW = "withdraw_review"
    UNCLAIM = "unclaim"
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_CHANGES = "request_changes"
    ACTIVATE = "activate"
    FLAG_STALE = "flag_stale"
    REVISE = "revise"
    DEPRECATE = "deprecate"
    REINSTATE = "reinstate"
    ARCHIVE = "archive"


# Public so policy tests and API documentation can ratchet the contract.
ALLOWED_TRANSITIONS: dict[LifecycleAction, dict[str, str]] = {
    LifecycleAction.REQUEST_REVIEW: {
        TestCaseLifecycleState.DRAFT.value: TestCaseLifecycleState.REVIEW_REQUESTED.value,
        TestCaseLifecycleState.REJECTED.value: TestCaseLifecycleState.REVIEW_REQUESTED.value,
    },
    LifecycleAction.CLAIM_REVIEW: {
        TestCaseLifecycleState.REVIEW_REQUESTED.value: TestCaseLifecycleState.UNDER_REVIEW.value,
    },
    LifecycleAction.WITHDRAW_REVIEW: {
        TestCaseLifecycleState.REVIEW_REQUESTED.value: TestCaseLifecycleState.DRAFT.value,
    },
    LifecycleAction.UNCLAIM: {
        TestCaseLifecycleState.UNDER_REVIEW.value: TestCaseLifecycleState.REVIEW_REQUESTED.value,
    },
    LifecycleAction.APPROVE: {
        TestCaseLifecycleState.UNDER_REVIEW.value: TestCaseLifecycleState.APPROVED.value,
    },
    LifecycleAction.REJECT: {
        TestCaseLifecycleState.UNDER_REVIEW.value: TestCaseLifecycleState.REJECTED.value,
    },
    LifecycleAction.REQUEST_CHANGES: {
        TestCaseLifecycleState.UNDER_REVIEW.value: TestCaseLifecycleState.DRAFT.value,
    },
    LifecycleAction.ACTIVATE: {
        TestCaseLifecycleState.APPROVED.value: TestCaseLifecycleState.ACTIVE.value,
    },
    LifecycleAction.FLAG_STALE: {
        TestCaseLifecycleState.APPROVED.value: TestCaseLifecycleState.NEEDS_UPDATE.value,
        TestCaseLifecycleState.ACTIVE.value: TestCaseLifecycleState.NEEDS_UPDATE.value,
    },
    LifecycleAction.REVISE: {
        TestCaseLifecycleState.REJECTED.value: TestCaseLifecycleState.DRAFT.value,
        TestCaseLifecycleState.NEEDS_UPDATE.value: TestCaseLifecycleState.DRAFT.value,
    },
    LifecycleAction.DEPRECATE: {
        TestCaseLifecycleState.DRAFT.value: TestCaseLifecycleState.DEPRECATED.value,
        TestCaseLifecycleState.REJECTED.value: TestCaseLifecycleState.DEPRECATED.value,
        TestCaseLifecycleState.APPROVED.value: TestCaseLifecycleState.DEPRECATED.value,
        TestCaseLifecycleState.ACTIVE.value: TestCaseLifecycleState.DEPRECATED.value,
        TestCaseLifecycleState.NEEDS_UPDATE.value: TestCaseLifecycleState.DEPRECATED.value,
    },
    LifecycleAction.REINSTATE: {
        TestCaseLifecycleState.DEPRECATED.value: TestCaseLifecycleState.DRAFT.value,
        TestCaseLifecycleState.ARCHIVED.value: TestCaseLifecycleState.DRAFT.value,
    },
    LifecycleAction.ARCHIVE: {
        TestCaseLifecycleState.DEPRECATED.value: TestCaseLifecycleState.ARCHIVED.value,
    },
}

#: Merged into the table when the project does NOT require review (W28 TCM-02).
DIRECT_TRANSITIONS: dict[LifecycleAction, dict[str, str]] = {
    LifecycleAction.ACTIVATE: {
        TestCaseLifecycleState.DRAFT.value: TestCaseLifecycleState.ACTIVE.value,
        TestCaseLifecycleState.NEEDS_UPDATE.value: TestCaseLifecycleState.ACTIVE.value,
    },
    LifecycleAction.REVISE: {
        TestCaseLifecycleState.ACTIVE.value: TestCaseLifecycleState.DRAFT.value,
    },
}

#: Merged in when review IS required and the case was edited after its approval
#: (``managed_test_cases.edited_since_approval_version`` set, W28 TCM-01).
EDITED_AFTER_APPROVAL_TRANSITIONS: dict[LifecycleAction, dict[str, str]] = {
    LifecycleAction.REQUEST_REVIEW: {
        TestCaseLifecycleState.APPROVED.value: TestCaseLifecycleState.REVIEW_REQUESTED.value,
        TestCaseLifecycleState.ACTIVE.value: TestCaseLifecycleState.REVIEW_REQUESTED.value,
    },
}

REVIEWER_ROLES = {UserRole.QA_ENGINEER.value, UserRole.QA_LEAD.value, UserRole.ADMIN.value}
LEAD_ROLES = {UserRole.QA_LEAD.value, UserRole.ADMIN.value}
#: Every action's floor: a VIEWER changes nothing (W28, the API role gap).
EDITOR_ROLES = {
    UserRole.TESTER.value,
    UserRole.QA_ENGINEER.value,
    UserRole.QA_LEAD.value,
    UserRole.ADMIN.value,
}
#: Deprecate / Reinstate / Archive: LEAD_ROLES, as before W28 (the contract's
#: amendment keeps them QA_LEAD or above).
RETIRE_ACTIONS = {
    LifecycleAction.DEPRECATE,
    LifecycleAction.REINSTATE,
    LifecycleAction.ARCHIVE,
}
RETIRE_ROLES = LEAD_ROLES
REASON_REQUIRED_ACTIONS = {
    LifecycleAction.FLAG_STALE,
    LifecycleAction.DEPRECATE,
    LifecycleAction.REINSTATE,
    LifecycleAction.ARCHIVE,
}
DECISION_ACTIONS = {
    LifecycleAction.APPROVE,
    LifecycleAction.REJECT,
    LifecycleAction.REQUEST_CHANGES,
}
#: The decisions a project can require an electronic signature for (TM-4 A5).
SIGNED_ACTIONS = {LifecycleAction.APPROVE, LifecycleAction.REJECT}
#: The states from which a lead may approve a case they wrote (with a reason).
SELF_APPROVAL_SOURCES = (
    TestCaseLifecycleState.REVIEW_REQUESTED.value,
    TestCaseLifecycleState.UNDER_REVIEW.value,
)
LIFECYCLE_FLAG_KEY = "test_case_lifecycle_v2"

# ── W28 vocabularies (each in ONE module; tests and G-B import them) ──────────
VERSION_SOURCES = ("person", "ai", "api")
#: Out of new plans, coverage counts and the duplicate queue.
RETIRED_STATES = (
    TestCaseLifecycleState.DEPRECATED.value,
    TestCaseLifecycleState.ARCHIVED.value,
)
#: What a new plan picks by default (the AI plan's pinned rule).
RUNNABLE_STATES = (
    TestCaseLifecycleState.APPROVED.value,
    TestCaseLifecycleState.ACTIVE.value,
)
#: An edit of these marks "edited after approval" (review on, approved / active).
DEFINITION_FIELDS = ("steps", "expected_result", "preconditions")

VIEWER_REFUSAL = "Viewers cannot change test cases"
#: The acting role is the lower of the instance role and the role in the case's project, so both name the project.
RETIRE_REFUSAL = role_needed_detail(UserRole.QA_LEAD, in_project=True)
REVIEW_REFUSAL = role_needed_detail(UserRole.QA_ENGINEER, in_project=True, to="review test cases")
#: The short forms of the two above, for the tooltip of an action that is switched off.
RETIRE_BLOCKED_REASON = f"Needs the {role_label(UserRole.QA_LEAD)} role or higher in this project"
ROLE_BLOCKED_REASON = "Your role in this project does not allow this action"
SELF_APPROVAL_REASON_REQUIRED = "A reason is required to approve your own test case"


@dataclass(frozen=True)
class LifecycleTransitionResult:
    case: ManagedTestCase
    review: Optional[TestCaseReview] = None


#: Per request, on the actor the request authenticated: the role that decides
#: in each project already asked about ({project id: role value}).
_ACTING_ROLES_ATTR = "_lifecycle_acting_roles"
#: The instance roles this module gives more than editing to, short of ADMIN.
#: Only these can be lowered by a project role into something that matters here.
_LOWERABLE_ROLES = {UserRole.QA_ENGINEER.value, UserRole.QA_LEAD.value}


def _instance_role(user: User) -> str:
    role = user.role
    return role.value if isinstance(role, Enum) else str(role)


def _role_value(user: User, test_case: object = None) -> str:
    """The role that decides what ``user`` may do to ``test_case``.

    The lower of the instance role and the role in the case's project, once
    :func:`load_acting_role` has read it in this request. The instance role
    when it has not (no case named, or an actor that never came through a
    request).
    """
    instance = _instance_role(user)
    project_id = getattr(test_case, "project_id", None)
    held = getattr(user, _ACTING_ROLES_ATTR, None)
    if project_id is None or not isinstance(held, dict):
        return instance
    acting: str = held.get(project_id, instance)
    return acting


async def load_acting_role(
    db: AsyncSession, actor: User, project_id: Optional[uuid.UUID]
) -> str:
    """Read, once per request, the role that decides for ``actor`` in ``project_id``.

    The rule the user guide gives for every change in a project: the lower of
    the person's instance role and their role in that project decides.

    Not read for an instance ADMIN (the administrator rule), nor for a role
    this module gives nothing beyond editing: a TESTER cannot be lowered into
    less here, and the route's own project minimum answers for a member below
    TESTER. An actor with no membership row keeps the instance role: the
    caller's access guard has already answered for a person outside the
    project, and a background actor is a member of nothing.
    """
    instance = _instance_role(actor)
    if project_id is None or instance not in _LOWERABLE_ROLES:
        return instance
    held = getattr(actor, _ACTING_ROLES_ATTR, None)
    if not isinstance(held, dict):
        held = {}
        # Not guarded: a role that could not be recorded would be read as the
        # instance role by every check below, so a failure here fails the request.
        setattr(actor, _ACTING_ROLES_ATTR, held)
    if project_id not in held:
        held[project_id] = _lower_role(instance, await _project_role(db, actor.id, project_id))
    acting: str = held[project_id]
    return acting


async def _project_role(
    db: AsyncSession, actor_id: uuid.UUID, project_id: uuid.UUID
) -> Optional[str]:
    """The role stored for the actor in the project; None when they are not a member."""
    return (
        await db.execute(
            select(ProjectMember.role).where(
                ProjectMember.user_id == actor_id,
                ProjectMember.project_id == project_id,
            )
        )
    ).scalar_one_or_none()


def _lower_role(instance: str, in_project: object) -> str:
    """The lower of two roles by rank; a project role nobody knows is the lowest."""
    if in_project is None:
        return instance
    try:
        rank = rank_index(in_project.value if isinstance(in_project, Enum) else str(in_project))
    except ValueError:
        rank = 0
    return LADDER[min(rank_index(instance), rank)].value


def _conflict(detail: str | dict[str, object]) -> HTTPException:
    return HTTPException(status_code=409, detail=detail)


def _policy_snapshot(*, review_required: bool = True, self_approval: bool = False) -> dict:
    return {
        "author_cannot_approve": "unless_lead_with_reason",
        "decision_requires_current_claimant": True,
        "reviewer_roles": sorted(REVIEWER_ROLES),
        "lead_only_actions": ["archive", "deprecate", "reinstate"],
        "review_required": review_required,
        "self_approval": self_approval,
    }


def _can_withdraw(test_case: ManagedTestCase, actor: User) -> bool:
    return test_case.author_id == actor.id or _role_value(actor, test_case) in LEAD_ROLES


def _can_unclaim(test_case: ManagedTestCase, actor: User) -> bool:
    return test_case.reviewer_id == actor.id or _role_value(actor, test_case) in LEAD_ROLES


def transitions_for(
    *, review_required: bool, edited_after_approval: bool
) -> dict[LifecycleAction, dict[str, str]]:
    """The effective move table for one case, as a fresh copy.

    ``ALLOWED_TRANSITIONS`` (the review-ON table), plus ``DIRECT_TRANSITIONS``
    when the project does not require review, plus
    ``EDITED_AFTER_APPROVAL_TRANSITIONS`` when it does and the case was edited
    after its approval. Never mutates the module constants.
    """
    table: dict[LifecycleAction, dict[str, str]] = {
        action: dict(by_source) for action, by_source in ALLOWED_TRANSITIONS.items()
    }
    extras: list[dict[LifecycleAction, dict[str, str]]] = []
    if not review_required:
        extras.append(DIRECT_TRANSITIONS)
    elif edited_after_approval:
        extras.append(EDITED_AFTER_APPROVAL_TRANSITIONS)
    for extra in extras:
        for action, by_source in extra.items():
            table.setdefault(action, {}).update(by_source)
    return table


def _edited_after_approval(test_case: ManagedTestCase, review_required: bool) -> bool:
    marker = getattr(test_case, "edited_since_approval_version", None)
    return bool(review_required) and marker is not None


def pr_review_satisfied():
    """Extra SQL predicate for PR cases. Other case sources keep their own policy."""
    # Keep traceability's indexed project/key conditions conjunctive.
    return sql_case(
        (ManagedTestCase.pr_draft_decision.is_(None), True),
        else_=and_(
            ManagedTestCase.pr_draft_decision == "accepted",
            ManagedTestCase.status.in_(RUNNABLE_STATES),
            ManagedTestCase.approved_at.is_not(None),
            ManagedTestCase.edited_since_approval_version.is_(None),
        ),
    )


def pr_review_reason(test_case: ManagedTestCase) -> str | None:
    """Persisted on generation so deleting a snapshot cannot relax review."""
    decision = getattr(test_case, "pr_draft_decision", None)
    if decision == "pending":
        return "Accept this draft in Pull requests before requesting a human review."
    if decision == "rejected":
        return "This pull request draft was rejected and cannot become active."
    if decision == "accepted":
        return "Pull request cases require human approval before activation."
    return None


def _case_table(
    test_case: ManagedTestCase, review_required: bool
) -> dict[LifecycleAction, dict[str, str]]:
    reason = pr_review_reason(test_case)
    review_required = review_required or reason is not None
    table = transitions_for(
        review_required=review_required,
        edited_after_approval=_edited_after_approval(test_case, review_required),
    )
    if reason is not None:
        if test_case.pr_draft_decision != "accepted":
            for action in (LifecycleAction.REQUEST_REVIEW, LifecycleAction.APPROVE,
                           LifecycleAction.ACTIVATE, LifecycleAction.REVISE):
                table.pop(action, None)
        elif _edited_after_approval(test_case, True):
            table.pop(LifecycleAction.ACTIVATE, None)
    return table


def is_self_approval(test_case: ManagedTestCase, actor: User) -> bool:
    """A QA lead or admin approving a case they wrote (W28 TCM-02, with a reason).

    From ``review_requested`` (the claim folds into the approval), or from
    ``under_review`` when they hold the claim. A fake without a field is not one.
    """
    author_id = getattr(test_case, "author_id", None)
    actor_id = getattr(actor, "id", None)
    if author_id is None or actor_id is None or author_id != actor_id:
        return False
    if _role_value(actor, test_case) not in LEAD_ROLES:
        return False
    status = getattr(test_case, "status", None)
    if status not in SELF_APPROVAL_SOURCES:
        return False
    if status == TestCaseLifecycleState.REVIEW_REQUESTED.value:
        return True
    return bool(getattr(test_case, "reviewer_id", None) == actor_id)


def _target_status(
    test_case: ManagedTestCase,
    actor: User,
    action: LifecycleAction,
    table: dict[LifecycleAction, dict[str, str]],
) -> Optional[str]:
    """Where ``action`` moves the case for this actor, or None when it cannot."""
    target = table.get(action, {}).get(test_case.status)
    if (
        target is None
        and action == LifecycleAction.APPROVE
        and action in table
        and test_case.status == TestCaseLifecycleState.REVIEW_REQUESTED.value
        and is_self_approval(test_case, actor)
    ):
        return TestCaseLifecycleState.APPROVED.value
    return target


def version_source(actor) -> str:
    """``"api"`` for a request authenticated by an API key, else ``"person"``.

    The AI call sites pass ``source="ai"`` themselves (W28 TCM-04).
    """
    from app.core.deps import CREDENTIAL_KIND_API_KEY, credential_kind  # noqa: PLC0415

    if actor is not None and credential_kind(actor) == CREDENTIAL_KIND_API_KEY:
        return "api"
    return "person"


async def require_lifecycle_v2_enabled(
    db: AsyncSession,
    test_case: ManagedTestCase,
    actor: User,
) -> None:
    """Gate direct lifecycle APIs while the compatibility shims remain live."""
    from app.services.feature_flags import is_enabled

    enabled = await is_enabled(
        LIFECYCLE_FLAG_KEY,
        db=db,
        project_id=test_case.project_id,
        user=actor,
    )
    if not enabled:
        raise HTTPException(
            status_code=404,
            detail=(
                "Direct test-case lifecycle endpoints are disabled for this "
                "project; use the compatibility review endpoints"
            ),
        )


async def lifecycle_actions_for(
    db: AsyncSession,
    test_case: ManagedTestCase,
    actor: User,
    *,
    review_required: Optional[bool] = None,
) -> list[str]:
    """Return advertised direct actions only when lifecycle v2 is enabled.

    ``review_required`` None reads the project's setting (only when the flag
    is on: a flag-off answer is ``[]`` before anything else, as before W28).
    """
    from app.services.feature_flags import is_enabled

    if not await is_enabled(
        LIFECYCLE_FLAG_KEY,
        db=db,
        project_id=test_case.project_id,
        user=actor,
    ):
        return []
    if review_required is None:
        from app.services.test_case_review_policy import (  # noqa: PLC0415
            project_requires_case_review,
        )

        review_required = await project_requires_case_review(db, test_case.project_id)
    await load_acting_role(db, actor, test_case.project_id)
    return allowed_actions_for(test_case, actor, review_required=review_required)


async def requirement_links_of(db: AsyncSession, case_id: uuid.UUID) -> list[dict]:
    """The case's requirement links as a version keeps them, by key (TM-3 V5)."""
    return (await requirement_links_of_cases(db, [case_id]))[case_id]


#: How many cases one statement of :func:`requirement_links_of_cases` asks for.
LINKED_CASES_PER_QUERY = 10_000


async def requirement_links_of_cases(db: AsyncSession, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict]]:
    """``requirement_links_of`` for several cases, a batch per statement; a case without links has an empty list."""
    link = TestCaseRequirementLink
    found: dict[uuid.UUID, list[dict]] = {case_id: [] for case_id in case_ids}
    rows: list[Any] = []
    # A statement takes 32,767 parameters, and an export asks for 50,000 cases.
    for ids in batched(case_ids, LINKED_CASES_PER_QUERY):
        rows += (
            await db.execute(
                select(link.test_case_id, link.requirement_key, link.requirement_key_norm, link.requirement_title,
                       link.link_type)
                .where(link.test_case_id.in_(ids))
                .order_by(link.requirement_key_norm)
            )
        ).all()
    for case_id, key, norm, title, link_type in rows:
        found[case_id].append({
            "requirement_key": key,
            "requirement_key_norm": norm,
            "requirement_title": title,
            "link_type": link_type,
        })
    return found


def stage_test_case_snapshot(
    db: AsyncSession,
    test_case: ManagedTestCase,
    *,
    actor_id: Optional[uuid.UUID],
    change_type: str,
    change_summary: Optional[str],
    requirement_links: list[dict],
    changed_fields: Optional[list[str]] = None,
    source: Optional[str] = None,
) -> TestCaseVersion:
    """Stage a complete immutable snapshot at ``test_case.version``.

    ``source`` (W28 TCM-04) is ``person`` / ``ai`` / ``api`` (VERSION_SOURCES),
    or None when the caller does not know; the snapshot also keeps the case's
    owner (``assignee_id``) at this version.

    ``requirement_links`` (TM-3 V5) has no default, so a new caller cannot
    forget it: ``await requirement_links_of(db, test_case.id)`` for a case that
    exists, ``[]`` for one created in this transaction. Linking a requirement
    does not save a version; the next save keeps the links as they are then.
    Neither does moving the case to another folder (TM-6 L1): ``folder_id`` is
    the folder it is in when the version is saved.
    """
    version = TestCaseVersion(
        test_case_id=test_case.id,
        version=test_case.version,
        title=test_case.title,
        description=getattr(test_case, "description", None),
        objective=getattr(test_case, "objective", None),
        preconditions=getattr(test_case, "preconditions", None),
        steps=getattr(test_case, "steps", None),
        parameters=getattr(test_case, "parameters", None),
        expected_result=getattr(test_case, "expected_result", None),
        test_data=getattr(test_case, "test_data", None),
        test_type=getattr(test_case, "test_type", None),
        priority=getattr(test_case, "priority", None),
        severity=getattr(test_case, "severity", None),
        feature_area=getattr(test_case, "feature_area", None),
        suite_name=getattr(test_case, "suite_name", None),
        test_suite_id=getattr(test_case, "test_suite_id", None),
        folder_id=getattr(test_case, "folder_id", None),
        custom_fields=getattr(test_case, "custom_fields", None),
        file_ids=getattr(test_case, "file_ids", None),
        external_ref=getattr(test_case, "external_ref", None),
        tags=getattr(test_case, "tags", None),
        estimated_duration_minutes=getattr(test_case, "estimated_duration_minutes", None),
        is_automated=getattr(test_case, "is_automated", None),
        automation_status=getattr(test_case, "automation_status", None),
        test_fingerprint=getattr(test_case, "test_fingerprint", None),
        status=test_case.status,
        changed_by_id=actor_id,
        change_summary=change_summary,
        change_type=change_type,
        changed_fields=changed_fields,
        source=source,
        assignee_id=getattr(test_case, "assignee_id", None),
        requirement_links=requirement_links,
    )
    db.add(version)
    return version


def allowed_actions_for(
    test_case: ManagedTestCase,
    actor: User,
    *,
    review_required: bool = True,
) -> list[str]:
    """Return actions this actor can currently attempt without database I/O.

    ``review_required`` is the project's setting; the default (True) is the
    governed table every caller had before W28.
    """
    role = _role_value(actor, test_case)
    if role not in EDITOR_ROLES:
        return []
    if pr_review_reason(test_case):
        from app.services.change_request_settings import human_sponsor

        if not human_sponsor(actor):
            return []
    table = _case_table(test_case, review_required)
    self_approval = is_self_approval(test_case, actor)
    actions: list[str] = []
    for action in table:
        if _target_status(test_case, actor, action, table) is None:
            continue
        if action in {LifecycleAction.CLAIM_REVIEW, *DECISION_ACTIONS} and role not in REVIEWER_ROLES:
            continue
        if action in RETIRE_ACTIONS and role not in RETIRE_ROLES:
            continue
        if action == LifecycleAction.APPROVE and self_approval:
            actions.append(action.value)
            continue
        if action in DECISION_ACTIONS and test_case.reviewer_id != actor.id:
            continue
        if action == LifecycleAction.UNCLAIM and not _can_unclaim(test_case, actor):
            continue
        if action == LifecycleAction.APPROVE and test_case.author_id == actor.id:
            continue
        if action == LifecycleAction.WITHDRAW_REVIEW and not _can_withdraw(test_case, actor):
            continue
        actions.append(action.value)
    return actions


def reason_required_actions_for(
    test_case: ManagedTestCase,
    actor: User,
    *,
    review_required: bool = True,
) -> list[str]:
    """The allowed actions that need a reason FOR THIS ACTOR, in allowed order.

    ``REASON_REQUIRED_ACTIONS``, plus ``approve`` when it is a lead's
    self-approval.
    """
    reasoned = {action.value for action in REASON_REQUIRED_ACTIONS}
    if is_self_approval(test_case, actor):
        reasoned.add(LifecycleAction.APPROVE.value)
    return [
        action
        for action in allowed_actions_for(test_case, actor, review_required=review_required)
        if action in reasoned
    ]


def transition_availability_for(
    test_case: ManagedTestCase,
    actor: User,
    *,
    review_required: bool = True,
) -> list[dict]:
    """Return the direct-array API contract for every lifecycle action."""
    allowed = set(allowed_actions_for(test_case, actor, review_required=review_required))
    table = _case_table(test_case, review_required)
    is_viewer = _role_value(actor, test_case) not in EDITOR_ROLES
    self_approval = is_self_approval(test_case, actor)
    result: list[dict] = []
    for action in LifecycleAction:
        is_allowed = action.value in allowed
        blocked_reason: Optional[str] = None
        if not is_allowed:
            if is_viewer:
                blocked_reason = VIEWER_REFUSAL
            elif _target_status(test_case, actor, action, table) is None:
                if pr_review_reason(test_case) and action in {LifecycleAction.REQUEST_REVIEW, LifecycleAction.ACTIVATE}:
                    blocked_reason = pr_review_reason(test_case)
                elif (
                    review_required
                    and test_case.status in DIRECT_TRANSITIONS.get(action, {})
                    and action == LifecycleAction.ACTIVATE
                ):
                    blocked_reason = "Review is required in this project: request a review first"
                else:
                    blocked_reason = f"Not available from {test_case.status}"
            elif action == LifecycleAction.APPROVE and test_case.author_id == actor.id:
                blocked_reason = "Authors cannot approve their own test cases"
            elif action in DECISION_ACTIONS:
                blocked_reason = "Only the current claimant may perform this action"
            elif action == LifecycleAction.UNCLAIM:
                blocked_reason = "Only the current claimant or a lead may unclaim"
            elif action in RETIRE_ACTIONS:
                blocked_reason = RETIRE_BLOCKED_REASON
            else:
                blocked_reason = ROLE_BLOCKED_REASON
        result.append(
            {
                "action": action.value,
                "allowed": is_allowed,
                "blocked_reason": blocked_reason,
                "requires_reason": action in REASON_REQUIRED_ACTIONS
                or (action == LifecycleAction.APPROVE and self_approval),
            }
        )
    return result


async def _lock_case(db: AsyncSession, case_id: uuid.UUID) -> ManagedTestCase:
    case = (
        await db.execute(
            select(ManagedTestCase)
            .where(ManagedTestCase.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    return case


def _refuse_stale(test_case: ManagedTestCase, expected_version: Optional[int]) -> None:
    """409 when the caller read another version of the case than the one that is stored now."""
    if expected_version is not None and test_case.version != expected_version:
        raise _conflict(
            {
                "current_version": test_case.version,
                "expected_version": expected_version,
                "message": "Test case changed; refresh before applying this action",
            }
        )


async def _open_review(
    db: AsyncSession,
    case_id: uuid.UUID,
    *,
    status: str,
) -> Optional[TestCaseReview]:
    return (
        await db.execute(
            select(TestCaseReview)
            .where(
                TestCaseReview.test_case_id == case_id,
                TestCaseReview.status == status,
            )
            .order_by(TestCaseReview.created_at.asc())
            .limit(1)
            .with_for_update()
        )
    ).scalars().first()


async def transition(
    db: AsyncSession,
    case_id: uuid.UUID,
    action: LifecycleAction | str,
    actor: User,
    *,
    reason: Optional[str] = None,
    notes: Optional[str] = None,
    changed_fields: Optional[list[str]] = None,
    expected_version: Optional[int] = None,
    review_required: bool = True,
    signing: Optional[signatures.Signing] = None,
    announce: bool = True,
    _rejecting_pr_draft: bool = False,
) -> LifecycleTransitionResult:
    """Stage one validated lifecycle transition under a row lock.

    ``signing`` (TM-4 A5) is the electronic signature an approval or a
    rejection carries. A project that requires signatures refuses one
    without it. ``announce=False``: no ``test_case.status_changed`` webhook, for
    the cases that the undo of an import retires (it sends one of its own).

    ``review_required`` is the project's setting (W28 TCM-02); the default is
    the governed table every caller had before W28. The order of the checks is
    pinned by the tests: an unknown action, then the reason (before the lock),
    the lock, a stale ``expected_version``, a move the table does not allow,
    and only then the roles.
    """
    if is_draft_author(actor):
        raise HTTPException(403, "The draft author cannot perform case lifecycle actions.")
    try:
        action = LifecycleAction(action)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Unknown lifecycle action: {action}") from exc

    normalized_reason = (reason or "").strip() or None
    if normalized_reason is not None and len(normalized_reason) > 500:
        raise HTTPException(status_code=422, detail="reason must be at most 500 characters")
    if action == LifecycleAction.FLAG_STALE and normalized_reason is not None and len(normalized_reason) > 100:
        raise HTTPException(
            status_code=422,
            detail="reason must be at most 100 characters for flag_stale",
        )
    if action in REASON_REQUIRED_ACTIONS and normalized_reason is None:
        raise HTTPException(status_code=422, detail=f"reason is required for {action.value}")

    test_case = await _lock_case(db, case_id)
    if pr_review_reason(test_case):
        review_required = True
        from app.services.change_request_settings import human_sponsor

        if not human_sponsor(actor):
            raise HTTPException(403, "Only people can review pull request cases.")
    _refuse_stale(test_case, expected_version)
    old_status = test_case.status
    table = _case_table(test_case, review_required)
    # A read, before the first question a role answers (a lead's approval of
    # their own case is a move only a lead OF THIS PROJECT has).
    await load_acting_role(db, actor, test_case.project_id)
    new_status = _target_status(test_case, actor, action, table)
    # Only the generation service opens this review to record its atomic
    # request / claim / reject sequence. It grants no approval or activation.
    if (_rejecting_pr_draft and action == LifecycleAction.REQUEST_REVIEW
            and test_case.pr_draft_decision == "pending"):
        new_status = ALLOWED_TRANSITIONS[action].get(old_status)
    if new_status is None:
        raise HTTPException(
            status_code=409,
            detail={
                "current_state": old_status,
                "attempted_action": action.value,
                "allowed_actions": allowed_actions_for(
                    test_case, actor, review_required=review_required
                ),
            },
        )

    role = _role_value(actor, test_case)
    if role not in EDITOR_ROLES:
        raise HTTPException(status_code=403, detail=VIEWER_REFUSAL)
    if action in {LifecycleAction.CLAIM_REVIEW, *DECISION_ACTIONS} and role not in REVIEWER_ROLES:
        raise HTTPException(status_code=403, detail=REVIEW_REFUSAL)
    if action in RETIRE_ACTIONS and role not in RETIRE_ROLES:
        raise HTTPException(status_code=403, detail=RETIRE_REFUSAL)
    self_approval = False
    if action == LifecycleAction.APPROVE and test_case.author_id == actor.id:
        if role in LEAD_ROLES and old_status in SELF_APPROVAL_SOURCES:
            if not is_self_approval(test_case, actor):
                # Under review, claimed by someone else: theirs to decide.
                raise HTTPException(status_code=403, detail="Only the current claimant may decide")
            approval_reason = normalized_reason or (notes or "").strip()
            if not approval_reason:
                raise HTTPException(status_code=422, detail=SELF_APPROVAL_REASON_REQUIRED)
            # The audit reason and the version summary are 500 characters.
            normalized_reason = normalized_reason or approval_reason[:500]
            self_approval = True
        else:
            raise HTTPException(status_code=403, detail="A test case author cannot approve their own case")
    signed = action in SIGNED_ACTIONS
    if signed:
        await signatures.require_signature(db, test_case.project_id, signing, actor)

    now = datetime.now(timezone.utc)
    review: Optional[TestCaseReview] = None

    if self_approval and old_status == TestCaseLifecycleState.REVIEW_REQUESTED.value:
        # A lead approving their own case straight from Review requested: the
        # pending review row is decided in THIS transition (one version, one
        # audit row; no separate claim version).
        review = await _open_review(db, case_id, status="pending")
        if review is None:
            raise _conflict("No pending review is available to approve")
        review.status = "approved"
        review.reviewer_id = actor.id
        review.human_notes = notes or normalized_reason
        review.reviewed_at = now
        test_case.reviewer_id = None
    elif action == LifecycleAction.REQUEST_REVIEW:
        if await _open_review(db, case_id, status="pending") is not None:
            raise _conflict("A pending review already exists")
        review = TestCaseReview(
            test_case_id=case_id,
            requested_by_id=actor.id,
            status="pending",
        )
        db.add(review)
    elif action == LifecycleAction.CLAIM_REVIEW:
        review = await _open_review(db, case_id, status="pending")
        if review is None:
            raise _conflict("No pending review is available to claim")
        review.status = "in_progress"
        review.reviewer_id = actor.id
        test_case.reviewer_id = actor.id
    elif action == LifecycleAction.WITHDRAW_REVIEW:
        review = await _open_review(db, case_id, status="pending")
        if review is None:
            raise _conflict("No pending review is available to withdraw")
        if not _can_withdraw(test_case, actor):
            raise HTTPException(
                status_code=403,
                detail="Only the author or a lead may withdraw this review",
            )
        review.status = "changes_requested"
        review.human_notes = notes or "Review withdrawn"
        review.reviewed_at = now
    elif action in DECISION_ACTIONS or action == LifecycleAction.UNCLAIM:
        review = await _open_review(db, case_id, status="in_progress")
        if review is None:
            raise _conflict("No claimed review exists")
        if action == LifecycleAction.UNCLAIM:
            if not _can_unclaim(test_case, actor):
                raise HTTPException(
                    status_code=403,
                    detail="Only the current claimant or a lead may unclaim",
                )
        elif review.reviewer_id != actor.id or test_case.reviewer_id != actor.id:
            raise HTTPException(status_code=403, detail="Only the current claimant may decide")
        if action == LifecycleAction.UNCLAIM:
            review.status = "pending"
            review.reviewer_id = None
        else:
            review.status = {
                LifecycleAction.APPROVE: "approved",
                LifecycleAction.REJECT: "rejected",
                LifecycleAction.REQUEST_CHANGES: "changes_requested",
            }[action]
            review.human_notes = (notes or normalized_reason) if self_approval else notes
            review.reviewed_at = now
        test_case.reviewer_id = None

    await _stage_change(
        db, test_case, actor, action, new_status, role, now, normalized_reason,
        notes=notes, changed_fields=changed_fields, source=version_source(actor),
        policy=_policy_snapshot(review_required=bool(review_required), self_approval=self_approval),
        announce=announce,
    )
    if signed:
        await signatures.sign(
            db, signing, actor, project_id=test_case.project_id, entity_type=signature_vocab.CASE,
            entity_id=test_case.id, label=test_case.title, action=action.value, version=test_case.version,
        )
    return LifecycleTransitionResult(case=test_case, review=review)


async def retire_untouched_pr_draft(
    db: AsyncSession, project_id: uuid.UUID, case_id: uuid.UUID, *, closed: bool
) -> bool:
    """Job-only retirement. Both the actor and the case come from locked rows."""
    from app.services.pr_draft_author import lock_untouched

    eligible = await lock_untouched(db, project_id, case_id)
    if eligible is None:
        return False
    author, draft = eligible
    reason = "Pull request closed without merging" if closed else "Replaced by newer pull request drafts"
    await _stage_change(
        db, draft, author, LifecycleAction.DEPRECATE, TestCaseLifecycleState.DEPRECATED.value,
        UserRole.AGENT.value, datetime.now(timezone.utc), reason,
        source="ai", policy={"rule": "own_untouched_pr_draft", "replaced": not closed},
    )
    return True


PR_EVIDENCE_CHANGED = "Cited pull request lines changed. Check the case against the latest commit."


async def flag_changed_pr_evidence(db: AsyncSession, case: ManagedTestCase, author: User) -> None:
    """Only the drafting job, after comparing locked, accepted case evidence."""
    if (not is_draft_author(author) or author.pr_draft_project_id != case.project_id
            or not case.ai_generated or case.pr_draft_decision != "accepted"):
        raise ValueError("Expected an accepted pull request case in the author's project.")
    if case.status in RUNNABLE_STATES:
        await _stage_change(
            db, case, author, LifecycleAction.FLAG_STALE, TestCaseLifecycleState.NEEDS_UPDATE.value,
            UserRole.AGENT.value, datetime.now(timezone.utc), PR_EVIDENCE_CHANGED,
            source="ai", policy={"rule": "pr_cited_lines_changed"},
        )
    elif (case.status in {"draft", "review_requested", "under_review"}
          and case.needs_update_reason != PR_EVIDENCE_CHANGED):
        case.needs_update_reason = PR_EVIDENCE_CHANGED
        db.add(TestCaseComment(test_case_id=case.id, author_id=author.id,
                               content=PR_EVIDENCE_CHANGED, comment_type="review"))
        await audit_event(db, "test_case", case.id, case.project_id, "commented", author,
                          reason=PR_EVIDENCE_CHANGED, policy_snapshot={"rule": "pr_cited_lines_changed"})
        await db.flush()


#: TM-1 I1: what an administrator's migration import does to a status. Not a
#: ``LifecycleAction``: no person or route can ask for it on a case.
STATUS_IMPORTED = "status_imported"
#: The statuses a file can give a case. A review is people's work and has rows of its own, so it cannot come from one.
IMPORTABLE_STATUSES: tuple[str, ...] = tuple(
    state.value for state in TestCaseLifecycleState
    if state not in (TestCaseLifecycleState.REVIEW_REQUESTED, TestCaseLifecycleState.UNDER_REVIEW)
)


#: What only an approval or a rejection gives a case here: a project can ask for a signature on both.
DECIDED_STATUSES: frozenset[str] = frozenset({*RUNNABLE_STATES, TestCaseLifecycleState.REJECTED.value})


def status_is_reviewed(test_case: Any) -> bool:
    """A person's review decides this case's status (its own review, or a pull request case's), so a file cannot."""
    return test_case.status not in IMPORTABLE_STATUSES or getattr(test_case, "pr_draft_decision", None) is not None


async def import_status(
    db: AsyncSession, test_case: ManagedTestCase, new_status: str, actor: User, *, reason: str, announce: bool,
) -> None:
    """Give a case the status its file has, past the lifecycle's rules (TM-1 I1, decision D1).

    Only the import's migration option calls this, for an administrator, with
    the case locked. It saves a version and one audit row that names the file
    and says which rule was used. Nobody approved the case here, so an
    imported ``approved`` has no approver and no approval date. 409 for a case
    whose status a review decides, 403 for an approval or a rejection in a
    project that asks for a signature on them: a file cannot sign.

    ``announce``: also send the ``test_case.status_changed`` webhook. A case
    the same import created is announced by the import's own event.
    """
    if new_status not in IMPORTABLE_STATUSES:
        raise ValueError(f"{new_status} cannot be imported")
    if test_case.status == new_status:
        return
    if status_is_reviewed(test_case):
        raise HTTPException(status_code=409, detail=IMPORT_WARN_STATUS_IN_REVIEW)
    if new_status in DECIDED_STATUSES:
        await signatures.require_signature(db, test_case.project_id, None, actor)
    await _stage_change(
        db, test_case, actor, STATUS_IMPORTED, new_status, UserRole.ADMIN.value, datetime.now(timezone.utc),
        reason, source=version_source(actor), policy={"rule": "import_migration"}, announce=announce,
    )


async def _stage_change(
    db: AsyncSession, test_case: ManagedTestCase, actor: User, action: LifecycleAction | str,
    new_status: str, role: str, now: datetime, normalized_reason: Optional[str],
    *, source: str, policy: dict, notes: Optional[str] = None,
    changed_fields: Optional[list[str]] = None, announce: bool = True,
) -> None:
    """Single status writer for validated transitions (and the import's) under the case lock."""
    old_status = test_case.status
    name = action.value if isinstance(action, LifecycleAction) else action
    #: the state an imported status puts the case in, with that state's own facts
    imported = new_status if action == STATUS_IMPORTED else None
    test_case.status = new_status
    test_case.lifecycle_state_changed_at = now
    test_case.version += 1
    # "Edited after approval" (W28 TCM-01): an approval settles it, and so does
    # leaving Approved / Active. Activate keeps it.
    if getattr(test_case, "edited_since_approval_version", None) is not None and (
        action == LifecycleAction.APPROVE or new_status not in RUNNABLE_STATES
    ):
        test_case.edited_since_approval_version = None

    if action == LifecycleAction.APPROVE:
        test_case.approved_at = now
        test_case.approved_by_id = actor.id
        if getattr(test_case, "needs_update_reason", None) == PR_EVIDENCE_CHANGED:
            test_case.needs_update_reason = None
    if action == LifecycleAction.FLAG_STALE or imported == TestCaseLifecycleState.NEEDS_UPDATE.value:
        test_case.needs_update_reason = (normalized_reason or "")[:100] or None
    elif action in {LifecycleAction.REVISE, LifecycleAction.REINSTATE} or imported:
        test_case.needs_update_reason = None
    if action == LifecycleAction.DEPRECATE or imported == TestCaseLifecycleState.DEPRECATED.value:
        test_case.deprecation_reason = normalized_reason
        test_case.deprecated_at = now
        test_case.deprecated_by_id = actor.id
    elif action == LifecycleAction.ARCHIVE or imported == TestCaseLifecycleState.ARCHIVED.value:
        test_case.archived_at = now
        test_case.archived_by_id = actor.id
    elif action == LifecycleAction.REINSTATE or imported:
        test_case.deprecation_reason = None
        test_case.deprecated_at = None
        test_case.deprecated_by_id = None
        test_case.archived_at = None
        test_case.archived_by_id = None

    stage_test_case_snapshot(
        db,
        test_case,
        actor_id=actor.id,
        change_type=name,
        change_summary=normalized_reason or notes or name.replace("_", " ").title(),
        changed_fields=sorted(set(changed_fields or []) | {"status"}),
        source=source,
        requirement_links=await requirement_links_of(db, test_case.id),
    )
    await audit_event(
        db,
        "test_case",
        test_case.id,
        test_case.project_id,
        name,
        actor,
        old_values={"status": old_status},
        new_values={"status": new_status},
        details=notes,
        reason=normalized_reason,
        policy_snapshot=policy,
        transition_from=old_status,
        transition_to=new_status,
    )
    stage_test_management_counter(
        db,
        "transition",
        (str(test_case.project_id), old_status, new_status, role),
    )
    await db.flush()
    if announce:
        await webhooks.case_status_changed(
            db, test_case, previous_status=old_status, action=name, changed_at=now,
        )


async def auto_claim_and_decide(
    db: AsyncSession,
    case_id: uuid.UUID,
    action: LifecycleAction | str,
    actor: User,
    *,
    notes: Optional[str] = None,
    expected_version: Optional[int] = None,
    signing: Optional[signatures.Signing] = None,
) -> LifecycleTransitionResult:
    """Compatibility shim: atomically claim ``review_requested`` then decide.

    ``expected_version`` is the version before the claim, which saves one of
    its own under the same lock.
    """
    try:
        action = LifecycleAction(action)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Unknown lifecycle action: {action}") from exc
    if action not in DECISION_ACTIONS:
        raise HTTPException(status_code=422, detail="action must be approve|reject|request_changes")
    test_case = await _lock_case(db, case_id)
    _refuse_stale(test_case, expected_version)
    if test_case.status == TestCaseLifecycleState.REVIEW_REQUESTED.value:
        await transition(db, case_id, LifecycleAction.CLAIM_REVIEW, actor)
    return await transition(db, case_id, action, actor, notes=notes, signing=signing)
