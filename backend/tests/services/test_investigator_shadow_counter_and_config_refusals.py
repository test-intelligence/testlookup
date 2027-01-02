"""The Investigator's shadow run counter and what a stored agent configuration may not hold (``agent_config_service``).

The counter is what lets a project lead raise the Investigator from "watch" to "suggest", so a finished shadow run must be
counted once and must not change anything else of the row. The refusals keep out settings that would only fail later, on
the machine that runs a project's tests. The version check of a write is in ``tests/test_agent_configs.py``.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.services import agent_config_service as svc

PROJECT = uuid.UUID(int=5)
SUMMARY = "agent.summary.v1"


class Store:
    """The stored row of one project. It keeps each step in order, and the values that were written."""

    def __init__(self, row=None, *, stale=False) -> None:
        self.row, self.stale, self.steps, self.written = row, stale, [], None

    async def execute(self, statement, _params=None, execution_options=None):
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = " ".join(str(compiled).split())
        if "FOR UPDATE" in sql:
            assert "projects" in sql and PROJECT in compiled.params.values()
            self.steps.append("lock project")
            return None
        if "pg_advisory_xact_lock" in sql:
            self.steps.append("lock configuration")
            return None
        if sql.startswith("INSERT"):
            self.steps.append("write")
            self.written = compiled.params
            return SimpleNamespace(scalar_one_or_none=lambda: None if self.stale else self.written)
        assert PROJECT in compiled.params.values() and "investigator" in compiled.params.values()
        self.steps.append("read")
        return SimpleNamespace(scalar_one_or_none=lambda: self.row)


def stored(**extension) -> SimpleNamespace:
    """A row a lead has configured by hand."""
    document = svc.default_config("investigator").model_dump(mode="json", exclude={"agent_id", "enabled", "mode"})
    document["timeout_seconds"] = 45
    document["extensions"]["investigator"].update({"promotion_note": "watch it for a week", **extension})
    return SimpleNamespace(enabled=False, mode="suggest", config=document, config_version=3, updated_at=None, updated_by=uuid.UUID(int=8))


async def test_a_finished_shadow_run_adds_one_and_keeps_every_other_setting():
    row = stored(shadow_runs_completed=4)
    db = Store(row)

    written = await svc.increment_investigator_shadow_runs(db, PROJECT)

    expected = {**row.config, "extensions": {**row.config["extensions"], "investigator": {
        **row.config["extensions"]["investigator"], "shadow_runs_completed": 5}}}
    assert written["config"] == expected
    assert (written["project_id"], written["agent_id"], written["enabled"], written["mode"], written["updated_by"]) == (
        PROJECT, "investigator", False, "suggest", None)
    assert row.config["extensions"]["investigator"]["shadow_runs_completed"] == 4, "the row that was read is not changed in place"
    assert db.steps == ["lock configuration", "lock project", "read", "lock configuration", "write"], (
        "two runs that end together would count as one, or a configuration write at the same time is a deadlock")


async def test_a_shadow_run_is_counted_after_a_ceiling_was_lowered(monkeypatch):
    """The stored 45 seconds are over the new limit. The run ended all the same."""
    monkeypatch.setattr(svc.settings, "AGENT_MAX_TIMEOUT_CEILING", 30)
    written = await svc.increment_investigator_shadow_runs(Store(stored(shadow_runs_completed=4)), PROJECT)
    assert written["config"]["extensions"]["investigator"]["shadow_runs_completed"] == 5
    assert (written["config"]["timeout_seconds"], written["mode"]) == (30, "suggest")


async def test_the_first_shadow_run_of_a_project_nobody_configured_is_counted():
    written = await svc.increment_investigator_shadow_runs(Store(), PROJECT)
    assert written["config"]["extensions"]["investigator"]["shadow_runs_completed"] == 1
    assert (written["enabled"], written["mode"]) == (True, "shadow")


async def test_a_write_against_an_old_version_is_refused_with_that_version():
    config = svc.default_config(SUMMARY)
    with pytest.raises(svc.ConfigVersionConflict, match="agent config version 3 is stale") as refused:
        await svc.put_config(Store(stale=True), PROJECT, config, updated_by=None, expected_version=3)
    assert refused.value.expected_version == 3


# -- What a configuration may not hold ----------------------------------------------


def configured(agent_id: str, **extensions) -> svc.AgentConfigV1:
    return svc.AgentConfigV1(agent_id=agent_id, enabled=False, extensions=extensions)


@pytest.mark.parametrize(("fixer", "says"), [
    ({"runner": {"type": "ssh"}}, "runner.type must be one of"),
    ({"runner": {"type": "docker", "runner_image": "python:3; rm -rf /"}}, "runner_image must be a valid container image reference"),
    ({"runner": {"type": "docker", "runner_image": ""}}, "runner_image must be a valid container image reference"),
    ({"test_globs": [" ", ""]}, "test_globs must contain at least one non-empty glob"),
    ({"schedule": "hourly"}, "schedule must be one of"),
], ids=["runner", "image", "no image", "no files", "schedule"])
def test_a_fixer_that_could_not_run_as_configured_is_refused(fixer, says):
    with pytest.raises(ValidationError, match=says):
        configured("fixer", fixer=fixer)


def test_the_files_the_fixer_may_change_are_stored_without_the_blanks_around_them():
    accepted = configured("fixer", fixer={"test_globs": [" tests/** ", ""], "runner": {"runner_image": "ghcr.io/acme/py:3.12"}})
    assert accepted.extensions.fixer.test_globs == ["tests/**"]
    assert accepted.extensions.fixer.runner.runner_image == "ghcr.io/acme/py:3.12"


@pytest.mark.parametrize(("agent_id", "extension", "says"), [
    ("investigator", "fixer", "investigator config cannot carry extensions.fixer"),
    ("fixer", "investigator", "fixer config cannot carry extensions.investigator"),
    (SUMMARY, "fixer", "registry capability configs cannot carry compatibility extensions"),
    (SUMMARY, "investigator", "registry capability configs cannot carry compatibility extensions"),
])
def test_settings_of_another_agent_are_refused_instead_of_being_stored_unused(agent_id, extension, says):
    with pytest.raises(ValidationError, match=says):
        configured(agent_id, **{extension: {}})


@pytest.mark.parametrize(("mode", "permission"), [("turbo", "read_only"), ("", "read_only"), ("act", "launch"), ("act", "")])
def test_a_mode_or_permission_nobody_knows_permits_nothing(mode, permission):
    assert svc.mode_permits(mode, permission) is False
    assert svc.mode_permits("act", "read_only") is True
