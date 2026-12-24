"""The API keys the release harness mints pass the product's own scope rule.

#774 made a scoped API key need ``project:read`` or ``project:admin`` for an
ordinary GET or HEAD. The release harness (``e2e-runner/``) still minted three
keys without it for clients that read, and no pull-request check noticed: a
hosted release run did, as NO_GO. ``e2e-runner/test_key_scopes.py`` (#780)
checks the harness keys against a stand-in that holds its own copy of the rule,
so it would not have failed on #774 either.

Here the scope lists come from the harness sources and the rule comes from the
product. Each request a harness client makes is matched on the application's
own router, and every dependency of the matched route that receives the caller
is called, in the route's order. The key is an ``api_keys`` row holding exactly
the harness's scopes, bound to one project, and the real
``get_current_user_or_api_key`` / ``get_api_key_context`` turn it into the
caller. The database is the only stand-in: it holds the key, its owner, and one
run, one release and one upload receipt of the key's project.

What this does not run: FastAPI's own dependency resolution, and the handlers.
Two routes keep their scope rule in the handler. The upload receipt poll's
handler is called. An upload's is not (it stores the report and queues the
work): the gate it calls first is. The requests listed per key are the ones
#780 recorded, and ``e2e-runner/test_key_scopes.py`` pins that each constant
read below is what the harness sends.
"""
from __future__ import annotations

import ast
import inspect
import secrets
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.routing import Match

from app.core import deps
from app.core.security import hash_token
from app.db.postgres import get_db
from app.main import app
from app.models.postgres import ApiKey, UploadDispatchReceipt, User, UserRole

HARNESS = Path(__file__).resolve().parents[3] / "e2e-runner"


# ── the scopes the harness asks for, read from its sources ───────────────────


def _parsed(relative):
    source = HARNESS / relative
    if not source.is_file():
        # Never a skip: without the harness sources nothing below checks anything.
        pytest.fail(
            f"e2e-runner/{relative} is not in this checkout. This test compares the release "
            "harness's API keys with the product's scope rule and needs the whole repository.",
            pytrace=False,
        )
    return ast.parse(source.read_text(encoding="utf-8"))


def _module_list(relative, name):
    """A list assigned once at module level in a harness file, read without importing it."""
    values = [
        node.value for node in _parsed(relative).body
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] == [name]
    ]
    assert len(values) == 1, f"e2e-runner/{relative} no longer assigns {name} once at module level"
    return list(ast.literal_eval(values[0]))


def _factory_shadow_scopes():
    """The factory shadow mints one key per scope of a loop: the publisher's first, then the reader's."""
    loops = [
        node for node in ast.walk(_parsed("live/test_factory_shadow.py"))
        if isinstance(node, ast.For) and getattr(node.target, "id", None) == "scope"
    ]
    assert len(loops) == 1, "live/test_factory_shadow.py no longer mints its keys in one loop over `scope`"
    sent = [
        ast.unparse(value)
        for node in ast.walk(loops[0]) if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant) and key.value == "scopes"
    ]
    assert sent == ["[scope]"], f"each factory shadow key was minted with one scope of the loop, now with {sent}"
    publisher, reader = ast.literal_eval(loops[0].iter)
    return [publisher], [reader]


#: key -> (how to read its scopes, the instance role of the user it is minted for).
#: ``live/conftest.py`` creates each journey's project as a QA_LEAD and the keys are
#: minted for that user; ``monitored_signal_seed.py`` mints for a QA_ENGINEER member, and so does
#: the caller journey. That journey sends the same list for an AI agent's key as well. An agent is
#: not a person with a role: ``tests/integration/test_pilot_route_authorization_record_postgres.py``
#: asks the routes as agents.
HARNESS_KEYS = {
    "callers": (lambda: _module_list("live/test_who_may_call_pilot_routes.py", "SCOPES"), UserRole.QA_ENGINEER),
    "upload": (lambda: _module_list("live/test_cli_uploads.py", "UPLOAD_KEY_SCOPES"), UserRole.QA_LEAD),
    "release": (lambda: _module_list("live/test_cli_uploads.py", "RELEASE_KEY_SCOPES"), UserRole.QA_LEAD),
    "verdict": (lambda: _module_list("live/test_release_decisions.py", "VERDICT_KEY_SCOPES"), UserRole.QA_LEAD),
    "monitored": (lambda: _module_list("monitored_signal_seed.py", "SCOPES"), UserRole.QA_ENGINEER),
    "shadow publisher": (lambda: _factory_shadow_scopes()[0], UserRole.QA_LEAD),
    "shadow reader": (lambda: _factory_shadow_scopes()[1], UserRole.QA_LEAD),
    # TL-CLI-007 mints two keys from this list: the one it revokes and the one that replays.
    "paused upload": (lambda: _module_list("live/test_upload_paused_other_readers.py", "SCOPES"), UserRole.QA_LEAD),
    "stored records": (
        lambda: _module_list("live/test_unchanged_records_after_pause.py", "PIPELINE_KEY_SCOPES"), UserRole.QA_LEAD,
    ),
}

#: key -> the ordinary reads its client makes, as the routes they reach (the table in #780).
READS = {
    # `testlookup tests list` and the journey's own request (TL-ROLE-003). Its read of triage
    # evidence needs a stored test and is asked in the record test named above.
    "callers": ["/api/v1/runs/{run_id}/tests"],
    # `testlookup release evidence` and `testlookup release gate` (TL-GATE-004)
    "release": [
        "/api/v1/releases", "/api/v1/releases/{release_id}/gate/evidence", "/api/v1/releases/{release_id}/gate",
    ],
    # `testlookup ci-verdict --run` (TL-SPINE-001)
    "verdict": [
        "/api/v1/runs/{run_id}", "/api/v1/runs/{run_id}/tests", "/api/v1/projects/{project_id}/quarantine/manifest",
    ],
    # scripts/monitoring/release_signal_gate.py
    "monitored": ["/api/v1/projects/{project_id}", "/api/v1/runs/{run_id}", "/api/v1/runs/{run_id}/downstream-status"],
    # scripts/release/factory_shadow.py, read_persisted
    "shadow reader": ["/api/v1/runs/{run_id}", "/api/v1/runs/{run_id}/tests"],
    # The release journeys' upload helper, given this key's client (TL-TCM-010)
    "stored records": ["/api/v1/runs/{run_id}", "/api/v1/runs/{run_id}/tests"],
}
#: The keys whose client uploads a report file and then polls the upload's receipt.
POLLS_ITS_RECEIPT = ["paused upload", "release", "shadow publisher", "stored records", "upload"]
RECEIPT = "/api/v1/ingest/uploads/{task_id}"
#: The keys whose client uploads at all, and the route it posts to.
UPLOADS = {
    "callers": "/api/v1/ingest/file",
    "monitored": "/api/v1/ingest",
    "paused upload": "/api/v1/ingest/file",
    "release": "/api/v1/ingest/file",
    "shadow publisher": "/api/v1/ingest/file",
    "stored records": "/api/v1/ingest/file",
    "upload": "/api/v1/ingest/file",
}
DECISION = "/api/v1/releases/{release_id}/gate/evaluate"


# ── the key's project, as the database would hold it ─────────────────────────

PROJECT, RUN, RELEASE, TASK = (uuid.uuid4() for _ in range(4))
IDS = {"project_id": PROJECT, "run_id": RUN, "release_id": RELEASE, "task_id": TASK}


class _Found:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return None if self.value is None else (self.value,)


class _Database:
    """Answers the lookups the product makes about the key and the key's project, and no others."""

    def __init__(self, key, owner):
        now = datetime.now(timezone.utc)
        receipt = UploadDispatchReceipt(
            task_id=TASK, run_id=RUN, project_id=PROJECT, kind="file", state="succeeded",
            status_payload={}, created_at=now, updated_at=now, completed_at=now,
        )
        # What was selected -> (the values the statement must name, the answer).
        self.rows = {
            "ApiKey.ApiKey": ({key.key_hash}, key),
            "User.User": ({owner.id}, owner),
            "TestRun.project_id": ({RUN}, PROJECT),
            "Release.project_id": ({RELEASE}, PROJECT),
            "ProjectMember.id": ({owner.id, PROJECT}, uuid.uuid4()),
            "ProjectMember.project_id": ({owner.id, PROJECT}, PROJECT),
            "ProjectMember.role": ({owner.id, PROJECT}, owner.role),
            "UploadDispatchReceipt.UploadDispatchReceipt": ({TASK}, receipt),
        }

    async def execute(self, statement):
        asked = ", ".join(
            f"{getattr(column['entity'], '__name__', '?')}.{column['name']}"
            for column in getattr(statement, "column_descriptions", ())
        )
        if asked not in self.rows:
            raise AssertionError(f"The product asked the database for {asked!r}, which this test does not hold: {statement}")
        named, answer = self.rows[asked]
        return _Found(answer if named <= set(statement.compile().params.values()) else None)


def _minted(scopes, owner_role=UserRole.QA_LEAD):
    """A project-bound key holding exactly ``scopes``: its rows, and the header value its client sends."""
    raw_key = "qai_" + secrets.token_urlsafe(32)
    owner = User(
        id=uuid.uuid4(), email="harness-owner@example.com", username="harness_owner",
        role=owner_role.value, is_active=True,
    )
    key = ApiKey(
        id=uuid.uuid4(), user_id=owner.id, project_id=PROJECT, name="release harness",
        key_hash=hash_token(raw_key), key_hint=raw_key[:8], scopes=list(scopes), is_active=True,
    )
    return SimpleNamespace(raw_key=raw_key, database=_Database(key, owner), scopes=list(scopes))


def _harness_key(name):
    read_scopes, owner_role = HARNESS_KEYS[name]
    scopes = read_scopes()
    assert scopes and all(isinstance(scope, str) for scope in scopes), f"the {name} key's scopes read as {scopes!r}"
    return _minted(scopes, owner_role)


# ── the product's side: the matched route's own dependencies ─────────────────

#: The two dependencies that turn the request's credential into the caller.
_CREDENTIALS = (deps.get_current_user_or_api_key, deps.get_api_key_context)
#: What a dependency may ask for besides other dependencies and the request.
_NOT_SUPPLIED = (
    "path_params", "query_params", "header_params", "cookie_params", "body_params", "websocket_param_name",
    "response_param_name", "background_tasks_param_name", "security_scopes_param_name",
)


def _matched(method, template, raw_key):
    """The route the application's router picks for this request, and the request as that route sees it."""
    path = template.format(**IDS)
    scope = {
        "type": "http", "app": app, "method": method, "path": path, "root_path": "", "query_string": b"",
        "headers": [(b"x-api-key", raw_key.encode())], "path_params": {},
    }
    for route in app.router.routes:
        match, found = route.matches(scope)
        if match is Match.FULL:
            assert isinstance(route, APIRoute) and route.path == template, f"{method} {path} is answered by {route!r}"
            return route, Request({**scope, **found})
    pytest.fail(f"{method} {template}: the application has no such route", pytrace=False)
    raise AssertionError(f"{method} {template}: unreachable after pytest.fail")


def _receives_the_caller(dependant):
    return dependant.call in _CREDENTIALS or any(_receives_the_caller(sub) for sub in dependant.dependencies)


async def _before_the_handler(caller, method, template):
    """Call every dependency of the matched route that receives the caller.

    Returns ``(route, values, ran)``: the values the handler would be given
    for those dependencies and for the session, and each function that ran.
    Each runs once per request, as FastAPI caches them. A refusal is the
    ``HTTPException`` the product raised.
    """
    route, request = _matched(method, template, caller.raw_key)
    ran = {}

    async def value_of(dependant):
        call = dependant.call
        if call is get_db:
            return caller.database
        if call in ran:
            return ran[call]
        if call in _CREDENTIALS:
            arguments = {"db": caller.database, "bearer_token": None, "x_api_key": request.headers["X-API-Key"]}
        else:
            beyond = [kind for kind in _NOT_SUPPLIED if getattr(dependant, kind, None)]
            assert not beyond, (
                f"{call.__qualname__} on {method} {template} now reads {beyond}: "
                "this test does not supply those, so it no longer covers that route"
            )
            arguments = {sub.name: await value_of(sub) for sub in dependant.dependencies}
            for name in (dependant.request_param_name, dependant.http_connection_param_name):
                if name:
                    arguments[name] = request
        result = call(**arguments)
        ran[call] = await result if inspect.isawaitable(result) else result
        return ran[call]

    values = {}
    for dependency in route.dependant.dependencies:
        if dependency.call is get_db or _receives_the_caller(dependency):
            value = await value_of(dependency)
            if dependency.name:  # a router-level dependency has no parameter in the handler
                values[dependency.name] = value
    return route, values, ran


async def _refusal(caller, method, template):
    """``(status, detail)`` when the product refuses the request before its handler, else None."""
    try:
        _, _, ran = await _before_the_handler(caller, method, template)
    except HTTPException as refused:
        return refused.status_code, refused.detail
    # The rule under test lives here. A route that stops resolving it is no longer covered.
    assert deps.get_current_active_user in ran, f"{method} {template} no longer resolves get_current_active_user"
    return None


# ── each harness key against the rule ────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(READS))
async def test_a_harness_key_may_make_the_reads_its_client_makes(name):
    caller = _harness_key(name)

    refused = {route: await _refusal(caller, "GET", route) for route in READS[name]}

    assert {route: answer for route, answer in refused.items() if answer} == {}, (
        f"The {name} key holds {caller.scopes}. Change the harness key or the scope rule, and docs/api/README.md."
    )


@pytest.mark.parametrize("route", sorted({route for routes in READS.values() for route in routes}))
async def test_the_keys_the_harness_minted_before_780_are_refused_each_of_those_reads(route):
    """The #774 rule is in every one of these routes: a key with only write scopes cannot read."""
    refused = await _refusal(_minted(["project:write", "stream:write"]), "GET", route)

    assert refused == (403, deps.PROJECT_READ_SCOPE_DETAIL)


async def test_the_release_key_is_refused_the_release_decision():
    """TL-GATE-004 ends by showing the CLI's key cannot record a verdict: that takes ``project:admin``."""
    caller = _harness_key("release")

    assert await _refusal(caller, "POST", DECISION) == (403, deps.PROJECT_ADMIN_SCOPE_DETAIL)
    # The scope is all that is missing: the same owner, project and release with it pass.
    assert await _refusal(_minted([*caller.scopes, "project:admin"]), "POST", DECISION) is None


@pytest.mark.parametrize("name", POLLS_ITS_RECEIPT)
async def test_an_uploading_key_may_poll_its_own_upload_receipt(name):
    """The poll authenticates with ``get_api_key_context`` and applies its scope rule in the handler."""
    caller = _harness_key(name)

    route, values, _ = await _before_the_handler(caller, "GET", RECEIPT)
    receipt = await route.endpoint(task_id=str(TASK), **values)

    assert (receipt.task_id, receipt.run_id, receipt.state) == (str(TASK), str(RUN), "succeeded")


async def test_the_upload_key_reads_nothing_but_its_receipt():
    """``project:write`` alone is enough for the journeys that only upload, and for no other read."""
    caller = _harness_key("upload")

    assert not {"project:read", "project:admin"} & set(caller.scopes)
    assert await _refusal(caller, "GET", "/api/v1/runs/{run_id}") == (403, deps.PROJECT_READ_SCOPE_DETAIL)


@pytest.mark.parametrize("name", sorted(UPLOADS))
async def test_an_uploading_key_passes_the_ingest_gate(name):
    """An upload route authenticates the key itself, then its handler calls ``ensure_ingest_role``."""
    caller = _harness_key(name)

    route, values, _ = await _before_the_handler(caller, "POST", UPLOADS[name])
    user, bound_project = values["auth"]

    assert "ensure_ingest_role(current_user)" in inspect.getsource(route.endpoint)
    assert bound_project == PROJECT
    deps.ensure_ingest_role(user)


# ── the test's own footing ───────────────────────────────────────────────────


def test_every_harness_key_is_checked_for_something():
    assert set(READS) | set(POLLS_ITS_RECEIPT) | set(UPLOADS) == set(HARNESS_KEYS)


def test_a_checkout_without_the_harness_sources_fails_and_does_not_skip(monkeypatch, tmp_path):
    monkeypatch.setattr(sys.modules[__name__], "HARNESS", tmp_path / "e2e-runner")

    with pytest.raises(BaseException) as outcome:
        _harness_key("verdict")

    assert isinstance(outcome.value, pytest.fail.Exception), f"a missing harness must fail, not {outcome.type.__name__}"
    assert "is not in this checkout" in str(outcome.value)
