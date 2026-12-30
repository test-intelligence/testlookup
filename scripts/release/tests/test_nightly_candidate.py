"""The nightly release run tests the newest main commit that has passed CI.

It used to test the newest commit, and stopped at the CI check whenever that
commit's CI was still running or had failed.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
OLD, MIDDLE, NEW = "a" * 40, "b" * 40, "c" * 40

# Answers ``gh api <path> [--jq <filter>]`` from files, as GitHub would.
FAKE_GH = """#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == api ]]
case "$2" in
  */actions/workflows/ci.yml/runs*) answer="$ANSWERS/runs.json" ;;
  */actions/artifacts?name=*) name="${2#*name=}"; answer="$ANSWERS/${name%%&*}.json" ;;
  *) echo "unexpected request: $2" >&2; exit 1 ;;
esac
echo "$2" >> "$ANSWERS/requests"
if [[ "${3:-}" == --jq ]]; then jq -r "$4" "$answer"; else cat "$answer"; fi
"""


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture
def select(tmp_path):
    if not (shutil.which("bash") and shutil.which("jq")) or os.name == "nt":
        pytest.skip("needs bash and jq")
    (step,) = workflow("release-e2e-nightly.yml")["jobs"]["candidate"]["steps"]
    commands = tmp_path / "bin"
    commands.mkdir()
    (commands / "gh").write_text(FAKE_GH, encoding="utf-8")
    (commands / "gh").chmod(0o755)

    def run(runs, artifacts):
        """``runs`` are (number, commit); ``artifacts`` maps a commit to the expiry of each manifest."""
        answer = {"workflow_runs": [{"run_number": number, "head_sha": sha} for number, sha in runs]}
        (tmp_path / "runs.json").write_text(json.dumps(answer), encoding="utf-8")
        for _, sha in runs:
            kept = {"artifacts": [{"expired": expired} for expired in artifacts.get(sha, [])]}
            (tmp_path / f"verified-images-{sha}.json").write_text(json.dumps(kept), encoding="utf-8")
        output = tmp_path / "output"
        output.write_text("", encoding="utf-8")
        result = subprocess.run(
            ["bash", "-c", step["run"]],
            env={
                "PATH": f"{commands}{os.pathsep}{os.environ['PATH']}",
                "ANSWERS": str(tmp_path),
                "GITHUB_REPOSITORY": "example/project",
                "GITHUB_SHA": NEW,
                "GITHUB_OUTPUT": str(output),
                "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            },
            capture_output=True, text=True, timeout=30, check=False,
        )
        return result, output.read_text(encoding="utf-8")

    run.requests = tmp_path / "requests"
    run.summary = tmp_path / "summary"
    return run


def test_the_newest_commit_that_passed_is_tested(select):
    result, output = select([(1, OLD), (2, MIDDLE)], {OLD: [False], MIDDLE: [False]})
    assert result.returncode == 0, result.stderr
    assert output == f"source_sha={MIDDLE}\n"
    # The run says that it did not test the newest commit.
    assert MIDDLE in select.summary.read_text(encoding="utf-8") and NEW in select.summary.read_text(encoding="utf-8")


def test_only_successful_pushes_to_main_are_asked_for(select):
    select([(1, OLD)], {OLD: [False]})
    query = select.requests.read_text(encoding="utf-8").splitlines()[0].partition("?")[2].split("&")
    assert {"branch=main", "event=push", "status=success"} <= set(query)


@pytest.mark.parametrize("manifests", [[], [True]], ids=["none", "expired"])
def test_a_commit_without_a_usable_manifest_is_passed_over(select, manifests):
    result, output = select([(2, MIDDLE), (1, OLD)], {OLD: [False], MIDDLE: manifests})
    assert result.returncode == 0, result.stderr
    assert output == f"source_sha={OLD}\n"


@pytest.mark.parametrize("runs", [[], [(1, OLD)]], ids=["no-run", "no-manifest"])
def test_nothing_to_test_fails_the_night(select, runs):
    result, output = select(runs, {})
    assert result.returncode == 1 and output == ""
    assert "::error::" in result.stdout


def test_the_journeys_come_from_the_commit_under_test():
    verify = workflow("release-e2e-nightly.yml")["jobs"]["verify"]
    assert verify["needs"] == "candidate"
    assert verify["with"] == {
        "source_sha": "${{ needs.candidate.outputs.source_sha }}", "harness_from_source": True, "tier": "full",
    }
    release = workflow("release-e2e.yml")
    # Off unless asked for: a release and a run started by hand keep the workflow's own commit.
    assert release[True]["workflow_call"]["inputs"]["harness_from_source"]["default"] is False
    checkout = release["jobs"]["regression"]["steps"][0]
    assert checkout["with"]["ref"] == (
        "${{ inputs.harness_from_source && needs.verified.outputs.source_sha || '' }}"
    )
