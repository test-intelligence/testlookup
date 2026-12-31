"""Gaps the deployment review of 2026-12-23 found in the K3s path.

* ``--teardown`` said "PVCs preserved" and deleted the Namespace and every PVC;
* the Postgres password was set only AFTER the migration that signs in with it;
* the serving-revision and health checks asked over HTTP without noticing a
  redirect, so an HTTPS site could not deploy, or passed on the redirect's text;
* the "skip TLS verification" switch did not reach the scripts the deploy calls;
* ``--skip-build`` checked neither the rollout nor what the pods run;
* a failed bucket or admin step, or a data store that never became ready, still
  ended in "Deployment Complete";
* the bootstrap looked for a ``latest`` tag that no build pushes;
* the Postgres and MongoDB passwords were arguments of ``kubectl exec``, and the
  Postgres one also of ``psql`` inside the pod;
* an image built on a new Docker install (containerd image store) was pushed as
  an index, which the deploy's own registry check refuses.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.shell_utils import bash_environment

pytestmark = pytest.mark.regression

REPO = Path(__file__).resolve().parents[3]
DEPLOY = REPO / "k3ssetup" / "deploy-k3s.sh"
BOOTSTRAP = REPO / "k3ssetup" / "bootstrap-k3s.sh"
OVERLAY = REPO / "k8s" / "overlays" / "k3s"
GUIDE = REPO / "docs" / "operations" / "deploy-k3s.md"
BASH = next((c for c in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash") or "")
             if c and Path(c).exists()), None)
needs_bash = pytest.mark.skipif(BASH is None, reason="requires POSIX bash")

PRELUDE = """set -euo pipefail
NAMESPACE=testlookup
log() { echo "[+] $1"; }
warn() { echo "[!] $1"; }
error() { echo "[x] $1"; exit 1; }
header() { echo "== $1"; }
"""


def _source() -> str:
    return DEPLOY.read_text(encoding="utf-8")


def _function(name: str) -> str:
    match = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}$", _source(), re.M | re.S)
    assert match, f"{name}() is no longer in {DEPLOY.name}"
    return match.group(0)


def _between(start: str, end: str) -> str:
    source = _source()
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def _bash(tmp_path: Path, body: str, stubs: dict[str, str] | None = None, **env: str):
    """Run ``body`` with stand-in commands first on PATH; each logs to calls.log."""
    directory = tmp_path / "stubs"
    directory.mkdir(exist_ok=True)
    for name, script in (stubs or {}).items():
        (directory / name).write_bytes(("#!/usr/bin/env bash\n" + script).encode())
        (directory / name).chmod(0o755)
    runner = tmp_path / "runner.sh"
    runner.write_bytes(('PATH="$PWD/stubs:$PATH"; export PATH\n' + body).encode())
    assert BASH is not None
    return subprocess.run([BASH, runner.as_posix()], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
                          stdin=subprocess.DEVNULL, timeout=300, check=False,
                          env={**bash_environment(BASH), "WORK": tmp_path.as_posix(), **env})


LOG_CALL = 'printf \'%s\\n\' "$*" >> "$WORK/calls.log"\n'


def _calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "calls.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _render() -> str:
    for argv in (["kustomize", "build"], ["kubectl", "kustomize"]):
        if shutil.which(argv[0]):
            done = subprocess.run([*argv, str(OVERLAY)], capture_output=True, text=True, encoding="utf-8", timeout=120)
            assert done.returncode == 0, done.stderr
            return done.stdout
    raise pytest.skip.Exception("no kustomize or kubectl on PATH")


# ── teardown and the TLS switch, through the script itself ──────────────────

def _teardown(tmp_path: Path, rendered: str, **env: str):
    (tmp_path / "rendered.yaml").write_bytes(rendered.encode())
    (tmp_path / "empty.env").write_bytes(b"")
    kubectl = LOG_CALL + (
        'case " $* " in\n'
        '  *" kustomize "*) [ "${FAIL:-}" != render ] && cat "$WORK/rendered.yaml"; exit $? ;;\n'
        '  *" -f - "*) cat > "$WORK/deleted.yaml"; [ "${FAIL:-}" != delete ]; exit $? ;;\n'
        "esac\n"
    )
    return _bash(tmp_path, f'exec bash "{DEPLOY.as_posix()}" --teardown\n', {"kubectl": kubectl},
                 TESTLOOKUP_K3S_ENV=(tmp_path / "empty.env").as_posix(), **env)


@needs_bash
def test_teardown_deletes_the_application_and_keeps_the_data(tmp_path: Path):
    rendered = _render()
    result = _teardown(tmp_path, rendered)
    assert result.returncode == 0, result.stdout + result.stderr
    everything = [d for d in yaml.safe_load_all(rendered) if d]
    deleted = [d for d in yaml.safe_load_all((tmp_path / "deleted.yaml").read_text(encoding="utf-8")) if d]
    kept = {"Namespace", "PersistentVolumeClaim"}
    assert {d["kind"] for d in everything} >= kept, "the overlay renders no data to protect; this proves nothing"
    assert deleted == [d for d in everything if d["kind"] not in kept]
    assert [c for c in _calls(tmp_path) if "delete" in c] == ["delete --ignore-not-found -f -"]


@needs_bash
@pytest.mark.parametrize("failure", ["render", "delete"])
def test_a_failed_teardown_is_reported(tmp_path: Path, failure: str):
    result = _teardown(tmp_path, "kind: Deployment\nmetadata:\n  name: a\n", FAIL=failure)
    assert result.returncode != 0
    assert "Teardown did not complete" in result.stdout and "Application deleted" not in result.stdout


@needs_bash
def test_the_tls_switch_reaches_the_scripts_the_deploy_calls(tmp_path: Path):
    block = _between('if [ "$KUBECTL_INSECURE_SKIP_TLS_VERIFY" = true ]; then', 'if [ "$TEARDOWN_ALL" = true ]')
    # The called scripts run "$KCLI" / "$KUBECTL", whose default is kubectl.
    child = "bash -c 'K=\"${KCLI:-kubectl}\"; command -v \"$K\" >/dev/null && \"$K\" get pods'\n"
    for value in ("true", "false"):
        result = _bash(tmp_path, f"{PRELUDE}KUBECTL_INSECURE_SKIP_TLS_VERIFY={value}\n{block}\n{child}",
                       {"kubectl": LOG_CALL})
        assert result.returncode == 0, result.stderr
    assert _calls(tmp_path) == ["--insecure-skip-tls-verify=true get pods", "get pods"]


# ── the Postgres password ───────────────────────────────────────────────────

@needs_bash
@pytest.mark.parametrize("had_backend", [True, False], ids=["upgrade", "old-volume"])
def test_the_postgres_password_is_set_before_the_migration(tmp_path: Path, had_backend: bool):
    main = _between("HAD_BACKEND=0", 'log "All resources applied')
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "run-k8s-migrations.sh").write_bytes(b'echo MIGRATE >> "$WORK/calls.log"\n')
    (scripts / "prepare-live-fanout-cutover.sh").write_bytes(b"exit 0\n")
    kubectl = LOG_CALL + (
        'case " $* " in\n'
        f'  *" get deployment testlookup-backend "*) exit {0 if had_backend else 1} ;;\n'
        '  *" get pod "*) echo "testlookup-postgres-1 <none>" ;;\n'
        # What the pod would run, run here; psql is a stand-in too.
        '  *" exec "*) while [ "$1" != -- ]; do shift; done; shift; "$@" ;;\n'
        "esac\n"
    )
    body = PRELUDE + (
        'REPO_ROOT="$WORK"; RENDER_DIR="$WORK/render"; MIGRATION_IMAGE=stub\n'
        # base64 of "stubpassword1" and of a postgresql URL for testlookup_user
        "read_app_secret() { printf 'POSTGRES_PASSWORD=%s\\nDATABASE_URL=%s\\n' "
        "\"$(printf stubpassword1 | base64)\" \"$(printf 'postgresql+asyncpg://testlookup_user:x@db/t' | base64 -w0)\"; }\n"
        + "\n".join(_function(n) for n in ("app_secret_value", "live_pod", "converge_postgres_password")) + "\n" + main
    )
    psql = 'printf \'psql %s\\n\' "$*" >> "$WORK/calls.log"; cat > "$WORK/statement"\n'
    result = _bash(tmp_path, body, {"kubectl": kubectl, "psql": psql})
    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(tmp_path)
    alter = next(i for i, call in enumerate(calls) if "ALTER USER" in call)
    assert alter < calls.index("MIGRATE")
    if not had_backend:
        ready = next(i for i, call in enumerate(calls) if "rollout status deployment/testlookup-postgres" in call)
        assert ready < alter
    assert "ROLE=testlookup_user" in calls[alter]
    statement = (tmp_path / "statement").read_text(encoding="utf-8")
    assert statement == "ALTER USER \"testlookup_user\" WITH PASSWORD 'stubpassword1';\n"
    assert not any("stubpassword1" in call for call in calls), "the password is on a command line"
    # Without ON_ERROR_STOP, psql exits 0 when a statement it reads from its input fails.
    assert calls[alter + 1] == "psql -v ON_ERROR_STOP=1 -U testlookup_user -d testlookup"


def test_no_database_password_is_an_argument_of_kubectl():
    code = "\n".join(line for line in _source().splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r'\b(NEWPW|TL_MONGO_PW)="\$', code)


# ── the data stores at the end of the deploy ────────────────────────────────

@needs_bash
@pytest.mark.parametrize(("unready", "removed", "api", "degraded"), [
    ("", "", "up", False),
    ("testlookup-chromadb", "", "up", True),
    ("", "testlookup-minio", "up", False),
    ("", "", "down", True),
], ids=["ready", "runs-but-not-ready", "removed-by-a-site-patch", "no-answer"])
def test_a_data_store_that_never_became_ready_is_not_a_complete_deploy(tmp_path: Path, unready, removed, api, degraded):
    kubectl = LOG_CALL + (
        'case " $* " in\n'
        # The status column says Running for a pod that fails its readiness probe.
        '  *" get pods "*) echo "testlookup-chromadb-1   0/1   Running   0   9m" ;;\n'
        '  *" get deployment "*) [ "$API" = up ] || exit 1; case " $* " in *" $REMOVED "*) ;; *) echo "deployment.apps/$5" ;; esac ;;\n'
        '  *" rollout status "*) [ "$API" = up ] || exit 1; for d in "$UNREADY" "$REMOVED"; do\n'
        '    case " $* " in *" deployment/$d "*) exit 1 ;; esac; done ;;\n'
        "esac\n"
    )
    body = PRELUDE + _between("INFRA_LABELS=(", "INFRA_OK=true") + _between("NOT_READY=$(kubectl", "# Health check\n") \
        + 'echo "degraded=${DEPLOY_DEGRADED:-false}"\n'
    result = _bash(tmp_path, body, {"kubectl": kubectl}, UNREADY=unready, REMOVED=removed, API=api)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"degraded={str(degraded).lower()}" in result.stdout, result.stdout
    asked = {call.split("deployment/")[1].split()[0] for call in _calls(tmp_path) if "rollout status" in call}
    names = {d["metadata"]["name"] for f in OVERLAY.glob("infra-*.yaml")
             for d in yaml.safe_load_all(f.read_text(encoding="utf-8")) if d and d["kind"] == "Deployment"}
    assert len(names) >= 5 and asked == (names | {"testlookup-ollama"}) - {removed}


# ── a build ends in digests the registry check accepts ──────────────────────

@needs_bash
def test_an_image_is_pushed_as_a_manifest_and_not_as_an_index(tmp_path: Path):
    """Buildx adds a provenance attestation unless told not to. With the containerd
    image store that makes the push an index, for which a registry answers 404 to a
    client that accepts manifests only."""
    digest = "sha256:" + "a" * 64
    build = _between('if [ -n "$WHEEL_VENV" ]; then', "# What a later --skip-build of this tag deploys.")
    docker = LOG_CALL + (
        'case "$1" in\n'
        '  build) [ "${BUILDX_NO_DEFAULT_ATTESTATIONS:-0}" = 1 ] || echo "$*" >> "$WORK/indexes" ;;\n'
        f'  image) ref="${{@: -1}}"; echo "${{ref%:*}}@{digest}" ;;\n'
        "esac\n"
    )
    curl = (
        '[ ! -f "$WORK/indexes" ] || exit 22\n'
        "printf 'HTTP/1.1 200 OK\\r\\nContent-Type: application/vnd.oci.image.manifest.v1+json\\r\\n'\n"
        f"printf 'Docker-Content-Digest: {digest}\\r\\n\\r\\n'\n"
    )
    body = PRELUDE + (
        'REPO_ROOT="$WORK"; WHEEL_VENV=""; CA_BUILD_ARG=(); CONTAINER_ENGINE=docker\n'
        "PUSH_REGISTRY=registry.test:30500; BUILD_TAG=build-1; BUILD_REVISION=abc; BUILD_DATE=now\n"
        "cleanup_generated_build_inputs() { :; }\n"
        + "\n".join(_function(n) for n in ("registry_manifest_digest", "push_image", "confirm_pushed_digest"))
        + "\n" + build + '\necho "digests=$BACKEND_DIGEST,$FRONTEND_DIGEST,$MCP_DIGEST"\n'
    )
    result = _bash(tmp_path, body, {"docker": docker, "curl": curl}, BUILDX_NO_DEFAULT_ATTESTATIONS="0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"digests={digest},{digest},{digest}" in result.stdout
    assert len([call for call in _calls(tmp_path) if call.startswith("build ")]) == 3


# ── the site answers over HTTPS, HTTP, or with a redirect ───────────────────

CURL = LOG_CALL + r"""
case "$*" in
  *https://*) [ "$TLS" = yes ] || exit 7 ;;
  *) [ "$HTTP" = json ] || { [ "$HTTP" = redirect ] && printf 'Permanent Redirect'; exit $?; } ;;
esac
printf '{"build":{"revision":"abc"}}'
"""


@needs_bash
@pytest.mark.parametrize(("scheme", "tls", "http", "ok"), [
    ("http", "no", "json", True),
    ("http", "yes", "redirect", False),
    ("https", "yes", "redirect", True),   # certificate and redirect on Traefik
    ("https", "no", "json", True),        # TLS proxy in front of Traefik
    ("https", "no", "redirect", False),
])
def test_the_revision_is_read_from_where_the_site_serves(tmp_path: Path, scheme, tls, http, ok):
    body = (PRELUDE + _function("ingress_json") + "\n" + _function("verify_serving_revision")
            + "\nverify_serving_revision 192.0.2.1 abc testlookup.example.com && echo VERIFIED\n")
    result = _bash(tmp_path, body, {"curl": CURL}, K3S_PUBLIC_SCHEME=scheme, TLS=tls, HTTP=http)
    assert ("VERIFIED" in result.stdout) is ok, result.stderr
    calls = _calls(tmp_path)
    if scheme == "https":
        assert "--resolve testlookup.example.com:443:192.0.2.1" in calls[0]
    else:
        assert not any("https://" in call for call in calls)


def test_the_final_health_check_uses_the_same_reader():
    assert 'HEALTH=$(ingress_json "$TRAEFIK_IP" "$K3S_HOST" /health/live' in _source()


def test_the_documented_https_patch_builds_on_the_overlay(tmp_path: Path):
    guide = GUIDE.read_text(encoding="utf-8")
    [patch] = [block for block in re.findall(r"```yaml\n(.*?)```", guide, re.S) if "kind: Ingress" in block]
    tree = tmp_path / "k8s"
    shutil.copytree(REPO / "k8s", tree)
    site = tree / "overlays" / "site"
    site.mkdir()
    (site / "https.yaml").write_text(patch, encoding="utf-8")
    (site / "kustomization.yaml").write_text(
        "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\n"
        "resources: [../k3s]\npatches:\n  - path: https.yaml\n", encoding="utf-8")
    tool = ["kustomize", "build"] if shutil.which("kustomize") else ["kubectl", "kustomize"]
    if shutil.which(tool[0]) is None:
        pytest.skip("no kustomize or kubectl on PATH")
    done = subprocess.run([*tool, str(site)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    [ingress] = [d for d in yaml.safe_load_all(done.stdout) if d and d["kind"] == "Ingress"]
    assert ingress["spec"]["tls"][0]["secretName"] == "testlookup-tls"
    assert ingress["spec"]["rules"][0]["http"]["paths"], "the patch dropped the routes"
    middleware = yaml.safe_load((OVERLAY / "middleware-redirect-https.yaml").read_text(encoding="utf-8"))
    reference = f"{middleware['metadata']['namespace']}-{middleware['metadata']['name']}@kubernetescrd"
    assert ingress["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"] == reference


# ── --skip-build gets the same checks ───────────────────────────────────────

def _rollout(tmp_path: Path, skip_build: str, *, image_ok: bool = True, revision: str = "abc", ready: bool = True,
             rolled: tuple[str, ...] = ()):
    """``rolled``: the Deployments whose pod template the apply changed."""
    kubectl = LOG_CALL + (
        'case " $* " in\n'
        '  *" get svc traefik "*) printf 192.0.2.1 ;;\n'
        '  *" get deployment "*) template="$(cat "$WORK/applied" 2>/dev/null || true)"\n'
        f'    case " {" ".join(rolled)} " in *" $5 "*) printf "%s" "new-$template" ;; *) printf same ;; esac ;;\n'
        f'  *" rollout status deployment/testlookup-beat "*) exit {0 if ready else 1} ;;\n'
        "esac\n"
    )
    body = PRELUDE + (
        f"SKIP_BUILD={skip_build}; BUILD_TAG=build-20260101-000000; REGISTRY=r; BUILD_REVISION={revision}\n"
        "BACKEND_DIGEST=b; FRONTEND_DIGEST=f; MCP_DIGEST=m; K3S_HOST=testlookup.example.com\n"
        "IMAGE_AUTHORITY_TIMEOUT_SECONDS=1; IMAGE_AUTHORITY_FAILURE=stub\n"
        f'wait_for_deployment_image() {{ echo "IMAGE $1"; {"true" if image_ok else "false"}; }}\n'
        'verify_serving_revision() { echo "REVISION $2"; }\n'
        + _between("# Every Deployment that runs an image", 'log "Applying Kustomize overlay..."')
        + '\nprintf applied > "$WORK/applied"\n'
        + _between("# ── Step 5b: Force rollout", "# ── Step 6: Wait") + '\necho "degraded=${DEPLOY_DEGRADED:-false}"\n'
    )
    return _bash(tmp_path, body, {"kubectl": kubectl})


@needs_bash
@pytest.mark.parametrize("skip_build", ["true", "false"])
def test_every_deploy_checks_the_rollout_the_digests_and_the_revision(tmp_path: Path, skip_build: str):
    result = _rollout(tmp_path, skip_build)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("IMAGE testlookup-") == 9 and "REVISION abc" in result.stdout
    calls = _calls(tmp_path)
    assert sum("rollout status" in call for call in calls) == 9
    assert any("rollout restart" in call for call in calls) is (skip_build == "false")


@needs_bash
def test_a_deploy_starts_one_rollout_per_deployment(tmp_path: Path):
    """The apply already rolls a changed Deployment; restarting it as well stopped pods as they started (1006)."""
    rolled = ("testlookup-backend", "testlookup-worker-ai", "testlookup-worker-children")
    result = _rollout(tmp_path, "false", rolled=rolled)
    assert result.returncode == 0, result.stdout + result.stderr
    restarted = {call.rsplit("/", 1)[1] for call in _calls(tmp_path) if "rollout restart" in call}
    assert len(restarted) == 6 and restarted.isdisjoint(rolled)


@needs_bash
def test_skip_build_fails_on_a_wrong_image_and_degrades_on_a_stalled_rollout(tmp_path: Path):
    wrong = _rollout(tmp_path, "true", image_ok=False)
    assert wrong.returncode != 0 and "Image authority mismatch" in wrong.stdout
    assert "degraded=true" in _rollout(tmp_path, "true", ready=False).stdout
    unknown = _rollout(tmp_path, "true", revision="")
    assert unknown.returncode == 0 and "REVISION" not in unknown.stdout and "was not compared" in unknown.stdout


@needs_bash
def test_the_revision_comes_from_the_build_record(tmp_path: Path):
    body = (PRELUDE + _function("write_build_record") + "\n" + _function("recorded_revision")
            + '\nwrite_build_record "$PWD/rec" t1 a b c abc123\n'
            + 'echo "known=$(recorded_revision "$PWD/rec" t1) unknown=$(recorded_revision "$PWD/rec" t2)."\n')
    result = _bash(tmp_path, body)
    assert "known=abc123 unknown=." in result.stdout, result.stderr


# ── a step that failed reaches the exit code ────────────────────────────────

@needs_bash
@pytest.mark.parametrize(("failure", "degraded"), [("", "false"), ("buckets", "true"), ("backend", "true"), ("admin", "true")])
def test_a_failed_backend_bucket_or_admin_step_degrades_the_deploy(tmp_path: Path, failure: str, degraded: str):
    kubectl = LOG_CALL + (
        'case " $* " in\n'
        '  *" get pod "*custom-columns*) echo "testlookup-backend-1 <none>" ;;\n'
        '  *" get pod "*) printf testlookup-backend-1 ;;\n'
        f'  *" rollout status "*) [ "{failure}" != backend ] ;;\n'
        f'  *s3_setup.py*) [ "{failure}" != buckets ] ;;\n'
        f'  *create_admin.py*) cat >/dev/null; [ "{failure}" != admin ] && echo "admin user already exists" ;;\n'
        "esac\n"
    )
    body = PRELUDE + (
        'BACKEND_POD_SELECTOR=stub; CREDS_FILE="$WORK/creds"; ADMIN_PASSWORD=stub\n' + _function("live_pod") + "\n"
        + _between("# Wait a bit more for the backend", "# ── Step 8: Pull")
        + _between("# ── Step 10: Create Initial Admin User", 'if [ "$ADMIN_CREATED" = true ]; then')
        + '\necho "degraded=${DEPLOY_DEGRADED:-false}"\n'
    )
    result = _bash(tmp_path, body, {"kubectl": kubectl})
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"degraded={degraded}" in result.stdout


# ── configuration, registry, bootstrap ──────────────────────────────────────

@needs_bash
def test_an_unquoted_home_path_in_the_site_file_is_expanded(tmp_path: Path):
    (tmp_path / "site.env").write_bytes(b"K3S_CREDENTIALS_FILE=~/tl/creds\nK3S_PATCHES_DIR='~/literal'\nK3S_HOST=a~/b\n")
    lib = (REPO / "k3ssetup" / "lib-site-config.sh").read_text(encoding="utf-8")
    body = lib + '\nload_site_config\necho "$K3S_CREDENTIALS_FILE|$K3S_PATCHES_DIR|$K3S_HOST"\n'
    env = {"TESTLOOKUP_K3S_ENV": (tmp_path / "site.env").as_posix(), "HOME": "/stub/home"}
    result = _bash(tmp_path, "unset K3S_CREDENTIALS_FILE K3S_PATCHES_DIR K3S_HOST; HOME=/stub/home\n" + body, **env)
    assert result.stdout.strip() == "/stub/home/tl/creds|~/literal|a~/b", result.stderr


def test_the_registry_the_deploy_installs_accepts_the_prune():
    manifest = _between("kind: Deployment\nmetadata:\n  name: registry", "\n---")
    [container] = yaml.safe_load(manifest)["spec"]["template"]["spec"]["containers"]
    assert {"name": "REGISTRY_STORAGE_DELETE_ENABLED", "value": "true"} in container["env"]


def test_the_bootstrap_does_not_look_for_a_tag_no_build_pushes():
    text = BOOTSTRAP.read_text(encoding="utf-8")
    assert "REGISTRY_TAG" not in text and "verify_pushed_images" not in text
    after = text[text.index('"$REPO_ROOT/k3ssetup/deploy-k3s.sh"\n'):]
    assert after.split("\n")[1].strip() == "else", "a check after the deploy can fail a good install"
