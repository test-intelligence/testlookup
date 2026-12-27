"""The disposable runner keeps its bootstrap password off disk and argv."""

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("init_fails", [False, True])
@pytest.mark.parametrize("collect_coverage", [False, True])
def test_bootstrap_password_uses_only_initdb_stdin(
    tmp_path, monkeypatch, init_fails, collect_coverage
):
    path = Path(__file__).resolve().parents[1] / "labs/assistant/run.py"
    spec = importlib.util.spec_from_file_location("assistant_lab_runner", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    source = tmp_path / "source/backend/labs/assistant"
    source.mkdir(parents=True)
    (source / "test_assistant_grants_postgres.py").touch()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    result = tmp_path / "result.json"
    monkeypatch.setattr(runner, "__file__", str(source / "run.py"))
    coverage = tmp_path / "combined.coverage"
    argv = [str(path), str(bindir), str(result)]
    if collect_coverage:
        argv.extend(["--coverage-file", str(coverage)])
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setenv("COVERAGE_FILE", str(tmp_path / "untrusted.coverage"))
    monkeypatch.setattr(
        runner, "sys", SimpleNamespace(flags=SimpleNamespace(no_user_site=True), executable=sys.executable)
    )
    monkeypatch.setattr(runner.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(runner.os, "umask", lambda _mask: 0o077)
    monkeypatch.setattr(
        runner,
        "tempfile",
        SimpleNamespace(
            TemporaryDirectory=lambda prefix: tempfile.TemporaryDirectory(prefix=prefix, dir=tmp_path)
        ),
    )

    calls = []
    folders = []
    bootstrap = []

    def execute(command, *, cwd, env, check, timeout, input=None):
        command = [str(part) for part in command]
        calls.append(command)
        folders.append(cwd)
        assert check is True and timeout > 0
        if collect_coverage:
            assert env["COVERAGE_FILE"] == str(coverage)
        else:
            assert "COVERAGE_FILE" not in env
        if Path(command[0]).name == "initdb":
            # No password file exists even while initdb starts. No secret is
            # passed through its command line or inherited environment.
            assert list(cwd.iterdir()) == []
            assert command[-2:] == ["--pwfile", "/dev/stdin"]
            assert isinstance(input, bytes) and input.endswith(b"\n")
            value = input[:-1].decode("ascii")
            assert len(value) == 56
            assert all(value not in part for part in command)
            assert all(value not in part for part in env.values())
            bootstrap.append(value)
            if init_fails:
                raise subprocess.CalledProcessError(1, command)
            (cwd / "pg").mkdir()
        else:
            assert input is None
            if command[-1] == "start":
                (cwd / "pg/postmaster.pid").touch()
            elif command[-1] == "stop":
                (cwd / "pg/postmaster.pid").unlink()
            else:
                assert "pytest" in command
                assert [arg for arg in command if arg.startswith("--cov")] == (
                    ["--cov=app", "--cov-append", "--cov-report="] if collect_coverage else []
                )
                assert bootstrap[0] in env["TL_GRANT_LAB_DSN"]
                (cwd / "suite.xml").write_text(
                    '<testsuites><testsuite tests="1" errors="0" failures="0" skipped="0" time="0.1">'
                    '<testcase name="synthetic_success"/></testsuite></testsuites>',
                    encoding="utf-8",
                )

    monkeypatch.setattr(runner.subprocess, "run", execute)
    if init_fails:
        with pytest.raises(subprocess.CalledProcessError):
            runner.main()
        assert len(calls) == 1
        assert not result.exists()
    else:
        runner.main()
        assert len(calls) == 4
        assert result.is_file()
    assert bootstrap
    assert all(not folder.exists() for folder in folders)


@pytest.mark.parametrize("destination", ["relative", "directory", "missing_parent"])
def test_coverage_destination_must_be_an_explicit_file(tmp_path, monkeypatch, destination):
    path = Path(__file__).resolve().parents[1] / "labs/assistant/run.py"
    spec = importlib.util.spec_from_file_location("assistant_lab_runner", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    coverage = {
        "relative": Path("coverage.data"),
        "directory": tmp_path,
        "missing_parent": tmp_path / "missing" / "coverage.data",
    }[destination]
    monkeypatch.setattr(
        sys, "argv",
        [str(path), str(tmp_path), str(tmp_path / "result.json"), "--coverage-file", str(coverage)],
    )
    with pytest.raises(SystemExit) as error:
        runner.main()
    assert error.value.code == 2
