#!/usr/bin/env python3
"""Build the Claude Desktop extension: the MCP server as one ``.mcpb`` file.

An ``.mcpb`` file is a ZIP archive with a ``manifest.json``
(https://github.com/modelcontextprotocol/mcpb). This one has ``server.type``
``uv``: Claude Desktop brings its own uv, which installs Python and the packages
``uv.lock`` names. The archive therefore holds the server's source and no
packages, and one file serves Windows, macOS and Linux.

The packages are the ones the server's container image installs. ``pyproject.toml``
pins every version in ``mcp/requirements-lock.txt`` and uv writes ``uv.lock``
from it. A file whose hash the reviewed lock does not have is left out, and the
build stops when a package then has no file, or has another version or index.

    python scripts/release/claude_desktop_extension.py --output-dir dist

Needs uv on the PATH and access to PyPI. The same commit gives the same bytes with
the same uv and the same Python.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = "integrations/assistants/claude-desktop/manifest.json"
ICON = "integrations/assistants/plugin/icon.png"
LOCK = "mcp/requirements-lock.txt"
#: No version in the name, so ``releases/latest/download/<name>`` stays the same address.
FILE_NAME = "testlookup-claude-desktop.mcpb"

PROJECT = "testlookup-mcp"
#: The Python the server's image and its tests run on.
PYTHON = ">=3.14,<3.15"
INDEX = "https://pypi.org/simple"

#: What of ``mcp/`` goes in: the source and the licence texts. Everything else is for the image, the tests or
#: a checkout. Only tracked files are looked at, so a developer's ``mcp/.env`` cannot get in.
_SOURCE = re.compile(r"mcp/(?:(?:tools|prompts|resources)/)?[a-z_]+\.py")
_LICENCES = "mcp/licenses/"

_PIN = re.compile(r"^(?P<name>[A-Za-z0-9._-]+)==(?P<version>[^\s;\\]+)\s*(?:;\s*(?P<marker>[^\\]+?))?\s*\\?$")
_HASH = re.compile(r"--hash=(sha256:[0-9a-f]{64})")


class BuildError(Exception):
    """The extension cannot be built from this checkout."""


class Pin:
    """One package of the reviewed lock."""

    def __init__(self, name: str, version: str, marker: str | None) -> None:
        self.name, self.version, self.marker = name, version, marker
        self.hashes: set[str] = set()

    def requirement(self) -> str:
        return f"{self.name}=={self.version}" + (f" ; {self.marker}" if self.marker else "")


def read_pins(lock: str) -> dict[str, Pin]:
    """The packages of a ``uv pip compile --generate-hashes`` lock, by name."""
    pins: dict[str, Pin] = {}
    current: Pin | None = None
    for line in lock.splitlines():
        if match := _PIN.match(line):
            name = re.sub(r"[-_.]+", "-", match["name"]).lower()
            current = pins[name] = Pin(name, match["version"], match["marker"])
        elif current is not None:
            current.hashes.update(_HASH.findall(line))
    bare = sorted(name for name, pin in pins.items() if not pin.hashes)
    if not pins or bare:
        raise BuildError(f"{LOCK} has no hashed pins to build from" + (f": {', '.join(bare)}" if bare else ""))
    return pins


def project_file(version: str, pins: dict[str, Pin]) -> str:
    """``pyproject.toml``: every package at the reviewed version, those the others bring in included."""
    wanted = "".join(f"    {json.dumps(pin.requirement())},\n" for _, pin in sorted(pins.items()))
    return (
        "[project]\n"
        f'name = "{PROJECT}"\n'
        f'version = "{version}"\n'
        'description = "The TestLookup MCP server"\n'
        f'requires-python = "{PYTHON}"\n'
        f"dependencies = [\n{wanted}]\n\n"
        "[tool.uv]\npackage = false\n"
    )


def uv_lock(project: Path) -> str:
    """Have uv write the lock file for the project in ``project``."""
    try:
        done = subprocess.run(
            ["uv", "lock", "--no-config", "--default-index", INDEX, "--project", str(project)],
            capture_output=True, text=True, encoding="utf-8", timeout=300,
        )
    except FileNotFoundError:
        raise BuildError("uv is not on the PATH (https://docs.astral.sh/uv/)") from None
    if done.returncode != 0:
        raise BuildError(f"uv could not lock the packages:\n{done.stderr.strip()}")
    return (project / "uv.lock").read_text(encoding="utf-8")


def reviewed_files_only(lock: str, pins: dict[str, Pin]) -> str:
    """``lock`` without the files the reviewed lock does not have.

    A project may add a file to a version it has already released, for a new
    system say. That must not stop a release whose commit is already tagged.
    """
    reviewed = set().union(*(pin.hashes for pin in pins.values()))
    # uv writes one file to a line: ``    { url = "...", hash = "..." },`` for a wheel, ``sdist = { ... }`` for the source.
    file = re.compile(r'(?:    |sdist = )\{ url = "[^"]*", hash = "([^"]*)"')
    kept = [line for line in lock.splitlines(keepends=True) if not (found := file.match(line)) or found[1] in reviewed]
    return "".join(kept)


def lock_refusals(lock: str, pins: dict[str, Pin]) -> list[str]:
    """Why ``uv.lock`` is not the reviewed set of packages. Empty when it is."""
    refusals, seen = [], set()
    for package in tomllib.loads(lock).get("package", []):
        name = package["name"]
        if name == PROJECT:
            continue
        seen.add(name)
        pin = pins.get(name)
        if pin is None:
            refusals.append(f"{name} is not in {LOCK}")
            continue
        if package["version"] != pin.version:
            refusals.append(f"{name} is {package['version']}, not the reviewed {pin.version}")
        if package.get("source") != {"registry": INDEX}:
            refusals.append(f"{name} does not come from {INDEX}")
        files = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        if not files:
            refusals.append(f"{name} names no file")
        if any(file.get("hash") not in pin.hashes for file in files):
            refusals.append(f"{name} names a file whose hash is not in {LOCK}")
    refusals += [f"{name} is missing" for name in sorted(set(pins) - seen)]
    return refusals


def source_files(root: Path) -> dict[str, bytes]:
    """The server's files, by their path in the archive."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "mcp"], capture_output=True, check=True)
    files = {}
    for path in listed.stdout.decode("utf-8").split("\0"):
        if _SOURCE.fullmatch(path) or path.startswith(_LICENCES):
            files[path.removeprefix("mcp/")] = (root / path).read_bytes()
    if "server.py" not in files:
        raise BuildError("mcp/server.py is not a tracked file")
    return files


def build(output_dir: Path, *, root: Path = ROOT, make_lock: Callable[[Path], str] = uv_lock) -> Path:
    """Write the extension into ``output_dir`` and return its path."""
    manifest_bytes = (root / MANIFEST).read_bytes()
    manifest = json.loads(manifest_bytes)
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if manifest["version"] != version:
        raise BuildError(f"{MANIFEST} has version {manifest['version']}, VERSION has {version}")

    pins = read_pins((root / LOCK).read_text(encoding="utf-8"))
    project = project_file(version, pins)
    with tempfile.TemporaryDirectory() as scratch:
        (Path(scratch) / "pyproject.toml").write_text(project, encoding="utf-8", newline="\n")
        lock = reviewed_files_only(make_lock(Path(scratch)), pins)
    if refusals := lock_refusals(lock, pins):
        raise BuildError("uv.lock is not the reviewed set of packages:\n  " + "\n  ".join(refusals))

    files = source_files(root) | {
        "manifest.json": manifest_bytes,
        "icon.png": (root / ICON).read_bytes(),
        "pyproject.toml": project.encode(),
        "uv.lock": lock.encode(),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / FILE_NAME
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in sorted(files.items()):
            # A fixed time and mode: the archive says nothing about when or where it was built.
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type, entry.create_system, entry.external_attr = zipfile.ZIP_DEFLATED, 3, 0o100644 << 16
            archive.writestr(entry, content)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    try:
        target = build(parser.parse_args().output_dir)
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
