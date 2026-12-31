"""The status lines under a real pytest, in a real child process.

``test_pytest_plugin_output.py`` drives the hooks by hand. Here pytest itself
loads the plugin (``-p testlookup_reporter``) in an empty directory and talks
to a small HTTP server on localhost, so hook order, the ini option, the real
terminal reporter and the process exit status are the real ones (issue 985).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

CLIENT = Path(__file__).resolve().parents[1]
KEY = "qai_" + "k" * 43  # shaped like a key; not a key
SESSION = {"session_id": "s-1", "session_token": "st-1", "run_id": "run-77"}
TEST_FILE = "def test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n"


class _Server:
    """A stand-in TestLookup: ``status`` 201 accepts everything, else refuses with it."""

    def __init__(self, status: int = 201) -> None:
        self.paths: list[str] = []
        self.results = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.paths.append(f"{self.command} {self.path}")
                if status != 201:
                    payload, code = {"detail": "refused"}, status
                elif self.path.endswith("/events/batch"):
                    events = json.loads(body)["events"]
                    outer.results += len(events)
                    payload, code = {"accepted": len(events), "run_id": "run-77"}, 202
                else:
                    payload, code = SESSION, 201
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_DELETE = _answer

            def log_message(self, *args) -> None:  # keep the test output clean
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def server():
    servers: list[_Server] = []

    def start(status: int = 201) -> _Server:
        servers.append(_Server(status))
        return servers[-1]

    yield start
    for one in servers:
        one.close()


def _closed_port_url() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"  # nothing listens once closed


def _pytest(tmp_path: Path, *args: str, ini: str = "", **settings: str):
    (tmp_path / "test_sample.py").write_text(TEST_FILE, encoding="utf-8")
    if ini:
        (tmp_path / "pytest.ini").write_text(f"[pytest]\n{ini}\n", encoding="utf-8")
    env = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if name in os.environ}
    env.update(
        PYTHONPATH=str(CLIENT), HOME=str(tmp_path), USERPROFILE=str(tmp_path),
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONIOENCODING="utf-8",
    )
    env.update({"TESTLOOKUP_" + name.upper(): value for name, value in settings.items()})
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "testlookup_reporter", "-p", "no:cacheprovider", *args],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("testlookup:")]
    assert "INTERNALERROR" not in done.stdout + done.stderr, done.stdout + done.stderr
    assert KEY not in done.stdout + done.stderr
    return done, lines


def test_not_configured_prints_nothing(tmp_path):
    done, lines = _pytest(tmp_path)

    assert done.returncode == 0 and "2 passed" in done.stdout
    assert lines == [] and "testlookup:" not in (done.stdout + done.stderr).lower()


def test_project_missing(tmp_path):
    done, lines = _pytest(tmp_path, endpoint="http://127.0.0.1:9", api_key=KEY)

    assert done.returncode == 0
    assert lines == ["testlookup: reporting OFF: TESTLOOKUP_PROJECT is not set"]
    assert done.stdout.index(lines[0]) < done.stdout.index("collected 2 items"), "a header line"


def test_reporting_on(tmp_path, server):
    stub = server()

    done, lines = _pytest(tmp_path, endpoint=stub.url, api_key=KEY, project="EverGreen", build="b-7")

    assert done.returncode == 0
    assert lines == [
        f"testlookup: live reporting ON -> {stub.url}, project EverGreen, build b-7",
        "testlookup: 2 results sent, 0 failed to send (run run-77)",
    ]
    assert stub.results == 2
    assert stub.paths[0] == "POST /api/v1/stream/sessions"
    assert stub.paths[-1] == "DELETE /api/v1/stream/sessions/s-1"
    assert done.stdout.rstrip().splitlines()[-1].startswith("="), "pytest's own count stays last"


def test_server_unreachable(tmp_path):
    url = _closed_port_url()

    done, lines = _pytest(tmp_path, endpoint=url, api_key=KEY, project="EverGreen")

    assert done.returncode == 0 and "2 passed" in done.stdout
    assert lines == [
        f"testlookup: reporting OFF: the server at {url} is unreachable. The tests run as normal.",
        f"testlookup: no results sent: the server at {url} is unreachable. "
        "The test run itself was not affected.",
    ]


@pytest.mark.parametrize(
    "status, clause",
    [(401, "rejected the API key or token (401)"), (403, "refused the request (403)"),
     (500, "answered HTTP 500")],
)
def test_server_refuses(tmp_path, server, status, clause):
    stub = server(status)

    done, lines = _pytest(tmp_path, endpoint=stub.url, api_key=KEY, project="EverGreen")

    assert done.returncode == 0 and "2 passed" in done.stdout
    assert lines == [
        f"testlookup: reporting OFF: the server at {stub.url} {clause}. The tests run as normal.",
        f"testlookup: no results sent: the server at {stub.url} {clause}. "
        "The test run itself was not affected.",
    ]


def test_quiet_run_keeps_one_closing_line(tmp_path):
    done, lines = _pytest(tmp_path, "-q", endpoint="http://127.0.0.1:9", api_key=KEY)

    assert done.returncode == 0
    assert lines == ["testlookup: reporting OFF: TESTLOOKUP_PROJECT is not set"]
    assert "2 passed" in done.stdout.rstrip().splitlines()[-1]


def test_a_misspelt_variable_is_named(tmp_path):
    done, lines = _pytest(tmp_path, endpoint="http://127.0.0.1:9", project="EverGreen", apikey=KEY)

    assert done.returncode == 0
    assert lines == [
        "testlookup: reporting OFF: TESTLOOKUP_API_KEY is not set",
        "testlookup: unknown setting TESTLOOKUP_APIKEY (did you mean TESTLOOKUP_API_KEY?)",
    ]


@pytest.mark.parametrize("how", ["flag", "env", "ini"])
def test_strict_makes_pytest_exit_non_zero(tmp_path, how):
    url = _closed_port_url()
    args = ["--testlookup-strict"] if how == "flag" else []
    extra = {"strict": "1"} if how == "env" else {}
    ini = "testlookup_strict = true" if how == "ini" else ""

    done, lines = _pytest(tmp_path, *args, ini=ini, endpoint=url, api_key=KEY, project="P", **extra)

    assert done.returncode == 1, done.stdout
    assert "2 passed" in done.stdout
    assert lines[-1] == (
        f"testlookup: no results sent: the server at {url} is unreachable. "
        "Strict mode is on, so pytest exits with status 1."
    )


def test_strict_leaves_a_reported_run_and_an_unconfigured_one_alone(tmp_path, server):
    stub = server()

    reported, _ = _pytest(tmp_path, "--testlookup-strict", endpoint=stub.url, api_key=KEY, project="P")
    unconfigured, lines = _pytest(tmp_path, ini="testlookup_strict = true")

    assert reported.returncode == 0 and stub.results == 2
    assert unconfigured.returncode == 0 and lines == []
