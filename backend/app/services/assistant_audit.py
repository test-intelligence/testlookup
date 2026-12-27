"""Append-only read decisions. The existing seal covers action and after_value."""

from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import func, insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import credential_context as ctx
from app.models.postgres import AccessAuditLog


def _digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


async def decision(db: AsyncConnection, *, scope, request_id: UUID, outcome: str, size: int = 0):
    if outcome not in ("authorized", "denied", "unavailable", "cancelled") or type(request_id) is not UUID:
        raise ValueError("invalid audit decision")
    if outcome == "authorized" and (scope is None or not 0 < size <= 32768):
        raise ValueError("invalid read completion")
    payload = {"request_id": str(request_id), "outcome": outcome}
    values: dict[str, UUID | str] = {}
    action = "request"
    if scope is not None:
        if scope.action not in ("search", "fetch"):
            raise ValueError("invalid read action")
        action = scope.action
        values.update(
            actor_user_id=scope.user_id,
            project_id=scope.project_id,
            actor_credential_kind=ctx.KIND_DELEGATED,
            actor_credential_id=scope.grant_id,
        )
        payload.update(
            credential_kind=ctx.KIND_DELEGATED,
            grant_id=str(scope.grant_id),
            policy_version=scope.policy_version,
            client_digest=_digest(scope.client_id),
            binding_digest=_digest(f"{scope.user_id}/{scope.project_id}"),
        )
    if outcome == "authorized":
        payload["size_bucket"] = "small" if size <= 1024 else "medium" if size <= 12288 else "large"
    event = uuid4()
    stored = await db.scalar(
        insert(AccessAuditLog)
        .values(
            id=event,
            action="assistant." + action,
            after_value=payload,
            created_at=func.clock_timestamp(),
            **values,
        )
        .returning(AccessAuditLog.id)
    )
    if stored != event:
        raise OSError("missing audit receipt")
