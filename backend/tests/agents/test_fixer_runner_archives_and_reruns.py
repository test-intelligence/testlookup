"""The fixer's archive download, extraction refusals and docker reruns.

``tests/regression/test_fixer_repository_acquisition.py`` holds the path-traversal, link-escape, hard-link,
duplicate-path, embedded ``.git`` and PAT-forwarding cases; these are the other refusals. No test needs to create a
symlink or a POSIX mode, neither of which works for an ordinary user on Windows.
"""
from __future__ import annotations

import io
import os
import tarfile

import httpx
import pytest

from app.agents.fixer import runners
from app.agents.fixer.state import TestIdentity, ValidationSpec

URL = "https://ghe.example/api/v3/repos/acme/app/tarball"


def entry(name, content=b"x", *, kind=None, target=""):
    member = tarfile.TarInfo(name)
    if kind:
        member.type, member.linkname, content = kind, target, b""
    member.size = len(content)
    return member, content


def tarball(*entries) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for member, content in entries:
            archive.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


@pytest.fixture
def extract(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def run(*entries):
        path = tmp_path / "source.tar"
        path.write_bytes(tarball(*entries))
        runners._extract_repository_archive(str(path), str(workspace))

    run.workspace = workspace
    return run


# ── Extraction ───────────────────────────────────────────────────────────────


def test_the_outer_directory_is_stripped(extract):
    extract(entry("repo-1", kind=tarfile.DIRTYPE), entry("repo-1/a.txt", b"a"), entry("repo-1/tests/t.py", b"t"))
    assert (extract.workspace / "a.txt").read_bytes() == b"a"
    assert (extract.workspace / "tests" / "t.py").read_bytes() == b"t"


@pytest.mark.parametrize("entries, reason", [
    ([entry("/etc/passwd")], "ambiguous path"),
    ([entry("repo/./a")], "ambiguous path"),
    ([entry("repo/a\\..\\..\\b")], "invalid path"),
    ([entry("one/a"), entry("two/b")], "one repository root"),
    ([entry("repo")], "root was not a directory"),
    ([entry("repo/a"), entry("repo/a/b")], "path collision"),
    ([entry("repo/a/b"), entry("repo/a")], "path collision"),
    ([entry("repo/a/b"), entry("repo/a", kind=tarfile.SYMTYPE, target="c")], "path collision"),
    ([entry("repo/a", kind=tarfile.SYMTYPE, target="/etc/passwd")], "unsafe link"),
    ([entry("repo/a", kind=tarfile.SYMTYPE, target="b\\c")], "unsafe link"),
    ([entry("repo/a", kind=tarfile.SYMTYPE, target=".git/config")], "Git metadata"),
    ([entry("repo/a", kind=tarfile.FIFOTYPE)], "unsupported entry type"),
    ([entry("repo/a", kind=tarfile.CHRTYPE)], "unsupported entry type"),
    ([], "empty"),
])
def test_an_unsafe_archive_is_refused_and_leaves_the_workspace_empty(extract, entries, reason):
    with pytest.raises(RuntimeError, match=reason):
        extract(*entries)
    assert os.listdir(extract.workspace) == []


@pytest.mark.parametrize("limit, needed, reason", [
    ("_MAX_ARCHIVE_ENTRIES", 2, "entry limit"), ("_MAX_ARCHIVE_UNPACKED_BYTES", 10, "unpacked size limit"),
])
def test_an_archive_at_the_limit_is_accepted_and_one_past_it_is_refused(extract, monkeypatch, limit, needed, reason):
    entries = [entry("repo/a", b"12345"), entry("repo/b", b"12345")]
    monkeypatch.setattr(runners, limit, needed - 1)
    with pytest.raises(RuntimeError, match=reason):
        extract(*entries)
    monkeypatch.setattr(runners, limit, needed)
    extract(*entries)
    assert sorted(os.listdir(extract.workspace)) == ["a", "b"]


def test_a_workspace_that_already_holds_files_is_refused(extract):
    (extract.workspace / "mine.txt").write_text("keep")
    with pytest.raises(RuntimeError, match="empty directory"):
        extract(entry("repo/a"))
    assert (extract.workspace / "mine.txt").read_text() == "keep"


# ── Download ─────────────────────────────────────────────────────────────────


@pytest.fixture
def download(monkeypatch, tmp_path):
    async def run(handler):
        seen = []

        def record(request):
            seen.append(str(request.url))
            return handler(request)

        monkeypatch.setattr(runners, "create_integration_http_client", lambda **_k: httpx.AsyncClient(
            transport=httpx.MockTransport(record)))
        run.seen = seen
        destination = tmp_path / "out.tar"
        await runners._download_repository_archive(URL, "main", None, str(destination))
        return destination.read_bytes()

    return run


@pytest.mark.parametrize("response, reason", [
    (lambda: httpx.Response(404), "HTTP 404"),
    (lambda: httpx.Response(302), "omitted its location"),
    (lambda: httpx.Response(302, headers={"location": "/again"}), "redirect limit"),
    (lambda: httpx.Response(200, headers={"content-length": "many"}), "invalid content length"),
    (lambda: httpx.Response(200, headers={"content-length": "-1"}), "download limit"),
    (lambda: httpx.Response(200, headers={"content-length": "11"}), "download limit"),
])
async def test_a_bad_download_response_is_refused(download, monkeypatch, response, reason):
    monkeypatch.setattr(runners, "_MAX_ARCHIVE_DOWNLOAD_BYTES", 10)
    with pytest.raises(RuntimeError, match=reason):
        await download(lambda _request: response())
    assert len(download.seen) <= runners._MAX_ARCHIVE_REDIRECTS + 1


async def test_the_size_limit_holds_when_the_server_declares_no_length(download, monkeypatch):
    async def body():
        for _ in range(3):
            yield b"12345"

    monkeypatch.setattr(runners, "_MAX_ARCHIVE_DOWNLOAD_BYTES", 14)
    with pytest.raises(RuntimeError, match="download limit"):
        await download(lambda _r: httpx.Response(200, content=body()))
    monkeypatch.setattr(runners, "_MAX_ARCHIVE_DOWNLOAD_BYTES", 15)
    assert await download(lambda _r: httpx.Response(200, content=body())) == b"12345" * 3


# ── Docker reruns, with the command runner scripted ──────────────────────────


def spec(**over):
    return ValidationSpec(**{
        "test_identity": TestIdentity("pytest", "pytest {test_selector}", "tests/test_a.py::test_x"),
        "patch": "--- a/t\n+++ b/t\n", "repo_url": "", "ref": "main", "reruns": 3, "runner_image": "python:3.12",
        "timeout_s": 60, "clone_token": "tok-1", "repository_archive_url": URL, **over})


@pytest.fixture
def docker(monkeypatch):
    """Records each command; ``results`` maps "apply" or the rerun number to an exit code."""
    runner = runners.DockerEphemeralRunner()
    runner.commands, runner.results, runner.workspaces = [], {}, []

    async def available():
        return True

    async def run(argv, *, timeout_s, **_kwargs):
        runner.commands.append(argv)
        if argv[0] != "docker":
            return runner.results.get("apply", 0), "error: patch does not apply"
        if argv[1] == "rm":
            return 0, ""
        reruns = [c for c in runner.commands if c[:2] == ["docker", "run"]]
        return runner.results.get(len(reruns), 0), f"output {len(reruns)}"

    async def acquire(_spec, workspace):
        runner.workspaces.append(workspace)

    monkeypatch.setattr(runner, "docker_available", available)
    monkeypatch.setattr(runner, "_run", run)
    monkeypatch.setattr(runners, "_acquire_repository_archive", acquire)
    return runner


def reruns_of(docker):
    return [c for c in docker.commands if c[:2] == ["docker", "run"]]


async def test_a_fix_is_validated_only_when_every_rerun_passed(docker):
    result = await docker.run_validation(spec())
    assert (result.status, [r.passed for r in result.runs]) == ("validated", [True, True, True])
    assert not os.path.exists(docker.workspaces[0]), "the workspace must be destroyed"

    docker.commands, docker.results = [], {2: 1}
    result = await docker.run_validation(spec())
    assert (result.status, [r.passed for r in result.runs]) == ("failed", [True, False, True])


async def test_a_patch_that_does_not_apply_is_never_run(docker):
    docker.results = {"apply": 1}
    result = await docker.run_validation(spec())
    assert (result.status, result.runs) == ("error", [])
    assert "did not apply" in result.error and reruns_of(docker) == []


async def test_a_download_failure_is_an_error_without_the_token(docker, monkeypatch):
    async def refused(_spec, workspace):
        docker.workspaces.append(workspace)
        raise RuntimeError("403 for tok-1")

    monkeypatch.setattr(runners, "_acquire_repository_archive", refused)
    result = await docker.run_validation(spec())
    assert (result.status, result.runs) == ("error", [])
    assert "403" in result.error and "tok-1" not in result.error
    assert not os.path.exists(docker.workspaces[0])


async def test_no_docker_or_no_image_is_an_error_before_any_command(docker, monkeypatch):
    assert "runner_image" in (await docker.run_validation(spec(runner_image=None))).error

    async def missing():
        return False

    monkeypatch.setattr(docker, "docker_available", missing)
    result = await docker.run_validation(spec())
    assert (result.status, docker.commands) == ("error", [])


@pytest.mark.parametrize("code", [125, 126, 127])
async def test_a_command_that_never_ran_says_nothing_about_the_fix(docker, code):
    docker.results = {2: code}
    result = await docker.run_validation(spec())
    assert result.status == "error"
    assert f"exit {code}" in result.error and "output 2" in result.error, "docker's own reason must be kept"
    assert [r.passed for r in result.runs] == [True] and len(reruns_of(docker)) == 2


@pytest.mark.parametrize("config, kind", [
    ({"type": "docker"}, "docker"), ({"type": "workflow_dispatch"}, "workflow_dispatch"),
    ({"type": "kubernetes"}, "none"), ({}, "none"), (None, "none"),
])
async def test_an_unknown_runner_type_never_validates(config, kind):
    runner = runners.build_runner(config)
    assert runner.type == kind
    if kind != "docker":
        assert (await runner.run_validation(spec())).status == "error", "nothing is configured to run it"
