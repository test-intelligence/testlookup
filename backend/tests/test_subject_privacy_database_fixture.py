"""Database isolation survives both migration failure and a failing privacy proof."""
import subprocess
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.engine import make_url

from tests.integration import _subject_assistant_fixtures as fixtures


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "migration", "proof"])
async def test_disposable_privacy_database_restores_settings_and_drops_only_its_database(monkeypatch, failure):
    import asyncpg

    from app.db import postgres

    source = "postgresql+asyncpg://privacy_fixture@127.0.0.1/shared_integration"
    expected_environment = {"DATABASE_URL": source, "TESTLOOKUP_POSTGRES_TEST_DSN": source}
    for key, value in expected_environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(postgres.settings, "DATABASE_URL", source)
    connection = AsyncMock()
    monkeypatch.setattr(asyncpg, "connect", AsyncMock(return_value=connection))
    monkeypatch.setattr(postgres, "dispose_engine_for_loop", AsyncMock())
    migrations = []

    def migrate(command, **kwargs):
        migrations.append((command, kwargs))
        return subprocess.CompletedProcess(command, 1 if failure == "migration" else 0, "", "fixture error")

    monkeypatch.setattr(fixtures.subprocess, "run", migrate)

    async def run():
        async with fixtures.disposable_privacy_database(source) as dsn:
            assert dsn != source
            assert postgres.settings.DATABASE_URL == dsn
            assert {key: fixtures.os.environ[key] for key in expected_environment} == dict.fromkeys(
                expected_environment, dsn
            )
            if failure == "proof":
                raise RuntimeError("proof failed")

    if failure:
        error = AssertionError if failure == "migration" else RuntimeError
        with pytest.raises(error, match="migration failed|proof failed"):
            await run()
    else:
        await run()

    assert postgres.settings.DATABASE_URL == source
    assert {key: fixtures.os.environ[key] for key in expected_environment} == expected_environment
    migrated_name = make_url(migrations[0][1]["env"]["DATABASE_URL"]).database
    assert migrated_name.startswith("privacy_assistant_")
    statements = [call.args[0] for call in connection.execute.await_args_list]
    assert statements[0] == f'CREATE DATABASE "{migrated_name}" TEMPLATE template0'
    assert statements[-1] == f'DROP DATABASE "{migrated_name}"'
    assert connection.execute.await_args_list[-2].args[1] == migrated_name
    assert "shared_integration" not in " ".join(statements)
