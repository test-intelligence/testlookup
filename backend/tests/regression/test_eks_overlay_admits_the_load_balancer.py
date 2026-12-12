"""AWS renders admit only validated ALB subnet CIDRs to ALB target ports.

Security review 2026-11-20, TL-05.  EKS uses ALB ``target-type: ip``, so the
load balancer reaches pod addresses directly.  The checked-in overlay must be
safe to render without site data, while the supported deploy entry point must
add the site's ALB subnets before NetworkPolicy enforcement can block ingress.

The contract exercised here is:

* both AWS aliases reject missing, malformed, non-subnet and unrestricted
  sources with the expected error before any kubectl call;
* a plain overlay contains no address-range allowance;
* dry-run, image-override and materialized-release paths all add a synthetic
  multi-subnet source to frontend 8080, backend 8000 and MCP 8002 only; and
* Terraform exposes the exact public subnet CIDRs consumed by the entry point.

All command fixtures replace kubectl with a shell function and render locally.
No test in this module contacts a cluster.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
import yaml

from tests.shell_utils import bash_environment

pytestmark = pytest.mark.regression

ROOT = Path(__file__).resolve().parents[3]
OVERLAY = ROOT / "k8s" / "overlays" / "aws-eks" / "kustomization.yaml"
DEPLOY = ROOT / "scripts" / "deploy-k8s.sh"
CONFIGURATOR = ROOT / "scripts" / "configure-aws-alb-network-policy.py"
TERRAFORM = ROOT / "infra" / "aws" / "terraform"

ALB_TARGETS = {"allow-frontend": 8080, "allow-backend": 8000, "allow-mcp": 8002}
SYNTHETIC_CIDRS = ("10.80.0.0/24", "10.80.1.0/24")


def _find_bash() -> str | None:
    for candidate in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    return None


BASH = _find_bash()
KUSTOMIZE = shutil.which("kustomize")

_SPEC = importlib.util.spec_from_file_location("configure_aws_alb_network_policy", CONFIGURATOR)
assert _SPEC is not None and _SPEC.loader is not None
_CONFIGURE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_CONFIGURE)


def _policy_patches() -> dict[str, list[dict]]:
    overlay = yaml.safe_load(OVERLAY.read_text(encoding="utf-8"))
    found: dict[str, list[dict]] = {}
    for patch in overlay["patches"]:
        target = patch.get("target") or {}
        if target.get("kind") == "NetworkPolicy":
            found.setdefault(target["name"], []).extend(yaml.safe_load(patch["patch"]))
    return found


def test_checked_in_overlay_has_no_alb_address_allowance():
    text = OVERLAY.read_text(encoding="utf-8")
    assert _policy_patches() == {}, "a plain aws-eks render must fail closed for ALB sources"
    assert "0.0.0.0/0" not in text and "::/0" not in text


@pytest.mark.parametrize(
    ("value", "expected_error"),
    [
        ("", "requires a comma-separated list"),
        ("not-a-cidr", "invalid ALB subnet CIDR"),
        ("10.80.0.1", "must use explicit prefix notation"),
        ("10.0.0.0/255.255.0.0", "must use explicit prefix notation"),
        ("10.80.0.1/24", "has host bits set"),
        ("10.0.0.0/15", "from /16 through /28"),
        ("10.80.0.0/29", "from /16 through /28"),
        ("2001:db8::/40", "from /44 through /64 in /4 increments"),
        ("2001:db8::/45", "from /44 through /64 in /4 increments"),
        ("2001:db8::/68", "from /44 through /64 in /4 increments"),
        ("10.80.0.0/24,", "without empty entries"),
        ("0.0.0.0/0", "must not allow unrestricted IPv4 sources"),
        ("::/0", "must not allow unrestricted IPv6 sources"),
        ("0.0.0.0/1", "from /16 through /28"),
        ("0.0.0.0/1,128.0.0.0/1", "must not allow unrestricted IPv4 sources"),
        ("10.80.0.0/24,10.80.0.0/24", "duplicate ALB subnet CIDR"),
    ],
)
def test_cidr_validator_rejects_unsafe_inputs(value: str, expected_error: str):
    with pytest.raises(ValueError, match=expected_error):
        _CONFIGURE.validate_cidrs(value)


@pytest.mark.parametrize(
    "value",
    [
        "10.0.0.0/16",
        "10.0.0.0/28",
        "8.8.8.0/24",
        "2001:db8:1000::/44",
        "2001:db8:1::/64",
    ],
)
def test_cidr_validator_preserves_supported_subnets(value: str):
    assert _CONFIGURE.validate_cidrs(value) == (value,)


def test_cidr_validator_preserves_a_multi_subnet_input():
    supplied = " 10.80.0.0/24, 10.80.1.0/24 "
    assert _CONFIGURE.validate_cidrs(supplied) == SYNTHETIC_CIDRS


def _entrypoint_runner(tmp_path: Path) -> tuple[Path, Path, Path]:
    kubectl_log = tmp_path / "kubectl.log"
    rendered = tmp_path / "rendered.yaml"
    runner = tmp_path / "run-deploy.sh"
    runner.write_text(
        "set -euo pipefail\n"
        + textwrap.dedent(
            """\
            kubectl() {
              printf '%s\n' "$*" >> "${KUBECTL_LOG:?}"
              if [[ "$1" == "config" && "${2:-}" == "current-context" ]]; then
                echo "synthetic-context"
                return 0
              fi
              if [[ "$1" == "get" && "${2:-}" == "namespace" ]]; then
                return 0
              fi
              if [[ "$1" == "kustomize" && "${2:-}" == "edit" ]]; then
                shift
                kustomize "$@"
                return
              fi
              if [[ "$1" == "kustomize" ]]; then
                command "${KUSTOMIZE_BIN:?}" build "$2" | tee "${RENDERED_MANIFEST:?}"
                return
              fi
              echo "unexpected synthetic kubectl call: $*" >&2
              return 97
            }
            kustomize() {
              if [[ "${FAIL_KUSTOMIZE_EDIT:-0}" == "1" && "$1" == "edit" ]]; then
                return 96
              fi
              command "${KUSTOMIZE_BIN:?}" "$@"
            }
            """
        )
        + f'source "{DEPLOY.as_posix()}" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    return runner, kubectl_log, rendered


def _run_entrypoint(
    tmp_path: Path,
    arguments: list[str],
    *,
    require_kustomize: bool = False,
    fail_kustomize_edit: bool = False,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    if BASH is None:
        pytest.skip("requires POSIX bash")
    if require_kustomize and KUSTOMIZE is None:
        pytest.skip("requires local kustomize for synthetic rendering")

    runner, kubectl_log, rendered = _entrypoint_runner(tmp_path)
    environment = bash_environment(BASH)
    environment.update(
        {
            "KUBECTL_LOG": str(kubectl_log),
            "KUSTOMIZE_BIN": KUSTOMIZE or "kustomize-is-not-used",
            "RENDERED_MANIFEST": str(rendered),
            "TMPDIR": tmp_path.as_posix(),
            "FAIL_KUSTOMIZE_EDIT": "1" if fail_kustomize_edit else "0",
        }
    )
    completed = subprocess.run(
        [BASH, str(runner), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )
    return completed, kubectl_log, rendered


@pytest.mark.parametrize("cloud", ["aws", "aws-eks"])
@pytest.mark.parametrize(
    ("cidrs", "expected_error"),
    [
        (None, "--alb-subnet-cidrs is required"),
        ("not-a-cidr", "invalid ALB subnet CIDR"),
        ("10.80.0.1", "must use explicit prefix notation"),
        ("10.0.0.0/15", "from /16 through /28"),
        ("10.80.0.0/29", "from /16 through /28"),
        ("2001:db8::/45", "from /44 through /64 in /4 increments"),
        ("0.0.0.0/0", "must not allow unrestricted IPv4 sources"),
        ("0.0.0.0/1", "from /16 through /28"),
        ("0.0.0.0/1,128.0.0.0/1", "must not allow unrestricted IPv4 sources"),
        ("10.80.0.0/24,10.80.0.0/24", "duplicate ALB subnet CIDR"),
    ],
    ids=[
        "missing",
        "malformed",
        "bare-address",
        "ipv4-too-broad",
        "ipv4-too-narrow",
        "ipv6-not-four-bit",
        "unrestricted",
        "single-broad-prefix",
        "split-unrestricted",
        "duplicate",
    ],
)
def test_aws_aliases_reject_unsafe_cidrs_before_kubectl(
    tmp_path: Path, cloud: str, cidrs: str | None, expected_error: str
):
    arguments = [f"--cloud={cloud}", "--dry-run"]
    if cidrs is not None:
        arguments.append(f"--alb-subnet-cidrs={cidrs}")

    completed, kubectl_log, _rendered = _run_entrypoint(tmp_path, arguments)

    assert completed.returncode != 0
    assert expected_error in completed.stderr
    assert not kubectl_log.exists(), "CIDR rejection happened after the first kubectl call"
    assert not list(tmp_path.glob("testlookup-kustomize.*"))


def _materialized_release(path: Path) -> dict:
    source_names = {
        "backend": "ghcr.io/test-intelligence/testlookup/backend",
        "frontend": "ghcr.io/test-intelligence/testlookup/frontend",
        "mcp": "ghcr.io/test-intelligence/testlookup/mcp",
        "postgres": "postgres:16-alpine",
        "valkey": "valkey/valkey:8.1-alpine",
        "mongo": "mongo:7",
        "versitygw": "ghcr.io/versity/versitygw:v1.12.0",
        "busybox": "busybox:1.36",
        "ollama": "ollama/ollama:0.40.21",
        "chroma": "chromadb/chroma:1.5.9",
    }
    prefix = "registry.example.test/releases"
    images: dict[str, dict[str, str]] = {}
    destinations: dict[str, str] = {}
    for number, (component, source_name) in enumerate(source_names.items(), start=1):
        digest = f"sha256:{number:064x}"
        images[component] = {"source_ref": f"{source_name}@{digest}"}
        destination_name = (
            f"testlookup/{component}"
            if component in {"backend", "frontend", "mcp"}
            else source_name.rsplit(":", 1)[0]
        )
        destinations[component] = f"{prefix}/{destination_name}@{digest}"
    manifest = {
        "schema_version": 2,
        "source_sha": "a" * 40,
        "version": "v9.9.9",
        "images": images,
        "destination_prefix": prefix,
        "destination_refs": destinations,
    }
    path.write_text(json.dumps(manifest), encoding="utf-8", newline="\n")
    return manifest


def _network_policies(rendered: Path) -> dict[str, dict]:
    documents = yaml.safe_load_all(rendered.read_text(encoding="utf-8"))
    return {
        document["metadata"]["name"]: document
        for document in documents
        if isinstance(document, dict) and document.get("kind") == "NetworkPolicy"
    }


@pytest.mark.parametrize(
    ("cloud", "mode"),
    [("aws", "plain"), ("aws-eks", "image-override"), ("aws", "release-manifest")],
)
def test_every_aws_render_path_scopes_multi_subnet_ingress(
    tmp_path: Path, cloud: str, mode: str
):
    arguments = [
        f"--cloud={cloud}",
        f"--alb-subnet-cidrs={','.join(SYNTHETIC_CIDRS)}",
        "--dry-run",
    ]
    if mode == "image-override":
        arguments += ["--registry=registry.example.test", "--image-tag=v9.9.9"]
    elif mode == "release-manifest":
        manifest_path = tmp_path / "release-manifest.json"
        _materialized_release(manifest_path)
        relative = os.path.relpath(manifest_path, ROOT).replace(os.sep, "/")
        arguments.append(f"--release-manifest={relative}")

    completed, kubectl_log, rendered = _run_entrypoint(
        tmp_path, arguments, require_kustomize=True
    )

    assert completed.returncode == 0, completed.stderr
    assert not list(tmp_path.glob("testlookup-kustomize.*"))
    calls = kubectl_log.read_text(encoding="utf-8").splitlines()
    assert not any(call.startswith(("create ", "apply ")) for call in calls)
    policies = _network_policies(rendered)

    opened: set[str] = set()
    for name, policy in policies.items():
        for rule in policy["spec"].get("ingress") or []:
            peers = rule.get("from") or []
            if any("ipBlock" in peer for peer in peers):
                opened.add(name)
    assert opened == set(ALB_TARGETS), "an ALB source widened a model or datastore policy"

    for policy_name, port in ALB_TARGETS.items():
        address_rules = [
            rule
            for rule in policies[policy_name]["spec"]["ingress"]
            if any("ipBlock" in peer for peer in rule.get("from") or [])
        ]
        assert len(address_rules) == 1
        rule = address_rules[0]
        assert [peer["ipBlock"]["cidr"] for peer in rule["from"]] == list(SYNTHETIC_CIDRS)
        assert rule["ports"] == [{"protocol": "TCP", "port": port}]


def test_failed_image_edit_rolls_back_temporary_overlay(tmp_path: Path):
    pristine = OVERLAY.read_bytes()
    completed, _kubectl_log, rendered = _run_entrypoint(
        tmp_path,
        [
            "--cloud=aws",
            f"--alb-subnet-cidrs={','.join(SYNTHETIC_CIDRS)}",
            "--registry=registry.example.test",
            "--image-tag=v9.9.9",
            "--dry-run",
        ],
        require_kustomize=True,
        fail_kustomize_edit=True,
    )

    assert completed.returncode != 0
    assert OVERLAY.read_bytes() == pristine
    assert not rendered.exists()
    assert not list(tmp_path.glob("testlookup-kustomize.*"))


def test_non_aws_render_does_not_require_alb_cidrs(tmp_path: Path):
    completed, _kubectl_log, rendered = _run_entrypoint(
        tmp_path, ["--cloud=gcp", "--dry-run"], require_kustomize=True
    )
    assert completed.returncode == 0, completed.stderr
    assert rendered.is_file()


def test_terraform_reports_the_subnets_consumed_by_the_entrypoint():
    outputs = (TERRAFORM / "outputs.tf").read_text(encoding="utf-8")
    network = (TERRAFORM / "modules" / "network" / "outputs.tf").read_text(encoding="utf-8")
    assert 'output "public_subnet_cidrs"' in outputs
    assert "module.network.public_subnet_cidrs" in outputs
    assert "deploy-k8s.sh --alb-subnet-cidrs" in outputs
    assert 'output "public_subnet_cidrs"' in network
    assert "aws_subnet.public[*].cidr_block" in network
