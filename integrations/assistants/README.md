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

## Keeping this in step with the server

[mcp/tests/test_assistant_packaging.py](../../mcp/tests/test_assistant_packaging.py) fails when a skill names a tool, prompt or argument the server no longer has, when an example sets a variable the server does not read, when the plugin's version differs from `VERSION`, or when an example key would trip the secret scanner.

[mcp/tests/test_claude_desktop_extension.py](../../mcp/tests/test_claude_desktop_extension.py) does the same for the extension: it builds the file, starts the server from it with the settings filled in, and checks that the build refuses a package [mcp/requirements-lock.txt](../../mcp/requirements-lock.txt) does not have.
