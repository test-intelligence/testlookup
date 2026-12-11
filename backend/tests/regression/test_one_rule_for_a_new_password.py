"""One rule for a new password, wherever one is set.

Five request bodies set a password and each declared its own minimum length;
nothing else was checked, so ``password1`` was accepted everywhere.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core import password_policy as policy
from app.core.config import settings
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


@pytest.mark.parametrize("value", ["password1", "PASSWORD1", "12345678", "qwertyuiop", "TestLookup123", "zzzzzzzzzz"])
def test_a_password_everyone_tries_first_is_refused_without_being_quoted(value):
    reason = policy.refusal(value)
    assert reason == policy.TOO_COMMON and value not in reason


def test_the_operator_can_raise_the_minimum_but_not_lower_it(monkeypatch):
    monkeypatch.setattr(settings, "PASSWORD_MIN_LENGTH", 14)
    assert policy.refusal("eleven-char") == policy.TOO_SHORT.format(minimum=14)
    assert policy.refusal("fourteen-chars") is None
    monkeypatch.setattr(settings, "PASSWORD_MIN_LENGTH", 4)
    assert policy.minimum_length() == policy.MIN_LENGTH_FLOOR


def test_there_is_no_composition_rule():
    """Length and "not a known password" only: a long lower-case phrase is fine."""
    assert policy.refusal("all lower case words here") is None


def test_sign_in_never_applies_the_rule():
    """An existing password keeps working whatever the rule becomes."""
    for model in (schemas.UserLogin,) if hasattr(schemas, "UserLogin") else ():
        assert "check_new_password" not in str(getattr(model, "__pydantic_decorators__", ""))
    assert schemas.ChangePasswordRequest(current_password="password1", new_password=GOOD).current_password == "password1"
