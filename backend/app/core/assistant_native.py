"""Native-side, server-only proof for a fresh TestLookup MFA sign-in.

Use only inside the existing trusted login boundary after all login policy checks.
Never source a receipt from a request. No credential is returned to the AS,
no session is extended, and no router or new password login is registered.
"""

import math
import re
from dataclasses import dataclass
from uuid import UUID

from app.core import security
from app.services import assistant_consent as consent
from app.services.assistant_grants import Denied
from sqlalchemy import text


@dataclass(frozen=True, slots=True, repr=False)
class Receipt:
    proof: consent.NativeProof
    family: UUID
    access_jti: str
    refresh_digest: str
    mfa_step: int


async def current(db, receipt, *, writing=True):
    """Load only via a trusted browser-session store, on each resolve."""
    if type(receipt) is not Receipt:
        raise Denied
    n = receipt.proof
    await consent.require_native(db, n, writing=writing)
    if not await db.scalar(
        text("""SELECT 1 FROM refresh_token_records r
        JOIN users u ON u.id=r.user_id
        WHERE r.id=:id AND r.user_id=:uid AND r.family_id=:family AND r.jti_hash=:digest
        AND r.rotated_to_id IS NULL AND r.revoked_at IS NULL AND NOT r.replay_detected
        AND r.last_used_at IS NOT NULL
        AND (:idle=0 OR r.last_used_at>clock_timestamp()-make_interval(mins=>:idle))
        AND r.expires_at>clock_timestamp() AND u.mfa_enabled AND u.mfa_last_used_step=:step
        AND u.has_local_password AND u.mfa_enrolled_at IS NOT NULL
        AND u.mfa_enrolled_at<=r.session_started_at
        AND NOT EXISTS(SELECT FROM auth_token_revocations WHERE jti=:jti)
        FOR SHARE OF r"""),
        dict(
            idle=security.idle_timeout_minutes(),
            id=n.assurance_id,
            uid=n.user_id,
            family=receipt.family,
            digest=receipt.refresh_digest,
            step=receipt.mfa_step,
            jti=receipt.access_jti,
        ),
    ):
        raise Denied
    return n


async def attest(db, *, access, refresh, browser_nonce):
    """Resolve the original MFA pair locally. Neither JWT leaves this method."""
    if any(type(t) is not str or not 1 <= len(t) <= 4096 for t in (access, refresh)):
        raise Denied
    try:
        a = security.decode_token(access, expected_type="access")
        r = security.decode_token(refresh, expected_type="refresh")
        uid = UUID(a["sub"])
        family = UUID(a["sid"])
        if (
            not family.int
            or str(family) != a["sid"]
            or a["sub"] != r["sub"]
            or str(uid) != a["sub"]
            or a["iss"] != security.TOKEN_ISSUER
            or r["iss"] != security.TOKEN_ISSUER
            or r["auth_assurance"] != security.AuthenticationAssurance.MFA.value
            or type(a["jti"]) is not str
            or not re.fullmatch("[0-9a-f]{32}", a["jti"])
            or type(r["jti"]) is not str
            or not re.fullmatch("[A-Za-z0-9_-]{32}", r["jti"])
            or any(type(v) is not int for v in (r["sst"], r["iat"], r["exp"], a["exp"]))
            or type(a["iat"]) not in (int, float)
            or not math.isfinite(a["iat"])
            or r["iat"] != r["sst"]
            or not r["sst"] <= a["iat"] < r["sst"] + 5
        ):
            raise Denied
        digest = security.hash_token(r["jti"])
    except (security.JWTError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise Denied from None
    row = (
        await db.execute(
            text("""SELECT r.id,u.mfa_last_used_step AS step
        FROM users u JOIN refresh_token_records r ON r.user_id=u.id
        WHERE u.id=:uid AND r.jti_hash=:digest AND r.family_id=:family
        AND extract(epoch FROM r.session_started_at)>=:started
        AND extract(epoch FROM r.session_started_at)<:started+2
        AND extract(epoch FROM clock_timestamp())>=:issued
        AND NOT EXISTS(SELECT FROM refresh_token_records prev WHERE prev.rotated_to_id=r.id)
        FOR UPDATE OF u"""),
            dict(uid=uid, family=family, digest=digest, started=r["sst"], issued=a["iat"]),
        )
    ).one_or_none()
    if not row or type(row.step) is not int:
        raise Denied
    proof = consent.NativeProof(
        uid, browser_nonce, UUID(bytes=row.id.bytes), r["sst"], min(a["exp"], r["exp"], r["sst"] + 300), True
    )
    receipt = Receipt(proof, family, a["jti"], digest, row.step)
    await current(db, receipt)
    return receipt


@dataclass(frozen=True, slots=True, repr=False)
class Login:
    issuer: str
    client: str
    subject: str
    nonce: str


def browser_loader(*, lookup, verify):
    """One dedicated secure cookie. Server state owns both sessions.

    The store must expire and revoke handles and return the exact committed
    native receipt and pending exchange. The provider adapter verifies the
    original login and current status independently by evidence ID.
    """
    from app.core.assistant_exchange import Session
    from app.core.assistant_link import Flow

    async def load(db, request):
        cookies = request.headers.getlist("cookie")
        if len(cookies) != 1:
            raise Denied
        match = re.fullmatch(r"__Host-tl-consent=([A-Za-z0-9_-]{43})", cookies[0])
        if not match:
            raise Denied
        pair = await lookup(db, security.hash_token(match[1]))
        if type(pair) is not tuple or len(pair) != 2:
            raise Denied
        receipt, session = pair
        if type(receipt) is not Receipt or type(session) is not Session or type(session.flow) is not Flow:
            raise Denied
        f = session.flow
        if receipt.proof != f.native or receipt.access_jti != f.native_jti:
            raise Denied
        await current(db, receipt, writing=request.method == "POST")
        login = await verify(f.evidence)
        if type(login) is not Login or login != Login(f.issuer, f.mapping.login_client, f.subject, f.nonce):
            raise Denied
        return session

    return load
