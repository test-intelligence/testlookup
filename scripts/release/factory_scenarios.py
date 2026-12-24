#!/usr/bin/env python3
"""Reconcile protected scenario obligations with a verifier's local observations.

This is an advisory completeness check. A trusted manifest digest pins the
inventory bytes. The observation file is a local input and has no authenticated
issuer here. A reconciled result grants no merge or promotion authority.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from typing import Any


SCHEMA_VERSION = 1
MAX_FILE_BYTES = 1024 * 1024
MAX_OBLIGATIONS = 4096
MAX_OBSERVATIONS = 8192
MAX_TRIAL = 1024
MAX_ATTEMPT = 32
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", re.ASCII)
DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
OUTCOMES = {"PASSED", "FAILED", "SKIPPED", "UNMEASURED"}
CASE_FIELDS = {"scenario_id", "shard", "trial"}
UNMEASURED_OUTCOMES = {"SKIPPED", "UNMEASURED"}

Obligation = tuple[str, str, int]
Observation = tuple[Obligation, int, str]


class InputError(ValueError):
    """An input was refused with a reason safe to report publicly."""


def read_input(path: Path, label: str) -> bytes:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise InputError(f"{label}_UNREADABLE") from None
    if len(raw) > MAX_FILE_BYTES:
        raise InputError(f"{label}_TOO_LARGE")
    return raw


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON key")
    return value


def reject_constant(_constant: str) -> None:
    raise ValueError("invalid JSON constant")


def parse_document(
    raw: bytes, fields: set[str], error: str, *, optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise InputError(error) from None
    if (
        not isinstance(document, dict)
        or document.keys() - optional != fields
        or type(document["schema_version"]) is not int
        or document["schema_version"] != SCHEMA_VERSION
    ):
        raise InputError(error)
    return document


def is_bounded_integer(value: object, limit: int) -> bool:
    return type(value) is int and 1 <= value <= limit


def parse_obligation(row: object, fields: set[str], error: str) -> Obligation:
    if not isinstance(row, dict) or row.keys() != fields:
        raise InputError(error)
    scenario, shard, trial = row["scenario_id"], row["shard"], row["trial"]
    if not all(
        isinstance(value, str) and TOKEN.fullmatch(value) for value in (scenario, shard)
    ):
        raise InputError(error)
    if not is_bounded_integer(trial, MAX_TRIAL):
        raise InputError(error)
    return scenario, shard, trial


def load_manifest(path: Path, expected_digest: str) -> set[Obligation]:
    if not DIGEST.fullmatch(expected_digest):
        raise InputError("EXPECTED_MANIFEST_DIGEST_INVALID")
    raw = read_input(path, "MANIFEST")
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        raise InputError("MANIFEST_DIGEST_MISMATCH")
    invalid = "MANIFEST_INVALID"
    document = parse_document(raw, {"schema_version", "obligations"}, invalid)
    rows = document["obligations"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_OBLIGATIONS:
        raise InputError(invalid)
    obligations = {parse_obligation(row, CASE_FIELDS, invalid) for row in rows}
    if len(obligations) != len(rows):
        raise InputError("DUPLICATE_OBLIGATION")
    return obligations


def load_observations(path: Path) -> tuple[bool, list[Observation]]:
    invalid = "OBSERVATIONS_INVALID"
    document = parse_document(
        read_input(path, "OBSERVATIONS"),
        {"schema_version", "complete", "observations"},
        invalid,
    )
    complete, rows = document["complete"], document["observations"]
    if (
        type(complete) is not bool
        or not isinstance(rows, list)
        or len(rows) > MAX_OBSERVATIONS
    ):
        raise InputError(invalid)
    observations = []
    for row in rows:
        key = parse_obligation(row, CASE_FIELDS | {"attempt", "outcome"}, invalid)
        attempt, outcome = row["attempt"], row["outcome"]
        if (
            not is_bounded_integer(attempt, MAX_ATTEMPT)
            or not isinstance(outcome, str)
            or outcome not in OUTCOMES
        ):
            raise InputError(invalid)
        observations.append((key, attempt, outcome))
    return complete, observations


def reconcile(
    obligations: set[Obligation], complete: bool, observations: list[Observation]
) -> dict[str, Any]:
    recorded: dict[Obligation, dict[int, str]] = {}
    ambiguous: set[Obligation] = set()
    unexpected = duplicate = 0
    for key, attempt, outcome in observations:
        if key not in obligations:
            unexpected += 1
            continue
        history = recorded.setdefault(key, {})
        if attempt in history:
            duplicate += 1
            ambiguous.add(key)
            continue
        history[attempt] = outcome

    # Never let the order of conflicting duplicate evidence decide a test outcome.
    histories = [history for key, history in recorded.items() if key not in ambiguous]
    first = Counter(history[1] for history in histories if 1 in history)
    missing = len(obligations) - len(recorded)
    contiguous = [history for history in histories if max(history) == len(history)]
    gapped = len(histories) - len(contiguous)
    failed = sum("FAILED" in history.values() for history in contiguous)
    unmeasured = sum(
        not UNMEASURED_OUTCOMES.isdisjoint(history.values()) for history in histories
    )

    reasons = [
        code
        for condition, code in (
            (unexpected, "UNEXPECTED_OBSERVATION"),
            (duplicate, "DUPLICATE_ATTEMPT"),
            (gapped, "ATTEMPT_SEQUENCE_GAP"),
            (unmeasured, "UNMEASURED_OUTCOME"),
            (complete and missing, "MISSING_OBLIGATION"),
        )
        if condition
    ]
    if reasons:
        status = "INSUFFICIENT"
    elif failed:
        status = "FAILED"
    elif not complete:
        status = "PENDING"
        reasons.append("OBSERVATIONS_OPEN")
    else:
        status = "RECONCILED"
    if failed:
        reasons.append("ASSERTION_FAILED")
    return {
        "status": status,
        "reasons": reasons,
        "counts": {
            "required_obligations": len(obligations),
            "first_passed": first["PASSED"],
            "first_failed": first["FAILED"],
            "first_unmeasured": first["SKIPPED"] + first["UNMEASURED"],
            "failed_obligations": failed,
            "missing_obligations": missing,
            "obligations_with_attempt_gaps": gapped,
            "unmeasured_obligations": unmeasured,
            "unexpected_observations": unexpected,
            "duplicate_attempts": duplicate,
            "ambiguous_obligations": len(ambiguous),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, required=True, help="Protected scenario inventory JSON"
    )
    parser.add_argument(
        "--expected-manifest-sha256",
        required=True,
        help="Trusted SHA-256 of the raw manifest bytes",
    )
    parser.add_argument(
        "--evidence", type=Path, required=True, help="Local verifier observations JSON"
    )
    args = parser.parse_args(argv)

    result = {"schema_version": SCHEMA_VERSION, "authority": "advisory"}
    exit_code = 0
    try:
        obligations = load_manifest(args.manifest, args.expected_manifest_sha256)
        complete, observations = load_observations(args.evidence)
        result["manifest_sha256"] = args.expected_manifest_sha256
        result.update(reconcile(obligations, complete, observations))
    except InputError as error:
        result.update({"status": "INSUFFICIENT", "reasons": [str(error)]})
        exit_code = 2

    print(json.dumps(result, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
