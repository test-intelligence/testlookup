"""The access-log line says which account and which credential made the request.

Was: ``http_request`` carried the status, the duration and the client address.
After a key leaked, "every request this key made" could not be read from the
log; only the audit tables, which cover writes, named the credential.

Now the line carries ``user_id``, ``credential_kind`` and, for an API key,
``credential_id``. Ids only. A request nobody authenticated carries none.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core import credential_context
from app.middleware import telemetry

USER, KEY = uuid.uuid4(), uuid.uuid4()


class _Log:
    def __init__(self):
        self.lines: list[dict] = []

    def info(self, event, **fields):
        self.lines.append({"event": event, **fields})

    warning = info


def _with_session():
    credential_context.bind(credential_context.KIND_SESSION, user_id=USER)


def _with_key():
    credential_context.bind(credential_context.KIND_API_KEY, KEY, user_id=USER)


@pytest.fixture
def served(monkeypatch):
    log = _Log()
    monkeypatch.setattr(telemetry, "logger", log)
    app = FastAPI()
    app.add_middleware(telemetry.TelemetryMiddleware)

    @app.get("/open")
    async def _open():
        return {}

    @app.get("/session", dependencies=[Depends(_with_session)])
    async def _session():
        return {}

    @app.get("/key", dependencies=[Depends(_with_key)])
    async def _key():
        return {}

    return TestClient(app), log


def _line(log: _Log) -> dict:
    (line,) = [entry for entry in log.lines if entry["event"] == "http_request"]
    return line


def test_a_session_request_names_the_account_and_no_key(served):
    client, log = served
    assert client.get("/session").status_code == 200
    line = _line(log)
    assert (line["user_id"], line["credential_kind"]) == (str(USER), "session")
    assert "credential_id" not in line


def test_an_api_key_request_names_the_account_and_the_key(served):
    client, log = served
    assert client.get("/key").status_code == 200
    line = _line(log)
    assert (line["user_id"], line["credential_kind"], line["credential_id"]) == (str(USER), "api_key", str(KEY))


def test_a_request_nobody_authenticated_names_nobody(served):
    client, log = served
    assert client.get("/open").status_code == 200
    line = _line(log)
    assert not {"user_id", "credential_kind", "credential_id"} & set(line)
    assert {"status_code", "duration_ms", "client_ip"} <= set(line)


def test_one_request_does_not_leak_into_the_next(served):
    client, log = served
    client.get("/key")
    log.lines.clear()
    client.get("/open")
    assert "user_id" not in _line(log)


def test_binding_outside_a_request_changes_nothing():
    credential_context.REQUEST_PRINCIPAL_CTX.set(None)
    credential_context.bind(credential_context.KIND_SESSION, user_id=USER)   # the worker, a script
    assert credential_context.REQUEST_PRINCIPAL_CTX.get() is None


def test_every_place_that_accepts_a_credential_passes_the_account():
    from pathlib import Path

    import app.core as core

    root = Path(core.__file__).parent
    calls = [line.strip() for name in ("deps.py", "session_tokens.py")
             for line in (root / name).read_text().splitlines() if "credential_context.bind(" in line]
    assert len(calls) == 4 and all("user_id=" in call for call in calls), calls
