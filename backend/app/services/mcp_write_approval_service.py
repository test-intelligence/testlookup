"""Human approval boundary for sensitive MCP writes.

An MCP credential may propose and later consume an approval, but it cannot
approve it. Approval is an explicit decision from a different signed-in web
session plus a fresh, replay-protected MFA factor. A person has
``APPROVAL_TTL`` to decide; the assistant then has ``CARRY_OUT_TTL`` from the
approval to carry the change out. Receipts bind the proposer,
credential scope, project, action, canonical arguments and a server-read
target-state digest. The original REST mutation revalidates and locks that
state while recording execution in its own transaction.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import credential_context
from app.core.agent_principals import is_agent
from app.core.permissions import Permission
from app.core.config import settings
from app.core.deps import holds_role_for_project_write, resolve_project_scope
from app.models.postgres import (
    AIAnalysis,
    ChangeRequest,
    ChangeSnapshot,
    ChangeRequestSettings,
    AgentConfig,
    FlakyQuarantineRequest,
    McpWriteApproval,
    NotificationTransitionPolicy,
    Project,
    Release,
    SettingsAuditLog,
    TestCase,
    TestRun,
    User,
    UserRole,
)
from app.services import mcp_test_management_writes as test_management_writes
from app.services import mfa_service

#: How long a person has to approve, from the moment the assistant asked.
APPROVAL_TTL = timedelta(minutes=5)
#: How long the assistant then has to carry the approved change out, from the moment of approval (issue 984).
#: With one shared deadline, an approval given in the last seconds left the assistant no time to repeat its call.
#: After approving, the person goes back to the assistant and asks it to continue, and the assistant makes two
#: requests; a chat client can take a minute or more over that. Ten minutes covers it, and the longer window is
#: safe to give: the receipt is still single-use, bound to the same arguments, and refused if the target changed.
CARRY_OUT_TTL = timedelta(minutes=10)
EXECUTION_HEADER = "X-MCP-Write-Approval"
# Inline agent input alone may be 256 KiB. Keep a bounded allowance for its
# canonical envelope and configuration while the review and the carry-out
# window are live (at most ``APPROVAL_TTL + CARRY_OUT_TTL``).
MAX_ARGUMENT_BYTES = 384 * 1024
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SENSITIVE_KEYS = frozenset({
    "authorization", "password", "secret", "apikey", "accesstoken",
    "refreshtoken", "privatekey", "clientsecret",
})


@dataclass(frozen=True)
class ActionSpec:
    title: str
    role: UserRole
    allowed_keys: frozenset[str]
    dispatch_keys: frozenset[str]


_DRAFT_IDS = frozenset({"project_id", "change_request_id", "snapshot_id"})
_DRAFT_ARGS = _DRAFT_IDS | {"revision"}

ACTION_SPECS: dict[str, ActionSpec] = {
    "pr_drafts.request": ActionSpec(
        "Request draft tests for a pull request", UserRole.QA_ENGINEER, _DRAFT_ARGS, _DRAFT_ARGS,
    ),
    "quarantine.approve": ActionSpec(
        "Approve quarantine", UserRole.QA_LEAD,
        frozenset({"request_id", "notes", "quarantine_duration_days"}),
        frozenset({"request_id", "notes", "quarantine_duration_days"}),
    ),
    "quarantine.reject": ActionSpec(
        "Reject quarantine", UserRole.QA_LEAD, frozenset({"request_id", "notes"}),
        frozenset({"request_id", "notes"}),
    ),
    "quarantine.release": ActionSpec(
        "Release quarantine", UserRole.QA_LEAD, frozenset({"request_id", "reason"}),
        frozenset({"request_id", "reason"}),
    ),
    "quarantine.promote": ActionSpec(
        "Bulk-promote quarantines", UserRole.QA_LEAD,
        frozenset({"project_id", "candidates"}),
        frozenset({"project_id", "candidates"}),
    ),
    "classification.correct": ActionSpec(
        "Correct failure classification", UserRole.QA_ENGINEER,
        frozenset({
            "project_id", "fingerprint", "analysis_id", "corrected_category",
            "rating", "comment", "corrected_root_cause",
        }),
        frozenset({
            "analysis_id", "rating", "corrected_category", "comment",
            "corrected_root_cause",
        }),
    ),
    "classification.outcome": ActionSpec(
        "Record fix outcome", UserRole.QA_ENGINEER,
        frozenset({"project_id", "fingerprint", "outcome", "reference", "comment"}),
        frozenset({"project_id", "fingerprint", "outcome", "reference", "comment"}),
    ),
    "failure.assign": ActionSpec(
        "Assign failure", UserRole.QA_LEAD,
        frozenset({"test_case_id", "new_assignee_user_id"}),
        frozenset({"test_case_id", "new_assignee_user_id"}),
    ),
    "notifications.transition_policy": ActionSpec(
        "Change notification policy", UserRole.QA_LEAD,
        frozenset({
            "project_id", "transitions_enabled", "per_run_events_enabled",
            "enabled_events", "consecutive_failure_threshold",
        }),
        frozenset({
            "project_id", "transitions_enabled", "per_run_events_enabled",
            "enabled_events", "consecutive_failure_threshold",
        }),
    ),
    "compliance.generate": ActionSpec(
        "Generate compliance pack", UserRole.QA_LEAD,
        frozenset({"release_id", "notes", "retention_days"}),
        frozenset({"release_id", "notes", "retention_days"}),
    ),
    "agent.invoke": ActionSpec(
        "Invoke agent", UserRole.QA_ENGINEER,
        frozenset({
            "agent_id", "project_id", "test_run_id", "mode", "config_overrides",
            "payload",
        }),
        frozenset({
            "agent_id", "project_id", "test_run_id", "mode", "config_overrides",
            "payload",
        }),
    ),
    "release.evaluate": ActionSpec(
        "Evaluate release gate", UserRole.QA_LEAD, frozenset({"release_id"}),
        frozenset({"release_id"}),
    ),
    "report.share": ActionSpec(
        "Create public report link", UserRole.QA_LEAD,
        frozenset({"run_id", "expiry_days", "layout"}),
        frozenset({"run_id", "expiry_days", "layout"}),
    ),
    # TM-8 W2: what may be proposed, and why the rest may not, is in ``mcp_test_management_writes``.
    "case.create": ActionSpec(
        "Create a draft test case", UserRole.QA_ENGINEER,
        test_management_writes.FIELDS["case.create"], test_management_writes.FIELDS["case.create"],
    ),
    "case.update": ActionSpec(
        "Edit a test case", UserRole.QA_ENGINEER,
        test_management_writes.FIELDS["case.update"], test_management_writes.FIELDS["case.update"],
    ),
    "plan_run.record_result": ActionSpec(
        "Record a test plan result", UserRole.QA_ENGINEER,
        test_management_writes.FIELDS["plan_run.record_result"], test_management_writes.FIELDS["plan_run.record_result"],
    ),
}

_UUID_ARGUMENTS: dict[str, frozenset[str]] = {
    "pr_drafts.request": _DRAFT_IDS,
    "quarantine.approve": frozenset({"request_id"}),
    "quarantine.reject": frozenset({"request_id"}),
    "quarantine.release": frozenset({"request_id"}),
    "quarantine.promote": frozenset({"project_id"}),
    "classification.correct": frozenset({"project_id", "analysis_id"}),
    "classification.outcome": frozenset({"project_id"}),
    "failure.assign": frozenset({"test_case_id", "new_assignee_user_id"}),
    "notifications.transition_policy": frozenset({"project_id"}),
    "compliance.generate": frozenset({"release_id"}),
    "agent.invoke": frozenset({"project_id", "test_run_id"}),
    "release.evaluate": frozenset({"release_id"}),
    "report.share": frozenset({"run_id"}),
    **test_management_writes.IDS,
}


class ApprovalRefused(ValueError):
    """A stable refusal code safe to return to an MCP or browser client.

    ``message`` replaces the code's usual sentence, where the reason depends on the target or the values.
    """

    def __init__(self, code: str, status_code: int = 409, message: Optional[str] = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json_value(value: Any, *, key: Optional[str] = None, depth: int = 0) -> Any:
    if depth > 8:
        raise ApprovalRefused("arguments_too_deep", 422)
    normalized_key = re.sub(r"[^a-z0-9]", "", key.lower()) if key is not None else None
    if normalized_key in _SENSITIVE_KEYS:
        raise ApprovalRefused("sensitive_argument_refused", 422)
    if isinstance(value, float) and not math.isfinite(value):
        raise ApprovalRefused("argument_number_invalid", 422)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [_json_value(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        if not all(isinstance(name, str) for name in value):
            raise ApprovalRefused("argument_key_invalid", 422)
        return {
            name: _json_value(value[name], key=name, depth=depth + 1)
            for name in sorted(value)
        }
    raise ApprovalRefused("argument_type_invalid", 422)


def canonical_arguments(action: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Validate, canonicalise and hash exactly the values the mutation will use."""
    spec = ACTION_SPECS.get(action)
    if spec is None:
        raise ApprovalRefused("action_not_supported", 422)
    if not isinstance(arguments, dict):
        raise ApprovalRefused("arguments_invalid", 422)
    unknown = set(arguments) - set(spec.allowed_keys)
    if unknown:
        raise ApprovalRefused("arguments_unknown", 422)
    if action == "pr_drafts.request" and (
        set(arguments) != _DRAFT_ARGS or type(arguments["revision"]) is not int
        or not 1 <= arguments["revision"] <= 2**31 - 1
    ):
        raise ApprovalRefused("arguments_invalid", 422)
    canonical = _json_value(arguments)
    if action in test_management_writes.ACTIONS:
        canonical = _json_value(test_management_writes.canonical(action, canonical))
    for name in _UUID_ARGUMENTS[action]:
        if name in canonical:
            canonical[name] = str(_uuid(canonical, name))
    if action == "quarantine.promote" and isinstance(canonical.get("candidates"), list):
        for candidate in canonical["candidates"]:
            if isinstance(candidate, dict) and "request_id" in candidate:
                candidate["request_id"] = str(_uuid(candidate, "request_id"))
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    if len(encoded) > MAX_ARGUMENT_BYTES:
        raise ApprovalRefused("arguments_too_large", 413)
    return canonical, hashlib.sha256(encoded).hexdigest()


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _uuid(arguments: dict[str, Any], name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(arguments[name]))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ApprovalRefused(f"{name}_invalid", 422) from None


def _row_values(row: Any) -> list[Any]:
    if row is None:
        return []
    mapping = getattr(row, "_mapping", None)
    values = mapping.values() if mapping is not None else row
    return [str(value) if isinstance(value, (uuid.UUID, datetime)) else value for value in values]


async def _lock_target_state(
    db: AsyncSession, action: str, arguments: dict[str, Any]
) -> None:
    """Lock the mutable rows whose approved snapshot gates the mutation."""
    if action == "pr_drafts.request":
        from app.services.change_snapshots import StaleSnapshot, lock_current

        try:
            request, _ = await lock_current(
                db, _uuid(arguments, "project_id"), _uuid(arguments, "snapshot_id"), arguments["revision"]
            )
        except StaleSnapshot:
            raise ApprovalRefused("approval_target_drifted", 409) from None
        if request.id != _uuid(arguments, "change_request_id"):
            raise ApprovalRefused("approval_target_drifted", 409)
        return
    if action in test_management_writes.ACTIONS:
        await test_management_writes.lock_target(db, action, arguments)
        return
    if action.startswith("quarantine.") and action != "quarantine.promote":
        statement = select(FlakyQuarantineRequest.id).where(
            FlakyQuarantineRequest.id == _uuid(arguments, "request_id")
        )
    elif action == "quarantine.promote":
        candidates = arguments.get("candidates")
        if not isinstance(candidates, list):
            raise ApprovalRefused("candidates_invalid", 422)
        ids = [_uuid(item, "request_id") for item in candidates if isinstance(item, dict)]
        if len(ids) != len(candidates):
            raise ApprovalRefused("candidates_invalid", 422)
        statement = (
            select(FlakyQuarantineRequest.id)
            .where(FlakyQuarantineRequest.id.in_(ids))
            .order_by(FlakyQuarantineRequest.id)
        )
    elif action == "classification.correct":
        analysis_id = _uuid(arguments, "analysis_id")
        analysis = (
            await db.execute(
                select(AIAnalysis).where(AIAnalysis.id == analysis_id).with_for_update()
            )
        ).scalar_one_or_none()
        if analysis is None:
            raise ApprovalRefused("target_not_found", 404)
        await db.execute(
            select(TestCase.id)
            .where(TestCase.id == analysis.test_case_id)
            .with_for_update()
        )
        return
    elif action == "classification.outcome":
        project_id = _uuid(arguments, "project_id")
        fingerprint = arguments.get("fingerprint")
        statement = (
            select(AIAnalysis.id)
            .join(TestCase, TestCase.id == AIAnalysis.test_case_id)
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(
                TestRun.project_id == project_id,
                TestCase.test_fingerprint == fingerprint,
            )
            .order_by(AIAnalysis.created_at.desc())
            .limit(1)
        )
    elif action == "failure.assign":
        statement = select(TestCase.id).where(
            TestCase.id == _uuid(arguments, "test_case_id")
        )
    elif action == "notifications.transition_policy":
        project_id = _uuid(arguments, "project_id")
        await db.execute(
            select(Project.id).where(Project.id == project_id).with_for_update()
        )
        statement = select(NotificationTransitionPolicy.project_id).where(
            NotificationTransitionPolicy.project_id == project_id
        )
    elif action in {"compliance.generate", "release.evaluate"}:
        statement = select(Release.id).where(
            Release.id == _uuid(arguments, "release_id")
        )
    elif action == "agent.invoke":
        run_id = _uuid(arguments, "test_run_id")
        await db.execute(select(TestRun.id).where(TestRun.id == run_id).with_for_update())
        statement = select(AgentConfig.id).where(
            AgentConfig.project_id == _uuid(arguments, "project_id"),
            AgentConfig.agent_id == str(arguments.get("agent_id")),
        )
    elif action == "report.share":
        statement = select(TestRun.id).where(
            TestRun.id == _uuid(arguments, "run_id")
        )
    else:
        raise ApprovalRefused("action_not_supported", 422)
    await db.execute(statement.with_for_update())


async def resolve_project_and_state(
    db: AsyncSession,
    action: str,
    arguments: dict[str, Any],
    *,
    for_update: bool = False,
) -> tuple[uuid.UUID, str]:
    """Resolve tenant ownership and the relevant mutable target state in SQL."""
    if for_update:
        await _lock_target_state(db, action, arguments)
    supplied_project = None
    if arguments.get("project_id") is not None:
        supplied_project = _uuid(arguments, "project_id")
    project_id: Optional[uuid.UUID] = supplied_project
    row: Row[Any] | None
    state: Any

    if action == "pr_drafts.request":
        row = (await db.execute(
            select(
                ChangeRequest.id, ChangeRequest.head_sha, ChangeRequest.state, ChangeRequest.url,
                ChangeSnapshot.id, ChangeSnapshot.revision, ChangeSnapshot.state, ChangeSnapshot.base_sha,
                ChangeRequestSettings.target_hash, ChangeRequestSettings.max_cases, ChangeRequestSettings.enabled,
                ChangeRequestSettings.excluded_paths, ChangeRequestSettings.excluded_bots,
            )
            .join(ChangeSnapshot, ChangeSnapshot.change_request_id == ChangeRequest.id)
            .join(ChangeRequestSettings, ChangeRequestSettings.project_id == ChangeRequest.project_id)
            .where(
                ChangeRequest.project_id == supplied_project,
                ChangeRequest.id == _uuid(arguments, "change_request_id"),
                ChangeRequest.head_sha == ChangeSnapshot.head_sha,
                ChangeSnapshot.id == _uuid(arguments, "snapshot_id"),
                ChangeSnapshot.revision == arguments["revision"],
            )
        )).one_or_none()
        if row is None:
            raise ApprovalRefused("approval_target_drifted", 409)
        state = _row_values(row)
    elif action in test_management_writes.ACTIONS:
        project_id, state = await test_management_writes.project_and_state(db, action, arguments)
    elif action.startswith("quarantine.") and action != "quarantine.promote":
        request_id = _uuid(arguments, "request_id")
        row = (
            await db.execute(
                select(
                    FlakyQuarantineRequest.project_id,
                    FlakyQuarantineRequest.status,
                    FlakyQuarantineRequest.consecutive_passes,
                    FlakyQuarantineRequest.ready_to_promote,
                    FlakyQuarantineRequest.updated_at,
                ).where(FlakyQuarantineRequest.id == request_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        project_id = row[0]
        state = [str(request_id), *_row_values(row)]
    elif action == "quarantine.promote":
        candidates = arguments.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ApprovalRefused("candidates_required", 422)
        ids = [_uuid(item, "request_id") for item in candidates if isinstance(item, dict)]
        if len(ids) != len(candidates) or len(set(ids)) != len(ids):
            raise ApprovalRefused("candidates_invalid", 422)
        rows = (
            await db.execute(
                select(
                    FlakyQuarantineRequest.id,
                    FlakyQuarantineRequest.project_id,
                    FlakyQuarantineRequest.test_name,
                    FlakyQuarantineRequest.test_fingerprint,
                    FlakyQuarantineRequest.status,
                    FlakyQuarantineRequest.consecutive_passes,
                    FlakyQuarantineRequest.ready_to_promote,
                    FlakyQuarantineRequest.updated_at,
                )
                .where(FlakyQuarantineRequest.id.in_(ids))
                .order_by(FlakyQuarantineRequest.id)
            )
        ).all()
        if len(rows) != len(ids) or any(row[1] != supplied_project for row in rows):
            raise ApprovalRefused("target_not_found", 404)
        by_id = {str(row[0]): row for row in rows}
        for candidate in candidates:
            row = by_id.get(str(candidate.get("request_id")))
            if row is None or any((
                candidate.get("test_name") != row[2],
                candidate.get("fingerprint") != row[3],
                candidate.get("status") != row[4],
                candidate.get("consecutive_passes") != row[5],
                not bool(row[6]),
            )):
                raise ApprovalRefused("approval_target_drifted", 409)
        state = [_row_values(row) for row in rows]
    elif action == "classification.correct":
        analysis_id = _uuid(arguments, "analysis_id")
        row = (
            await db.execute(
                select(
                    TestRun.project_id, AIAnalysis.failure_category, AIAnalysis.created_at,
                    TestCase.failure_category, TestCase.failure_category_source,
                    TestCase.test_fingerprint,
                )
                .join(TestCase, TestCase.id == AIAnalysis.test_case_id)
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(AIAnalysis.id == analysis_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        if row[5] != arguments.get("fingerprint"):
            raise ApprovalRefused("target_not_found", 404)
        project_id, state = row[0], [str(analysis_id), *_row_values(row)]
    elif action == "classification.outcome":
        if supplied_project is None or not isinstance(arguments.get("fingerprint"), str):
            raise ApprovalRefused("target_invalid", 422)
        row = (
            await db.execute(
                select(AIAnalysis.id, AIAnalysis.failure_category, AIAnalysis.created_at)
                .join(TestCase, TestCase.id == AIAnalysis.test_case_id)
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(
                    TestRun.project_id == supplied_project,
                    TestCase.test_fingerprint == arguments["fingerprint"],
                )
                .order_by(AIAnalysis.created_at.desc())
                .limit(1)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        state = _row_values(row)
    elif action == "failure.assign":
        test_case_id = _uuid(arguments, "test_case_id")
        row = (
            await db.execute(
                select(
                    TestRun.project_id, TestCase.status, TestCase.triage_status,
                    TestCase.assigned_to_user_id, TestCase.updated_at,
                )
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(TestCase.id == test_case_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        project_id, state = row[0], [str(test_case_id), *_row_values(row)]
    elif action == "notifications.transition_policy":
        if supplied_project is None:
            raise ApprovalRefused("project_id_invalid", 422)
        row = (
            await db.execute(
                select(
                    NotificationTransitionPolicy.transitions_enabled,
                    NotificationTransitionPolicy.per_run_events_enabled,
                    NotificationTransitionPolicy.enabled_events,
                    NotificationTransitionPolicy.consecutive_failure_threshold,
                    NotificationTransitionPolicy.updated_at,
                ).where(NotificationTransitionPolicy.project_id == supplied_project)
            )
        ).one_or_none()
        state = _row_values(row) if row is not None else ["default"]
    elif action in {"compliance.generate", "release.evaluate"}:
        release_id = _uuid(arguments, "release_id")
        row = (
            await db.execute(
                select(Release.project_id, Release.status, Release.is_active, Release.updated_at)
                .where(Release.id == release_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        project_id, state = row[0], [str(release_id), *_row_values(row)]
    elif action == "agent.invoke":
        run_id = _uuid(arguments, "test_run_id")
        agent_id = arguments.get("agent_id")
        row = (
            await db.execute(
                select(TestRun.project_id, TestRun.status, TestRun.updated_at)
                .where(TestRun.id == run_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        project_id = row[0]
        config = (
            await db.execute(
                select(AgentConfig.enabled, AgentConfig.mode, AgentConfig.config_version)
                .where(AgentConfig.project_id == project_id, AgentConfig.agent_id == str(agent_id))
            )
        ).one_or_none()
        state = [str(run_id), *_row_values(row), *(_row_values(config) or ["default-config"])]
    elif action == "report.share":
        run_id = _uuid(arguments, "run_id")
        row = (
            await db.execute(
                select(TestRun.project_id, TestRun.status, TestRun.updated_at)
                .where(TestRun.id == run_id)
            )
        ).one_or_none()
        if row is None:
            raise ApprovalRefused("target_not_found", 404)
        project_id, state = row[0], [str(run_id), *_row_values(row)]
    else:
        raise ApprovalRefused("action_not_supported", 422)

    if project_id is None:
        raise ApprovalRefused("project_not_found", 404)
    if supplied_project is not None and supplied_project != project_id:
        raise ApprovalRefused("project_mismatch", 409)
    exists = (
        await db.execute(select(Project.id).where(Project.id == project_id, Project.is_active.is_(True)))
    ).scalar_one_or_none()
    if exists is None:
        raise ApprovalRefused("project_not_found", 404)
    return project_id, _digest(state)


def credential_binding() -> tuple[str, Optional[uuid.UUID], str]:
    bound = credential_context.current()
    scope = credential_context.scope_digest()
    if bound is None or scope is None or not _DIGEST.fullmatch(scope):
        raise ApprovalRefused("credential_scope_unavailable", 401)
    return bound[0], bound[1], scope


def _receipt(row: McpWriteApproval) -> str:
    message = ":".join((
        str(row.id), str(row.project_id), row.action, row.argument_digest,
        row.state_digest, row.proposer_credential_kind,
        str(row.proposer_credential_id or ""), row.proposer_scope_digest,
        str(row.approved_by_id or ""), str(row.approved_scope_digest or ""),
        str(int(row.approved_at.timestamp())) if row.approved_at else "",
        str(int(row.expires_at.timestamp())),
    ))
    return hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def browser_credential_refusal(
    row: McpWriteApproval, *, kind: str, scope_digest: str
) -> Optional[str]:
    """Pure credential half of browser review authorization (unit-testable)."""
    if kind != credential_context.KIND_SESSION:
        return "browser_session_required"
    if hmac.compare_digest(row.proposer_scope_digest, scope_digest):
        return "independent_browser_session_required"
    return None


async def require_fresh_factor(
    db: AsyncSession,
    user: User,
    *,
    code: Optional[str],
    recovery_code: Optional[str],
    ip_address: Optional[str],
    reason: str = "mcp_write_approval",
) -> None:
    """Verify a live, replay-protected factor while holding the user row lock.

    ``reason`` names what the factor was asked for in the audit row of a wrong one.
    """
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    await db.refresh(user)
    locked = mfa_service.locked_until(user)
    if locked is not None:
        raise ApprovalRefused("approval_factor_locked", 429)
    if not user.mfa_enabled:
        raise ApprovalRefused("approval_mfa_required", 403)
    if bool(code) == bool(recovery_code):
        raise ApprovalRefused("approval_factor_required", 422)

    accepted = False
    if recovery_code:
        accepted = await mfa_service.consume_recovery_code(db, user, recovery_code)
    else:
        loaded = await mfa_service.load_totp_secret(db, user)
        if not loaded.usable:
            raise ApprovalRefused("approval_factor_unavailable", 503)
        step = mfa_service.verify_totp(
            loaded.secret or "", code or "", user.mfa_last_used_step
        )
        if step is not None:
            user.mfa_last_used_step = step
            accepted = True
    if not accepted:
        policy = await mfa_service.load_policy(db)
        await mfa_service.register_failed_attempt(
            db,
            user,
            policy,
            reason=reason,
            ip_address=ip_address,
        )
        raise ApprovalRefused("approval_factor_invalid", 401)
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.flush()


def proposer_binding_matches(
    row: McpWriteApproval,
    *,
    user_id: uuid.UUID,
    credential_id: Optional[uuid.UUID],
    scope_digest: str,
) -> bool:
    """Whether the current caller is the exact credential scope that proposed the action."""
    return bool(
        row.proposed_by_id == user_id
        and row.proposer_credential_id == credential_id
        and hmac.compare_digest(row.proposer_scope_digest, scope_digest)
    )


def target_binding_matches(
    row: McpWriteApproval, *, project_id: uuid.UUID, state_digest: str
) -> bool:
    """Whether tenant ownership and mutable target state still match the reviewed snapshot."""
    return bool(
        row.project_id == project_id
        and hmac.compare_digest(row.state_digest, state_digest)
    )


def consume_refusal(
    row: McpWriteApproval,
    *,
    action: str,
    argument_digest: str,
    receipt: str,
    now: datetime,
) -> Optional[str]:
    """Pure receipt/state-machine checks performed while the row is locked."""
    if row.status in {"consumed", "executed", "failed"}:
        return "approval_replayed"
    if row.status != "approved":
        return "approval_not_approved"
    if (
        row.approved_by_id is None
        or row.approved_at is None
        or not isinstance(row.approved_scope_digest, str)
        or not _DIGEST.fullmatch(row.approved_scope_digest)
    ):
        return "approval_not_approved"
    if row.expires_at <= now:
        return "approval_expired"
    if row.action != action or not hmac.compare_digest(row.argument_digest, argument_digest):
        return "approval_arguments_mismatch"
    if not isinstance(receipt, str) or not hmac.compare_digest(_receipt(row), receipt):
        return "approval_receipt_invalid"
    return None


def _audit(db: AsyncSession, row: McpWriteApproval, event: str, actor: User) -> None:
    db.add(SettingsAuditLog(
        setting_key=f"mcp_approval:{row.id}",
        action=event,
        actor_id=actor.id,
        actor_name=getattr(actor, "username", None) or getattr(actor, "full_name", None),
        changed_fields=["status"],
        after_value={
            "approval_id": str(row.id), "project_id": str(row.project_id),
            "action": row.action, "argument_digest": row.argument_digest, "status": row.status,
        },
    ))


def audit_replay_poll(db: AsyncSession, row: McpWriteApproval, actor: User) -> None:
    """Record a proposer trying to reuse an approval that already dispatched."""
    if row.status in {"consumed", "executed", "failed"}:
        _audit(db, row, "replayed", actor)


async def _require_action_role(
    db: AsyncSession, user: User, project_id: uuid.UUID, action: str
) -> None:
    spec = ACTION_SPECS[action]
    try:
        await resolve_project_scope(db, user, str(project_id))
    except HTTPException:
        raise ApprovalRefused("action_not_authorized", 403) from None
    if action == "pr_drafts.request" and is_agent(user):
        if not await holds_role_for_project_write(
            db, user, project_id, spec.role, permission=Permission.PR_DRAFT_REQUEST
        ):
            raise ApprovalRefused("action_not_authorized", 403)
    elif not await holds_role_for_project_write(db, user, project_id, spec.role):
        raise ApprovalRefused("action_not_authorized", 403)


async def purge_expired_arguments(db: AsyncSession) -> None:
    """Discard stale tenant payload while retaining approval digests and audit identifiers."""
    await db.execute(
        update(McpWriteApproval)
        .where(
            McpWriteApproval.status.in_(("pending", "approved", "consumed")),
            McpWriteApproval.expires_at <= _now(),
        )
        .values(arguments={})
    )


async def propose(
    db: AsyncSession, *, action: str, arguments: dict[str, Any], user: User
) -> McpWriteApproval:
    if is_agent(user) and action != "pr_drafts.request":
        raise ApprovalRefused("action_not_authorized", 403)
    # Bound abandoned proposals as well as proposals that are later consumed.
    # This opportunistic sweep runs on every use of the approval subsystem.
    await purge_expired_arguments(db)
    canonical, argument_digest = canonical_arguments(action, arguments)
    project_id, state_digest = await resolve_project_and_state(db, action, canonical)
    await _require_action_role(db, user, project_id, action)
    if action in test_management_writes.ACTIONS:
        await test_management_writes.check_can_be_written(db, action, canonical, project_id, user)
    kind, credential_id, scope_digest = credential_binding()
    row = McpWriteApproval(
        project_id=project_id,
        action=action,
        arguments=canonical,
        argument_digest=argument_digest,
        state_digest=state_digest,
        proposed_by_id=user.id,
        proposer_credential_kind=kind,
        proposer_credential_id=credential_id,
        proposer_scope_digest=scope_digest,
        expires_at=_now() + APPROVAL_TTL,
    )
    db.add(row)
    await db.flush()
    _audit(db, row, "proposed", user)
    return row


async def load_for_proposer(
    db: AsyncSession, approval_id: uuid.UUID, user: User, *, for_update: bool = False
) -> McpWriteApproval:
    statement = select(McpWriteApproval).where(McpWriteApproval.id == approval_id)
    if for_update:
        statement = statement.with_for_update()
    row = (await db.execute(statement)).scalar_one_or_none()
    _, credential_id, scope_digest = credential_binding()
    if row is None or not proposer_binding_matches(
        row,
        user_id=user.id,
        credential_id=credential_id,
        scope_digest=scope_digest,
    ):
        raise ApprovalRefused("approval_not_found", 404)
    return row


async def load_for_review(
    db: AsyncSession, approval_id: uuid.UUID, user: User, *, for_update: bool = False
) -> McpWriteApproval:
    """Load a proposal for an independent, authorized browser session."""
    kind, _, scope_digest = credential_binding()
    statement = select(McpWriteApproval).where(McpWriteApproval.id == approval_id)
    if for_update:
        statement = statement.with_for_update()
    row = (await db.execute(statement)).scalar_one_or_none()
    if row is None:
        raise ApprovalRefused("approval_not_found", 404)
    await _require_action_role(db, user, row.project_id, row.action)
    refusal = browser_credential_refusal(row, kind=kind, scope_digest=scope_digest)
    if refusal is not None:
        raise ApprovalRefused(refusal, 403)
    return row


def public_status(row: McpWriteApproval, *, include_receipt: bool = False) -> dict[str, Any]:
    expired = row.expires_at <= _now() and row.status in {"pending", "approved"}
    if expired and row.arguments:
        # The digest and safe audit identifiers are durable; tenant payload is
        # useful only while a person can still review and consume the proposal.
        row.arguments = {}
    answer: dict[str, Any] = {
        "approval_id": str(row.id),
        "project_id": str(row.project_id),
        "action": row.action,
        "action_title": ACTION_SPECS[row.action].title,
        "argument_digest": row.argument_digest,
        "status": "expired" if expired else row.status,
        "expires_at": row.expires_at.isoformat(),
    }
    if include_receipt and row.status == "approved" and not expired:
        answer["receipt"] = _receipt(row)
    return answer


def review_timing(row: McpWriteApproval) -> dict[str, int]:
    """The deadline as the review page counts it down.

    ``seconds_left`` is measured on the server, so a browser whose clock is wrong still counts down correctly.
    ``expires_at`` is the deadline of the step the approval is in: approving while it is pending, carrying the
    change out once it is approved.
    """
    live = row.status in {"pending", "approved"}
    return {
        "seconds_left": max(0, int((row.expires_at - _now()).total_seconds())) if live else 0,
        "approve_window_seconds": int(APPROVAL_TTL.total_seconds()),
        "carry_out_window_seconds": int(CARRY_OUT_TTL.total_seconds()),
    }


async def describe_target(db: AsyncSession, row: McpWriteApproval) -> Optional[dict[str, Any]]:
    """The target in words for the review page; None for an action whose arguments already say it."""
    if row.action not in test_management_writes.ACTIONS or not row.arguments:
        return None
    return await test_management_writes.describe(db, row.action, row.arguments)


async def decide(
    db: AsyncSession,
    *,
    approval_id: uuid.UUID,
    decision: Literal["approved", "rejected"],
    user: User,
    code: Optional[str] = None,
    recovery_code: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> McpWriteApproval:
    _, _, scope_digest = credential_binding()
    row = await load_for_review(db, approval_id, user, for_update=True)
    if row.expires_at <= _now():
        raise ApprovalRefused("approval_expired", 410)
    if row.status != "pending":
        raise ApprovalRefused("approval_already_decided", 409)
    if decision == "approved":
        await require_fresh_factor(
            db,
            user,
            code=code,
            recovery_code=recovery_code,
            ip_address=ip_address,
        )
    row.status = decision
    if decision == "approved":
        row.approved_by_id = user.id
        row.approved_scope_digest = scope_digest
        row.approved_at = _now()
        # The approve window ends here and the carry-out window starts. The receipt is made from this row after
        # this point, so it covers the new deadline; consume and the guarded write both read ``expires_at``.
        row.expires_at = row.approved_at + CARRY_OUT_TTL
    else:
        row.arguments = {}
    _audit(db, row, decision, user)
    return row


async def consume(
    db: AsyncSession,
    *,
    approval_id: uuid.UUID,
    action: str,
    arguments: dict[str, Any],
    receipt: str,
    user: User,
) -> McpWriteApproval:
    canonical, argument_digest = canonical_arguments(action, arguments)
    row = await load_for_proposer(db, approval_id, user, for_update=True)
    refusal = consume_refusal(
        row,
        action=action,
        argument_digest=argument_digest,
        receipt=receipt,
        now=_now(),
    )
    if refusal == "approval_replayed":
        _audit(db, row, "replayed", user)
    if refusal is not None:
        status_code = 410 if refusal == "approval_expired" else 403 if refusal == "approval_receipt_invalid" else 409
        raise ApprovalRefused(refusal, status_code)
    project_id, state_digest = await resolve_project_and_state(db, action, canonical)
    if not target_binding_matches(row, project_id=project_id, state_digest=state_digest):
        raise ApprovalRefused("approval_target_drifted", 409)
    await _require_action_role(db, user, project_id, action)
    row.status = "consumed"
    row.consumed_at = _now()
    _audit(db, row, "consumed", user)
    return row


async def enforce_execution(
    db: AsyncSession,
    *,
    approval_id: Optional[uuid.UUID],
    action: str,
    arguments: dict[str, Any],
    user: User,
) -> Optional[McpWriteApproval]:
    """Consume the approved precondition in the mutation's own transaction.

    A missing header is an ordinary API request and keeps the route's existing
    authorization behavior. MCP dispatches always send the header after the
    separate receipt transition, so their exact arguments and target snapshot
    are revalidated under row locks immediately before the write.
    """
    if approval_id is None:
        from app.core.credential_context import KIND_OAUTH_GRANT, current as current_credential
        from app.services.agent_principal_service import is_agent

        cred = current_credential()
        if (cred is not None and cred[0] == KIND_OAUTH_GRANT) or (
            is_agent(user) and action != "pr_drafts.request"
        ):
            raise ApprovalRefused("approval_required", 403)
        return None
    row = await load_for_proposer(db, approval_id, user, for_update=True)
    if row.action != action:
        raise ApprovalRefused("approval_action_mismatch", 409)
    if row.status != "consumed":
        code = "approval_replayed" if row.status in {"executed", "failed"} else "approval_not_consumed"
        if code == "approval_replayed":
            _audit(db, row, "replayed", user)
        raise ApprovalRefused(code, 409)

    if action in test_management_writes.ACTIONS:
        requested, _ = canonical_arguments(action, arguments)
    else:
        requested = _json_value(arguments)
    spec = ACTION_SPECS[action]
    expected = {
        key: row.arguments[key]
        for key in sorted(spec.dispatch_keys)
        if key in row.arguments
    }
    if requested != expected:
        raise ApprovalRefused("approval_arguments_mismatch", 409)

    project_id, state_digest = await resolve_project_and_state(
        db, action, row.arguments, for_update=True
    )
    if not target_binding_matches(row, project_id=project_id, state_digest=state_digest):
        raise ApprovalRefused("approval_target_drifted", 409)
    await _require_action_role(db, user, project_id, action)
    if row.expires_at <= _now():
        raise ApprovalRefused("approval_expired", 410)

    row.status = "executed"
    row.executed_at = _now()
    row.arguments = {}
    _audit(db, row, "executed", user)
    return row


async def record_execution(
    db: AsyncSession,
    *,
    approval_id: uuid.UUID,
    succeeded: bool,
    backend_request_id: Optional[str],
    user: User,
) -> McpWriteApproval:
    row = await load_for_proposer(db, approval_id, user, for_update=True)
    if row.status == "executed":
        # The mutation committed this state and its audit atomically. A lost
        # response followed by a failure callback must not rewrite history.
        return row
    if succeeded:
        # Success is authoritative only when enforce_execution staged it in
        # the mutation's transaction. The completion callback is telemetry,
        # never an alternate way to manufacture an execution audit.
        raise ApprovalRefused("approval_execution_unconfirmed", 409)
    if row.status == "failed":
        return row
    if row.status != "consumed":
        raise ApprovalRefused("approval_not_consumed", 409)
    row.status = "failed"
    row.executed_at = _now()
    row.arguments = {}
    row.backend_request_id = (
        backend_request_id if isinstance(backend_request_id, str) and _REQUEST_ID.fullmatch(backend_request_id)
        else None
    )
    _audit(db, row, "failed", user)
    return row
