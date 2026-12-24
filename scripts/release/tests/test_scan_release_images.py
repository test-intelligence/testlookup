"""Regression tests for the release-only immutable image scan gate."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest  # noqa: E402
import release_manifest  # noqa: E402
import scan_release_images as scanner  # noqa: E402


SOURCE_SHA = "a" * 40


def _manifest(path: Path) -> dict:
    document = release_manifest.create_manifest(
        source_sha=SOURCE_SHA,
        version="v1.2.3",
        images={
            component: (
                f"{release_manifest.EXPECTED_SOURCE_NAMES[component]}@sha256:{format(index, 'x') * 64}"
            )
            for index, component in enumerate(release_manifest.COMPONENTS, start=1)
        },
    )
    path.write_text(json.dumps(document), encoding="utf-8")
    return document


class FakeTrivy:
    def __init__(self, *, blocked: str | None = None, error: str | None = None):
        self.blocked = blocked
        self.error = error
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, command):
        command = tuple(command)
        self.commands.append(command)
        if command[1:] == ("--version",):
            return subprocess.CompletedProcess(command, 0, "Version: 0.74.0\n", "")
        image_ref = command[-1]
        component = next(
            name for name, source in release_manifest.EXPECTED_SOURCE_NAMES.items()
            if image_ref.split("@")[0] == source
        )
        output = Path(command[command.index("--output") + 1])
        if self.error == component:
            return subprocess.CompletedProcess(
                command, 2, "", "Authorization: Bearer secret-token\nregistry unavailable"
            )
        if command[command.index("--format") + 1] == "json":
            vulnerabilities = []
            if self.blocked == component:
                vulnerabilities = [{"VulnerabilityID": "CVE-TEST", "Severity": "HIGH", "FixedVersion": "2"}]
            output.write_text(json.dumps({"Results": [{"Vulnerabilities": vulnerabilities}]}), encoding="utf-8")
            return subprocess.CompletedProcess(command, 1 if vulnerabilities else 0, "", "")
        output.write_text(json.dumps({"bomFormat": "CycloneDX"}), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")


def test_scan_uses_every_exact_digest_and_writes_complete_evidence(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    manifest = _manifest(manifest_path)
    output = tmp_path / "evidence"
    trivy = FakeTrivy()

    assert scanner.scan_release(manifest_path, output, runner=trivy) == 0
    image_commands = [command for command in trivy.commands if len(command) > 2]
    assert len(image_commands) == 2 * len(release_manifest.COMPONENTS)
    vulnerability_commands = [command for command in image_commands if command[command.index("--format") + 1] == "json"]
    assert all("--ignore-unfixed" in command for command in vulnerability_commands)
    assert all(command[command.index("--severity") + 1] == "HIGH,CRITICAL" for command in vulnerability_commands)
    assert all(command[command.index("--exit-code") + 1] == "1" for command in vulnerability_commands)
    assert all(command[command.index("--timeout") + 1] == "3m" for command in image_commands)
    for component in release_manifest.COMPONENTS:
        expected = manifest["images"][component]["source_ref"]
        assert sum(command[-1] == expected for command in image_commands) == 2
        assert (output / f"{component}.vulnerabilities.json").is_file()
        assert (output / f"{component}.cyclonedx.json").is_file()
        assert "return_code: 0" in (output / f"{component}.vulnerabilities.log").read_text()
        assert "return_code: 0" in (output / f"{component}.sbom.log").read_text()
    assert json.loads((output / "summary.json").read_text())["result"] == "passed"
    assert (output / "release-manifest.json").is_file()
    assert (output / "trivy-version.txt").is_file()


@pytest.mark.parametrize("component", release_manifest.APPLICATION_COMPONENTS)
def test_a_finding_in_an_application_image_blocks_promotion(tmp_path: Path, component: str):
    manifest_path = tmp_path / "manifest.json"
    _manifest(manifest_path)
    output = tmp_path / "evidence"

    assert scanner.scan_release(manifest_path, output, runner=FakeTrivy(blocked=component)) == 1
    summary = json.loads((output / "summary.json").read_text())
    assert summary["result"] == "failed"
    assert summary["components"][component]["vulnerability_status"] == "blocked"
    assert summary["components"][component]["findings_block_promotion"] is True


@pytest.mark.parametrize("component", release_manifest.INFRASTRUCTURE_COMPONENTS)
def test_a_finding_in_a_third_party_image_is_reported_and_does_not_block(tmp_path: Path, capsys, component: str):
    """Only the publisher can fix it, and the newest tag can still carry it (chromadb/chroma 1.5.9)."""
    manifest_path = tmp_path / "manifest.json"
    _manifest(manifest_path)
    output = tmp_path / "evidence"

    assert scanner.scan_release(manifest_path, output, runner=FakeTrivy(blocked=component)) == 0
    summary = json.loads((output / "summary.json").read_text())
    assert summary["result"] == "passed"
    assert summary["components"][component]["vulnerability_status"] == "reported"
    assert summary["components"][component]["actionable_high_or_critical"] == 1
    assert summary["components"][component]["findings_block_promotion"] is False
    assert (output / f"{component}.vulnerabilities.json").is_file()
    assert f"{component}: reported, 1 fixed HIGH or CRITICAL" in capsys.readouterr().out


@pytest.mark.parametrize("component", release_manifest.INFRASTRUCTURE_COMPONENTS)
def test_a_third_party_image_that_cannot_be_scanned_still_blocks(tmp_path: Path, component: str):
    manifest_path = tmp_path / "manifest.json"
    _manifest(manifest_path)
    output = tmp_path / "evidence"

    assert scanner.scan_release(manifest_path, output, runner=FakeTrivy(error=component)) == 1
    summary = json.loads((output / "summary.json").read_text())
    assert summary["components"][component]["vulnerability_status"] == "scanner_error"


def test_one_policy_failure_still_scans_every_component(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    _manifest(manifest_path)
    output = tmp_path / "evidence"
    trivy = FakeTrivy(blocked="frontend")

    assert scanner.scan_release(manifest_path, output, runner=trivy) == 1
    summary = json.loads((output / "summary.json").read_text())
    assert summary["components"]["frontend"]["vulnerability_status"] == "blocked"
    assert summary["components"]["frontend"]["actionable_high_or_critical"] == 1
    assert set(summary["components"]) == set(release_manifest.COMPONENTS)
    assert len([command for command in trivy.commands if len(command) > 2]) == 2 * len(release_manifest.COMPONENTS)


def test_scanner_error_fails_closed_and_continues(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    _manifest(manifest_path)
    output = tmp_path / "evidence"
    trivy = FakeTrivy(error="backend")

    assert scanner.scan_release(manifest_path, output, runner=trivy) == 1
    summary = json.loads((output / "summary.json").read_text())
    assert summary["components"]["backend"]["vulnerability_status"] == "scanner_error"
    assert summary["components"]["backend"]["sbom_status"] == "scanner_error"
    assert summary["components"]["mcp"]["vulnerability_status"] == "passed"
    assert "registry unavailable" in (output / "backend.vulnerabilities.log").read_text()
    assert "secret-token" not in (output / "backend.vulnerabilities.log").read_text()


def test_release_workflow_gates_promotion_without_adding_pr_scan():
    root = Path(__file__).resolve().parents[3]
    release = (root / ".github/workflows/release.yml").read_text(encoding="utf-8")
    ci = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "  scan-verified-images:" in release
    # A failed image scan must still leave functional evidence for the release.
    functional = release.split("\n  functional-verification:", 1)[1].split("\n  promote:", 1)[0]
    assert 'tags: ["v*.*.*"]' in release
    assert "needs: [resolve-tag, verify]" in functional
    assert "uses: ./.github/workflows/release-e2e.yml" in functional
    assert "source_sha: ${{ needs.resolve-tag.outputs.source_sha }}" in functional
    promote = release.split("\n  promote:", 1)[1]
    assert "needs: [resolve-tag, verify, scan-verified-images, functional-verification]" in promote
    assert "needs.functional-verification.outputs.manifest_sha256" in promote
    assert "python3 scripts/release/scan_release_images.py" in release
    assert "if: always()" in release
    assert "if-no-files-found: error" in release
    assert "retention-days: 90" in release
    assert "timeout-minutes: 30" in release
    assert "packages: read" in release
    assert "packages: write" in release
    assert "scan_release_images.py" not in ci
