"""Point the application's database sessions at a test's own factory.

Do not replace ``postgres.AsyncSessionLocal`` with the factory itself. About forty app modules import that name at
module level: one that was imported earlier would keep the real factory, and one that is imported for the first time
DURING the test would keep this test's closed database for the rest of the process, so that a later test fails or not
depending on the order.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.db import postgres


def use_sessions(monkeypatch: Any, factory: Any) -> None:
    """Every session the application opens comes from ``factory()`` until the test ends.

    ``AsyncSessionLocal`` is a proxy that asks ``get_session_factory`` on every call; replacing the factory behind it
    reaches every module and leaves nothing bound afterwards.
    """
    monkeypatch.setattr(postgres, "get_session_factory", lambda: factory)
    monkeypatch.setattr(postgres, "AsyncSessionLocal", postgres._session_factory_proxy, raising=False)


def use_own_sessions(monkeypatch: Any, factory: Any) -> None:
    """Only a session that a function opens for itself (``AsyncSessionLocal()``) comes from ``factory()``.

    ``get_db`` keeps the factory it has. A module that keeps the name after the test is back on the real factory.
    """
    opened = SimpleNamespace(by=postgres._session_factory_proxy)
    monkeypatch.setattr(opened, "by", factory)
    monkeypatch.setattr(postgres, "AsyncSessionLocal", lambda *args, **kwargs: opened.by(*args, **kwargs), raising=False)
