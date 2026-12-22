"""One rule for a new password, wherever one is set.

Five request bodies set a password (sign-up, an accepted invitation, a
password change, the first-time reset and a redeemed reset link) and each
declared its own ``min_length=8``. Nothing else was checked, so ``password``
followed by a digit, or a row of the same key, was accepted everywhere.

``check_new_password`` is that rule in one place:

* 8 to 128 characters, with ``PASSWORD_MIN_LENGTH`` setting the minimum;
* not one of the passwords everyone tries first, and not one character repeated.

It is a rule for a NEW password only. A password that already exists keeps
working: sign-in never applies it, so nobody is locked out by an upgrade or by
a raised minimum; they meet the rule the next time they set one.

There is deliberately no composition rule (a digit, a capital, a symbol).
Length and "not a known password" are what current guidance asks for;
composition rules mostly produce ``Password1!``.
"""
from __future__ import annotations

from app.core.password_limits import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH

#: Backwards-compatible name used by policy callers and tests.
MIN_LENGTH_FLOOR = MIN_PASSWORD_LENGTH

#: Passwords of eight or more characters that every guessing list starts
#: with. Compared after lower-casing. Short on purpose: a first line, not a
#: breach corpus.
COMMON_PASSWORDS: frozenset[str] = frozenset({
    "password", "password1", "password12", "password123", "password1234", "passw0rd", "p@ssw0rd", "p@ssword",
    "12345678", "123456789", "1234567890", "0123456789", "87654321", "11111111", "00000000", "12341234",
    "qwertyui", "qwertyuiop", "qwerty123", "qwerty1234", "1q2w3e4r", "1q2w3e4r5t", "1qaz2wsx", "zaq12wsx",
    "asdfghjk", "asdfghjkl", "abcd1234", "abc12345", "a1b2c3d4", "iloveyou", "sunshine", "princess",
    "football", "baseball", "superman", "trustno1", "welcome1", "welcome123", "letmein1", "letmein123",
    "admin123", "admin1234", "administrator", "changeme", "changeme123", "default123", "testlookup",
    "testlookup1", "testlookup123",
})

TOO_SHORT = "The password must be at least {minimum} characters long."
TOO_LONG = f"The password must be at most {MAX_PASSWORD_LENGTH} characters long."
INVALID_MINIMUM = (
    f"PASSWORD_MIN_LENGTH must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH}."
)
TOO_COMMON = (
    "That password is one of the most commonly used and is the first an attacker tries. Choose a different one."
)


def minimum_length() -> int:
    """Return the configured minimum, rejecting a value outside schema bounds."""
    from app.core.config import settings

    configured = int(getattr(settings, "PASSWORD_MIN_LENGTH", MIN_PASSWORD_LENGTH))
    if not MIN_PASSWORD_LENGTH <= configured <= MAX_PASSWORD_LENGTH:
        raise ValueError(INVALID_MINIMUM)
    return configured


def refusal(password: str) -> str | None:
    """Why ``password`` may not be set, or ``None``. The sentence never quotes the password."""
    if len(password) > MAX_PASSWORD_LENGTH:
        return TOO_LONG
    minimum = minimum_length()
    if len(password) < minimum:
        return TOO_SHORT.format(minimum=minimum)
    lowered = password.lower()
    if lowered in COMMON_PASSWORDS or len(set(password)) == 1:
        return TOO_COMMON
    return None


def check_new_password(password: str) -> str:
    """The password unchanged, or ``ValueError`` with a sentence for the person."""
    reason = refusal(password)
    if reason is not None:
        raise ValueError(reason)
    return password
