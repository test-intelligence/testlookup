"""Whoever ends a person's sessions decides about their connected assistants too.

``revoke_all_user_tokens`` ends session tokens. An assistant connected through
OAuth holds its own tokens, which that call does not touch, so each place that
makes it must say which it means: the connections end with the sessions, or
they stay and here is why. A new call site fails this test until it is listed.

What each path does is tested where it lives
(``tests/routers/test_oauth_token_and_connection_routes.py``).
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

APP = Path(__file__).resolve().parents[2] / "app"
CUTOFF = "revoke_all_user_tokens"
#: Either of these ends every connection the person approved.
ENDS_CONNECTIONS = {"end_connections_of_person", "_disconnect_assistants"}

ENDS = {
    "routers/auth.py::reset_password": "a reset link sets a new password: the old one may have been someone else's",
    "routers/auth.py::first_time_reset": "the first password replaces the one an administrator set",
    "routers/auth.py::change_password": "a new password",
    "routers/auth.py::logout": "sign out everywhere, when the person also asks to revoke their keys",
    "services/default_qa_lead_service.py::reset_default_qa_lead_password": "a new password on a shared account",
    "services/subject_erasure_service.py::stage_lockout": "the account is being erased",
    "services/user_lockout.py::stage_credential_revocation": "the account is switched off or its credentials are revoked",
    "services/user_lockout.py::stage_session_revocation": "an administrator ends all of the person's access",
}
KEEPS = {
    "routers/auth.py::refresh_tokens": "a copied browser refresh token; a connection has its own, with the same rule",
    "routers/mfa.py::_replace_sessions_after_mfa_enrollment": "the person adds a factor; nothing suggests a stranger",
    "routers/sso.py::saml_single_logout": "signing out at the identity provider is a plain sign-out",
    "services/subject_erasure_service.py::_pseudonymise_row": "the lock-out earlier in the same erasure ended them",
}


def _called(node: ast.AST) -> set[str]:
    names = set()
    for call in (child for child in ast.walk(node) if isinstance(child, ast.Call)):
        if isinstance(call.func, ast.Name):
            names.add(call.func.id)
        elif isinstance(call.func, ast.Attribute):
            names.add(call.func.attr)
    return names


def _call_sites() -> dict[str, set[str]]:
    """Every function in the app that ends all sessions of a person, with the names it calls."""
    found = {}
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if CUTOFF not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and CUTOFF in (called := _called(node)):
                found[f"{path.relative_to(APP).as_posix()}::{node.name}"] = called
    return found


def test_every_place_that_ends_all_sessions_is_listed():
    listed = ENDS.keys() | KEEPS.keys()
    sites = _call_sites().keys()
    assert sites - listed == set(), "say in ENDS or KEEPS what happens to the person's connected assistants here"
    assert listed - sites == set(), "listed, but no longer ends sessions"


@pytest.mark.parametrize("site", sorted(ENDS))
def test_a_place_that_says_it_ends_connections_does(site):
    assert _call_sites()[site] & ENDS_CONNECTIONS, f"{site}: {ENDS[site]}"


@pytest.mark.parametrize("site", sorted(KEEPS))
def test_a_place_that_says_it_keeps_them_does(site):
    assert not _call_sites()[site] & ENDS_CONNECTIONS, f"{site}: {KEEPS[site]}"
