"""Issue 983: a shared refusal says what happened and what to do, never only its status.

The web app, the CLI and the MCP server each show the API's ``detail`` as the
reason for a failure. Three kinds of ``detail`` gave them nothing to show:

* a bare status phrase: ``HTTPException(403)`` answered "Forbidden", an
  address that does not exist "Not Found", an unexpected error the plain text
  "Internal Server Error", and the role check "Insufficient permissions";
* a stored value in place of a name: "Requires at least QA_LEAD role";
* a sentence with no next step: "Could not validate credentials".

These tests fail if a shared handler or a shared dependency answers that way
again. They also hold what must not change: the status code, the headers, a
``detail`` that is an object, and that a 404 raised to hide a record reads
exactly as an address that does not exist.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core import analytics_errors, deps, permissions, refusal_wording as wording
from app.middleware.telemetry import TelemetryMiddleware
from app.models.postgres import UserRole

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

#: The modules every route's refusals pass through or are written in, then the routes most requests
#: go to: sign-in, API keys, sending results, runs and projects.
SHARED_MODULES = (
    "app/main.py",
    "app/core/analytics_errors.py",
    "app/core/demo_mode.py",
    "app/core/deps.py",
    "app/core/permissions.py",
    "app/core/refusal_wording.py",
    "app/core/session_tokens.py",
    "app/middleware/request_hardening.py",
    "app/routers/api_keys.py",
    "app/routers/auth.py",
    "app/routers/ingest.py",
    "app/routers/mfa.py",
    "app/routers/projects.py",
    "app/routers/runs.py",
    "app/routers/saved_views.py",
    "app/routers/stream.py",
    "app/routers/suites.py",
)

BARE_STATUSES = (400, 401, 403, 404, 405, 409, 413, 415, 422, 429, 503)
BARE_TEXTS = (
    (403, "Forbidden"),
    (403, "forbidden."),
    (403, "Access denied"),
    (403, "Insufficient permissions"),
    (403, "Permission denied"),
    (404, "Not found"),
    (404, "Not Found"),
    (401, "Unauthorized"),
    (401, "Not authenticated"),
    (400, "Invalid request"),
    (400, "Bad Request"),
    (422, "Unprocessable Entity"),
    (502, "Bad Gateway"),
)


def _app() -> FastAPI:
    """A small app with the three handlers registered as ``app.main`` registers them."""
    app = FastAPI()
    app.add_middleware(TelemetryMiddleware)
    app.add_exception_handler(StarletteHTTPException, analytics_errors.http_exception_handler)
    app.add_exception_handler(RequestValidationError, analytics_errors.validation_exception_handler)
    app.add_exception_handler(Exception, analytics_errors.unhandled_exception_handler)

    @app.get("/bare/{status_code}")
    async def bare(status_code: int):
        raise HTTPException(status_code)

    @app.get("/said/{status_code}")
    async def said(status_code: int, text: str):
        raise HTTPException(status_code, text)

    @app.get("/hidden")
    async def hidden():
        deps.settings  # the gate reads it; the call below is the product's own dev-only refusal
        raise HTTPException(status_code=404, detail="Not found")

    @app.get("/object")
    async def object_detail():
        raise HTTPException(403, {"code": "demo_read_only", "message": "Forbidden"})

    @app.get("/headers")
    async def headers():
        raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})

    @app.get("/wait")
    async def wait():
        raise HTTPException(429, "Too Many Requests", headers={"Retry-After": "30"})

    @app.get("/crash")
    async def crash():
        raise RuntimeError("fake-internal-error at /srv/app/secret.py")

    @app.get("/api/v1/scim/v2/Users")
    async def scim_users():
        raise HTTPException(403, "Forbidden")

    @app.get("/api/v1/scim/v2/Groups")
    async def scim_crash():
        raise RuntimeError("fake-internal-error")

    @app.get("/chart")
    @analytics_errors.analytics_error_contract
    async def chart():
        raise HTTPException(403)

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app(), raise_server_exceptions=False)


def _reads_as_a_sentence(text: object) -> bool:
    return isinstance(text, str) and len(text.split()) >= 5 and text.rstrip().endswith(".")


# ── The shared handlers ──────────────────────────────────────────────────────


def test_the_application_registers_these_handlers():
    """The app under test here is wired as the product is: the same three functions."""
    from app.main import app

    assert app.exception_handlers[StarletteHTTPException] is analytics_errors.http_exception_handler
    assert app.exception_handlers[RequestValidationError] is analytics_errors.validation_exception_handler
    assert app.exception_handlers[Exception] is analytics_errors.unhandled_exception_handler


@pytest.mark.parametrize("status_code", BARE_STATUSES)
def test_a_refusal_raised_with_only_its_status_is_answered_with_a_sentence(client, status_code):
    response = client.get(f"/bare/{status_code}")

    assert response.status_code == status_code
    detail = response.json()["detail"]
    assert not wording.is_bare_phrase(detail), detail
    assert _reads_as_a_sentence(detail), detail
    assert detail == wording.plain_status_sentence(status_code)


@pytest.mark.parametrize(("status_code", "text"), BARE_TEXTS)
def test_a_bare_status_phrase_typed_in_a_route_is_replaced(client, status_code, text):
    response = client.get(f"/said/{status_code}", params={"text": text})

    assert response.status_code == status_code
    detail = response.json()["detail"]
    assert detail != text and not wording.is_bare_phrase(detail), detail
    assert _reads_as_a_sentence(detail), detail


@pytest.mark.parametrize("text", [
    "You do not have access to this release",
    "Release not found",
    wording.API_KEY_EXPIRED_DETAIL,
    "Forbidden for a project-bound key: this route spans every project.",
])
def test_a_refusal_that_gives_its_reason_is_left_as_it_was_raised(client, text):
    response = client.get("/said/403", params={"text": text})

    assert response.json() == {"detail": text}


def test_an_object_detail_and_the_headers_are_left_as_they_were(client):
    assert client.get("/object").json() == {"detail": {"code": "demo_read_only", "message": "Forbidden"}}

    signed_out = client.get("/headers")
    assert signed_out.status_code == 401
    assert signed_out.headers["WWW-Authenticate"] == "Bearer"
    assert signed_out.json()["detail"] == wording.PLAIN_BY_STATUS[401]

    limited = client.get("/wait")
    assert (limited.status_code, limited.headers["Retry-After"]) == (429, "30")
    assert limited.json()["detail"] == wording.PLAIN_BY_STATUS[429]


def test_an_address_that_does_not_exist_and_a_wrong_method_get_a_sentence(client):
    missing = client.get("/no/such/address")
    assert missing.status_code == 404
    assert missing.json() == {"detail": wording.PLAIN_BY_STATUS[404]}

    wrong_method = client.post("/hidden")
    assert wrong_method.status_code == 405
    assert wrong_method.json() == {"detail": wording.PLAIN_BY_STATUS[405]}


def test_a_404_that_hides_a_record_reads_exactly_as_an_address_that_does_not_exist(client):
    """Security: the wording must not tell a caller that something is there."""
    hidden = client.get("/hidden")
    missing = client.get("/no/such/address")

    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()
    assert hidden.headers["content-type"] == missing.headers["content-type"]


def test_an_unexpected_error_is_answered_with_a_sentence_and_the_request_id(client):
    response = client.get("/crash", headers={"X-Request-ID": "review-request-42"})

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "review-request-42"
    assert response.json() == {"detail": wording.SERVER_ERROR_DETAIL, "request_id": "review-request-42"}
    assert not wording.is_bare_phrase(response.json()["detail"])
    assert _reads_as_a_sentence(response.json()["detail"])
    assert "fake-internal-error" not in response.text and "secret.py" not in response.text


def test_a_chart_route_gets_the_sentence_in_its_own_shape(client):
    response = client.get("/chart")

    assert response.status_code == 403
    assert response.json()["message"] == wording.PLAIN_BY_STATUS[403]
    assert response.json()["code"]  # the machine-readable part is still there


def test_scim_keeps_its_protocol_answers(client):
    refused = client.get("/api/v1/scim/v2/Users")
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Forbidden"
    assert refused.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]

    crashed = client.get("/api/v1/scim/v2/Groups")
    assert (crashed.status_code, crashed.text) == (500, "Internal Server Error")


def test_the_replacement_is_a_copy_and_only_for_a_bare_refusal():
    bare = HTTPException(403)
    assert wording.with_plain_detail(bare) is not bare
    assert bare.detail == "Forbidden", "the raised exception itself is not changed"

    reasoned = HTTPException(403, "You do not have access to this project")
    assert wording.with_plain_detail(reasoned) is reasoned
    redirect = HTTPException(303, "See Other", headers={"Location": "/"})
    assert wording.with_plain_detail(redirect) is redirect


def test_every_status_has_a_sentence_of_its_own_wording():
    for status_code in range(400, 600):
        sentence = wording.plain_status_sentence(status_code)
        assert _reads_as_a_sentence(sentence), (status_code, sentence)
        assert not wording.is_bare_phrase(sentence)


# ── The sentences written in the shared modules ──────────────────────────────


def _status_of(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.Attribute):
        found = re.match(r"HTTP_(\d{3})_", node.attr)
        return int(found.group(1)) if found else None
    return None


def _literal_text(node: ast.AST | None) -> str | None:
    """The fixed text of a string or f-string; a formatted value reads as ``{…}``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "{" + ast.unparse(part.value) + "}"
            for part in node.values
        )
    return None


def raised_details(source: str) -> list[tuple[int, int | None, str]]:
    """``(line, status, text)`` for every literal ``detail`` an ``HTTPException`` is given in ``source``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not ast.unparse(node.func).endswith("HTTPException"):
            continue
        status_code = _status_of(node.args[0]) if node.args else None
        detail = node.args[1] if len(node.args) > 1 else None
        for keyword in node.keywords:
            if keyword.arg == "status_code":
                status_code = _status_of(keyword.value)
            elif keyword.arg == "detail":
                detail = keyword.value
        text = _literal_text(detail)
        if text is not None:
            found.append((node.lineno, status_code, text))
    return found


_ROLE_VALUE = re.compile(r"\b(?:" + "|".join(role.value for role in UserRole) + r")\b")
_ROLE_FORMATTED = re.compile(r"\{[^}]*\.value\}\s+role")


def problems_in(source: str) -> list[str]:
    """What is wrong with the literal refusals of one module, one line each."""
    problems = []
    for line, status_code, text in raised_details(source):
        if wording.is_bare_phrase(text) and status_code != 404:
            # A 404 may be raised bare: the handler gives every one the same sentence, which is what
            # keeps a hidden record and a missing address alike.
            problems.append(f"line {line}: {status_code} answers only {text!r}")
        if _ROLE_VALUE.search(text) or _ROLE_FORMATTED.search(text):
            problems.append(f"line {line}: {text!r} prints a role as it is stored")
    return problems


def test_the_scan_finds_what_it_is_for():
    """The scan below is not trusted until it has caught each kind of sentence once."""
    assert problems_in('raise HTTPException(status_code=403, detail="Insufficient permissions")') == [
        "line 1: 403 answers only 'Insufficient permissions'"
    ]
    assert problems_in('raise HTTPException(status.HTTP_403_FORBIDDEN, "Forbidden")') == [
        "line 1: 403 answers only 'Forbidden'"
    ]
    assert problems_in('raise HTTPException(403, detail=f"Requires at least {min_role.value} role")') == [
        "line 1: 'Requires at least {min_role.value} role' prints a role as it is stored"
    ]
    assert problems_in('raise HTTPException(403, detail="Only QA_LEAD may do this")') == [
        "line 1: 'Only QA_LEAD may do this' prints a role as it is stored"
    ]
    assert problems_in('raise HTTPException(status_code=404, detail="Not found")') == []
    assert problems_in('raise HTTPException(403, detail="You do not have access to this project")') == []


@pytest.mark.parametrize("module", SHARED_MODULES)
def test_no_shared_module_writes_a_bare_phrase_or_a_stored_role(module):
    source = (BACKEND / module).read_text(encoding="utf-8")

    assert problems_in(source) == [], module


# ── The role and permission sentences ────────────────────────────────────────


def test_every_role_has_the_name_the_web_app_shows():
    assert set(wording.ROLE_LABELS) == set(UserRole)

    roles_ts = (REPO / "frontend/src/content/roles.ts").read_text(encoding="utf-8")
    shown = dict(re.findall(r"^\s{2}([A-Z_]+): \{\s*label: '([^']+)'", roles_ts, flags=re.MULTILINE))
    assert shown, "ROLE_INFO was not found in frontend/src/content/roles.ts"
    assert {role.value: label for role, label in wording.ROLE_LABELS.items()} == shown


@pytest.mark.parametrize("floor", [UserRole.TESTER, UserRole.QA_ENGINEER, UserRole.QA_LEAD, UserRole.ADMIN])
async def test_the_role_check_names_the_role_and_who_can_change_it(floor):
    viewer = SimpleNamespace(role=UserRole.VIEWER.value, is_active=True)

    with pytest.raises(HTTPException) as refused:
        await deps.require_role(floor)(current_user=viewer)

    detail = refused.value.detail
    assert refused.value.status_code == 403
    assert detail == wording.role_needed_detail(floor)
    assert wording.ROLE_LABELS[floor] in detail and floor.value not in detail.replace("Admin", "")
    assert "administrator" in detail, "the next step is named"
    assert wording.is_role_refusal(detail)
    assert ("or higher" in detail) is (floor != UserRole.ADMIN)


async def test_a_role_the_server_does_not_know_is_refused_with_a_sentence():
    stranger = SimpleNamespace(role="NOT_A_ROLE", is_active=True)

    with pytest.raises(HTTPException) as refused:
        await deps.require_role(UserRole.TESTER)(current_user=stranger)

    assert (refused.value.status_code, refused.value.detail) == (403, wording.ROLE_NOT_RECOGNISED_DETAIL)
    assert not wording.is_bare_phrase(refused.value.detail)
    assert _reads_as_a_sentence(refused.value.detail)


def test_the_role_sentences_for_a_project_and_for_an_action():
    assert wording.role_needed_detail(UserRole.QA_LEAD) == (
        "This needs the QA Lead role or higher. Ask an administrator to change your role."
    )
    assert wording.role_needed_detail(UserRole.QA_LEAD, in_project=True) == (
        "This needs the QA Lead role or higher in this project. Your role in this project is lower; "
        "ask a project QA lead or an administrator to raise it."
    )
    assert deps.INGEST_PROJECT_ROLE_DETAIL == (
        "This needs the QA Engineer role or higher in this project to submit test results. Your role in "
        "this project is lower; ask a project QA lead or an administrator to raise it."
    )
    assert not wording.is_role_refusal("You do not have access to this project")
    assert not wording.is_role_refusal(None)


@pytest.mark.parametrize("permission", list(permissions.Permission))
def test_a_permission_refusal_names_roles_as_people_read_them(permission):
    for in_project in (False, True):
        detail = permissions.permission_refusal_detail(permission, in_project=in_project)

        assert f"'{permission.value}'" in detail, "the permission keeps its stored name"
        assert not _ROLE_VALUE.search(detail), detail
        holders = [role for role in permissions.roles_holding(permission) if role != UserRole.AGENT]
        assert all(wording.ROLE_LABELS[role] in detail for role in holders), detail
        assert ("in this project" in detail) is in_project
        assert _reads_as_a_sentence(detail)


def test_the_sign_in_and_account_sentences_say_what_to_do():
    for sentence in (
        wording.SESSION_NOT_ACCEPTED_DETAIL,
        wording.ACCOUNT_DEACTIVATED_DETAIL,
        wording.API_KEY_OWNER_DEACTIVATED_DETAIL,
        wording.ROLE_NOT_RECOGNISED_DETAIL,
        wording.SERVER_ERROR_DETAIL,
    ):
        assert _reads_as_a_sentence(sentence) and not wording.is_bare_phrase(sentence)
    assert "Sign in again" in wording.SESSION_NOT_ACCEPTED_DETAIL
    # One sentence for an expired, a malformed and a revoked token: it must not say which.
    for word in ("expired", "revoked", "malformed", "forged"):
        assert word not in wording.SESSION_NOT_ACCEPTED_DETAIL
