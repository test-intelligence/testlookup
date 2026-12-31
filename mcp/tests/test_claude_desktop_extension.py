"""The Claude Desktop extension: its manifest, and the file the release builds from it.

Claude Desktop fills the manifest's placeholders with what the person typed and
starts the server from the unpacked file. Nothing else in CI does either, so a
setting that is renamed, a module that is left out or a package that is not the
reviewed one would first be noticed by somebody whose extension does not start.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

from config import Settings  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "claude_desktop_extension", ROOT / "scripts" / "release" / "claude_desktop_extension.py"
)
extension = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(extension)

MANIFEST = json.loads((ROOT / extension.MANIFEST).read_text(encoding="utf-8"))
PINS = extension.read_pins((ROOT / extension.LOCK).read_text(encoding="utf-8"))
HIDDEN = {"login", "search", "fetch"}


def _fill(text: str, folder: Path, values: dict) -> str:
    """What Claude Desktop puts for each placeholder; one it has no value for stays as it is."""
    known = {"__dirname": str(folder)}
    known |= {f"user_config.{name}": field["default"] for name, field in MANIFEST["user_config"].items() if "default" in field}
    known |= {f"user_config.{name}": value for name, value in values.items()}
    for name, value in known.items():
        text = text.replace("${%s}" % name, str(value).lower() if isinstance(value, bool) else str(value))
    return text


def _environment(folder: Path, values: dict) -> dict[str, str]:
    return {name: _fill(value, folder, values) for name, value in MANIFEST["server"]["mcp_config"]["env"].items()}


def _wheel(name: str, digest: str) -> str:
    return f'    {{ url = "https://files.pythonhosted.org/{name}.whl", hash = "{digest}", size = 1 }},\n'


def _lock(pins=PINS, **changes) -> str:
    """A ``uv.lock`` for ``pins``, laid out as uv does; ``changes`` overrides fields of the ``httpx`` entry."""
    text = 'version = 1\n\n[[package]]\nname = "testlookup-mcp"\nversion = "0"\nsource = { virtual = "." }\n'
    for name, pin in pins.items():
        entry = {"version": pin.version, "registry": extension.INDEX, "hash": sorted(pin.hashes)[0]}
        entry |= changes if name == "httpx" else {}
        text += (
            f'\n[[package]]\nname = "{name}"\nversion = "{entry["version"]}"\nsource = {{ registry = "{entry["registry"]}" }}\n'
            f"wheels = [\n{_wheel(name, entry['hash'])}]\n"
        )
    return text


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return extension.build(tmp_path_factory.mktemp("dist"), make_lock=lambda _project: _lock())


@pytest.fixture(scope="module")
def installed(built, tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("installed")
    with zipfile.ZipFile(built) as archive:
        archive.extractall(folder)
    return folder


# ── The manifest ──────────────────────────────────────────────────────────────


def test_the_extension_carries_the_release_version():
    assert MANIFEST["version"] == (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_every_setting_has_a_value_when_the_server_starts():
    """Claude Desktop leaves the placeholder of an optional, empty setting in the text it passes on."""
    for name, field in MANIFEST["user_config"].items():
        assert field.get("required") or "default" in field, name
    used = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(MANIFEST["server"])))
    assert used == set(MANIFEST["user_config"]), "each setting is used, and each one used is asked for"


def test_the_key_is_stored_as_a_secret_and_never_put_on_the_command_line():
    key = MANIFEST["user_config"]["api_key"]
    assert key["sensitive"] is True and key["required"] is True and "default" not in key
    assert "user_config" not in " ".join(MANIFEST["server"]["mcp_config"]["args"])


@pytest.mark.parametrize("read_only", [True, False])
def test_the_server_reads_the_settings_as_they_were_entered(monkeypatch, tmp_path, read_only):
    values = {"address": "https://testlookup.example.com", "api_key": "qai_example"}
    # Left alone, the box is ticked.
    values |= {} if read_only else {"read_only": False}
    environment = _environment(tmp_path, values)
    assert set(environment) <= {f"TESTLOOKUP_{name.upper()}" for name in Settings.model_fields}

    for name in [name for name in os.environ if name.startswith("TESTLOOKUP_")]:
        monkeypatch.delenv(name)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.api_url == values["address"] and settings.api_key == values["api_key"]
    assert settings.mcp_read_only is read_only


def test_the_hidden_tools_are_the_ones_that_have_no_use_here():
    hidden = set(MANIFEST["server"]["mcp_config"]["env"]["TESTLOOKUP_MCP_DISABLED_TOOLS"].split(","))
    assert hidden == HIDDEN and hidden <= set(TOOL_HINTS)


# ── The file ──────────────────────────────────────────────────────────────────


def test_the_file_holds_the_server_and_nothing_of_the_checkout(built):
    with zipfile.ZipFile(built) as archive:
        names = set(archive.namelist())
        assert archive.read("icon.png") == (ROOT / extension.ICON).read_bytes()
        assert json.loads(archive.read("manifest.json")) == MANIFEST

    source = {path.relative_to(MCP_DIR).as_posix() for path in MCP_DIR.glob("*.py")}
    for package in ("tools", "prompts", "resources"):
        source |= {path.relative_to(MCP_DIR).as_posix() for path in (MCP_DIR / package).glob("*.py")}
    licences = {"licenses/LICENSE", "licenses/NOTICE", "licenses/THIRD_PARTY_NOTICES.md"}
    assert names == source | licences | {"manifest.json", "icon.png", "pyproject.toml", "uv.lock"}


def test_an_untracked_file_does_not_get_in(tmp_path, monkeypatch):
    """A developer's ``mcp/.env`` holds a password; ``git ls-files`` never names it."""
    listed = b"mcp/server.py\0mcp/.env\0mcp/.env.example\0mcp/tests/test_a.py\0mcp/tools/runs.py\0mcp/Dockerfile\0"
    monkeypatch.setattr(extension.subprocess, "run", lambda *_, **__: type("Done", (), {"stdout": listed}))
    for name in ("mcp/server.py", "mcp/.env", "mcp/.env.example", "mcp/tests/test_a.py", "mcp/tools/runs.py", "mcp/Dockerfile"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert set(extension.source_files(tmp_path)) == {"server.py", "tools/runs.py"}


def test_the_same_commit_gives_the_same_bytes(built, tmp_path):
    again = extension.build(tmp_path, make_lock=lambda _project: _lock())
    assert again.read_bytes() == built.read_bytes()
    assert again.name == "testlookup-claude-desktop.mcpb", "the name the user guide gives"


def test_the_project_pins_every_reviewed_package(installed):
    project = extension.tomllib.loads((installed / "pyproject.toml").read_text(encoding="utf-8"))
    assert sorted(project["project"]["dependencies"]) == sorted(pin.requirement() for pin in PINS.values())
    assert f"pywin32=={PINS['pywin32'].version} ; sys_platform == 'win32'" in project["project"]["dependencies"]
    assert project["tool"]["uv"]["package"] is False


# ── The packages ──────────────────────────────────────────────────────────────


def test_a_lock_of_the_reviewed_packages_is_accepted():
    assert extension.lock_refusals(_lock(), PINS) == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"version": "9.9.9"}, "httpx is 9.9.9, not the reviewed"),
        ({"registry": "https://pypi.example.com/simple"}, "httpx does not come from https://pypi.org/simple"),
        ({"hash": "sha256:" + "0" * 64}, "httpx names no file"),
    ],
)
def test_a_lock_that_is_not_the_reviewed_packages_stops_the_build(tmp_path, changes, reason):
    with pytest.raises(extension.BuildError, match=re.escape(reason)):
        extension.build(tmp_path, make_lock=lambda _project: _lock(**changes))
    assert not list(tmp_path.iterdir()), "nothing is written"


def test_a_missing_and_an_extra_package_stop_the_build():
    fewer = {name: pin for name, pin in PINS.items() if name != "httpx"}
    assert extension.lock_refusals(_lock(fewer), PINS) == ["httpx is missing"]
    assert extension.lock_refusals(_lock(), fewer) == [f"httpx is not in {extension.LOCK}"]


def test_a_file_added_after_the_review_is_left_out_and_does_not_stop_the_build(built, tmp_path):
    """PyPI takes new files for a version it already has. The tag is made by then, so the lock cannot follow."""
    reviewed = _wheel("httpx", sorted(PINS["httpx"].hashes)[0])
    added = _wheel("httpx-new", "sha256:" + "0" * 64)
    source = added.replace("    {", "sdist = {").replace("},\n", "}\n")
    lock = _lock().replace("wheels = [\n" + reviewed, source + "wheels = [\n" + reviewed + added)
    assert lock.count("httpx-new") == 2
    assert extension.lock_refusals(lock, PINS) == [f"httpx names a file whose hash is not in {extension.LOCK}"]
    assert extension.build(tmp_path, make_lock=lambda _project: lock).read_bytes() == built.read_bytes()


def test_a_lock_without_hashes_is_not_built_from():
    with pytest.raises(extension.BuildError, match="no hashed pins to build from: httpx"):
        extension.read_pins("httpx==0.29.0\nanyio==4.16.0 \\\n    --hash=sha256:" + "0" * 64)


# ── Starting it ───────────────────────────────────────────────────────────────


def test_the_unpacked_extension_starts_read_only_and_answers_with_the_key(installed, tmp_path):
    seen: list[tuple[str, str, str | None]] = []

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.command, self.path, self.headers.get("X-API-Key")))
            body = json.dumps([{"id": "11111111-1111-4111-8111-111111111111", "name": "Checkout", "slug": "checkout"}]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET  # noqa: N815

        def log_message(self, *_):
            pass

    api = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=api.serve_forever, daemon=True).start()

    # ``uv run`` needs the network the first time, so the test's own interpreter stands in for it. What is
    # checked is everything after: the arguments that remain, the settings, and that no module is missing.
    command = [_fill(argument, installed, {}) for argument in MANIFEST["server"]["mcp_config"]["args"]]
    assert command[:-1] == ["run", "--frozen", "--directory", str(installed)]
    inherited = {name: value for name, value in os.environ.items() if not name.startswith(("TESTLOOKUP_", "PYTHONPATH"))}
    values = {"address": f"http://127.0.0.1:{api.server_port}", "api_key": "qai_example"}
    parameters = StdioServerParameters(
        command=sys.executable, args=["-B", command[-1]], cwd=str(installed), env=inherited | _environment(installed, values)
    )

    async def use():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            projects = (await session.call_tool("list_projects", {})).content[0].text
            change = (await session.call_tool("create_project", {"name": "Nope", "slug": "nope"})).content[0].text
            me = (await session.call_tool("whoami", {})).content[0].text
            return names, projects, change, me

    try:
        names, projects, change, me = asyncio.run(asyncio.wait_for(use(), 60))
    finally:
        api.shutdown()
        api.server_close()

    # Issue 989: the manifest sets no TESTLOOKUP_MCP_TOOLSETS, so the extension offers the default set, `core`
    # (24 read tools), less the tools it hides. It used to offer every tool of the server less those.
    import toolsets

    assert names == set(toolsets.TOOLSETS[toolsets.CORE]) - HIDDEN
    assert len(names) <= 25 and all(TOOL_HINTS[name].annotations().read_only_hint for name in names)
    assert "Checkout" in projects
    # A write tool is in no set the extension loads, so the call is answered with the setting that would load
    # it. (That read-only mode refuses a write of a loaded set before it is sent: tests/test_mcp_toolsets.py.)
    assert "`admin` toolset" in change and "TESTLOOKUP_MCP_TOOLSETS=core,admin" in change
    assert "**Read-only mode:** on." in me and "`login`" in me
    assert seen and {(method, key) for method, _, key in seen} == {("GET", "qai_example")}, "no write left the machine"
