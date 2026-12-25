"""The air-gapped OpenShift deploy script, run whole against a stand-in cluster.

Deployment review 2026-12-23. Each of these was a silent wrong outcome:

* ``--teardown`` said "PVCs preserved" and deleted the Namespace and every PVC;
* ``--dry-run`` created the project, the Secrets and the SCC grants first;
* another ``NAMESPACE`` put the Secrets in one project, the application in another;
* the custom Route certificate was never patched (``patch route route.../name``),
  and without ``oc`` the deploy left it out and still ended "Complete";
* a Deployment that never became ready, missing buckets or a missing admin still
  ended in "Deployment Complete" and exit 0;
* the config file replaced variables the environment had set;
* a lost Secret was regenerated over data volumes the new passwords cannot open.

Every run happens in a temporary copy of the script's inputs, with ``oc``,
``docker`` and ``curl`` replaced by stand-ins that come first on PATH.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.regression.openshift_deploy_harness import run_scenarios
from tests.shell_utils import bash_environment

pytestmark = pytest.mark.regression

ROOT = Path(__file__).resolve().parents[3]
BASH = next((c for c in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash") or "")
             if c and Path(c).exists()), None)
if BASH is None:
    pytest.skip("bash is not available", allow_module_level=True)

SECRET = {
    "POSTGRES_PASSWORD": "stubpg",
    "REDIS_PASSWORD": "stubredis",
    "REDIS_URL": "redis://:stubredis@testlookup-redis:6379/0",
    "CELERY_BROKER_URL": "redis://:stubredis@testlookup-redis:6379/0",
    "CELERY_RESULT_BACKEND": "redis://:stubredis@testlookup-redis:6379/1",
    "MONGO_ROOT_USERNAME": "stubroot",
    "MONGO_ROOT_PASSWORD": "stubmongo",
    "MONGO_URI": "mongodb://" + "stubroot" + ":" + "stubmongo" + "@testlookup-mongo:27017/?authSource=admin",
}

# FAIL names one thing that goes wrong. SECRET_EXISTS / PVC_EXISTS describe the
# cluster. Every call is logged; `delete -f -` keeps its stdin.
FAKE_OC = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$STUB_DIR/oc.log"
args=" $* "
case "$args" in
  " kustomize "*) [ "$FAIL" = render ] && exit 1; cat "$STUB_DIR/rendered.yaml"; exit 0 ;;
  *" delete --ignore-not-found -f - "*) cat > "$STUB_DIR/deleted.yaml"; [ "$FAIL" != delete ]; exit $? ;;
  *" get secret testlookup-secrets "*jsonpath=*)
    key="${args##*.data.}"; key="${key%%\}*}"
    [ ! -f "$STUB_DIR/secret/$key" ] || cat "$STUB_DIR/secret/$key"; exit 0 ;;
  *" get secret testlookup-secrets "*) [ "$SECRET_EXISTS" = true ]; exit $? ;;
  *" get pvc "*) [ "$PVC_EXISTS" != true ] || echo persistentvolumeclaim/postgres-data; exit 0 ;;
  *" get job "*) echo Complete=True; exit 0 ;;
  *" get route "*) printf 'route.route.openshift.io/%s\n' testlookup testlookup-mcp; exit 0 ;;
  *" patch route "*) echo "error: there is no need to specify a resource type as a separate argument" >&2; exit 1 ;;
  *" patch route.route.openshift.io/testlookup-mcp "*) [ "$FAIL" != route ]; exit $? ;;
  *" get pod "*jsonpath=*) printf testlookup-backend-1; exit 0 ;;
  *" rollout status "*) [ -z "$FAIL" ] || case "$args" in *"$FAIL "*) exit 1 ;; esac; exit 0 ;;
  *s3_setup.py*) [ "$FAIL" != buckets ]; exit $? ;;
  *create_admin.py*) cat >/dev/null; [ "$FAIL" != admin ] || exit 1; echo "admin user created"; exit 0 ;;
  *" -f - "*) cat >/dev/null; exit 0 ;;
esac
exit 0
"""


@pytest.fixture(scope="module")
def rendered() -> str:
    for argv in (["kustomize", "build"], ["kubectl", "kustomize"]):
        if shutil.which(argv[0]):
            done = subprocess.run([*argv, str(ROOT / "k8s/overlays/openshift-artifactory")],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120)
            assert done.returncode == 0, done.stderr
            return done.stdout
    raise pytest.skip.Exception("no kustomize or kubectl on PATH")


class Site:
    def __init__(self, tmp_path: Path, rendered: str) -> None:
        self.root = tmp_path / "repo"
        self.stubs = tmp_path / "stubs"
        self.tmp = tmp_path / "tmp"
        for directory in (self.root, self.stubs / "secret", self.tmp):
            directory.mkdir(parents=True)
        for part in ("openshiftsetup", "scripts/release", "k8s"):
            shutil.copytree(ROOT / part, self.root / part,
                            ignore=shutil.ignore_patterns("*.env", ".openshift-credentials", "__pycache__"))
        for script in ("run-k8s-migrations.sh", "prepare-live-fanout-cutover.sh"):
            shutil.copy(ROOT / "scripts" / script, self.root / "scripts" / script)
        shutil.copytree(ROOT / "deploy", self.root / "deploy",
                        ignore=lambda _d, names: [n for n in names if n != "images.manifest.txt"])
        for name, body in {"oc": FAKE_OC, "docker": "#!/usr/bin/env bash\n[ \"$1\" = info ] && exit 0\n"
                           "echo \"$*\" >> \"$STUB_DIR/docker.log\"\n",
                           "curl": "#!/usr/bin/env bash\nexit 1\n"}.items():
            (self.stubs / name).write_bytes(body.encode())
            (self.stubs / name).chmod(0o755)
        (self.stubs / "rendered.yaml").write_bytes(rendered.encode())
        for key, value in SECRET.items():
            (self.stubs / "secret" / key).write_bytes(base64.b64encode(value.encode()))
        self.config = tmp_path / "site.env"
        self.config.write_bytes(b'ARTIFACTORY_REGISTRY="file.example.com/docker"\nAPPS_DOMAIN="apps.example.com"\n'
                                b'STORAGE_CLASS="stub"\nROUTE_TLS_CERT=""     # path to a PEM file\n')

    def run(self, *flags: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess[str]:
        environment = {k: v for k, v in bash_environment(BASH).items()
                       if not k.startswith(("ARTIFACTORY_", "ROUTE_", "ADMIN_", "RELEASE_", "OPENSHIFT_"))
                       and k not in ("NAMESPACE", "KCLI", "STORAGE_CLASS", "APPS_DOMAIN")}
        environment.update({
            "STUB_DIR": self.stubs.as_posix(), "TMPDIR": self.tmp.as_posix(), "FAIL": "",
            "SECRET_EXISTS": "true", "PVC_EXISTS": "false", "APP_TAG": "build-20260101-000000",
            "ARTIFACTORY_ENV_FILE": self.config.as_posix(), "KUBECONFIG": (self.tmp / "none").as_posix(),
            "ADMIN_PASSWORD": "stub-admin-password", **env,
        })
        command = 'PATH="$(cd "$STUB_DIR" && pwd):$PATH"; export PATH; exec bash "$0" "$@"'
        return subprocess.run(
            [BASH, "-c", command, (self.root / "openshiftsetup/deploy-openshift-artifactory.sh").as_posix(), *flags],
            capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=600, env=environment,
            cwd=cwd or self.root,
        )

    def calls(self) -> list[str]:
        log = self.stubs / "oc.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.fixture
def site(tmp_path: Path, rendered: str) -> Site:
    return Site(tmp_path, rendered)


DEPLOY = ("--skip-build", "--skip-mirror")


# ── teardown ────────────────────────────────────────────────────────────────

def test_teardown_deletes_the_application_and_keeps_the_data(site: Site, rendered: str):
    result = site.run("--teardown")
    assert result.returncode == 0, result.stderr
    deleted = [d for d in yaml.safe_load_all((site.stubs / "deleted.yaml").read_text(encoding="utf-8")) if d]
    everything = [d for d in yaml.safe_load_all(rendered) if d]
    kept = {"Namespace", "PersistentVolumeClaim"}
    assert {d["kind"] for d in everything} >= kept, "the overlay renders no data to protect; this proves nothing"
    assert deleted == [d for d in everything if d["kind"] not in kept]
    assert not any(" delete " in f" {call} " and "-f -" not in call for call in site.calls())


@pytest.mark.parametrize("failure", ["render", "delete"])
def test_a_failed_teardown_is_reported(site: Site, failure: str):
    result = site.run("--teardown", FAIL=failure)
    assert result.returncode != 0
    assert "Teardown did not complete" in result.stderr
    assert "Application deleted" not in result.stdout


# ── refusals that come before any change ────────────────────────────────────

@pytest.mark.parametrize("flags", [DEPLOY, ("--teardown",), ("--teardown-all",)], ids=lambda f: f[0])
def test_another_namespace_is_refused_before_anything_happens(site: Site, flags):
    result = site.run(*flags, NAMESPACE="other-project")
    assert result.returncode != 0
    assert "NAMESPACE must be testlookup" in result.stderr
    assert site.calls() == []


@pytest.mark.parametrize("flag", ["--teardown", "--teardown-all"])
def test_a_dry_run_never_tears_down(site: Site, flag: str):
    result = site.run("--dry-run", flag)
    assert result.returncode != 0 and site.calls() == []


def test_a_lost_secret_is_not_regenerated_over_existing_volumes(site: Site):
    result = site.run(*DEPLOY, SECRET_EXISTS="false", PVC_EXISTS="true")
    assert result.returncode != 0
    assert "Secret testlookup-secrets is missing" in result.stderr
    assert not any("create -f -" in call or "apply" in call for call in site.calls())
    assert not (site.root / "openshiftsetup/.openshift-credentials").exists()


def test_a_first_install_still_generates_the_secret(site: Site):
    result = site.run(*DEPLOY, SECRET_EXISTS="false")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (site.root / "openshiftsetup/.openshift-credentials").exists()


# ── dry run ─────────────────────────────────────────────────────────────────

def test_a_dry_run_only_renders(site: Site):
    result = site.run("--dry-run", "--skip-mirror", ARTIFACTORY_USERNAME="stub", ARTIFACTORY_PASSWORD="stub")
    assert result.returncode == 0, result.stderr
    assert "Dry run complete" in result.stdout and "kind: Deployment" in result.stdout
    assert [call.split()[0] for call in site.calls()] == ["kustomize"], site.calls()
    assert not (site.stubs / "docker.log").exists(), "a dry run used docker"
    assert not (site.root / "openshiftsetup/.openshift-credentials").exists()


# ── the environment wins over the config file ───────────────────────────────

def test_the_environment_wins_over_the_config_file(site: Site):
    from_file = site.run("--dry-run", "--skip-mirror")
    assert "Pull registry:  file.example.com/docker" in from_file.stdout, from_file.stderr
    result = site.run("--dry-run", "--skip-mirror", ARTIFACTORY_REGISTRY="env.example.com/docker")
    assert "Pull registry:  env.example.com/docker" in result.stdout, result.stderr
    # An empty value counts as set; the file's other values still load.
    result = site.run("--dry-run", "--skip-mirror", ARTIFACTORY_REGISTRY="")
    assert "ARTIFACTORY_REGISTRY is required" in result.stderr


def test_the_mirror_script_uses_the_same_loader(site: Site):
    text = (site.root / "openshiftsetup/mirror-images.sh").read_text(encoding="utf-8")
    assert 'load_config_file "$CONFIG_FILE"' in text and '. "$CONFIG_FILE"' not in text


# ── the outcome ─────────────────────────────────────────────────────────────

def test_a_healthy_deploy_is_complete_and_checks_every_deployment(site: Site, rendered: str):
    result = site.run(*DEPLOY)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Deployment Complete" in result.stdout and "DEGRADED" not in result.stdout
    calls = "\n".join(site.calls())
    for doc in yaml.safe_load_all(rendered):
        if doc and doc["kind"] == "Deployment":
            assert f"rollout status deploy/{doc['metadata']['name']} " in calls, doc["metadata"]["name"]


@pytest.mark.parametrize("failure", ["testlookup-worker-ai", "buckets", "admin"])
def test_a_deploy_that_did_not_finish_is_degraded(site: Site, failure: str):
    result = site.run(*DEPLOY, FAIL=failure)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Deployment DEGRADED" in result.stdout and "Deployment Complete" not in result.stdout
    if failure == "admin":
        assert "NOT created" in result.stdout and "unchanged" not in result.stdout


# ── the custom Route certificate ────────────────────────────────────────────

needs_python3 = pytest.mark.skipif(shutil.which("python3") is None, reason="the script builds the patch with python3")


def _certificate(site: Site) -> dict[str, str]:
    files = {"ROUTE_TLS_CERT": "cert.pem", "ROUTE_TLS_KEY": "key.pem"}
    for name in files.values():
        (site.tmp / name).write_text(f"stub {name}\n", encoding="utf-8")
    return files


@needs_python3
@pytest.mark.parametrize(("cli", "failure"), [("oc", ""), ("oc", "route"), ("kubectl", "")])
def test_the_custom_certificate_reaches_every_route_or_the_deploy_stops(site: Site, cli: str, failure: str):
    if cli == "kubectl":
        (site.stubs / "oc").rename(site.stubs / "kubectl")
        if shutil.which("oc"):
            pytest.skip("the script prefers the oc on this machine's PATH")
    files = {name: (site.tmp / file).as_posix() for name, file in _certificate(site).items()}
    result = site.run(*DEPLOY, FAIL=failure, **files)
    patches = [call for call in site.calls() if " patch route" in call]
    assert len(patches) == 2 and all("--patch-file" in call for call in patches), patches
    if failure:
        assert result.returncode != 0 and "certificate is not on: route.route.openshift.io/testlookup-mcp" in result.stderr
    else:
        assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(os.listdir(site.tmp)) == ["cert.pem", "key.pem"], "the patch with the private key was left behind"


@needs_python3
def test_a_relative_certificate_path_is_read_from_where_the_script_was_started(site: Site):
    """A local build moves to the repository root before the Routes are patched."""
    (site.root / "client").mkdir()
    (site.root / "backend").mkdir(exist_ok=True)
    result = site.run("--skip-mirror", cwd=site.tmp, **_certificate(site))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "build --pull" in (site.stubs / "docker.log").read_text(encoding="utf-8"), "nothing was built"
    assert len([call for call in site.calls() if " patch route" in call]) == 2


@needs_python3
@pytest.mark.parametrize("missing", ["ROUTE_TLS_CERT", "ROUTE_TLS_KEY"])
def test_half_a_certificate_stops_the_deploy_before_any_change(site: Site, missing: str):
    files = {name: (site.tmp / file).as_posix() for name, file in _certificate(site).items()}
    result = site.run(*DEPLOY, **{**files, missing: ""})
    assert result.returncode != 0 and f"{missing} must name a PEM file" in result.stderr
    assert site.calls() == []


# ── the newest common tag ───────────────────────────────────────────────────

def test_the_newest_common_tag_is_found_when_the_lists_differ(tmp_path: Path):
    body = r"""
a=$'build-20260101-000000\nbuild-20260103-000000\nbuild-20260102-000000'
b=$'build-20260104-000000\nbuild-20260102-000000\nbuild-20260101-000000'
echo "common=$(newest_common_tag "$a" "$b" "$a")"
echo "none=$(newest_common_tag "$a" "$b" "build-20250101-000000")"
"""
    result = run_scenarios(tmp_path, body)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["common=build-20260102-000000", "none="]
    assert "sorted order" not in result.stderr
