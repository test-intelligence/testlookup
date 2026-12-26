"""``/api/v1/releases/{release_id}``: an id that is not a UUID names nothing, so it is a 404 like an unknown one.

An administrator's read passed the release guard before the id was looked at, so ``GET /releases/abc`` reached
``uuid.UUID("abc")`` in the service and answered 500. A project member got 400 "Invalid release_id".

The phase and run ids of the same routes have no guard that parses them for every caller, so a malformed one
was a 500 as well.
"""
from __future__ import annotations

import re
import uuid

import pytest

from app.main import app
from app.models.postgres import (
    Release,
    ReleaseOutcome,
    ReleasePhase,
    ReleaseTestRunLink,
    RetentionHold,
    TestRun,
    UserRole,
)
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

RELEASES = "/api/v1/releases"
NOT_FOUND = (404, {"detail": "Release not found"})


def _release_routes() -> list[tuple[str, str]]:
    """Every (method, path) that names a release in its path, compliance packs included."""
    return sorted(
        (method, route.path)
        for route in app.routes
        if getattr(route, "path", "").startswith(f"{RELEASES}/{{release_id}}")
        for method in route.methods - {"HEAD", "OPTIONS"}
    )


def _url(path: str, release_id: str) -> str:
    """The path for ``release_id``; any other id in it (a phase, a run) is well formed."""
    return re.sub(r"\{\w+\}", lambda _m: str(uuid.uuid4()), path.replace("{release_id}", release_id))


@pytest.fixture
async def sessions():
    async with database(Release, ReleasePhase, ReleaseOutcome, ReleaseTestRunLink, TestRun, RetentionHold) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


@pytest.fixture
async def lead(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


@pytest.mark.parametrize("release_id", ["abc", "policies", "123", "0b9e0e0e-0000-4000-8000-00000000000g"])
@pytest.mark.parametrize("method, body", [("GET", None), ("PUT", {"name": "2.0"}), ("DELETE", None)])
async def test_a_malformed_id_reads_as_an_unknown_one(client, admin, method, body, release_id):
    unknown = await client.request(method, f"{RELEASES}/{uuid.uuid4()}", json=body, headers=auth(admin))
    malformed = await client.request(method, f"{RELEASES}/{release_id}", json=body, headers=auth(admin))

    assert (unknown.status_code, unknown.json()) == NOT_FOUND
    assert (malformed.status_code, malformed.json()) == NOT_FOUND


@pytest.mark.parametrize("method, body", [("GET", None), ("PUT", {"name": "2.0"})])
async def test_a_project_member_gets_the_same_answer(client, lead, method, body):
    response = await client.request(method, f"{RELEASES}/abc", json=body, headers=auth(lead))

    assert (response.status_code, response.json()) == NOT_FOUND


async def test_every_route_under_a_release_refuses_a_malformed_id(client, admin):
    routes = _release_routes()
    assert len(routes) >= 20, routes  # the walk still sees the routes it is about

    answers = {}
    for method, path in routes:
        response = await client.request(method, _url(path, "abc"), headers=auth(admin))
        answers[f"{method} {path}"] = (response.status_code, response.json())

    assert {route: answer for route, answer in answers.items() if answer != NOT_FOUND} == {}


async def test_the_role_check_still_comes_first(client, sessions):
    viewer = await make_user(sessions, UserRole.VIEWER)

    signed_out = await client.get(f"{RELEASES}/abc")
    refused = await client.delete(f"{RELEASES}/abc", headers=auth(viewer))

    assert (signed_out.status_code, refused.status_code) == (401, 403)


@pytest.fixture
async def release(sessions):
    project = await make_project(sessions)
    return await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="1.0", status="planning"))


@pytest.mark.parametrize(
    "method, path, body, detail",
    [
        ("PUT", "phases/{id}", {"name": "Regression"}, "Phase not found"),
        ("DELETE", "phases/{id}", None, "Phase not found"),
        ("POST", "phases/{id}/gate/evaluate", None, "Phase not found"),
        ("DELETE", "test-runs/{id}", None, "Link not found"),
    ],
)
async def test_a_malformed_phase_or_run_id_reads_as_an_unknown_one(client, admin, release, method, path, body, detail):
    for other_id in (str(uuid.uuid4()), "abc"):
        response = await client.request(
            method, f"{RELEASES}/{release.id}/{path.format(id=other_id)}", json=body, headers=auth(admin)
        )
        assert (response.status_code, response.json()) == (404, {"detail": detail}), other_id


async def test_linking_a_run_by_a_malformed_id_reads_as_an_unknown_one(client, admin, release, sessions):
    run = await save(sessions, TestRun(id=uuid.uuid4(), project_id=release.project_id, build_number="7"))
    url = f"{RELEASES}/{release.id}/test-runs"

    for other_id in (str(uuid.uuid4()), "abc"):
        no_run = await client.post(url, json={"test_run_id": other_id}, headers=auth(admin))
        no_phase = await client.post(
            url, json={"test_run_id": str(run.id), "phase_id": other_id}, headers=auth(admin)
        )
        assert (no_run.status_code, no_run.json()) == (404, {"detail": "Test run not found"}), other_id
        assert (no_phase.status_code, no_phase.json()) == (404, {"detail": "Phase not found"}), other_id
