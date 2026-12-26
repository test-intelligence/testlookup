"""Prepare bounded pytest workspaces without extracting or executing code on a worker."""

from __future__ import annotations

import asyncio
import difflib
import gzip
import io
import json
import re
import tarfile
import zlib
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import uuid4

from app.agents.fixer.runners import _archive_path_parts, build_docker_run_argv
from app.services.change_source import excluded_path, ignored_source_path
from app.services.generated_test_files import validate_source
from app.services.redaction_service import redact_credential_shapes, redact_log_message
from app.services.test_patch_policy import (
    patch_touches_only_test_globs,
    unsafe_diff_path,
)

MAX_OUTPUT = 65536
MAX_PACKET = 512 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_ARCHIVE = 8 * 1024 * 1024
TIMEOUT = 45
Outcome = Literal["passed", "failed", "not_checked"]


class UnsafeWorkspace(ValueError):
    """Never contain source, logs, tokens or paths in diagnostics."""


def validate_python_path(path: str) -> None:
    if (
        len(path) > 512
        or unsafe_diff_path(path)
        or not re.fullmatch(
            r"(?:[a-zA-Z0-9_][\w-]*/)*[\w][\w.-]*\.py", path, flags=re.ASCII
        )
        or ignored_source_path(path)
        or redact_credential_shapes(path) != path
    ):
        raise UnsafeWorkspace("Unsupported Python source path.")


def read_archive(raw: bytes, excluded: tuple[str, ...] = ()) -> dict[str, str]:
    """Read only regular Python files, never links, devices, metadata or dotenv files."""
    if not raw or len(raw) > MAX_ARCHIVE:
        raise UnsafeWorkspace("Invalid archive size.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as src:
            data = src.read(MAX_EXPANDED + 1)
        if len(data) > MAX_EXPANDED:
            raise UnsafeWorkspace
        root = None
        names = set()
        result: dict[str, str] = {}
        size = 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            for index, entry in enumerate(archive):
                parts = _archive_path_parts(entry)
                if root is None:
                    root = parts[0]
                if (
                    index >= 10000
                    or parts[0] != root
                    or entry.name.casefold() in names
                    or entry.issparse()
                    or not (entry.isdir() or entry.isfile())
                    or entry.size < 0
                ):
                    raise UnsafeWorkspace
                names.add(entry.name.casefold())
                if entry.isdir():
                    continue
                if len(parts) < 2:
                    raise UnsafeWorkspace
                path = "/".join(parts[1:])
                if (
                    not path.endswith(".py")
                    or ignored_source_path(path)
                    or excluded_path(path, excluded)
                ):
                    continue
                validate_python_path(path)
                size += entry.size
                if entry.size > 131072 or size > MAX_PACKET or len(result) >= 400:
                    raise UnsafeWorkspace
                stream = archive.extractfile(entry)
                if not stream:
                    raise UnsafeWorkspace
                result[path] = stream.read().decode("utf-8")
        if not result:
            raise UnsafeWorkspace
        return result
    except (
        OSError,
        EOFError,
        tarfile.TarError,
        zlib.error,
        ValueError,
        RuntimeError,
        OverflowError,
    ):
        pass
    raise UnsafeWorkspace("Archive is incomplete or unsupported.")


@dataclass(frozen=True, slots=True)
class SandboxInput:
    files: dict[str, str] = field(repr=False)
    target: str
    content: str = field(repr=False)
    replace_existing: bool = False
    # Only the coordinator uses changed lines to choose faults. Never send
    # the diff, mutation list or expected outcomes into a test container.
    changed: tuple[tuple[str, int, str], ...] = field(default=(), repr=False)
    expected_name: str = ""
    with_suite: bool = False

    def patch(self) -> str:
        validate_source(self.target, self.content)
        old = self.files.get(self.target)
        if (old is not None) != self.replace_existing or old == self.content:
            raise UnsafeWorkspace("The original test file changed.")
        if any(
            path != self.target and path.casefold() == self.target.casefold()
            for path in self.files
        ):
            raise UnsafeWorkspace("Ambiguous test file path.")
        diff = difflib.unified_diff(
            (old or "").splitlines(True),
            self.content.splitlines(True),
            fromfile=("a/" + self.target if old is not None else "/dev/null"),
            tofile="b/" + self.target,
        )
        patch = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in diff
        )
        if not patch_touches_only_test_globs(patch, ["tests/**/test_*.py"])[0]:
            raise UnsafeWorkspace("Patch is outside test folders.")
        return patch

    def packet(
        self, *, existing_only: bool = False, collect: bool = False, seed: int = 0
    ) -> bytes:
        self.patch()
        if len(self.files) > 400 or type(seed) is not int or not 0 <= seed <= 2**31 - 1:
            raise UnsafeWorkspace("Workspace exceeds its limits.")
        files = dict(self.files)
        if not existing_only:
            files[self.target] = self.content
        for path, content in files.items():
            validate_python_path(path)
            if (
                len(content.encode()) > 131072
                or "\x00" in content
                or redact_log_message(content) != content
                or redact_credential_shapes(content, emails=False) != content
            ):
                raise UnsafeWorkspace("File is too large or contains sensitive data.")
        data = json.dumps(
            {
                "files": files,
                "target": "tests" if existing_only or self.with_suite else self.target,
                "node": (self.target + "::" + self.expected_name)
                if self.expected_name and not existing_only
                else "",
                "seed": seed,
                "collect": collect,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        if len(data) > MAX_PACKET:
            raise UnsafeWorkspace("Workspace is too large.")
        return data


# This literal runs inside the sandbox only. No interpolation of repository data.
LAUNCHER = """import json, os, pathlib, random, sys
os.environ.clear()
os.environ.update(HOME="/work", TMPDIR="/work", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
import pytest
data = json.load(sys.stdin.buffer if len(sys.argv)==1 else open("/input/source", "rb"))
for path, text in data["files"].items():
    item = pathlib.Path(path)
    if item.is_absolute() or ".." in item.parts or item.suffix != ".py":
        raise SystemExit(80)
    item.parent.mkdir(parents=True,exist_ok=True)
    with item.open("x",encoding="utf-8",newline="") as stream:
        stream.write(text)
sys.path.insert(0,"/work")
class Order:
    incomplete = False
    assertions = 0
    calls = 0
    selected = False
    def pytest_runtest_makereport(self,item,call):
        if call.excinfo and call.when=="call" and call.excinfo.errisinstance(AssertionError):
            self.assertions += 1
    def pytest_runtest_logreport(self,report):
        if report.skipped or hasattr(report,"wasxfail") or (report.failed and report.when!="call"):
            self.incomplete = True
        if report.when=="call":
            self.calls += 1
            if report.nodeid==data["node"]:
                self.selected = True
    def pytest_collection_modifyitems(self,items):
        if data["node"] and sum(item.nodeid==data["node"] for item in items)!=1:
            self.incomplete = True
        if data["node"] and data["target"]!="tests" and len(items)!=1:
            self.incomplete = True
        random.Random(data["seed"]).shuffle(items)
args=["-q","-s","--tb=no","--disable-warnings","-p","no:cacheprovider"]
if data["collect"]:
    args.append("--collect-only")
args.append(data["target"])
order = Order()
code = int(pytest.main(args,plugins=[order]))
if not data["collect"] and (not order.calls or (data["node"] and not order.selected)):
    order.incomplete = True
if code==1 and not order.assertions:
    order.incomplete = True
sys.exit(80 if order.incomplete else code)
"""


class Runner(Protocol):
    async def run(
        self,
        job: SandboxInput,
        *,
        existing_only: bool = False,
        collect: bool = False,
        seed: int = 0,
    ) -> Outcome: ...


def result(code: int | None) -> Outcome:
    return "passed" if code == 0 else "failed" if code == 1 else "not_checked"


def image_digest(image: str) -> None:
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9./_-]*@)?sha256:[a-f0-9]{64}", image):
        raise UnsafeWorkspace("Install a trusted dependency image pinned by digest.")


def docker_args(image: str, name: str) -> list[str]:
    image_digest(image)
    return build_docker_run_argv(
        image=image,
        command_tokens=["python", "-I", "-B", "-c", LAUNCHER],
        workspace=None,
        cpus=1,
        memory="512m",
        user="1000:1000",
        allow_network_egress=False,
        timeout_s=TIMEOUT,
        name=name,
    )


async def _exchange(process: asyncio.subprocess.Process, packet: bytes) -> int:
    assert process.stdin and process.stdout
    process.stdin.write(packet)
    await process.stdin.drain()
    process.stdin.close()
    remaining = MAX_OUTPUT
    while block := await process.stdout.read(8192):
        remaining -= len(block)
        if remaining < 0:
            raise UnsafeWorkspace("Runner output limit reached.")
    return await process.wait()


@dataclass(frozen=True, slots=True)
class DockerRunner:
    image: str

    async def run(
        self,
        job: SandboxInput,
        *,
        existing_only: bool = False,
        collect: bool = False,
        seed: int = 0,
    ) -> Outcome:
        packet = job.packet(existing_only=existing_only, collect=collect, seed=seed)
        name = "tl-check-" + uuid4().hex
        args = docker_args(self.image, name)
        proc = None
        try:
            async with asyncio.timeout(TIMEOUT + 10):
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                return result(await _exchange(proc, packet))
        except OSError, TimeoutError, UnsafeWorkspace:
            return "not_checked"
        finally:
            if proc and proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                with suppress(OSError, TimeoutError):
                    async with asyncio.timeout(10):
                        cleanup = await asyncio.create_subprocess_exec(
                            "docker",
                            "rm",
                            "--force",
                            name,
                            stdout=asyncio.subprocess.DEVNULL,
                            stderr=asyncio.subprocess.DEVNULL,
                        )
                        await cleanup.wait()
                        await proc.communicate()
