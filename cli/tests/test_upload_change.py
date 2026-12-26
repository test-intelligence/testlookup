"""PR build reports come from committed objects and never determine build success."""

import subprocess
from uuid import uuid4

import pytest
from testlookup_cli import build_change, client
from testlookup_cli.app import app
from typer.testing import CliRunner


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    git("init", "-q", "-b", "trunk")
    git("config", "user.name", "QA")
    git("config", "user.email", "qa@example.invalid")
    git("config", "commit.gpgsign", "false")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.py").write_text("old\n")
    (tmp_path / "removed.py").write_text("old\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "src" / "hello.py").write_text("new\n")
    (tmp_path / "removed.py").unlink()
    (tmp_path / "script [1].py").write_text("created\n")
    (tmp_path / ".env.local").write_text("not for the server\n")
    (tmp_path / "private.txt").write_text("also excluded\n")
    (tmp_path / "a.lock").write_text("dependencies\n")
    (tmp_path / "image.bin").write_bytes(b"a\0b")
    (tmp_path / "large").write_bytes(b"x" * (build_change.MAX_BLOB + 1))
    (tmp_path / "link").symlink_to("/does/not/exist")
    git("add", "-f", ".")
    git("commit", "-qm", "change")
    head = git("rev-parse", "HEAD")
    (tmp_path / "src" / "hello.py").write_text("uncommitted\n")
    monkeypatch.setenv("TESTLOOKUP_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TESTLOOKUP_PROFILE", "env")
    monkeypatch.setenv("TESTLOOKUP_API_KEY", "fake-test-key")
    for key in [
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "JENKINS_URL",
        "TF_BUILD",
        "CIRCLECI",
        "TESTLOOKUP_CI_REPO",
        "TESTLOOKUP_PR_NUMBER",
        "TESTLOOKUP_CI_PROVIDER",
    ]:
        monkeypatch.delenv(key, raising=False)
    for k, v in {
        "BITBUCKET_BUILD_NUMBER": "12",
        "BITBUCKET_REPO_FULL_NAME": "org/demo",
        "BITBUCKET_PR_ID": "17",
        "BITBUCKET_PR_DESTINATION_COMMIT": base,
        "BITBUCKET_PR_DESTINATION_BRANCH": "trunk",
        "BITBUCKET_COMMIT": head,
    }.items():
        monkeypatch.setenv(k, v)
    return tmp_path, base, head


def test_report_only_sends_limited_committed_blobs(checkout, monkeypatch):
    root, base, head = checkout
    project, snapshot = uuid4(), uuid4()
    requests = []

    async def send(method, url, *, json_body, **kwargs):
        requests.append((method, url, json_body))
        return {"snapshot_id": str(snapshot), "included": 3, "omitted": 6}

    monkeypatch.setattr(client, "request", send)
    result = CliRunner().invoke(
        app,
        [
            "upload",
            "change",
            "-p",
            str(project),
            "--root",
            str(root / "src"),
            "--exclude",
            "private.*",
        ],
    )
    assert result.exit_code == 0 and str(snapshot) in result.output
    [(method, url, body)] = requests
    assert (
        method == "POST" and url == f"/api/v1/projects/{project}/change-requests/upload"
    )
    assert body["repository"] == "org/demo" and body["number"] == 17
    assert body["base_sha"] == base and body["head_sha"] == head
    assert body["base_branch"] == "trunk"
    files = {f["path"]: f for f in body["files"]}
    assert files["src/hello.py"]["content"] == "new\n"
    assert "+new\n" in files["src/hello.py"]["patch"]
    assert files["removed.py"]["content"] is None
    assert files["script [1].py"]["content"] == "created\n"
    assert {k: f["omitted"] for k, f in files.items() if "omitted" in f} == {
        ".env.local": "excluded",
        "private.txt": "excluded",
        "a.lock": "lockfile",
        "large": "limit",
        "image.bin": "binary",
        "link": "unavailable",
    }
    assert "not for the server" not in str(body)
    assert "also excluded" not in str(body)


def test_bitbucket_report_ignores_other_runners_metadata(checkout, monkeypatch):
    root, base, head = checkout
    # Running this fixture in a GitHub PR job leaves GITHUB_BASE_REF set.
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    monkeypatch.setenv("CI_MERGE_REQUEST_SOURCE_BRANCH_SHA", base)
    monkeypatch.setenv("CI_MERGE_REQUEST_TITLE", "Unrelated merge request")
    monkeypatch.setenv("CHANGE_TARGET", "other-branch")
    report = build_change.collect(
        root,
        repository=None,
        number=None,
        base=None,
        head=None,
        title=None,
        excludes=(),
    )
    assert report["base_branch"] == "trunk"
    assert report["base_sha"] == base
    assert report["head_sha"] == head
    assert report["title"] == "Pull request #17"


def test_provider_override_selects_its_own_base_revision(checkout, monkeypatch):
    root, base, head = checkout
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.setenv("GITHUB_BASE_REF", "missing-github-branch")
    monkeypatch.setenv("TESTLOOKUP_CI_PROVIDER", "bitbucket_pipelines")
    report = build_change.collect(
        root,
        repository="org/demo",
        number=17,
        base=None,
        head=None,
        title=None,
        excludes=(),
    )
    assert report["base_sha"] == base
    assert report["head_sha"] == head
    assert report["base_branch"] == "trunk"


@pytest.mark.parametrize("missing", [True, False])
def test_missing_history_and_http_errors_never_break_the_build(
    checkout, monkeypatch, missing
):
    calls = []

    async def fail(*args, **kwargs):
        calls.append(args)
        raise ValueError("fake-test-key")

    monkeypatch.setattr(client, "request", fail)
    args = ["upload", "change", "--project", str(uuid4()), "--root", str(checkout[0])]
    if missing:
        args.extend(["--base", "missing"])
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "skipped" in result.output.lower()
    assert "fake-test-key" not in result.output and len(calls) == int(not missing)
