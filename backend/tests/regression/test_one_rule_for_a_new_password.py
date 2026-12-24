"""One rule for a new password, wherever one is set.

Five request bodies set a password and each declared its own minimum length;
nothing else was checked, so ``password1`` was accepted everywhere.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core import password_policy as policy
from app.core.config import Settings, settings
from app.core.password_limits import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.models import schemas

GOOD = "correct-horse-battery"

BODIES = [
    (schemas.UserCreate, "password", {"email": "ada@example.com", "username": "ada_l"}),
    (schemas.AcceptInvitationRequest, "password", {"token": "t", "username": "ada_l"}),
    (schemas.ChangePasswordRequest, "new_password", {"current_password": "whatever-it-was"}),
    (schemas.FirstTimeResetRequest, "new_password", {"confirm_password": GOOD}),
    (schemas.RedeemResetLinkRequest, "new_password", {"token": "t"}),
]


def _refused(model, field, extra, value) -> str:
    with pytest.raises(ValidationError) as refused:
        model(**extra, **{field: value})
    return str(refused.value)


@pytest.mark.parametrize("model,field,extra", BODIES)
def test_every_place_a_password_is_set_applies_the_rule(model, field, extra):
    assert getattr(model(**extra, **{field: GOOD}), field) == GOOD
    assert "most commonly used" in _refused(model, field, extra, "Password123")
    assert "most commonly used" in _refused(model, field, extra, "aaaaaaaaaaaa")
    _refused(model, field, extra, "short")


@pytest.mark.parametrize("model,field,extra", BODIES)
@pytest.mark.parametrize("value", ["ab" * 64, "éa" * 64])
def test_every_new_password_accepts_the_full_character_cap(model, field, extra, value):
    assert len(value) == MAX_PASSWORD_LENGTH
    assert getattr(model(**extra, **{field: value}), field) == value


@pytest.mark.parametrize("model,field,extra", BODIES)
def test_every_new_password_rejects_more_than_128_characters(model, field, extra):
    assert "at most 128 characters" in _refused(model, field, extra, "ab" * 65)


@pytest.mark.parametrize("value", ["password1", "PASSWORD1", "12345678", "qwertyuiop", "TestLookup123", "zzzzzzzzzz"])
def test_a_password_everyone_tries_first_is_refused_without_being_quoted(value):
    reason = policy.refusal(value)
    assert reason == policy.TOO_COMMON and value not in reason


def test_the_operator_can_raise_the_minimum_to_the_shared_cap(monkeypatch):
    monkeypatch.setattr(settings, "PASSWORD_MIN_LENGTH", MAX_PASSWORD_LENGTH)
    assert policy.refusal("ab" * 63 + "a") == policy.TOO_SHORT.format(minimum=MAX_PASSWORD_LENGTH)
    assert policy.refusal("ab" * 64) is None
    assert policy.refusal("éa" * 64) is None


@pytest.mark.parametrize("minimum", [MIN_PASSWORD_LENGTH - 1, MAX_PASSWORD_LENGTH + 1])
def test_password_minimum_outside_schema_bounds_is_rejected(minimum):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, PASSWORD_MIN_LENGTH=minimum)


def test_there_is_no_composition_rule():
    """Length and "not a known password" only: a long lower-case phrase is fine."""
    assert policy.refusal("all lower case words here") is None
    assert policy.refusal("éa" * 64) is None


def test_sign_in_never_applies_the_rule():
    """An existing password keeps working whatever the rule becomes."""
    for model in (schemas.UserLogin,) if hasattr(schemas, "UserLogin") else ():
        assert "check_new_password" not in str(getattr(model, "__pydantic_decorators__", ""))
    request = schemas.ChangePasswordRequest(current_password="password1", new_password=GOOD)
    assert request.current_password == "password1"
