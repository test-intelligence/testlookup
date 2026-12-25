"""A stored evidence bundle that contradicts itself is refused, also when both of its hashes are right.

The hashes only say that nobody touched the bundle after it was signed. Each test takes a bundle as the product builds
it, changes one thing, signs it again the way a careless writer would, and asks ``validate_run_evidence_bundle``, the
check the release decision and its replay rely on. ``test_run_evidence_bundle.py`` covers how bundles are built.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from app.services.canonical_json import stable_json_sha256
from app.services.run_evidence_bundle import build_run_evidence_bundle, validate_run_evidence_bundle
from tests.services.test_run_evidence_bundle import _state

PROJECT, OTHER_PROJECT = "00000000-0000-4000-8000-0000000000a1", "00000000-0000-4000-8000-0000000000a2"
RUN, OTHER_RUN = "00000000-0000-4000-8000-0000000000b1", "00000000-0000-4000-8000-0000000000b2"
PIPELINE, OTHER_PIPELINE = "00000000-0000-4000-8000-0000000000c1", "00000000-0000-4000-8000-0000000000c2"
ARTIFACT = "00000000-0000-4000-8000-0000000000d1"
REFUSED = ["run_evidence_bundle_schema_invalid"]
GONE = object()


def bundle_of(**state: Any) -> dict[str, Any]:
    """Four tests: two passed, "a" failed and "b" broke; one evidence reference, for "a"."""
    return build_run_evidence_bundle(_state(project_id=PROJECT, test_run_id=RUN, pipeline_run_id=PIPELINE, **state))


def verified_bundle() -> dict[str, Any]:
    """The same with evidence from the artifact store (version 2: it names the pipeline that produced it)."""
    [reference] = bundle_of()["evidence_refs"]
    return bundle_of(authorized_evidence_artifacts=[{
        **reference, "schema_version": 2, "artifact_id": ARTIFACT, "producer_pipeline_run_id": PIPELINE,
        "authorization_status": "tenant_run_pipeline_verified"}])


def signed(bundle: dict[str, Any], *path_and_value: Any) -> dict[str, Any]:
    """``bundle`` with one value replaced (``GONE``: removed) and both hashes computed again."""
    *path, last, value = path_and_value
    changed = target = deepcopy(bundle)
    for key in path:
        target = target[key]
    if value is GONE:
        del target[last]
    else:
        target[last] = value
    for document in (changed["metric_snapshot"], changed):
        document["content_sha256"] = stable_json_sha256({k: v for k, v in document.items() if k != "content_sha256"})
    return changed


@pytest.mark.parametrize("build", [bundle_of, verified_bundle])
def test_a_bundle_signed_again_without_a_change_is_accepted(build):
    bundle = build()
    assert signed(bundle, "branch", "main") == bundle
    assert validate_run_evidence_bundle(bundle) == []


# ── the numbers ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("part", "name", "value"), [
    ("values", "unknown_tests", GONE), ("values", "retried_tests", 1), ("values", "failed_tests", 1.0),
    ("values", "flaky_finding_count", -1), ("values", "pass_rate", 100.2), ("values", "pass_rate", -0.1),
    ("values", "pass_rate", None),
    ("denominators", "pass_rate", 3), ("denominators", "pass_rate", GONE), ("denominators", "flaky_rate", 4),
    ("source_fields", "pass_rate", GONE), ("source_fields", "retried_tests", "test_run_data.retried_tests"),
    ("window", "test_run_id", OTHER_RUN), ("window", "kind", "last_30_days"),
])
@pytest.mark.parametrize("build", [bundle_of, verified_bundle])
def test_numbers_that_cannot_describe_this_run_are_refused(build, part, name, value):
    assert validate_run_evidence_bundle(signed(build(), "metric_snapshot", part, name, value)) == REFUSED


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_rate_that_is_no_number_is_refused_and_does_not_break_the_check(value):
    bundle = bundle_of()
    bundle["metric_snapshot"]["values"]["pass_rate"] = value
    assert validate_run_evidence_bundle(bundle) == REFUSED


@pytest.mark.parametrize(("name", "accepted", "refused"), [("pass_rate", 50.15, 50.16), ("total_tests", 4, 5)])
def test_a_total_or_a_rate_must_follow_from_the_counts(name, accepted, refused):
    values = ("metric_snapshot", "values", name)
    assert validate_run_evidence_bundle(signed(bundle_of(), *values, accepted)) == []
    assert validate_run_evidence_bundle(signed(bundle_of(), *values, refused)) == REFUSED


@pytest.mark.parametrize(("stored", "flag"), [({"total_tests": 9}, "outcome_total_mismatch"), ({"pass_rate": 99.0}, "pass_rate_mismatch")])
def test_a_run_whose_numbers_disagree_is_kept_only_with_the_note_that_says_so(stored, flag):
    data = {**_state()["test_run_data"], **stored}
    bundle = bundle_of(test_run_data=data)
    flags = bundle["metric_snapshot"]["quality_flags"]
    assert [item["severity"] for item in flags if item["code"] == flag] == ["error"]
    assert validate_run_evidence_bundle(bundle) == []
    without = [item for item in flags if item["code"] != flag]
    played_down = [{**item, "severity": "warning"} for item in flags]
    for changed in (without, played_down):
        assert validate_run_evidence_bundle(signed(bundle, "metric_snapshot", "quality_flags", changed)) == REFUSED


@pytest.mark.parametrize(("rate", "verdict"), [(-0.1, REFUSED), (0.0, []), (100.0, []), (100.2, REFUSED)])
def test_the_note_excuses_a_wrong_rate_but_not_an_impossible_one(rate, verdict):
    bundle = bundle_of(test_run_data={**_state()["test_run_data"], "pass_rate": 99.0})
    assert validate_run_evidence_bundle(signed(bundle, "metric_snapshot", "values", "pass_rate", rate)) == verdict


def test_a_run_in_which_nothing_ran_has_a_rate_of_zero():
    data = {"total_tests": 2, "passed_tests": 0, "failed_tests": 0, "broken_tests": 0, "skipped_tests": 2, "unknown_tests": 0}
    bundle = bundle_of(test_run_data={**data, "pass_rate": 0.0}, failed_test_ids=[], analyses={})
    assert validate_run_evidence_bundle(bundle) == []
    assert validate_run_evidence_bundle(signed(bundle, "metric_snapshot", "values", "pass_rate", 100.0)) == REFUSED


# ── whose evidence it is ─────────────────────────────────────────────────────


@pytest.mark.parametrize("path_and_value", [
    ("scope", "project_id", OTHER_PROJECT), ("scope", "test_run_id", OTHER_RUN), ("scope", "test_case_id", ""),
    ("scope", "test_case_id", GONE), ("scope", "suite_name", "checkout"), ("evidence_id", "a1"),
    ("authorization_status", "verified"),
], ids=lambda value: "/".join(str(part) or "empty" for part in value))
@pytest.mark.parametrize("build", [bundle_of, verified_bundle])
def test_evidence_of_another_project_run_or_test_is_refused(build, path_and_value):
    assert validate_run_evidence_bundle(signed(build(), "evidence_refs", 0, *path_and_value)) == REFUSED


@pytest.mark.parametrize(("name", "value"), [
    ("producer_pipeline_run_id", OTHER_PIPELINE), ("producer_pipeline_run_id", "pipeline-1"), ("artifact_id", "artifact-1"),
])
def test_verified_evidence_names_a_stored_artifact_of_this_pipeline(name, value):
    assert validate_run_evidence_bundle(signed(verified_bundle(), "evidence_refs", 0, name, value)) == REFUSED


@pytest.mark.parametrize("build", [bundle_of, verified_bundle])
def test_the_identities_of_a_bundle_are_never_empty_or_shortened(build):
    bundle = build()
    [(name, digest)] = list(bundle["specialist_payload_sha256"].items())[:1]
    assert validate_run_evidence_bundle(signed(bundle, "failed_test_ids", ["a", ""])) == REFUSED
    for value in (digest.upper(), digest[:63], "g" * 64):
        assert validate_run_evidence_bundle(signed(bundle, "specialist_payload_sha256", name, value)) == REFUSED
