"""JWT authentication and security utilities."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import lru_cache
from typing import Any, Optional, cast

import bcrypt
import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings
from app.core.password_limits import MAX_PASSWORD_LENGTH
from app.core.password_policy import TOO_LONG

# PyJWT, not python-jose (GHSA-3qf3-8w2g-rqmx: jose <= 3.5.0 has an unfixed
# algorithm-confusion bypass and the project is unmaintained). Callers catch
# these two names from HERE rather than from the JWT library, so a library
# swap stays a one-file change:
#   * ``JWTError`` is PyJWT's base class, so it still covers every decode
#     failure python-jose's ``JWTError`` covered (bad signature, malformed
#     token, bad claim, and a key PyJWT refuses to use as an HMAC secret).
#   * ``ExpiredSignatureError`` is a subclass of it, as it was in jose, so a
#     handler that catches it before ``JWTError`` keeps working.
# scripts/quality_gate.py (deps.no-python-jose) keeps jose from coming back.
JWTError = jwt.PyJWTError
ExpiredSignatureError = jwt.ExpiredSignatureError


class AuthenticationAssurance(str, Enum):
    """Authentication method that established a renewable browser session."""

    PASSWORD = "password"
    MFA = "mfa"
    SSO = "sso"


# New credentials use the RFC 9106 low-memory Argon2id profile explicitly so a
# library-default change cannot silently alter the deployment's KDF. The
# library creates a fresh random salt and returns the complete PHC string.
_ARGON2_TIME_COST = 3
_ARGON2_MEMORY_COST_KIB = 64 * 1024
_ARGON2_PARALLELISM = 4
_ARGON2_HASH_LENGTH = 32
_ARGON2_SALT_LENGTH = 16
_ARGON2_PREFIX = "$argon2id$"
_BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2x$", "$2y$")
_BCRYPT_MAX_PASSWORD_BYTES = 72
_BCRYPT_MAX_PASSWORD_CHARACTERS = 72


@lru_cache(maxsize=1)
def _argon2_hasher() -> PasswordHasher:
    return PasswordHasher(
        time_cost=_ARGON2_TIME_COST,
        memory_cost=_ARGON2_MEMORY_COST_KIB,
        parallelism=_ARGON2_PARALLELISM,
        hash_len=_ARGON2_HASH_LENGTH,
        salt_len=_ARGON2_SALT_LENGTH,
        type=Type.ID,
    )


# bcrypt authenticates at most 72 bytes. Verification keeps the pre-5.0 UTF-8
# truncation semantics only for already-stored bcrypt hashes so an upgrade does
# not lock out legacy accounts. It is deliberately never used for a new write
# and successful verification does not automatically replace the stored hash:
# for an old over-72-byte credential, bcrypt did not authenticate the suffix.
def _legacy_bcrypt_bytes(password: str) -> bytes:
    # The first 72 UTF-8 bytes cannot depend on a character after position 72.
    # Slice characters first so an attacker cannot force an unbounded temporary
    # encoding, then reproduce bcrypt's historical byte truncation exactly.
    return password[:_BCRYPT_MAX_PASSWORD_CHARACTERS].encode("utf-8")[
        :_BCRYPT_MAX_PASSWORD_BYTES
    ]


@lru_cache(maxsize=1)
def _unusable_hash_stand_in() -> bytes:
    """A real bcrypt hash of a random value, built once: checked against when the stored value is not a
    bcrypt hash, so such an account answers in the same time as a wrong password."""
    return bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt())


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a recognized PHC Argon2id or legacy bcrypt hash, otherwise fail closed.

    Erased, empty, unsupported and malformed stored values return ``False``
    rather than raising. No successful legacy check is automatically promoted.
    """
    candidate = plain_password or ""
    if isinstance(hashed_password, str) and hashed_password.startswith(_ARGON2_PREFIX):
        over_limit = len(candidate) > MAX_PASSWORD_LENGTH
        argon2_candidate = candidate[:MAX_PASSWORD_LENGTH] if over_limit else candidate
        try:
            matches = _argon2_hasher().verify(hashed_password, argon2_candidate)
            return not over_limit and matches
        except (InvalidHashError, VerificationError):
            return False
    if isinstance(hashed_password, str) and hashed_password.startswith(_BCRYPT_PREFIXES):
        try:
            return bcrypt.checkpw(
                _legacy_bcrypt_bytes(candidate), hashed_password.encode("utf-8")
            )
        except ValueError:
            return False

    # Preserve the existing timing work for erased, empty, malformed and
    # unsupported values instead of returning before a password KDF runs.
    bcrypt.checkpw(_legacy_bcrypt_bytes(candidate), _unusable_hash_stand_in())
    return False


def get_password_hash(password: str) -> str:
    """Hash the entire password with Argon2id and a library-generated salt."""
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(TOO_LONG)
    return _argon2_hasher().hash(password)


def hash_token(raw: str) -> str:
    """Indexed lookup digest for server-generated tokens, including API keys and refresh JTIs."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_access_token(
    subject: Any,
    expires_delta: Optional[timedelta] = None,
    *,
    issued_at: Optional[datetime] = None,
    session_id: Optional[Any] = None,
) -> str:
    now = issued_at or datetime.now(timezone.utc)
    expire = now + (
        expires_delta or timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    # Preserve subsecond precision. A whole-second ``iat`` cannot distinguish
    # a replacement token from a revocation cutoff created earlier in that
    # same second, which makes an immediate post-reset sign-in unusable.
    payload = {
        "sub": str(subject),
        "iat": now.timestamp(),
        "exp": expire,
        "type": "access",
        "jti": uuid.uuid4().hex,
        ISSUER_CLAIM: TOKEN_ISSUER,
    }
    if session_id is not None:
        # Which sign-in session this token belongs to, so the session list can
        # say "this browser". Informational: nothing authorizes on it.
        payload[SESSION_ID_CLAIM] = str(session_id)
    return cast(str, jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM))


#: Access-token claim: the sign-in session (``refresh_token_records.family_id``) the token was issued in.
SESSION_ID_CLAIM = "sid"

#: Who issued a token. Every token this deployment signs says so, and a token
#: that names another issuer is refused. A token signed with the same secret
#: by some other service that shares it (a sibling deployment, a tool given
#: the secret) therefore does not work here unless it claims to be ours.
#: There is no ``aud`` claim on purpose: a release that added one would be
#: rejected by the release before it during a rolling upgrade or a rollback,
#: because the JWT library refuses an audience it was not told to expect.
ISSUER_CLAIM = "iss"
TOKEN_ISSUER = "testlookup"

#: Refresh-token claim: when the session began (epoch seconds), copied on rotation.
SESSION_START_CLAIM = "sst"


def session_started_at(claims: dict, *, now: Optional[datetime] = None) -> datetime:
    """When the session of a decoded refresh token began.

    A token minted before the claim existed, or one whose claim is not a
    number, counts as started now: its session is measured from the first
    refresh after the upgrade, never treated as unlimited. A start in the
    future is clamped to now for the same reason.
    """
    now = now or datetime.now(timezone.utc)
    raw = claims.get(SESSION_START_CLAIM)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return now
    try:
        started = datetime.fromtimestamp(raw, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return now
    return min(started, now)


def session_is_past_its_lifetime(started: datetime, *, now: Optional[datetime] = None) -> bool:
    """True when ``SESSION_ABSOLUTE_LIFETIME_HOURS`` is set and the session is older than it."""
    hours = settings.SESSION_ABSOLUTE_LIFETIME_HOURS
    if hours <= 0:
        return False
    return (now or datetime.now(timezone.utc)) - started > timedelta(hours=hours)


#: Added to the access-token lifetime as the least idle time that can be enforced.
IDLE_TIMEOUT_SLACK_MINUTES = 5


def refresh_token_issued_at(claims: dict[Any, Any], *, now: Optional[datetime] = None) -> datetime:
    """When the presented refresh token was issued, which is when the session was last used.

    Read from ``iat``. A token issued before that claim was added has none:
    its issue time is then worked out from its expiry and the refresh
    lifetime. A claim that cannot be read counts as issued now, so a damaged
    value never ends a session by itself; a time in the future is clamped.
    """
    now = now or datetime.now(timezone.utc)
    raw = claims.get("iat")
    try:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            exp = claims.get("exp")
            if isinstance(exp, bool) or not isinstance(exp, (int, float)):
                return now
            issued = datetime.fromtimestamp(exp, tz=timezone.utc) - timedelta(
                days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS
            )
        else:
            issued = datetime.fromtimestamp(raw, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return now
    return min(issued, now)


def idle_timeout_minutes() -> int:
    """The idle time enforced, or 0 when ``SESSION_IDLE_TIMEOUT_MINUTES`` is off."""
    configured = settings.SESSION_IDLE_TIMEOUT_MINUTES
    if configured <= 0:
        return 0
    return max(configured, settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES + IDLE_TIMEOUT_SLACK_MINUTES)


def session_has_been_idle_too_long(last_used: datetime, *, now: Optional[datetime] = None) -> bool:
    """True when an idle timeout is set and the session was last used longer ago than it."""
    minutes = idle_timeout_minutes()
    if minutes <= 0:
        return False
    return (now or datetime.now(timezone.utc)) - last_used > timedelta(minutes=minutes)


def create_refresh_token(
    subject: Any,
    jti: Optional[str] = None,
    *,
    authentication_assurance: AuthenticationAssurance = AuthenticationAssurance.PASSWORD,
    session_started_at: Optional[datetime] = None,
) -> tuple[str, str, datetime]:
    """Return (encoded_token, jti, expires_at).

    ``session_started_at`` is when the person last signed in. A sign-in leaves
    it out (the session starts now); a rotation passes on the value of the
    token it replaces, so the signed ``sst`` claim survives every refresh and
    ``SESSION_ABSOLUTE_LIFETIME_HOURS`` can be measured from it.

    Callers must persist a `RefreshTokenRecord` using ``hash_token(jti)`` so
    rotation and replay detection can be enforced at refresh time. The signed
    assurance claim lets policy checks distinguish local-password sessions
    from sessions established by MFA or an identity provider.
    """
    issued = datetime.now(timezone.utc)
    expire = issued + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    if jti is None:
        jti = secrets.token_urlsafe(24)
    payload = {
        "sub": str(subject),
        "exp": expire,
        # When this token was issued: the last time the session was used
        # (SESSION_IDLE_TIMEOUT_MINUTES is measured from it).
        "iat": int(issued.timestamp()),
        "type": "refresh",
        "jti": jti,
        ISSUER_CLAIM: TOKEN_ISSUER,
        "auth_assurance": authentication_assurance.value,
        SESSION_START_CLAIM: int((session_started_at or issued).timestamp()),
    }
    token = cast(str, jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM))
    return token, jti, expire


# ── MFA interstitial tokens ──────────────────────────────────────────────────
#
# Between "password verified" and "second factor verified" the caller needs a
# credential, but it MUST NOT be an access token. ``get_current_user`` trusts
# any token whose ``type`` claim is ``"access"`` — and the router-wide
# dependency in ``bootstrap.register_routers`` puts that check on essentially
# every route — so an access token carrying an ``mfa_pending`` marker would be
# a complete bypass of the second factor for anyone who simply ignored the
# marker. There is no marker we could add that the 300-odd existing handlers
# would honour.
#
# Instead these tokens carry their own ``type``. ``decode_token`` rejects a
# type mismatch *at the decode layer*, so presenting one of these as a bearer
# token fails inside ``get_current_user`` before any user is loaded — the same
# defence that already separates access from refresh tokens.
MFA_CHALLENGE_TOKEN_TYPE = "mfa_challenge"      # password OK, awaiting TOTP
MFA_ENROLLMENT_TOKEN_TYPE = "mfa_enroll"        # password OK, policy requires enrollment


def create_mfa_token(
    subject: Any,
    token_type: str,
    *,
    issued_at: Optional[datetime] = None,
) -> tuple[str, str, int]:
    """Mint a short-lived MFA interstitial token.

    Returns ``(encoded_token, jti, expires_in_seconds)``. ``token_type`` must be
    :data:`MFA_CHALLENGE_TOKEN_TYPE` or :data:`MFA_ENROLLMENT_TOKEN_TYPE`; any
    other value is a programming error and raises, because the whole security
    property here rests on the type claim never being ``"access"``.
    """
    if token_type not in (MFA_CHALLENGE_TOKEN_TYPE, MFA_ENROLLMENT_TOKEN_TYPE):
        raise ValueError(f"Not an MFA interstitial token type: {token_type!r}")
    now = issued_at or datetime.now(timezone.utc)
    ttl = max(30, int(settings.MFA_CHALLENGE_TTL_SECONDS))
    expire = now + timedelta(seconds=ttl)
    jti = uuid.uuid4().hex
    payload = {
        "sub": str(subject),
        "iat": now.timestamp(),
        "exp": expire,
        "type": token_type,
        "jti": jti,
        ISSUER_CLAIM: TOKEN_ISSUER,
    }
    token = cast(
        str, jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    )
    return token, jti, ttl


def _verified_claims(token: str) -> dict[Any, Any]:
    """The token's claims, verified under the current secret or the previous one.

    ``JWT_SECRET_KEY_PREVIOUS`` is what makes rotating ``JWT_SECRET_KEY``
    possible without signing everyone out: set the old value there, deploy,
    and tokens signed before the rotation keep verifying until they expire.
    New tokens are always signed with the current secret. The previous secret
    is tried only after the current one fails on the SIGNATURE: an expired or
    malformed token is not retried.
    """
    # The options dict is a fresh literal per call, never shared (PyJWT has
    # mutated a caller's options in place before: GHSA-gvp8-978c-rx2q).
    try:
        return cast(dict[Any, Any], jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM],
            options={"verify_iat": False},
        ))
    except jwt.InvalidSignatureError:
        previous = (settings.JWT_SECRET_KEY_PREVIOUS or "").strip()
        if not previous or previous == settings.JWT_SECRET_KEY:
            raise
        return cast(dict[Any, Any], jwt.decode(
            token, previous, algorithms=[settings.JWT_ALGORITHM], options={"verify_iat": False},
        ))


def decode_token(token: str, expected_type: Optional[str] = None) -> dict[Any, Any]:
    """Decode and validate a JWT token. Raises JWTError on failure.

    When ``expected_type`` is given (e.g. ``"access"`` / ``"refresh"``), the
    token's ``type`` claim must match or a ``JWTError`` is raised — pushing the
    access-vs-refresh confused-deputy check into the decode layer as
    defense-in-depth (callers may still re-check for clearer error messages).

    ``algorithms`` is always the single configured algorithm: the token's own
    ``alg`` header never chooses how it is verified.

    A token that names an issuer must name this deployment (``iss``); one
    signed before issuers were stamped is accepted unless
    ``JWT_REQUIRE_ISSUER`` is on. The signature may be under the previous
    secret while a rotation is in progress (see ``_verified_claims``).

    ``iat`` is minted from PostgreSQL's clock (``auth_session_tokens``), not
    this process's. PyJWT rejects an ``iat`` later than "now" by default, so
    with zero leeway a database clock a fraction of a second ahead of the API
    pod would 401 a freshly issued token. python-jose never checked that, and
    ``exp`` (which IS checked) is what bounds a token's life, so this keeps
    jose's rule instead: ``iat``, when present, must be a number. The options
    dict is built per call, never shared (PyJWT has mutated a caller's options
    in place before: GHSA-gvp8-978c-rx2q).
    """
    payload = _verified_claims(token)
    issuer = payload.get(ISSUER_CLAIM)
    if issuer is None:
        # Signed before this deployment stamped an issuer. Accepted until the
        # operator sets JWT_REQUIRE_ISSUER, once such tokens have expired.
        if settings.JWT_REQUIRE_ISSUER:
            raise jwt.MissingRequiredClaimError(ISSUER_CLAIM)
    elif issuer != TOKEN_ISSUER:
        raise jwt.InvalidIssuerError("Token was not issued by this deployment")
    if "iat" in payload:
        iat = payload["iat"]
        if isinstance(iat, bool) or not isinstance(iat, (int, float)):
            raise jwt.InvalidIssuedAtError("Issued At claim (iat) must be a number")
    if expected_type is not None and payload.get("type") != expected_type:
        raise jwt.InvalidTokenError(f"Unexpected token type: expected {expected_type!r}")
    return payload
