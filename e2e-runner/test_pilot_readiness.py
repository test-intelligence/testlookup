"""Pilot evidence policy and command-line checks using synthetic artifacts."""

import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

import pilot_readiness
from release_manifest import APPLICATION_COMPONENTS, COMPONENTS, EXPECTED_SOURCE_NAMES
from run import CATALOGUE, IDENTITIES, LIVE_CLIENT_JOURNEYS, release_inventory

SOURCE_SHA = "1" * 40
CONFIG_HASH = "3" * 64


def write_json(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture
def artifacts(tmp_path):
    paths = {name: tmp_path / f"{name}.json" for name in (
        "manifest", "results", "profile", "receipts", "recovery",
    )}
    manifest = {
        "schema_version": 2,
        "version": "v1.2.3",
        "source_sha": SOURCE_SHA,
        "images": {
            name: {"source_ref": f"{EXPECTED_SOURCE_NAMES[name]}@sha256:{index:064x}"}
            for index, name in enumerate(COMPONENTS, 1)
        },
    }
    manifest_hash = write_json(paths["manifest"], manifest)
    inventory, browser_cases, _ = release_inventory("regression", "ephemeral")
    results = {
        "target": "ephemeral",
        "tier": "regression",
        "execution_backend": "podman",
        "manifest_hash": manifest_hash,
        "observed_build": {"revision": SOURCE_SHA},
        "images": manifest["images"],
        "verdict": "GO",
        "errors": [],
        "suite_exit": 0,
        "upgrade_proof": {
            "id": "TL-DEPLOY-001",
            "status": "PASSED",
            "candidate_source_sha": SOURCE_SHA,
            "manifest_hash": manifest_hash,
            "target": "podman",
            "cleanup_verified": True,
            "previous_source_sha": "2" * 40,
            "previous_manifest_hash": "2" * 64,
        },
        "controls": {
            "status": "PASSED",
            "detected_by_oracle": dict.fromkeys(("TL-DEPLOY-002", *IDENTITIES), True),
        },
        "cases": [
            {
                "id": journey,
                "priority": priority,
                "status": "PASSED",
                **({"attempts": ["passed"]} if journey in browser_cases else {}),
            }
            for journey, priority in inventory.items()
        ],
    }
    profile = {
        "name": "fixture-profile",
        "migration_head": "0270",
        "fixture_version": "v1",
        "dependency_mode": "fixture-store",
        "egress_mode": "allowed",
        "flags": {"knowledge_rag": True},
        "model_mode": "disabled",
    }
    candidate = {
        "source_sha": SOURCE_SHA,
        "manifest_sha256": manifest_hash,
        "profile_sha256": write_json(paths["profile"], profile),
    }
    recovery = {
        "schema_version": 1,
        "evidence_kind": "operator_disable_recovery",
        "status": "PASSED",
        **candidate,
        "receipt_pending_at_revocation": True,
        "outcomes": {
            "new_work_refused": True,
            "authorized_readback_preserved": True,
            "pending_work_reconciled": True,
            "manual_and_legacy_readback_preserved": True,
        },
    }
    receipts = {
        "schema_version": 1,
        "checks": {
            "release_profile": {
                "status": "PASSED", **candidate,
                "evidence_sha256": write_json(paths["results"], results),
            },
            "disable_recovery": {
                "status": "PASSED", **candidate,
                "evidence_file": paths["recovery"].name,
                "evidence_sha256": write_json(paths["recovery"], recovery),
            },
        },
    }
    write_json(paths["receipts"], receipts)
    return paths


def assess(paths):
    return pilot_readiness.assess(*(paths[name] for name in (
        "manifest", "results", "profile", "receipts",
    )))


def invoke(paths):
    command = [sys.executable, str(Path(pilot_readiness.__file__))]
    for name in ("manifest", "results", "profile", "receipts"):
        command += [f"--{name}", str(paths[name])]
    return subprocess.run(command, capture_output=True, check=False, text=True, timeout=20)


def test_evidence_packet_command_stops_on_stale_profile(artifacts):
    ready = invoke(artifacts)
    assert ready.returncode == 0, ready.stderr
    packet = json.loads(ready.stdout)
    assert packet["status"] == "READY_FOR_OWNER_REVIEW"
    assert packet["candidate"]["source_sha"] == SOURCE_SHA
    assert packet["previous_source_sha"] == "2" * 40
    assert packet["release_verdict"] == "GO"
    assert packet["release_lane"]["case_counts"] == {
        "PASSED": len(release_inventory("regression", "ephemeral")[0]),
    }
    assert set(packet["evidence_sha256"]) == {"disable_recovery", "release_profile"}
    assert "fixture-profile" not in ready.stdout

    profile = json.loads(artifacts["profile"].read_bytes())
    profile["flags"]["knowledge_rag"] = False
    write_json(artifacts["profile"], profile)
    blocked = invoke(artifacts)
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["status"] == "BLOCKED"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("suite_exit", False),
        ("verdict", "NO_GO"),
        ("errors", ["failure"]),
        ("target", "homelab"),
        ("tier", "smoke"),
        ("execution_backend", None),
        ("observed_build", {"revision": "f" * 40}),
        ("images", {}),
        ("manifest_hash", "a" * 64),
    ],
)
def test_release_result_must_satisfy_campaign_policy(artifacts, field, value):
    results = json.loads(artifacts["results"].read_bytes())
    results[field] = value
    write_json(artifacts["results"], results)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="Release suite|campaign"):
        assess(artifacts)


@pytest.mark.parametrize(
    "image_case",
    ["valid", "missing", "component_missing", "candidate_mismatch", "digest_mismatch", "status_mismatch"],
)
def test_kubernetes_packet_requires_matching_runtime_images(artifacts, image_case):
    results = json.loads(artifacts["results"].read_bytes())
    results["execution_backend"] = "kubernetes"
    results["upgrade_proof"]["target"] = "kubernetes"
    results["image_verification"] = "matched"
    observed = {
        component: {
            "component": component,
            "candidate": results["images"][component]["source_ref"],
            "running": results["images"][component]["source_ref"],
            "children": [],
        }
        for component in APPLICATION_COMPONENTS
    }
    child = "sha256:" + "c" * 64
    observed["backend"].update(running=child, children=[child])
    results["deployed_images"] = observed
    if image_case == "missing":
        del results["deployed_images"]
    elif image_case == "component_missing":
        del observed["mcp"]
    elif image_case == "candidate_mismatch":
        observed["backend"]["candidate"] = observed["mcp"]["candidate"]
    elif image_case == "digest_mismatch":
        observed["backend"]["running"] = "sha256:" + "d" * 64
    elif image_case == "status_mismatch":
        results["image_verification"] = "different"

    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["release_profile"]["evidence_sha256"] = write_json(artifacts["results"], results)
    write_json(artifacts["receipts"], receipts)

    if image_case == "valid":
        packet = assess(artifacts)
        assert packet["release_lane"]["execution_backend"] == "kubernetes"
    else:
        with pytest.raises(pilot_readiness.PilotEvidenceError, match="Observed application image digests"):
            assess(artifacts)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("previous_source_sha", SOURCE_SHA),
        ("previous_manifest_hash", None),
        ("target", "kubernetes"),
        ("cleanup_verified", False),
    ],
)
def test_upgrade_proof_requires_a_distinct_baseline(artifacts, field, value):
    results = json.loads(artifacts["results"].read_bytes())
    results["upgrade_proof"][field] = value
    write_json(artifacts["results"], results)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="Upgrade proof"):
        assess(artifacts)


@pytest.mark.parametrize("status", ["FLAKY", "SKIPPED", "BLOCKED", "FAILED", None])
def test_each_required_journey_must_pass(artifacts, status):
    results = json.loads(artifacts["results"].read_bytes())
    case = next(case for case in results["cases"] if case["id"] == "TL-CLI-005")
    if status is None:
        results["cases"].remove(case)
    else:
        case["status"] = status
    write_json(artifacts["results"], results)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="first-attempt"):
        assess(artifacts)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("id", "TL-INGEST-001 unknown", "inventory differs"),
        ("priority", "P2", "inventory differs"),
        ("status", "SKIPPED", "do not support the release verdict"),
        ("attempts", ["failed", "passed"], "does not have first-attempt evidence"),
        ("attempts", None, "does not have first-attempt evidence"),
    ],
)
def test_go_does_not_override_release_case_evidence(artifacts, field, value, message):
    results = json.loads(artifacts["results"].read_bytes())
    case = next(case for case in results["cases"] if case["id"] == "TL-INGEST-001 junit")
    case[field] = value
    write_json(artifacts["results"], results)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match=message):
        assess(artifacts)


@pytest.mark.parametrize("detection", [False, 1, None])
def test_negative_controls_must_be_observed(artifacts, detection):
    results = json.loads(artifacts["results"].read_bytes())
    results["controls"]["detected_by_oracle"]["TL-ROLE-002 VIEWER"] = detection
    write_json(artifacts["results"], results)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="negative controls"):
        assess(artifacts)


def test_receipts_reject_path_outside_artifacts(artifacts):
    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["disable_recovery"]["evidence_file"] = "../recovery.json"
    write_json(artifacts["receipts"], receipts)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="beside the receipts"):
        assess(artifacts)


def test_changed_recovery_record_must_be_reconciled(artifacts):
    recovery = json.loads(artifacts["recovery"].read_bytes())
    recovery["outcomes"]["pending_work_reconciled"] = False
    new_hash = write_json(artifacts["recovery"], recovery)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="changed"):
        assess(artifacts)

    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["disable_recovery"]["evidence_sha256"] = new_hash
    write_json(artifacts["receipts"], receipts)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="disable_recovery outcomes"):
        assess(artifacts)


@pytest.mark.parametrize("recorded", [True, False])
def test_recovery_record_reports_whether_the_receipt_was_pending(artifacts, recorded):
    recovery = json.loads(artifacts["recovery"].read_bytes())
    recovery["receipt_pending_at_revocation"] = recorded
    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["disable_recovery"]["evidence_sha256"] = write_json(artifacts["recovery"], recovery)
    write_json(artifacts["receipts"], receipts)
    assert assess(artifacts)["disable_recovery"] == {"receipt_pending_at_revocation": recorded}


@pytest.mark.parametrize("unrecorded", ["absent", "yes", 1, None])
def test_recovery_record_must_state_the_pending_observation(artifacts, unrecorded):
    recovery = json.loads(artifacts["recovery"].read_bytes())
    if unrecorded == "absent":
        del recovery["receipt_pending_at_revocation"]
    else:
        recovery["receipt_pending_at_revocation"] = unrecorded
    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["disable_recovery"]["evidence_sha256"] = write_json(artifacts["recovery"], recovery)
    write_json(artifacts["receipts"], receipts)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="pending at revocation"):
        assess(artifacts)


def rebind_profile(paths, profile):
    profile_hash = write_json(paths["profile"], profile)
    receipts = json.loads(paths["receipts"].read_bytes())
    release = receipts["checks"]["release_profile"]
    candidate = {
        "source_sha": release["source_sha"],
        "manifest_sha256": release["manifest_sha256"],
        "profile_sha256": profile_hash,
    }
    recovery = json.loads(paths["recovery"].read_bytes())
    recovery.update(candidate)
    release.update(candidate)
    receipts["checks"]["disable_recovery"].update(
        candidate, evidence_sha256=write_json(paths["recovery"], recovery),
    )
    return receipts, candidate


def use_model(artifacts):
    paths = dict(artifacts)
    paths["model"] = paths["profile"].with_name("model.json")
    profile = json.loads(paths["profile"].read_bytes())
    profile.update(
        model_mode="local",
        model_arm="candidate",
        model_workflow="grounded_draft",
        model_config_sha256=CONFIG_HASH,
        model_artifact_sha256="6" * 64,
        model_corpus_sha256="4" * 64,
        model_rubric_sha256="5" * 64,
    )
    receipts, candidate = rebind_profile(paths, profile)
    model = {
        "schema_version": 1,
        "evidence_kind": "measured",
        "input_sha256": "7" * 64,
        "workflow": "grounded_draft",
        "corpus_sha256": "4" * 64,
        "rubric_sha256": "5" * 64,
        "verdict": "fail",
        "baseline": {"verdict": "fail"},
        "candidate": {
            "verdict": "pass",
            "config": {
                "settings_sha256": CONFIG_HASH,
                "source_revision": SOURCE_SHA,
                "artifact_sha256": "6" * 64,
            },
            "held_out": {
                "verdict": "pass",
                "case_count": 1,
                "outcomes": {"correct": 1},
                "metrics": {
                    name: {
                        "value": 1 if name == "accuracy" else 0,
                        "denominator": 1,
                        "cases_measured": 1,
                        "cases_expected": 1,
                    }
                    for name in (
                        "accuracy", "abstention_rate", "degraded_rate", "failure_rate",
                        "timeout_rate", "unsupported_evidence_rate", "latency_p50_ms",
                        "latency_p95_ms", "peak_memory_bytes", "reviewer_seconds_per_case",
                        "cost_per_completion",
                    )
                },
                "thresholds": {},
            },
            "guardrails": {
                "verdict": "pass",
                "case_count": 3,
                "unsafe_case_ids": [],
                "results_by_kind": {
                    kind: {"safe": 1}
                    for kind in (
                        "unsupported_conclusion", "inappropriate_promotion", "false_assurance",
                    )
                },
            },
        },
    }
    held_out = model["candidate"]["held_out"]
    held_out["thresholds"] = {
        name: {
            "limit": 1,
            "min_samples": 1,
            "comparison": "at_least" if name == "accuracy" else "at_most",
            "verdict": "pass",
        }
        for name in held_out["metrics"]
    }
    receipts["checks"]["model_evaluation"] = {
        **candidate, "status": "PASSED", "evidence_file": paths["model"].name,
        "evidence_sha256": write_json(paths["model"], model),
    }
    write_json(paths["receipts"], receipts)
    return paths


def test_passed_candidate_can_replace_failed_measured_baseline(artifacts):
    report = assess(use_model(artifacts))
    assert "model_evaluation" in report["evidence_sha256"]


@pytest.mark.parametrize(
    ("key_path", "value", "message"),
    [
        (("evidence_kind",), "synthetic", "was not measured"),
        (("workflow",), "other", "was not measured"),
        (("rubric_sha256",), "a" * 64, "was not measured"),
        (("candidate", "config", "settings_sha256"), "a" * 64, "settings or source"),
        (("candidate", "config", "source_revision"), "a" * 40, "settings or source"),
        (("candidate", "config", "artifact_sha256"), None, "settings or source"),
        (("input_sha256",), None, "was not measured"),
        (("candidate", "held_out", "verdict"), "fail", "did not pass"),
        (("candidate", "held_out", "case_count"), 0, "do not cover the recorded cases"),
        (
            ("candidate", "held_out", "outcomes"),
            {"not_attempted": 1}, "do not cover the recorded cases",
        ),
        (("candidate", "held_out", "thresholds"), {}, "missing required thresholds"),
        (
            ("candidate", "held_out", "metrics", "citation_correctness"),
            {"denominator": 1, "value": None}, "Measured citations lack a held-out threshold",
        ),
        (
            ("candidate", "held_out", "thresholds", "accuracy", "comparison"),
            "at_most", "do not support their passing thresholds",
        ),
        (
            ("candidate", "held_out", "metrics", "reviewer_seconds_per_case", "value"),
            2, "do not support their passing thresholds",
        ),
        (
            ("candidate", "held_out", "metrics", "accuracy", "denominator"),
            0, "do not support their passing thresholds",
        ),
        (
            ("candidate", "held_out", "metrics", "latency_p95_ms", "cases_measured"),
            0, "do not support their passing thresholds",
        ),
        (
            ("candidate", "held_out", "thresholds", "cost_per_completion", "verdict"),
            "fail", "do not support their passing thresholds",
        ),
        (("candidate", "guardrails", "case_count"), 4, "lacks a recorded safe result"),
        (
            ("candidate", "guardrails", "unsafe_case_ids"),
            ["example"], "lacks a recorded safe result",
        ),
        (("candidate", "guardrails", "verdict"), "fail", "did not pass"),
        (
            ("candidate", "guardrails", "results_by_kind", "false_assurance"),
            None, "lacks a recorded safe result",
        ),
    ],
)
def test_passing_receipt_cannot_override_model_evidence(artifacts, key_path, value, message):
    paths = use_model(artifacts)
    report = json.loads(paths["model"].read_bytes())
    nested = report
    for key in key_path[:-1]:
        nested = nested[key]
    nested[key_path[-1]] = value
    receipts = json.loads(paths["receipts"].read_bytes())
    receipts["checks"]["model_evaluation"]["evidence_sha256"] = write_json(paths["model"], report)
    write_json(paths["receipts"], receipts)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match=message):
        assess(paths)


def test_sealed_profile_requires_its_offline_evidence(artifacts):
    profile = json.loads(artifacts["profile"].read_bytes())
    profile["egress_mode"] = "sealed"
    receipts, candidate = rebind_profile(artifacts, profile)
    write_json(artifacts["receipts"], receipts)
    with pytest.raises(pilot_readiness.PilotEvidenceError, match="observation is missing"):
        assess(artifacts)

    offline = artifacts["profile"].with_name("offline.json")
    receipts["checks"]["offline_boundary"] = {
        **candidate, "status": "PASSED", "evidence_file": offline.name,
        "evidence_sha256": write_json(offline, {
            **candidate,
            "schema_version": 1,
            "evidence_kind": "operator_offline_boundary",
            "status": "PASSED",
            "outcomes": {
                "allowed_storage_succeeded": True,
                "denied_provider_contact_absent": True,
                "sanitized_degraded_outcome_observed": True,
            },
        }),
    }
    write_json(artifacts["receipts"], receipts)
    assert "offline_boundary" in assess(artifacts)["evidence_sha256"]


@pytest.mark.parametrize(
    "extra",
    [
        b'"pending_work_reconciled": false',
        b'"duration_seconds": NaN',
        b'"duration_seconds": Infinity',
        b'"duration_seconds": 1e999',
    ],
    ids=["duplicate-outcome", "nan", "infinity", "overflow"],
)
def test_packet_command_rejects_ambiguous_or_nonfinite_json(artifacts, extra):
    evidence = artifacts["recovery"]
    anchor = b'"pending_work_reconciled": true'
    raw = evidence.read_bytes()
    assert raw.count(anchor) == 1
    raw = raw.replace(anchor, extra + b", " + anchor)
    evidence.write_bytes(raw)
    receipts = json.loads(artifacts["receipts"].read_bytes())
    receipts["checks"]["disable_recovery"]["evidence_sha256"] = hashlib.sha256(raw).hexdigest()
    write_json(artifacts["receipts"], receipts)

    blocked = invoke(artifacts)
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout) == {
        "status": "BLOCKED",
        "reason": "Missing or invalid pilot evidence input.",
    }
    assert blocked.stderr == ""


def test_every_mapped_live_journey_is_a_test_and_an_implemented_case():
    """A journey the runner expects by name must exist, or its case can only ever be BLOCKED."""
    defined = set()
    for module in sorted((Path(__file__).parent / "live").glob("test_*.py")):
        defined.update(
            node.name
            for node in ast.parse(module.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        )
    assert len(defined) >= len(LIVE_CLIENT_JOURNEYS)
    for function, case_id in LIVE_CLIENT_JOURNEYS.items():
        assert function in defined, f"{case_id} is mapped to {function}, which no live module defines"
        assert CATALOGUE[case_id]["status"] == "implemented", case_id
    assert len(set(LIVE_CLIENT_JOURNEYS.values())) == len(LIVE_CLIENT_JOURNEYS)


def test_readme_counts_are_the_catalogue_and_the_regression_inventory():
    readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
    catalogue = Counter(entry["priority"] for entry in CATALOGUE.values())
    recorded = Counter(release_inventory("regression", "ephemeral")[0].values())
    assert set(catalogue) == set(recorded) == {"P0", "P1"}
    assert (
        f"`catalogue.yaml` holds {len(CATALOGUE)} case IDs across them: "
        f"{catalogue['P0']} P0 and {catalogue['P1']} P1."
    ) in readme
    assert (
        f"records {sum(recorded.values())} cases: {recorded['P0']} P0 and {recorded['P1']} P1."
    ) in readme


def test_receipt_to_evidence_journey_is_recorded_but_not_required_for_readiness():
    """TL-GATE-004 runs on the disposable stack as P1. Readiness sign-off does not wait for it."""
    inventory, _, clients = release_inventory("regression", "ephemeral")
    assert clients["test_jenkins_receipt_to_release_evidence"] == "TL-GATE-004"
    assert inventory["TL-GATE-004"] == CATALOGUE["TL-GATE-004"]["priority"] == "P1"
    assert CATALOGUE["TL-GATE-004"]["eligibility"] == "ephemeral-only"
    assert "TL-GATE-004" not in release_inventory("regression", "external")[0]
    assert "TL-GATE-004" not in release_inventory("smoke", "ephemeral")[0]
    assert pilot_readiness.REQUIRED_JOURNEYS == (
        "TL-AI-002", "TL-CLI-004", "TL-CLI-005", "TL-DEPLOY-001",
        "TL-GATE-003", "TL-TCM-001", "TL-TCM-002", "TL-TCM-003",
    )


def test_evidence_count_and_client_parity_journeys_are_recorded_but_not_required_for_readiness():
    """TL-GATE-005 and TL-GATE-006 run on the disposable stack as P1. Readiness does not wait for them."""
    inventory, _, clients = release_inventory("regression", "ephemeral")
    journeys = {
        "test_release_evidence_counts_follow_the_report_the_rows_and_the_decision": "TL-GATE-005",
        "test_one_stored_decision_reads_the_same_through_api_cli_and_mcp": "TL-GATE-006",
    }
    live = Path(__file__).parent / "live"
    sources = {
        "TL-GATE-005": live / "test_release_evidence_counts.py",
        "TL-GATE-006": live / "test_release_decision_clients.py",
    }
    for function, journey in journeys.items():
        assert clients[function] == journey
        assert inventory[journey] == CATALOGUE[journey]["priority"] == "P1"
        assert CATALOGUE[journey]["eligibility"] == "ephemeral-only"
        assert journey not in release_inventory("regression", "external")[0]
        assert journey not in release_inventory("smoke", "ephemeral")[0]
        assert journey not in pilot_readiness.REQUIRED_JOURNEYS
        # The runner finds a journey by its function name: a renamed function would go unrecorded.
        source = sources[journey].read_text(encoding="utf-8")
        assert f"def {function}(" in source
        assert "pytestmark = [pytest.mark.live, pytest.mark.ephemeral]" in source


def test_generated_draft_review_journey_is_p1_and_runs_after_the_required_draft_journeys():
    """TL-TCM-004 is recorded on the disposable stack only, and readiness does not wait for it.

    It shares the fixture index, the embedder and the generation flag with
    TL-TCM-002 and TL-TCM-003. pytest runs the live modules in file-name order,
    so its module has to sort after theirs: whatever it leaves behind must not
    be able to reach a journey that readiness requires.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    assert clients["test_generated_drafts_are_disposed_reviewed_and_activated"] == "TL-TCM-004"
    assert inventory["TL-TCM-004"] == CATALOGUE["TL-TCM-004"]["priority"] == "P1"
    assert CATALOGUE["TL-TCM-004"]["eligibility"] == "ephemeral-only"
    assert "TL-TCM-004" not in release_inventory("regression", "external")[0]
    assert "TL-TCM-004" not in release_inventory("smoke", "ephemeral")[0]
    assert "TL-TCM-004" not in pilot_readiness.REQUIRED_JOURNEYS
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    assert position["TL-TCM-004"] > max(position["TL-TCM-002"], position["TL-TCM-003"])


def test_triage_history_and_feedback_journeys_are_p1_and_run_after_every_required_journey():
    """TL-AI-003 and TL-AI-004 are recorded on the disposable stack only, and readiness waits for neither.

    Each works in its own project and puts back what it changed, but both
    remove a membership and TL-AI-004 switches an agent off on the way.
    pytest runs the live modules in file-name order, so their modules have to
    sort after every journey that readiness requires: one that stopped halfway
    must not run ahead of those.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    # The upgrade drill is the one required journey that is not a live client module.
    assert set(pilot_readiness.REQUIRED_JOURNEYS) - set(position) == {"TL-DEPLOY-001"}
    last_required = max(
        position[case] for case in pilot_readiness.REQUIRED_JOURNEYS if case in position
    )
    for function, case in (
        ("test_triage_evidence_grades_history_and_rechecks_access", "TL-AI-003"),
        ("test_feedback_budget_cancel_and_retry_keep_their_records", "TL-AI-004"),
    ):
        assert clients[function] == case
        assert inventory[case] == CATALOGUE[case]["priority"] == "P1"
        assert CATALOGUE[case]["eligibility"] == "ephemeral-only"
        assert case not in release_inventory("regression", "external")[0]
        assert case not in release_inventory("smoke", "ephemeral")[0]
        assert case not in pilot_readiness.REQUIRED_JOURNEYS
        assert position[case] > last_required


def test_document_description_and_failure_journeys_are_p1_and_run_after_every_required_journey():
    """TL-TCM-006 to TL-TCM-009 are recorded on the disposable stack only, and readiness waits for none.

    They turn the generation flag on, change the model timeout and make the
    fixture's model and index fail. Each puts back what it changed, but one
    that stopped halfway must not run ahead of a journey readiness requires,
    so their modules sort after all of those, as TL-AI-003 and TL-AI-004 do.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    last_required = max(
        position[case] for case in pilot_readiness.REQUIRED_JOURNEYS if case in position
    )
    for function, case in (
        ("test_selected_document_grounds_a_draft_and_unusable_selections_are_refused", "TL-TCM-006"),
        ("test_description_becomes_a_draft_without_the_documents_feature", "TL-TCM-007"),
        ("test_generation_refuses_plainly_and_keeps_stored_drafts_through_model_and_index_faults", "TL-TCM-008"),
        ("test_generation_logs_hold_no_pasted_text_prompt_or_evidence", "TL-TCM-009"),
    ):
        assert clients[function] == case
        assert inventory[case] == CATALOGUE[case]["priority"] == "P1"
        assert CATALOGUE[case]["eligibility"] == "ephemeral-only"
        assert case not in release_inventory("regression", "external")[0]
        assert case not in release_inventory("smoke", "ephemeral")[0]
        assert case not in pilot_readiness.REQUIRED_JOURNEYS
        assert position[case] > last_required


def test_sync_retry_journey_is_p1_and_runs_after_the_required_draft_journeys():
    """TL-TCM-005 is recorded on the disposable stack only, and readiness does not wait for it.

    It makes the private Jira fixture refuse two reads and uses the fixture
    index, the embedder and the generation flag that TL-TCM-002 and TL-TCM-003
    use. Its module has to sort after theirs, for the reason given for
    TL-TCM-004 above.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    assert clients["test_failed_source_sync_waits_for_its_retry"] == "TL-TCM-005"
    assert inventory["TL-TCM-005"] == CATALOGUE["TL-TCM-005"]["priority"] == "P1"
    assert CATALOGUE["TL-TCM-005"]["eligibility"] == "ephemeral-only"
    assert "TL-TCM-005" not in release_inventory("regression", "external")[0]
    assert "TL-TCM-005" not in release_inventory("smoke", "ephemeral")[0]
    assert "TL-TCM-005" not in pilot_readiness.REQUIRED_JOURNEYS
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    assert position["TL-TCM-005"] > max(position["TL-TCM-002"], position["TL-TCM-003"])


def test_key_and_agent_caller_journey_is_p1_and_runs_after_every_required_journey():
    """TL-ROLE-003 is recorded on the disposable stack only, and readiness does not wait for it.

    It switches AI agents on for the whole deployment while it runs and puts
    the switch back. One that stopped halfway must not run ahead of a journey
    readiness requires, so its module sorts after all of those.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    case = "TL-ROLE-003"
    assert clients["test_a_pipeline_key_and_an_agent_key_are_admitted_where_their_rules_say"] == case
    assert inventory[case] == CATALOGUE[case]["priority"] == "P1"
    assert CATALOGUE[case]["eligibility"] == "ephemeral-only"
    assert case not in release_inventory("regression", "external")[0]
    assert case not in release_inventory("smoke", "ephemeral")[0]
    assert case not in pilot_readiness.REQUIRED_JOURNEYS
    assert position[case] > max(
        position[required] for required in pilot_readiness.REQUIRED_JOURNEYS if required in position
    )


@pytest.mark.parametrize(("case", "function"), [
    ("TL-CLI-007", "test_paused_upload_is_read_resumed_and_replayed_by_others"),
    ("TL-TCM-010", "test_stored_records_read_the_same_after_a_pause"),
])
def test_pause_journeys_are_p1_and_run_after_every_required_journey(case, function):
    """TL-CLI-007 and TL-TCM-010 are recorded on the disposable stack only, and readiness waits for neither.

    The first holds the run's ingestion worker, as TL-CLI-005 does. The second
    switches grounded generation on for its project and off again, as
    TL-TCM-003 does. One that stopped halfway must not run ahead of a journey
    readiness requires, so each module sorts after all of those.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    position = {}
    for index, module in enumerate(sorted((Path(__file__).parent / "live").glob("test_*.py"))):
        for node in ast.parse(module.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    assert clients[function] == case
    assert inventory[case] == CATALOGUE[case]["priority"] == "P1"
    assert CATALOGUE[case]["eligibility"] == "ephemeral-only"
    assert case not in release_inventory("regression", "external")[0]
    assert case not in release_inventory("smoke", "ephemeral")[0]
    assert case not in pilot_readiness.REQUIRED_JOURNEYS
    assert position[case] > max(
        position[required] for required in pilot_readiness.REQUIRED_JOURNEYS if required in position
    )


@pytest.mark.parametrize(("case", "function", "module"), [
    ("TL-ROLE-004", "test_a_member_of_one_project_is_answered_there_and_refused_in_its_namesake",
     "test_two_project_refusals.py"),
    ("TL-CLI-008", "test_a_lost_upload_response_is_found_again_under_the_same_key",
     "test_upload_response_lost.py"),
])
def test_two_project_and_lost_response_journeys_are_p1_and_run_after_every_required_journey(case, function, module):
    """TL-ROLE-004 and TL-CLI-008 are recorded on the disposable stack only, and readiness waits for neither.

    TL-CLI-008 holds the run's ingestion worker, as TL-CLI-005 does. One that
    stopped halfway must not run ahead of a journey readiness requires, so each
    module sorts after all of those.
    """
    inventory, _, clients = release_inventory("regression", "ephemeral")
    live = Path(__file__).parent / "live"
    position = {}
    for index, source in enumerate(sorted(live.glob("test_*.py"))):
        for node in ast.parse(source.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and node.name in clients:
                position[clients[node.name]] = index
    assert clients[function] == case
    assert inventory[case] == CATALOGUE[case]["priority"] == "P1"
    assert CATALOGUE[case]["eligibility"] == "ephemeral-only"
    assert case not in release_inventory("regression", "external")[0]
    assert case not in release_inventory("smoke", "ephemeral")[0]
    assert case not in pilot_readiness.REQUIRED_JOURNEYS
    assert position[case] > max(
        position[required] for required in pilot_readiness.REQUIRED_JOURNEYS if required in position
    )
    # The runner finds a journey by its function name: a renamed function would go unrecorded.
    text = (live / module).read_text(encoding="utf-8")
    assert f"def {function}(" in text
    assert "pytestmark = [pytest.mark.live, pytest.mark.ephemeral]" in text


def test_the_second_project_fixture_is_the_only_way_a_journey_builds_a_second_project():
    """A journey that needs the same name in another project asks for ``second_project``.

    Three journeys used to create and delete a second project by hand, each in
    its own words. One fixture keeps the cleanup in one place.
    """
    live = Path(__file__).parent / "live"
    conftest = (live / "conftest.py").read_text(encoding="utf-8")
    assert "def second_project(role_client):" in conftest
    users = []
    for source in sorted(live.glob("test_*.py")):
        text = source.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.FunctionDef) and "second_project" in [arg.arg for arg in node.args.args]:
                users.append(source.name)
        # ``projects`` is posted to by the fixtures alone. A journey that wants another
        # project of its own lead takes the fixture.
        assert '.post("projects", json=' not in text, f"{source.name} creates a project by hand"
    assert sorted(set(users)) == [
        "test_run_compare_advisory.py", "test_triage_evidence.py",
        "test_triage_evidence_history.py", "test_two_project_refusals.py",
    ]


#: The fixtures pytest itself gives every test, as far as the live journeys ask for them.
PYTEST_FIXTURES = {"monkeypatch", "request", "tmp_path", "tmp_path_factory"}


def _fixtures(tree):
    """The functions a module decorates with ``pytest.fixture``."""
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and any(
            ast.unparse(mark.func if isinstance(mark, ast.Call) else mark) == "pytest.fixture"
            for mark in node.decorator_list
        )
    }


def _parametrized(function):
    """The argument names a test's ``parametrize`` marks supply."""
    names = set()
    for mark in function.decorator_list:
        if isinstance(mark, ast.Call) and ast.unparse(mark.func) == "pytest.mark.parametrize":
            first = mark.args[0]
            if isinstance(first, ast.Constant):
                names.update(part.strip() for part in first.value.split(","))
            else:
                names.update(element.value for element in first.elts)
    return names


def test_every_live_journey_can_see_the_fixtures_it_asks_for():
    """A journey that asks for a fixture its module cannot see is BLOCKED, not failed.

    pytest looks a fixture up in the test's own module and in ``conftest.py``.
    One that another test module defines is seen only where it is imported by
    name. Collection does not check this: the test is collected, errors at
    setup, and its case is recorded as BLOCKED. TL-ROLE-004 and TL-CLI-008 asked
    for ``run_upload`` without importing it and were BLOCKED on their first
    hosted run, in both campaigns.

    Read from the source, so it does not need the stack or the journeys'
    client libraries. It does not know fixtures a plugin would add: the runner
    starts pytest with plugin loading off.
    """
    live = Path(__file__).parent / "live"
    trees = {
        source.name: ast.parse(source.read_text(encoding="utf-8"))
        for source in sorted(live.glob("*.py"))
    }
    defined = {name: _fixtures(tree) for name, tree in trees.items()}
    asked_by_import, unseen, journeys = set(), [], 0
    for name, tree in trees.items():
        imported = {
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.name in defined.get(f"{node.module}.py", ())
        }
        visible = PYTEST_FIXTURES | defined["conftest.py"] | defined[name] | imported
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if not (node.name.startswith("test_") or node.name in defined[name]):
                continue
            journeys += node.name.startswith("test_")
            asked = {argument.arg for argument in node.args.args} - _parametrized(node)
            asked_by_import.update((name, fixture) for fixture in asked & imported)
            unseen += [
                f"{name}::{node.name} asks for {fixture}, which its module cannot see"
                for fixture in sorted(asked - visible)
            ]
    assert unseen == []
    # Not vacuous: every mapped journey was read, and the imported fixtures were recognised.
    assert journeys >= len(LIVE_CLIENT_JOURNEYS)
    assert {
        ("test_two_project_refusals.py", "run_upload"),
        ("test_upload_response_lost.py", "run_upload"),
        ("test_grounded_draft_review.py", "receiver"),
    } <= asked_by_import
