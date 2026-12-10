"""A project can store commit authors under a pseudonym instead of their names.

A commit's author is a person's name, often someone with no account here, kept
to show who changed what beside a failure. A project had no way to keep the
attribution without keeping the names.
"""
from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.postgres import Project
from app.models.schemas import ProjectResponse, ProjectUpdate
from app.services import commit_attribution_service as attribution
from app.services import commit_author_pseudonym as pseudo
from app.services.project_export_entities import PROJECT_ROW_COLUMNS

PROJECT = uuid.UUID(int=1)
OTHER_PROJECT = uuid.UUID(int=2)


def test_the_pseudonym_hides_the_name_and_is_stable_within_the_project():
    first = pseudo.pseudonym(PROJECT, "Ada Lovelace")

    assert first.startswith("Author ") and "Ada" not in first and "Lovelace" not in first
    assert pseudo.is_pseudonym(first)
    assert pseudo.pseudonym(PROJECT, "Ada Lovelace") == first
    assert pseudo.pseudonym(PROJECT, "  ada lovelace ") == first, "spacing and case do not make a new person"
    assert pseudo.pseudonym(PROJECT, "Grace Hopper") != first


def test_the_same_person_cannot_be_followed_from_one_project_to_another():
    assert pseudo.pseudonym(PROJECT, "Ada Lovelace") != pseudo.pseudonym(OTHER_PROJECT, "Ada Lovelace")


def test_it_cannot_be_recomputed_without_the_servers_key(monkeypatch):
    from app.core.config import settings

    with_this_key = pseudo.pseudonym(PROJECT, "Ada Lovelace")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", settings.APP_SECRET_KEY + "-another")

    assert pseudo.pseudonym(PROJECT, "Ada Lovelace") != with_this_key


def test_a_pseudonym_is_not_wrapped_again_and_a_commit_without_an_author_is_left_alone():
    commits = [
        {"sha": "a" * 40, "author": "Ada Lovelace", "message": "fix", "files": ["x.py"]},
        {"sha": "b" * 40, "author": None, "message": "bot", "files": []},
    ]

    once = pseudo.apply(PROJECT, commits)
    twice = pseudo.apply(PROJECT, once)

    assert once == twice
    assert once[0]["author"] != "Ada Lovelace" and once[0]["message"] == "fix" and once[0]["files"] == ["x.py"]
    assert once[1]["author"] is None
    assert commits[0]["author"] == "Ada Lovelace", "the caller's list is not modified"


def _db(setting):
    return SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: setting))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "on"), [(True, True), (False, False), (None, False)])
async def test_the_setting_is_read_per_project(stored, on):
    assert await pseudo.enabled_for(_db(stored), PROJECT) is on
    assert await pseudo.enabled_for(_db(True), None) is False


async def _stored_commits(monkeypatch, *, enabled: bool) -> list[dict]:
    """Run ``_upsert_range`` with the setting on or off and return the commits it wrote."""
    written: dict[str, object] = {}

    class _Insert:
        def values(self, **values):
            written.update(values)
            return self

        def on_conflict_do_update(self, **_kwargs):
            return self

    monkeypatch.setattr(attribution, "pg_insert", lambda _model: _Insert())
    monkeypatch.setattr(attribution, "_get_row", AsyncMock(return_value=None))
    monkeypatch.setattr(pseudo, "enabled_for", AsyncMock(return_value=enabled))
    run = SimpleNamespace(id=uuid.uuid4(), project_id=PROJECT)
    await attribution._upsert_range(
        SimpleNamespace(execute=AsyncMock()), run,
        base_commit="a" * 40, head_commit="b" * 40, base_run_id=None, source=attribution.SOURCE_SUPPLIED,
        commits=[{"sha": "b" * 40, "author": "Ada Lovelace", "message": "fix", "files": []}],
    )
    return written["commits"]  # type: ignore[return-value]


@pytest.mark.asyncio
async def test_a_project_that_opted_in_never_has_the_name_written(monkeypatch):
    stored = await _stored_commits(monkeypatch, enabled=True)

    assert stored[0]["author"] == pseudo.pseudonym(PROJECT, "Ada Lovelace")
    assert "Ada" not in str(stored)


@pytest.mark.asyncio
async def test_any_other_project_stores_the_name_as_before(monkeypatch):
    stored = await _stored_commits(monkeypatch, enabled=False)

    assert stored[0]["author"] == "Ada Lovelace"


def test_the_setting_is_off_by_default_settable_through_the_project_update_and_exported():
    column = Project.__table__.c.pseudonymise_commit_authors
    assert column.nullable is False and str(column.server_default.arg) == "false"
    assert ProjectUpdate(pseudonymise_commit_authors=True).model_dump(exclude_none=True) == {
        "pseudonymise_commit_authors": True
    }
    assert ProjectResponse.model_fields["pseudonymise_commit_authors"].default is False
    assert "pseudonymise_commit_authors" in PROJECT_ROW_COLUMNS


def test_the_migration_adds_one_column_that_defaults_to_storing_names():
    path = (
        Path(__file__).resolve().parents[2] / "migrations" / "versions"
        / "0273_project_pseudonymise_commit_authors.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0273", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert (migration.revision, migration.down_revision) == ("0273", "0272")
    migration.op = MagicMock()

    migration.upgrade()
    migration.downgrade()

    table, column = migration.op.add_column.call_args.args
    assert (table, column.name, column.nullable, str(column.server_default.arg)) == (
        "projects", "pseudonymise_commit_authors", False, "false",
    )
    migration.op.drop_column.assert_called_once_with("projects", "pseudonymise_commit_authors")
