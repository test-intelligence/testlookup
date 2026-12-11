"""A token says who issued it, and the signing secret can be rotated.

A token signed with the same secret by another service that shares it was
accepted here. And rotating ``JWT_SECRET_KEY`` signed everyone out at once,
which is why it was never rotated.
"""
from __future__ import annotations

import time

import jwt
import pytest

from app.core import security
from app.core.config import settings

OLD, NEW = "o" * 48, "n" * 48


def _signed(secret: str, **claims) -> str:
    payload = {"sub": "u-1", "type": "access", "exp": int(time.time()) + 600, **claims}
    return jwt.encode(payload, secret, algorithm=settings.JWT_ALGORITHM)


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", NEW)
    monkeypatch.setattr(settings, "JWT_SECRET_KEY_PREVIOUS", "")
    monkeypatch.setattr(settings, "JWT_REQUIRE_ISSUER", False)


def test_every_token_this_deployment_signs_names_it():
    from app.core.security import AuthenticationAssurance

    access = security.decode_token(security.create_access_token("u-1"), expected_type="access")
    refresh_token = security.create_refresh_token("u-1", authentication_assurance=AuthenticationAssurance.PASSWORD)
    refresh_token = refresh_token[0] if isinstance(refresh_token, tuple) else refresh_token
    refresh = security.decode_token(refresh_token, expected_type="refresh")
    assert access["iss"] == refresh["iss"] == security.TOKEN_ISSUER
    assert "aud" not in access, "an audience would be refused by the previous release during an upgrade or rollback"


def test_a_token_that_names_another_issuer_is_refused():
    with pytest.raises(jwt.InvalidIssuerError):
        security.decode_token(_signed(NEW, iss="some-other-service"))


def test_a_token_from_before_issuers_were_stamped_works_until_the_operator_requires_one(monkeypatch):
    legacy = _signed(NEW)
    assert security.decode_token(legacy)["sub"] == "u-1"
    monkeypatch.setattr(settings, "JWT_REQUIRE_ISSUER", True)
    with pytest.raises(jwt.MissingRequiredClaimError):
        security.decode_token(legacy)
    assert security.decode_token(_signed(NEW, iss=security.TOKEN_ISSUER))["sub"] == "u-1"


def test_after_a_rotation_tokens_signed_with_the_previous_secret_keep_working(monkeypatch):
    before = _signed(OLD, iss=security.TOKEN_ISSUER)
    with pytest.raises(jwt.InvalidSignatureError):
        security.decode_token(before)

    monkeypatch.setattr(settings, "JWT_SECRET_KEY_PREVIOUS", OLD)
    assert security.decode_token(before)["sub"] == "u-1"
    # New tokens are signed with the current secret only.
    fresh = security.create_access_token("u-2")
    assert jwt.decode(fresh, NEW, algorithms=[settings.JWT_ALGORITHM], options={"verify_iat": False})["sub"] == "u-2"
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(fresh, OLD, algorithms=[settings.JWT_ALGORITHM], options={"verify_iat": False})


def test_the_previous_secret_does_not_revive_an_expired_or_foreign_token(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY_PREVIOUS", OLD)
    expired = _signed(OLD, iss=security.TOKEN_ISSUER, exp=int(time.time()) - 5)
    with pytest.raises(jwt.ExpiredSignatureError):
        security.decode_token(expired)
    with pytest.raises(jwt.InvalidSignatureError):
        security.decode_token(_signed("x" * 48, iss=security.TOKEN_ISSUER))
    with pytest.raises(jwt.InvalidIssuerError):
        security.decode_token(_signed(OLD, iss="some-other-service"))


def test_the_token_type_check_still_applies():
    with pytest.raises(jwt.InvalidTokenError):
        security.decode_token(_signed(NEW, iss=security.TOKEN_ISSUER, type="refresh"), expected_type="access")
