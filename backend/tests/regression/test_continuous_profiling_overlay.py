"""The profiling overlay: what it runs, who can reach it, and that it stays optional.

A profile names the application's functions, files and line numbers. The
server that stores them has no login of its own, so a published port or a
shared network would hand that to anyone who can reach the host. The client is
an optional build extra: the default image and the default settings must not
change.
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
PYROSCOPE = REPO_ROOT / "infra" / "monitoring" / "pyroscope"
OVERLAY = REPO_ROOT / "docker-compose.profiling.yml"

if not OVERLAY.exists():  # backend-only checkout
    pytest.skip("infra/ not present", allow_module_level=True)


def _overlay() -> dict:
    return yaml.safe_load(OVERLAY.read_text(encoding="utf-8"))


def _server() -> dict:
    return _overlay()["services"]["pyroscope"]


def test_the_overlay_runs_exactly_the_locked_image_by_digest() -> None:
    lock = json.loads((PYROSCOPE / "image-lock.json").read_text(encoding="utf-8"))

    assert _server()["image"] == lock["image"]
    tag, _, digest = lock["image"].rpartition("@")
    version = tag.rsplit(":", 1)[1]
    assert digest.startswith("sha256:") and len(digest) == 71
    assert version in lock["upstream_release"] and version in lock["digest_source"]


def test_the_server_is_agpl_and_stays_outside_what_testlookup_distributes() -> None:
    lock = json.loads((PYROSCOPE / "image-lock.json").read_text(encoding="utf-8"))
    rows = [
        line.split() for line in (REPO_ROOT / "deploy" / "images.manifest.txt").read_text(encoding="utf-8").splitlines()
        if line.startswith("grafana/pyroscope")
    ]

    assert lock["license"] == "AGPL-3.0-only" and lock["bundle"] == "excluded"
    assert rows == [[lock["image"], "infra", "telemetry", "telemetry-external"]]


def test_the_server_is_reachable_only_on_its_two_private_networks_and_runs_confined() -> None:
    overlay, server = _overlay(), _server()

    assert "ports" not in server and "network_mode" not in server
    assert server["networks"] == ["profiling_ingress", "profiling_storage"]
    assert overlay["networks"] == {"profiling_ingress": {"internal": True}, "profiling_storage": {"internal": True}}
    assert server["read_only"] is True and server["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in server["security_opt"]
    assert server["volumes"] == ["pyroscope-data:/data"] and "pyroscope-data" in overlay["volumes"]
    assert server["mem_limit"] and server["cpus"]


def test_the_server_stores_only_the_applications_profiles_and_reports_nothing_out() -> None:
    flags = dict(flag.lstrip("-").split("=", 1) for flag in _server()["command"])

    assert flags["self-profiling.disable-push"] == "true"
    assert flags["usage-stats.enabled"] == "false"
    assert flags["retention-period"] == "${PROFILING_RETENTION:-7d}", "profiles are not kept for ever"
    assert flags["server.http-listen-port"] == "4040"
    assert flags["compactor.data-dir"].startswith("/data/"), "the root file system is read-only"


def test_only_the_processes_that_run_requests_and_tasks_are_profiled() -> None:
    services = _overlay()["services"]
    base = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    clients = {name for name, service in services.items() if "PROFILING_ENABLED" in (service.get("environment") or {})}

    assert clients == {"backend", "worker", "worker-children"} and clients <= set(base)
    for name in clients:
        env = services[name]["environment"]
        assert env["PROFILING_ENABLED"] == "true"
        assert env["PROFILING_SERVER_ADDRESS"] == "http://pyroscope:4040"
        assert services[name]["networks"] == ["profiling_ingress"], "writers do not share the read network"
        assert "build" not in services[name], "the overlay must also apply to the release file, which has no build"
    assert services["grafana"]["networks"] == ["profiling_storage"]
    assert set(services) == clients | {"pyroscope", "grafana"}


def test_every_client_setting_the_overlay_sets_is_one_the_backend_reads() -> None:
    from app.core.config import Settings

    for name, service in _overlay()["services"].items():
        for key in service.get("environment") or {}:
            assert key in Settings.model_fields, f"{name}: {key} is not a backend setting"


def test_grafana_reads_profiles_through_a_data_source_its_image_already_holds() -> None:
    mounts = _overlay()["services"]["grafana"]["volumes"]
    source, target, mode = mounts[0].split(":")
    provisioned = yaml.safe_load((REPO_ROOT / source).read_text(encoding="utf-8"))["datasources"]
    shipped = {
        ds.get("uid") or ds["name"]
        for file in (REPO_ROOT / "infra" / "monitoring" / "grafana").rglob("*datasources*")
        if file.is_file()
        for ds in yaml.safe_load(file.read_text(encoding="utf-8")).get("datasources", [])
    }

    assert len(mounts) == 1 and mode == "ro"
    assert target == "/etc/grafana/provisioning/datasources/pyroscope.yml", "its own file: it replaces no other data source"
    placeholder = REPO_ROOT / "infra" / "monitoring" / "grafana" / "provisioning" / "datasources" / "pyroscope.yml"
    assert yaml.safe_load(placeholder.read_text(encoding="utf-8")) == {"apiVersion": 1, "datasources": []}, (
        "the mount target must exist in the read-only provisioning directory, and add nothing without the overlay"
    )
    assert [(d["type"], d["url"], d["editable"], d["isDefault"]) for d in provisioned] == [
        ("grafana-pyroscope-datasource", "http://pyroscope:4040", False, False),
    ]
    assert provisioned[0]["uid"] not in shipped
    monitoring = (REPO_ROOT / "docker-compose.monitoring.yml").read_text(encoding="utf-8")
    assert 'GF_PLUGINS_PREINSTALL_DISABLED: "true"' in monitoring, "the plugin must come from the image, not a download"


def test_the_client_is_an_optional_build_extra_with_a_hashed_lock() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    wanted = [
        line.strip() for line in (BACKEND / "requirements-profiling.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    lock = (BACKEND / "requirements-profiling-lock.txt").read_text(encoding="utf-8")
    pins = re.findall(r"^([a-z0-9_.-]+==\S+)", lock, re.MULTILINE)

    assert "ARG INSTALL_PROFILING=0" in dockerfile
    assert (
        'RUN if [ "$INSTALL_PROFILING" = "1" ]; then pip install --no-cache-dir --require-hashes '
        "-r requirements-profiling-lock.txt; fi"
    ) in dockerfile
    assert wanted == pins and len(pins) == 1, "one package, no dependencies: the lock holds nothing else"
    assert lock.count("--hash=sha256:") >= 4
    for name in ("requirements.txt", "requirements-lock.txt"):
        assert "pyroscope" not in (BACKEND / name).read_text(encoding="utf-8"), f"{name}: the client has no Windows build"
    assert "requirements-profiling.txt -o requirements-profiling-lock.txt" in (REPO_ROOT / "Makefile").read_text(encoding="utf-8")


def test_the_operator_guide_names_every_setting_and_the_build_argument() -> None:
    guide = (REPO_ROOT / "docs" / "operations" / "continuous-profiling.md").read_text(encoding="utf-8")

    for needle in (
        "INSTALL_PROFILING=1", "PROFILING_ENABLED", "PROFILING_SERVER_ADDRESS", "PROFILING_SAMPLE_RATE",
        "PROFILING_RETENTION", "docker-compose.profiling.yml", "client_not_installed", "AGPL",
    ):
        assert needle in guide, needle
