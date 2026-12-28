"""Internal persistence only. No routes, tokens, auto-linking or positive cache.

Caller must authenticate the user, establish trusted link and client policy, check
fresh assurance, and own one READ COMMITTED transaction including durable audit.
A denial or any error must abort that transaction. Use a separate fresh check
before egress. This module deliberately cannot authenticate a request.
"""

from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from app.core.permissions import permits_delegated_project_read
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

READ = "testlookup.project.read"


class Denied(Exception):
    """Uniform failure. Never return link or project existence to a caller."""


@dataclass(frozen=True, slots=True)
class Binding:
    user_id: UUID
    link_id: UUID
    issuer: str
    subject: str
    client_id: str
    resource: str
    project_id: UUID
    policy_version: int
    scope: str = READ

    def params(self):
        if self.scope != READ or type(self.policy_version) is not int or self.policy_version < 1:
            raise Denied
        return {key: getattr(self, key) for key in self.__slots__}


def _digest(value: str) -> bytes:
    if not isinstance(value, str) or not 32 <= len(value) <= 512:
        raise Denied
    return sha256(value.encode()).digest()


async def require_storage(db: AsyncConnection) -> None:
    """Reject create_all-only schemas or disabled lifecycle guards."""
    if db.dialect.name != "postgresql":
        raise Denied
    ready = await db.scalar(
        text("""
        WITH required(tbl, guard) AS (VALUES
          ('assistant_identity_link','protect_assistant_binding'),
          ('assistant_oauth_grant','audit_assistant_grant'),
          ('assistant_oauth_grant','enqueue_assistant_disconnect'),
          ('assistant_disconnect','preserve_assistant_disconnect'),
          ('assistant_disconnect','protect_assistant_disconnect'),
          ('assistant_identity_link','audit_assistant_link'),
          ('assistant_consent','protect_assistant_binding'),
          ('assistant_consent','claim_assistant_transaction'),
          ('assistant_protocol_receipt','assistant_protocol_once'),
          ('assistant_protocol_receipt','audit_assistant_issue'),
          ('assistant_consent_replay','preserve_assistant_transactions'),
          ('assistant_oauth_grant','protect_assistant_binding'),
          ('sso_configurations','assistant_federation_change'),
          ('sso_configurations','assistant_federation_delete'),
          ('federated_identities','assistant_federation_change'),
          ('federated_identities','assistant_federation_delete'),
          ('users','retire_assistant_authority'),
          ('settings_audit_log','retire_assistant_reset'),
          ('auth_token_revocations','retire_assistant_cutoff'),
          ('projects','retire_assistant_authority'),
          ('project_members','retire_assistant_authority'),
          ('project_members','retire_assistant_delete'),
          ('assistant_identity_link','retire_assistant_authority'))
        SELECT current_setting('session_replication_role')='origin'
         AND current_setting('transaction_isolation')='read committed'
         AND NOT EXISTS (SELECT FROM required r WHERE NOT EXISTS(
            SELECT FROM pg_catalog.pg_trigger t WHERE t.tgrelid=to_regclass(r.tbl)
            AND t.tgname=r.guard AND t.tgenabled IN ('O','A') AND NOT t.tgisinternal))
    """)
    )
    if ready is not True:
        raise Denied


async def require_audit_ready(db: AsyncConnection) -> None:
    """A sticky deployment-wide stop, independent of failed writer transactions."""
    if (
        await db.scalar(
            text("""SELECT NOT is_called AND
        has_sequence_privilege('assistant_audit_fault','USAGE')
        FROM assistant_audit_fault""")
        )
        is not True
    ):
        raise OSError("assistant audit recovery required")


@dataclass(frozen=True, slots=True, repr=False)
class Federation:
    config_id: UUID
    identity_id: UUID
    login_client: str


async def require_federation(db, *, user_id, issuer, subject, source):
    if (
        type(source) is not Federation
        or any(type(x) is not UUID or not x.int for x in (source.config_id, source.identity_id, user_id))
        or type(source.login_client) is not str
        or not source.login_client
    ):
        raise Denied
    matches = await db.scalar(
        text("""
        SELECT f.id FROM federated_identities f JOIN sso_configurations s ON s.id=f.sso_config_id
        WHERE s.is_active AND s.provider_type='OIDC' AND s.id=:config
        AND s.oidc_issuer=:issuer AND s.oidc_client_id=:client
        AND f.id=:identity AND f.external_id=:subject AND f.user_id=:uid
        FOR SHARE OF s,f"""),
        dict(
            config=source.config_id,
            identity=source.identity_id,
            client=source.login_client,
            issuer=issuer,
            subject=subject,
            uid=user_id,
        ),
    )
    if not matches:
        raise Denied


async def link_verified(
    db: AsyncConnection,
    *,
    user_id: UUID,
    issuer: str,
    subject: str,
    evidence_id: UUID,
    source: Federation | None = None,
) -> UUID:
    """Record explicit external verification evidence. Never match email or update a mapping."""
    await require_storage(db)
    await require_audit_ready(db)
    if source is not None:
        await require_federation(db, user_id=user_id, issuer=issuer, subject=subject, source=source)
    link_id = uuid4()
    result = await db.execute(
        text("""
        INSERT INTO assistant_identity_link(id,user_id,issuer,subject,evidence_id,sso_config_id,federated_id,login_client)
        SELECT :link_id,id,:issuer,:subject,:evidence_id,:config,:identity,:client FROM users
        WHERE id=:user_id AND principal_type='human' AND is_active AND NOT is_service_account
        AND NOT is_synthetic AND NOT must_change_password AND erased_at IS NULL
        AND (locked_until IS NULL OR locked_until<=clock_timestamp()) FOR SHARE
        RETURNING id
    """),
        {
            "link_id": link_id,
            "user_id": user_id,
            "issuer": issuer,
            "subject": subject,
            "evidence_id": evidence_id,
            "config": source.config_id if source else None,
            "identity": source.identity_id if source else None,
            "client": source.login_client if source else None,
        },
    )
    if result.scalar_one_or_none() is None:
        raise Denied
    return link_id


async def _authority(db: AsyncConnection, b: Binding, *, exclusive: bool = False):
    await require_storage(db)
    p = b.params()
    lock = " FOR UPDATE" if exclusive else " FOR SHARE"
    u = (
        await db.execute(
            text(
                """
        SELECT role,additional_roles FROM users WHERE id=:user_id AND is_active
          AND principal_type='human' AND NOT is_service_account AND NOT is_synthetic
          AND NOT must_change_password AND erased_at IS NULL
          AND (locked_until IS NULL OR locked_until<=clock_timestamp())
    """
                + lock
            ),
            p,
        )
    ).one_or_none()
    if not u:
        raise Denied
    link = (
        await db.execute(
            text("""
        SELECT sso_config_id,federated_id,login_client FROM assistant_identity_link WHERE id=:link_id AND user_id=:user_id
         AND issuer=:issuer AND subject=:subject AND revoked_at IS NULL FOR SHARE
    """),
            p,
        )
    ).one_or_none()
    if link and link.sso_config_id is not None:
        await require_federation(
            db,
            user_id=b.user_id,
            issuer=b.issuer,
            subject=b.subject,
            source=Federation(
                UUID(bytes=link.sso_config_id.bytes), UUID(bytes=link.federated_id.bytes), link.login_client
            ),
        )
    active = await db.scalar(
        text("""
        SELECT 1 FROM projects WHERE id=:project_id AND is_active AND archived_at IS NULL FOR SHARE
    """),
        p,
    )
    if not link or not active:
        raise Denied
    member = (
        await db.execute(
            text("""
        SELECT role,additional_roles FROM project_members WHERE user_id=:user_id
          AND project_id=:project_id FOR SHARE
    """),
            p,
        )
    ).one_or_none()
    if not permits_delegated_project_read(u, member):
        raise Denied


_MATCH = """
    user_id=:user_id AND link_id=:link_id AND client_id=:client_id AND resource=:resource
    AND scope=:scope AND project_id=:project_id AND policy_version=:policy_version
    AND expires_at>clock_timestamp()
"""


async def begin_consent(db: AsyncConnection, b: Binding, *, session: str, transaction: str) -> str:
    await _authority(db, b)
    await require_audit_ready(db)
    handle = token_urlsafe(32)
    receipt = await db.scalar(
        text("""
        INSERT INTO assistant_consent(handle_digest,session_digest,transaction_digest,
            link_id,user_id,client_id,resource,project_id,policy_version,scope,expires_at)
        VALUES (:handle,:session,:tx,:link_id,:user_id,:client_id,:resource,:project_id,
            :policy_version,:scope,statement_timestamp()+interval '5 minutes') RETURNING transaction_digest
    """),
        dict(b.params(), handle=_digest(handle), session=_digest(session), tx=_digest(transaction)),
    )
    if receipt != _digest(transaction):
        raise Denied
    return handle


async def purge_expired_consent(db: AsyncConnection, *, limit: int = 100) -> int:
    """Bounded local housekeeping. Never remove replay records."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise Denied
    await require_storage(db)
    removed_count = await db.scalar(
        text("""
        WITH expired AS (
          SELECT handle_digest FROM assistant_consent
          WHERE expires_at <= statement_timestamp()
          ORDER BY expires_at, handle_digest LIMIT :n FOR UPDATE SKIP LOCKED
        ), removed AS (
          DELETE FROM assistant_consent USING expired
          WHERE assistant_consent.handle_digest = expired.handle_digest RETURNING 1
        ) SELECT count(*) FROM removed
    """),
        {"n": limit},
    )
    if type(removed_count) is not int or not 0 <= removed_count <= limit:
        raise OSError("invalid consent cleanup count")
    return removed_count


async def decide(
    db: AsyncConnection,
    b: Binding,
    *,
    handle: str,
    session: str,
    transaction: str,
    approve: bool,
    assurance_id: UUID | None = None,
    provider_binding: UUID | None = None,
) -> UUID | None:
    if type(approve) is not bool or (approve and (not assurance_id or not provider_binding)):
        raise Denied
    await _authority(db, b, exclusive=True)
    if approve:
        await require_audit_ready(db)
    p = b.params()
    consumed = await db.scalar(
        text(
            """
        DELETE FROM assistant_consent WHERE handle_digest=:handle AND session_digest=:session
        AND transaction_digest=:tx AND """
            + _MATCH
            + " RETURNING 1"
        ),
        dict(p, handle=_digest(handle), session=_digest(session), tx=_digest(transaction)),
    )
    if not consumed:
        raise Denied
    if not approve:
        receipt = await db.scalar(
            text("""
          INSERT INTO access_audit_logs (id, actor_user_id, project_id, action, after_value, created_at)
          VALUES (gen_random_uuid(),:user_id,:project_id,'assistant.consent_declined',
              json_build_object('outcome','denied','policy_version',CAST(:policy_version AS integer),
                'binding_digest',encode(sha256(convert_to(CAST(:user_id AS uuid)::text ||
                  '/' || CAST(:project_id AS uuid)::text,'UTF8')),'hex'),
                'client_digest',encode(sha256(convert_to(CAST(:client_id AS text),'UTF8')),'hex')),
              clock_timestamp()) RETURNING id
        """),
            p,
        )
        if not receipt:
            raise OSError("missing assistant audit receipt")
        return None
    # A stale tab must not switch a client back to an earlier project.
    await db.execute(
        text("""DELETE FROM assistant_consent
        WHERE user_id=:user_id AND client_id=:client_id AND resource=:resource"""),
        p,
    )
    await db.execute(
        text("""
        UPDATE assistant_oauth_grant SET revoked_at=clock_timestamp(), revoke_reason='replaced'
        WHERE user_id=:user_id AND client_id=:client_id AND resource=:resource AND revoked_at IS NULL
    """),
        p,
    )
    grant_id = uuid4()
    await db.execute(
        text("""
        INSERT INTO assistant_oauth_grant(id,link_id,user_id,client_id,resource,project_id,
            policy_version,scope,expires_at,version,provider_binding,assurance_id)
        VALUES (:id,:link_id,:user_id,:client_id,:resource,:project_id,:policy_version,:scope,
            statement_timestamp()+interval '720 hours',1,:provider_binding,:assurance_id)
    """),
        dict(p, id=grant_id, provider_binding=provider_binding, assurance_id=assurance_id),
    )
    await require_audit_ready(db)
    return grant_id


async def require_grant(
    db: AsyncConnection, b: Binding, *, grant_id: UUID, version: int, provider_binding: UUID
) -> UUID:
    if type(version) is not int or version != 1:
        raise Denied
    await _authority(db, b)
    await require_audit_ready(db)
    project = await db.scalar(
        text(
            """
        SELECT project_id FROM assistant_oauth_grant WHERE id=:id AND version=:version
        AND provider_binding=:provider_binding AND revoked_at IS NULL AND """
            + _MATCH
            + " FOR SHARE"
        ),
        dict(b.params(), id=grant_id, version=version, provider_binding=provider_binding),
    )
    if project != b.project_id:
        raise Denied
    await require_audit_ready(db)
    return b.project_id


async def withdraw(db: AsyncConnection, *, owner_id: UUID, grant_id: UUID) -> bool:
    await require_storage(db)
    p = {"id": grant_id, "owner_id": owner_id}
    await db.scalar(text("SELECT id FROM users WHERE id=:owner_id FOR UPDATE"), p)
    changed = await db.scalar(
        text("""
        WITH retired AS (
          UPDATE assistant_oauth_grant SET revoked_at=clock_timestamp(),revoke_reason='withdrawn'
          WHERE id=:id AND user_id=:owner_id AND revoked_at IS NULL
          RETURNING user_id,client_id,resource
        ), cleared AS (
          DELETE FROM assistant_consent c USING retired r
          WHERE (c.user_id,c.client_id,c.resource)=(r.user_id,r.client_id,r.resource)
        )
        SELECT 1 FROM retired
    """),
        p,
    )
    return bool(changed)


async def invalidate_restored_authority(db: AsyncConnection) -> None:
    """Maintenance only, while routing and all grant writers are disabled."""
    await _invalidate_all(db, "restore")


async def _invalidate_all(db: AsyncConnection, reason: str) -> None:
    await require_storage(db)
    await db.execute(
        text("""UPDATE assistant_protocol_receipt SET spent_at=clock_timestamp()
        WHERE spent_at IS NULL AND kind='pending'""")
    )
    await db.execute(text("DELETE FROM assistant_consent"))
    await db.execute(
        text("""UPDATE assistant_oauth_grant SET revoked_at=clock_timestamp(),
        revoke_reason=:reason WHERE revoked_at IS NULL"""),
        {"reason": reason},
    )
    await db.execute(
        text("""UPDATE assistant_identity_link SET revoked_at=clock_timestamp()
        WHERE revoked_at IS NULL""")
    )
    # Both restore and audit recovery must fail if a trigger or writer silently
    # suppresses a change. Old code and token receipts stay bound to retired
    # grants, while pending transactions have no grant to invalidate them.
    remaining = await db.scalar(
        text("""SELECT EXISTS(SELECT FROM assistant_consent)
        OR EXISTS(SELECT FROM assistant_protocol_receipt WHERE kind='pending' AND spent_at IS NULL)
        OR EXISTS(SELECT FROM assistant_oauth_grant WHERE revoked_at IS NULL)
        OR EXISTS(SELECT FROM assistant_identity_link WHERE revoked_at IS NULL)""")
    )
    if remaining is not False:
        raise Denied


async def recover_after_audit_failure(db: AsyncConnection, *, operator_id: UUID, incident_id: UUID) -> None:
    """Maintenance owner only. Offline, writers quiesced and failed changes reconciled.

    Neither a route nor an automatic retry. Reopening requires separate operator
    authorization. Even the maintenance role cannot preserve pre-incident grants.
    """
    if not all(type(x) is UUID and x.int for x in (operator_id, incident_id)):
        raise Denied
    await require_storage(db)
    await db.execute(
        text("""LOCK TABLE assistant_identity_link, assistant_consent,
        assistant_oauth_grant IN ACCESS EXCLUSIVE MODE NOWAIT""")
    )
    if await db.scalar(text("SELECT is_called FROM assistant_audit_fault")) is not True:
        raise Denied
    if not await db.scalar(
        text("""SELECT id FROM users WHERE id=:actor AND role='ADMIN' AND is_active
        AND principal_type='human' AND NOT is_service_account AND NOT is_synthetic
        AND NOT must_change_password AND erased_at IS NULL AND (locked_until IS NULL OR locked_until<=clock_timestamp())
        FOR SHARE NOWAIT"""),
        {"actor": operator_id},
    ):
        raise Denied
    await _invalidate_all(db, "audit_fault")
    receipt = await db.scalar(
        text("""INSERT INTO access_audit_logs
        (id,actor_user_id,action,after_value,created_at)
        SELECT gen_random_uuid(),id,'assistant.audit_recovered',
        json_build_object('outcome','recorded','incident_id',CAST(:incident AS uuid)),
        clock_timestamp() FROM users WHERE id=:actor AND role='ADMIN' AND is_active
        AND principal_type='human' AND NOT is_service_account AND NOT is_synthetic
        AND NOT must_change_password AND erased_at IS NULL AND (locked_until IS NULL OR locked_until<=clock_timestamp())
        RETURNING id"""),
        {"actor": operator_id, "incident": incident_id},
    )
    if not receipt:
        raise Denied
    # Transactional, owner-only ALTER. Never use a non-transactional setval.
    await db.execute(text("ALTER SEQUENCE assistant_audit_fault RESTART WITH 1"))
