"""Upload real framework output using the installed TestLookup command."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "release"))
from conftest import connecting_transport
from factory_shadow import CHANGED_UPLOAD

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
# Terminal styling a console may add to a line; the CLI's text is matched without it.
STYLING = re.compile(r"\x1b\[[0-9;]*m")
PYTHON_CASES = {
    "test_report_pass": "PASSED",
    "test_report_failure": "FAILED",
    "test_report_skipped": "SKIPPED",
}
LOWER_CASES = {"passes": "PASSED", "fails": "FAILED", "skips": "SKIPPED"}
UPPER_CASES = {"Passes": "PASSED", "Fails": "FAILED", "Skips": "SKIPPED"}
ROBOT_CASES = {
    "Producer observed pass": "PASSED",
    "Producer observed failure": "FAILED",
    "Producer observed skip": "SKIPPED",
}
# Expected names and outcomes come from the test programs under fixtures/native/producers.
REPORTS = {
    "junit": ("pytest-junit.xml", PYTHON_CASES),
    "pytest": ("pytest-report.json", PYTHON_CASES),
    "robot": ("robot.xml", ROBOT_CASES),
    "testng": ("native/testng.xml", LOWER_CASES),
    "nunit": ("native/nunit.xml", UPPER_CASES),
    "trx": ("native/report.trx", UPPER_CASES),
    "xunit": ("native/xunit.xml", UPPER_CASES),
    "playwright": ("native/playwright.json", LOWER_CASES),
    "cypress": ("native/cypress.json", LOWER_CASES),
    "cucumber": ("native/cucumber.json", UPPER_CASES),
    "allure": (
        "native/allure-results",
        {"test_report_broken": "BROKEN"},
    ),
}
# A scoped key needs project:read for an ordinary GET (docs/api/README.md, "API
# key scopes"). project:write alone uploads and polls its own upload receipt.
UPLOAD_KEY_SCOPES = ["project:write"]
# The release journey's upload key also reads the release's evidence and standing
# verdict through the CLI, so it is issued as the API guide says to reissue a key
# that uploads and reads. It still cannot record a decision.
RELEASE_KEY_SCOPES = ["project:write", "project:read"]


def plain(stream):
    """What the CLI wrote to a stream, without styling and without white space (it wraps a long line)."""
    return "".join(STYLING.sub("", stream.decode("utf-8", "replace")).split())


def cli_with_project_key(project, role_client, tmp_path, scopes, label=""):
    """Yield a runner for the installed CLI, signed in with a disposable key holding ``scopes``.

    ``label`` tells a second key of one journey from its first. The runner's
    ``revoke()`` revokes its key before the journey ends.
    """
    executable = Path(sys.executable).with_name(
        "testlookup.exe" if os.name == "nt" else "testlookup"
    )
    if not executable.is_file():
        pytest.fail(
            "BLOCKED: install the release CLI in the runner environment", pytrace=False
        )
    owner, project_id, name = project
    admin, _ = role_client("ADMIN")
    identity = owner.get("auth/me")
    assert identity.status_code == 200
    created = admin.post(
        "keys",
        json={
            "name": name + label,
            "project_id": project_id,
            "target_user_id": identity.json()["id"],
            "expires_days": 1,
            "scopes": scopes,
        },
    )
    assert created.status_code == 201, (
        f"Create disposable upload key: HTTP {created.status_code}"
    )
    key = created.json()

    def invoke(
        arguments, *, ci_environment=None, conflict=False,
        command=("upload", "file"), exit_code=0, refusal=None, url=None, outcome=False,
    ):
        """Run one CLI command as the project's upload key and return its JSON output.

        ``exit_code`` is the code the command must exit with. ``refusal`` is the
        text a refused command must print on its error stream; nothing is
        parsed from its output then.

        ``url`` sends the command to another address than the API's own (a
        forwarder in front of it). ``outcome`` returns what happened without
        judging it: the exit code, the output stream, and the error stream
        without white space (the CLI wraps a long line).
        """
        child_environment = {
            **os.environ,
            "TESTLOOKUP_URL": url or os.environ["TL_API"],
            "TESTLOOKUP_API_KEY": key["raw_key"],
            "XDG_CONFIG_HOME": str(tmp_path),
            "PYTHONUTF8": "1",
        }
        if ci_environment is not None:
            # The release runner may itself be in GitHub Actions.
            for name in ("GITHUB_ACTIONS", "GITLAB_CI"):
                child_environment.pop(name, None)
            for name in tuple(child_environment):
                if not name.startswith("TESTLOOKUP_CI_"):
                    continue
                child_environment.pop(name)
            child_environment.update(ci_environment)
        result = subprocess.run(
            [str(executable), *command, *arguments],
            env=child_environment,
            cwd=tmp_path,
            capture_output=True,
            timeout=180,
        )
        # Never include raw subprocess output or the API key in release evidence.
        observed = result.returncode
        if outcome:
            return observed, result.stdout, plain(result.stderr)
        if conflict:
            has_conflict = "".join(CHANGED_UPLOAD.split()) in plain(result.stderr)
            assert observed == 1 and has_conflict, "Changed replay intent must be refused as a conflict"
            return None
        label = " ".join(command)
        # Name a refusal of the key, and nothing else the CLI printed.
        denied = " after 'Permission denied'" if b"Permission denied" in result.stderr else ""
        assert observed == exit_code, (
            f"CLI {label} exited {observed}, expected {exit_code}{denied}"
        )
        if refusal is not None:
            assert refusal.encode() in result.stderr, f"CLI {label} did not report: {refusal}"
            return None
        return json.loads(result.stdout)

    revoked = []

    def revoke():
        # The request is made first: an assert must not be the only thing that sends it.
        answer = admin.delete("keys/" + key["id"])
        assert answer.status_code == 204
        revoked.append(key["id"])

    invoke.revoke = revoke
    try:
        yield invoke
    finally:
        if not revoked:
            answer = admin.delete("keys/" + key["id"])
            assert answer.status_code == 204


@pytest.fixture
def run_upload(project, role_client, tmp_path):
    """The installed CLI as a key that only uploads."""
    yield from cli_with_project_key(project, role_client, tmp_path, UPLOAD_KEY_SCOPES)


@pytest.fixture
def run_release_cli(project, role_client, tmp_path):
    """The installed CLI as an upload key that may also read its project."""
    yield from cli_with_project_key(project, role_client, tmp_path, RELEASE_KEY_SCOPES)


@pytest.mark.parametrize("fmt", REPORTS)
def test_cli_upload_native(project, run_upload, fmt):
    client, project_id, build = project
    filename, expected = REPORTS[fmt]
    source = FIXTURES / filename
    if fmt == "allure":
        # allure-pytest generates a new UUID filename each time fixtures are regenerated.
        [source] = [
            record
            for record in sorted(source.glob("*-result.json"))
            if json.loads(record.read_bytes())["name"] == "test_report_broken"
        ]
    if fmt == "junit":
        from testlookup_cli.commands.upload import SUPPORTED_UPLOAD_FORMATS

        assert set(SUPPORTED_UPLOAD_FORMATS) - {"auto"} == set(REPORTS)
    receipt = run_upload(
        [
            str(source),
            "--project",
            project_id,
            "--build",
            build,
            "--format",
            fmt,
            "--wait",
            "--wait-timeout",
            "90",
            "--no-ai",
            "--no-run-context",
            "--no-commit-range",
            "--profile",
            build,
            "--output",
            "json",
        ],
    )
    assert receipt["state"] == "succeeded" and receipt["task_id"] and receipt["run_id"]
    run_id = receipt["run_id"]
    persisted = client.get("runs/" + run_id)
    assert persisted.status_code == 200
    run = persisted.json()
    assert (run["id"], run["project_id"], run["build_number"], run["total_tests"]) == (
        run_id,
        project_id,
        build,
        len(expected),
    )
    counts = Counter(expected.values())
    for status in ("PASSED", "FAILED", "BROKEN", "SKIPPED"):
        assert run[status.lower() + "_tests"] == counts[status]
    cases = client.get(f"runs/{run_id}/tests")
    assert cases.status_code == 200
    rows = cases.json()
    assert rows["total"] == len(expected)
    assert sorted(
        (row["test_name"], row["status"], row["test_run_id"]) for row in rows["items"]
    ) == sorted((name, status, run_id) for name, status in expected.items())



def test_jenkins_upload_receipt_replay(project, run_upload, tmp_path):
    """A failed upstream suite can ingest successfully and replay to one run."""
    client, project_id, build = project
    report = tmp_path / "jenkins-results.xml"
    upstream = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", str(FIXTURES / "producer.py"),
            f"--junitxml={report}",
        ],
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""},
        cwd=tmp_path,
        capture_output=True,
        timeout=60,
    )
    assert upstream.returncode == 1 and report.is_file()

    environment = {
        "JENKINS_URL": "https://jenkins.example.test/",
        "BUILD_URL": f"https://jenkins.example.test/job/pilot/{build}/",
        "GIT_URL": "https://git.example.test/pilot/checkout.git",
    }
    arguments = [
        str(report), "--project", project_id, "--build", build,
        "--commit", "a" * 40, "--environment", "pilot",
        "--format", "junit", "--no-ai", "--no-commit-range", "--no-run-context",
        "--wait", "--wait-timeout", "90", "--profile", build, "--output", "json",
        "--idempotency-key", f"jenkins:{project_id}:{build}",
    ]
    original = run_upload(arguments, ci_environment=environment)
    replay = run_upload(arguments, ci_environment=environment)
    assert original["state"] == replay["state"] == "succeeded"
    assert replay["task_id"] == original["task_id"]
    assert replay["run_id"] == original["run_id"]
    changed = arguments.copy()
    changed[changed.index("--commit") + 1] = "b" * 40
    run_upload(changed, ci_environment=environment, conflict=True)

    run_response = client.get(f'runs/{original["run_id"]}')
    assert run_response.status_code == 200
    run = run_response.json()
    assert run["project_id"] == project_id and run["build_number"] == build
    assert run["commit_hash"] == "a" * 40 and run["environment"] == "pilot"
    assert run["ci_provider"] == "jenkins" and run["ci_repo"] == "pilot/checkout"
    assert run["ci_run_url"] == environment["BUILD_URL"]
    assert (
        run["total_tests"], run["passed_tests"], run["failed_tests"], run["skipped_tests"],
    ) == (3, 1, 1, 1)
    listed = client.get("runs", params={"project_id": project_id})
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["items"]] == [original["run_id"]]


# The release gate gives no verdict on fewer than five exercised tests.
CHAIN_CASES = ("cart_total", "cart_tax", "address_valid", "address_invalid", "payment_declined")
CHAIN_COMMIT = "5e16" * 10
# pytest names the one suite of its JUnit report "pytest".
CHAIN_SUITE = "pytest"


def produce(directory, label, failing=None):
    """Run a synthetic upstream suite and count its report without TestLookup.

    Returns the JUnit report, the producer's exit code and (tests, passed, failed)
    as counted from the report file itself.
    """
    module = directory / f"test_{label}.py"
    module.write_text(
        "".join(f"def test_{case}():\n    assert {case != failing}\n\n\n" for case in CHAIN_CASES),
        encoding="utf-8",
    )
    report = directory / f"{label}.xml"
    upstream = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(module), f"--junitxml={report}"],
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""},
        cwd=directory,
        capture_output=True,
        timeout=60,
    )
    assert report.is_file()
    cases = list(ET.parse(report).getroot().iter("testcase"))
    failed = sum(case.find("failure") is not None for case in cases)
    return report, upstream.returncode, (len(cases), len(cases) - failed, failed)


def test_jenkins_receipt_to_release_evidence(project, run_release_cli, tmp_path):
    """One Jenkins upload is followed from its receipt to the release's advisory evidence."""
    from test_release_decisions import create_release, evaluate, response

    owner, project_id, name = project
    jenkins = {
        "JENKINS_URL": "https://jenkins.example.test/",
        "BUILD_URL": f"https://jenkins.example.test/job/pilot/{name}/",
        "GIT_URL": "https://git.example.test/pilot/checkout.git",
    }
    executed_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()

    def upload(report, build, release_name):
        return run_release_cli(
            [
                str(report), "--project", project_id, "--build", build,
                "--release", release_name, "--commit", CHAIN_COMMIT, "--environment", "ci",
                "--executed-at", executed_at, "--format", "junit", "--no-ai",
                "--no-commit-range", "--no-run-context", "--wait", "--wait-timeout", "90",
                "--profile", name, "--output", "json",
                "--idempotency-key", f"jenkins:{project_id}:{build}",
            ],
            ci_environment=jenkins,
        )

    def evidence(release, commit=CHAIN_COMMIT):
        """One build's evidence, read by the lead over REST and by the upload key through the CLI."""
        stored = response(
            owner, "GET", f"releases/{release['id']}/gate/evidence",
            params={
                "project_id": project_id, "commit": commit, "environment": "ci",
                "suite": [CHAIN_SUITE], "max_age_hours": 24,
            },
        )
        printed = run_release_cli(
            [
                release["name"], "--project", project_id, "--commit", commit,
                "--environment", "ci", "--suite", CHAIN_SUITE, "--max-age-hours", "24",
                "--profile", name,
            ],
            command=("release", "evidence"),
        )
        assert printed == stored, "The CLI and the API differ on the same stored decision"
        return stored

    def gate(release, exit_code):
        """The standing verdict as the CLI prints it, with the exit code a CI step would see."""
        return run_release_cli(
            [release["name"], "--project", project_id, "--json", "--profile", name],
            command=("release", "gate"),
            exit_code=exit_code,
        )["gate"]

    release = create_release(owner, project_id, name)
    standing_route = f"releases/{release['id']}/gate"

    # Never evaluated and a stored NOT_EVALUATED are different answers everywhere.
    never = evidence(release)
    assert never["status"] == "never_evaluated" and never["decision"] is None
    assert gate(release, 3) is None
    empty = evaluate(owner, release, "NOT_EVALUATED")
    unmeasured = evidence(release)
    assert unmeasured["status"] == "insufficient"
    assert unmeasured["decision"]["id"] == empty["decision_id"]
    assert unmeasured["decision"]["verdict"] == "NOT_EVALUATED"
    assert gate(release, 3)["verdict"] == "NOT_EVALUATED"

    # The receipt names the run that holds the report's own counts, commit and Jenkins context.
    report, producer_exit, counted = produce(tmp_path, "passing")
    assert (producer_exit, counted) == (0, (len(CHAIN_CASES), len(CHAIN_CASES), 0))
    receipt = upload(report, name + "-jenkins", name)
    assert receipt["state"] == "succeeded" and receipt["task_id"]
    run = response(owner, "GET", f"runs/{receipt['run_id']}")
    assert (run["id"], run["project_id"], run["build_number"]) == (
        receipt["run_id"], project_id, name + "-jenkins",
    )
    assert (run["commit_hash"], run["environment"], run["ci_provider"]) == (
        CHAIN_COMMIT, "ci", "jenkins",
    )
    assert run["ci_run_url"] == jenkins["BUILD_URL"]
    assert (run["total_tests"], run["passed_tests"], run["failed_tests"]) == counted

    # The key that uploads cannot record the release decision. The lead does.
    run_release_cli(
        [name, "--project", project_id, "--evaluate", "--json", "--profile", name],
        command=("release", "gate"),
        exit_code=2,
        refusal="Permission denied",
    )
    unchanged = response(owner, "GET", standing_route)
    assert (unchanged["verdict"], unchanged["decided_at"]) == (
        "NOT_EVALUATED", unmeasured["decision"]["decided_at"],
    )
    decision = evaluate(owner, release, "GO")
    observed = evidence(release)
    assert observed["status"] == "observed_match" and observed["issues"] == []
    assert observed["matching_run_ids"] == [receipt["run_id"]]
    assert observed["decision"]["id"] == decision["decision_id"]
    [suite] = observed["suites"]
    assert (suite["suite"], suite["status"]) == (CHAIN_SUITE, "observed")
    assert (suite["observations"], suite["skipped"]) == (counted[0], 0)
    assert gate(release, 0)["verdict"] == "GO"

    # Another commit is not this build, and reading decides nothing.
    other = evidence(release, commit="f" * 40)
    assert other["status"] == "review_required" and "commit_mismatch" in other["issues"]
    assert other["matching_run_ids"] == []
    assert evidence(release) == observed

    # A failing producer still uploads. Its exit code, the receipt and the verdict are separate facts.
    blocked = create_release(owner, project_id, name + "-blocked")
    failing_report, failing_exit, failing_counts = produce(
        tmp_path, "failing", failing=CHAIN_CASES[-1],
    )
    assert (failing_exit, failing_counts) == (1, (len(CHAIN_CASES), len(CHAIN_CASES) - 1, 1))
    failed_receipt = upload(failing_report, name + "-jenkins-failed", blocked["name"])
    assert failed_receipt["state"] == "succeeded"
    assert failed_receipt["run_id"] != receipt["run_id"]
    failed_run = response(owner, "GET", f"runs/{failed_receipt['run_id']}")
    assert (
        failed_run["total_tests"], failed_run["passed_tests"], failed_run["failed_tests"],
    ) == failing_counts
    blocked_decision = evaluate(owner, blocked, "NO_GO")
    blocked_evidence = evidence(blocked)
    assert blocked_evidence["status"] == "observed_match"
    assert blocked_evidence["matching_run_ids"] == [failed_receipt["run_id"]]
    assert blocked_evidence["decision"]["id"] == blocked_decision["decision_id"]
    assert blocked_evidence["decision"]["verdict"] == "NO_GO"
    assert blocked_evidence["suites"][0]["observations"] == failing_counts[0]
    assert gate(blocked, 1)["verdict"] == "NO_GO"

    # The first release still stands on the decision the lead recorded for it.
    standing = response(owner, "GET", standing_route)
    assert (standing["verdict"], standing["decided_at"]) == (
        "GO", observed["decision"]["decided_at"],
    )


def test_revoked_jenkins_writer_preserves_accepted_receipt(project, role_client):
    """Revoking one project writer stops new work while a held, pending upload settles later."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from worker_barrier import WorkerBarrier

    barrier = WorkerBarrier.from_environment()
    if barrier is None:
        pytest.fail("BLOCKED: the orchestrator's worker barrier is unavailable", pytrace=False)
    owner, project_id, build = project
    admin, _ = role_client("ADMIN")
    identity = owner.get("auth/me")
    assert identity.status_code == 200
    created = admin.post(
        "keys",
        json={
            "name": build,
            "project_id": project_id,
            "target_user_id": identity.json()["id"],
            "expires_days": 1,
            "scopes": ["project:write"],
        },
    )
    assert created.status_code == 201
    credentials = created.json()
    key_path = "keys/" + credentials["id"]
    revoked = False
    # The acknowledged hold freezes this run's ingestion worker, so the accepted
    # upload cannot leave ``pending`` until the acknowledged release.
    barrier.hold()
    try:
        with httpx.Client(
            base_url=owner.base_url, timeout=30, transport=connecting_transport()
        ) as writer:
            writer.headers["X-API-Key"] = credentials["raw_key"]
            report = ("pytest-junit.xml", (FIXTURES / "pytest-junit.xml").read_bytes())
            data = {
                "project_id": project_id, "build_number": build,
                "format": "junit", "run_ai": "false", "ci_provider": "jenkins",
            }
            # The private network's name service can be slow for a while after
            # any container joins or leaves it. The API then answers 503 with
            # the reserved task ID because it could not confirm the queue write
            # in time. The supported recovery is the same keyed request, which
            # never reserves a second upload.
            keyed = {"Idempotency-Key": uuid.uuid4().hex}
            unconfirmed = set()
            deadline = time.monotonic() + 30
            while True:
                accepted = writer.post("ingest/file", data=data, files={"file": report}, headers=keyed)
                if accepted.status_code == 202:
                    break
                assert accepted.status_code == 503, (accepted.status_code, accepted.text[:200])
                assert "queue confirmation is unavailable" in accepted.json()["detail"]
                unconfirmed.add(accepted.headers["X-Upload-Task-ID"])
                assert time.monotonic() < deadline, "The held upload was never accepted"
                time.sleep(1)
            task = accepted.json()
            assert unconfirmed <= {task["task_id"]}
            receipt_path = f'ingest/uploads/{task["task_id"]}'
            before = owner.get(receipt_path)
            assert before.status_code == 200
            pending = before.json()
            assert (pending["state"], pending["payload_state"]) == ("pending", "ready")
            assert (pending["task_id"], pending["run_id"]) == (task["task_id"], task["run_id"])

            revocation = admin.delete(key_path)
            assert revocation.status_code == 204
            revoked = True
            refused = writer.post(
                "ingest/file", data={**data, "build_number": build + "-paused"},
                files={"file": report},
            )
            assert refused.status_code == 401
            assert writer.get(receipt_path).status_code == 401
            # Still pending after the revocation: the pause interrupted real work.
            after = owner.get(receipt_path)
            assert after.status_code == 200 and after.json() == pending
    finally:
        barrier.release()
        if not revoked:
            cleanup = admin.delete(key_path)
            assert cleanup.status_code in (204, 404)

    deadline = time.monotonic() + 90
    while True:
        status = owner.get(receipt_path)
        assert status.status_code == 200
        receipt = status.json()
        if receipt["state"] == "succeeded":
            break
        assert receipt["state"] in {"pending", "parsing", "ingesting"}
        assert time.monotonic() < deadline, "Accepted upload did not settle within 90 seconds"
        time.sleep(1)
    assert (receipt["task_id"], receipt["run_id"]) == (task["task_id"], task["run_id"])
    assert receipt["accepted_at"] == pending["accepted_at"]
    runs = owner.get("runs", params={"project_id": project_id})
    assert runs.status_code == 200
    assert [(run["id"], run["total_tests"]) for run in runs.json()["items"]] == [
        (task["run_id"], 3)
    ]
    # A second look at the settled receipt starts nothing and names the same run.
    assert owner.get(receipt_path).json()["run_id"] == task["run_id"]
