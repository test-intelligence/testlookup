"""What a person or their key may reach follows the role they hold NOW, in THAT project.

Real app, real PostgreSQL and Redis, and the roles are changed through the routes an
administrator uses. Each test names one way in that did not ask:

* a project key, and a live session opened earlier, went on sending live events after
  their owner's role was lowered below QA engineer, on the instance or in the project.

Uses ``tests/integration/defect_w06_world.py``. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``
migrated to head and ``REDIS_URL``.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid

import pytest

from tests.integration.defect_w06_world import defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def world():
    from app.db.mongo import close_mongo

    await close_mongo()  # a client another module's event loop left behind
    try:
        async with defect_world() as w:
            yield w
    finally:
        await close_mongo()


async def _person(w, role="QA_ENGINEER", **in_project):
    """A new account with an instance role, and a membership per ``project label=role``."""
    from app.models.postgres import ProjectMember

    async with w.sessions.begin() as db:
        user_id = await w.user(db, role=role)
        for label, project_role in in_project.items():
            db.add(ProjectMember(project_id=getattr(w, label), user_id=user_id, role=project_role))
    return user_id


async def _key(w, user_id, project_id, scopes=()):
    """An API key of ``user_id`` bound to ``project_id`` (``None``: to no project); its request header."""
    from app.models.postgres import ApiKey

    raw = f"qai_{secrets.token_urlsafe(32)}"
    async with w.sessions.begin() as db:
        db.add(ApiKey(
            id=uuid.uuid4(), user_id=user_id, project_id=project_id, name="access test", is_active=True,
            key_hash=hashlib.sha256(raw.encode()).hexdigest(), key_hint=raw[:8], scopes=list(scopes),
        ))
    return {"X-API-Key": raw}


async def _instance_role(w, user_id, role):
    answer = await w.client.patch(f"/api/v1/users/{user_id}/role", json={"role": role}, headers=w.admin)
    assert answer.status_code == 200, answer.text


async def _project_role(w, user_id, role):
    answer = await w.client.patch(
        f"/api/v1/projects/{w.P}/members/{user_id}", json={"role": role}, headers=w.admin,
    )
    assert answer.status_code == 200, answer.text


# ── live events ─────────────────────────────────────────────────────────────


_RESULT = {"event_type": "test_result", "test_name": "test_checkout", "status": "PASSED"}


async def _live_answers(w, key, opened):
    """The status of one event through each way in: the SDK's, a single event, an open session."""
    sdk = await w.client.post(
        "/api/v1/stream/ingest", headers=key, json={"run_id": f"sdk-{uuid.uuid4().hex[:10]}", "events": [_RESULT]},
    )
    single = await w.client.post(
        f"/ws/events/one-{uuid.uuid4().hex[:10]}", headers=key,
        json={"type": "test_result", "test_name": "test_checkout", "status": "PASSED"},
    )
    session = await w.client.post(
        "/api/v1/stream/events/batch", headers={"X-Session-Token": opened["session_token"]},
        json={"session_id": opened["session_id"], "run_id": opened["run_id"], "events": [_RESULT]},
    )
    return {"sdk": sdk.status_code, "single": single.status_code, "session": session.status_code}


@pytest.mark.parametrize("lower,back", [
    (_instance_role, "TESTER"), (_project_role, "VIEWER"),
], ids=["on the instance", "in the project"])
async def test_live_events_stop_when_the_owner_is_lowered_and_resume_when_raised(world, lower, back):
    w = world
    owner = await _person(w, P="QA_ENGINEER")
    key = await _key(w, owner, w.P, ["stream:write"])
    opened = await w.client.post(
        "/api/v1/stream/sessions", headers=key, json={"project_id": str(w.P), "client_name": "ci"},
    )
    assert opened.status_code == 201, opened.text

    accepted = await _live_answers(w, key, opened.json())
    assert all(code in (200, 202) for code in accepted.values()), accepted

    await lower(w, owner, back)
    assert await _live_answers(w, key, opened.json()) == {"sdk": 403, "single": 403, "session": 403}

    await lower(w, owner, "QA_ENGINEER")
    assert await _live_answers(w, key, opened.json()) == accepted
