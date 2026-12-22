"""Fault-focused tests for upgrade gating and evidence provenance."""
import copy
from io import BytesIO
import json
import re
import subprocess
from types import SimpleNamespace
import zipfile

import pytest
import merge_upgrade
import release_manifest
import upgrade
import upgrade_baseline
import upgrade_locks


PRIOR = {"source_sha": "a" * 40}
CANDIDATE = {"source_sha": "b" * 40}


@pytest.mark.parametrize(("private_text", "safe"), [
    ("container tl-upgrade-owned-release-fixture-1 is unhealthy", "release-fixture unhealthy"),
    ("container tl-upgrade-owned-frontend-1 exited (1)", "frontend exited 1"),
    ('service "db-migrate" didn\'t complete successfully', "db-migrate initialization failed"),
    ("httpx.ReadTimeout: private response", "httpx.ReadTimeout"),
    ("httpx.HTTPStatusError: Client error '403 Forbidden' for url 'private'", "HTTP 403"),
    ("urllib.error.HTTPError: HTTP Error 503: Service Unavailable", "HTTP 503"),
    ("unexpected private service and arbitrary response", "process exit 1"),
])
def test_install_diagnostic_does_not_expose_command_or_response(private_text, safe):
    from upgrade_podman import process_diagnostic
    result = SimpleNamespace(returncode=1, stdout="private credential", stderr="\n" + private_text)
    assert process_diagnostic(result, "tl-upgrade-owned") == safe


@pytest.mark.parametrize(("failed", "phase"), [
    ("_run", "fresh service startup"),
    ("wait_ready", "backend readiness"),
    ("exec_python", "admin first sign-in"),
    ("observe", "previous build identity and readiness"),
])
def test_failed_install_reports_its_substep_without_private_output(monkeypatch, capsys, failed, phase):
    from upgrade_podman import PodmanUpgrade, PodmanUpgradeError
    adapter = object.__new__(PodmanUpgrade)
    adapter.prior = PRIOR

    def simulate_failure(*args):
        raise PodmanUpgradeError("private response", diagnostic="process exit 7")

    for operation in ("_run", "wait_ready", "exec_python", "observe"):
        monkeypatch.setattr(adapter, operation, simulate_failure if operation == failed else lambda *args: None)
    with pytest.raises(PodmanUpgradeError):
        adapter.install()
    assert capsys.readouterr().out == f"Previous-build install failed during {phase} (process exit 7).\n"


@pytest.mark.parametrize(("manifest", "failed", "build", "phase", "detail"), [
    (PRIOR, "up", "previous", "compose up --wait", "frontend exited 1"),
    (PRIOR, "wait_ready", "previous", "backend readiness", "backend not ready after 61 attempts (last 503)"),
    (CANDIDATE, "observe", "candidate", "identity and readiness", "backend unready"),
])
def test_failed_activation_reports_container_states_without_private_output(
        monkeypatch, capsys, manifest, failed, build, phase, detail):
    from upgrade_podman import PodmanUpgrade, PodmanUpgradeError
    adapter = object.__new__(PodmanUpgrade)
    adapter.prior, adapter._failed_migration = PRIOR, False
    adapter.config = {"services": {name: {} for name in PodmanUpgrade.APP_SERVICES}}
    images = {name: {"source_ref": "ghcr.io/x/" + name + "@sha256:" + "d" * 64}
              for name in ("backend", "frontend", "mcp")}
    manifest = {**manifest, "images": images}
    if manifest["source_sha"] == PRIOR["source_sha"]:
        adapter.prior = manifest
    monkeypatch.setattr(adapter, "_save_config", lambda: None)
    rows = [
        {"Service": "backend", "State": "running", "Health": "healthy", "ExitCode": 0, "ID": "a" * 64},
        {"Service": "frontend", "State": "exited", "Health": "", "ExitCode": 1, "ID": "b" * 64},
        {"Service": "mcp", "State": "running", "Health": "unhealthy SECRET=hunter2", "ExitCode": 0,
         "ID": "c" * 64},
        {"Service": "private-sidecar", "State": "running", "Health": "healthy", "ExitCode": 0},
    ]

    calls = []

    def run(arguments, **kwargs):
        if arguments[0] == "up":
            calls.append("up")
            if failed == "up":
                raise PodmanUpgradeError("private compose output", diagnostic=detail)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if arguments[0] == "ps":
            return SimpleNamespace(returncode=0, stdout="\n".join(json.dumps(r) for r in rows), stderr="")
        assert arguments[:2] == ["container", "inspect"]
        probes = "1 1 private-output 1 " if arguments[-1] == "c" * 64 else ""
        return SimpleNamespace(returncode=0, stdout=probes, stderr="")

    def step(name):
        def call(*_args):
            calls.append(name)
            if failed == name:
                raise PodmanUpgradeError("private response", diagnostic=detail)
        return call

    monkeypatch.setattr(adapter, "_run", run)
    monkeypatch.setattr(adapter, "wait_ready", step("wait_ready"))
    monkeypatch.setattr(adapter, "observe", step("observe"))
    with pytest.raises(PodmanUpgradeError):
        adapter.activate(manifest)
    # Readiness is awaited after the containers start and before the strict observation.
    assert calls == ["up", "wait_ready", "observe"][:["up", "wait_ready", "observe"].index(failed) + 1]
    assert capsys.readouterr().out == (
        f"Activation of the {build} build failed during {phase} ({detail}). Containers: "
        "backend running/healthy exit 0; frontend exited/- exit 1; "
        "mcp running/- exit 0 probes 1,1,1.\n")


def _readiness_server(statuses):
    """A local stand-in for /health/ready answering the given statuses, then the last one."""
    import http.server
    import threading

    answers = list(statuses)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status = answers.pop(0) if len(answers) > 1 else answers[0]
            body = json.dumps({"status": "ready" if status == 200 else "not_ready",
                               "detail": "private dependency detail"}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize(("statuses", "seconds", "ready", "attempts", "last"), [
    ([503, 503, 200], 30, True, 3, "200"),
    ([503], 0.3, False, None, "503"),
])
def test_readiness_wait_retries_a_starting_backend_and_stays_bounded(statuses, seconds, ready, attempts, last):
    import subprocess
    import sys

    from upgrade_podman import ready_wait_script

    server = _readiness_server(statuses)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/health/ready"
        result = subprocess.run([sys.executable, "-I", "-c", ready_wait_script(url, seconds, interval=0.05)],
                                check=False, capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("READY_WAIT=")]
    record = json.loads(lines[-1].split("=", 1)[1])
    assert record["ready"] is ready and record["last"] == last
    assert record["attempts"] == attempts if attempts else record["attempts"] >= 2
    assert "private" not in result.stdout


@pytest.mark.parametrize(("stdout", "outcome"), [
    ('noise\nREADY_WAIT={"ready": true, "attempts": 4, "last": "200"}\n', 4),
    ('READY_WAIT={"ready": false, "attempts": 61, "last": "503"}\n',
     "backend not ready after 61 attempts (last 503)"),
    ('READY_WAIT={"ready": false, "attempts": 9, "last": "SECRET=hunter2"}\n',
     "backend not ready after 9 attempts (last unknown)"),
    ("private traceback\n", "readiness wait unavailable"),
])
def test_wait_ready_turns_the_record_into_a_fixed_category(monkeypatch, tmp_path, stdout, outcome):
    from upgrade_podman import PodmanUpgrade, PodmanUpgradeError
    adapter = object.__new__(PodmanUpgrade)
    adapter.out = tmp_path
    monkeypatch.setattr(adapter, "exec_python", lambda _source: stdout)
    if isinstance(outcome, int):
        assert adapter.wait_ready() == outcome
        return
    with pytest.raises(PodmanUpgradeError) as raised:
        adapter.wait_ready()
    assert raised.value.diagnostic == outcome
    assert "hunter2" not in "".join(path.read_text() for path in tmp_path.iterdir())


class Environment:
    def __init__(self, negative_success=False, positive_success=True, broken_restore=False):
        self.current = PRIOR["source_sha"]
        self.data = {"preserved_id": "fixture-id", "count": 4}
        self.saved = None
        self.calls = []
        self.negative_success = negative_success
        self.positive_success = positive_success
        self.broken_restore = broken_restore

    def install(self):
        self.calls.append("install")

    def observe(self, manifest):
        self.calls.append("observe:" + manifest["source_sha"])
        return {"matched": self.current == manifest["source_sha"]}

    def migrate(self, manifest, negative=False):
        self.calls.append("negative" if negative else "positive")
        return self.negative_success if negative else self.positive_success

    def quiesce(self):
        self.calls.append("quiesce")

    def snapshot(self):
        self.saved = copy.deepcopy(self.data)
        return {key: {"sha256": "c" * 64, "size": 10, "path": "/tmp/owned-snapshot"}
                for key in ("postgres", "mongo", "minio")}

    def activate(self, manifest):
        self.calls.append("activate:" + manifest["source_sha"])
        self.current = manifest["source_sha"]

    def restore(self):
        if not self.broken_restore:
            self.data = copy.deepcopy(self.saved)


def fake_fixture(environment, action, state=None, revision=None):
    if environment.current != revision:
        raise upgrade.ProofFailure("wrong observed revision")
    if action == "seed":
        return {"ok": True, "state": copy.deepcopy(environment.data)}
    if action == "candidate_mark":
        environment.data["candidate_only"] = True
        return {"ok": True, "state": state}
    if environment.data != state:
        raise upgrade.ProofFailure("snapshot did not restore exact data")
    return {"ok": True, "state": state}


def test_failed_negative_control_cannot_reach_candidate_activation(monkeypatch):
    monkeypatch.setattr(upgrade, "fixture", fake_fixture)
    environment = Environment(negative_success=True)
    with pytest.raises(upgrade.ProofFailure, match="fail closed"):
        upgrade.exercise(environment, PRIOR, CANDIDATE, {"steps": []})
    assert "positive" not in environment.calls
    assert not any(call.startswith("activate:") for call in environment.calls)


def test_failed_candidate_migration_cannot_replace_previous_build(monkeypatch):
    monkeypatch.setattr(upgrade, "fixture", fake_fixture)
    environment = Environment(positive_success=False)
    with pytest.raises(upgrade.ProofFailure, match="replacement withheld"):
        upgrade.exercise(environment, PRIOR, CANDIDATE, {"steps": []})
    assert environment.current == PRIOR["source_sha"]
    assert not any(call.startswith("activate:") for call in environment.calls)


def test_merge_restore_cannot_pass_exact_snapshot_oracle(monkeypatch):
    monkeypatch.setattr(upgrade, "fixture", fake_fixture)
    environment = Environment(broken_restore=True)
    with pytest.raises(upgrade.ProofFailure, match="exact data"):
        upgrade.exercise(environment, PRIOR, CANDIDATE, {"steps": []})


def test_true_transition_observes_each_build_and_restores_data(monkeypatch):
    monkeypatch.setattr(upgrade, "fixture", fake_fixture)
    environment = Environment()
    report = {"steps": []}
    upgrade.exercise(environment, PRIOR, CANDIDATE, report)
    assert environment.data == {"preserved_id": "fixture-id", "count": 4}
    assert [x for x in environment.calls if x.startswith("observe:")] == [
        "observe:" + PRIOR["source_sha"], "observe:" + PRIOR["source_sha"],
        "observe:" + CANDIDATE["source_sha"], "observe:" + PRIOR["source_sha"]]
    assert all(step["status"] == "PASSED" for step in report["steps"])


def baseline_files(tmp_path, previous=None, following=None):
    """The files of a verified earlier build and its candidate, with GitHub's answers about them.

    Two application-only builds unless ``previous`` and ``following`` are given.
    """
    def manifest(sha, digit):
        return {"schema_version": 1, "source_sha": sha, "version": "v0.1.0",
                "images": {name: {"source_ref": f"ghcr.io/example/{name}@sha256:" + upgrade.sha256((name + digit).encode())}
                           for name in ("backend", "frontend", "mcp")}}
    previous = previous or manifest("a" * 40, "1")
    built_at = previous["source_sha"]
    prior = tmp_path / "prior.json"
    prior.write_text(json.dumps(previous), encoding="utf-8")
    candidate = tmp_path / "candidate.json"
    candidate.write_text(json.dumps(following or manifest("b" * 40, "2")), encoding="utf-8")
    archive = tmp_path / "images.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("release-manifest.json", prior.read_bytes())
    provenance = tmp_path / "provenance.json"
    provenance.write_text(json.dumps({"repository": "example/project", "artifact": {"id": 7}}))
    artifact = {"id": 7, "name": "verified-images-" + built_at, "expired": False,
                "expires_at": "2099-01-01T00:00:00Z", "digest": "sha256:" + upgrade.sha256(archive.read_bytes()),
                "workflow_run": {"id": 8, "head_sha": built_at}}
    run = {"id": 8, "head_sha": built_at, "head_branch": "main", "event": "push",
           "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "success", "html_url": "https://example.invalid/run"}
    def query(endpoint):
        if "?name=" in endpoint:
            return {"artifacts": [artifact]}
        return artifact if "/artifacts/" in endpoint else run
    return (prior, candidate, provenance, archive), artifact, run, query


def test_successful_pull_request_ci_is_not_previous_release_provenance(tmp_path, monkeypatch):
    files, artifact, run, query = baseline_files(tmp_path)
    run["event"] = "pull_request"
    monkeypatch.setattr(upgrade.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    with pytest.raises(upgrade.PreconditionError, match="main-push CI"):
        upgrade.verify_baseline(*files, repository="example/project", query=query)


def test_tampered_artifact_archive_is_rejected(tmp_path, monkeypatch):
    files, artifact, run, query = baseline_files(tmp_path)
    files[3].write_bytes(files[3].read_bytes() + b"changed")
    monkeypatch.setattr(upgrade.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    with pytest.raises(upgrade.PreconditionError, match="artifact digest"):
        upgrade.verify_baseline(*files, repository="example/project", query=query)


def test_same_binary_mirrored_to_another_repository_is_not_a_prior_build(tmp_path):
    files, artifact, run, query = baseline_files(tmp_path)
    candidate = json.loads(files[1].read_bytes())
    previous = json.loads(files[0].read_bytes())
    candidate["images"]["backend"]["source_ref"] = previous["images"]["backend"]["source_ref"].replace("example/", "another/")
    files[1].write_text(json.dumps(candidate), encoding="utf-8")
    with pytest.raises(upgrade.PreconditionError, match="distinct prior image"):
        upgrade.verify_baseline(*files, repository="example/project", query=query)


def test_truncated_artifact_listing_cannot_establish_unique_verified_run(tmp_path, monkeypatch):
    files, artifact, run, query = baseline_files(tmp_path)
    monkeypatch.setattr(upgrade.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    def truncated(endpoint):
        return {"total_count": 101, "artifacts": [artifact]} if "?name=" in endpoint else query(endpoint)
    with pytest.raises(upgrade.PreconditionError, match="enumeration is incomplete"):
        upgrade.verify_baseline(*files, repository="example/project", query=truncated)


def test_public_proof_excludes_raw_namespace_fixture_and_host_details():
    report = {"id": "TL-DEPLOY-001", "target": "kubernetes", "status": "PASSED", "started": "now",
        "owned_environment": {"namespace": "private-namespace", "namespace_uid": "private-uid"},
        "cleanup": {"clean": True, "project": "private-project"},
        "steps": [{"name": "observe candidate", "status": "PASSED", "duration_seconds": 1,
            "evidence": {"source_sha": "b" * 40, "build": {"build": {"revision": "b" * 40}},
                "namespace": "private-namespace", "fixture_id": "private-fixture", "host_path": "private-path",
                "matched": True, "images": [{"service": "backend", "pod": "private-pod", "component": "backend",
                    "candidate": "registry/backend@sha256:digest", "running": "sha256:digest", "matched": True}]}}]}
    proof = upgrade.public_proof(report)
    text = json.dumps(proof)
    assert "private-" not in text
    assert proof["cleanup_verified"] is True
    assert proof["observations"][0]["observed_revision"] == "b" * 40
    assert proof["manifest_hash"] is None  # An omitted manifest can never acquire invented provenance.


def test_baseline_resolver_rejects_archive_path_traversal():
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("../release-manifest.json", "{}")
    with pytest.raises(upgrade_baseline.BaselineBlocked, match="exactly one valid"):
        upgrade_baseline._archive_manifest(stream.getvalue(), "a" * 40)


def test_baseline_resolver_rejects_incomplete_paginated_metadata(monkeypatch):
    api = upgrade_baseline.GitHubAPI()
    name = "verified-images-" + "a" * 40
    monkeypatch.setattr(api, "json", lambda *args, **kwargs: [{"total_count": 2, "artifacts": [{"id": 1, "name": name}]}])
    with pytest.raises(upgrade_baseline.BaselineBlocked, match="pagination was incomplete"):
        api.artifacts("example/project", name=name)


@pytest.mark.parametrize("target", ["podman", "kubernetes"])
def test_changed_snapshot_aborts_before_any_destructive_store_command(target, monkeypatch):
    if target == "podman":
        from upgrade_podman import PodmanUpgrade as Adapter
        guard = "_require_quiesced"
    else:
        from upgrade_kubernetes import KubernetesUpgrade as Adapter
        guard = "_guard_stores"
    adapter = object.__new__(Adapter)
    adapter._snapshot = {name: {"path": path, "size": 10, "sha256": "a" * 64}
                         for name, path in Adapter.STORES.items()}
    mutations = []
    monkeypatch.setattr(adapter, guard, lambda: None)
    monkeypatch.setattr(adapter, "_archive_metadata", lambda name, path: {"path": path, "size": 10, "sha256": "b" * 64})
    monkeypatch.setattr(adapter, "_store_exec", lambda *args: mutations.append(args))
    with pytest.raises(RuntimeError, match="checksum"):
        adapter.restore()
    assert mutations == []


def test_uncertain_namespace_creation_cannot_delete_an_unowned_namespace(monkeypatch):
    from upgrade_kubernetes import KubernetesUpgrade
    adapter = object.__new__(KubernetesUpgrade)
    adapter._cleaned = False
    adapter.uid = None
    adapter.namespace = "testlookup-e2e-upgrade-" + "a" * 12
    adapter._namespace_create_attempted = False
    calls = []
    def observed(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=json.dumps({"metadata": {
            "uid": "someone-else", "labels": {"testlookup.io/e2e-run": "someone-else"}}}))
    monkeypatch.setattr(adapter, "_k", observed)
    with pytest.raises(RuntimeError, match="ownership"):
        adapter.cleanup()
    assert not any("delete" in args for args in calls)


def test_baseline_graph_distance_matches_git_for_merge_side_ancestors(tmp_path):
    import subprocess

    repository = tmp_path / "graph"
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True, capture_output=True)
    def git(*args, stdin=None):
        return subprocess.run(["git", "-C", str(repository), "-c", "user.name=Fixture",
            "-c", "user.email=fixture@example.test", *args], input=stdin, text=True,
            capture_output=True, check=True).stdout.strip()
    tree = git("mktree", stdin="")
    def commit(label, *parents):
        return git("commit-tree", tree, *[part for parent in parents for part in ("-p", parent)], "-m", label)
    root = commit("root")
    main = commit("main", root)
    side = commit("side", root)
    candidate = commit("merge", main, side)
    ranks, mainline = upgrade_baseline._rank_ancestor_graph(
        git("rev-list", "--parents", "--topo-order", candidate), candidate)
    assert {source for _, _, source in ranks} == {root, main, side}
    assert ranks[0][2] == main  # Equal graph distance uses first-parent order.
    assert side not in mainline
    for distance, _, source in ranks:
        assert distance == int(git("rev-list", "--count", source + ".." + candidate))


def test_baseline_discovery_ignores_unrelated_ci_artifact_churn(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    files, artifact, run, _ = baseline_files(tmp_path)
    previous, candidate = "a" * 40, "b" * 40
    nearer_side = "c" * 40
    graph = f"{candidate} {nearer_side}\n{nearer_side} {previous}\n{previous}"
    artifact["workflow_run"]["head_branch"] = "main"
    artifact["size_in_bytes"] = len(files[3].read_bytes())
    archive_raw = files[3].read_bytes()
    queries = []
    def local_git(*args):
        if args == ("rev-parse", "--is-shallow-repository"):
            return "false"
        assert args == ("rev-list", "--parents", "--topo-order", candidate)
        return graph
    monkeypatch.setattr(upgrade_baseline, "_git", local_git)
    monkeypatch.setattr(upgrade.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    class ExactAPI(upgrade_baseline.GitHubAPI):
        def _request(self, endpoint, *, paginate=False):
            parsed = urlsplit(endpoint)
            if parsed.path == "repos/example/project/actions/artifacts":
                name = parse_qs(parsed.query).get("name", [])
                assert len(name) == 1  # No repository-wide population exists in this simulation.
                queries.append(name[0])
                assert name[0] in {"verified-images-" + previous, "verified-images-" + nearer_side}
                # Unrelated uploads may change on every request; only the
                # exact-name total and population determine completeness.
                items = [artifact] if name[0].endswith(previous) else []
                return json.dumps([{"total_count": len(items), "artifacts": items}]).encode()
            if parsed.path.endswith("/artifacts/7/zip"):
                return archive_raw
            if parsed.path.endswith("/artifacts/7"):
                return json.dumps(artifact).encode()
            assert parsed.path.endswith("/runs/8")
            return json.dumps(run).encode()
    output = tmp_path / "resolved"
    result = upgrade_baseline.resolve(files[1], "example/project", output, api=ExactAPI())
    assert result["status"] == "RESOLVED" and result["previous_source_sha"] == previous
    assert result["selection"]["queried_ancestor_sources"] == 2
    assert queries == ["verified-images-" + nearer_side, "verified-images-" + previous, "verified-images-" + previous]
    assert (output / "release-manifest.json").read_bytes() == files[0].read_bytes()
    assert (output / "verified-images.zip").read_bytes() == archive_raw


def test_exact_name_artifact_upload_race_retries_complete_population(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    api = upgrade_baseline.GitHubAPI()
    name = "verified-images-" + "a" * 40
    calls = []
    def metadata(endpoint, **kwargs):
        assert parse_qs(urlsplit(endpoint).query)["name"] == [name]
        calls.append(endpoint)
        if len(calls) == 1:
            return [{"total_count": 2, "artifacts": [{"id": 1, "name": name}]}]
        return [{"total_count": 2, "artifacts": [{"id": 1, "name": name}, {"id": 2, "name": name}]}]
    monkeypatch.setattr(api, "json", metadata)
    assert [item["id"] for item in api.artifacts("example/project", name=name)] == [1, 2]
    assert len(calls) == 2


def test_malformed_exact_name_artifact_pagination_remains_blocked(monkeypatch):
    api = upgrade_baseline.GitHubAPI()
    name = "verified-images-" + "a" * 40
    calls = []
    def duplicated(endpoint, **kwargs):
        calls.append(endpoint)
        return [{"total_count": 2, "artifacts": [{"id": 1, "name": name}, {"id": 1, "name": name}]}]
    monkeypatch.setattr(api, "json", duplicated)
    with pytest.raises(upgrade_baseline.BaselineBlocked, match="bounded retries"):
        api.artifacts("example/project", name=name)
    assert len(calls) == 3


def test_the_seed_build_label_is_one_no_earlier_build_rewrites():
    """The seed runs on the earlier build, which a fix in the candidate cannot reach.

    An earlier build stored a build label of 40 or more letters, digits, "-" or "_" as
    "[REDACTED]". The seed then read its own run back under another label and the drill
    stopped at "seed prior data" for every candidate, whatever the candidate had fixed.
    """
    import re

    from upgrade_fixture import render

    program = render("seed")
    label = re.search(r'^\s+build = "([a-z-]+)" \+ fixture_id\[:(\d+)\]$', program, re.M)
    assert label, "the seed no longer builds its label from a prefix and a slice of the fixture id"
    assert len(label.group(1)) + int(label.group(2)) < 40
    assert int(label.group(2)) >= 16, "the label must stay unique per drill"
    assert '"build_number": build,' in program
    assert 'run["build_number"] == build' in program
    assert '"build_number": name' not in program


# --- An earlier build is held to the image names its own revision locked -----
#
# A bundled service image is bumped by changing its name in
# scripts/release/release_manifest.py. The first candidate after a bump has an
# earlier build whose manifest still carries the old name. Held to today's
# names that build was refused, and TL-DEPLOY-001 ended BLOCKED.

BUMPED = "versitygw"
TODAY = dict(release_manifest.EXPECTED_SOURCE_NAMES)
BEFORE = {**TODAY, BUMPED: TODAY[BUMPED].rsplit(":", 1)[0] + ":0.0.1-before-the-bump"}
GIT_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def lock_file(names):
    return "EXPECTED_SOURCE_NAMES = " + json.dumps(names, indent=4) + "\n"


def build(sha, names, digit):
    """The complete manifest of a build of ``sha`` that carries the service images ``names``."""
    return {"schema_version": 2, "source_sha": sha, "version": "v0.1.0",
            "images": {name: {"source_ref": f"{names[name]}@sha256:" + upgrade.sha256((name + digit).encode())}
                       for name in release_manifest.COMPONENTS}}


def refuses(names):
    """The refusal of a manifest that does not carry ``names`` for the bumped image."""
    return pytest.raises(release_manifest.ManifestError, match="must lock " + re.escape(names[BUMPED]) + "$")


@pytest.fixture
def history(tmp_path, monkeypatch):
    """A real repository: main before a bundled image is bumped, the bump, and a later revision."""
    for name in GIT_VARIABLES:  # A Git hook exports these; they would point every command at its own repository.
        monkeypatch.delenv(name, raising=False)
    repository = tmp_path / "history"
    lock = repository / upgrade_locks.LOCK_FILE
    lock.parent.mkdir(parents=True)

    def git(*arguments):
        return subprocess.run(
            ["git", "-c", "user.name=release-test", "-c", "user.email=release-test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *arguments],
            cwd=repository, capture_output=True, text=True, check=True).stdout.strip()

    def revision(text):
        lock.write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A")
        git("commit", "-q", "-m", "revision")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    revisions = SimpleNamespace(
        unstated=revision("# This revision states no image names.\n"),
        partial=revision(lock_file({name: value for name, value in BEFORE.items() if name != "chroma"})),
        before=revision(lock_file(BEFORE)),
        bump=revision(lock_file(TODAY)),
        later=revision(lock_file(TODAY) + "# A later revision.\n"))
    for module in (upgrade, upgrade_baseline, upgrade_locks):
        monkeypatch.setattr(module, "ROOT", repository)
    return revisions


def test_a_build_from_before_an_image_bump_is_a_usable_earlier_build(history):
    earlier = build(history.before, BEFORE, "1")
    with refuses(TODAY):  # Today's names refuse it: this was the defect.
        release_manifest.validate_manifest(earlier)
    assert upgrade_locks.names_locked_at(history.before, history.bump) == BEFORE
    assert upgrade_locks.validate_previous(earlier, history.bump) == earlier
    assert upgrade_locks.validate_previous(earlier, history.later) == earlier
    assert upgrade_locks.validate_previous(earlier, history.bump, expected_source_sha=history.before) == earlier
    with pytest.raises(release_manifest.ManifestError, match="verified source SHA"):
        upgrade_locks.validate_previous(earlier, history.bump, expected_source_sha=history.partial)


@pytest.mark.parametrize(("built_at", "carries", "candidate", "locked"), [
    ("before", TODAY, "bump", BEFORE),  # An image its revision had not adopted yet.
    ("bump", BEFORE, "later", TODAY),  # An image its revision had already replaced.
    ("before", {**BEFORE, BUMPED: "registry.example.invalid/other:1"}, "bump", BEFORE),  # Neither.
])
def test_an_earlier_build_must_carry_what_its_own_revision_locked(history, built_at, carries, candidate, locked):
    with refuses(locked):
        upgrade_locks.validate_previous(build(getattr(history, built_at), carries, "1"), getattr(history, candidate))


@pytest.mark.parametrize(("previous", "candidate"), [
    ("later", "before"),  # Not an ancestor of the candidate.
    ("before", "before"),  # The candidate itself.
    ("unstated", "later"),  # Its revision states no image names.
    ("partial", "later"),  # Its revision locks another set of components.
])
def test_names_that_cannot_be_established_leave_todays_names_in_force(history, previous, candidate):
    previous, candidate = getattr(history, previous), getattr(history, candidate)
    assert upgrade_locks.names_locked_at(previous, candidate) is None
    with refuses(TODAY):
        upgrade_locks.validate_previous(build(previous, BEFORE, "1"), candidate)
    assert upgrade_locks.validate_previous(build(previous, TODAY, "1"), candidate)["source_sha"] == previous


@pytest.mark.parametrize("revision", ["HEAD", "HEAD~1", "main", "--all", "A" * 40, "a" * 39, "f" * 40, "", None, 7])
def test_only_a_full_commit_id_this_checkout_holds_is_asked_for_its_names(history, revision):
    assert upgrade_locks.names_locked_at(revision, history.later) is None
    assert upgrade_locks.names_locked_at(history.before, revision) is None


def test_a_checkout_without_git_leaves_todays_names_in_force(history, monkeypatch):
    def unavailable(*arguments, **options):
        raise OSError("git is not installed")
    monkeypatch.setattr(upgrade_locks.subprocess, "run", unavailable)
    assert upgrade_locks.names_locked_at(history.before, history.bump) is None
    with refuses(TODAY):
        upgrade_locks.validate_previous(build(history.before, BEFORE, "1"), history.bump)


def test_an_application_only_manifest_is_validated_without_asking_git(monkeypatch):
    def unexpected(*arguments, **options):
        raise AssertionError("an application-only manifest names no service image to look up")
    monkeypatch.setattr(upgrade_locks.subprocess, "run", unexpected)
    legacy = {"schema_version": 1, "source_sha": "a" * 40, "version": "v0.1.0",
              "images": {name: {"source_ref": f"ghcr.io/example/{name}@sha256:" + upgrade.sha256(name.encode())}
                         for name in release_manifest.APPLICATION_COMPONENTS}}
    assert upgrade_locks.validate_previous(legacy, "b" * 40) == legacy


def test_the_upgrade_proof_accepts_a_verified_build_from_before_the_bump(tmp_path, history):
    files, artifact, run, query = baseline_files(
        tmp_path, build(history.before, BEFORE, "1"), build(history.bump, TODAY, "2"))
    prior, candidate, evidence = upgrade.verify_baseline(*files, repository="example/project", query=query)
    assert prior["images"][BUMPED]["source_ref"].startswith(BEFORE[BUMPED] + "@")
    assert candidate["images"][BUMPED]["source_ref"].startswith(TODAY[BUMPED] + "@")
    assert evidence["previous_source_sha"] == history.before
    assert evidence["candidate_source_sha"] == history.bump


def test_the_upgrade_proof_holds_the_candidate_to_todays_names(tmp_path, history):
    files, artifact, run, query = baseline_files(
        tmp_path, build(history.before, BEFORE, "1"), build(history.bump, BEFORE, "2"))
    with refuses(TODAY):
        upgrade.verify_baseline(*files, repository="example/project", query=query)


def test_the_baseline_resolver_selects_a_build_from_before_the_bump(tmp_path, history):
    candidate_file = tmp_path / "candidate.json"
    candidate_file.write_text(json.dumps(build(history.bump, TODAY, "2")), encoding="utf-8")
    earlier = json.dumps(build(history.before, BEFORE, "1")).encode()
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("release-manifest.json", earlier)
    raw = stream.getvalue()
    artifact = {"id": 7, "name": "verified-images-" + history.before, "expired": False,
                "expires_at": "2099-01-01T00:00:00Z", "size_in_bytes": len(raw),
                "digest": "sha256:" + upgrade.sha256(raw),
                "workflow_run": {"id": 8, "head_sha": history.before, "head_branch": "main"}}
    run = {"id": 8, "head_sha": history.before, "head_branch": "main", "event": "push",
           "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "success",
           "html_url": "https://example.invalid/run"}

    class GitHub:
        def artifacts(self, repository, name=None):
            return [artifact] if name == artifact["name"] else []

        def json(self, endpoint):
            return artifact if "/artifacts/" in endpoint else run

        def download(self, repository, selected):
            return raw

        def verifier_query(self, repository, endpoint):
            return {"total_count": 1, "artifacts": [artifact]} if "?name=" in endpoint else self.json(endpoint)

    result = upgrade_baseline.resolve(candidate_file, "example/project", tmp_path / "prior", api=GitHub())
    assert (result["status"], result["previous_source_sha"]) == ("RESOLVED", history.before)
    assert (tmp_path / "prior/release-manifest.json").read_bytes() == earlier
    # Without the candidate it descends from, the same archive is still held to today's names.
    with pytest.raises(upgrade_baseline.BaselineBlocked, match="exactly one valid"):
        upgrade_baseline._archive_manifest(raw, history.before)


def test_the_final_report_binds_a_baseline_from_before_the_bump(tmp_path, history):
    files, artifact, run, query = baseline_files(
        tmp_path, build(history.before, BEFORE, "1"), build(history.bump, TODAY, "2"))
    previous, candidate, evidence = upgrade.verify_baseline(*files, repository="example/project", query=query)
    folder = tmp_path / "verified-previous"
    folder.mkdir()
    files[0].rename(folder / "release-manifest.json")
    files[3].rename(folder / "verified-images.zip")
    (folder / "provenance.json").write_text(json.dumps({
        "repository": "example/project", "validated": True, "ancestor_check_passed": True,
        "exactly_one_qualifying_run": True, "prior_source_sha": history.before,
        "candidate_source_sha": history.bump, "archive_sha256": evidence["archive_sha256"],
        "candidate_manifest_sha256": evidence["candidate_manifest_hash"],
        "prior_manifest_sha256": evidence["previous_manifest_hash"], "artifact": artifact, "ci_run": run}),
        encoding="utf-8")
    bound = merge_upgrade.bind_baseline(folder, candidate, evidence["candidate_manifest_hash"], {"provenance": evidence})
    assert bound == previous
    assert bound["images"][BUMPED]["source_ref"].startswith(BEFORE[BUMPED] + "@")


def test_the_kubernetes_proof_keeps_each_build_to_its_own_names(tmp_path, history):
    from upgrade_kubernetes import KubernetesUpgrade, KubernetesUpgradeError
    earlier, candidate = build(history.before, BEFORE, "1"), build(history.bump, TODAY, "2")
    proof = KubernetesUpgrade(earlier, candidate, tmp_path / "proof", context="disposable")
    assert (proof.prior, proof.candidate) == (earlier, candidate)
    # Each stage validates its build again. With no owned namespace yet, a build
    # that passes is stopped by the stage's own guard, not by the manifest check.
    for stage in (proof.observe, proof.migrate, proof.activate):
        with pytest.raises(KubernetesUpgradeError):
            stage(earlier)
        with pytest.raises(KubernetesUpgradeError):
            stage(candidate)
        with refuses(TODAY):
            stage(build(history.bump, BEFORE, "2"))  # The candidate never gets the earlier names.
        with refuses(BEFORE):
            stage(build(history.before, TODAY, "1"))  # Nor the earlier build today's.
    with refuses(TODAY):
        KubernetesUpgrade(earlier, build(history.bump, BEFORE, "2"), tmp_path / "refused", context="disposable")
