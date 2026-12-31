"""An upload the server refuses is said in words, not as a Python list (issue 983).

The rest of the CLI words a 422 as ``project_id: Input should be a valid
UUID``; `upload` printed the raw list of ``{'loc': ..., 'msg': ...}``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from testlookup_cli.app import app
from testlookup_cli.commands import upload
from testlookup_cli.errors import EXIT_VALIDATION, CLIError
from typer.testing import CliRunner

UUID_ERROR = [{
    "type": "uuid_parsing", "loc": ["body", "project_id"],
    "msg": "Input should be a valid UUID, invalid character: expected an optional prefix of `urn:uuid:`",
    "input": "Payments",
}]


class _Resp:
    def __init__(self, status: int, body, headers: dict | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = json.dumps(body)

    def json(self):
        return self._body


class _Server:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def post(self, _url, **_kw):
        return self.response

    async def get(self, _url, **_kw):
        return self.response


@pytest.fixture
def refuse(monkeypatch):
    monkeypatch.setattr(upload, "get_profile", lambda name=None: {"url": "http://tl.test"})
    monkeypatch.setattr(upload, "resolve_commit_range", lambda **_kw: None)
    monkeypatch.setattr(upload, "collect_run_context", lambda **_kw: None)

    def _install(response):
        monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: _Server(response))

    return _install


def _report(tmp_path: Path) -> Path:
    path = tmp_path / "r.xml"
    path.write_text("<testsuite/>", encoding="utf-8")
    return path


def test_a_validation_list_is_worded_field_by_field(refuse, tmp_path):
    refuse(_Resp(422, {"detail": UUID_ERROR}, {"X-Request-ID": "req-422"}))

    with pytest.raises(CLIError) as caught:
        asyncio.run(upload._upload_file(path=_report(tmp_path), project="Payments", build="1"))

    text = str(caught.value)
    assert caught.value.exit_code == EXIT_VALIDATION
    assert "project_id: Input should be a valid UUID" in text
    assert "[{" not in text and "'loc'" not in text and "'input'" not in text
    assert text.endswith("[request_id=req-422]")


def test_the_command_prints_the_same_words(refuse, tmp_path):
    # A UUID, so the project needs no lookup: the server refuses the build number.
    refuse(_Resp(422, {"detail": [{"loc": ["body", "build_number"], "msg": "String should have at most 200 characters"}]}))
    result = CliRunner().invoke(
        app, ["upload", "file", str(_report(tmp_path)), "-p", "5a8f1d3e-6f0b-4c53-9a39-0d1a3d2b7f10", "-b", "1"],
    )
    assert result.exit_code == EXIT_VALIDATION, result.output
    err = " ".join(result.stderr.split())
    assert "build_number: String should have at most 200 characters" in err
    assert "'loc'" not in result.output


def test_a_refusal_written_as_a_sentence_is_kept_as_it_is(refuse, tmp_path):
    refuse(_Resp(400, {"detail": "Uploaded file is empty"}))
    with pytest.raises(CLIError, match="Validation error. Uploaded file is empty"):
        asyncio.run(upload._upload_file(path=_report(tmp_path), project="p", build="1"))


def test_a_structured_refusal_prints_its_message_not_a_dict(refuse, tmp_path):
    refuse(_Resp(409, {"detail": {"code": "build_deleted", "message": "This build was deleted."}}))
    with pytest.raises(CLIError) as caught:
        asyncio.run(upload._upload_file(path=_report(tmp_path), project="p", build="1"))
    assert "This build was deleted." in str(caught.value)
    assert "{'code'" not in str(caught.value)


def test_a_refused_status_poll_is_worded_the_same_way(refuse, monkeypatch):
    monkeypatch.setattr(upload, "_clock", lambda: 0.0)
    refuse(_Resp(422, {"detail": [{"loc": ["path", "task_id"], "msg": "Input should be a valid UUID"}]}))
    with pytest.raises(CLIError) as caught:
        asyncio.run(upload._wait_for_upload("not-a-uuid", timeout=5))
    assert "task_id: Input should be a valid UUID" in str(caught.value)
    assert "'loc'" not in str(caught.value)
