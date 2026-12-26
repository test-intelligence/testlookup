"""Internal consent core. No routes, login, token issuance or browser identity inputs.

The caller must lock an unconsumed AS transaction, authenticate the native
session and provider proof independently, load current static policy, and
commit AS state atomically with the decision. Never deserialize these objects
from the browser. Only the form fields handle, csrf and approve are untrusted.
"""

import json
import re
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from app.services import assistant_grants as grants
from app.services.assistant_grants import READ, Binding, Denied
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True, repr=False)
class Enrollment:
    issuer: str
    client_id: str
    redirect: str
    resource: str
    policy_version: int
    enabled: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class VerifiedTransaction:
    binding: Binding
    transaction_id: UUID
    provider_binding: UUID
    redirect: str
    challenge: str
    method: str
    expires_at: int


@dataclass(frozen=True, slots=True, repr=False)
class NativeProof:
    user_id: UUID
    session: str
    assurance_id: UUID
    authenticated_at: int
    expires_at: int
    mfa_verified: bool


@dataclass(frozen=True, slots=True, repr=False)
class Prompt:
    client_id: str
    project_id: UUID
    resource: str
    scope: str
    handle: str
    csrf: str


# Deliberately narrow static lab subset. No discovery or redirect handling.
_PATH = re.compile(r"https://[a-z0-9]+(?:[.-][a-z0-9]+)+(?:/[A-Za-z0-9_~-]+)*")
_NONCE = re.compile(r"[A-Za-z0-9_-]{43}")


async def require_native(db: AsyncConnection, proof: NativeProof, *, writing: bool) -> int:
    """Supplement trusted session verification with current account and cutoff checks."""
    if (
        type(proof) is not NativeProof
        or proof.mfa_verified is not True
        or any(type(v) is not UUID or not v.int for v in (proof.user_id, proof.assurance_id))
        or type(proof.session) is not str
        or not _NONCE.fullmatch(proof.session)
        or type(proof.authenticated_at) is not int
        or type(proof.expires_at) is not int
    ):
        raise Denied
    lock = " FOR UPDATE" if writing else " FOR SHARE"
    if not await db.scalar(
        text(
            """SELECT id FROM users WHERE id=:uid AND is_active
        AND principal_type='human' AND NOT is_service_account AND NOT is_synthetic
        AND NOT must_change_password AND erased_at IS NULL
        AND (locked_until IS NULL OR locked_until <= clock_timestamp())"""
            + lock
        ),
        {"uid": proof.user_id},
    ):
        raise Denied
    now = await db.scalar(
        text("""SELECT floor(extract(epoch FROM clock_timestamp()))::bigint
        WHERE NOT EXISTS (SELECT 1 FROM auth_token_revocations
        WHERE user_id=:uid AND valid_from IS NOT NULL AND extract(epoch FROM valid_from) >= :issued)"""),
        {"uid": proof.user_id, "issued": proof.authenticated_at},
    )
    if type(now) is not int or not 0 <= now - proof.authenticated_at < 300 or now >= proof.expires_at:
        raise Denied
    return now


async def _context(db, policy, tx, proof, *, writing=False):
    if (
        type(policy) is not Enrollment
        or policy.enabled is not True
        or type(tx) is not VerifiedTransaction
        or type(tx.binding) is not Binding
        or type(proof) is not NativeProof
        or proof.mfa_verified is not True
    ):
        raise Denied
    b = tx.binding
    ids = (
        b.user_id,
        proof.user_id,
        b.link_id,
        b.project_id,
        tx.transaction_id,
        tx.provider_binding,
        proof.assurance_id,
    )
    if any(type(v) is not UUID or not v.int for v in ids) or proof.user_id != b.user_id:
        raise Denied
    paths = (policy.issuer, policy.redirect, policy.resource)
    if any(type(v) is not str or len(v) > 512 or not _PATH.fullmatch(v) for v in paths):
        raise Denied
    fields = (
        b.issuer,
        b.client_id,
        b.resource,
        b.scope,
        tx.redirect,
        tx.method,
        tx.challenge,
        proof.session,
        policy.client_id,
        b.subject,
    )
    if any(type(v) is not str for v in fields):
        raise Denied
    if (
        not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", policy.client_id)
        or not re.fullmatch(r"[!-~]{1,255}", b.subject)
        or not _NONCE.fullmatch(proof.session)
        or not re.fullmatch(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]", tx.challenge)
        or tx.method != "S256"
        or tx.redirect != policy.redirect
        or b.issuer != policy.issuer
        or b.resource != policy.resource
        or b.scope != READ
        or b.client_id != policy.client_id
        or type(policy.policy_version) is not int
        or type(b.policy_version) is not int
        or not 1 <= b.policy_version <= 2147483647
        or b.policy_version != policy.policy_version
    ):
        raise Denied
    now = await require_native(db, proof, writing=writing)
    times = (proof.authenticated_at, proof.expires_at, tx.expires_at)
    if type(tx.expires_at) is not int or now >= tx.expires_at:
        raise Denied
    # Bind all proof fields and the original authorization request to one
    # pending row. Digest inputs are length-delimited via JSON, never logged.
    return ["consent-v1", *(str(v) for v in ids), *fields, b.policy_version, *times]


def _commitment(context, csrf):
    if type(csrf) is not str or not _NONCE.fullmatch(csrf):
        raise Denied
    return sha256(json.dumps([context, csrf], separators=(",", ":")).encode()).hexdigest()


async def prepare(
    db: AsyncConnection, policy: Enrollment, tx: VerifiedTransaction, proof: NativeProof
) -> Prompt:
    context = await _context(db, policy, tx, proof)
    csrf = token_urlsafe(32)
    handle = await grants.begin_consent(
        db, tx.binding, session=_commitment(context, csrf), transaction=tx.transaction_id.hex
    )
    await _context(db, policy, tx, proof)
    b = tx.binding
    return Prompt(b.client_id, b.project_id, b.resource, b.scope, handle, csrf)


async def submit(
    db: AsyncConnection,
    policy: Enrollment,
    tx: VerifiedTransaction,
    proof: NativeProof,
    *,
    handle: str,
    csrf: str,
    approve: bool,
) -> UUID | None:
    if type(handle) is not str or not _NONCE.fullmatch(handle) or type(approve) is not bool:
        raise Denied
    context = await _context(db, policy, tx, proof, writing=True)
    result = await grants.decide(
        db,
        tx.binding,
        session=_commitment(context, csrf),
        transaction=tx.transaction_id.hex,
        handle=handle,
        approve=approve,
        assurance_id=proof.assurance_id,
        provider_binding=tx.provider_binding,
    )
    # A lock wait can outlive the session or step-up window. Abort on expiry.
    await _context(db, policy, tx, proof, writing=True)
    return result
