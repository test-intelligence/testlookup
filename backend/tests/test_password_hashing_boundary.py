"""Argon2id writes and explicit legacy bcrypt verification."""
from __future__ import annotations

import bcrypt
import pytest

from app.core.security import get_password_hash, verify_password


@pytest.mark.parametrize("password", ["ab" * 64, "é界" * 64])
def test_full_length_password_hashes_every_character(password):
    assert len(password) == 128
    hashed = get_password_hash(password)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert verify_password(password, hashed) is True


def test_argon2_rejects_a_wrong_suffix_after_bcrypts_old_boundary():
    password = "a" * 72 + "b" * 56
    hashed = get_password_hash(password)
    assert verify_password("a" * 72 + "b" * 55 + "c", hashed) is False


def test_argon2_hash_and_verify_boundaries_reject_more_than_128_characters():
    valid = "ab" * 64
    hashed = get_password_hash(valid)
    with pytest.raises(ValueError, match="at most 128 characters"):
        get_password_hash(valid + "c")
    assert verify_password(valid + "c", hashed) is False


def test_argon2_uses_a_fresh_library_generated_salt():
    first = get_password_hash("correct horse battery staple")
    second = get_password_hash("correct horse battery staple")
    assert first != second
    assert verify_password("correct horse battery staple", first) is True
    assert verify_password("correct horse battery staple", second) is True


@pytest.fixture
def genuine_legacy_bcrypt_credential() -> tuple[str, str]:
    """A genuine old bcrypt row whose original password exceeds the Argon2id cap."""
    password = "legacy-correct-password-" + "a" * 128
    historical_input = password[:72].encode("utf-8")[:72]
    hashed = bcrypt.hashpw(historical_input, bcrypt.gensalt()).decode("utf-8")
    return password, hashed


def test_genuine_legacy_bcrypt_hash_still_verifies(genuine_legacy_bcrypt_credential):
    password, hashed = genuine_legacy_bcrypt_credential
    assert len(password) > 128
    assert verify_password(password, hashed) is True
    assert verify_password("x" + password[1:], hashed) is False


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "plain-text",
        "!erased",
        "$argon2id$broken",
        "$argon2i$v=19$m=65536,t=3,p=4$broken",
        "$2b$broken",
        "$2x$broken",
    ],
)
def test_malformed_erased_and_unsupported_hashes_fail_closed(stored):
    assert verify_password("any password", stored) is False
