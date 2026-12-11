"""A settings change records what the changed fields were and became.

The settings audit log held who changed which fields. "The SMTP host was
changed" could not be told from "it was pointed at another server".
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services import settings_audit_service as audit


def _row(db: MagicMock):
    return db.add.call_args.args[0]


async def test_only_the_fields_that_moved_are_recorded():
    db = MagicMock()
    actor = SimpleNamespace(id=None, username="ada")
    await audit.log_settings_change(
        db, "smtp_config", "updated", actor, ["host", "port", "user"],
        before={"host": "mail.old.example.test", "port": 587, "user": "relay"},
        after={"host": "mail.new.example.test", "port": 587, "user": "relay"},
    )
    row = _row(db)
    assert row.before_value == {"host": "mail.old.example.test"}
    assert row.after_value == {"host": "mail.new.example.test"}
    assert row.changed_fields == ["host", "port", "user"], "the field list is what the request sent, as before"


@pytest.mark.parametrize("scope,field", [
    ("smtp_config", "password"),               # kept in secret_refs
    ("integrations_config", "jira_api_token"),  # kept in secret_refs
    ("storage_config", "s3_secret_access_key"),  # reads as a credential by its name
])
async def test_a_secret_is_recorded_as_set_or_not_set_never_as_its_value(scope, field):
    db = MagicMock()
    await audit.log_settings_change(
        db, scope, "updated", None, [field], before={field: ""}, after={field: "hunter2-not-a-real-secret"},
    )
    row = _row(db)
    assert row.before_value == {field: audit.NOT_SET} and row.after_value == {field: audit.SET}
    assert "hunter2" not in repr((row.before_value, row.after_value))


async def test_a_field_absent_on_one_side_and_a_long_value_are_bounded():
    db = MagicMock()
    await audit.log_settings_change(
        db, "ai_config", "updated", None, ["note", "model"],
        before={"model": "small"}, after={"model": "small", "note": "x" * 5000},
    )
    row = _row(db)
    assert row.before_value == {"note": None}
    assert len(row.after_value["note"]) <= 501 and row.after_value["note"].endswith("…")


async def test_a_change_that_gives_no_values_records_none_as_before():
    db = MagicMock()
    await audit.log_settings_change(db, "embedding_index", "reembed_requested", None, ["embedding_model"])
    row = _row(db)
    assert row.before_value is None and row.after_value is None


async def test_nothing_moved_records_no_values():
    db = MagicMock()
    await audit.log_settings_change(db, "smtp_config", "updated", None, ["host"],
                                    before={"host": "a"}, after={"host": "a"})
    assert _row(db).before_value is None and _row(db).after_value is None


async def test_the_values_are_returned_only_when_the_caller_asks_for_them():
    entry = SimpleNamespace(
        id="1", setting_key="smtp_config", action="updated", actor_id=None, actor_name="ada",
        changed_fields=["host"], created_at=None, before_value={"host": "a"}, after_value={"host": "b"},
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [entry]

    async def _execute(_stmt):
        return result

    db = SimpleNamespace(execute=_execute)
    (plain,) = await audit.get_settings_audit_log(db)
    assert "before" not in plain and "after" not in plain
    (full,) = await audit.get_settings_audit_log(db, include_values=True)
    assert (full["before"], full["after"]) == ({"host": "a"}, {"host": "b"})


def test_the_route_gives_the_values_to_an_administrator_only():
    import inspect

    from app.routers import app_settings

    source = inspect.getsource(app_settings.get_audit_log)
    assert "include_values=is_admin" in source and "UserRole.ADMIN" in source


def test_the_sealed_digest_of_a_settings_row_is_unchanged():
    """Rows sealed before these columns existed must keep verifying."""
    from app.services import audit_seal

    table = next(t for t in audit_seal.SEALED_TABLES if t.name == "settings_audit_log")
    assert "before_value" not in table.columns and "after_value" not in table.columns
