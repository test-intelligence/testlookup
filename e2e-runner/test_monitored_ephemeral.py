"""Offline orchestration contracts, with an optional real Compose render."""
from __future__ import annotations

import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from types import SimpleNamespace
import uuid

import httpx
import pytest

import monitored_ephemeral as harness
import monitored_signal_entry as entry
import monitored_signal_seed as seed
import monitored_signal_beat as beat

PROJECT = "tl-e2e-" + "a" * 12
MANIFEST = {
    "schema_version": 1, "source_sha": "a" * 40, "version": "0.1.0",
    "images": {component: {"source_ref": f"example.invalid/testlookup/{component}@sha256:" + digit * 64}
               for component, digit in (("backend", "1"), ("frontend", "2"), ("mcp", "3"))},
}


def rendered(directory, project=PROJECT):
    return {
        "name": project,
        "services": {
            **{role: {"image": MANIFEST["images"]["mcp" if role == "mcp" else "backend"]["source_ref"],
                       "ports": ["0.0.0.0:8000:8000"], "container_name": "old-global-name", "networks": {"testlookup_net": {}, "chroma_net": {}},
                       "environment": {"CELERY_BROKER_URL": "redis://synthetic-broker", "CELERY_RESULT_BACKEND": "redis://synthetic-results"}}
               for role in harness.ROLES},
            "loki": {"image": "example.invalid/loki@sha256:" + "4" * 64, "volumes": [{"type": "bind", "source": str(directory / "loki.yml")}],
                     "logging": {"driver": "local", "options": {"max-size": "10m", "max-file": "3"}}},
            "jaeger": {"image": "example.invalid/jaeger@sha256:" + "5" * 64, "healthcheck": {"disable": True}},
            "beat": {"image": MANIFEST["images"]["backend"]["source_ref"]},
        },
        "networks": {name: {"internal": False} for name in (*harness.NETWORKS, "chroma_net")},
        "volumes": {"database": {}}, "secrets": {"metrics": {"file": str(directory / "token")}},
    }


def test_rendered_topology_has_no_published_services_or_application_query_access(tmp_path):
    config = harness.restrict_rendered(rendered(tmp_path), tmp_path, MANIFEST, PROJECT)
    assert set(config["services"]["beat"]["networks"]) == {"testlookup_net"}
    assert all("ports" not in service and "container_name" not in service for service in config["services"].values())
    for role in harness.ROLES:
        assert set(config["services"][role]["networks"]) == {"testlookup_net", "telemetry_ingress"}
    assert all(value["internal"] and value["name"].startswith(PROJECT + "_") for value in config["networks"].values())
    assert config["volumes"]["database"]["name"] == PROJECT + "_database"


def refused_by_podman(config):
    """Services whose log driver Podman's container create would refuse."""
    return sorted(name for name, service in config["services"].items()
                  if (service.get("logging") or {}).get("driver") not in {None, *harness.PODMAN_LOG_DRIVERS})


def test_podman_profile_leaves_the_engine_default_for_a_log_driver_podman_refuses():
    def overlay_services():
        return {"services": {
            "loki": {"logging": {"driver": "local", "options": {"max-size": "10m", "max-file": "3"}}},
            "prometheus": {"logging": {"driver": "json-file", "options": {"max-size": "10m"}}},
            "jaeger": {"logging": {"options": {"max-size": "10m"}}},
            "postgres": {},
        }}

    assert refused_by_podman(overlay_services()) == ["loki"]
    podman = harness.engine_log_drivers(overlay_services(), "podman")
    assert refused_by_podman(podman) == []
    assert "logging" not in podman["services"]["loki"]
    # A driver Podman has, and options with no driver, are the candidate's and stay.
    assert podman["services"]["prometheus"] == overlay_services()["services"]["prometheus"]
    assert podman["services"]["jaeger"] == overlay_services()["services"]["jaeger"]
    # Docker has the `local` driver, so its profile is the candidate's own.
    assert harness.engine_log_drivers(overlay_services(), "docker") == overlay_services()


def refused_by_compose_wait(config):
    """Services whose container ``up --wait`` of Compose v2.38.2 fails on.

    Compose creates a disabled check as the check ``NONE``, and that version
    then asks the container for a health status it never has.
    """
    return sorted(name for name, service in config["services"].items()
                  if (service.get("healthcheck") or {}).get("disable") or (service.get("healthcheck") or {}).get("test") == ["NONE"])


def test_profile_renders_a_disabled_health_check_as_no_check_for_the_wait():
    def overlay_services():
        return {"services": {
            "jaeger": {"healthcheck": {"disable": True}},
            "written-out": {"healthcheck": {"test": ["NONE"]}},
            "prometheus": {"healthcheck": {"test": ["CMD", "wget", "-qO-", "http://localhost:9090/-/healthy"], "interval": "20s"}},
            "loki": {},
        }}

    assert refused_by_compose_wait(overlay_services()) == ["jaeger", "written-out"]
    waitable = harness.waitable_healthchecks(overlay_services())
    assert refused_by_compose_wait(waitable) == []
    assert "healthcheck" not in waitable["services"]["jaeger"] and "healthcheck" not in waitable["services"]["written-out"]
    # A check the candidate defines is its own and stays. So does having none.
    assert waitable["services"]["prometheus"] == overlay_services()["services"]["prometheus"]
    assert waitable["services"]["loki"] == {}


def test_beat_is_checked_by_the_process_the_stack_starts(tmp_path, monkeypatch):
    def no_command(*_args, **_kwargs):
        raise AssertionError("preparation must not run a command")

    monkeypatch.setattr(harness.subprocess, "run", no_command)
    harness.prepare(tmp_path, harness.ROOT, MANIFEST, PROJECT, "podman")
    service = json.loads((tmp_path / "compose.json").read_bytes())["services"]["beat"]
    check = service["healthcheck"]
    # A disabled check is what `up --wait` refuses, so beat has a real one.
    assert refused_by_compose_wait({"services": {"beat": service}}) == []
    assert check["test"][:3] == ["CMD", "pgrep", "-f"] and len(check["test"]) == 4
    # `pgrep -f` reads each process's whole command line, so the pattern has
    # to occur in the command this stack gives beat, and that command has to
    # run the file the stack mounts.
    assert re.search(check["test"][3], " ".join(service["command"]))
    assert service["command"] == ["python", harness.BEAT_ENTRY]
    assert service["volumes"] == [f"./scripts/monitored_signal_beat.py:{harness.BEAT_ENTRY}:ro"]
    # Podman 4's Docker API splits a CMD check's arguments at every space.
    assert not any(re.search(r"\s", argument) for argument in check["test"])


@pytest.mark.parametrize("change", ["external_network", "external_volume", "foreign_bind", "foreign_secret", "floating_image", "privileged", "candidate_mismatch"])
def test_rendered_unsafe_or_unbound_inputs_fail_before_start(tmp_path, change):
    config = rendered(tmp_path)
    if change == "external_network":
        config["networks"]["testlookup_net"]["external"] = True
    elif change == "external_volume":
        config["volumes"]["database"]["external"] = True
    elif change == "foreign_bind":
        config["services"]["loki"]["volumes"][0]["source"] = str(tmp_path.parent / "site-config")
    elif change == "foreign_secret":
        config["secrets"]["metrics"]["file"] = str(tmp_path.parent / "site-token")
    elif change == "floating_image":
        config["services"]["loki"]["image"] = "example.invalid/loki:latest"
    elif change == "privileged":
        config["services"]["backend"]["privileged"] = True
    else:
        config["services"]["backend"]["image"] = MANIFEST["images"]["frontend"]["source_ref"]
    with pytest.raises(harness.HarnessError):
        harness.restrict_rendered(config, tmp_path, MANIFEST, PROJECT)


def test_archive_uses_exact_sha_and_never_a_site_environment_file(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for path in harness.ARCHIVE_PATHS:
            if path == "infra/monitoring":
                continue
            payload = b"candidate-source"
            member = tarfile.TarInfo(path)
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
    calls = []
    monkeypatch.setattr(harness, "command", lambda argv, **kwargs: calls.append(argv) or buffer.getvalue())
    digest = harness.archive_candidate(MANIFEST["source_sha"], tmp_path)
    assert len(digest) == 64
    assert calls[0][:4] == ["git", "archive", "--format=tar", MANIFEST["source_sha"]]
    assert not any(path.endswith(".env") for path in calls[0])
    assert (tmp_path / "scripts/monitoring/release_signal_gate.py").is_file()


def test_gate_container_uses_backend_digest_and_exact_private_query_networks(tmp_path):
    argv = harness.gate_container("podman", PROJECT, MANIFEST["images"]["backend"]["source_ref"], tmp_path / "source", tmp_path / "proof")
    assert {argv[index + 1] for index, value in enumerate(argv) if value == "--network"} == {
        PROJECT + "_testlookup_net", PROJECT + "_telemetry_storage", PROJECT + "_telemetry_metrics",
    }
    assert "--read-only" in argv and "--cap-drop=ALL" in argv
    assert MANIFEST["images"]["backend"]["source_ref"] in argv
    assert not any("TESTLOOKUP_API_KEY=" in value for value in argv)
    assert "--env-file" not in argv
    assert [argv[index + 1] for index, value in enumerate(argv) if value == "--env"] == list(harness.GATE_ENV_KEYS)
    assert all("=" not in argv[index + 1] for index, value in enumerate(argv) if value == "--env")


def test_rootless_podman_keeps_caller_identity_for_private_bind_mounts(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.os, "getuid", lambda: 1234, raising=False)
    monkeypatch.setattr(harness.os, "getgid", lambda: 1234, raising=False)
    args = (PROJECT, MANIFEST["images"]["backend"]["source_ref"], tmp_path / "source", tmp_path / "proof")
    podman = harness.gate_container("podman", *args)
    docker = harness.gate_container("docker", *args)
    assert "--userns=keep-id" in podman
    assert podman[podman.index("--user") + 1] == "1234:1234"
    assert "--userns=keep-id" not in docker


@pytest.mark.parametrize("name", ["../outside", "C:/outside", "C:outside", "..\\outside"])
def test_archive_rejects_parent_and_windows_drive_qualified_members(tmp_path, monkeypatch, name):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        member = tarfile.TarInfo(name)
        member.size = 1
        archive.addfile(member, io.BytesIO(b"x"))
    monkeypatch.setattr(harness, "command", lambda *args, **kwargs: buffer.getvalue())
    with pytest.raises(harness.HarnessError, match="archive_member_invalid"):
        harness.archive_candidate(MANIFEST["source_sha"], tmp_path)


def test_seed_uses_normal_routes_and_a_project_bound_restricted_engineer_key():
    project_id, engineer_id = str(uuid.uuid4()), str(uuid.uuid4())
    requests = []

    def reply(request):
        requests.append(request)
        path = request.url.path
        if path.endswith("/auth/dev-login"):
            body = {"access_token": "synthetic-" + request.url.params["role"]}
        elif path.endswith("/auth/me"):
            body = {"id": engineer_id, "role": "QA_ENGINEER"}
        elif path.endswith("/projects"):
            assert json.loads(request.content)["slug"].startswith("release-signal-")
            body = {"id": project_id}
        elif path.endswith("/members"):
            assert json.loads(request.content) == {"user_id": engineer_id, "role": "QA_ENGINEER"}
            body = {"id": engineer_id}
        else:
            payload = json.loads(request.content)
            assert payload["project_id"] == project_id and payload["target_user_id"] == engineer_id
            assert payload["expires_days"] == 1 and set(payload["scopes"]) == {"project:write", "stream:write", "project:read"}
            body = {"project_id": project_id, "scopes": payload["scopes"], "raw_key": "synthetic-private-key"}
        status = 201 if path.endswith(("/projects", "/members", "/keys")) else 200
        return httpx.Response(status, json=body)

    with httpx.Client(base_url="http://backend/api/v1/", transport=httpx.MockTransport(reply)) as client:
        result = seed.seed(client)
    assert result == {"project_id": project_id, "api_key": "synthetic-private-key"}
    assert len(requests) == 6
    assert all(request.url.host == "backend" for request in requests)


def test_cleanup_is_project_scoped_and_checks_all_resource_types(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(harness.subprocess, "run", lambda argv, **kwargs: calls.append(argv) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(harness, "command", lambda argv, **kwargs: calls.append(argv) or b"")
    harness.cleanup("podman", PROJECT, lambda *args, **kwargs: calls.append(list(args)), cwd=tmp_path, env={})
    assert calls[0] == ["podman", "rm", "--force", PROJECT + "-signal-gate"]
    assert calls[1][:3] == ["down", "--volumes", "--remove-orphans"]
    assert {argv[1] for argv in calls[2:]} == {"container", "volume", "network"}
    assert all("label=com.docker.compose.project=" + PROJECT in argv for argv in calls[2:])


@pytest.mark.skipif(not shutil.which("docker"), reason="Docker Compose CLI not installed")
def test_real_compose_renders_reference_overlays_without_a_running_engine(tmp_path, monkeypatch):
    # No application/provider fixture or OpenSSL container may run during
    # preparation. Only the actual Compose config command below is allowed.
    def unexpected_fixture(*_args, **_kwargs):
        raise AssertionError("monitored preparation must not configure browser/provider fixtures")

    actual_run = harness.subprocess.run
    commands = []

    def only_render(argv, *args, **kwargs):
        assert argv[:2] == ["docker", "compose"] and "config" in argv, "preparation must not invoke a container"
        commands.append(argv)
        return actual_run(argv, *args, **kwargs)

    monkeypatch.setattr(harness.subprocess, "run", only_render)
    monkeypatch.setattr(harness.ephemeral, "configure_fixtures", unexpected_fixture)
    settings, files = harness.prepare(tmp_path, harness.ROOT, MANIFEST, PROJECT, "docker")
    assert settings["AI_OFFLINE_MODE"] == "true"
    assert "release-fixture" not in json.loads((tmp_path / "compose.json").read_bytes())["services"]
    assert not (tmp_path / "release-fixture").exists()
    env = {key: os.environ[key] for key in harness.SAFE_ENGINE_ENV if key in os.environ}
    env.update(settings)
    argv = ["docker", "compose", "--project-name", PROJECT]
    for path in files:
        argv.extend(["-f", path])
    raw = harness.command([*argv, "config", "--format=json"], cwd=tmp_path, env=env)
    config = harness.restrict_rendered(json.loads(raw), tmp_path, MANIFEST, PROJECT)
    assert all("ports" not in service for service in config["services"].values())
    assert set(config["services"]["backend"]["networks"]) == {"testlookup_net", "telemetry_ingress"}
    assert config["services"]["backend"]["environment"]["METRICS_TOKEN_FILE"] == "/run/secrets/testlookup-metrics-token"
    for role in ("backend", "worker", "worker-children"):
        environment = config["services"][role]["environment"]
        assert environment["OBSERVABILITY_INSTALLATION"] == settings["OBSERVABILITY_INSTALLATION"]
        assert environment["OTEL_ENABLED"] == "true"
        assert "BUILD_REVISION" not in environment and "APP_VERSION" not in environment
    assert config["services"]["mcp"]["environment"]["TESTLOOKUP_TELEMETRY_INSTALLATION"] == settings["OBSERVABILITY_INSTALLATION"]
    assert config["services"]["beat"]["command"] == ["python", "/signal-harness/monitored_signal_beat.py"]
    assert config["services"]["beat"]["healthcheck"]["test"] == ["CMD", "pgrep", "-f", "/signal-harness/monitored_signal_beat.py"]
    assert len(commands) == 1
    # The committed telemetry overlay disables Jaeger's check, and no other
    # service's. `up --wait` must be handed no disabled check. If this first
    # line fails because the overlay gave Jaeger a check, the rule it explains
    # (waitable_healthchecks) has lost its only present case.
    assert refused_by_compose_wait(config) == ["jaeger"]
    assert refused_by_compose_wait(harness.waitable_healthchecks(config)) == []
    # Podman must be able to create every service the committed overlays define.
    assert refused_by_podman(harness.engine_log_drivers(config, "podman")) == []


def test_ordinary_release_preparation_preserves_fixture_default(tmp_path, monkeypatch):
    from unittest.mock import Mock

    configure = Mock()
    monkeypatch.setattr(harness.ephemeral, "configure_fixtures", configure)
    harness.ephemeral.prepare(tmp_path, MANIFEST, PROJECT, "docker")
    configure.assert_called_once()
    assert configure.call_args.args[3] == MANIFEST["images"]["backend"]["source_ref"]


def test_the_disposable_stack_starts_the_mcp_server_with_every_toolset(tmp_path, monkeypatch):
    # The MCP server offers only `core` by default. The release-decision specs
    # call `get_release_gate`, which is in `admin`, so the stack must name the
    # sets, once: two entries would leave the choice to the Compose engine.
    monkeypatch.setattr(harness.ephemeral, "configure_fixtures", lambda *args: None)
    harness.ephemeral.prepare(tmp_path, MANIFEST, PROJECT, "podman")
    environment = json.loads((tmp_path / "compose.json").read_text(encoding="utf-8"))["services"]["mcp"]["environment"]
    assert [entry for entry in environment if entry.startswith("TESTLOOKUP_MCP_TOOLSETS=")] == [
        "TESTLOOKUP_MCP_TOOLSETS=all"
    ]
    # The release file itself passes the operator's value through, and empty means the default set.
    release = harness.yaml.safe_load((harness.ROOT / "docker-compose.release.yml").read_text(encoding="utf-8"))
    assert "TESTLOOKUP_MCP_TOOLSETS=${TESTLOOKUP_MCP_TOOLSETS:-}" in release["services"]["mcp"]["environment"]


@pytest.mark.parametrize("engine,expected", [("podman", {"driver": "k8s-file"}), ("docker", None)])
def test_release_stack_keeps_the_scanned_services_lines_in_a_file_on_podman(tmp_path, monkeypatch, engine, expected):
    monkeypatch.setattr(harness.ephemeral, "configure_fixtures", lambda *args: None)
    harness.ephemeral.prepare(tmp_path, MANIFEST, PROJECT, engine)
    services = json.loads((tmp_path / "compose.json").read_text(encoding="utf-8"))["services"]
    # The three services a journey's log scan reads, and no other.
    assert harness.ephemeral.SCANNED_SERVICES == ("backend", "worker", "worker-children")
    for name, service in services.items():
        wanted = expected if name in harness.ephemeral.SCANNED_SERVICES else None
        assert service.get("logging") == wanted, name
    # A driver the hosted runner's Podman accepts.
    assert refused_by_podman({"services": services}) == []


@pytest.mark.parametrize("code,printed,name", [
    (0, "journald\n", "journald"),
    (0, "k8s-file\n", "k8s-file"),
    (125, "journald\n", "unknown"),
    (0, "", "unknown"),
    (0, "Error: no such thing\n", "unknown"),
])
def test_default_log_driver_is_one_plain_word_or_unknown(code, printed, name):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=code, stdout=printed)

    assert harness.ephemeral.default_log_driver("podman", run) == name
    assert calls == [["podman", "info", "--format", "{{.Host.LogDriver}}"]]


def test_default_log_driver_is_not_asked_of_another_engine_and_never_stops_the_run():
    asked = []

    def answered(command, **kwargs):
        asked.append(command)
        return SimpleNamespace(returncode=0, stdout="journald\n")

    def refused(command, **kwargs):
        raise OSError("no engine")

    # The format string is Podman's; another engine is not asked at all.
    assert harness.ephemeral.default_log_driver("docker", answered) == "unknown"
    assert asked == []
    assert harness.ephemeral.default_log_driver("podman", refused) == "unknown"


def test_only_relay_entry_preserves_its_name_interval_and_routing():
    entry = {"task": beat.RELAY_TASK, "schedule": object(), "options": {"queue": "default", "expires": 55}}
    schedule = {"candidate-defined-name": entry, "unrelated-maintenance": {"task": "other.task", "schedule": object()}}
    selected = beat.relay_schedule(schedule)
    assert len(selected) == 1
    assert selected == {"candidate-defined-name": entry}
    assert selected["candidate-defined-name"] is entry
    with pytest.raises(ValueError, match="exactly one"):
        beat.relay_schedule({})


#: Stands in for the candidate's ``app.worker.celery_app``. Its beat records what
#: it was asked to run and returns.
CANDIDATE_CELERY_APP = '''
import json
import os


class Beat:
    def __init__(self, app, options):
        self.app, self.options = app, options

    def run(self):
        ran = {
            "schedule": sorted(self.app.conf.beat_schedule), "scheduler": self.options["scheduler"].__name__,
            "modules_loaded": self.app.loader.loaded, "finalized": self.app.finalized,
        }
        with open(os.environ["BEAT_RAN"], "w", encoding="utf-8") as stream:
            json.dump(ran, stream)


class Loader:
    loaded = False

    def import_default_modules(self):
        self.loaded = True


class Conf:
    beat_schedule = {
        "candidate-defined-name": {"task": "app.worker.tasks.relay_run_downstream_outbox"},
        "unrelated-maintenance": {"task": "app.worker.tasks.other"},
    }


class App:
    conf, loader, finalized = Conf(), Loader(), False

    def finalize(self):
        self.finalized = True

    def Beat(self, **options):
        return Beat(self, options)


celery_app = App()
'''


def test_beat_entry_run_by_its_path_finds_the_application_in_the_working_directory(tmp_path):
    """The stack starts beat as ``python /signal-harness/monitored_signal_beat.py``.

    Python then puts that file's directory on the import path, not the working
    directory, which is where the image keeps ``app``. Hosted run 50579063277
    ended there: "ModuleNotFoundError: No module named 'app'". Beat exited and
    the stack was blocked at ``startup``.
    """
    image, packages, mounted = (tmp_path / name for name in ("image", "site-packages", "signal-harness"))
    for package in (image / "app", image / "app/worker", packages / "celery"):
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
    (image / "app/worker/celery_app.py").write_text(CANDIDATE_CELERY_APP, encoding="utf-8")
    (packages / "celery/beat.py").write_text("class PersistentScheduler:\n    pass\n", encoding="utf-8")
    mounted.mkdir()
    shutil.copyfile(beat.__file__, mounted / "monitored_signal_beat.py")
    ran, multiprocess = tmp_path / "ran.json", tmp_path / "multiprocess"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    environment.update(PYTHONPATH=str(packages), PROMETHEUS_MULTIPROC_DIR=str(multiprocess), BEAT_RAN=str(ran))
    completed = subprocess.run(
        [sys.executable, str(mounted / "monitored_signal_beat.py")], cwd=image, env=environment,
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(ran.read_text(encoding="utf-8")) == {
        "schedule": ["candidate-defined-name"], "scheduler": "RelayOnlyScheduler", "modules_loaded": True, "finalized": True,
    }
    assert multiprocess.is_dir()


def test_preflight_checks_only_fixed_private_read_endpoints():
    paths = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return json.dumps({"data": {"activeTargets": [{"scrapePool": job, "health": "up"} for job in ("testlookup-backend", "testlookup-worker", "testlookup-worker")]}}).encode()

    class Opener:
        def open(self, url, **kwargs):
            paths.append(url)
            return Response()

    assert entry.ready(Opener()) is True
    assert len(paths) == 6
    assert all(path.startswith(("http://backend:", "http://prometheus:", "http://loki:", "http://jaeger:", "http://otel-collector:")) for path in paths)


@pytest.mark.parametrize("fail_stage", [None, "startup", "seed", "runtime_identity", "signal_gate", "cleanup"])
@pytest.mark.parametrize("api_key", [
    pytest.param("synthetic-" + uuid.uuid4().hex, id="plain"),
    pytest.param("synthetic-" + uuid.uuid4().hex + ' with=quoted"\\value', id="whitespace-quotes-backslash"),
])
def test_main_keeps_sanitized_result_and_runs_cleanup_after_every_started_path(tmp_path, monkeypatch, fail_stage, api_key):
    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text(json.dumps(MANIFEST), encoding="utf-8")
    out = tmp_path / "release-results/signal-gate.json"
    calls = []
    private_project = []
    private_files = []
    started = {}
    key_marker = api_key.split(" ", 1)[0]
    actual_private_file = harness.private_file
    monkeypatch.setenv("TESTLOOKUP_API_KEY", "unrelated-caller-key")
    monkeypatch.setenv("UNRELATED_CALLER_ENV", "unrelated-caller-value")

    def private_file(path, value, **kwargs):
        payload = value.encode() if isinstance(value, str) else value
        assert key_marker.encode("utf-8") not in payload, "the gate key must remain in process memory"
        private_files.append(path.name)
        if path.name == "monitored-compose.json":
            started.update(json.loads(payload))
        return actual_private_file(path, value, **kwargs)

    def archive(_sha, target):
        (target / "e2e-runner").mkdir()
        (target / "e2e-runner/bootstrap_admin.py").write_text("bootstrap_fixture", encoding="utf-8")
        return "a" * 64

    def prepare(directory, source, manifest, project, engine):
        private_project.append(project)
        (directory / "compose.json").write_text("{}", encoding="utf-8")
        return {"OBSERVABILITY_INSTALLATION": "synthetic-installation"}, [str(directory / "compose.json")]

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[:2] == ["podman", "rm"]:
            return SimpleNamespace(returncode=0)
        if b"def seed" in kwargs.get("input", b""):
            if fail_stage == "seed":
                raise harness.HarnessError("synthetic_seed_failure")
            return SimpleNamespace(stdout=json.dumps({"project_id": str(uuid.uuid4()), "api_key": api_key}).encode(), returncode=0)
        return SimpleNamespace(stdout=b"", returncode=0)

    def command(argv, **kwargs):
        calls.append(argv)
        project = private_project[0]
        # The project identity is durable before the first startup operation.
        assert json.loads(out.read_text())["compose_project"] == project
        if "config" in argv:
            return json.dumps(rendered(kwargs["cwd"], project)).encode()
        if "up" in argv and fail_stage == "startup":
            raise harness.HarnessError("synthetic_start_failure")
        if "down" in argv and fail_stage == "cleanup":
            raise harness.HarnessError("synthetic_cleanup_failure")
        if any("inspect_compose_candidate.py" in value for value in argv):
            if fail_stage == "runtime_identity":
                raise harness.HarnessError("synthetic_identity_failure")
            target = argv[argv.index("--output") + 1]
            from pathlib import Path
            Path(target).write_text(json.dumps({"schema_version": 1, "synthetic_unit_fixture": True}), encoding="utf-8")
        if "--entrypoint" in argv:
            assert kwargs["env"]["TESTLOOKUP_API_KEY"] == api_key
            assert kwargs["env"]["CELERY_BROKER_URL"] == "redis://synthetic-broker"
            assert kwargs["env"]["CELERY_RESULT_BACKEND"] == "redis://synthetic-results"
            assert "UNRELATED_CALLER_ENV" not in kwargs["env"]
            assert set(harness.GATE_ENV_KEYS) <= kwargs["env"].keys()
            assert "--env-file" not in argv
            if fail_stage == "signal_gate":
                raise harness.HarnessError("synthetic_signal_failure")
            from pathlib import Path
            mount = next(value for value in argv if value.endswith(":/proof"))
            proof = Path(mount.removesuffix(":/proof"))
            signal = {"schema_version": 1, "source_sha": MANIFEST["source_sha"], "profile": "compose", "status": "passed", "synthetic_unit_fixture": True,
                      "manifest_sha256": hashlib.sha256((proof / "release-manifest.json").read_bytes()).hexdigest(),
                      "runtime_proof_sha256": hashlib.sha256((proof / "runtime-proof.json").read_bytes()).hexdigest(), "checked": ["synthetic_unit_fixture"]}
            (proof / "release-signal-proof.json").write_text(json.dumps(signal), encoding="utf-8")
        return b""

    monkeypatch.setattr(harness, "archive_candidate", archive)
    monkeypatch.setattr(harness, "prepare", prepare)
    monkeypatch.setattr(harness.subprocess, "run", run)
    monkeypatch.setattr(harness, "command", command)
    monkeypatch.setattr(harness, "private_file", private_file)
    code = harness.main(["--manifest", str(manifest_file), "--out", str(out), "--engine", "podman"])
    result = json.loads(out.read_text())
    assert code == (0 if fail_stage is None else 1)
    assert result["status"] == ("passed" if fail_stage is None else "failed" if fail_stage == "cleanup" else "blocked")
    assert result["cleanup"] == ("failed" if fail_stage == "cleanup" else "completed")
    assert any("down" in argv for argv in calls)
    # The stack Compose is asked to start holds no log driver Podman refuses.
    assert set(started["services"]) == set(rendered(tmp_path)["services"])
    assert refused_by_podman(rendered(tmp_path)) == ["loki"] and refused_by_podman(started) == []
    # Nor a disabled health check, which Compose's wait refuses.
    assert refused_by_compose_wait(rendered(tmp_path)) == ["jaeger"] and refused_by_compose_wait(started) == []
    assert key_marker not in out.read_text()
    assert not any(key_marker in " ".join(argv) for argv in calls)
    assert "gate.env" not in private_files
    assert os.environ["TESTLOOKUP_API_KEY"] == "unrelated-caller-key"


def test_successful_child_result_must_match_both_proof_files_and_candidate():
    raw, runtime = b"manifest", b"runtime"
    signal = {"schema_version": 1, "status": "passed", "profile": "compose", "source_sha": MANIFEST["source_sha"],
              "manifest_sha256": hashlib.sha256(raw).hexdigest(), "runtime_proof_sha256": hashlib.sha256(runtime).hexdigest(), "checked": ["observed"]}
    harness.validate_signal_result(signal, MANIFEST, raw, runtime)
    for field in ("source_sha", "manifest_sha256", "runtime_proof_sha256", "profile"):
        with pytest.raises(harness.HarnessError, match="binding_failed"):
            harness.validate_signal_result({**signal, field: "different"}, MANIFEST, raw, runtime)
