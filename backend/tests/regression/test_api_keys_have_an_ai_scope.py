"""API keys have an ``ai`` scope for the routes that use a language model.

Scopes were ``project:read``, ``stream:write``, ``project:write`` and
``project:admin``. Any scoped key that could write could also chat and
generate, and a read-only key could do neither: there was no way to say "this
key may ask questions and nothing else", and no way to say "this CI key may
write results but not spend model budget".

``ai`` is that scope. By default it only adds: on a route that asks a question
(chat) a scoped key holding ``ai`` no longer needs ``project:write``, and
everything else behaves as before. With ``API_KEY_AI_SCOPE_REQUIRED=true`` a
scoped key needs ``ai`` on every AI route. A signed-in session and a legacy key
with no scopes are never affected.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core import deps
from app.core.config import settings
from app.models.postgres import UserRole
from app.routers import agent_invoke, chat, rag_generation, test_management_ai, test_management_plans
from app.routers import change_requests, test_management_strategies


def _key(*scopes: str):
    user = SimpleNamespace(id=uuid.uuid4(), role=UserRole.QA_ENGINEER.value, is_active=True)
    grant = deps.ApiKeyGrant(key_id=uuid.uuid4(), scopes=tuple(scopes), expires_at=None)
    return deps._bind_api_key_grant(user, grant)


def _session():
    return SimpleNamespace(id=uuid.uuid4(), role=UserRole.QA_ENGINEER.value, is_active=True)


def _request(endpoint, method: str = "POST"):
    return SimpleNamespace(method=method, scope={"endpoint": endpoint}, path_params={})


def _allowed(request, user) -> bool:
    """What ``get_current_active_user`` and the project guards decide for this key on this route."""
    try:
        if (
            deps._is_write(request)
            and not deps._route_takes_scoped_key_writes(request)
            and not deps._ai_scope_alone_allows_this_write(request, user)
        ):
            deps._refuse_scoped_key_without_write_scope(user)
        deps._refuse_scoped_key_without_ai_scope(request, user)
        deps._refuse_scoped_key_write(request, user)
    except HTTPException as refused:
        assert refused.status_code == 403
        return False
    return True


ASK = chat.send_message
GENERATE = test_management_ai.ai_generate_cases


async def _ordinary_write():
    return None


def test_the_scope_is_in_the_server_vocabulary():
    assert deps.AI_SCOPE == "ai" and "ai" in deps.API_KEY_SCOPES


@pytest.mark.parametrize(
    ("handler", "kind"),
    [
        (chat.create_session, deps.AI_ASK),
        (chat.send_message, deps.AI_ASK),
        (chat.stream_message, deps.AI_ASK),
        (rag_generation.rag_generate, deps.AI_GENERATE),
        (change_requests.generate_again, deps.AI_GENERATE),
        (test_management_ai.ai_generate_cases, deps.AI_GENERATE),
        (test_management_ai.ai_generate_cases_async, deps.AI_GENERATE),
        (test_management_ai.ai_requirements_async, deps.AI_GENERATE),
        (test_management_ai.ai_review_case, deps.AI_GENERATE),
        (test_management_ai.ai_coverage_analysis, deps.AI_GENERATE),
        (test_management_plans.ai_create_plan, deps.AI_GENERATE),
        (test_management_plans.ai_create_plan_async, deps.AI_GENERATE),
        (test_management_strategies.ai_generate_strategy, deps.AI_GENERATE),
        (test_management_strategies.ai_generate_strategy_async, deps.AI_GENERATE),
        (agent_invoke.invoke_agent, deps.AI_GENERATE),
    ],
)
def test_the_ai_routes_are_marked(handler, kind):
    assert deps._route_ai_kind(_request(handler)) == kind


def test_an_unknown_kind_is_a_programming_error():
    with pytest.raises(ValueError):
        deps.uses_ai("summarise")


# ── default: the scope only adds ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("scopes", "route", "allowed"),
    [
        (("project:read", "ai"), ASK, True),          # new: a read-only key may ask
        (("ai",), ASK, True),
        (("project:read",), ASK, False),               # as before
        (("stream:write",), ASK, False),               # as before
        (("project:write",), ASK, True),               # as before
        (("project:admin",), ASK, True),               # as before
        (("project:read", "ai"), GENERATE, False),     # generation still needs a write scope
        (("project:write",), GENERATE, True),          # as before
        (("project:write", "ai"), GENERATE, True),
    ],
)
def test_by_default_ai_lets_a_key_ask_and_changes_nothing_else(monkeypatch, scopes, route, allowed):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", False)
    assert _allowed(_request(route), _key(*scopes)) is allowed


def test_ai_does_not_let_a_key_write_anywhere_else(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", False)
    assert _allowed(_request(_ordinary_write), _key("project:read", "ai")) is False
    assert _allowed(_request(_ordinary_write, "DELETE"), _key("ai")) is False


# ── API_KEY_AI_SCOPE_REQUIRED ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("scopes", "route", "allowed"),
    [
        (("project:write",), ASK, False),              # write alone is no longer enough
        (("project:admin",), GENERATE, False),
        (("project:write", "ai"), ASK, True),
        (("project:read", "ai"), ASK, True),
        (("project:write", "ai"), GENERATE, True),
        (("project:read", "ai"), GENERATE, False),     # ai alone never generates
    ],
)
def test_required_a_scoped_key_needs_ai_on_every_ai_route(monkeypatch, scopes, route, allowed):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", True)
    assert _allowed(_request(route), _key(*scopes)) is allowed


def test_required_the_refusal_names_the_scope(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", True)
    with pytest.raises(HTTPException) as refused:
        deps._refuse_scoped_key_without_ai_scope(_request(ASK), _key("project:write"))
    assert refused.value.status_code == 403 and "'ai'" in refused.value.detail


def test_required_other_routes_are_not_affected(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", True)
    assert _allowed(_request(_ordinary_write), _key("project:write")) is True


@pytest.mark.parametrize("required", [False, True])
@pytest.mark.parametrize("route", [ASK, GENERATE])
def test_a_session_and_a_legacy_key_are_never_affected(monkeypatch, required, route):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", required)
    assert _allowed(_request(route), _session()) is True
    assert _allowed(_request(route), _key()) is True   # no scopes: the legacy full-access key


def test_an_administration_route_still_needs_project_admin(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_AI_SCOPE_REQUIRED", False)
    with pytest.raises(HTTPException):
        deps._refuse_scoped_key_write(_request(ASK), _key("project:read", "ai"), admin=True)
