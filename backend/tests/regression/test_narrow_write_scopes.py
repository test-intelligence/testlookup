"""TM-8 W3: a key can write test cases, or run test plans, and nothing else.

``project:write`` was the smallest scope that could record a test result, and
it also changes runs, triage, suites and plans. ``testcase:write`` and
``testplan:execute`` are each enough on the routes marked with them, and on no
other write. They change nothing for a session, a legacy key without scopes or
a key holding ``project:write``, and no role check moves: the routes that
approve, delete or need a QA lead are not marked.

Every route of the real app is walked, so a new mark is reviewed here.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from app.core import deps
from app.main import app
from app.models.postgres import UserRole

TM = "/api/v1/test-management"
MARKED = {
    "testcase:write": {
        ("POST", f"{TM}/cases"),
        ("PATCH", f"{TM}/cases/{{case_id}}"),
        ("POST", f"{TM}/cases/import"),
        ("POST", f"{TM}/cases/{{case_id}}/clone"),
        ("POST", f"{TM}/cases/{{case_id}}/restore"),
        ("POST", f"{TM}/cases/{{case_id}}/request-review"),
        ("POST", f"{TM}/cases/{{case_id}}/comments"),
        ("POST", f"{TM}/cases/{{case_id}}/requirements"),
        ("POST", f"{TM}/case-files"),
        ("POST", f"{TM}/case-imports"),
        ("POST", f"{TM}/case-imports/{{import_id}}/apply"),
        ("POST", f"{TM}/case-imports/{{import_id}}/cancel"),
    },
    "testplan:execute": {
        ("POST", f"{TM}/plans/{{plan_id}}/runs"),
        ("POST", f"{TM}/plan-runs/{{plan_run_id}}/items/{{run_item_id}}/results"),
        ("POST", f"{TM}/plan-runs/{{plan_run_id}}/results/{{result_id}}/files"),
        ("PATCH", f"{TM}/plans/{{plan_id}}/items/{{item_id}}/execute"),
    },
}
SAFE = {"GET", "HEAD", "OPTIONS"}


def _routes():
    return {
        (method, route.path): route
        for route in app.routes if isinstance(route, APIRoute) for method in route.methods
    }


ROUTES = _routes()
WRITES = {key: route for key, route in ROUTES.items() if key[0] not in SAFE}


def _key(*scopes: str):
    user = SimpleNamespace(id=uuid.uuid4(), role=UserRole.QA_ENGINEER.value, is_active=True)
    grant = deps.ApiKeyGrant(key_id=uuid.uuid4(), scopes=tuple(scopes), expires_at=None)
    return deps._bind_api_key_grant(user, grant)


def _request(key):
    return SimpleNamespace(method=key[0], scope={"endpoint": ROUTES[key].endpoint}, path_params={})


def _refusals(key, user) -> list[str]:
    """What the signed-in-user dependency and the project guards say to this key on this route."""
    said = []
    request = _request(key)
    if not (deps._route_takes_scoped_key_writes(request) or deps._narrower_scope_allows_this_write(request, user)):
        try:
            deps._refuse_scoped_key_without_write_scope(user, request)
        except HTTPException as refused:
            said.append(refused.detail)
    try:
        deps._refuse_scoped_key_write(request, user)
    except HTTPException as refused:
        said.append(refused.detail)
    return said


def test_the_marked_routes_are_these():
    marked = {scope: set() for scope in deps.NARROW_WRITE_SCOPES}
    for key, route in ROUTES.items():
        scope = getattr(route.endpoint, deps._NARROW_SCOPE_ATTR, None)
        if scope is not None:
            marked[scope].add(key)
    assert marked == MARKED


@pytest.mark.parametrize("scope", sorted(MARKED))
def test_no_marked_route_deletes_decides_or_needs_a_lead(scope):
    below_lead = (UserRole.TESTER, UserRole.QA_ENGINEER)
    for key in MARKED[scope]:
        assert key[0] in ("POST", "PATCH"), key
        assert not any(word in key[1] for word in ("transition", "review-action", "bulk", "close", "reopen")), key
        assert deps._route_role_floor(SimpleNamespace(scope={"route": ROUTES[key]})) in below_lead, key


@pytest.mark.parametrize("scope", sorted(MARKED))
def test_the_scope_is_enough_on_its_routes_and_on_no_other_write(scope):
    allowed = {key for key in WRITES if not _refusals(key, _key(scope))}
    assert allowed == MARKED[scope]


@pytest.mark.parametrize("scopes", [("project:write",), ("project:admin",), ()])
def test_a_wider_key_keeps_what_it_could_do(scopes):
    for keys in MARKED.values():
        for key in keys:
            assert _refusals(key, _key(*scopes)) == []


@pytest.mark.parametrize("scopes", [("project:read",), ("stream:write",), ("ai",)])
def test_a_key_with_another_scope_is_told_which_ones_would_do(scopes):
    for scope, keys in MARKED.items():
        for key in keys:
            said = _refusals(key, _key(*scopes))
            assert len(said) == 2 and len(set(said)) == 1
            assert f"'{scope}', 'project:write' or 'project:admin'" in said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", sorted(MARKED))
async def test_the_scope_neither_reads_nor_administers_nor_uploads_automated_results(scope):
    read = SimpleNamespace(method="GET", path_params={}, scope={})
    with pytest.raises(HTTPException) as refused:
        await deps.get_current_active_user(read, _key(scope))
    assert refused.value.detail == deps.PROJECT_READ_SCOPE_DETAIL
    with pytest.raises(HTTPException) as refused:
        deps._refuse_scoped_key_without_project_admin(_key(scope))
    assert refused.value.detail == deps.PROJECT_ADMIN_SCOPE_DETAIL
    with pytest.raises(HTTPException) as refused:
        deps.ensure_ingest_scope(_key(scope))
    assert refused.value.detail == deps.INGEST_SCOPE_REQUIRED_DETAIL


def test_a_lead_guard_is_not_opened_by_the_mark():
    """``admin=True`` (a guard at QA lead and above) reads ``project:admin`` alone, on a marked route too."""
    for scope, keys in MARKED.items():
        for key in keys:
            with pytest.raises(HTTPException) as refused:
                deps._refuse_scoped_key_write(_request(key), _key(scope), admin=True)
            assert refused.value.detail == deps.PROJECT_ADMIN_SCOPE_DETAIL


def test_an_agents_key_is_not_offered_the_narrow_scopes():
    from app.services.agent_principal_service import AGENT_KEY_SCOPES

    assert not set(AGENT_KEY_SCOPES) & set(deps.NARROW_WRITE_SCOPES)


def test_an_unknown_scope_is_a_programming_error():
    with pytest.raises(ValueError):
        deps.takes_narrow_scope("project:write")
