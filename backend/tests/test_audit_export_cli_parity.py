"""TM-4 A2 / A4: the CLI's offline check of an exported audit trail agrees with the code that writes the file.

``cli/testlookup_cli/audit_verify.py`` restates the digest, the manifest and the signed statement of
``services/test_management_audit_export.py`` so that an auditor needs neither the backend nor a server. Two copies
of one algorithm drift; this verifies files the REAL export writes, signed with a real key, and the same files changed.

CI's backend job installs the CLI (``pip install -e ../cli``); a checkout without it skips.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import compliance_signing
from app.services import test_management_audit_export as export
from tests.test_compliance_pack_verify import _key

cli = pytest.importorskip("testlookup_cli.audit_verify")

PROJECT = uuid.uuid4()
KEY = _key(7)
VALUES = {"title": "Zahlung über 1.000 €", "steps": [{"n": 1, "ratio": 0.1}], "tags": None, "b": True}


def _row(action: str):
    return SimpleNamespace(
        id=uuid.uuid4(), entity_type="test_case", entity_id=uuid.uuid4(), action=action, actor_id=None,
        actor_name="=cmd", actor_credential_kind="session", old_values=None, new_values=VALUES, details="a\nb",
        reason=None, policy_snapshot={"z": 1, "a": [1, 2]}, transition_from=None, transition_to="active",
        created_at=datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=timezone.utc),
    )


@pytest.fixture
async def written(monkeypatch) -> dict:
    """The JSON file as ``read_file`` writes it, read back."""
    async def _active(_db, *, actor, create):
        assert create is False, "an export never makes the deployment's key"
        return KEY

    async def _seal(_db):
        return {"seq": 7, "hash": "ab" * 32, "sealed_through": "2026-12-01T10:00:00+00:00"}

    class _Session:
        async def execute(self, _statement):
            rows = [_row("updated"), _row("deleted")]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    monkeypatch.setattr(compliance_signing, "active_signing_key", _active)
    monkeypatch.setattr(export, "seal_head", _seal)
    file = await export.read_file(_Session(), project_id=PROJECT, filters={"action": ["updated"]}, limit=10)
    return json.loads(file.render("json"))


def _verified(document: dict, key: object = KEY) -> dict:
    pem = key.public_key_pem if key is not None else None
    return cli.verify_export(json.dumps(document).encode(), public_key_pem=pem)


def test_the_two_copies_state_the_same() -> None:
    assert cli.SIGNED_STATEMENT == export.SIGNED_STATEMENT and cli.SIGNATURE_LABEL == export.SIGNATURE_LABEL
    assert export.manifest([], project_id=PROJECT, filters={}, seal=None)["kind"] == cli.KIND


async def test_the_file_the_server_writes_verifies(written) -> None:
    found = _verified(written)
    assert (found["entries_match"], found["signature"], found["signing_key_id"]) == (True, "valid", KEY.key_id)
    assert found["entries"] == found["entries_listed"] == 2 and found["filters"] == {"action": ["updated"]}
    assert found["checkpoint"]["seq"] == 7
    assert _verified(written, None)["signature"] == "not_checked"
    assert _verified(written, _key(8))["signature"] == "unknown_key"


async def test_every_change_to_that_file_is_seen(written) -> None:
    def changed(change) -> dict:
        copy = json.loads(json.dumps(written))
        change(copy)
        return _verified(copy)

    edited = changed(lambda d: d["entries"][0]["new_values"].update(title="x"))
    removed = changed(lambda d: d["entries"].pop())
    assert (edited["entries_match"], removed["entries_match"]) == (False, False)
    # A digest forged to fit the changed entries is caught by the signature over the manifest.
    def forge(document: dict) -> None:
        document["entries"].pop()
        document["manifest"].update(row_count=1, sha256=export.entries_digest(document["entries"]))
    forged = changed(forge)
    assert (forged["entries_match"], forged["signature"]) == (True, "invalid")
    renamed = changed(lambda d: d["manifest"].update(project_id=str(uuid.uuid4())))
    assert renamed["signature"] == "invalid"
