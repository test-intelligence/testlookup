"""The Fixer's two runners at work: real commands in a real workspace, and a dispatched GitHub workflow.

Docker runner: the download, the extraction, ``git apply`` and every process are real; only the container is replaced, by
running its command on this machine in the same workspace. Dispatch runner: GitHub is a small in-memory Actions API and
the clock is fake. ``test_fixer_runner_archives_and_reruns.py`` covers what makes an archive or a rerun unacceptable.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.agents.fixer import pipeline, runners
from app.agents.fixer.state import FixCandidate, TestIdentity
from app.core.config import settings
from tests.agents.test_fixer_pull_requests import BEFORE, PATCH, PATH
from tests.agents.test_fixer_runner_archives_and_reruns import entry, spec, tarball

FORM = Path(__file__).parents[3] / "frontend" / "src" / "components" / "fixer" / "FixerConfigCard.tsx"
SELECTOR = "tests/test_pay.py::test_pay"
CHECK = f"""import pathlib, sys
print("asked for", sys.argv[1:])
sys.exit(0 if sys.argv[1:] == ["{SELECTOR}"] and "wait_for(paid)" in pathlib.Path("{PATH}").read_text() else 1)
"""


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


# ── the worker's own commands ────────────────────────────────────────────────


async def test_a_command_gives_back_its_exit_code_and_all_it_said(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKER_ONLY", "not for the command")
    needed = {name: os.environ[name] for name in ("SYSTEMROOT", "LD_LIBRARY_PATH") if name in os.environ}  # for Python itself
    code, said = await runners.DockerEphemeralRunner()._run(python(
        "import os, sys; print(os.path.basename(os.getcwd()), os.environ.get('GIVEN'), os.environ.get('WORKER_ONLY'), flush=True); "
        "sys.stderr.buffer.write(b'caf\\xe9'); sys.exit(3)"
    ), timeout_s=60, cwd=str(tmp_path), env={**needed, "GIVEN": "yes"})
    assert code == 3 and said.split() == [tmp_path.name, "yes", "None", "caf\ufffd"]


async def test_a_command_that_hangs_is_stopped_and_not_left_behind(tmp_path):
    beat = tmp_path / "beat"
    code, said = await runners.DockerEphemeralRunner()._run(python(
        "import sys, time\n"
        "for n in range(80):\n"
        "    open(sys.argv[1], 'w').write(str(n)); time.sleep(0.1)\n"
        "open(sys.argv[1], 'w').write('went on to its end')\n"
    ) + [str(beat)], timeout_s=2)
    assert (code, said) == (124, "timeout")
    assert not beat.exists() or beat.read_text() != "went on to its end"


@pytest.mark.parametrize(("cli", "answer"), [
    ("raise SystemExit(0)", True), ("raise SystemExit('Cannot connect to the Docker daemon')", False), (OSError("not executable"), False),
    (None, False),
], ids=["works", "no daemon", "cannot start", "not installed"])
async def test_docker_counts_as_there_only_when_it_answers(cli, answer, monkeypatch):
    start = asyncio.create_subprocess_exec

    async def command(*argv: str, **kwargs: Any) -> Any:
        assert argv[:2] == ("docker", "version")
        if isinstance(cli, OSError):
            raise cli
        return await start(*python(cli), **kwargs)

    monkeypatch.setattr(runners.shutil, "which", lambda _name: None if cli is None else "/usr/bin/docker")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", command)
    assert await runners.DockerEphemeralRunner.docker_available() is answer


# ── from the archive to the verdict ──────────────────────────────────────────


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """``await sandbox.validate(patch)``. The repository holds ``check.py``, which passes once the test file waits for the payment."""
    start, open_fd = asyncio.create_subprocess_exec, os.fdopen
    here = SimpleNamespace(containers=[], temporary=tmp_path / "temporary", archive=httpx.Response(200, content=tarball(
        entry("app-1/check.py", CHECK.encode()), entry(f"app-1/{PATH}", BEFORE.encode()))))
    here.temporary.mkdir()

    async def command(*argv: str, **kwargs: Any) -> Any:
        if argv[0] != "docker":
            return await start(*argv, **kwargs)
        if argv[1] == "version":
            return await start(*python("print('27.0')"), **kwargs)
        here.containers.append(argv)
        workspace = argv[argv.index("-v") + 1].removesuffix(":/work")
        inside = argv[argv.index("timeout") + 2:]
        assert inside[0] == "python"
        return await start(sys.executable, *inside[1:], **{**kwargs, "cwd": workspace})

    async def validate(patch: str, reruns: int = 2) -> Any:
        return await runners.DockerEphemeralRunner().run_validation(spec(
            patch=patch, reruns=reruns, test_identity=TestIdentity("pytest", "python check.py {test_selector}", SELECTOR)))

    here.validate = validate
    monkeypatch.setattr(tempfile, "tempdir", str(here.temporary))
    monkeypatch.setattr(runners.shutil, "which", lambda name: name)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", command)
    # The worker runs on Linux: write the patch file with its line ends on every machine.
    monkeypatch.setattr(runners.os, "fdopen", lambda fd, mode="r", **kw: open_fd(fd, mode, **kw, **({} if "b" in mode else {"newline": "\n"})))
    monkeypatch.setattr(runners, "create_integration_http_client", lambda **_kw: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: here.archive)))
    return here


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


@needs_git
@pytest.mark.parametrize(("patch", "status", "passed"), [
    (PATCH, "validated", [True, True]), (PATCH.replace("wait_for(paid)", "sleep(2)"), "failed", [False, False]),
], ids=["a fix", "no fix"])
async def test_every_rerun_sees_the_downloaded_repository_with_the_patch_applied(patch, status, passed, sandbox):
    result = await sandbox.validate(patch)
    assert (result.status, [run.passed for run in result.runs], result.patch_applied) == (status, passed, True)
    assert len({run.log_digest for run in result.runs}) == 1 and len({argv[argv.index("--name") + 1] for argv in sandbox.containers}) == 2
    assert os.listdir(sandbox.temporary) == [], "archive, workspace and patch file are gone"


@needs_git
async def test_a_patch_for_another_version_of_the_file_is_an_error_and_nothing_is_run(sandbox):
    result = await sandbox.validate(PATCH.replace("-    sleep(1)", "-    sleep(9)"))
    assert (result.status, sandbox.containers) == ("error", []) and result.error.startswith("patch did not apply:")


def moved(to: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": to})


@pytest.mark.parametrize(("answer", "reason"), [
    (httpx.Response(404), "HTTP 404"), (httpx.Response(200, content=tarball(entry("/etc/passwd"))), "ambiguous path"),
    (httpx.Response(200, content=tarball(entry("app-1/big", kind=tarfile.GNUTYPE_SPARSE))), "sparse metadata"),
    (moved("https://someone@ghe.example/app.tar"), "without userinfo"), (moved("ftp://ghe.example/app.tar"), "HTTP(S) origin"),
    (moved("https://ghe.example:99999/app.tar"), "invalid port"),
], ids=["gone", "unsafe path", "sparse file", "link with a user", "link to another protocol", "link to no port"])
async def test_a_repository_that_cannot_be_used_leaves_nothing_on_the_worker(answer, reason, sandbox):
    sandbox.archive = answer
    result = await sandbox.validate(PATCH)
    assert (result.status, sandbox.containers, os.listdir(sandbox.temporary)) == ("error", [], [])
    assert reason in result.error


@needs_git
@pytest.mark.xfail(strict=True, reason=(
    "BUG: generate_candidate_patch (pipeline.py:273) strips the patch, so it loses its last line end and git refuses it as "
    "'corrupt patch': with the Docker runner no patch written by the model is ever run, every attempt ends as an error"))
async def test_a_patch_written_by_the_model_is_run(sandbox, monkeypatch):
    async def model(**_kw: Any) -> Any:
        async def ainvoke(_prompt: str) -> Any:
            return SimpleNamespace(content=json.dumps({"can_fix": True, "patch": PATCH, "reasoning": "Wait."}), usage_metadata=None)

        return SimpleNamespace(ainvoke=ainvoke)

    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.llm_factory.get_llm", model)
    written = await pipeline.generate_candidate_patch(
        candidate=FixCandidate("f1", "test_pay", None, 0.5, 20), diagnosis={"text": "Sleeps."}, test_source="", budget={})
    assert written["can_fix"] is True
    result = await sandbox.validate(written["patch"])
    assert (result.status, result.error) == ("validated", None)


# ── a dispatched workflow ────────────────────────────────────────────────────


class Actions:
    """GitHub Actions of one repository. ``polls`` scripts the answers one by one, the last one again and again."""

    def __init__(self) -> None:
        self.clock, self.requests, self.polls = 0.0, [], []
        self.dispatch: Any = httpx.Response(204)
        self.others = [{"id": 1, "display_title": "validate", "head_branch": "main", "status": "completed", "conclusion": "failure",
                        "created_at": "2020-01-01T00:00:00Z"}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            if isinstance(self.dispatch, Exception):
                raise self.dispatch
            self.sent = json.loads(request.content)
            return self.dispatch
        answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        ours = [{"id": 7, "display_title": f"validate {self.sent['inputs']['correlation_id']}", "head_branch": "main",
                 "created_at": "9999-01-01T00:00:00Z", **answer}] if answer else []
        since = request.url.params["created"].removeprefix(">=")
        return httpx.Response(200, json={"workflow_runs": [run for run in (*self.others, *ours) if run["created_at"] >= since]})

    async def sleep(self, seconds: float) -> None:
        self.clock += seconds


@pytest.fixture
def actions(monkeypatch):
    here = Actions()
    here.blocked = None

    async def target(_url: str, **_kw: Any) -> str | None:
        return here.blocked

    async def validate(workflow: str | None = "validate.yml", seconds: int = 60) -> Any:
        return await runners.WorkflowDispatchRunner(
            api_base_url="https://api.gh.example/", repo_owner="acme", repo_name="app", pat="tok-1", poll_timeout_s=seconds,
        ).run_validation(spec(workflow_ref=workflow))

    here.validate = validate
    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", target)
    monkeypatch.setattr("app.core.http_client.create_integration_http_client",
                        lambda **_kw: httpx.AsyncClient(transport=httpx.MockTransport(here)))
    monkeypatch.setattr(runners, "asyncio", SimpleNamespace(sleep=here.sleep))
    monkeypatch.setattr(runners, "time", SimpleNamespace(monotonic=lambda: here.clock))
    return here


QUEUED, RUNNING = {"status": "queued"}, {"status": "in_progress"}


def ended(conclusion: str) -> dict[str, str]:
    return {"status": "completed", "conclusion": conclusion}


@pytest.mark.parametrize(("conclusion", "status"), [("success", "validated"), ("failure", "failed"), ("cancelled", "failed")])
async def test_the_verdict_is_that_of_the_run_which_was_started_here_whatever_happens_on_the_way(conclusion, status, actions):
    actions.polls = [httpx.Response(502), httpx.ConnectError("reset"), None, QUEUED, RUNNING, ended(conclusion)]
    result = await actions.validate(seconds=900)
    assert (result.status, [run.passed for run in result.runs], result.patch_applied) == (status, [status == "validated"], False)
    assert actions.clock == 60 and [request.url.path for request in actions.requests[:2]] == [
        "/repos/acme/app/actions/workflows/validate.yml/dispatches", "/repos/acme/app/actions/workflows/validate.yml/runs"]
    assert (actions.sent["ref"], actions.sent["inputs"]["test_selector"], actions.sent["inputs"]["reruns"]) == ("main", "tests/test_a.py::test_x", "3")


@pytest.mark.parametrize(("last", "note"), [
    (RUNNING, "matched run 7 status=in_progress"), (None, "no run matching this dispatch observed yet"),
    (httpx.Response(502), "poll HTTP 502"), (httpx.ConnectError("reset"), "ConnectError: reset"),
], ids=["still running", "only another run", "bad gateway", "no connection"])
async def test_a_run_that_does_not_end_in_time_is_an_error_that_names_what_was_seen_last(last, note, actions):
    actions.polls = [QUEUED, last]
    result = await actions.validate(seconds=60)
    assert (result.status, result.runs) == ("error", [])
    assert result.error == f"dispatched workflow run not observed before poll timeout (last: {note})"
    assert len(actions.requests) == 1 + 6, "one question every ten seconds until the limit"


@pytest.mark.parametrize(("change", "error", "sent"), [
    ({"dispatch": httpx.Response(404, text="Not Found")}, "dispatch HTTP 404: Not Found", 1),
    ({"dispatch": httpx.ConnectError("no route")}, "dispatch failed: no route", 1),
    ({"blocked": "private address"}, "blocked target: private address", 0), ({}, "workflow_ref not configured", 0),
], ids=["unknown workflow", "no connection", "blocked address", "nothing configured"])
async def test_a_workflow_that_cannot_be_started_is_an_error_and_is_not_waited_for(change, error, sent, actions):
    vars(actions).update(change)
    result = await actions.validate("validate.yml" if change else None)
    assert (result.status, result.error, len(actions.requests), actions.clock) == ("error", error, sent, 0)


# ── the examples in the settings form ────────────────────────────────────────


def example(label: str) -> str:
    [placeholder] = re.findall(rf'aria-label="{label}"\s+placeholder="e\.g\. ([^"]+)"', FORM.read_text(encoding="utf-8"))
    return placeholder


@pytest.mark.skipif(not FORM.is_file(), reason="frontend not present in this checkout")
def test_the_command_that_the_form_gives_as_its_example_runs_the_one_test():
    command = runners.build_command_tokens(example("Command template"), SELECTOR)
    assert sorted(command) == sorted(["pytest", "-x", SELECTOR])


@pytest.mark.skipif(not FORM.is_file(), reason="frontend not present in this checkout")
async def test_the_workflow_that_the_form_gives_as_its_example_can_be_started(actions):
    actions.polls = [ended("success")]
    await actions.validate(example("Workflow ref"))
    assert re.fullmatch(r"/repos/acme/app/actions/workflows/[^/@]+/dispatches", actions.requests[0].url.path)
