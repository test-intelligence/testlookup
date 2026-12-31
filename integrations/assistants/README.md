# AI assistant integrations

Packaging and configuration for connecting AI assistants to the TestLookup [MCP server](../../mcp/README.md). Nothing here is a second server: each entry points an assistant at the same tools, and the assistant acts as the TestLookup user or API key it connects with.

| Folder | For | What it is |
|---|---|---|
| [plugin/](plugin/README.md) | Claude Code and Codex | A plugin: the MCP connection and three skills (triage a run, release readiness, flaky tests). Listed by the marketplace file at [.claude-plugin/marketplace.json](../../.claude-plugin/marketplace.json) |
| [codex/](codex/config.toml.example) | Codex | A `config.toml` entry for the Streamable HTTP endpoint, with a stdio alternative |
| [claude-desktop/](claude-desktop/manifest.json) | Claude Desktop | The manifest of the extension, which [scripts/release/claude_desktop_extension.py](../../scripts/release/claude_desktop_extension.py) packs with the server into one file; and [a config entry](claude-desktop/claude_desktop_config.example.json) that starts the server from a checkout. Both start read-only |
| [api/](api/README.md) | Your own code | Claude Messages API and OpenAI Responses API requests that call the server |

Start with [Connecting AI assistants](../../user-guide/assistant-connectors.md) for the steps, the credential to use and how to limit what an assistant can change. [Assistant connectors](../../docs/architecture/assistant-connectors.md) sets out the scope: which products can connect, through which interface, and what is not built.

## One-line connections

Claude Code, with the server on this machine:

```bash
claude mcp add --transport http testlookup http://localhost:8002/mcp --header "Authorization: Bearer $TESTLOOKUP_MCP_TOKEN"
```

Codex:

```bash
codex mcp add testlookup --url http://localhost:8002/mcp --bearer-token-env-var TESTLOOKUP_MCP_TOKEN
```

`TESTLOOKUP_MCP_TOKEN` holds a TestLookup API key with the `project:read` scope (the server needs `TESTLOOKUP_MCP_API_KEY_AUTH=true` to accept a key) or an access token, which lasts 30 minutes. The `claude` command stores the value it is given, so prefer the plugin, which asks for the credential and stores it as a secret.

## Tool sets

The server has 92 tools (69 read-only, 23 that write). By default it loads the `core` set only: 24 read-only tools. `TESTLOOKUP_MCP_TOOLSETS`, a setting of the server and not of the assistant, adds `triage`, `test-management` or `admin`, or `all` ([Toolsets](../../mcp/README.md#toolsets)). What each entry here needs:

| Entry | `TESTLOOKUP_MCP_TOOLSETS` on the server | Tools it names outside `core` |
|---|---|---|
| Plugin skill `testlookup-triage-run` | `core,triage`; add `admin` for the two agent tools | `triage`: `get_deep_findings`, `compare_ai_with_previous`, `get_run_timing`, `get_decision_trail`, `get_pipeline_status`, `get_investigation`, `trigger_ai_analysis`, `trigger_deep_analysis`, `start_investigation`, `refresh_intelligence`. `admin`: `invoke_agent`, `get_agent_invocation` |
| Plugin skill `testlookup-release-readiness` | `core,triage,admin` | `admin`: `get_release_gate`, `list_release_gate_policies`, `list_compliance_packs`, `verify_compliance_pack`. `triage`: `list_quarantine_requests`, `get_ai_analysis_summary` |
| Plugin skill `testlookup-flaky-tests` | `core,triage` | `triage`: `get_test_step_flips`, `get_execution_metrics`, `list_quarantine_requests`, `get_quarantine_stats`, `propose_quarantine`, `approve_quarantine`, `reject_quarantine`, `release_quarantine`, `promote_ready_quarantines`, `record_fix_outcome`, `correct_classification` |
| [api/](api/README.md) examples | `core,admin` | `admin`: `get_release_gate` |
| Claude Desktop extension | Its **Tool sets** field; `core` unless changed | None of its own. It hides `login`, `search` and `fetch` |
| [codex/](codex/config.toml.example) | Unset is enough to connect | Its commented `disabled_tools` line names `invoke_agent` (`admin`) and `create_share_link` (`triage`), which are only loaded with those sets |

## Keeping this in step with the server

[mcp/tests/test_assistant_packaging.py](../../mcp/tests/test_assistant_packaging.py) fails when a skill names a tool, prompt or argument the server no longer has, when an example sets a variable the server does not read, when the plugin's version differs from `VERSION`, or when an example key would trip the secret scanner.

[mcp/tests/test_claude_desktop_extension.py](../../mcp/tests/test_claude_desktop_extension.py) does the same for the extension: it builds the file, starts the server from it with the settings filled in, and checks that the build refuses a package [mcp/requirements-lock.txt](../../mcp/requirements-lock.txt) does not have.
