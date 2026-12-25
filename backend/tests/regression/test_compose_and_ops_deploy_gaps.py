"""Compose, local-setup and day-2 scripts must not report a deploy that did not happen.

Deployment review 2026-12-23. The ops scripts run here for real against a stub
``docker`` that records its calls; the sample upload talks to a local HTTP
server. No container is started.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from app.core.config import Settings
from app.db.compose_budget_gate import calculate
from tests.shell_utils import bash_environment

pytestmark = pytest.mark.regression

ROOT = Path(__file__).resolve().parents[3]
BASE_FILES = ("docker-compose.yml", "docker-compose.release.yml", "docker-compose.dev-lite.yml")
DATASTORES = {"postgres", "mongo", "redis", "minio"}
TAG = "v9.9.9"
APP = "ghcr.io/test-intelligence/testlookup"
TAGGED = f"postgres:16-alpine\n{APP}/backend:@V@\n{APP}/frontend:@V@\n{APP}/mcp:@V@\n"
PINNED = f"postgres:16-alpine\n{APP}/backend@sha256:{'b' * 64}\n"
_TIMEOUT_S = 300  # a hang guard: process start-up is slow on Windows


def _bash() -> str:
    candidates = [r"C:\Program Files\Git\bin\bash.exe"] if os.name == "nt" else []
    candidates.append(shutil.which("bash") or "")
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise pytest.skip.Exception("no bash on this machine")


def _run_with_stubs(tmp_path: Path, stubs: dict[str, str], command: str, cwd: Path, **extra: str):
    """Run ``command`` in bash with ``stubs`` as the only programs of those names it can reach.

    Changing PATH in the environment is not enough: Git Bash puts ~/bin and its
    own directories in front of it, so a real docker could answer instead. The
    stubs go first inside the shell, which exits if one of them does not win.
    """
    directory = tmp_path / "stubs"
    directory.mkdir()
    for name, body in stubs.items():
        (directory / name).write_bytes(body.encode())
        (directory / name).chmod(0o755)
    bash = _bash()
    env = bash_environment(bash)
    for name in ("TAG", "TESTLOOKUP_VERSION", "TL_COMPOSE", "COMPOSE_FILE"):
        env.pop(name, None)
    env.update(STUB_DIR=directory.as_posix(), STUB_NAMES=" ".join(stubs), **extra)
    guard = (
        'STUBS="$(cd "$STUB_DIR" && pwd)" || exit 97; export PATH="$STUBS:$PATH"; '
        'for n in $STUB_NAMES; do [ "$(command -v "$n")" = "$STUBS/$n" ] || { echo "stub $n not in use" >&2; exit 97; }; done; '
    )
    result = subprocess.run([bash, "-c", guard + command], cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=_TIMEOUT_S)
    assert result.returncode != 97, result.stderr
    return result


def _compose(name: str) -> dict:
    class Loader(yaml.SafeLoader):
        pass

    Loader.add_multi_constructor("!", lambda loader, suffix, node: None)
    return yaml.load((ROOT / name).read_text(encoding="utf-8"), Loader=Loader)  # noqa: S506 - SafeLoader subclass


# ── The ops scripts against a stub docker ───────────────────────────────────

_DOCKER = r'''#!/usr/bin/env bash
printf '%s|%s\n' "${TESTLOOKUP_VERSION:-}" "$*" >> "$FAKE_LOG"
case "$*" in
  *"config --services"*) cat "$FAKE_DIR/services" ;;
  *"config --images"*)   sed "s/@V@/${TESTLOOKUP_VERSION:-latest}/" "$FAKE_DIR/images" ;;
  *config)               exec cat "$FAKE_DIR/config" ;;  # exec: fails on a closed pipe, as compose does
  *"ps -q backend"*)     echo cid ;;
  inspect*)              cat "$FAKE_DIR/running" ;;
  *"alembic heads"*)     echo "head-of-${TESTLOOKUP_VERSION:-running} (head)" ;;
  *alembic_version*)     echo 0282 ;;
  *"--services"*)        printf 'postgres\nmongo\nredis\nminio\n' ;;
esac
exit 0
'''


def _ops(tmp_path: Path, command: str, *, images: str = TAGGED, running: str = f"{APP}/backend:{TAG}",
         config: str = "services: {}\n", services: str = "postgres\nbackend\nworker-children\n", **extra: str):
    for name, body in (("images", images), ("running", running), ("config", config), ("services", services)):
        (tmp_path / name).write_bytes(body.encode())
    # curl and python3 are stubbed so the readiness and smoke checks never reach a real stack.
    noop = "#!/usr/bin/env bash\n"
    result = _run_with_stubs(tmp_path, {"docker": _DOCKER, "curl": noop, "python3": noop}, command, ROOT,
                             FAKE_DIR=tmp_path.as_posix(), FAKE_LOG=(tmp_path / "docker.log").as_posix(),
                             BACKUP_DIR=(tmp_path / "backups").as_posix(), **extra)
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    return result, calls


def _changing(calls: list[str]) -> list[str]:
    return [c for c in calls if re.search(r"\b(pull|up|build|stop|run|down)\b", c.split("|", 1)[1])]


def test_an_upgrade_by_tag_passes_only_on_the_tagged_image(tmp_path):
    result, calls = _ops(tmp_path, "bash scripts/ops/upgrade.sh", TAG=TAG)
    assert result.returncode == 0, result.stderr
    assert "UPGRADE VERDICT: PASS" in result.stdout
    changing = _changing(calls)
    assert changing and all(c.startswith(f"{TAG}|") for c in changing)
    # It would delete the containers of an overlay TL_COMPOSE does not name.
    assert not any("--remove-orphans" in c for c in calls)


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"images": PINNED}, "TL_INSTALLER_VERSION=" + TAG),
    ({"images": TAGGED.replace("mcp:@V@", "mcp:v1.0.0")}, "selects " + APP + "/mcp:v1.0.0"),
    ({"images": ""}, "could not read the application images"),
    # Longer than a pipe holds: a reader that stops at the first match makes compose fail.
    ({"config": "services:\n  backend:\n    build: .\n" + "    # more\n" * 40_000}, "built from source"),
], ids=["pinned-by-digest", "another-tag", "unreadable", "source-build"])
def test_an_upgrade_whose_tag_cannot_apply_is_refused_untouched(tmp_path, overrides, reason):
    result, calls = _ops(tmp_path, "bash scripts/ops/upgrade.sh", TAG=TAG, **overrides)
    assert result.returncode != 0
    assert "PASS" not in result.stdout
    assert reason in result.stderr
    assert _changing(calls) == []


def test_an_upgrade_that_left_the_old_backend_running_fails(tmp_path):
    result, _ = _ops(tmp_path, "bash scripts/ops/upgrade.sh", TAG=TAG, running=f"{APP}/backend:v1.0.0")
    assert result.returncode != 0
    assert "PASS" not in result.stdout
    assert "backend:v1.0.0" in result.stderr
    assert "stop backend worker-children" in result.stderr, "the rollback steps must stop every app service"


def test_a_digest_install_may_still_upgrade_without_a_tag(tmp_path):
    """After the installer wrote new digests, the scripted sequence is still useful."""
    result, _ = _ops(tmp_path, "bash scripts/ops/upgrade.sh", images=PINNED)
    assert result.returncode == 0, result.stderr


def test_preflight_reads_the_migrations_of_the_target_tag(tmp_path):
    result, _ = _ops(tmp_path, "bash scripts/ops/preflight.sh", TAG=TAG)
    assert result.returncode == 0, result.stderr
    assert f"Code head     : head-of-{TAG}" in result.stdout


def test_preflight_refuses_a_tag_on_a_digest_install(tmp_path):
    result, _ = _ops(tmp_path, "bash scripts/ops/preflight.sh", TAG=TAG, images=PINNED)
    assert result.returncode != 0
    assert "TL_INSTALLER_VERSION" in result.stderr
    assert "up to date" not in result.stdout


@pytest.mark.parametrize("name", BASE_FILES)
def test_quiescing_stops_every_service_that_is_not_a_datastore(tmp_path, name):
    services = set(_compose(name)["services"])
    assert "worker-children" in services
    result, calls = _ops(tmp_path, "source scripts/ops/lib.sh; stop_app_services", services="\n".join(services) + "\n")
    assert result.returncode == 0, result.stderr
    (stop,) = [c for c in calls if " stop " in c]
    stopped = set(stop.split(" stop ", 1)[1].split())
    assert stopped == services - DATASTORES - {"ollama", "chromadb"}


def test_quiescing_stops_the_script_when_the_services_are_unknown(tmp_path):
    result, _ = _ops(tmp_path, "source scripts/ops/lib.sh; stop_app_services; echo went-on", services="")
    assert result.returncode != 0
    assert "went-on" not in result.stdout


def test_the_restore_checklist_names_the_key_that_decrypts_credentials():
    text = (ROOT / "scripts/ops/restore.sh").read_text(encoding="utf-8")
    assert "copy APP_SECRET_KEY" in text[text.index("Post-restore checklist:"):]


@pytest.mark.parametrize("name", ["scripts/ops/restore.sh", "k8s/components/backup/README.md",
                                  "user-guide/administration.md"])
def test_the_restore_texts_say_how_fast_the_search_index_returns(name):
    """They said "within the hour"; the hourly job adds this many results a run."""
    limit = Settings.model_fields["SEARCH_INDEX_INCREMENTAL_LIMIT"].default
    text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
    assert f"up to {limit:,} a run" in text and "within the hour" not in text


# ── Air-gapped override ─────────────────────────────────────────────────────


def test_the_airgap_override_repoints_every_release_service():
    release = _compose("docker-compose.release.yml")["services"]
    airgap = _compose("docker-compose.airgap.yml")["services"]
    unmoved = [s for s in release if not str(airgap.get(s, {}).get("image", "")).startswith("${TESTLOOKUP_")]
    assert unmoved == [], "an air-gapped host would pull these from a public registry"


@pytest.mark.parametrize("name", ["docker-compose.airgap.yml", "docs/operations/deploy-compose.md"])
def test_the_registry_examples_follow_the_import_script(name):
    """import-bundle.sh: do NOT append /testlookup, the app refs already carry it."""
    text = (ROOT / name).read_text(encoding="utf-8")
    values = re.findall(r"export TESTLOOKUP_REGISTRY=(\S+)", text)
    assert values and not [v for v in values if v.endswith("/testlookup")]


# ── Connection budget and broker ────────────────────────────────────────────


def _budget(name: str, env: dict[str, str]) -> dict[str, str]:
    declared = _compose(name)["services"]["db-budget-check"]["environment"]
    return {k: re.sub(r"\$\{(\w+):-(\w+)\}", lambda m: env.get(m[1], m[2]), str(v)) for k, v in declared.items()}


def test_the_gcp_example_passes_the_budget_gate_it_is_started_through():
    lines = (ROOT / ".env.gcp-vm.example").read_text(encoding="utf-8").splitlines()
    env = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    assert calculate(_budget("docker-compose.release.yml", env))["required"] == 17


def test_a_refused_budget_names_the_variable_and_the_value_to_set():
    with pytest.raises(RuntimeError, match="PG_COMPOSE_REQUIRED_CONNECTIONS=31 "):
        calculate(_budget("docker-compose.release.yml", {"CELERY_CONCURRENCY": "8"}))


@pytest.mark.parametrize(("name", "base"), [("docker-compose.release.yml", 15), ("docker-compose.yml", 6)])
def test_the_sizing_guide_formula_matches_the_gate(name, base):
    assert f"{base} + 2 × concurrency for `{name}`" in (ROOT / "user-guide/sizing.md").read_text(encoding="utf-8")
    env = {"CELERY_CONCURRENCY": "8", "PG_COMPOSE_REQUIRED_CONNECTIONS": str(base + 16)}
    assert calculate(_budget(name, env))["required"] == base + 16


@pytest.mark.parametrize("name", BASE_FILES)
def test_the_broker_never_evicts_keys_without_a_ttl(name):
    assert "--maxmemory-policy volatile-lru" in _compose(name)["services"]["redis"]["command"]


# ── Local setup ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("arguments", [(), ("--lite",)], ids=["full", "lite"])
def test_local_setup_writes_an_env_the_development_stack_starts_on(tmp_path, arguments):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("scripts/local_dev_setup_common.sh", "scripts/gen-dev-env.sh", ".env.example", "docker-compose.yml",
                 "docker-compose.release.yml"):
        shutil.copy(ROOT / name, repo / name)
    result = _run_with_stubs(
        tmp_path, {"docker": "#!/usr/bin/env bash\nexit 0\n"},
        " ".join(["bash scripts/local_dev_setup_common.sh --skip-verify --skip-model-pull", *arguments]), repo)
    assert result.returncode == 0, result.stderr
    written = (repo / ".env").read_text(encoding="utf-8")
    assert re.search(r"^APP_ENV=development$", written, re.MULTILINE)
    assert re.search(r"^DEV_AUTO_LOGIN_ENABLED=true$", written, re.MULTILINE)
    assert "placeholder" not in result.stdout, "a generated file needs no warning"
    assert ("Flower:" in result.stdout) == (not arguments), "the lite stack has no Flower or MCP server"


def test_windows_setup_uses_the_same_generator():
    text = (ROOT / "scripts/local_dev_setup_windows.ps1").read_text(encoding="utf-8")
    assert '& $bash "scripts/gen-dev-env.sh"' in text
    assert 'Copy-Item ".env.example"' not in text


def test_the_dev_lite_guide_names_every_variable_the_file_requires():
    compose = (ROOT / "docker-compose.dev-lite.yml").read_text(encoding="utf-8")
    guide = (ROOT / "docs/operations/deploy-compose.md").read_text(encoding="utf-8")
    section = guide[guide.index("## Dev-lite stack"):guide.index("## Release images without a clone")]
    required = set(re.findall(r"\$\{(\w+):\?", compose))
    assert required and [v for v in required if f"`{v}`" not in section] == []


# ── make demo: the sample upload ────────────────────────────────────────────


def _upload(tmp_path: Path, *, projects_after: int = 0, ingest_status: int = 202, ready: int = 200, wait: str = "20"):
    seen = {"projects": 0, "uploads": []}

    class Api(BaseHTTPRequestHandler):
        def _answer(self, status: int, body: object) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path == "/health/ready":
                return self._answer(ready, {})
            seen["projects"] += 1
            return self._answer(200, [{"id": "project-1"}] if seen["projects"] > projects_after else [])

        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if "dev-login" in self.path:
                return self._answer(200, {"access_token": "t"})
            seen["uploads"].append(body)
            return self._answer(ingest_status, {})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        bash = _bash()
        env = bash_environment(bash)
        env.update(TL_API=f"http://127.0.0.1:{server.server_port}", TL_DEMO_WAIT_SECONDS=wait, NO_PROXY="127.0.0.1")
        result = subprocess.run([bash, "scripts/demo/upload-samples.sh", "samples/junit/auth-suite.xml",
                                 "samples/junit/payment-suite.xml"], cwd=ROOT, env=env, capture_output=True, text=True,
                                encoding="utf-8", timeout=_TIMEOUT_S)
    finally:
        server.shutdown()
        server.server_close()
    return result, seen


def test_the_demo_waits_for_a_seeded_project_then_uploads(tmp_path):
    result, seen = _upload(tmp_path, projects_after=1)
    assert result.returncode == 0, result.stderr
    assert len(seen["uploads"]) == 2
    assert all(b"project-1" in body for body in seen["uploads"])


@pytest.mark.parametrize(("setup", "message"), [
    ({"ingest_status": 500}, "2 of 2 sample uploads failed"),
    ({"projects_after": 10**6, "wait": "1"}, "no project appeared"),
    ({"ready": 503, "wait": "1"}, "the backend was not ready"),
], ids=["upload-refused", "no-seed", "never-ready"])
def test_the_demo_fails_when_its_data_did_not_arrive(tmp_path, setup, message):
    result, _ = _upload(tmp_path, **setup)
    assert result.returncode != 0
    assert message in result.stderr


def test_make_demo_announces_itself_only_after_the_upload_script():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = makefile[makefile.index("\ndemo: .env"):makefile.index("Demo ready!")]
    assert re.search(r"^\t@bash scripts/demo/upload-samples\.sh samples/junit/\*\.xml$", recipe, re.MULTILINE)
