"""``router_app.running_app`` with the request session the application really opens.

``running_app`` hands every route a session that flushes by itself and is never committed for it. Production's
``get_db`` does neither: autoflush is off, and the session is committed just before the response starts
(``CommitBeforeResponseMiddleware``). A route that relies on that commit stores nothing under ``running_app``, and
one that flushes too early or too late behaves differently, so the tests that need the real behaviour start here.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from tests.routers.router_app import running_app


@asynccontextmanager
async def deployed_app(sessions: Any, monkeypatch: Any, fake_redis: Any):
    """An HTTP client on the real app whose own ``get_db`` opens its sessions on ``sessions``."""
    from app.db import postgres
    from app.main import app

    sessions.configure(autoflush=False)
    monkeypatch.setattr(postgres, "get_session_factory", lambda: sessions)
    async with running_app(sessions, monkeypatch, fake_redis) as client:
        app.dependency_overrides.pop(postgres.get_db)
        yield client
