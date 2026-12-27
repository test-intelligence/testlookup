"""Archive, source and runner checks, without executing any supplied test code."""

import io
import json
import tarfile

import httpx
import pytest

from app.services import pytest_sandbox as box
from app.services.change_source import ChangeUnavailable
from tests.services.test_github_change_source import REPO, SHA, route as route, source
from tests.services.test_gitlab_change_source import REPO as LAB_REPO, host as host

PATH = "tests/test_total.py"
SRC = "def test_total():\n    assert total()==2\n"
IMAGE = "sha256:" + "d" * 64


def archive(entries):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for name, contents, kind in entries:
            frame = tarfile.TarInfo(name)
            frame.type = kind
            frame.size = len(contents)
            tar.addfile(frame, io.BytesIO(contents))
    return stream.getvalue()


@pytest.mark.parametrize(
    "path,kind",
    [
        ("tree/../other.py", tarfile.REGTYPE),
        ("tree/test.py", tarfile.SYMTYPE),
        ("tree/data", tarfile.LNKTYPE),
        ("tree/data", tarfile.FIFOTYPE),
        ("tree//data", tarfile.REGTYPE),
        ("tree/.hidden/test.py", tarfile.REGTYPE),
        ("/tmp/other.py", tarfile.REGTYPE),
        ("tree/MAIN.py", tarfile.REGTYPE),
        ("other/file.py", tarfile.REGTYPE),
    ],
)
def test_archive_must_have_one_safe_plain_tree(path, kind):
    with pytest.raises(box.UnsafeWorkspace):
        box.read_archive(
            archive([("tree/main.py", b"x", tarfile.REGTYPE), (path, b"", kind)])
        )


def test_archive_size_limit(monkeypatch):
    monkeypatch.setattr(box, "MAX_EXPANDED", 100)
    with pytest.raises(box.UnsafeWorkspace):
        box.read_archive(archive([("tree/main.py", b"x", tarfile.REGTYPE)]))


@pytest.mark.parametrize(
    "target",
    [
        "main.py",
        "tests/a/../test.py",
        "tests/conftest.py",
        "tests/__init__.py",
        "tests/test.ini",
        "tests/-x/test_x.py",
    ],
)
def test_generated_paths_are_narrower_than_python_inputs(target):
    with pytest.raises(ValueError):
        box.SandboxInput({}, target, SRC).packet()


def test_packet_and_patch_share_exact_target_for_new_or_changed_only():
    original = {"main.py": "x=1"}
    job = box.SandboxInput(original, PATH, SRC)
    assert "--- /dev/null" in job.patch()
    assert json.loads(job.packet())["files"] == original | {PATH: SRC}
    assert json.loads(job.packet(existing_only=True))["files"] == original
    for path in (PATH, PATH.upper()):
        with pytest.raises(ValueError):
            box.SandboxInput({path: "original"}, PATH, SRC).packet()
    update = box.SandboxInput({PATH: "old\n"}, PATH, SRC, True)
    assert "--- a/" + PATH in update.patch()
    no_newline = box.SandboxInput({}, PATH, SRC.rstrip()).patch()
    assert no_newline.endswith("\\ No newline at end of file\n")
    assert json.loads(update.packet())["files"][PATH] == SRC


def test_no_credentials_oversized_content_or_option_injection():
    for content in (
        "x" * 131073,
        "password = 'example-value'",
        "token='ghp_" + "a" * 36 + "'",
    ):
        with pytest.raises(box.UnsafeWorkspace):
            box.SandboxInput({"main.py": content}, PATH, SRC).packet()
    with pytest.raises(box.UnsafeWorkspace):
        box.docker_args("python:latest", "sample")
    flags = box.docker_args(IMAGE, "sample")
    assert flags[flags.index("--network") + 1] == "none" and "--read-only" in flags
    assert (
        flags[flags.index("--pull") + 1] == "never"
        and "-v" not in flags
        and "-e" not in flags
    )
    assert flags[flags.index("--user") + 1] == "1000:1000"
    assert flags[flags.index("--tmpfs") + 1].startswith("/work:")
    assert SRC not in repr(flags)


@pytest.mark.asyncio
async def test_gitlab_archive_uses_only_sha_and_respects_project_exclusions(host):
    host.content = archive(
        [
            ("tree/" + key, b"valid", tarfile.REGTYPE)
            for key in ["tool.py", "private/skip.py", "config.toml", ".env"]
        ]
    )
    assert await host.reader.python_tree(LAB_REPO, SHA) == {"tool.py": "valid"}
    assert host.calls[0].endswith(
        "archive.tar.gz?sha=" + SHA + "&include_lfs_blobs=false"
    )
    with pytest.raises(ChangeUnavailable):
        await host.reader.python_tree(LAB_REPO, "main")
    assert len(host.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["", "link", "truncated", "wrong", "redirect"])
async def test_github_pinned_git_tree_and_blob(route, bad):
    tree = "d" * 40
    blob = "e" * 40

    def handler(req):
        assert (
            req.url.host == "api.github.com"
            and req.headers["Authorization"] == "Bearer dummy-pat"
        )
        if bad == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.invalid"})
        if req.url.path.endswith("/git/commits/" + SHA):
            return httpx.Response(
                200,
                json={"sha": blob if bad == "wrong" else SHA, "tree": {"sha": tree}},
            )
        if req.url.path.endswith("/git/trees/" + tree):
            row = {
                "type": "blob",
                "mode": "120000" if bad == "link" else "100644",
                "size": 3,
                "sha": blob,
            }
            return httpx.Response(
                200,
                json={
                    "sha": tree,
                    "truncated": bad == "truncated",
                    "tree": [
                        row | {"path": p}
                        for p in ("private/a.py", "tax.py", "deps.lock")
                    ],
                },
            )
        assert req.url.path.endswith("/git/blobs/" + blob)
        return httpx.Response(200, content=b"x=1")

    calls = route(handler)
    reader = source(paths=("private/*",))
    if bad:
        with pytest.raises(ChangeUnavailable):
            await reader.python_tree(REPO, SHA)
        assert len(calls) < 3
    else:
        assert await reader.python_tree(REPO, SHA) == {"tax.py": "x=1"}
        assert len(calls) == 3
