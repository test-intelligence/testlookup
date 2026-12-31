"""install.sh waits until the app answers and ends with the first-upload steps (issue 987).

Before: the installer printed "TestLookup is starting. Give it a minute…" as soon
as ``docker compose up -d`` returned, so the dashboard address it printed did not
answer yet, and it said nothing about what to do after signing in.

The installer runs here against a folder of files in place of a started stack
(``TL_APP_URL`` is a ``file://`` address), with the stubbed ``docker`` and ``gh``
of ``test_installer_checks_release_checksums``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.regression.test_installer_checks_release_checksums import TAG, _install, _release

WHEEL = "/api/v1/sdk/cli/testlookup_cli-0.4.0-py3-none-any.whl"


def _started(tmp_path: Path, *, ready: bool, cli_info: object | None) -> dict[str, str]:
    env = _release(tmp_path, TAG)
    env.update(TESTLOOKUP_VERSION=TAG, TL_NO_UP="0")
    app = tmp_path / "served" / "app"
    if ready:
        (app / "health").mkdir(parents=True)
        (app / "health" / "ready").write_text('{"status": "ready"}', encoding="utf-8")
    if cli_info is not None:
        (app / "api/v1/sdk/cli").mkdir(parents=True)
        body = cli_info if isinstance(cli_info, str) else json.dumps(cli_info)
        (app / "api/v1/sdk/cli/info").write_text(body, encoding="utf-8")
    return env


def test_a_started_stack_is_reported_ready_and_ends_with_the_first_upload_steps(tmp_path):
    env = _started(tmp_path, ready=True, cli_info={"available": True, "download_url": WHEEL, "sha256": "ab"})
    result = _install(tmp_path, env)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    app = env["TL_APP_URL"]
    assert "TestLookup is ready." in out
    assert "has not answered" not in out
    assert f"Dashboard : {app}" in out
    steps = out[out.index("UPLOAD YOUR FIRST REPORT"):]
    # The three steps, in order, with the names the screen uses.
    assert steps.index("create a project") < steps.index("Admin → Account → My API keys") < steps.index("pip install")
    assert f"pip install {app}{WHEEL}" in steps
    assert f"testlookup init --url {app}" in steps
    assert f"/{TAG}/samples/junit/auth-suite.xml" in steps, "the sample comes from the installed release"
    assert "testlookup upload auth-suite.xml" in steps


def test_a_stack_that_does_not_answer_is_said_so_and_the_install_still_succeeds(tmp_path):
    env = _started(tmp_path, ready=False, cli_info=None)
    result = _install(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert "TestLookup has not answered at " + env["TL_APP_URL"] in result.stdout
    assert "TestLookup is ready." not in result.stdout
    # The steps are still printed; with no CLI download to name, the app is pointed to.
    assert "UPLOAD YOUR FIRST REPORT" in result.stdout
    assert "pip install" not in result.stdout
    assert "Help, Getting started" in result.stdout


@pytest.mark.parametrize(
    "download_url",
    [
        "/api/v1/sdk/cli/x.whl; rm -rf ~",
        "https://example.invalid/evil.whl",
        "/api/v1/sdk/cli/$(id).whl",
        "/api/v1/sdk/cli/../../secret.whl",
    ],
)
def test_only_a_plain_wheel_path_from_the_app_is_ever_printed(tmp_path, download_url):
    """The answer of the info address is data: nothing but ``/api/v1/sdk/cli/<name>.whl`` is repeated."""
    env = _started(tmp_path, ready=True, cli_info={"available": True, "download_url": download_url})
    result = _install(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert "pip install" not in result.stdout
    for part in ("rm -rf", "example.invalid", "$(id)", "secret.whl", "x.whl"):
        assert part not in result.stdout
    assert "TestLookup is ready." in result.stdout, "positive case: the rest of the message is printed"


def test_a_deployment_without_a_cli_download_points_to_the_app(tmp_path):
    env = _started(tmp_path, ready=True, cli_info={"available": False, "download_url": None})
    result = _install(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert "pip install" not in result.stdout
    assert "install the command-line tool as the app shows under Help, Getting started" in result.stdout


def test_a_wait_that_is_not_a_number_is_refused_with_the_way_to_check_the_stack(tmp_path):
    env = _started(tmp_path, ready=True, cli_info=None)
    env["TL_READY_TIMEOUT"] = "soon"
    result = _install(tmp_path, env)
    assert result.returncode == 1
    assert "TL_READY_TIMEOUT must be a whole number of seconds (got 'soon')" in result.stderr
    assert "The stack was started" in result.stderr


def test_without_up_nothing_is_waited_for_and_no_steps_are_printed(tmp_path):
    env = _started(tmp_path, ready=True, cli_info=None)
    env["TL_NO_UP"] = "1"
    result = _install(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert "UPLOAD YOUR FIRST REPORT" not in result.stdout
    assert "TestLookup is ready." not in result.stdout
