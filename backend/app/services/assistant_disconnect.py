"""One offline outbox step. No scheduler or provider integration.

A trusted adapter must own the provider UUID mapping and idempotently revoke
that exact family. Confirm only verified final state. Never hold a SQL lock
during delivery. Failure leaves the job available after the lease expires.
"""

import asyncio
from uuid import UUID

from sqlalchemy import text

from app.services import assistant_grants as grants


async def _claim(engine):
    async with engine.begin() as db:
        await grants.require_storage(db)
        await grants.require_audit_ready(db)
        row = (
            await db.execute(
                text("""WITH due AS (
           SELECT provider_binding FROM assistant_disconnect
           WHERE queued_at IS NOT NULL AND confirmed_at IS NULL
           AND (lease_until IS NULL OR lease_until<=clock_timestamp())
           ORDER BY queued_at,provider_binding LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE assistant_disconnect d SET lease_id=gen_random_uuid(),
            lease_until=clock_timestamp()+interval '30 seconds'
        FROM due WHERE d.provider_binding=due.provider_binding
        RETURNING d.provider_binding,d.lease_id""")
            )
        ).one_or_none()
    if row:
        return UUID(bytes=row.provider_binding.bytes), UUID(bytes=row.lease_id.bytes)
    return None


async def _confirm(engine, provider, lease):
    async with engine.begin() as db:
        await grants.require_storage(db)
        if not await db.scalar(
            text("""UPDATE assistant_disconnect
            SET confirmed_at=clock_timestamp(),lease_id=NULL,lease_until=NULL
            WHERE provider_binding=:provider AND lease_id=:lease AND lease_until>clock_timestamp()
            AND confirmed_at IS NULL RETURNING 1"""),
            dict(provider=provider, lease=lease),
        ):
            raise grants.Denied


async def deliver_one(*, engine, revoke, offline=lambda: True):
    if offline() is not False:
        raise grants.Denied
    async with asyncio.timeout(10):
        job = await _claim(engine)
        if not job:
            return False
        provider, lease = job
        if offline() is not False or await revoke(provider) is not True:
            raise grants.Denied
        await _confirm(engine, provider, lease)
        return True
