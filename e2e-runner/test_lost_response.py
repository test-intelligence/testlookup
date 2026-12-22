"""The forwarder that loses an upload's answer, against a stand-in API on a real socket."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import gzip
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import uuid

import httpx
import pytest

from lost_response import Answer, LostResponse, upload_with_a_receipt

ROOT = Path(__file__).resolve().parents[1]
UPLOAD = "/api/v1/ingest/file"
REPORT = b"<testsuite/>" * 2000


class StandInApi:
    """Answers an upload as the mode header asks, and remembers what it was sent."""

    def __init__(self):
        self.seen = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                return

            def _send(self, status, payload, **headers):
                body = json.dumps(payload).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                api.seen.append(("GET", self.path, dict(self.headers), b""))
                if self.path.endswith("/packed"):
                    body = gzip.compress(json.dumps({"packed": True}).encode())
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._send(200, {"state": "pending", "path": self.path})

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                api.seen.append(("POST", self.path, dict(self.headers), body))
                mode = self.headers.get("X-Mode")
                if self.headers.get("X-API-Key", "").startswith("revoked-"):
                    mode = "refused"
                if self.headers.get("X-API-Key", "").startswith("elsewhere-"):
                    mode = "other project"
                if mode == "unconfirmed":
                    self._send(503, {"detail": "Upload queue confirmation is unavailable"},
                               X_Upload_Task_ID="task-2", X_Upload_Run_ID="run-2")
                elif mode == "busy":
                    self._send(503, {"detail": "Upload preparation is busy; try again later."}, Retry_After="1")
                elif mode == "refused":
                    self._send(401, {"detail": "API key is inactive"})
                elif mode == "other project":
                    self._send(403, {"detail": "This API key is restricted to a different project"})
                else:
                    self._send(202, {"task_id": "task-1", "run_id": "run-1", "total_results": 0})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)


@pytest.fixture
def api():
    stand_in = StandInApi()
    try:
        yield stand_in
    finally:
        stand_in.close()


def send(base, mode):
    return httpx.post(
        base + UPLOAD + "?wait=1",
        headers={"X-API-Key": "synthetic-key", "Idempotency-Key": "job-42", "X-Mode": mode},
        files={"file": ("report.xml", io.BytesIO(REPORT), "application/octet-stream")},
        data={"project_id": "p", "build_number": "7"},
        timeout=20,
    )


@pytest.mark.parametrize(
    ("mode", "status", "receipt"),
    [("accepted", 202, ("task-1", "run-1")), ("unconfirmed", 503, ("task-2", "run-2"))],
)
def test_an_upload_the_api_reserved_is_sent_on_whole_and_its_answer_is_lost(api, mode, status, receipt):
    with LostResponse(api.url) as wire:
        with pytest.raises(httpx.TransportError):
            send(wire.url, mode)
        lost, passed, failures = list(wire.lost), list(wire.passed), list(wire.failures)

    assert [(answer.method, answer.path, answer.status, answer.receipt()) for answer in lost] == [
        ("POST", UPLOAD, status, receipt),
    ]
    assert (passed, failures) == ([], [])
    # The API was sent the request once, with its query, key, idempotency key and whole body.
    [(method, path, headers, body)] = api.seen
    assert (method, path) == ("POST", UPLOAD + "?wait=1")
    assert (headers["X-API-Key"], headers["Idempotency-Key"]) == ("synthetic-key", "job-42")
    assert headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert REPORT in body and b'name="build_number"' in body
    assert int(headers["Content-Length"]) == len(body)


@pytest.mark.parametrize(("mode", "status"), [("busy", 503), ("refused", 401)])
def test_an_answer_that_names_no_upload_is_passed_back_as_the_api_gave_it(api, mode, status):
    with LostResponse(api.url) as wire:
        answer = send(wire.url, mode)
        lost, passed = list(wire.lost), list(wire.passed)

    assert answer.status_code == status and "detail" in answer.json()
    if mode == "busy":
        assert answer.headers["retry-after"] == "1"
    assert (lost, passed) == ([], [("POST", UPLOAD, status)])


def test_a_read_is_passed_back_and_loses_nothing(api):
    with LostResponse(api.url) as wire:
        read = httpx.get(wire.url + "/api/v1/ingest/uploads/task-1", timeout=20)
        lost, passed = list(wire.lost), list(wire.passed)

    assert (read.status_code, read.json()) == (200, {"state": "pending", "path": "/api/v1/ingest/uploads/task-1"})
    assert (lost, passed) == ([], [("GET", "/api/v1/ingest/uploads/task-1", 200)])


def test_a_packed_answer_is_passed_back_readable(api):
    with LostResponse(api.url) as wire:
        read = httpx.get(wire.url + "/api/v1/packed", timeout=20)

    assert (read.status_code, read.json()) == (200, {"packed": True})
    assert "content-encoding" not in read.headers


def test_a_packed_request_body_is_sent_on_as_the_client_packed_it(api):
    packed = gzip.compress(REPORT)
    with LostResponse(api.url, lose=lambda answer: False) as wire:
        sent = httpx.post(
            wire.url + UPLOAD, content=packed, timeout=20,
            headers={"Content-Encoding": "gzip", "Content-Type": "application/xml"},
        )

    assert sent.status_code == 202
    [(_, _, headers, body)] = api.seen
    assert (headers["Content-Encoding"], body) == ("gzip", packed)


def test_an_api_that_cannot_be_reached_is_named_and_the_client_is_dropped():
    with socket.socket() as probe:  # a port nothing listens on once this closes
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with LostResponse(f"http://127.0.0.1:{port}", timeout=10) as wire:
        with pytest.raises(httpx.TransportError):
            httpx.get(wire.url + "/api/v1/health", timeout=30)
        lost, passed, failures = list(wire.lost), list(wire.passed), list(wire.failures)

    assert (lost, passed, failures) == ([], [], ["ConnectError"])


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (Answer("POST", UPLOAD, 202, {}, b'{"task_id": "t", "run_id": "r"}'), True),
        (Answer("POST", UPLOAD, 503, {"x-upload-task-id": "t", "x-upload-run-id": "r"}, b"{}"), True),
        (Answer("POST", UPLOAD, 503, {"retry-after": "1"}, b"{}"), False),
        (Answer("POST", UPLOAD, 202, {}, b"not json"), False),
        (Answer("POST", UPLOAD, 202, {}, b'{"task_id": "t"}'), False),
        (Answer("POST", UPLOAD, 409, {}, b'{"task_id": "t", "run_id": "r"}'), False),
        (Answer("GET", UPLOAD, 202, {}, b'{"task_id": "t", "run_id": "r"}'), False),
        (Answer("POST", "/api/v1/ingest/uploads/t/retry", 202, {}, b'{"task_id": "t", "run_id": "r"}'), False),
    ],
)
def test_only_an_upload_answer_that_names_its_receipt_is_lost(answer, expected):
    assert upload_with_a_receipt(answer) is expected


def run_cli_upload(tmp_path, url, api_key, idempotency_key):
    """``testlookup upload file`` from this checkout, as the response-loss journey runs it.

    Returns the exit code, the output stream and the error stream without white
    space (the CLI wraps a long line).
    """
    report = tmp_path / "report.xml"
    report.write_bytes(b'<testsuite name="s" tests="1"><testcase classname="s" name="t"/></testsuite>')
    environment = {
        **os.environ,
        "TESTLOOKUP_URL": url,
        "TESTLOOKUP_API_KEY": api_key,
        "PYTHONPATH": str(ROOT / "cli"),
        "PYTHONUTF8": "1",
        "XDG_CONFIG_HOME": str(tmp_path),
        "NO_PROXY": "127.0.0.1",
    }
    for name in ("GITHUB_ACTIONS", "GITLAB_CI", "JENKINS_URL", "TESTLOOKUP_PROFILE"):
        environment.pop(name, None)
    done = subprocess.run(
        [
            sys.executable, "-m", "testlookup_cli.app", "upload", "file", str(report),
            "--project", str(uuid.uuid4()), "--build", "7", "--format", "junit", "--no-ai",
            "--no-commit-range", "--no-run-context", "--wait", "--wait-timeout", "5",
            "--output", "json", "--idempotency-key", idempotency_key,
            # A new profile name, so the CLI takes its server and key from the environment.
            "--profile", "lost-" + uuid.uuid4().hex[:12],
        ],
        env=environment, cwd=tmp_path, capture_output=True, timeout=120,
    )
    styling = re.compile(r"\x1b\[[0-9;]*m")
    return done.returncode, done.stdout, "".join(styling.sub("", done.stderr.decode("utf-8", "replace")).split())


def test_the_cli_cannot_tell_and_names_its_key_when_the_upload_answer_is_lost(api, tmp_path):
    """The CLI behind the forwarder: what the response-loss journey relies on.

    The API accepted the upload and reserved a receipt. The job sees no answer: it exits 1,
    says the outcome may be uncertain, names the key to come back with, prints no receipt
    and does not send the upload a second time.
    """
    key = "job-42:" + uuid.uuid4().hex
    with LostResponse(api.url) as wire:
        exit_code, printed, said = run_cli_upload(tmp_path, wire.url, "synthetic-" + uuid.uuid4().hex, key)
        lost, failures = list(wire.lost), list(wire.failures)

    assert exit_code == 1, exit_code
    assert "Uploadoutcomemaybeuncertain" in said
    assert "--idempotency-key" + key in said
    assert printed.strip() == b""
    assert failures == []
    assert [(answer.method, answer.path, answer.status) for answer in lost] == [("POST", UPLOAD, 202)]
    uploads = [(path, headers) for method, path, headers, _ in api.seen if method == "POST"]
    assert [path for path, _ in uploads] == [UPLOAD]
    assert uploads[0][1]["Idempotency-Key"] == key


def test_the_cli_is_told_plainly_when_its_key_is_refused(api, tmp_path):
    """A refusal is an answer, not a lost one: the forwarder passes it back and the CLI exits 3."""
    with LostResponse(api.url) as wire:
        exit_code, printed, said = run_cli_upload(tmp_path, wire.url, "revoked-" + uuid.uuid4().hex, "job-43")
        lost, passed, failures = list(wire.lost), list(wire.passed), list(wire.failures)

    assert exit_code == 3, exit_code
    assert "Uploadoutcomemaybeuncertain" not in said
    assert printed.strip() == b""
    assert (lost, failures) == ([], [])
    assert passed == [("POST", UPLOAD, 401)]


def test_the_cli_is_told_plainly_when_its_key_belongs_to_another_project(api, tmp_path):
    """What the two-project journey relies on: 403 is exit 4, said as a refusal, and sent once."""
    with LostResponse(api.url) as wire:
        exit_code, printed, said = run_cli_upload(tmp_path, wire.url, "elsewhere-" + uuid.uuid4().hex, "job-44")
        lost, passed, failures = list(wire.lost), list(wire.passed), list(wire.failures)

    assert exit_code == 4, exit_code
    assert "Permissiondenied" in said and "Uploadoutcomemaybeuncertain" not in said
    assert printed.strip() == b""
    assert (lost, failures) == ([], [])
    assert passed == [("POST", UPLOAD, 403)]
    assert len([entry for entry in api.seen if entry[0] == "POST"]) == 1
