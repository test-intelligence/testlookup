"""The README's set-up: a key first, one block per client, one name per setting (issue 990).

Before: the README's first example put a user name and a password in the
client's file, the credential a network client sends had two variable names
(``TESTLOOKUP_MCP_TOKEN`` in one block, ``TESTLOOKUP_ACCESS_TOKEN`` in the
next), and the server's own messages sent people to "Settings, Account, My API
keys" and "Settings > API Keys", which are not labels in the web app.

Held here:

* the set-up section starts with the key and names where it is created in the
  labels the web app shows (read from the app's navigation);
* each client has one block, no block holds a password or a user name, and the
  blocks agree with the ready-made examples under ``integrations/assistants``;
* each setting has one name; the old one is mentioned once, as also accepted;
* the server's own texts use the same labels.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import backend_errors  # noqa: E402
from config import Settings  # noqa: E402

README = (MCP_DIR / "README.md").read_text(encoding="utf-8")
NAVIGATION = (ROOT / "frontend" / "src" / "components" / "layout" / "settingsNav.ts").read_text(encoding="utf-8")
SETUP = README.split("## Client configuration\n", 1)[1].split("\n### Environment variables\n", 1)[0]
CLIENTS = ("Claude Desktop", "Claude Code", "Codex", "Cursor, VS Code and other clients that start the server", "SSE clients")


def _sections() -> dict[str, str]:
    parts = re.split(r"^### (.+)$", SETUP, flags=re.MULTILINE)
    return {parts[index]: parts[index + 1] for index in range(1, len(parts), 2)}


def _blocks(text: str) -> list[str]:
    return re.findall(r"```[a-z]*\n(.*?)```", text, flags=re.DOTALL)


def test_the_labels_are_the_ones_the_web_app_shows():
    for label in ("Account", "My API keys", "Project", "Streaming API keys", "AI", "AI agents"):
        assert f"label: '{label}'" in NAVIGATION, label
    admin = (ROOT / "frontend" / "src" / "components" / "layout" / "navConfig.ts").read_text(encoding="utf-8")
    assert "label: 'Admin'" in admin


def test_the_set_up_starts_with_the_key_and_says_where_it_is_created():
    before_the_clients = SETUP.split("\n### ", 1)[0]

    assert "**1. Create a key.**" in before_the_clients
    assert "open **Admin → Account → My API keys**" in before_the_clients
    assert "`project:read`" in before_the_clients and "expiry" in before_the_clients
    assert "**Admin → Project → Streaming API keys** does not work" in before_the_clients
    assert "cannot read" in before_the_clients


def test_no_guide_text_in_the_server_names_a_label_the_app_does_not_have():
    sources = [path for path in sorted(MCP_DIR.glob("*/*.py")) if path.parent.name != "tests"]
    assert len(sources) > 30
    for path in [MCP_DIR / "README.md", MCP_DIR / ".env.example", *sorted(MCP_DIR.glob("*.py")), *sources]:
        text = path.read_text(encoding="utf-8")
        for wrong in ("Settings > API Keys", "Settings, Account", "Settings › ", "Settings > ", "Settings → "):
            assert wrong not in text, f"{path.name}: {wrong!r}"


def test_the_servers_own_advice_names_the_same_place():
    advice = backend_errors._SIGN_IN[backend_errors.CONFIGURED_KEY]
    assert "under Admin → Account → My API keys" in advice and "Streaming API key cannot read" in advice


def test_each_client_has_one_block():
    sections = _sections()

    assert tuple(sections) == CLIENTS
    counts = {name: len(_blocks(text)) for name, text in sections.items()}
    # The clients that start the server themselves take the Claude Desktop block; they do not repeat it.
    assert counts == {"Claude Desktop": 1, "Claude Code": 1, "Codex": 1, CLIENTS[3]: 0, "SSE clients": 1}
    assert "take the Claude Desktop block" in sections[CLIENTS[3]]


def test_no_block_holds_a_user_name_or_a_password():
    for block in _blocks(SETUP):
        assert "PASSWORD" not in block and "USERNAME" not in block, block
    assert "TESTLOOKUP_PASSWORD" not in SETUP and "TESTLOOKUP_USERNAME" not in SETUP


def test_each_setting_has_one_name_and_the_old_one_is_only_also_accepted():
    blocks = "\n".join(_blocks(SETUP))

    assert "TESTLOOKUP_MCP_TOKEN" in blocks and "TESTLOOKUP_ACCESS_TOKEN" not in blocks
    assert README.count("TESTLOOKUP_ACCESS_TOKEN") == 1
    line = next(line for line in README.splitlines() if "TESTLOOKUP_ACCESS_TOKEN" in line)
    assert line.startswith("Also accepted: `TESTLOOKUP_ACCESS_TOKEN` in place of `TESTLOOKUP_MCP_TOKEN`.")
    # The variables a block sets for a server it starts are settings the server reads.
    started = json.loads(_blocks(_sections()["Claude Desktop"])[0])["mcpServers"]["testlookup"]["env"]
    assert set(started) <= {f"TESTLOOKUP_{name.upper()}" for name in Settings.model_fields}
    assert {"TESTLOOKUP_API_URL", "TESTLOOKUP_API_KEY"} <= set(started)


def test_the_blocks_agree_with_the_ready_made_examples():
    assistants = ROOT / "integrations" / "assistants"
    example = json.loads((assistants / "claude-desktop" / "claude_desktop_config.example.json").read_text(encoding="utf-8"))
    assert json.loads(_blocks(_sections()["Claude Desktop"])[0]) == example

    codex = (assistants / "codex" / "config.toml.example").read_text(encoding="utf-8")
    assert 'bearer_token_env_var = "TESTLOOKUP_MCP_TOKEN"' in codex
    assert "--bearer-token-env-var TESTLOOKUP_MCP_TOKEN" in _blocks(_sections()["Codex"])[0]


def test_the_set_up_says_that_the_web_address_works_and_how_to_switch_the_search_off():
    assert "the address you open TestLookup at works too" in SETUP
    assert "`TESTLOOKUP_MCP_FIND_API_ADDRESS=false` switches the search off" in SETUP
    assert "| `TESTLOOKUP_MCP_FIND_API_ADDRESS` | `true` |" in README
    assert "mcp_find_api_address" in Settings.model_fields


def test_the_readme_passes_the_repositorys_check_of_menu_paths():
    """``scripts/check_doc_menu_paths.py`` holds every ``**Admin → Group → Item**`` against the app's menus."""
    import subprocess

    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_doc_menu_paths.py"), "--list", str(MCP_DIR / "README.md")],
        capture_output=True, text=True, timeout=60, cwd=str(ROOT),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    for path in ("Admin → Account → My API keys", "Admin → Project → Streaming API keys", "Admin → AI → AI agents"):
        assert path in done.stdout, path
