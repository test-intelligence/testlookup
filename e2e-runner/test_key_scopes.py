"""The API keys the release harness mints may make the requests their holders make.

A scoped API key needs ``project:read`` or ``project:admin`` for an ordinary GET
or HEAD (docs/api/README.md, "API key scopes"). The harness still minted a
``project:write`` key and a ``stream:write`` key for clients that also read, so
TL-GATE-004 and TL-SPINE-001 failed on every build with that rule (hosted run
50459937944, three campaigns of three). The monitored profile's signal gate read
with a key that had no read scope either.

Each test below runs the journey's own CLI commands, or the signal gate, against
a stand-in for the API. The stand-in applies the documented rule to the scopes
the harness asks for, which are read from the harness sources. It is this
file's reading of the rule and not the product: the hosted release run is the
proof on a real build. The product's side is checked at pull-request time by
``backend/tests/regression/test_release_harness_keys_pass_the_scope_rule.py``,
which runs the same scope lists through the routes' own dependencies.
"""
from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit
import uuid

import pytest

import monitored_signal_seed as seed

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "e2e-runner"
PROJECT, RELEASE, RUN, TASK, FAILURE = (str(uuid.uuid4()) for _ in range(5))
RELEASE_NAME = "key-scope-release"

READ_SCOPES = {"project:read", "project:admin"}
WRITE_SCOPES = {"project:write", "project:admin"}
#: The two status reads an ingestion key may make without a read scope.
STATUS_POLL = re.compile(r"/api/v1/(ingest/uploads|stream/sessions)/[^/]+")
#: A release decision is a QA lead's: a scoped key needs project:admin.
DECISION = re.compile(r"/api/v1/releases/[^/]+/gate/evaluate")


def refusal(scopes, method, path):
    """The scope a project-bound key holding ``scopes`` lacks for this request, or None.

    Covers the requests the harness makes. A key with no scopes is a legacy key
    with full access, and routes outside ``/api/v1/`` take no key.
    """
    held = set(scopes)
    if not held or not path.startswith("/api/v1/"):
        return None
    if method in ("GET", "HEAD"):
        polls_own_work = STATUS_POLL.fullmatch(path) and held & {"project:write", "stream:write"}
        return None if held & READ_SCOPES or polls_own_work else "project:read"
    if DECISION.fullmatch(path):
        return None if "project:admin" in held else "project:admin"
    return None if held & WRITE_SCOPES else "project:write"


def harness_constant(relative, name):
    """A literal assigned at module level in a harness source file, read without importing it."""
    tree = ast.parse((HARNESS / relative).read_text(encoding="utf-8"))
    [value] = [
        node.value for node in tree.body
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == [name]
    ]
    return ast.literal_eval(value)


def answer(method, path, query):
    """What the stand-in returns for a request its key may make."""
    if path == "/api/v1/releases":
        return 200, {"items": [{"id": RELEASE, "name": RELEASE_NAME, "project_id": PROJECT}]}
    if path == f"/api/v1/releases/{RELEASE}/gate/evidence":
        return 200, {"status": "never_evaluated", "decision": None}
    if path == f"/api/v1/releases/{RELEASE}/gate":
        return 200, {"verdict": "GO", "decided_at": "2026-12-19T00:00:00Z"}
    if path == f"/api/v1/runs/{RUN}":
        return 200, {
            "id": RUN, "project_id": PROJECT, "status": "FAILED", "ingestion_source": "file",
            "total_tests": 5, "failed_tests": 1, "broken_tests": 0,
        }
    if path == f"/api/v1/runs/{RUN}/tests":
        failed = query.get("status") == ["FAILED"]
        row = {"id": FAILURE, "test_name": "payment_declined", "class_name": "Checkout",
               "suite_name": "release-decisions", "status": "FAILED"}
        return 200, {"items": [row] if failed else [], "pages": 1}
    if path == f"/api/v1/projects/{PROJECT}/quarantine/manifest":
        return 200, {"project_id": PROJECT, "entries": []}
    if (method, path) == ("POST", "/api/v1/ingest/file"):
        return 202, {"task_id": TASK, "run_id": RUN, "state": "pending"}
    if path == f"/api/v1/ingest/uploads/{TASK}":
        return 200, {"task_id": TASK, "run_id": RUN, "state": "succeeded"}
    return 404, {"detail": "The stand-in has no such route"}


class StandIn(BaseHTTPRequestHandler):
    def reply(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        target = urlsplit(self.path)
        missing = refusal(self.server.scopes, self.command, target.path)
        self.server.seen.append((self.command, target.path, missing))
        if self.headers.get("X-API-Key") != self.server.key:
            status, body = 401, {"detail": "Invalid API key"}
        elif missing:
            status, body = 403, {"detail": f"This API key's scopes do not include '{missing}'"}
        else:
            status, body = answer(self.command, target.path, parse_qs(target.query))
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = reply

    def log_message(self, *_args):
        return None


@pytest.fixture
def cli(tmp_path):
    """Run the CLI from this checkout as a key holding the given scopes.

    Returns ``(exit code, stdout, stderr, requests)``. Each request is
    ``(method, path, missing scope or None)`` as the stand-in judged it.
    """
    servers = []

    def run(scopes, *arguments):
        server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        server.scopes, server.key, server.seen = scopes, "synthetic-" + uuid.uuid4().hex, []
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        profile = "key-scope-" + uuid.uuid4().hex[:12]
        environment = {
            **os.environ,
            "TESTLOOKUP_URL": f"http://127.0.0.1:{server.server_port}",
            "TESTLOOKUP_API_KEY": server.key,
            "PYTHONPATH": str(ROOT / "cli"),
            "PYTHONUTF8": "1",
            "XDG_CONFIG_HOME": str(tmp_path),
            "NO_PROXY": "127.0.0.1",
        }
        for name in ("GITHUB_ACTIONS", "GITLAB_CI", "JENKINS_URL", "TESTLOOKUP_PROFILE"):
            environment.pop(name, None)
        # The profile name is new, so the CLI takes its server and key from the environment.
        done = subprocess.run(
            [sys.executable, "-m", "testlookup_cli.app", *arguments, "--profile", profile],
            env=environment, cwd=tmp_path, capture_output=True, timeout=120,
        )
        return done.returncode, done.stdout, done.stderr, server.seen

    yield run
    for server in servers:
        server.shutdown()
        server.server_close()


RELEASE_ARGUMENTS = (RELEASE_NAME, "--project", PROJECT)
EVIDENCE = ("release", "evidence", *RELEASE_ARGUMENTS, "--commit", "5e16" * 10,
            "--environment", "ci", "--suite", "pytest", "--max-age-hours", "24")
GATE = ("release", "gate", *RELEASE_ARGUMENTS, "--json")
VERDICT = ("ci-verdict", "--run", RUN, "--output", "json")


def test_the_release_journey_key_reads_what_the_cli_reads_and_cannot_decide(cli):
    """TL-GATE-004: the upload key reads the evidence and the verdict, and is refused the decision."""
    scopes = harness_constant("live/test_cli_uploads.py", "RELEASE_KEY_SCOPES")

    code, printed, _, requests = cli(scopes, *EVIDENCE)
    assert (code, json.loads(printed)["status"]) == (0, "never_evaluated")
    assert [request[:2] for request in requests] == [
        ("GET", "/api/v1/releases"), ("GET", f"/api/v1/releases/{RELEASE}/gate/evidence"),
    ]

    code, printed, _, requests = cli(scopes, *GATE)
    assert (code, json.loads(printed)["gate"]["verdict"]) == (0, "GO")
    assert requests[-1][:2] == ("GET", f"/api/v1/releases/{RELEASE}/gate")

    code, _, errors, requests = cli(scopes, *GATE, "--evaluate")
    assert code == 2 and b"Permission denied" in errors
    assert requests[-1] == ("POST", f"/api/v1/releases/{RELEASE}/gate/evaluate", "project:admin")
    assert "project:admin" not in scopes


def test_the_spine_key_reads_the_verdict_of_its_run(cli):
    """TL-SPINE-001: ``ci-verdict --run`` reads the run, its failures and the quarantine manifest."""
    scopes = harness_constant("live/test_release_decisions.py", "VERDICT_KEY_SCOPES")

    code, printed, _, requests = cli(scopes, *VERDICT)

    assert code == 1, "One real failure must fail the CI step"
    result = json.loads(printed)
    assert result["counts"] == {"real_failures": 1, "quarantined_failures": 0, "total_failures": 1}
    assert result["real_failures"][0]["id"] == FAILURE
    assert {request[:2] for request in requests} == {
        ("GET", f"/api/v1/runs/{RUN}"), ("GET", f"/api/v1/runs/{RUN}/tests"),
        ("GET", f"/api/v1/projects/{PROJECT}/quarantine/manifest"),
    }
    assert all(missing is None for *_, missing in requests)


def requests_sent_as(relative, client):
    """Each ``<client>.<method>(<first argument>)`` a harness journey writes, as written."""
    tree = ast.parse((HARNESS / relative).read_text(encoding="utf-8"))
    return sorted({
        (node.func.attr, ast.unparse(node.args[0]))
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and getattr(node.func.value, "id", None) == client and node.args
    })


def test_the_paused_upload_journey_keys_send_a_report_and_follow_its_receipt():
    """TL-CLI-007: a key posts the report, reads that upload's receipt and asks to resume it.

    Both of the journey's keys hold this one scope, and neither makes an
    ordinary read: the reads of the stored run are made by people on a session.
    """
    journey = "live/test_upload_paused_other_readers.py"
    scopes = harness_constant(journey, "SCOPES")

    assert scopes == ["project:write"]
    assert requests_sent_as(journey, "writer") == [
        ("get", "receipt"), ("post", "'ingest/file'"), ("post", "resume"),
    ]
    assert refusal(scopes, "POST", "/api/v1/ingest/file") is None
    assert refusal(scopes, "GET", f"/api/v1/ingest/uploads/{TASK}") is None
    # The key could not make an ordinary read, which is why the journey makes none with it.
    assert refusal(scopes, "GET", f"/api/v1/runs/{RUN}") == "project:read"


def test_the_stored_records_journey_key_uploads_a_build_and_reads_its_run():
    """TL-TCM-010: the pipeline's key posts one report, follows its receipt and reads the run back.

    The journey hands the key's client to the release journeys' upload
    helper, which makes those reads. After the key is revoked the journey
    sends one more upload and one more read with it, and both must answer 401.
    """
    journey = "live/test_unchanged_records_after_pause.py"
    scopes = harness_constant(journey, "PIPELINE_KEY_SCOPES")

    assert sorted(scopes) == ["project:read", "project:write"]
    assert requests_sent_as(journey, "pipeline") == [
        ("get", "f'runs/{release_run}/tests'"), ("post", "'ingest/file'"),
    ]
    for method, path in (
        ("POST", "/api/v1/ingest/file"),
        ("GET", f"/api/v1/ingest/uploads/{TASK}"),
        ("GET", f"/api/v1/runs/{RUN}"),
        ("GET", f"/api/v1/runs/{RUN}/tests"),
    ):
        assert refusal(scopes, method, path) is None, (method, path)
    # Recording the release decision is the lead's: this key could not.
    assert refusal(scopes, "POST", f"/api/v1/releases/{RELEASE}/gate/evaluate") == "project:admin"


def test_the_caller_journey_keys_list_the_tests_of_a_run(cli):
    """TL-ROLE-003: a person's key and an AI agent's key hold these scopes and list a run's tests.

    The journey's other requests with these keys are a read of triage
    evidence, a stream and an upload, which it sends itself. The read needs
    ``project:read`` like the list. A stream needs ``stream:write`` and the
    upload takes it too, which is the product's rule for the routes that
    receive results and not the one this file's stand-in holds: the backend's
    ``test_pilot_route_authorization_record_postgres.py`` asks those routes
    with keys of each scope.
    """
    scopes = harness_constant("live/test_who_may_call_pilot_routes.py", "SCOPES")

    code, printed, _, requests = cli(scopes, "tests", "list", RUN, "--output", "json")

    assert (code, json.loads(printed)) == (0, [])
    assert requests == [("GET", f"/api/v1/runs/{RUN}/tests", None)]
    assert refusal(scopes, "GET", f"/api/v1/analyze/{FAILURE}/triage-evidence") is None
    assert sorted(scopes) == ["project:read", "stream:write"]


@pytest.mark.parametrize(("scopes", "command", "exit_code"), [
    (["project:write"], EVIDENCE, 4),
    (["project:write"], GATE, 2),
    (["stream:write"], VERDICT, 2),
])
def test_the_keys_the_harness_used_to_mint_are_refused_their_first_read(cli, scopes, command, exit_code):
    """The hosted failure: a key with only a write scope cannot make the CLI's reads."""
    code, _, errors, requests = cli(scopes, *command)

    assert code == exit_code and b"Permission denied" in errors
    assert requests[0][0] == "GET" and requests[0][2] == "project:read"


def test_the_upload_key_needs_no_read_scope_to_upload_and_wait(cli, tmp_path):
    """The other CLI journeys keep ``project:write`` alone: an upload polls only its own receipt."""
    scopes = harness_constant("live/test_cli_uploads.py", "UPLOAD_KEY_SCOPES")
    assert not set(scopes) & READ_SCOPES
    report = tmp_path / "report.xml"
    report.write_text('<testsuite name="s" tests="1"><testcase name="t"/></testsuite>', encoding="utf-8")

    code, printed, _, requests = cli(
        scopes, "upload", "file", str(report), "--project", PROJECT, "--build", "key-scope",
        "--format", "junit", "--wait", "--wait-timeout", "30", "--no-ai", "--no-run-context",
        "--no-commit-range", "--output", "json",
    )

    assert code == 0 and json.loads(printed)["state"] == "succeeded"
    assert requests == [
        ("POST", "/api/v1/ingest/file", None), ("GET", f"/api/v1/ingest/uploads/{TASK}", None),
    ]


def test_the_monitored_key_may_make_every_request_of_the_signal_gate():
    """The seeded key covers the API requests of a passing signal gate run."""
    path = ROOT / "scripts" / "monitoring" / "tests" / "test_release_signal_gate.py"
    spec = importlib.util.spec_from_file_location("signal_gate_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    gate, http = fixture.runner()

    assert gate.run()["status"] == "passed"

    requests = {(method, urlsplit(path).path) for method, base, path, *_ in http.calls if base == "http://api.invalid"}
    reads = {path for method, path in requests if method == "GET" and path.startswith("/api/v1/")}
    assert reads == {
        f"/api/v1/projects/{fixture.PROJECT}", f"/api/v1/runs/{http.run_id}",
        f"/api/v1/runs/{http.run_id}/downstream-status",
    }
    assert ("POST", "/api/v1/ingest") in requests
    assert {request: refusal(seed.SCOPES, *request) for request in requests} == dict.fromkeys(requests)
    # No more than the gate uses: it uploads and reads, and decides nothing.
    assert set(seed.SCOPES) == {"project:write", "stream:write", "project:read"}


def minted_scopes():
    """Every ``"scopes"`` value a harness file sends, as written, by file."""
    found = {}
    for source in sorted([*HARNESS.rglob("*.py"), *(ROOT / "frontend" / "tests" / "release").rglob("*.*")]):
        relative = source.relative_to(ROOT).as_posix()
        offline_test = source.name.startswith("test_") and source.parent == HARNESS
        if offline_test or "node_modules" in relative:
            continue
        text = source.read_text(encoding="utf-8", errors="replace")
        if source.suffix != ".py":
            assert "scopes" not in text, f"{relative} now mentions scopes: check any key it mints and list it here"
            continue
        values = [
            ast.unparse(value)
            for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Dict)
            for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant) and key.value == "scopes"
        ]
        if values:
            found[relative] = values
    return found


def test_every_scoped_key_the_harness_mints_is_accounted_for():
    """A new or changed scoped key fails here until its reads are checked against the rule.

    List a new key in the backend test named at the top of this file as well:
    that one checks it against the product.

    ``scopes`` in the CLI journeys is ``UPLOAD_KEY_SCOPES`` or ``RELEASE_KEY_SCOPES``.
    The ``project:write`` key beside them posts uploads and makes one GET after
    its revocation, which must answer 401. The factory shadow publishes with its
    ``project:write`` key and reads back with its ``project:read`` key. The
    paused-upload journey mints two keys from one ``SCOPES`` list, and the
    stored-records journey mints one from ``PIPELINE_KEY_SCOPES``. The
    caller journey sends ``SCOPES`` three times: for a person's key, for an AI
    agent's key that is refused because the agent holds no ingest grant yet,
    and for the agent's key once it does.
    """
    assert minted_scopes() == {
        "e2e-runner/live/test_cli_uploads.py": ["scopes", "['project:write']"],
        "e2e-runner/live/test_factory_shadow.py": ["[scope]"],
        "e2e-runner/live/test_release_decisions.py": ["VERDICT_KEY_SCOPES"],
        "e2e-runner/live/test_unchanged_records_after_pause.py": ["PIPELINE_KEY_SCOPES"],
        "e2e-runner/live/test_upload_paused_other_readers.py": ["SCOPES"],
        "e2e-runner/live/test_who_may_call_pilot_routes.py": ["SCOPES", "SCOPES", "SCOPES"],
        "e2e-runner/monitored_signal_seed.py": ["scopes"],
    }
    loop = 'for scope in ("project:write", "project:read"):'
    assert loop in (HARNESS / "live" / "test_factory_shadow.py").read_text(encoding="utf-8")
