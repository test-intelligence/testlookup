"""``/api/v1/dev/seed``: the routes that load, wipe and regenerate data, and everyone they refuse."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.models.postgres import UserRole
from app.routers import seed
from tests.routers.router_app import auth, database, make_project, make_user, running_app

SEED = "/api/v1/dev/seed"
WRITES = [("POST", SEED, ()), ("POST", f"{SEED}/reset", ("--reset",)), ("DELETE", SEED, ("--wipe-only",))]


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def script(monkeypatch):
    """Stands in for the subprocess: every start is recorded, ``result`` is what it exits with."""
    class _Script:
        runs: list = []
        result = (0, b"seeded 3 projects", b"")

    started = _Script()
    started.runs = []

    async def _start(*argv, **_kwargs):
        started.runs.append(argv)
        code, out, err = started.result

        class _Process:
            returncode = code

            async def communicate(self):
                return out, err

        return _Process()

    monkeypatch.setattr(seed.asyncio, "create_subprocess_exec", _start)
    return started


@pytest.mark.parametrize("method,path,flags", WRITES)
async def test_an_admin_runs_the_seed_script_with_that_routes_flag(client, sessions, script, method, path, flags):
    admin = await make_user(sessions, UserRole.ADMIN)
    response = await client.request(method, path, headers=auth(admin))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok" and response.json()["output"] == "seeded 3 projects"
    [(_python, target, *given)] = script.runs
    assert target.replace("\\", "/").endswith("backend/scripts/seed_dev_data.py") and tuple(given) == flags


@pytest.mark.parametrize("method,path,flags", WRITES)
@pytest.mark.parametrize("role", [r for r in UserRole if r is not UserRole.ADMIN], ids=lambda r: r.value)
async def test_every_other_role_is_refused_before_anything_runs(client, sessions, script, method, path, flags, role):
    user = await make_user(sessions, role)
    response = await client.request(method, path, headers=auth(user))
    assert response.status_code in ((401, 403) if role is UserRole.AGENT else (403,)), response.text
    assert script.runs == []


@pytest.mark.parametrize("method,path,flags", WRITES)
async def test_nobody_signed_in_is_refused(client, script, method, path, flags):
    assert (await client.request(method, path)).status_code == 401
    assert script.runs == []


@pytest.mark.parametrize("env", ["production", "staging", "test"])
@pytest.mark.parametrize("method,path,flags", WRITES)
async def test_outside_development_even_an_admin_gets_404(
    client, sessions, script, monkeypatch, method, path, flags, env,
):
    admin = await make_user(sessions, UserRole.ADMIN)
    monkeypatch.setattr(settings, "APP_ENV", env)
    assert (await client.request(method, path, headers=auth(admin))).status_code == 404
    assert (await client.get(f"{SEED}/status", headers=auth(admin))).status_code == 404
    assert script.runs == []


@pytest.mark.parametrize("method,path,flags", WRITES)
async def test_a_failed_script_is_an_error_with_a_bounded_message(client, sessions, script, method, path, flags):
    admin = await make_user(sessions, UserRole.ADMIN)
    script.result = (2, b"", b"E" * 5000)
    response = await client.request(method, path, headers=auth(admin))
    assert response.status_code == 500
    assert "E" * 500 in response.json()["detail"] and "E" * 501 not in response.json()["detail"]


async def test_status_follows_the_seed_marker(client, sessions):
    user = await make_user(sessions, UserRole.VIEWER)
    await make_project(sessions, description="an ordinary project")
    assert (await client.get(f"{SEED}/status", headers=auth(user))).json() == {"seeded": False}
    await make_project(sessions, description=f"demo [{seed.SEED_MARKER}]")
    assert (await client.get(f"{SEED}/status", headers=auth(user))).json() == {"seeded": True}
