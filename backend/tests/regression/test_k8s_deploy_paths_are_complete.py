"""Every supported Kubernetes target can be deployed as documented.

Deployment review 2026-12-23. Each check below stands for a gap that made one
target fail, or report success on a broken deploy:

* ``dev`` and ``staging`` pinned image tags that nothing publishes;
* the Make targets carried on after a failed migration;
* ``--namespace`` moved the Secret check and the migration, not the workloads;
* an absolute ``--release-manifest`` path could not be opened;
* only three of nine Deployments were waited for;
* overlays named one host in the Ingress and another in its certificate;
* the GKE load balancer was admitted to MCP only;
* on OpenShift, three Deployments and the migration Job kept a fixed UID that
  ``restricted-v2`` refuses, and pods without open egress had no DNS;
* the Cloud Run builds used a context without the files the Dockerfile copies;
* the EBS CSI driver had no permission to create a volume;
* the OpenShift overlays crashed Kustomize 5.4.2 to 5.6.0, and the offline
  bundle, built with 5.4.2, hid the crash and shipped without its manifest.

The deploy script runs here only with ``--dry-run`` and a shell function in
place of kubectl, as in ``test_eks_overlay_admits_the_load_balancer.py``.
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from .test_eks_overlay_admits_the_load_balancer import (
    BASH,
    KUSTOMIZE,
    _materialized_release,
    _run_entrypoint,
)
from .test_k8s_migration_runner import _fake_kubectl

pytestmark = pytest.mark.regression

ROOT = Path(__file__).resolve().parents[3]
DEPLOY = ROOT / "scripts" / "deploy-k8s.sh"
INGRESS_OVERLAYS = ("dev", "staging", "prod", "self-hosted", "aws-eks", "gcp-gke", "azure-aks")
GOOGLE_FRONT_END = {"35.191.0.0/16", "130.211.0.0/22"}


@functools.cache
def _render(overlay: str) -> list[dict]:
    if KUSTOMIZE is None:
        pytest.skip("requires local kustomize")
    out = subprocess.run(
        [KUSTOMIZE, "build", str(ROOT / "k8s" / "overlays" / overlay)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def _named(docs: list[dict], kind: str, name: str) -> dict:
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


# ── scripts/deploy-k8s.sh ───────────────────────────────────────────────────


def test_a_namespace_override_moves_the_workloads_too(tmp_path: Path) -> None:
    done, _log, rendered = _run_entrypoint(
        tmp_path, ["--cloud=dev", "--namespace=team-a", "--dry-run"], require_kustomize=True
    )
    assert done.returncode == 0, done.stderr
    docs = [d for d in yaml.safe_load_all(rendered.read_text(encoding="utf-8")) if d]
    namespaces = {d["metadata"]["namespace"] for d in docs if "namespace" in d["metadata"]}
    assert namespaces == {"team-a"}
    assert _named(docs, "Namespace", "team-a")


@pytest.mark.parametrize(
    ("target", "namespace"),
    [("dev", "testlookup-dev"), ("staging", "testlookup-staging"), ("prod", "testlookup"),
     ("openshift", "testlookup")],
)
def test_each_environment_uses_its_overlays_namespace(
    tmp_path: Path, target: str, namespace: str
) -> None:
    done, _log, _rendered = _run_entrypoint(
        tmp_path, [f"--cloud={target}", "--dry-run"], require_kustomize=True
    )
    assert done.returncode == 0, done.stderr
    assert f"==> Namespace:      {namespace}\n" in done.stdout
    assert {d["metadata"]["namespace"] for d in _render(target) if "namespace" in d["metadata"]} == {
        namespace
    }


def test_an_absolute_release_manifest_path_is_read(tmp_path: Path) -> None:
    manifest = tmp_path / "release-manifest.json"
    _materialized_release(manifest)
    path = manifest.as_posix()
    if os.name == "nt":  # Git Bash form, the one an operator types
        path = f"/{path[0].lower()}{path[2:]}"
    done, _log, rendered = _run_entrypoint(
        tmp_path, ["--cloud=self-hosted", f"--release-manifest={path}", "--dry-run"],
        require_kustomize=True,
    )
    assert done.returncode == 0, done.stderr
    assert "registry.example.test/releases/testlookup/backend@sha256:" in rendered.read_text(
        encoding="utf-8"
    )


def test_the_example_values_left_in_an_overlay_are_listed(tmp_path: Path) -> None:
    done, _log, _rendered = _run_entrypoint(
        tmp_path, ["--cloud=gcp", "--dry-run"], require_kustomize=True
    )
    assert done.returncode == 0, done.stderr
    assert "REGION-docker.pkg.dev/PROJECT/testlookup/backend:" in done.stderr
    listed = {line.strip() for line in done.stderr.splitlines()}  # one value per line
    assert {"testlookup.example.com"} <= listed


def test_nothing_is_written_before_the_placeholder_check_and_every_rollout_is_awaited() -> None:
    script = DEPLOY.read_text(encoding="utf-8")
    refusal = script.index("ERROR: nothing was deployed")
    writes = [
        script.index('kubectl create namespace "$NAMESPACE"'),
        script.index('run-k8s-migrations.sh" "$NAMESPACE"'),
        script.index('kubectl apply -k "$OVERLAY"\n'),
    ]
    assert refusal < writes[0] < writes[1] < writes[2]

    # The wait is outside the release-manifest branch, and before the success line.
    wait = script.index('for deployment in "${RELEASE_DEPLOYMENTS[@]}"; do\n  kubectl')
    assert writes[2] < wait < script.index('if [[ -n "$RELEASE_MANIFEST" ]]; then\n  for deployment')
    assert wait < script.index("==> Deploy complete.")


def test_help_prints_the_whole_header_and_no_code() -> None:
    if BASH is None:
        pytest.skip("requires POSIX bash")
    out = subprocess.run(
        [BASH, "scripts/deploy-k8s.sh", "--help"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    assert "--allow-placeholders" in out and "standalone kustomize" in out
    assert "set -euo pipefail" not in out


# ── overlays ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("overlay", INGRESS_OVERLAYS)
def test_an_overlay_names_one_public_host(overlay: str) -> None:
    docs = _render(overlay)
    config = _named(docs, "ConfigMap", "testlookup-config")["data"]
    host = urlsplit(config["PUBLIC_BASE_URL"]).hostname
    assert config["PUBLIC_BASE_URL"] in config["CORS_ORIGINS"].split(",")
    assert _named(docs, "Ingress", "testlookup-ingress")["spec"]["rules"][0]["host"] == host

    ruled, certified = set(), set()
    for ingress in (d for d in docs if d["kind"] == "Ingress"):
        ruled |= {rule["host"] for rule in ingress["spec"]["rules"]}
        for tls in ingress["spec"].get("tls") or []:
            certified |= set(tls["hosts"])
    assert certified <= ruled
    env = _named(docs, "Deployment", "testlookup-mcp")["spec"]["template"]["spec"]["containers"][0]["env"]
    allowed = next(e["value"] for e in env if e["name"] == "TESTLOOKUP_MCP_ALLOWED_HOSTS")
    assert allowed in ruled


def test_the_openshift_routes_match_the_public_url() -> None:
    docs = _render("openshift")
    config = _named(docs, "ConfigMap", "testlookup-config")["data"]
    route = _named(docs, "Route", "testlookup")
    assert config["PUBLIC_BASE_URL"] == f"https://{route['spec']['host']}" == config["CORS_ORIGINS"]


def test_the_google_front_end_reaches_each_published_workload() -> None:
    docs = _render("gcp-gke")
    opened = {}
    for policy in (d for d in docs if d["kind"] == "NetworkPolicy"):
        cidrs = {
            peer["ipBlock"]["cidr"]
            for rule in policy["spec"].get("ingress") or []
            for peer in rule.get("from") or []
            if "ipBlock" in peer
        }
        if cidrs:
            opened[policy["metadata"]["name"]] = cidrs
    assert opened == dict.fromkeys(("allow-frontend", "allow-backend", "allow-mcp"), GOOGLE_FRONT_END)


def test_no_openshift_pod_asks_for_a_uid_restricted_v2_refuses() -> None:
    deployments = [d for d in _render("openshift") if d["kind"] == "Deployment"]
    assert len(deployments) == 10
    for deployment in deployments:
        name = deployment["metadata"]["name"]
        template = deployment["spec"]["template"]
        pod = template["spec"]
        assert template["metadata"]["annotations"]["openshift.io/required-scc"] == "restricted-v2", name
        assert "runAsUser" not in (pod.get("securityContext") or {}), name
        for container in pod["containers"] + (pod.get("initContainers") or []):
            assert "runAsUser" not in (container.get("securityContext") or {}), name
    ollama = _named(deployments, "Deployment", "testlookup-ollama")["spec"]["template"]["spec"]["containers"][0]
    home = next(e["value"] for e in ollama["env"] if e["name"] == "HOME")
    assert [m["mountPath"] for m in ollama["volumeMounts"]] == [home] != ["/root/.ollama"]


@pytest.mark.parametrize("overlay", ["openshift", "openshift-artifactory"])
def test_every_pod_may_ask_openshifts_dns(overlay: str) -> None:
    policy = _named(_render(overlay), "NetworkPolicy", "allow-dns-egress")
    assert policy["spec"]["podSelector"] == {}
    rule = next(
        r for r in policy["spec"]["egress"]
        if r["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == "openshift-dns"
    )
    assert {(p["protocol"], p["port"]) for p in rule["ports"]} == {("UDP", 5353), ("TCP", 5353)}


# ── Rendering with the Kustomize versions in use ────────────────────────────


def _patches(kustomization: Path) -> list[tuple[str, list[dict]]]:
    found = []
    for entry in yaml.safe_load(kustomization.read_text(encoding="utf-8")).get("patches", []):
        if "path" in entry:
            text = (kustomization.parent / entry["path"]).read_text(encoding="utf-8")
        else:
            text = entry["patch"]
        found.append((entry.get("path", "inline"), [d for d in yaml.safe_load_all(text) if d]))
    return found


def test_a_patch_that_deletes_a_resource_does_nothing_else() -> None:
    """Kustomize 5.4.2 to 5.6.0 panic when one patch deletes two resources."""
    deletions = []
    for kustomization in sorted((ROOT / "k8s").rglob("kustomization.yaml")):
        for source, docs in _patches(kustomization):
            if any(isinstance(d, dict) and d.get("$patch") == "delete" for d in docs):
                where = f"{kustomization.relative_to(ROOT).as_posix()} ({source})"
                deletions.append(where)
                assert len(docs) == 1, f"{where}: one patch entry for each deleted resource"
    # Two Ingresses in each of three overlays: the check found the patches.
    assert len(deletions) >= 6, deletions


def test_ci_renders_and_deploys_with_one_kustomize_version() -> None:
    pins = {}
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        for match in re.finditer(r'kustomize-version: "([^"]+)"|kustomize/v5@v([0-9.]+)', text):
            line = text.count("\n", 0, match.start()) + 1
            pins[f"{workflow.name}:{line}"] = match.group(1) or match.group(2)
    assert len(pins) >= 5, pins
    assert len(set(pins.values())) == 1, f"tested with one version, shipped with another: {pins}"


@pytest.mark.parametrize(
    ("kustomize", "kubectl", "expected"),
    [
        ("works", "missing", "kustomize"),
        ("fails", "works", "kubectl"),
        ("fails", "fails", "refused"),
        ("fails", "missing", "refused"),
        ("missing", "missing", "unavailable"),
    ],
)
def test_the_offline_bundle_never_hides_a_failed_render(
    tmp_path: Path, kustomize: str, kubectl: str, expected: str
) -> None:
    script = (ROOT / "scripts" / "release" / "offline-bundle.sh").read_text(encoding="utf-8")
    step = script[script.index("K8S_STATUS="):script.index("# Always ship the raw overlay")]
    (tmp_path / "k8s").mkdir()
    harness = tmp_path / "step.sh"
    harness.write_text(
        "set -euo pipefail\n"
        'log() { echo "log: $1"; }; warn() { echo "warn: $1"; }\n'
        'error() { echo "error: $1" >&2; exit 1; }\n'
        'STAGING=.; REPO_ROOT=/repo; SKIP_K8S=false\n'
        f'KUSTOMIZE_IS={kustomize}; KUBECTL_IS={kubectl}\n'
        "command() {\n"
        '  case "$2" in\n'
        '    kustomize) [ "$KUSTOMIZE_IS" != missing ] ;;\n'
        '    kubectl) [ "$KUBECTL_IS" != missing ] ;;\n'
        "    *) return 1 ;;\n"
        "  esac\n"
        "}\n"
        'render() { if [ "$1" = works ]; then echo "kind: List"; else echo "partial"; '
        'echo "panic: $2 broke" >&2; return 2; fi; }\n'
        'kustomize() { render "$KUSTOMIZE_IS" kustomize; }\n'
        'kubectl() { render "$KUBECTL_IS" kubectl; }\n'
        + step
        + 'printf "status: %s\\n" "$K8S_STATUS"\n',
        encoding="utf-8",
        newline="\n",
    )
    done = subprocess.run(
        [BASH, "step.sh"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    rendered = tmp_path / "k8s" / "testlookup-airgap.yaml"
    if expected == "refused":
        assert done.returncode == 1, done.stdout + done.stderr
        assert "panic: kustomize broke" in done.stderr
        assert ("panic: kubectl broke" in done.stderr) == (kubectl == "fails")
        assert "--skip-k8s-render" in done.stderr
        assert "status:" not in done.stdout
        return
    assert done.returncode == 0, done.stdout + done.stderr
    if expected == "unavailable":
        assert '"status":"unavailable"' in done.stdout
        assert not rendered.exists()
        return
    assert f'"renderer":"{expected}"' in done.stdout
    assert rendered.read_text(encoding="utf-8") == "kind: List\n"


# ── the migration Job's UID ─────────────────────────────────────────────────


@pytest.mark.parametrize(("setting", "uid"), [(None, 1000), ("none", None), ("0", "refused")])
def test_the_migration_job_can_leave_its_uid_to_the_cluster(
    tmp_path: Path, setting: str | None, uid: int | str | None
) -> None:
    if BASH is None:
        pytest.skip("requires POSIX bash")

    def shell(path: Path) -> str:
        text = path.resolve().as_posix()
        return f"/{text[0].lower()}{text[2:]}" if os.name == "nt" else text

    fake, log = _fake_kubectl(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "MIGRATION_RUN_AS_USER"}
    env |= {"KCLI": shell(fake), "FAKE_KUBECTL_LOG": shell(log), "MIGRATION_POLL_SECONDS": "0"}
    if setting is not None:
        env["MIGRATION_RUN_AS_USER"] = setting
    done = subprocess.run(
        [BASH, "scripts/run-k8s-migrations.sh", "testlookup", "registry.example/backend:v1"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    if uid == "refused":
        assert done.returncode == 2 and not log.exists()
        return
    assert done.returncode == 0, done.stderr
    text = log.read_text(encoding="utf-8")
    job = yaml.safe_load(text[text.index("apiVersion: batch/v1"): text.index("\n-n testlookup get job")])
    context = job["spec"]["template"]["spec"]["securityContext"]
    assert context["runAsNonRoot"] is True
    assert context.get("runAsUser") == uid and context.get("runAsGroup") == uid


def test_the_openshift_target_leaves_the_migration_uid_out() -> None:
    script = DEPLOY.read_text(encoding="utf-8")
    export = script.index('export MIGRATION_RUN_AS_USER="${MIGRATION_RUN_AS_USER:-none}"')
    assert '"$CLOUD" == "openshift"' in script[export - 80 : export]
    assert export < script.index('run-k8s-migrations.sh" "$NAMESPACE"')


# ── Cloud Run and AWS ───────────────────────────────────────────────────────


@pytest.mark.parametrize("image", ["backend", "frontend", "mcp"])
def test_cloud_build_uses_the_dockerfiles_own_context(image: str) -> None:
    build = yaml.safe_load(
        (ROOT / f"infra/cloudrun/cloudbuild.{image}.yaml").read_text(encoding="utf-8")
    )
    step = next(s for s in build["steps"] if s["args"][0] == "build")
    assert step["args"][-1] == f"./{image}" and "-f" not in step["args"]
    assert (ROOT / image / "Dockerfile").is_file()
    assert any(re.search(r":\$(\{_TAG\}|COMMIT_SHA)$", ref) for ref in build["images"])


def test_the_cloud_run_backend_example_has_every_required_setting() -> None:
    text = (ROOT / "infra/cloudrun/backend.env.example").read_text(encoding="utf-8")
    keys = set(re.findall(r"^([A-Z_]+)=", text, re.MULTILINE))
    assert {"APP_SECRET_KEY", "JWT_SECRET_KEY", "WEBHOOK_SECRET", "PUBLIC_BASE_URL"} <= keys


def test_the_ebs_csi_driver_has_its_own_role() -> None:
    eks = (ROOT / "infra/aws/terraform/modules/eks/main.tf").read_text(encoding="utf-8")
    assert "policy/service-role/AmazonEBSCSIDriverPolicy" in eks
    assert "system:serviceaccount:kube-system:ebs-csi-controller-sa" in eks
    assert re.search(r'service_account_role_arn\s+= each\.value == "aws-ebs-csi-driver" \? aws_iam_role\.ebs_csi\.arn', eks)


def test_every_aws_environment_names_the_same_cluster_version() -> None:
    terraform = ROOT / "infra/aws/terraform"
    files = [*sorted((terraform / "environments").glob("*.tfvars")), terraform / "terraform.tfvars.example"]
    pins = {
        re.search(r'^cluster_version\s*=\s*"([\d.]+)"', f.read_text(encoding="utf-8"), re.MULTILINE).group(1)
        for f in files
    }
    default = re.search(
        r'variable "cluster_version" \{.*?default\s*=\s*"([\d.]+)"',
        (terraform / "variables.tf").read_text(encoding="utf-8"), re.DOTALL,
    ).group(1)
    assert pins == {default}


def test_prod_confirms_the_plan_it_applies() -> None:
    script = (ROOT / "infra/aws/scripts/deploy.sh").read_text(encoding="utf-8")
    assert script.index("terraform plan ") < script.index("read -r -p") < script.index("terraform apply ")
