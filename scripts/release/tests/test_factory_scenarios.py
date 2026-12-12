"""Contract tests for the advisory factory scenario reconciler."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest


RELEASE_SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RELEASE_SCRIPTS))
import factory_scenarios as factory  # noqa: E402


FIRST = ("TL-CLI-004", "receipt", 1)
OTHER_SHARD = ("TL-CLI-004", "independent-run", 1)
OTHER_TRIAL = ("TL-CLI-004", "receipt", 2)


def case(key):
    scenario_id, shard, trial = key
    return {"scenario_id": scenario_id, "shard": shard, "trial": trial}


def observation(key=FIRST, *, attempt=1, outcome="PASSED"):
    return {**case(key), "attempt": attempt, "outcome": outcome}


def write_json(path, document):
    raw = (json.dumps(document) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def manifest(path, keys=(FIRST, OTHER_SHARD, OTHER_TRIAL)):
    return write_json(
        path, {"schema_version": 1, "obligations": [case(key) for key in keys]}
    )


def evidence(path, observations, *, complete=True):
    return write_json(
        path, {"schema_version": 1, "complete": complete, "observations": observations}
    )


def run_cli(manifest_path, digest, evidence_path):
    result = subprocess.run(
        [
            sys.executable,
            str(RELEASE_SCRIPTS / "factory_scenarios.py"),
            "--manifest",
            str(manifest_path),
            "--expected-manifest-sha256",
            digest,
            "--evidence",
            str(evidence_path),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert not result.stderr
    return result.returncode, json.loads(result.stdout), result.stdout


def test_cli_reconciles_exact_shards_and_trials_without_releasing_data(tmp_path):
    inventory_path, evidence_path = (
        tmp_path / "manifest.json",
        tmp_path / "observations.json",
    )
    digest = manifest(inventory_path)
    evidence(
        evidence_path,
        [observation(OTHER_TRIAL), observation(FIRST), observation(OTHER_SHARD)],
    )

    exit_code, result, stdout = run_cli(inventory_path, digest, evidence_path)

    assert exit_code == 0
    assert result == {
        "schema_version": 1,
        "authority": "advisory",
        "manifest_sha256": digest,
        "status": "RECONCILED",
        "reasons": [],
        "counts": {
            "required_obligations": 3,
            "first_passed": 3,
            "first_failed": 0,
            "first_unmeasured": 0,
            "failed_obligations": 0,
            "missing_obligations": 0,
            "obligations_with_attempt_gaps": 0,
            "unmeasured_obligations": 0,
            "unexpected_observations": 0,
            "duplicate_attempts": 0,
            "ambiguous_obligations": 0,
        },
    }
    assert not any(
        metadata in stdout for metadata in ("TL-CLI-004", "receipt", "independent-run")
    )


def test_cli_refuses_raw_digest_mismatch_even_for_equivalent_json(tmp_path):
    inventory_path, evidence_path = (
        tmp_path / "manifest.json",
        tmp_path / "observations.json",
    )
    digest = manifest(inventory_path, keys=(FIRST,))
    inventory_path.write_bytes(inventory_path.read_bytes() + b" ")
    evidence(evidence_path, [observation()])

    exit_code, result, _ = run_cli(inventory_path, digest, evidence_path)

    assert exit_code == 2
    assert result == {
        "schema_version": 1,
        "authority": "advisory",
        "status": "INSUFFICIENT",
        "reasons": ["MANIFEST_DIGEST_MISMATCH"],
    }


def test_cli_reports_first_attempt_failure_after_a_retry_passes(tmp_path):
    inventory_path, evidence_path = (
        tmp_path / "manifest.json",
        tmp_path / "observations.json",
    )
    digest = manifest(inventory_path, keys=(FIRST,))
    evidence(evidence_path, [observation(attempt=2), observation(outcome="FAILED")])

    exit_code, result, _ = run_cli(inventory_path, digest, evidence_path)

    assert exit_code == 0
    assert result["status"] == "FAILED"
    assert result["reasons"] == ["ASSERTION_FAILED"]
    assert result["counts"]["first_failed"] == 1
    assert result["counts"]["first_passed"] == 0


@pytest.mark.parametrize(
    ("complete", "observations", "status", "reason", "counter"),
    [
        (False, [], "PENDING", "OBSERVATIONS_OPEN", "missing_obligations"),
        (True, [], "INSUFFICIENT", "MISSING_OBLIGATION", "missing_obligations"),
        (
            True,
            [(FIRST, 1, "PASSED"), (FIRST, 1, "FAILED")],
            "INSUFFICIENT",
            "DUPLICATE_ATTEMPT",
            "duplicate_attempts",
        ),
        (
            True,
            [(FIRST, 1, "PASSED"), (OTHER_SHARD, 1, "PASSED")],
            "INSUFFICIENT",
            "UNEXPECTED_OBSERVATION",
            "unexpected_observations",
        ),
        (
            True,
            [(FIRST, 2, "PASSED")],
            "INSUFFICIENT",
            "ATTEMPT_SEQUENCE_GAP",
            "obligations_with_attempt_gaps",
        ),
        (
            True,
            [(FIRST, 1, "SKIPPED")],
            "INSUFFICIENT",
            "UNMEASURED_OUTCOME",
            "first_unmeasured",
        ),
        (
            True,
            [(FIRST, 1, "UNMEASURED")],
            "INSUFFICIENT",
            "UNMEASURED_OUTCOME",
            "first_unmeasured",
        ),
        (
            True,
            [(FIRST, 1, "PASSED"), (FIRST, 2, "FAILED")],
            "FAILED",
            "ASSERTION_FAILED",
            "failed_obligations",
        ),
    ],
)
def test_exact_inventory_requires_complete_determinate_and_unambiguous_results(
    complete, observations, status, reason, counter
):
    result = factory.reconcile({FIRST}, complete, observations)

    assert result["status"] == status
    assert result["reasons"] == [reason]
    assert result["counts"][counter] == 1


def test_unambiguous_failure_remains_visible_with_missing_and_unmeasured_evidence():
    rows = [(FIRST, 1, "FAILED"), (OTHER_SHARD, 1, "SKIPPED")]
    result = factory.reconcile({FIRST, OTHER_SHARD, OTHER_TRIAL}, True, rows)

    assert result["status"] == "INSUFFICIENT"
    assert result["reasons"] == [
        "UNMEASURED_OUTCOME",
        "MISSING_OBLIGATION",
        "ASSERTION_FAILED",
    ]
    assert result["counts"]["failed_obligations"] == 1
    assert result["counts"]["missing_obligations"] == 1
    assert result["counts"]["first_unmeasured"] == 1


def test_conflicting_duplicate_counts_do_not_depend_on_delivery_order():
    rows = [(FIRST, 1, "PASSED"), (FIRST, 1, "FAILED")]
    result = factory.reconcile({FIRST}, True, rows)

    assert result == factory.reconcile({FIRST}, True, list(reversed(rows)))
    assert result["status"] == "INSUFFICIENT"
    assert result["counts"]["first_failed"] == 0
    assert result["counts"]["first_passed"] == 0
    assert result["counts"]["ambiguous_obligations"] == 1


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b'{"schema_version":1,"obligations":[]}', "MANIFEST_INVALID"),
        (
            b'{"schema_version":1,"schema_version":1,"obligations":[]}',
            "MANIFEST_INVALID",
        ),
        (b'{"schema_version":true,"obligations":[]}', "MANIFEST_INVALID"),
        (b'{"schema_version":2,"obligations":[]}', "MANIFEST_INVALID"),
        (b'{"schema_version":1,"obligations":[],"extra":null}', "MANIFEST_INVALID"),
        (b"\xff", "MANIFEST_INVALID"),
        (b"[" * 1500 + b"]" * 1500, "MANIFEST_INVALID"),
        (b" " * (factory.MAX_FILE_BYTES + 1), "MANIFEST_TOO_LARGE"),
    ],
    ids=[
        "empty",
        "duplicate-key",
        "boolean-version",
        "unknown-version",
        "unexpected-field",
        "invalid-utf8",
        "excessive-depth",
        "oversized",
    ],
)
def test_manifest_rejects_unbounded_or_invalid_json(tmp_path, raw, reason):
    inventory_path = tmp_path / "manifest.json"
    inventory_path.write_bytes(raw)

    with pytest.raises(factory.InputError, match=reason):
        factory.load_manifest(inventory_path, hashlib.sha256(raw).hexdigest())


def test_duplicate_obligations_are_rejected_before_observation(tmp_path):
    inventory_path = tmp_path / "manifest.json"
    digest = manifest(inventory_path, keys=(FIRST, FIRST))

    with pytest.raises(factory.InputError, match="DUPLICATE_OBLIGATION"):
        factory.load_manifest(inventory_path, digest)


@pytest.mark.parametrize(
    "change",
    [
        {"trial": True},
        {"trial": 0},
        {"attempt": True},
        {"attempt": 0},
        {"attempt": factory.MAX_ATTEMPT + 1},
        {"outcome": "UNKNOWN"},
        {"outcome": ["PASSED"]},
        {"shard": "embedded newline\n"},
        {"extra": "unbounded detail"},
    ],
)
def test_observations_reject_unsupported_fields_values_and_types(tmp_path, change):
    evidence_path = tmp_path / "observations.json"
    evidence(evidence_path, [{**observation(), **change}])

    with pytest.raises(factory.InputError, match="OBSERVATIONS_INVALID"):
        factory.load_observations(evidence_path)
