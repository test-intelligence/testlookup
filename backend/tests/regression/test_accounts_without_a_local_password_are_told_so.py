"""An account with no password of its own is told so, not "Password is incorrect".

Single sign-on and SCIM create an account with a bcrypt hash of a random
token, because the column is not nullable. Two-factor enrolment, disabling it
and reissuing recovery codes all ask for the account password. Such a person
could type anything: the answer was "Password is incorrect" and each try
counted toward locking the account.

``users.has_local_password`` (migration 0281) records which accounts those
are. The three routes refuse them with a 409 that explains, before the
password is looked at and without counting an attempt. An account that later
chooses a password (reset link, change password) becomes an ordinary one.
"""
from __future__ import annotations

import inspect
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.postgres import User
from app.models.schemas import MfaStatusResponse
from app.routers import auth, mfa
from app.services import default_qa_lead_service, scim_service, sso_service

MIGRATION = (
    Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0281_users_have_a_local_password_marker.py"
)


def test_an_account_without_a_local_password_is_refused_with_an_explanation():
    with pytest.raises(HTTPException) as refused:
        mfa._refuse_without_local_password(SimpleNamespace(has_local_password=False))
    assert refused.value.status_code == 409
    assert "identity provider" in refused.value.detail and "incorrect" not in refused.value.detail


@pytest.mark.parametrize("user", [SimpleNamespace(has_local_password=True), SimpleNamespace()])
def test_an_ordinary_account_is_not_refused(user):
    mfa._refuse_without_local_password(user)


@pytest.mark.parametrize("handler", [mfa.start_enrollment, mfa.disable_mfa, mfa.reissue_recovery_codes])
def test_each_route_that_asks_for_the_password_checks_first_and_counts_nothing(handler):
    source = inspect.getsource(handler)
    refusal = source.index("_refuse_without_local_password(")
    assert refusal < source.index("verify_password("), "the explanation comes before the password is looked at"
    assert refusal < source.index("_count_failed_attempt("), "no attempt is counted for an account with no password"


def test_the_column_defaults_to_true_and_is_never_null():
    column = User.__table__.c.has_local_password
    assert column.nullable is False and column.default.arg is True
    assert str(column.server_default.arg) == "true"


@pytest.mark.parametrize("module", [sso_service, scim_service])
def test_accounts_created_by_single_sign_on_or_scim_are_marked(module):
    source = inspect.getsource(module)
    created = re.search(r"User\((?:(?!\n    \)|\n            \)).)*?get_password_hash\(secrets\.token_urlsafe\(32\)\).*?\)\n", source, re.S)
    assert created and "has_local_password=False" in created.group(0)


def test_choosing_a_password_makes_the_account_an_ordinary_one():
    source = inspect.getsource(auth)
    chosen = [m.start() for m in re.finditer(r"hashed_password = get_password_hash\(payload\.new_password\)", source)]
    assert len(chosen) == 3, "reset link, first-time reset, change password"
    for position in chosen:
        assert "has_local_password = True" in source[position:position + 160]


def test_the_default_qa_lead_is_marked_by_whether_a_password_was_chosen():
    assert "user.has_local_password = bool(new_password)" in inspect.getsource(default_qa_lead_service)


def test_the_status_route_says_whether_there_is_a_password():
    assert MfaStatusResponse(enabled=False).has_local_password is True
    assert "has_local_password=" in inspect.getsource(mfa.mfa_status)


# ── migration 0281: which existing accounts are marked ───────────────────────


def _backfill_sql() -> str:
    text = MIGRATION.read_text(encoding="utf-8")
    return re.search(r'op\.execute\(\s*"""(.*?)"""', text, re.S).group(1)


def test_the_migration_marks_only_accounts_it_can_be_sure_of():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE users (id TEXT PRIMARY KEY, has_local_password BOOLEAN NOT NULL DEFAULT 1)")
    db.execute("CREATE TABLE identity_events (user_id TEXT, event_type TEXT)")
    events = {
        "local": ["USER_CREATED", "LOGIN_SUCCESS"],
        "jit": ["JIT_PROVISIONED", "SSO_LOGIN"],
        "scim": ["SCIM_USER_CREATED"],
        "jit_then_reset": ["JIT_PROVISIONED", "PASSWORD_RESET_REDEEMED"],
        "scim_then_changed": ["SCIM_USER_CREATED", "PASSWORD_CHANGED"],
        "linked_local": ["USER_CREATED", "ACCOUNT_LINKED", "SSO_LOGIN"],   # had a password before linking
        "events_purged": [],                                               # nothing left to go on
    }
    for user, kinds in events.items():
        db.execute("INSERT INTO users (id) VALUES (?)", (user,))
        db.executemany("INSERT INTO identity_events VALUES (?, ?)", [(user, kind) for kind in kinds])
    db.execute(_backfill_sql().replace("false", "0"))
    marked = {row[0] for row in db.execute("SELECT id FROM users WHERE has_local_password = 0")}
    assert marked == {"jit", "scim"}


def test_the_migration_follows_the_latest_one_and_can_be_undone():
    text = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0281"' in text and 'down_revision = "0280"' in text
    assert 'op.drop_column("users", "has_local_password")' in text
    assert "server_default=sa.text(\"true\")" in text
