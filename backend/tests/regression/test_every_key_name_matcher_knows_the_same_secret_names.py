"""The three "is this key named like a secret" rules agree on the extra names.

``redaction_service.is_sensitive_key`` is the rule for stored results. Stored
HTTP exchanges (``http_exchange_redaction``) and project exports
(``project_export_scrub``) each had their own copy, built from the same two
lists but without the names the shared rule adds: ``pwd``, ``dsn``,
``connection_string``, ``cvv`` and ``password`` as other languages spell it.
A request body ``{"pwd": "..."}`` or an exported settings value under ``dsn``
therefore kept its value while the same key in a test result lost it.

Both now also ask the shared rule. The join only adds: every name either
function caught before is still caught.
"""
from __future__ import annotations

import json

import pytest

from app.services import http_exchange_redaction as exchange
from app.services import project_export_scrub as export
from app.services.redaction_service import REDACTED, is_sensitive_key

EXTRA_NAMES = ["pwd", "PWD", "dsn", "connection_string", "connectionString", "conn-str", "cvv", "passwort", "密码"]
ALREADY_CAUGHT = ["password", "api_key", "apiKey", "client-secret", "authorization", "x-api-key", "refresh_token"]
ORDINARY = ["username", "status", "prompt_tokens", "token_count", "page", "description"]


@pytest.mark.parametrize("name", EXTRA_NAMES)
def test_the_extra_names_are_secret_to_all_three(name):
    assert is_sensitive_key(name)
    assert exchange._key_is_secret(name)
    assert export.is_secret_name(name)


@pytest.mark.parametrize("name", ALREADY_CAUGHT)
def test_names_caught_before_are_still_caught(name):
    assert exchange._key_is_secret(name)
    assert export.is_secret_name(name)


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_names_are_left_alone(name):
    assert not exchange._key_is_secret(name)
    assert not export.is_secret_name(name)


def test_a_request_body_loses_the_value_under_an_extra_name():
    body = json.dumps({"user": "ada", "pwd": "hunter2-not-a-real-one", "dsn": "postgres://app:s3cr3t-value@db/tl"})
    redacted, count, _, _ = exchange.redact_body(body)
    assert "hunter2-not-a-real-one" not in redacted and "s3cr3t-value" not in redacted
    assert "ada" in redacted and count >= 2


def test_an_exported_document_loses_the_value_under_an_extra_name():
    out = export.scrub_json({"name": "nightly", "settings": {"pwd": "hunter2-not-a-real-one", "retries": 3}})
    assert out["settings"]["pwd"] == REDACTED
    assert out["settings"]["retries"] == 3 and out["name"] == "nightly"
