"""A refused upload reads as a conflict to the script that publishes shadow evidence.

``scripts/release/factory_shadow.py`` and the release journeys know a 409 only by
the text the CLI prints. The CLI stopped printing ``Server error (409)`` and
nothing here failed: the script's own tests feed it text written by hand. The
nightly release run found it. This runs the real command against the API's own
sentences.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "release"))
import factory_shadow as shadow  # noqa: E402

RECEIPTS = (REPO / "backend/app/services/upload_receipts.py").read_text(encoding="utf-8")
INGEST = (REPO / "backend/app/routers/ingest.py").read_text(encoding="utf-8")


def raised(name: str) -> str:
    """The one sentence the upload receipts raise ``name`` with."""
    (sentence,) = set(re.findall(rf'raise {name}\("([^"]+)"\)', RECEIPTS))
    return sentence


def deleted_build() -> str:
    """The answer to a build whose run was deleted, as the ingest route words it."""
    first, second = re.search(
        r'f"\{label\} (was deleted [^"]+)"\s+"([^"]+)"', INGEST
    ).groups()
    return f"Build '7' {first}{second}"


@pytest.fixture
def refusing_api():
    """A server that answers every upload with one status and detail."""
    answer: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps({"detail": answer["detail"]}).encode()
            self.send_response(answer["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", answer
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("status", "detail", "reason"),
    [
        pytest.param(409, raised("UploadIdentityConflict"), "UPLOAD_CONFLICT", id="changed-content"),
        pytest.param(409, deleted_build(), "UPLOAD_CONFLICT", id="deleted-build"),
        pytest.param(409, raised("UploadProjectUnavailable"), "UPLOAD_CONFLICT", id="project-unavailable"),
        pytest.param(422, "Idempotency-Key is too long", "UPLOAD_UNCONFIRMED", id="not-a-conflict"),
    ],
)
def test_the_shadow_script_names_the_refusal_the_cli_prints(refusing_api, tmp_path, status, detail, reason):
    url, answer = refusing_api
    answer.update(status=status, detail=detail)
    report = tmp_path / "report.xml"
    report.write_text(
        '<testsuite name="s" tests="1"><testcase classname="a" name="b"/></testsuite>', encoding="utf-8"
    )
    environment = {
        **{name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "WINDIR") if name in os.environ},
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "APPDATA": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path),
        "PYTHONPATH": str(REPO / "cli"),
        "PYTHONUTF8": "1",
        "TESTLOOKUP_URL": url,
        "TESTLOOKUP_API_KEY": "placeholder",
    }
    command = [
        sys.executable, "-c", "from testlookup_cli.app import app; app()",
        "upload", "file", str(report), "--project", "11111111-1111-4111-8111-111111111111",
        "--build", "7", "--format", "junit", "--idempotency-key", "one-delivery",
        "--no-ai", "--no-run-context", "--no-commit-range", "--output", "json",
    ]
    with pytest.raises(shadow.InputError, match=f"^{reason}$"):
        shadow.receipt_from_cli(command, environment, tmp_path)


def test_the_journeys_look_for_the_sentence_the_api_sends():
    assert shadow.CHANGED_UPLOAD == raised("UploadIdentityConflict")
