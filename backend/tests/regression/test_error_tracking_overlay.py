"""The error-tracking overlay: what it runs, who can reach it, and that it stays optional.

A grouped error names the application's functions, files and lines, and its
message can quote data. The server that stores them is reached from a browser,
so it has a host port; that port must stay on loopback, its database must be
reachable by it alone, and sign-up must close after the first account. The
client is an optional build extra: the default image and the default settings
must not change.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND = REPO_ROOT / "backend"
OVERLAY = REPO_ROOT / "docker-compose.error-tracking.yml"
LOCK = REPO_ROOT / "infra" / "monitoring" / "glitchtip" / "image-lock.json"
SERVERS = ("glitchtip", "glitchtip-postgres")
CLIENTS = {"backend", "worker", "worker-children"}

if not OVERLAY.exists():  # backend-only checkout
    pytest.skip("infra/ not present", allow_module_level=True)


def _overlay() -> dict:
    return yaml.safe_load(OVERLAY.read_text(encoding="utf-8"))


def _service(name: str) -> dict:
    return _overlay()["services"][name]


def test_the_overlay_runs_exactly_the_locked_images_by_digest() -> None:
    locked = json.loads(LOCK.read_text(encoding="utf-8"))["images"]
    manifest = [
        line.split() for line in (REPO_ROOT / "deploy" / "images.manifest.txt").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]

    assert [entry["image"] for entry in locked] == [_service(name)["image"] for name in SERVERS]
    for entry in locked:
        assert re.fullmatch(r"[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}", entry["image"]), entry["image"]
        assert entry["image"].split("@")[0].rsplit(":", 1)[1] in entry["digest_source"]
        assert [entry["image"], "infra", "telemetry", "telemetry-external"] in manifest, (
            "a prerequisite of this overlay alone: a telemetry archive lists it and does not carry it"
        )
    assert [entry["license"] for entry in locked] == ["MIT", "PostgreSQL"]


def test_both_servers_run_confined() -> None:
    for name in SERVERS:
        service = _service(name)
        assert service["read_only"] is True and service["cap_drop"] == ["ALL"], name
        assert "cap_add" not in service and "privileged" not in service and "network_mode" not in service, name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert service["mem_limit"] and service["cpus"] and service["healthcheck"]["test"], name
        assert service["logging"]["options"]["max-size"], name
    assert _service("glitchtip-postgres")["user"] == "70:70", "the image's postgres user, so no capability is needed"
    assert "user" not in _service("glitchtip"), "the image already runs as its own unprivileged user"


def test_the_web_page_is_published_on_loopback_only_and_the_database_not_at_all() -> None:
    overlay = _overlay()

    assert _service("glitchtip")["ports"] == ["${MONITORING_PUBLISH_ADDR:-127.0.0.1}:8003:8000"]
    assert "ports" not in _service("glitchtip-postgres")
    assert _service("glitchtip-postgres")["networks"] == ["error_tracking_storage"]
    assert _service("glitchtip")["networks"] == [
        "error_tracking_ingress", "error_tracking_storage", "error_tracking_web",
    ]
    assert overlay["networks"] == {
        "error_tracking_ingress": {"internal": True},
        "error_tracking_storage": {"internal": True},
        "error_tracking_web": {"driver": "bridge"},
    }
    assert set(overlay["volumes"]) == {"glitchtip-postgres-data", "glitchtip-uploads"}
    used = {
        port
        for file in REPO_ROOT.glob("docker-compose*.yml") if file != OVERLAY
        for port in re.findall(r"^\s*- \"?[^#\n]*?:(\d+):\d+", file.read_text(encoding="utf-8"), re.MULTILINE)
    }
    assert {"8000", "3001"} <= used, "the scan must see the ports the other files publish"
    assert "8003" not in used, "another Compose file already publishes host port 8003"


def test_the_server_needs_its_two_secrets_and_ships_no_default_for_them() -> None:
    env = _service("glitchtip")["environment"]
    database = _service("glitchtip-postgres")["environment"]

    assert env["SECRET_KEY"].startswith("${GLITCHTIP_SECRET_KEY:?")
    assert database["POSTGRES_PASSWORD"].startswith("${GLITCHTIP_DB_PASSWORD:?")
    assert re.fullmatch(
        r"postgres://glitchtip:\$\{GLITCHTIP_DB_PASSWORD:\?[^}]+\}@glitchtip-postgres:5432/glitchtip", env["DATABASE_URL"]
    )
    assert (database["POSTGRES_USER"], database["POSTGRES_DB"]) == ("glitchtip", "glitchtip")
    assert "POSTGRES_HOST_AUTH_METHOD" not in database, "upstream's sample trusts every connection; this one does not"


def test_the_server_is_closed_to_sign_up_sends_no_mail_and_does_errors_only() -> None:
    env = _service("glitchtip")["environment"]

    assert env["ENABLE_USER_REGISTRATION"] == "False", "open only until the first account exists"
    assert env["ENABLE_ORGANIZATION_CREATION"] == "False"
    assert env["EMAIL_URL"] == "${GLITCHTIP_EMAIL_URL:-consolemail://}", "mail goes to the log unless an operator says where"
    assert env["VALKEY_URL"] == "", "Postgres is the queue and the cache: no third service"
    for switch in ("GLITCHTIP_ENABLE_UPTIME", "GLITCHTIP_ENABLE_LOGS", "GLITCHTIP_ENABLE_MCP", "ENABLE_ADMIN", "ENABLE_OPENAPI"):
        assert env[switch] == "False", switch
    assert env["GLITCHTIP_RETENTION_DAYS"] == "${ERROR_TRACKING_RETENTION_DAYS:-30}", "errors are not kept for ever"
    assert _service("glitchtip")["depends_on"] == {"glitchtip-postgres": {"condition": "service_healthy"}}
    assert _service("glitchtip-postgres")["command"] == ["postgres", "-c", "max_locks_per_transaction=512"]


def test_only_the_processes_that_run_requests_and_tasks_report() -> None:
    services = _overlay()["services"]
    base = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    clients = {name for name, service in services.items() if "ERROR_TRACKING_ENABLED" in (service.get("environment") or {})}

    assert clients == CLIENTS and clients <= set(base)
    assert set(services) == clients | set(SERVERS)
    for name in clients:
        env = services[name]["environment"]
        assert env["ERROR_TRACKING_ENABLED"] == "true"
        assert env["ERROR_TRACKING_DSN"] == "${ERROR_TRACKING_DSN:-}", "empty until a project exists: no key is shipped"
        assert services[name]["networks"] == ["error_tracking_ingress"], "reporters cannot reach the database"
        assert "build" not in services[name], "the overlay must also apply to the release file, which has no build"


def test_every_client_setting_the_overlay_sets_is_one_the_backend_reads() -> None:
    from app.core.config import Settings

    for name in CLIENTS:
        for key in _service(name)["environment"]:
            assert key in Settings.model_fields, f"{name}: {key} is not a backend setting"


def test_the_client_is_an_optional_build_extra_with_a_hashed_lock() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    wanted = [
        line.strip() for line in (BACKEND / "requirements-error-tracking.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    lock = (BACKEND / "requirements-error-tracking-lock.txt").read_text(encoding="utf-8")
    pins = dict(pin.split("==") for pin in re.findall(r"^([a-z0-9_.-]+==\S+)", lock, re.MULTILINE))
    main = (BACKEND / "requirements-lock.txt").read_text(encoding="utf-8")

    assert "ARG INSTALL_ERROR_TRACKING=0" in dockerfile
    assert (
        'RUN if [ "$INSTALL_ERROR_TRACKING" = "1" ]; then pip install --no-cache-dir --require-hashes '
        "-r requirements-error-tracking-lock.txt; fi"
    ) in dockerfile
    assert len(wanted) == 1 and wanted[0] == f"sentry-sdk=={pins['sentry-sdk']}"
    assert set(pins) == {"sentry-sdk", "urllib3", "certifi"}
    for shared in ("urllib3", "certifi"):
        assert f"\n{shared}=={pins[shared]} " in main, f"{shared}: the extra must not replace the application's version"
    assert lock.count("--hash=sha256:") >= 6
    for name in ("requirements.txt", "requirements-lock.txt"):
        assert "sentry" not in (BACKEND / name).read_text(encoding="utf-8"), f"{name}: the client is optional"
    assert (
        "requirements-error-tracking.txt -c requirements-lock.txt -o requirements-error-tracking-lock.txt"
        in (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    )


def test_the_operator_guide_names_every_setting_and_the_build_argument() -> None:
    guide = (REPO_ROOT / "docs" / "operations" / "error-tracking.md").read_text(encoding="utf-8")

    for needle in (
        "INSTALL_ERROR_TRACKING=1", "ERROR_TRACKING_ENABLED", "ERROR_TRACKING_DSN", "ERROR_TRACKING_SAMPLE_RATE",
        "ERROR_TRACKING_SEND_MESSAGES", "ERROR_TRACKING_RETENTION_DAYS", "GLITCHTIP_SECRET_KEY",
        "GLITCHTIP_DB_PASSWORD", "GLITCHTIP_DOMAIN", "GLITCHTIP_EMAIL_URL", "GLITCHTIP_FROM_EMAIL",
        "docker-compose.error-tracking.yml", "client_not_installed", "no_dsn", "invalid_dsn", "glitchtip:8000",
        "request_id",
    ):
        assert needle in guide, needle
