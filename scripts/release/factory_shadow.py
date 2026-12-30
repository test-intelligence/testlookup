#!/usr/bin/env python3
"""Publish advisory evidence for one protected GitHub verifier's JUnit lane."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from xml.etree import ElementTree

from factory_scenarios import (
    DIGEST,
    MAX_TRIAL,
    TOKEN,
    InputError,
    is_bounded_integer,
    load_manifest,
    parse_document,
    read_input,
    reconcile,
    reject_constant,
    unique_object,
)
from release_manifest import locked_source_names, validate_manifest

_GIT_SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
_GITHUB_REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", re.ASCII)
_IMAGE_DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_RUN_LIMIT = 2**63 - 1
_MAX_CASES = 200
_SCOPE_FIELDS = {
    "schema_version",
    "repository",
    "repository_id",
    "event",
    "head_sha",
    "base_sha",
    "tested_sha",
    "pr_number",
    "build_run_id",
    "verifier_repository",
    "verifier_workflow_id",
    "verifier_run_id",
    "verifier_attempt",
    "verifier_revision",
    "environment",
    "project_id",
    "approval_sha256",
    "release_sha256",
    "junit_sha256",
}
# Present only with the --image-lock file it pins.
_OPTIONAL_SCOPE_FIELDS = frozenset({"image_lock_sha256"})
_APPROVAL_FIELDS = {
    "schema_version",
    "repository_id",
    "project_id",
    "verifier_repository",
    "verifier_workflow_id",
    "verifier_revision",
    "environment",
    "approval_revision",
    "owner",
    "fixture_version",
    "inventory_sha256",
    "shard",
    "trial",
    "requirements",
}
_RUNTIME_FIELDS = {
    "schema_version",
    "source_sha",
    "manifest_sha256",
    "backend_digest",
    "verifier_run_id",
    "verifier_attempt",
}
_OUTCOMES = {"failure": "FAILED", "error": "BROKEN", "skipped": "SKIPPED"}


# Why the API refuses an upload with 409. The CLI prints the reason alone; a CLI
# older than December 2026 put "Server error (409)" before it.
# cli/tests/test_upload_conflict_reasons.py holds these to the API and the CLI.
CHANGED_UPLOAD = "Idempotency-Key already identifies different upload content or metadata"
UPLOAD_CONFLICTS = (
    CHANGED_UPLOAD,
    "was deleted from this project and is not accepted again",
    "Upload project is unavailable",
    "Server error (409)",
)


class UploadUnconfirmed(InputError):
    """The request may have arrived and can be replayed under its original key."""


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def pinned(path: Path, expected: str, label: str) -> bytes:
    raw = read_input(path, label)
    if digest(raw) != expected:
        raise InputError(f"{label}_DIGEST_MISMATCH")
    return raw


def matches(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def is_uuid(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def load_scope(path: Path) -> dict[str, Any]:
    invalid = "CANDIDATE_IDENTITY_INVALID"
    scope = parse_document(
        read_input(path, "CANDIDATE"),
        _SCOPE_FIELDS,
        invalid,
        optional=_OPTIONAL_SCOPE_FIELDS,
    )
    sha_fields = ("head_sha", "tested_sha", "verifier_revision")
    run_fields = (
        "repository_id",
        "build_run_id",
        "verifier_workflow_id",
        "verifier_run_id",
        "verifier_attempt",
    )
    hashes = (
        "approval_sha256",
        "release_sha256",
        "junit_sha256",
        *(_OPTIONAL_SCOPE_FIELDS & scope.keys()),
    )
    if not (
        all(matches(scope[field], _GIT_SHA) for field in sha_fields)
        and all(matches(scope[field], DIGEST) for field in hashes)
        and all(is_bounded_integer(scope[field], _RUN_LIMIT) for field in run_fields)
        and matches(scope["repository"], _GITHUB_REPO)
        and matches(scope["verifier_repository"], _GITHUB_REPO)
        and matches(scope["environment"], TOKEN)
        and is_uuid(scope["project_id"])
    ):
        raise InputError(invalid)

    event = scope["event"]
    head, base, tested = (
        scope[field] for field in ("head_sha", "base_sha", "tested_sha")
    )
    pr = scope["pr_number"]
    if event == "push" and pr is None and base is None and tested == head:
        return scope
    if not (
        is_bounded_integer(pr, _RUN_LIMIT) and matches(base, _GIT_SHA) and base != head
    ):
        raise InputError(invalid)
    if (event == "pr_head" and tested == head) or (
        event == "pr_merge" and tested not in (head, base)
    ):
        return scope
    raise InputError(invalid)


def load_approval(
    path: Path, scope: dict[str, Any], inventory_path: Path
) -> dict[str, Any]:
    raw = pinned(path, scope["approval_sha256"], "APPROVAL")
    invalid = "APPROVAL_INVALID"
    approval = parse_document(raw, _APPROVAL_FIELDS, invalid)
    for field in (
        "repository_id",
        "project_id",
        "verifier_repository",
        "verifier_workflow_id",
        "verifier_revision",
        "environment",
    ):
        if (
            type(approval[field]) is not type(scope[field])
            or approval[field] != scope[field]
        ):
            raise InputError("APPROVAL_SCOPE_MISMATCH")
    if not (
        all(
            matches(approval[field], TOKEN)
            for field in ("approval_revision", "owner", "fixture_version", "shard")
        )
        and is_bounded_integer(approval["trial"], MAX_TRIAL)
        and matches(approval["inventory_sha256"], DIGEST)
    ):
        raise InputError(invalid)

    requirements = approval["requirements"]
    if not isinstance(requirements, dict) or not 1 <= len(requirements) <= _MAX_CASES:
        raise InputError(invalid)
    if not all(
        matches(name, TOKEN) and matches(public_id, TOKEN)
        for name, public_id in requirements.items()
    ):
        raise InputError(invalid)
    obligations = load_manifest(inventory_path, approval["inventory_sha256"])
    if obligations != {
        (name, approval["shard"], approval["trial"]) for name in requirements
    }:
        raise InputError("APPROVAL_INVENTORY_MISMATCH")
    return approval


def tested_image_names(
    image_lock: Path | None, scope: dict[str, Any]
) -> dict[str, str] | None:
    """The service image names the tested commit locks, or None for this revision's.

    The action is pinned by commit, so its own names fall behind each time a
    bundled service image is bumped. The lock is release_manifest.py from the
    tested commit. It is parsed for one literal mapping and never run.
    """
    expected = scope.get("image_lock_sha256")
    if image_lock is None and expected is None:
        return None
    if image_lock is None or expected is None:
        raise InputError("IMAGE_LOCK_INCOMPLETE")
    raw = pinned(image_lock, expected, "IMAGE_LOCK")
    try:
        return locked_source_names(raw.decode("utf-8"))
    except (ValueError, TypeError, RecursionError, MemoryError):
        raise InputError("IMAGE_LOCK_INVALID") from None


def verify_runtime(
    manifest: Path,
    observed: Path,
    scope: dict[str, Any],
    image_lock: Path | None = None,
) -> str:
    source_names = tested_image_names(image_lock, scope)
    raw = pinned(manifest, scope["release_sha256"], "RELEASE_MANIFEST")
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        release = validate_manifest(
            parsed,
            expected_source_sha=scope["tested_sha"],
            source_names=source_names,
        )
    except (ValueError, RecursionError):
        raise InputError("RELEASE_MANIFEST_INVALID") from None
    running = parse_document(
        read_input(observed, "RUNTIME"), _RUNTIME_FIELDS, "RUNTIME_INVALID"
    )
    wanted = release["images"]["backend"]["source_ref"].rsplit("@", 1)[1]
    if (
        running["source_sha"] != scope["tested_sha"]
        or running["manifest_sha256"] != scope["release_sha256"]
        or any(
            type(running[field]) is not int or running[field] != scope[field]
            for field in ("verifier_run_id", "verifier_attempt")
        )
        or not matches(running["backend_digest"], _IMAGE_DIGEST)
        or running["backend_digest"] != wanted
    ):
        raise InputError("RUNTIME_IDENTITY_MISMATCH")
    return wanted


def junit_cases(raw: bytes, approval: dict[str, Any]) -> dict[str, str]:
    invalid = "JUNIT_INVALID"
    try:
        xml = raw.decode("utf-8")
        # Require UTF-8 before checking declarations. The report has no DTD.
        if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
            raise InputError(invalid)
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError, ValueError):
        raise InputError(invalid) from None

    if root.tag == "testsuite":
        suite = root
    elif root.tag == "testsuites" and len(root) == 1 and root[0].tag == "testsuite":
        suite = root[0]
    else:
        raise InputError(invalid)
    cases = suite.findall("testcase")
    if (
        not 1 <= len(cases) <= _MAX_CASES
        or suite.get("tests") != str(len(cases))
        or len(list(root.iter("testcase"))) != len(cases)
        or any(
            child.tag not in {"testcase", "properties", "system-out", "system-err"}
            for child in suite
        )
    ):
        raise InputError(invalid)
    results = {}
    for case in cases:
        name = case.get("name")
        if name not in approval["requirements"] or name in results:
            raise InputError("JUNIT_CASE_IDENTITY_INVALID")
        if (
            "status" in case.attrib
            or "result" in case.attrib
            or any(
                child.tag not in _OUTCOMES
                and child.tag not in {"properties", "system-out", "system-err"}
                for child in case
            )
        ):
            raise InputError(invalid)
        statuses = [child.tag for child in case if child.tag in _OUTCOMES]
        if len(statuses) > 1:
            raise InputError(invalid)
        results[name] = _OUTCOMES[statuses[0]] if statuses else "PASSED"
    counts = Counter(results.values())
    # Outcomes belong directly under cases. A nested marker or a conflicting
    # outer total must never turn an unmeasured assertion into a pass.
    for tag, outcome in _OUTCOMES.items():
        if sum(1 for _ in root.iter(tag)) != counts[outcome]:
            raise InputError(invalid)
    totals = {
        "tests": len(cases),
        "failures": counts["FAILED"],
        "errors": counts["BROKEN"],
        "skipped": counts["SKIPPED"],
    }
    for node in (root, suite):
        if any(
            key in node.attrib and node.get(key) != str(value)
            for key, value in totals.items()
        ):
            raise InputError(invalid)
    return results


def upload_key(scope: dict[str, Any], approval: dict[str, Any]) -> str:
    """Identify a logical delivery, so changed report bytes reuse its key."""
    identity = [
        scope["repository_id"],
        scope["project_id"],
        scope["verifier_repository"].lower(),
        scope["verifier_run_id"],
        scope["verifier_attempt"],
        approval["shard"],
        approval["trial"],
    ]
    return "factory:" + digest(json.dumps(identity, separators=(",", ":")).encode())


def build_label(key: str, scope: dict[str, Any]) -> str:
    # Include fixed metadata in the receipt intent, while leaving the key stable.
    material = [
        key,
        scope["build_run_id"],
        scope["event"],
        scope["head_sha"],
        scope["base_sha"],
        scope["tested_sha"],
        scope["pr_number"],
        scope["approval_sha256"],
        scope["release_sha256"],
    ]
    fingerprint = digest(json.dumps(material, separators=(",", ":")).encode())
    # The ingestion API treats an uninterrupted 40-character hex label as
    # credential-shaped. Use short display groups for this public identifier.
    groups = ".".join(fingerprint[start : start + 8] for start in range(0, 40, 8))
    return f"factory-{scope['verifier_run_id']}.{scope['verifier_attempt']}-{groups}"


def checked_origin(value: str, *, disposable: bool) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise InputError("TESTLOOKUP_ORIGIN_INVALID") from None
    local = parsed.hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
        "backend",
        "testlookup-backend",
    }
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or port == 0
        or any(character.isspace() for character in value)
        or (
            parsed.scheme != "https"
            and not (parsed.scheme == "http" and local and disposable)
        )
    ):
        raise InputError("TESTLOOKUP_ORIGIN_INVALID")
    return value.rstrip("/")


def receipt_from_cli(
    command: list[str], environment: dict[str, str], directory: Path
) -> dict[str, Any]:
    try:
        result = subprocess.run(
            command,
            cwd=directory,
            env=environment,
            capture_output=True,
            timeout=430,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise UploadUnconfirmed("UPLOAD_UNCONFIRMED") from None
    except OSError:
        raise InputError("UPLOAD_CLIENT_UNAVAILABLE") from None
    if result.returncode:
        # Rich can wrap a diagnostic at the terminal width, even over a pipe.
        diagnostic = b" ".join(result.stderr.split())
        if any(reason.encode() in diagnostic for reason in UPLOAD_CONFLICTS):
            raise InputError("UPLOAD_CONFLICT")
        if result.returncode in (3, 4):
            raise InputError("UPLOAD_AUTHORIZATION_REFUSED")
        if result.returncode == 6 or b"Upload outcome may be uncertain" in diagnostic:
            raise UploadUnconfirmed("UPLOAD_UNCONFIRMED")
        raise InputError("UPLOAD_UNCONFIRMED")
    try:
        receipt = json.loads(result.stdout)
    except (ValueError, RecursionError):
        raise InputError("UPLOAD_RECEIPT_INVALID") from None
    if not isinstance(receipt, dict) or receipt.get("state") != "succeeded":
        raise InputError("UPLOAD_UNCONFIRMED")
    if not all(is_uuid(receipt.get(field)) for field in ("task_id", "run_id")):
        raise InputError("UPLOAD_RECEIPT_INVALID")
    return receipt


def verifier_run_url(scope: dict[str, Any]) -> str:
    return f"https://github.com/{scope['verifier_repository']}/actions/runs/{scope['verifier_run_id']}"


def publish_report(
    raw: bytes, scope: dict[str, Any], key: str, origin: str, token: str
) -> dict[str, Any]:
    # The filename, upload fields and key must stay identical across retries.
    with tempfile.TemporaryDirectory(prefix="factory-shadow-") as directory:
        home = Path(directory)
        report = home / "report.xml"
        report.write_bytes(raw)
        environment = {
            **{
                field: os.environ[field]
                for field in ("PATH", "SYSTEMROOT", "WINDIR")
                if field in os.environ
            },
            "HOME": directory,
            "USERPROFILE": directory,
            "APPDATA": directory,
            "XDG_CONFIG_HOME": directory,
            "PYTHONUTF8": "1",
            "TESTLOOKUP_URL": origin,
            "TESTLOOKUP_API_KEY": token,
        }
        command = [
            sys.executable,
            "-I",
            "-c",
            "from testlookup_cli.app import app; app()",
            "upload",
            "file",
            str(report),
            "--project",
            scope["project_id"],
            "--build",
            build_label(key, scope),
            "--environment",
            scope["environment"],
            "--ci-provider",
            "github_actions",
            "--repo",
            scope["repository"],
            "--ci-run-url",
            verifier_run_url(scope),
            "--idempotency-key",
            key,
            "--format",
            "junit",
            "--wait",
            "--wait-timeout",
            "90",
            "--no-ai",
            "--no-run-context",
            "--no-commit-range",
            "--output",
            "json",
        ]
        # Attach the build and verifier URL. Leaving commit and PR unset
        # keeps ordinary check-run and sticky-comment publishers ineligible.
        try:
            return receipt_from_cli(command, environment, home)
        except UploadUnconfirmed:
            return receipt_from_cli(command, environment, home)


def verify_readback(
    scope: dict[str, Any],
    key: str,
    run_id: str,
    cases: dict[str, str],
    run: dict,
    results: dict,
) -> None:
    actual: dict[str, str] = {}
    seen_ids = set()
    invalid = "PERSISTED_RESULTS_MISMATCH"
    if (
        not isinstance(run, dict)
        or not isinstance(results, dict)
        or not isinstance(results.get("items"), list)
    ):
        raise InputError(invalid)
    for row in results["items"]:
        if not isinstance(row, dict):
            raise InputError(invalid)
        name, status, case_id = (
            row.get(field) for field in ("test_name", "status", "id")
        )
        if (
            not matches(name, TOKEN)
            or name in actual
            or not isinstance(status, str)
            or not is_uuid(case_id)
            or case_id in seen_ids
            or row.get("test_run_id") != run_id
        ):
            raise InputError(invalid)
        actual[name] = status
        seen_ids.add(case_id)
    counts = Counter(cases.values())
    expected = {
        "id": run_id,
        "project_id": scope["project_id"],
        "build_number": build_label(key, scope),
        "ci_provider": "github_actions",
        "ci_repo": scope["repository"],
        "ci_run_url": verifier_run_url(scope),
        "environment": scope["environment"],
        "total_tests": len(cases),
        **{
            f"{outcome.lower()}_tests": counts[outcome]
            for outcome in ("PASSED", "FAILED", "BROKEN", "SKIPPED")
        },
    }
    if (
        any(
            type(run.get(field)) is not type(value) or run[field] != value
            for field, value in expected.items()
        )
        or run.get("commit_hash") is not None
        or run.get("pr_number") is not None
        or type(results.get("total")) is not int
        or results["total"] != len(cases)
        or actual != cases
    ):
        raise InputError(invalid)


def read_persisted(
    origin: str,
    token: str,
    scope: dict[str, Any],
    key: str,
    run_id: str,
    cases: dict[str, str],
) -> None:
    import httpx

    try:
        with httpx.Client(
            base_url=origin + "/api/v1/",
            headers={"X-API-Key": token},
            trust_env=False,
            timeout=15,
        ) as client:
            run = client.get(f"runs/{run_id}")
            rows = client.get(f"runs/{run_id}/tests", params={"size": _MAX_CASES})
            run.raise_for_status()
            rows.raise_for_status()
            run_data, rows_data = run.json(), rows.json()
    except (httpx.HTTPError, ValueError, RecursionError):
        raise InputError("PERSISTED_RESULTS_UNAVAILABLE") from None
    verify_readback(scope, key, run_id, cases, run_data, rows_data)


def run_shadow(
    paths: argparse.Namespace, origin: str, publish_token: str, read_token: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not publish_token or not read_token:
        raise InputError("PUBLISHER_CONFIGURATION_MISSING")
    if publish_token == read_token:
        raise InputError("PUBLISHER_CREDENTIALS_NOT_DISTINCT")
    scope = load_scope(paths.candidate)
    approval = load_approval(paths.approval, scope, paths.inventory)
    backend = verify_runtime(paths.manifest, paths.observed, scope, paths.image_lock)
    report = pinned(paths.junit, scope["junit_sha256"], "JUNIT")
    cases = junit_cases(report, approval)
    key = upload_key(scope, approval)
    start = time.monotonic()
    receipt = publish_report(report, scope, key, origin, publish_token)
    read_persisted(origin, read_token, scope, key, receipt["run_id"], cases)
    # The pilot observes one assertion attempt per case in this workflow attempt.
    lane = (approval["shard"], approval["trial"])
    required = {(name, *lane) for name in approval["requirements"]}
    observations = [
        ((name, *lane), 1, "FAILED" if state == "BROKEN" else state)
        for name, state in cases.items()
    ]
    measured = reconcile(required, True, observations)
    return {
        "schema_version": 1,
        "mode": "advisory",
        "candidate": {
            field: scope[field]
            for field in (
                "repository_id",
                "event",
                "head_sha",
                "base_sha",
                "tested_sha",
                "pr_number",
                "build_run_id",
                "verifier_repository",
                "verifier_workflow_id",
                "verifier_run_id",
                "verifier_attempt",
            )
        },
        "backend_digest": backend,
        "approval_sha256": scope["approval_sha256"],
        "manifest_sha256": scope["release_sha256"],
        "upload_state": "verified",
        "upload_elapsed_ms": round((time.monotonic() - start) * 1000),
        **measured,
        "failed_requirements": sorted(
            {
                approval["requirements"][name]
                for name, state in cases.items()
                if state in ("FAILED", "BROKEN")
            }
        ),
    }, receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "approval", "inventory", "manifest", "observed", "junit"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument(
        "--image-lock",
        type=Path,
        help="scripts/release/release_manifest.py from the tested commit, pinned by"
        " image_lock_sha256 in the candidate. It is read, never run.",
    )
    parser.add_argument(
        "--disposable",
        action="store_true",
        help="Allow HTTP on a disposable local verifier network.",
    )
    args = parser.parse_args()
    try:
        origin = checked_origin(
            os.environ.get("FACTORY_TESTLOOKUP_ORIGIN", ""), disposable=args.disposable
        )
        publish_token = os.environ.get("FACTORY_PUBLISH_KEY", "")
        read_token = os.environ.get("FACTORY_READ_KEY", "")
        result, _ = run_shadow(args, origin, publish_token, read_token)
    except InputError as exc:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "mode": "advisory",
                    "status": "INSUFFICIENT",
                    "reasons": [str(exc)],
                },
                sort_keys=True,
            )
        )
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
