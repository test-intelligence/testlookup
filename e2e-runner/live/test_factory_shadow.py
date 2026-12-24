"""Exercise the shadow publisher against the disposable upload worker and datastore."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "release"))
import factory_shadow as shadow

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]


def write_json(path, content):
    raw = json.dumps(content).encode()
    path.write_bytes(raw)
    return shadow.digest(raw)


@pytest.fixture
def project_keys(project, role_client):
    owner, project_id, name = project
    admin, _ = role_client("ADMIN")
    identity = owner.get("auth/me")
    assert identity.status_code == 200
    with ExitStack() as cleanup:
        keys = []
        for scope in ("project:write", "project:read"):
            response = admin.post(
                "keys",
                json={
                    "name": f"{name}-{scope.rsplit(':', 1)[1]}",
                    "project_id": project_id,
                    "target_user_id": identity.json()["id"],
                    "expires_days": 1,
                    "scopes": [scope],
                },
            )
            assert response.status_code == 201, (
                f"Disposable key HTTP {response.status_code}"
            )
            key = response.json()

            def revoke(key_id):
                deleted = admin.delete("keys/" + key_id)
                if deleted.status_code != 204:
                    raise AssertionError(
                        f"Disposable key cleanup HTTP {deleted.status_code}"
                    )

            cleanup.callback(revoke, key["id"])
            keys.append(key["raw_key"])
        yield keys


def test_factory_shadow_advisory_receipt(project, project_keys, tmp_path):
    """The isolated fixture supplies candidate proof. The TestLookup receipt and cases are real."""
    owner, project_id, _ = project
    origin = shadow.checked_origin(os.environ["TL_API"], disposable=True)
    paths = argparse.Namespace(
        **{
            key: tmp_path / (key + ".json")
            for key in ("candidate", "approval", "inventory", "manifest", "observed")
        }
    )
    paths.junit = tmp_path / "verification.xml"
    paths.image_lock = None
    suite = tmp_path / "test_scenarios.py"
    suite.write_text(
        "def test_control():\n    assert True\n\n"
        "def test_held_out():\n    assert False\n",
        encoding="utf-8",
    )
    producer = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(suite), f"--junitxml={paths.junit}"],
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""},
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert producer.returncode == 1 and paths.junit.is_file(), (
        "The verifier must emit one measured failure"
    )
    scope = {
        "schema_version": 1,
        "repository": "test-intelligence/testlookup",
        "repository_id": 100,
        "event": "pr_merge",
        "head_sha": "1" * 40,
        "base_sha": "2" * 40,
        "tested_sha": "3" * 40,
        "pr_number": 716,
        "build_run_id": 10,
        "verifier_repository": "example-qa/verifier",
        "verifier_workflow_id": 11,
        "verifier_run_id": 20,
        "verifier_attempt": 1,
        "verifier_revision": "4" * 40,
        "environment": "shadow",
        "project_id": project_id,
    }
    shard = "synthetic"
    requirements = {"test_control": "REQ-001", "test_held_out": "REQ-002"}
    inventory = {
        "schema_version": 1,
        "obligations": [
            {"scenario_id": name, "shard": shard, "trial": 1} for name in requirements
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
        "approval_revision": "pilot-1",
        "owner": "qa",
        "fixture_version": "fixture-1",
        "inventory_sha256": write_json(paths.inventory, inventory),
        "shard": shard,
        "trial": 1,
        "requirements": requirements,
    }
    scope["approval_sha256"] = write_json(paths.approval, approval)
    images = {
        component: {"source_ref": f"example.test/{component}@sha256:{digit * 64}"}
        for component, digit in {"backend": "a", "frontend": "b", "mcp": "c"}.items()
    }
    scope["release_sha256"] = write_json(
        paths.manifest,
        {
            "schema_version": 1,
            "source_sha": scope["tested_sha"],
            "version": "0.1.0",
            "images": images,
        },
    )
    raw = paths.junit.read_bytes()
    scope["junit_sha256"] = shadow.digest(raw)
    write_json(paths.candidate, scope)
    observed = {
        "schema_version": 1,
        "source_sha": scope["tested_sha"],
        "manifest_sha256": scope["release_sha256"],
        "backend_digest": "sha256:" + "a" * 64,
        "verifier_run_id": scope["verifier_run_id"],
        "verifier_attempt": scope["verifier_attempt"],
    }
    write_json(paths.observed, {**observed, "backend_digest": "sha256:" + "b" * 64})
    with pytest.raises(shadow.InputError, match="RUNTIME_IDENTITY_MISMATCH"):
        shadow.run_shadow(paths, origin, *project_keys)
    before = owner.get("runs", params={"project_id": project_id})
    assert before.status_code == 200 and before.json()["items"] == []

    write_json(paths.observed, observed)
    first, first_receipt = shadow.run_shadow(paths, origin, *project_keys)
    replay, replay_receipt = shadow.run_shadow(paths, origin, *project_keys)
    for summary in (first, replay):
        assert (summary["mode"], summary["upload_state"], summary["status"]) == (
            "advisory",
            "verified",
            "FAILED",
        )
        assert (
            summary["counts"]["first_passed"],
            summary["counts"]["first_failed"],
        ) == (1, 1)
        assert summary["failed_requirements"] == ["REQ-002"]
        assert "test_held_out" not in json.dumps(summary)
    for field in ("task_id", "run_id"):
        assert first_receipt[field] == replay_receipt[field]

    # A new report for the same logical delivery must be rejected, even if its
    # normalized cases and their counts are unchanged.
    changed = raw + b"\n"
    paths.junit.write_bytes(changed)
    scope["junit_sha256"] = shadow.digest(changed)
    write_json(paths.candidate, scope)
    with pytest.raises(shadow.InputError, match="UPLOAD_CONFLICT"):
        shadow.run_shadow(paths, origin, *project_keys)
    after = owner.get("runs", params={"project_id": project_id})
    assert after.status_code == 200
    assert [row["id"] for row in after.json()["items"]] == [first_receipt["run_id"]]
