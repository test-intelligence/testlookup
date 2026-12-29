"""The upgrade rehearsal's two wrappers must work on a copy, and leave the live database and release alone (TM-9 M6).

``scripts/ops/rehearse-upgrade.sh`` (Compose) and ``scripts/rehearse-k8s-upgrade.sh`` run here for real, against a
stub ``docker`` / ``kubectl`` that records its calls. What they start, ``backend/scripts/rehearse_upgrade.py``, runs
against PostgreSQL in ``tests/integration/test_upgrade_rehearsal_postgres.py``.
"""
from __future__ import annotations

import io
import json
import os
import re
import tarfile
from pathlib import Path

import pytest
import yaml

from k8s_network_policy_contract import admits, overlay_files, policies_for, template_labels
from tests.regression.test_compose_and_ops_deploy_gaps import APP, PINNED, ROOT, TAG, TAGGED, _run_with_stubs

pytestmark = pytest.mark.regression

COPY = "testlookup_rehearsal"
BACKUP = "testlookup-backup-20261229T000000Z.tar.gz"

# ── Compose ──────────────────────────────────────────────────────────────────

_DOCKER = r'''#!/usr/bin/env bash
printf '%s|%s\n' "${TESTLOOKUP_VERSION:-}" "$(printf '%s' "$*" | tr '\n' ' ')" >> "$FAKE_LOG"
case "$*" in
  *"config --images"*)      sed "s/@V@/${TESTLOOKUP_VERSION:-latest}/" "$FAKE_DIR/images" ;;
  *config)                  exec cat "$FAKE_DIR/config" ;;
  *"ps --status running"*)  printf 'postgres\nbackend\n' ;;
  *"verify-archive"*)       exit "${FAKE_VERIFY:-0}" ;;
  *'printf %s "$POSTGRES_DB"'*) printf '%s' "${FAKE_LIVE:-testlookup}" ;;
  *"pg_restore"*)           cat > "$FAKE_DIR/restored"; exit "${FAKE_RESTORE:-0}" ;;
  *"rehearse_upgrade.py"*)  echo "ok  Upgrade from 0282"; exit "${FAKE_REHEARSAL:-0}" ;;
esac
exit 0
'''


def _backup(path: Path) -> None:
    """An archive with the members, and the member names, that backup.sh writes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.dumps({"schema_version": 2, "created_at": "2026-12-29T00:00:00Z", "app_version": "0.1.1",
                           "alembic_head": "0282"}, indent=2)
    with tarfile.open(path, "w:gz") as tar:
        for name, body in (("./postgres.dump", b"PGDMP-of-the-live-database"), ("./mongo.archive.gz", b"m"),
                           ("./minio_data.tar.gz", b"o"), ("./manifest.json", manifest.encode())):
            member = tarfile.TarInfo(name)
            member.size = len(body)
            tar.addfile(member, io.BytesIO(body))


def _compose(tmp_path: Path, *, backup: bool = True, images: str = TAGGED, config: str = "services: {}\n", **extra: str):
    if backup:
        _backup(tmp_path / "backups" / BACKUP)
    (tmp_path / "images").write_bytes(images.encode())
    (tmp_path / "config").write_bytes(config.encode())
    result = _run_with_stubs(
        tmp_path, {"docker": _DOCKER}, "bash scripts/ops/rehearse-upgrade.sh", ROOT,
        FAKE_DIR=tmp_path.as_posix(), FAKE_LOG=(tmp_path / "docker.log").as_posix(),
        BACKUP_DIR=(tmp_path / "backups").as_posix(), **extra,
    )
    log = tmp_path / "docker.log"
    return result, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _at(calls: list[str], part: str) -> int:
    return next(index for index, call in enumerate(calls) if part in call)


def _dropped_at_the_end(calls: list[str]) -> bool:
    return "DROP DATABASE" in calls[-1] and "CREATE DATABASE" not in calls[-1] and f"COPY={COPY}" in calls[-1]


def test_the_newest_backup_is_restored_beside_the_live_database_and_the_copy_removed(tmp_path):
    result, calls = _compose(tmp_path, TAG=TAG)

    assert result.returncode == 0, result.stderr
    assert "REHEARSAL VERDICT: PASS" in result.stdout and f"make upgrade TAG={TAG}" in result.stdout
    steps = ["pull backend", "verify-archive", "CREATE DATABASE", "pg_restore", "rehearse_upgrade.py", "DROP DATABASE"]
    assert [_at(calls, step) for step in steps[:-1]] == sorted(_at(calls, step) for step in steps[:-1])
    assert _dropped_at_the_end(calls)
    assert (tmp_path / "restored").read_bytes() == b"PGDMP-of-the-live-database"
    # The target release's image rehearses, on the copy.
    [rehearsal] = [call for call in calls if "rehearse_upgrade.py" in call]
    assert rehearsal.startswith(f"{TAG}|") and rehearsal.endswith(f"--database {COPY}")


def test_the_live_database_and_the_running_release_are_not_touched(tmp_path):
    _, calls = _compose(tmp_path, TAG=TAG)

    for call in calls:
        assert not re.search(r"\b(up|down|stop|restart|rm|kill)\b", call.replace("--rm", "")), call
        if re.search(r"DATABASE|pg_restore", call.split("|", 1)[1]):
            assert f"COPY={COPY}" in call and '"$POSTGRES_DB"' not in call, call


@pytest.mark.parametrize(("failure", "said"), [
    ({"FAKE_REHEARSAL": "1"}, "REHEARSAL VERDICT: FAIL"),
    ({"FAKE_RESTORE": "1"}, ""),
], ids=["the-rehearsal", "the-restore"])
def test_a_failure_is_the_exit_code_and_still_removes_the_copy(tmp_path, failure, said):
    result, calls = _compose(tmp_path, TAG=TAG, **failure)
    assert result.returncode == 1
    assert "PASS" not in result.stdout and said in result.stdout
    assert _dropped_at_the_end(calls)


def test_the_copy_stays_when_asked(tmp_path):
    result, calls = _compose(tmp_path, TAG=TAG, KEEP="1")
    assert result.returncode == 0, result.stderr
    assert f"the copy {COPY} is still there" in result.stdout
    assert "rehearse_upgrade.py" in calls[-1]


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"backup": False}, "Run 'make backup' first"),
    ({"FAKE_VERIFY": "1"}, "nothing was restored"),
    ({"FAKE_LIVE": "my_rehearsal"}, "the live database is called my_rehearsal"),
    ({"images": PINNED}, 'TL_COMPOSE="docker compose -f docker-compose.release.yml" make rehearse-upgrade TAG=' + TAG),
    ({"images": TAGGED.replace("mcp:@V@", "mcp:v1.0.0")}, f"selects {APP}/mcp:v1.0.0"),
    ({"config": "services:\n  backend:\n    build: .\n"}, f"check out {TAG}"),
], ids=["no-backup", "broken-backup", "live-name", "pinned-by-digest", "another-tag", "source-build"])
def test_it_is_refused_before_a_copy_is_made(tmp_path, overrides, reason):
    result, calls = _compose(tmp_path, TAG=TAG, **overrides)
    assert result.returncode != 0
    assert reason in result.stderr
    assert not any("DATABASE" in call.split("|", 1)[1] for call in calls)


def test_a_source_checkout_builds_the_image_it_rehearses(tmp_path):
    result, calls = _compose(tmp_path, config="services:\n  backend:\n    build: .\n")
    assert result.returncode == 0, result.stderr
    assert _at(calls, "build backend") < _at(calls, "rehearse_upgrade.py")


# ── Kubernetes ───────────────────────────────────────────────────────────────

_KUBECTL = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
case " $* " in
  *" create -f - "*)       cat > "$FAKE_DIR/job.yaml" ;;
  *" get cronjob "*)       printf '%s' "${FAKE_IMAGE:-}" ;;
  *" get job "*)           printf '%s\n' "${FAKE_RESULT:-Complete=True}" ;;
  *" logs "*)              echo "the log" ;;
esac
exit 0
'''
IMAGE = f"{APP}/backend@sha256:{'a' * 64}"


def _kubernetes(tmp_path: Path, *arguments: str, **extra: str):
    command = " ".join(["bash scripts/rehearse-k8s-upgrade.sh", *(f"'{argument}'" for argument in arguments)])
    env = {"REHEARSAL_POLL_SECONDS": "0", "REHEARSAL_TIMEOUT_SECONDS": "60", **extra}
    result = _run_with_stubs(tmp_path, {"kubectl": _KUBECTL}, command, ROOT,
                             FAKE_DIR=tmp_path.as_posix(), FAKE_LOG=(tmp_path / "kubectl.log").as_posix(), **env)
    job = tmp_path / "job.yaml"
    return result, yaml.safe_load(job.read_text(encoding="utf-8")) if job.exists() else None


def test_the_job_verifies_restores_rehearses_and_removes(tmp_path):
    result, job = _kubernetes(tmp_path, "testlookup", IMAGE, BACKUP, FAKE_IMAGE="registry.example/postgres:16-alpine")

    assert result.returncode == 0, result.stderr
    assert "the log" in result.stdout and "Rehearsal passed" in result.stdout
    pod = job["spec"]["template"]["spec"]
    assert job["spec"]["backoffLimit"] == 0 and pod["restartPolicy"] == "Never"
    verify, copy = pod["initContainers"]
    assert verify["command"] == ["/bin/sh", "/scripts/restore.sh", "verify"]
    assert {"name": "RESTORE_FILE", "value": BACKUP} in verify["env"]
    [script] = copy["args"]
    assert f"DROP DATABASE IF EXISTS {COPY} WITH (FORCE)" in script and f"CREATE DATABASE {COPY}" in script
    assert "pg_restore --no-owner --exit-on-error" in script
    # A private registry's image, as the overlay already names it for the restore.
    assert {verify["image"], copy["image"]} == {"registry.example/postgres:16-alpine"}
    [rehearse] = pod["containers"]
    assert rehearse["image"] == IMAGE
    assert rehearse["command"] + rehearse["args"] == [
        "python", "/app/scripts/rehearse_upgrade.py", "--database", COPY, "--drop"]
    # The backups cannot be changed, and every volume that is mounted is there.
    for container in (verify, copy):
        assert {"name": "backups", "mountPath": "/backups", "readOnly": True} in container["volumeMounts"]
        assert {mount["name"] for mount in container["volumeMounts"]} == {volume["name"] for volume in pod["volumes"]}
    for container in (verify, copy, rehearse):
        assert container["securityContext"] == {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}


def test_the_job_uses_what_the_backup_component_ships():
    """The names in the script are only names: the component has to have them."""
    component = ROOT / "k8s" / "components" / "backup"
    script = (ROOT / "scripts" / "rehearse-k8s-upgrade.sh").read_text(encoding="utf-8")
    kustomization = yaml.safe_load((component / "kustomization.yaml").read_text(encoding="utf-8"))
    [scripts] = [entry for entry in kustomization["configMapGenerator"] if entry["name"] == "testlookup-backup-scripts"]
    assert {"lib.sh", "restore.sh"} <= set(scripts["files"])
    assert "configMap: {name: testlookup-backup-scripts}" in script
    [claim] = [doc["metadata"]["name"] for doc in yaml.safe_load_all((component / "pvc.yaml").read_text(encoding="utf-8"))]
    assert f"claimName: {claim}" in script
    library = (component / "lib.sh").read_text(encoding="utf-8")
    for used in ("pg_setup", "wait_for", "postgres_ready", "log"):
        assert re.search(rf"^{used}\(\)", library, re.MULTILINE), used


def test_a_copy_someone_else_made_is_used_as_it_is_and_kept(tmp_path):
    result, job = _kubernetes(tmp_path, "testlookup", IMAGE, REHEARSAL_DB="tl_rehearsal_rds", REHEARSAL_RUN_AS_USER="none")
    assert result.returncode == 0, result.stderr
    pod = job["spec"]["template"]["spec"]
    assert not pod.get("initContainers") and not pod.get("volumes")
    assert pod["containers"][0]["args"] == ["--database", "tl_rehearsal_rds"]
    assert pod["securityContext"]["runAsUser"] is None                # OpenShift gives the namespace its own


@pytest.mark.parametrize("arguments", [("testlookup", IMAGE, BACKUP), ("testlookup", IMAGE)], ids=["restored", "own-copy"])
@pytest.mark.parametrize("overlay", ["k3s", "openshift-artifactory"])
def test_the_pod_reaches_postgres_and_no_service_sends_it_requests(tmp_path, overlay, arguments):
    _, job = _kubernetes(tmp_path, *arguments)
    labels = job["spec"]["template"]["metadata"]["labels"]
    postgres = template_labels(overlay_files(overlay))["testlookup-postgres"]
    policies = policies_for(overlay)
    assert admits(policies, postgres, labels, 5432)
    services = yaml.safe_load_all((ROOT / "k8s/base/services.yaml").read_text(encoding="utf-8"))
    for service in filter(None, services):
        selector = service["spec"].get("selector")
        assert not selector or not set(selector.items()) <= set(labels.items()), service["metadata"]["name"]


def test_a_failed_job_shows_its_log_and_fails(tmp_path):
    result, _ = _kubernetes(tmp_path, "testlookup", IMAGE, BACKUP, FAKE_RESULT="Failed=True")
    assert result.returncode == 1
    assert "do not upgrade yet. The live database was not changed." in result.stderr
    assert "the log" in result.stderr and "Rehearsal passed" not in result.stdout


@pytest.mark.parametrize(("arguments", "extra", "reason"), [
    (("testlookup",), {}, "Usage:"),
    (("Test_Lookup", IMAGE), {}, "invalid Kubernetes namespace"),
    (("testlookup", "image with spaces"), {}, "invalid backend image"),
    (("testlookup", IMAGE, "../outside.tar.gz"), {}, "bare file name"),
    (("testlookup", IMAGE, BACKUP), {"REHEARSAL_DB": "testlookup"}, 'contain "rehearsal"'),
    (("testlookup", IMAGE, BACKUP), {"REHEARSAL_DB": 'rehearsal"; drop'}, 'contain "rehearsal"'),
    (("testlookup", IMAGE, BACKUP), {"REHEARSAL_RUN_AS_USER": "0"}, "non-zero UID"),
], ids=["no-image", "namespace", "image", "path", "live-name", "quoting", "root"])
def test_bad_input_is_refused_before_a_job_is_made(tmp_path, arguments, extra, reason):
    result, job = _kubernetes(tmp_path, *arguments, **extra)
    assert result.returncode == 2
    assert reason in result.stderr
    assert job is None


# ── both ─────────────────────────────────────────────────────────────────────


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no executable bit")
@pytest.mark.parametrize("name", ["scripts/ops/rehearse-upgrade.sh", "scripts/rehearse-k8s-upgrade.sh"])
def test_the_wrappers_can_be_started(name):
    assert os.access(ROOT / name, os.X_OK)


def test_the_migration_pod_never_answers_for_the_api():
    """It carries the API's label for the network policies, so the API's Service selects it. Kept out by never being
    ready: until 2026-12-29 the Service sent it live requests for as long as the migrations ran."""
    script = (ROOT / "scripts" / "run-k8s-migrations.sh").read_text(encoding="utf-8")
    manifest = script.split('cat <<EOF | "$KCLI" create -f -\n', 1)[1].split("\nEOF\n", 1)[0]
    job = yaml.safe_load(re.sub(r"\$\{[A-Za-z_]+\}", "x", manifest))
    template = job["spec"]["template"]
    assert template["metadata"]["labels"]["app"] == "testlookup-backend"
    [migrate] = template["spec"]["containers"]
    assert migrate["readinessProbe"]["exec"]["command"] == ["false"]
