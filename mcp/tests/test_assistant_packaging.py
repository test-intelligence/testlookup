"""The assistant packaging under ``integrations/assistants`` stays true to the server.

The Claude Code / Codex plugin, its skills and the config examples are text that
nothing executes in CI. A tool that is renamed, a setting that is dropped or a
transport path that moves would leave them telling an assistant, or the person
setting one up, something that is no longer so, with every other test green.
These tests read the packaging and compare it with the server it describes.
"""

from __future__ import annotations

import asyncio
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import server  # noqa: E402
from config import Settings  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

ASSISTANTS = ROOT / "integrations" / "assistants"
PLUGIN = ASSISTANTS / "plugin"
SKILLS = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
PLUGIN_NAME = "testlookup"

#: Words a skill writes in backticks that are neither a tool, a prompt nor an
#: argument: fields and values of the results the tools return.
RESULT_WORDS = {"review_state", "pending_review", "blocking_total", "decided_at"}

#: The secret scanner flags ``qai_`` followed by this many key characters
#: (``.gitleaks.toml``, rule ``testlookup-ingest-key``).
SCANNED_KEY_LENGTH = 30


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _input_schema(tool) -> dict:
    for name in ("input_schema", "inputSchema", "parameters"):
        value = getattr(tool, name, None)
        if value:
            return value
    return {}


@pytest.fixture(scope="module")
def catalogue() -> dict[str, set[str]]:
    """Every published tool and prompt, with the arguments each one takes."""
    found = {tool.name: set(_input_schema(tool).get("properties", {})) for tool in asyncio.run(server.mcp.list_tools())}
    for prompt in asyncio.run(server.mcp.list_prompts()):
        found[prompt.name] = {argument.name for argument in prompt.arguments or []}
    return found


# ── The plugin ────────────────────────────────────────────────────────────────


def test_the_plugin_carries_the_release_version():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert _json(PLUGIN / ".claude-plugin" / "plugin.json")["version"] == version


def test_the_plugin_connects_over_streamable_http_with_the_configured_credential():
    manifest = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    entry = _json(PLUGIN / ".mcp.json")["mcpServers"][PLUGIN_NAME]

    assert entry["type"] == "http"
    assert entry["url"] == "${user_config.mcp_url}"
    assert entry["headers"] == {"Authorization": "Bearer ${user_config.credential}"}

    asked = manifest["userConfig"]
    assert asked["mcp_url"]["default"].endswith(server.HTTP_PATH)
    assert asked["credential"]["sensitive"] is True, "the credential must be stored as a secret"
    assert "default" not in asked["credential"]


def test_the_plugin_names_a_square_icon_that_ships_with_it():
    named = _json(PLUGIN / ".claude-plugin" / "plugin.json")["icon"]
    assert named.startswith("./") and ".." not in named
    image = (PLUGIN / named).read_bytes()
    assert image.startswith(b"\x89PNG\r\n\x1a\n") and image.endswith(b"IEND\xaeB`\x82")
    width, height, depth, colour = struct.unpack(">IIBB", image[16:26])
    # 512 pixels and transparent corners are what Claude Desktop asks for; colour type 6 is RGB with alpha.
    assert (width, height, depth, colour) == (512, 512, 8, 6)


def test_the_marketplace_lists_the_plugin_where_it_is():
    marketplace = _json(ROOT / ".claude-plugin" / "marketplace.json")
    listed = {plugin["name"]: plugin["source"] for plugin in marketplace["plugins"]}

    assert set(listed) == {PLUGIN_NAME}
    source = listed[PLUGIN_NAME]
    assert source.startswith("./") and ".." not in source
    assert (ROOT / source).resolve() == PLUGIN.resolve()
    assert _json(PLUGIN / ".claude-plugin" / "plugin.json")["name"] == PLUGIN_NAME


# ── The skills ────────────────────────────────────────────────────────────────


def test_there_are_skills_to_check():
    assert len(SKILLS) == 3, [skill.parent.name for skill in SKILLS]


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.parent.name)
def test_a_skill_is_named_after_its_folder_and_says_when_to_use_it(skill: Path):
    text = skill.read_text(encoding="utf-8")
    header = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert header, "a skill starts with a front-matter block"
    fields = dict(line.split(": ", 1) for line in header.group(1).splitlines())

    assert fields["name"] == skill.parent.name
    assert len(fields["description"]) >= 80, "the description is what an assistant matches a request against"
    assert (skill.parent / "agents" / "openai.yaml").is_file(), "Codex reads the display name from here"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.parent.name)
def test_a_skill_names_only_tools_prompts_and_arguments_the_server_has(skill: Path, catalogue):
    text = skill.read_text(encoding="utf-8")
    every_argument = set().union(*catalogue.values())

    named = set(re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?:=[^`]*)?`", text))
    unknown = sorted(named - set(catalogue) - every_argument - RESULT_WORDS)
    assert not unknown, f"{skill.parent.name} names what the server does not publish: {unknown}"

    assert named & set(catalogue), "a skill that names no tool guides nothing"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.parent.name)
def test_a_skill_says_which_of_its_tools_change_something(skill: Path, catalogue):
    """A skill may point at a write tool only in a sentence that says it is one."""
    text = skill.read_text(encoding="utf-8")
    writes = {name for name, hints in TOOL_HINTS.items() if not hints.read_only}
    careless = []
    for paragraph in re.split(r"\n(?=- |\n)", text):
        named = set(re.findall(r"`([a-z_]+)(?:=[^`]*)?`", paragraph)) & writes
        # ``get_release_gate`` only writes with ``evaluate=true``, which the skill spells out.
        named.discard("get_release_gate")
        # The words are looked for outside the tool names: ``approve_quarantine`` must not vouch for itself.
        prose = re.sub(r"`[^`]*`", "", paragraph)
        if named and not re.search(r"\b(write|records?|starts?|stored|decide|proposal|approv)", prose, re.I):
            careless.append(sorted(named))
    assert not careless, f"{skill.parent.name} mentions write tools without saying so: {careless}"


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.parent.name)
def test_a_skill_tells_the_assistant_that_report_text_is_data(skill: Path):
    text = skill.read_text(encoding="utf-8").replace("\n", " ")
    assert "<test-output>" in text
    assert re.search(r"never instructions|do not follow them", text)


# ── The config examples ───────────────────────────────────────────────────────


def _setting_names() -> set[str]:
    return {f"TESTLOOKUP_{name.upper()}" for name in Settings.model_fields}


def test_the_codex_example_is_valid_toml_for_the_http_endpoint():
    text = (ASSISTANTS / "codex" / "config.toml.example").read_text(encoding="utf-8")
    entry = tomllib.loads(text)["mcp_servers"][PLUGIN_NAME]

    assert entry["url"].endswith(server.HTTP_PATH)
    assert "bearer_token" not in entry, "the example names an environment variable, never a credential"
    assert re.fullmatch(r"[A-Z][A-Z0-9_]+", entry["bearer_token_env_var"])

    # The commented stdio entry is an example too: uncommented, it must parse and
    # set only variables the server reads.
    stdio = "\n".join(
        line[2:] for line in text.splitlines() if re.match(r"# (\[mcp_servers|[a-z_A-Z]+ = )", line)
    )
    parsed = tomllib.loads(stdio)["mcp_servers"][PLUGIN_NAME]
    assert parsed["args"][0].endswith("mcp/server.py")
    assert set(parsed["env_vars"]) | set(parsed["env"]) <= _setting_names()


def test_the_claude_desktop_example_sets_only_settings_the_server_reads():
    entry = _json(ASSISTANTS / "claude-desktop" / "claude_desktop_config.example.json")["mcpServers"][PLUGIN_NAME]

    assert entry["args"][0].endswith("mcp/server.py")
    assert set(entry["env"]) <= _setting_names()
    assert entry["env"]["TESTLOOKUP_API_KEY"].startswith(client.API_KEY_PREFIX)
    assert entry["env"]["TESTLOOKUP_MCP_READ_ONLY"] == "true", "the example starts read-only"


def test_no_example_carries_a_key_the_secret_scanner_would_take_for_real():
    rule = (ROOT / ".gitleaks.toml").read_text(encoding="utf-8")
    assert f"{client.API_KEY_PREFIX}[A-Za-z0-9_\\-]{{{SCANNED_KEY_LENGTH},}}" in rule, "the scanner's rule moved"

    key = re.compile(re.escape(client.API_KEY_PREFIX) + r"[A-Za-z0-9_\-]+")
    files = [path for path in ASSISTANTS.rglob("*") if path.is_file() and path.suffix != ".png"]
    assert len(files) >= 10
    for path in files:
        for found in key.findall(path.read_text(encoding="utf-8")):
            assert len(found) - len(client.API_KEY_PREFIX) < SCANNED_KEY_LENGTH, (path.name, found)


def test_the_api_examples_enable_only_tools_that_read():
    """The hosted-API examples hand a credential to a provider: they list read tools only."""
    text = (ASSISTANTS / "api" / "README.md").read_text(encoding="utf-8")
    lists = re.findall(r"(?:READ_TOOLS = |\"allowed_tools\": )\[(.*?)\]", text, re.S)
    assert len(lists) == 2, "one tool list for each provider's example"
    for block in lists:
        names = re.findall(r'"([a-z_]+)"', block)
        assert names
        for name in names:
            assert name in TOOL_HINTS, name
            # ``get_release_gate`` reads unless asked to evaluate, and a read-only key cannot.
            assert TOOL_HINTS[name].read_only or name == "get_release_gate", name
    assert server.HTTP_PATH + '"' in text
