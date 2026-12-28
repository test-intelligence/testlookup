"""Focused approval-boundary regressions for MCP sensitive writes."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.core import credential_context
from app.models.postgres import McpWriteApproval
from app.services import mcp_write_approval_service as approvals


EXPECTED_ACTIONS = {
    "pr_drafts.request",
    "quarantine.approve", "quarantine.reject", "quarantine.release", "quarantine.promote",
    "classification.correct", "classification.outcome", "failure.assign",
    "notifications.transition_policy", "compliance.generate", "agent.invoke",
    "release.evaluate", "report.share",
    "case.create", "case.update", "plan_run.record_result",
}


def approval() -> McpWriteApproval:
    return McpWriteApproval(
        id=uuid.UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        project_id=uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        action="report.share",
        arguments={"run_id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "expiry_days": 7, "layout": "executive"},
        argument_digest="a" * 64,
        state_digest="b" * 64,
        proposed_by_id=uuid.UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
        proposer_credential_kind=credential_context.KIND_SESSION,
        proposer_scope_digest="c" * 64,
        status="approved",
        approved_by_id=uuid.UUID("11111111-1111-4111-8111-111111111111"),
        approved_scope_digest="d" * 64,
        approved_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=4),
    )


def test_sensitive_action_inventory_is_complete():
    assert set(approvals.ACTION_SPECS) == EXPECTED_ACTIONS
    assert set(approvals._UUID_ARGUMENTS) == EXPECTED_ACTIONS
    assert all(spec.role in {approvals.UserRole.QA_ENGINEER, approvals.UserRole.QA_LEAD}
               for spec in approvals.ACTION_SPECS.values())


def test_browser_decision_requires_independent_session():
    row = approval()
    assert approvals.browser_credential_refusal(
        row, kind=credential_context.KIND_API_KEY, scope_digest="d" * 64,
    ) == "browser_session_required"
    assert approvals.browser_credential_refusal(
        row, kind=credential_context.KIND_SESSION, scope_digest=row.proposer_scope_digest,
    ) == "independent_browser_session_required"
    assert approvals.browser_credential_refusal(
        row, kind=credential_context.KIND_SESSION, scope_digest="d" * 64,
    ) is None


class PresenceDb:
    async def execute(self, _statement):
        return None

    async def refresh(self, _user):
        return None

    async def flush(self):
        return None


class CaptureDb(PresenceDb):
    statement = None

    async def execute(self, statement):
        self.statement = statement
        return None


@pytest.mark.asyncio
async def test_approval_requires_enrolled_mfa():
    user = SimpleNamespace(
        id=uuid.uuid4(), mfa_enabled=False, locked_until=None,
        failed_login_attempts=0, mfa_last_used_step=None,
    )
    with pytest.raises(approvals.ApprovalRefused, match="approval_mfa_required"):
        await approvals.require_fresh_factor(
            PresenceDb(), user, code="123456", recovery_code=None, ip_address="127.0.0.1"
        )


@pytest.mark.asyncio
async def test_fresh_totp_step_is_consumed(monkeypatch):
    user = SimpleNamespace(
        id=uuid.uuid4(), mfa_enabled=True, locked_until=None,
        failed_login_attempts=0, mfa_last_used_step=41,
    )
    monkeypatch.setattr(
        approvals.mfa_service,
        "load_totp_secret",
        AsyncMock(return_value=SimpleNamespace(usable=True, secret="seed")),
    )
    monkeypatch.setattr(approvals.mfa_service, "verify_totp", lambda *_args: 42)

    await approvals.require_fresh_factor(
        PresenceDb(), user, code="123456", recovery_code=None, ip_address="127.0.0.1"
    )

    assert user.mfa_last_used_step == 42


def test_proposer_and_target_bindings_refuse_other_callers():
    row = approval()
    proposer_id = row.proposed_by_id
    credential_id = uuid.UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")
    row.proposer_credential_id = credential_id
    assert approvals.proposer_binding_matches(
        row,
        user_id=proposer_id,
        credential_id=credential_id,
        scope_digest=row.proposer_scope_digest,
    )
    assert not approvals.proposer_binding_matches(
        row,
        user_id=uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
        credential_id=credential_id,
        scope_digest=row.proposer_scope_digest,
    )
    assert not approvals.proposer_binding_matches(
        row, user_id=proposer_id, credential_id=credential_id, scope_digest="d" * 64,
    )
    assert approvals.target_binding_matches(
        row, project_id=row.project_id, state_digest=row.state_digest,
    )
    assert not approvals.target_binding_matches(
        row,
        project_id=uuid.UUID("99999999-9999-4999-8999-999999999999"),
        state_digest=row.state_digest,
    )


def test_receipt_binds_action_arguments_expiry_and_replay():
    row = approval()
    receipt = approvals._receipt(row)
    now = datetime.now(timezone.utc)
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest=row.argument_digest, receipt=receipt, now=now,
    ) is None
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest="f" * 64, receipt=receipt, now=now,
    ) == "approval_arguments_mismatch"
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest=row.argument_digest, receipt="0" * 64, now=now,
    ) == "approval_receipt_invalid"
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest=row.argument_digest, receipt=None, now=now,  # type: ignore[arg-type]
    ) == "approval_receipt_invalid"
    row.expires_at = now - timedelta(seconds=1)
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest=row.argument_digest, receipt=receipt, now=now,
    ) == "approval_expired"
    assert approvals.public_status(row)["status"] == "expired"
    assert row.arguments == {}
    row.expires_at = now + timedelta(minutes=4)
    row.status = "consumed"
    assert approvals.consume_refusal(
        row, action=row.action, argument_digest=row.argument_digest, receipt=receipt, now=now,
    ) == "approval_replayed"


def test_receipt_material_binds_tenant_state_and_credential():
    row = approval()
    original = approvals._receipt(row)
    row.project_id = uuid.UUID("99999999-9999-4999-8999-999999999999")
    assert approvals._receipt(row) != original
    row.project_id = uuid.UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    row.state_digest = "e" * 64
    assert approvals._receipt(row) != original
    row.state_digest = "b" * 64
    row.proposer_scope_digest = "f" * 64
    assert approvals._receipt(row) != original
    row.proposer_scope_digest = "c" * 64
    row.approved_by_id = uuid.UUID("22222222-2222-4222-8222-222222222222")
    assert approvals._receipt(row) != original
    row.approved_by_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    row.approved_scope_digest = "e" * 64
    assert approvals._receipt(row) != original
    row.approved_scope_digest = "d" * 64
    row.expires_at += timedelta(seconds=60)
    assert approvals._receipt(row) != original


def test_canonical_arguments_reject_secrets_and_aliases():
    canonical, digest = approvals.canonical_arguments(
        "report.share",
        {
            "layout": "engineering",
            "expiry_days": 7,
            "run_id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        },
    )
    assert list(canonical) == ["expiry_days", "layout", "run_id"]
    assert len(digest) == 64
    with pytest.raises(approvals.ApprovalRefused, match="arguments_unknown"):
        approvals.canonical_arguments("report.share", {**canonical, "confirm": True})
    with pytest.raises(approvals.ApprovalRefused, match="sensitive_argument_refused"):
        approvals.canonical_arguments(
            "agent.invoke", {"agent_id": "agent.summary.v1", "payload": {"accessToken": "secret"}},
        )


def test_canonical_arguments_accept_valid_uuid_spellings():
    canonical, _ = approvals.canonical_arguments(
        "report.share",
        {
            "run_id": "CCCCCCCC-CCCC-4CCC-8CCC-CCCCCCCCCCCC",
            "expiry_days": 7,
            "layout": "executive",
        },
    )

    assert canonical["run_id"] == "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


@pytest.mark.asyncio
async def test_changed_dispatch_arguments_are_refused(monkeypatch):
    row = approval()
    row.status = "consumed"
    monkeypatch.setattr(approvals, "load_for_proposer", AsyncMock(return_value=row))

    with pytest.raises(approvals.ApprovalRefused, match="approval_arguments_mismatch"):
        await approvals.enforce_execution(
            PresenceDb(),
            approval_id=row.id,
            action=row.action,
            arguments={**row.arguments, "expiry_days": 30},
            user=SimpleNamespace(id=row.proposed_by_id),
        )


@pytest.mark.asyncio
async def test_changed_target_state_is_refused(monkeypatch):
    row = approval()
    row.status = "consumed"
    monkeypatch.setattr(approvals, "load_for_proposer", AsyncMock(return_value=row))
    monkeypatch.setattr(
        approvals,
        "resolve_project_and_state",
        AsyncMock(return_value=(row.project_id, "f" * 64)),
    )

    with pytest.raises(approvals.ApprovalRefused, match="approval_target_drifted"):
        await approvals.enforce_execution(
            PresenceDb(),
            approval_id=row.id,
            action=row.action,
            arguments=dict(row.arguments),
            user=SimpleNamespace(id=row.proposed_by_id),
        )


@pytest.mark.asyncio
async def test_action_role_requires_project_scope_and_role(monkeypatch):
    row = approval()
    user = SimpleNamespace(id=row.proposed_by_id)
    scope = AsyncMock(return_value=(row.project_id, None))
    role = AsyncMock(return_value=True)
    db = PresenceDb()
    monkeypatch.setattr(approvals, "resolve_project_scope", scope)
    monkeypatch.setattr(approvals, "holds_role_for_project_write", role)

    await approvals._require_action_role(db, user, row.project_id, row.action)

    scope.assert_awaited_once_with(db, user, str(row.project_id))
    role.assert_awaited_once_with(
        db, user, row.project_id, approvals.ACTION_SPECS[row.action].role
    )

    scope.side_effect = HTTPException(status_code=403, detail="wrong project")
    role.reset_mock()
    with pytest.raises(approvals.ApprovalRefused, match="action_not_authorized"):
        await approvals._require_action_role(PresenceDb(), user, row.project_id, row.action)
    role.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_consumed_approval_cannot_execute(monkeypatch):
    row = approval()
    row.status = "consumed"
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    original_arguments = dict(row.arguments)
    target = AsyncMock(return_value=(row.project_id, row.state_digest))
    role = AsyncMock()
    db = PresenceDb()
    user = SimpleNamespace(id=row.proposed_by_id)
    monkeypatch.setattr(approvals, "load_for_proposer", AsyncMock(return_value=row))
    monkeypatch.setattr(approvals, "resolve_project_and_state", target)
    monkeypatch.setattr(approvals, "_require_action_role", role)

    with pytest.raises(approvals.ApprovalRefused, match="approval_expired"):
        await approvals.enforce_execution(
            db,
            approval_id=row.id,
            action=row.action,
            arguments=dict(row.arguments),
            user=user,
        )

    target.assert_awaited_once_with(
        db, row.action, original_arguments, for_update=True
    )
    role.assert_awaited_once_with(db, user, row.project_id, row.action)
    assert row.status == "consumed"
    assert row.executed_at is None
    assert row.arguments == original_arguments


@pytest.mark.asyncio
async def test_expiry_cleanup_includes_consumed_payloads():
    db = CaptureDb()

    await approvals.purge_expired_arguments(db)

    parameter_values = db.statement.compile().params.values()
    retained_statuses = next(
        value for value in parameter_values if isinstance(value, (list, tuple))
    )
    assert tuple(retained_statuses) == ("pending", "approved", "consumed")


@pytest.mark.asyncio
async def test_concurrent_consumption_dispatches_once(monkeypatch):
    row = approval()
    gate = asyncio.Lock()

    class TransactionDb(PresenceDb):
        owns_lock = False

        async def commit(self):
            if self.owns_lock:
                self.owns_lock = False
                gate.release()

    async def load_locked(db, *_args, **_kwargs):
        await gate.acquire()
        db.owns_lock = True
        return row

    monkeypatch.setattr(approvals, "load_for_proposer", load_locked)
    monkeypatch.setattr(
        approvals,
        "canonical_arguments",
        lambda _action, arguments: (arguments, row.argument_digest),
    )
    monkeypatch.setattr(
        approvals,
        "resolve_project_and_state",
        AsyncMock(return_value=(row.project_id, row.state_digest)),
    )
    monkeypatch.setattr(approvals, "_require_action_role", AsyncMock())
    monkeypatch.setattr(approvals, "_audit", lambda *_args: None)

    async def attempt():
        db = TransactionDb()
        try:
            await approvals.consume(
                db,
                approval_id=row.id,
                action=row.action,
                arguments=dict(row.arguments),
                receipt=approvals._receipt(row),
                user=SimpleNamespace(id=row.proposed_by_id),
            )
            outcome = "consumed"
        except approvals.ApprovalRefused as exc:
            outcome = exc.code
        await db.commit()
        return outcome

    assert sorted(await asyncio.gather(attempt(), attempt())) == [
        "approval_replayed", "consumed",
    ]


@pytest.mark.asyncio
async def test_execution_completion_never_downgrades_success(monkeypatch):
    row = approval()
    row.status = "executed"
    monkeypatch.setattr(approvals, "load_for_proposer", AsyncMock(return_value=row))

    result = await approvals.record_execution(
        PresenceDb(),
        approval_id=row.id,
        succeeded=False,
        backend_request_id=None,
        user=SimpleNamespace(id=row.proposed_by_id),
    )

    assert result.status == "executed"


@pytest.mark.asyncio
async def test_completion_cannot_manufacture_success(monkeypatch):
    row = approval()
    row.status = "consumed"
    monkeypatch.setattr(approvals, "load_for_proposer", AsyncMock(return_value=row))

    with pytest.raises(approvals.ApprovalRefused, match="approval_execution_unconfirmed"):
        await approvals.record_execution(
            PresenceDb(),
            approval_id=row.id,
            succeeded=True,
            backend_request_id=None,
            user=SimpleNamespace(id=row.proposed_by_id),
        )

    assert row.status == "consumed"
