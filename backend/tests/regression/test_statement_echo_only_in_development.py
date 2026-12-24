"""The database driver writes statements and their values to the log in the development profile only.

``get_engine`` builds the engine with ``echo`` set from the profile. With the echo on, every statement
and its values go to the service log: a stored description, a prompt, a chunk of a requirement. The
release journey TL-TCM-009 reads that echo apart from every other log line because the disposable stack
runs the development profile. This pins that a staging or production install does not write it.
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.db import postgres


@pytest.mark.parametrize(
    ("profile", "echoes"),
    [("development", True), ("staging", False), ("production", False)],
)
def test_the_engine_echoes_statements_in_the_development_profile_only(monkeypatch, profile, echoes):
    monkeypatch.setattr(settings, "APP_ENV", profile)
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://reader@127.0.0.1:1/unused")
    # The uncached builder: the process's own engine is left alone, and nothing connects.
    engine = postgres.get_engine.__wrapped__()
    try:
        assert engine.sync_engine.echo is echoes
    finally:
        engine.sync_engine.dispose()
