"""Tests for the scope, advisory JSON and durable-readback boundaries."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import factory_shadow as shadow
import release_manifest


def write(path, value):
    path.write_bytes(json.dumps(value).encode())
    return shadow.digest(path.read_bytes())


@pytest.fixture
def campaign(tmp_path):
    paths = argparse.Namespace(
        **{
            key: tmp_path / key
            for key in (
                "candidate",
                "approval",
                "inventory",
                "manifest",
                "observed",
                "junit",
            )
        },
        image_lock=None,
    )
    report = b"""<testsuite name="factory" tests="2">
      <testcase name="private-case-a" classname="test_factory"/>
      <testcase name="private-case-b" classname="test_factory">
        <failure message="private diagnostic text"/>
      </testcase>
    </testsuite>"""
    paths.junit.write_bytes(report)
    scope = {
        "schema_version": 1,
        "repository": "test-intelligence/testlookup",
        "repository_id": 42,
        "event": "pr_merge",
        "head_sha": "1" * 40,
        "base_sha": "2" * 40,
        "tested_sha": "3" * 40,
        "pr_number": 716,
        "build_run_id": 10,
        "verifier_repository": "qa/hold-outs",
        "verifier_workflow_id": 11,
        "verifier_run_id": 21,
        "verifier_attempt": 1,
        "verifier_revision": "4" * 40,
        "environment": "shadow",
        "project_id": str(UUID(int=1)),
        "junit_sha256": shadow.digest(report),
    }
    requirements = {"private-case-a": "REQ-01", "private-case-b": "REQ-02"}
    inventory = {
        "schema_version": 1,
        "obligations": [
            {"scenario_id": case, "shard": "api", "trial": 1} for case in requirements
        ],
    }
    approval = {
        "schema_version": 1,
        **{
            field: scope[field]
            for field in (
                "repository_id",
                "project_id",
                "verifier_repository",
                "verifier_workflow_id",
                "verifier_revision",
                "environment",
            )
        },
        "approval_revision": "approval-1",
        "owner": "qa",
        "fixture_version": "fixtures-1",
        "inventory_sha256": write(paths.inventory, inventory),
        "shard": "api",
        "trial": 1,
        "requirements": requirements,
    }
    scope["approval_sha256"] = write(paths.approval, approval)
    images = {
        component: {"source_ref": f"example.test/{component}@sha256:{number * 64}"}
        for component, number in {"backend": "a", "frontend": "b", "mcp": "c"}.items()
    }
    scope["release_sha256"] = write(
        paths.manifest,
        {
            "schema_version": 1,
            "source_sha": scope["tested_sha"],
            "version": "0.1.0",
            "images": images,
        },
    )
    write(
        paths.observed,
        {
            "schema_version": 1,
            "source_sha": scope["tested_sha"],
            "manifest_sha256": scope["release_sha256"],
            "backend_digest": "sha256:" + "a" * 64,
            "verifier_run_id": scope["verifier_run_id"],
            "verifier_attempt": scope["verifier_attempt"],
        },
    )
    write(paths.candidate, scope)
    return paths, scope, approval


@pytest.mark.parametrize(
    "event,relation", [("push", "head"), ("pr_head", "head"), ("pr_merge", "merge")]
)
def test_accepts_only_the_selected_github_revision(campaign, event, relation):
    paths, scope, _ = campaign
    scope["event"] = event
    if relation == "head":
        scope["tested_sha"] = scope["head_sha"]
    if event == "push":
        scope.update(base_sha=None, pr_number=None)
    write(paths.candidate, scope)
    assert shadow.load_scope(paths.candidate) == scope
    scope["tested_sha"] = scope["base_sha"] or "f" * 40
    write(paths.candidate, scope)
    with pytest.raises(shadow.InputError, match="CANDIDATE_IDENTITY_INVALID"):
        shadow.load_scope(paths.candidate)


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("approval", "APPROVAL_DIGEST_MISMATCH"),
        ("manifest", "RELEASE_MANIFEST_DIGEST_MISMATCH"),
        ("inventory", "MANIFEST_DIGEST_MISMATCH"),
        ("junit", "JUNIT_DIGEST_MISMATCH"),
    ],
)
def test_modified_bytes_never_reach_the_publisher(campaign, monkeypatch, field, reason):
    paths, _, _ = campaign
    altered = getattr(paths, field)
    altered.write_bytes(altered.read_bytes() + b" ")
    monkeypatch.setattr(
        shadow, "publish_report", lambda *args: pytest.fail("unexpected upload")
    )
    with pytest.raises(shadow.InputError, match=reason):
        shadow.run_shadow(paths, "https://example.test", "publisher-key", "read-key")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("backend_digest", "sha256:" + "b" * 64, "RUNTIME_IDENTITY_MISMATCH"),
        ("manifest_sha256", "c" * 64, "RUNTIME_IDENTITY_MISMATCH"),
        ("source_sha", "b" * 40, "RUNTIME_IDENTITY_MISMATCH"),
    ],
)
def test_wrong_runtime_is_refused(campaign, field, value, reason):
    paths, scope, _ = campaign
    observed = json.loads(paths.observed.read_bytes())
    observed[field] = value
    write(paths.observed, observed)
    with pytest.raises(shadow.InputError, match=reason):
        shadow.verify_runtime(paths.manifest, paths.observed, scope)


BUMPED = {**release_manifest.EXPECTED_SOURCE_NAMES, "ollama": "ollama/ollama:99.0.0"}
BUMPED_LOCK = f"EXPECTED_SOURCE_NAMES = {BUMPED!r}\n"


@pytest.fixture
def bumped(campaign):
    """A candidate whose commit locks a newer service image than this checkout."""
    paths, scope, _ = campaign
    images = {
        component: {"source_ref": f"{name}@sha256:{index:064x}"}
        for index, (component, name) in enumerate(BUMPED.items(), start=1)
    }
    scope["release_sha256"] = write(
        paths.manifest,
        {
            "schema_version": 2,
            "source_sha": scope["tested_sha"],
            "version": "0.1.0",
            "images": images,
        },
    )
    observed = json.loads(paths.observed.read_bytes())
    observed.update(
        manifest_sha256=scope["release_sha256"],
        backend_digest=images["backend"]["source_ref"].rsplit("@", 1)[1],
    )
    write(paths.observed, observed)
    paths.image_lock = paths.manifest.with_name("image_lock")
    pin_lock(paths, scope, BUMPED_LOCK)
    return paths, scope


def pin_lock(paths, scope, source):
    """Supply a lock file and pin it as the trusted controller would."""
    paths.image_lock.write_bytes(source.encode())
    scope["image_lock_sha256"] = shadow.digest(paths.image_lock.read_bytes())
    write(paths.candidate, scope)


def verify(paths, scope):
    return shadow.verify_runtime(
        paths.manifest, paths.observed, scope, paths.image_lock
    )


def test_a_build_with_a_bumped_service_image_passes_with_its_own_lock(bumped):
    paths, scope = bumped
    assert shadow.load_scope(paths.candidate) == scope
    assert verify(paths, scope) == f"sha256:{1:064x}"


@pytest.mark.parametrize("names", ["another-revision", "none-supplied"])
def test_a_bumped_build_is_refused_under_the_wrong_names(bumped, names):
    paths, scope = bumped
    if names == "another-revision":
        own = Path(release_manifest.__file__).read_text(encoding="utf-8")
        pin_lock(paths, scope, own)
    else:
        paths.image_lock = None
        del scope["image_lock_sha256"]
    with pytest.raises(shadow.InputError, match="^RELEASE_MANIFEST_INVALID$"):
        verify(paths, scope)


def test_a_lock_does_not_relax_the_backend_identity(bumped):
    paths, scope = bumped
    observed = json.loads(paths.observed.read_bytes())
    write(paths.observed, {**observed, "backend_digest": "sha256:" + "f" * 64})
    with pytest.raises(shadow.InputError, match="^RUNTIME_IDENTITY_MISMATCH$"):
        verify(paths, scope)


@pytest.mark.parametrize("missing", ["file", "digest"])
def test_a_lock_and_its_digest_come_together(bumped, missing):
    paths, scope = bumped
    if missing == "file":
        paths.image_lock = None
    else:
        del scope["image_lock_sha256"]
    with pytest.raises(shadow.InputError, match="^IMAGE_LOCK_INCOMPLETE$"):
        verify(paths, scope)


def test_modified_lock_bytes_never_reach_the_publisher(bumped, monkeypatch):
    paths, _ = bumped
    paths.image_lock.write_bytes(paths.image_lock.read_bytes() + b"\n")
    monkeypatch.setattr(
        shadow, "publish_report", lambda *args: pytest.fail("unexpected upload")
    )
    with pytest.raises(shadow.InputError, match="^IMAGE_LOCK_DIGEST_MISMATCH$"):
        shadow.run_shadow(paths, "https://example.test", "publisher-key", "read-key")


@pytest.mark.parametrize(
    "source",
    [
        "",
        "not python (",
        "EXPECTED_SOURCE_NAMES = dict(backend='x')",
        "EXPECTED_SOURCE_NAMES = {'backend': 'x'}",
        "EXPECTED_SOURCE_NAMES = {[]: 'x'}",
        "EXPECTED_SOURCE_NAMES = " + "(" * 5000 + ")" * 5000,
    ],
    ids=["empty", "syntax", "call", "components", "unhashable", "nested"],
)
def test_an_unreadable_lock_is_refused(bumped, source):
    paths, scope = bumped
    pin_lock(paths, scope, source)
    with pytest.raises(shadow.InputError, match="^IMAGE_LOCK_INVALID$"):
        verify(paths, scope)


def test_the_lock_is_never_run(bumped, tmp_path):
    paths, scope = bumped
    marker = tmp_path / "ran"
    pin_lock(paths, scope, f"open({str(marker)!r}, 'w').close()\n{BUMPED_LOCK}")
    verify(paths, scope)
    assert not marker.exists()


@pytest.mark.parametrize("value", [None, "", "A" * 64, 1])
def test_a_lock_digest_must_be_a_digest(campaign, value):
    paths, scope, _ = campaign
    write(paths.candidate, {**scope, "image_lock_sha256": value})
    with pytest.raises(shadow.InputError, match="^CANDIDATE_IDENTITY_INVALID$"):
        shadow.load_scope(paths.candidate)


def test_an_unknown_candidate_field_is_still_refused(campaign):
    paths, scope, _ = campaign
    write(paths.candidate, {**scope, "image_lock": "a" * 64})
    with pytest.raises(shadow.InputError, match="^CANDIDATE_IDENTITY_INVALID$"):
        shadow.load_scope(paths.candidate)


@pytest.mark.skipif(os.name == "nt", reason="The composite step runs in Linux Bash")
@pytest.mark.parametrize(
    ("supplied", "reason"),
    [(True, "JUNIT_DIGEST_MISMATCH"), (False, "IMAGE_LOCK_INCOMPLETE")],
)
def test_the_action_passes_the_lock_to_the_publisher(
    bumped, tmp_path, supplied, reason
):
    """Run the action's own shell step.

    The report check follows the runtime check, so its refusal shows that the
    lock arrived and was accepted. An empty input must leave the flag out.
    """
    yaml = pytest.importorskip("yaml")
    paths, _ = bumped
    paths.junit.write_bytes(b"changed")
    folder = Path(shadow.__file__).parents[2] / "integrations/github/factory-shadow"
    action = yaml.safe_load((folder / "action.yml").read_text(encoding="utf-8"))
    step = action["runs"]["steps"][0]
    inputs = {
        name: str(getattr(paths, name))
        for name in action["inputs"]
        if name != "image_lock" or supplied
    }
    environment = {
        name: inputs.get(value.removeprefix("${{ inputs.").removesuffix(" }}"), "")
        for name, value in step["env"].items()
    }
    output = tmp_path / "output"
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        capture_output=True,
        timeout=20,
        check=False,
        env={
            **os.environ,
            **environment,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_ACTION_PATH": str(folder),
            "GITHUB_OUTPUT": str(output),
            "FACTORY_TESTLOOKUP_ORIGIN": "https://example.test",
            "FACTORY_PUBLISH_KEY": "private-publish",
            "FACTORY_READ_KEY": "private-read",
        },
    )
    assert result.returncode == 2, result.stderr
    evidence = output.read_text(encoding="utf-8").removeprefix("evidence=")
    assert json.loads(evidence)["reasons"] == [reason]


def test_approval_from_a_different_scope_is_refused(campaign):
    paths, scope, approval = campaign
    approval["verifier_workflow_id"] += 1
    scope["approval_sha256"] = write(paths.approval, approval)
    with pytest.raises(shadow.InputError, match="APPROVAL_SCOPE_MISMATCH"):
        shadow.load_approval(paths.approval, scope, paths.inventory)


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (
            b'<testsuite tests="2"><testcase name="private-case-a"/><testcase name="private-case-a"/></testsuite>',
            "JUNIT_CASE_IDENTITY_INVALID",
        ),
        (
            b'<testsuite tests="1"><testcase name="unexpected"/></testsuite>',
            "JUNIT_CASE_IDENTITY_INVALID",
        ),
        (
            b'<testsuite tests="2"><testcase name="private-case-a"/></testsuite>',
            "JUNIT_INVALID",
        ),
        (
            b'<testsuite tests="1"><testcase name="private-case-a"><failure/><skipped/></testcase></testsuite>',
            "JUNIT_INVALID",
        ),
        (
            (
                b'<testsuites tests="1" failures="1"><testsuite tests="1">'
                b'<testcase name="private-case-a"/></testsuite></testsuites>'
            ),
            "JUNIT_INVALID",
        ),
        (
            b'<testsuite tests="1"><testcase name="private-case-a" status="notrun"/></testsuite>',
            "JUNIT_INVALID",
        ),
        (
            b'<testsuite tests="1"><testcase name="private-case-a" result="skipped"/></testsuite>',
            "JUNIT_INVALID",
        ),
        (
            b'<testsuite tests="1"><testcase name="private-case-a"/><failure/></testsuite>',
            "JUNIT_INVALID",
        ),
        (
            (
                b'<testsuite tests="1"><testcase name="private-case-a">'
                b"<properties><error/></properties></testcase></testsuite>"
            ),
            "JUNIT_INVALID",
        ),
        (
            b'<!DOCTYPE testsuite [<!ENTITY x "private">]><testsuite tests="1"><testcase name="&x;"/></testsuite>',
            "JUNIT_INVALID",
        ),
    ],
)
def test_junit_requires_unambiguous_bounded_case_observations(campaign, raw, reason):
    _, _, approval = campaign
    with pytest.raises(shadow.InputError, match=reason):
        shadow.junit_cases(raw, approval)


def test_consistent_outer_junit_counts_preserve_skipped_and_broken(campaign):
    _, _, approval = campaign
    raw = (
        b'<testsuites tests="2" failures="0" errors="1" skipped="1"><testsuite tests="2">'
        b'<testcase name="private-case-a"><skipped/></testcase>'
        b'<testcase name="private-case-b"><error/></testcase></testsuite></testsuites>'
    )
    assert shadow.junit_cases(raw, approval) == {
        "private-case-a": "SKIPPED",
        "private-case-b": "BROKEN",
    }


@pytest.mark.parametrize(
    ("replacement", "expected_status", "checks"),
    [
        (None, "FAILED", {"first_failed": 1, "first_passed": 1}),
        (
            b'<testsuite tests="1"><testcase name="private-case-a"/></testsuite>',
            "INSUFFICIENT",
            {"missing_obligations": 1},
        ),
        (
            b'<testsuite tests="2"><testcase name="private-case-a"/><testcase name="private-case-b"/></testsuite>',
            "RECONCILED",
            {"first_passed": 2},
        ),
    ],
)
def test_only_persisted_public_outcomes_are_reported(
    campaign, monkeypatch, replacement, expected_status, checks
):
    paths, scope, approval = campaign
    if replacement is not None:
        paths.junit.write_bytes(replacement)
        scope["junit_sha256"] = shadow.digest(replacement)
        write(paths.candidate, scope)
    receipt = {
        "run_id": str(UUID(int=2)),
        "task_id": str(UUID(int=3)),
        "state": "succeeded",
    }
    calls = []

    def upload(raw, context, key, origin, token):
        assert raw == paths.junit.read_bytes()
        assert key == shadow.upload_key(scope, approval)
        assert (context, origin, token) == (
            scope,
            "https://example.test",
            "publish-key",
        )
        calls.append("upload")
        return receipt

    def read(origin, token, context, key, run_id, cases):
        assert (origin, token, context, run_id) == (
            "https://example.test",
            "read-key",
            scope,
            receipt["run_id"],
        )
        assert key == shadow.upload_key(scope, approval)
        assert cases == shadow.junit_cases(paths.junit.read_bytes(), approval)
        calls.append("readback")

    monkeypatch.setattr(shadow, "publish_report", upload)
    monkeypatch.setattr(shadow, "read_persisted", read)
    result, private = shadow.run_shadow(
        paths, "https://example.test", "publish-key", "read-key"
    )
    assert calls == ["upload", "readback"] and private == receipt
    assert (result["mode"], result["status"], result["upload_state"]) == (
        "advisory",
        expected_status,
        "verified",
    )
    assert all(result["counts"][key] == value for key, value in checks.items())
    assert result["failed_requirements"] == (
        ["REQ-02"] if expected_status == "FAILED" else []
    )
    assert all(
        value not in json.dumps(result)
        for value in (
            "private-case",
            "private diagnostic",
            "publish-key",
            "read-key",
            receipt["run_id"],
            receipt["task_id"],
        )
    )


def test_identical_logical_delivery_gets_the_same_key_but_rerun_does_not(campaign):
    _, scope, approval = campaign
    first = shadow.upload_key(scope, approval)
    assert shadow.upload_key({**scope, "junit_sha256": "e" * 64}, approval) == first
    assert shadow.upload_key({**scope, "verifier_attempt": 2}, approval) != first
    assert (
        shadow.upload_key({**scope, "project_id": str(UUID(int=2))}, approval) != first
    )


def persisted_fixture(scope, approval):
    cases = {"case-passed": "PASSED", "case-broken": "BROKEN"}
    key = shadow.upload_key(scope, approval)
    run_id = str(UUID(int=2))
    run = {
        "id": run_id,
        "project_id": scope["project_id"],
        "build_number": shadow.build_label(key, scope),
        "ci_provider": "github_actions",
        "ci_repo": scope["repository"],
        "ci_run_url": shadow.verifier_run_url(scope),
        "environment": scope["environment"],
        "total_tests": 2,
        "passed_tests": 1,
        "failed_tests": 0,
        "broken_tests": 1,
        "skipped_tests": 0,
    }
    results = {
        "total": 2,
        "items": [
            {
                "id": str(UUID(int=3 + index)),
                "test_name": name,
                "status": status,
                "test_run_id": run_id,
            }
            for index, (name, status) in enumerate(cases.items())
        ],
    }
    return key, run_id, cases, run, results


@pytest.mark.parametrize(
    "mutation", ["scope", "counts", "cases", "duplicate", "wrong_run"]
)
def test_receipt_is_insufficient_if_persisted_facts_differ(campaign, mutation):
    _, scope, approval = campaign
    key, run_id, cases, run, results = persisted_fixture(scope, approval)
    shadow.verify_readback(scope, key, run_id, cases, run, results)
    if mutation == "scope":
        run["project_id"] = str(UUID(int=5))
    if mutation == "counts":
        run["total_tests"] = 1
    if mutation == "cases":
        results["items"][1]["test_name"] = "absolute-other-case"
    if mutation == "duplicate":
        results["items"][1]["id"] = results["items"][0]["id"]
    if mutation == "wrong_run":
        results["items"][1]["test_run_id"] = str(UUID(int=5))
    with pytest.raises(shadow.InputError, match="PERSISTED_RESULTS_MISMATCH"):
        shadow.verify_readback(scope, key, run_id, cases, run, results)


@pytest.mark.parametrize(
    ("stderr", "reason"),
    [
        (b"Server error (409) private response", "UPLOAD_CONFLICT"),
        (b"Server error\n(409) private response", "UPLOAD_CONFLICT"),
        (shadow.CHANGED_UPLOAD.replace("different ", "different\n").encode(), "UPLOAD_CONFLICT"),
        (b"Validation error. private response", "UPLOAD_UNCONFIRMED"),
        (b"HTTP 503 private response", "UPLOAD_UNCONFIRMED"),
    ],
)
def test_publish_errors_avoid_leaking_stderr(monkeypatch, tmp_path, stderr, reason):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 1, b"", stderr),
    )
    with pytest.raises(shadow.InputError, match="^" + reason + "$"):
        shadow.receipt_from_cli(["testlookup"], {}, tmp_path)


@pytest.mark.parametrize(
    "origin",
    [
        "http://remote.example.test",
        "http://testlookup-backend.example.test:8000",
        "https://username:password@example.test",
        "https://example.test/api",
        "https://example.test:bad",
        "https://example.test?q=probe",
    ],
)
def test_publisher_origin_has_no_credentials_or_request_path(origin):
    with pytest.raises(shadow.InputError, match="TESTLOOKUP_ORIGIN_INVALID"):
        shadow.checked_origin(origin, disposable=True)


@pytest.mark.parametrize("host", ["backend", "testlookup-backend", "127.0.0.1"])
def test_runner_http_origins_require_disposable_mode(host):
    origin = f"http://{host}:8000"
    assert shadow.checked_origin(origin, disposable=True) == origin
    with pytest.raises(shadow.InputError, match="TESTLOOKUP_ORIGIN_INVALID"):
        shadow.checked_origin(origin, disposable=False)


def test_identical_reader_and_writer_are_rejected_before_upload(campaign, monkeypatch):
    paths, _, _ = campaign
    monkeypatch.setattr(
        shadow, "publish_report", lambda *args: pytest.fail("unexpected upload")
    )
    with pytest.raises(shadow.InputError, match="PUBLISHER_CREDENTIALS_NOT_DISTINCT"):
        shadow.run_shadow(paths, "https://example.test", "writer", "writer")


def test_command_prints_only_sanitized_insufficient_status(campaign):
    paths, _, _ = campaign
    paths.observed.write_bytes(b'{"invalid": "raw protected output"}')
    command = [sys.executable, str(Path(shadow.__file__).resolve())]
    for key, path in vars(paths).items():
        if path is not None:
            command.extend([f"--{key}", str(path)])
    result = subprocess.run(
        command,
        capture_output=True,
        timeout=10,
        check=False,
        env={
            **os.environ,
            "FACTORY_TESTLOOKUP_ORIGIN": "https://example.test",
            "FACTORY_PUBLISH_KEY": "private-publish",
            "FACTORY_READ_KEY": "private-read",
        },
    )
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout) == {
        "schema_version": 1,
        "mode": "advisory",
        "status": "INSUFFICIENT",
        "reasons": ["RUNTIME_INVALID"],
    }


def test_uncertain_delivery_retries_once_with_identical_bytes_and_fields(
    campaign, monkeypatch
):
    paths, scope, approval = campaign
    calls = []
    proof = {
        "state": "succeeded",
        "run_id": str(UUID(int=2)),
        "task_id": str(UUID(int=3)),
    }

    def invoke(command, *, cwd, env, **kwargs):
        report = cwd / "report.xml"
        calls.append((command, env, report.read_bytes()))
        assert "--commit" not in command and "--pr-number" not in command
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                command, 1, b"", b"Connection failed. Upload \noutcome may be uncertain"
            )
        return subprocess.CompletedProcess(command, 0, json.dumps(proof).encode(), b"")

    monkeypatch.setattr(subprocess, "run", invoke)
    key = shadow.upload_key(scope, approval)
    assert (
        shadow.publish_report(
            paths.junit.read_bytes(), scope, key, "https://example.test", "writer"
        )
        == proof
    )
    assert len(calls) == 2 and calls[0] == calls[1]
