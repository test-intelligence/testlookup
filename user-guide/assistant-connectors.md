# Connecting AI assistants: Claude, ChatGPT and Codex

Connect an AI assistant to TestLookup so people can ask it about test runs, failures, flaky tests and release readiness, and have it carry out triage steps you allow. Every assistant connects through the [MCP server](../mcp/README.md), which acts as one TestLookup user or API key, so the assistant sees and changes only what that identity may.

The design, the interfaces and the list of what is not built are in [Assistant connectors](../docs/architecture/assistant-connectors.md). Worked triage recipes are in the [agent cookbook](agent-cookbook.md).

The steps inside Claude, ChatGPT and Codex follow each vendor's documentation as read on 24 December 2026. Their menus and names change; the TestLookup side of each step is described from the code.

## Choose a route

| Assistant | How it connects | Where the MCP server has to be reachable from |
|---|---|---|
| [Claude Code](#claude-code) | Plugin, or one command | Your machine |
| [Codex](#codex) | One command, or a config entry | Your machine |
| [Claude Desktop](#claude-desktop) | A config entry that starts the server on your machine | Nowhere: it runs locally |
| [Claude on the web, desktop and mobile](#claude-custom-connector) | A custom connector | The internet, over HTTPS |
| [Claude API](#claude-api-and-openai-api) and [OpenAI API](#claude-api-and-openai-api) | An MCP entry in the request | The internet, over HTTPS |
| [ChatGPT on the web](#chatgpt) | Not available yet | |

## Before you connect anything

### 1. Run the MCP server

| Deployment | What to do |
|---|---|
| Docker Compose | `docker compose up -d mcp`. The server listens on `http://localhost:8002/mcp`, on this machine only |
| From source | `pip install -r mcp/requirements.txt`, then `python mcp/server.py --transport http` |
| Kubernetes | The `mcp` deployment serves `/mcp` on port 8002, and the base's `testlookup-mcp-ingress` publishes it over TLS. Set that ingress's host name to yours |

An assistant that starts the server itself (Claude Desktop, or the stdio entries below) needs none of this.

### 2. Create a credential for the assistant

Use an API key that can only read, is limited to one project, and expires.

- **A shared assistant or a bot:** register an [AI agent identity](roles-and-permissions.md#ai-agents) under **Settings › AI agents › Agent identities** and create a key for it there. Its actions are recorded under its own name, and its key lasts at most 30 days.
- **Your own assistant:** create a key under **Settings › Account › My API keys** and choose the `project:read` scope. Add `project:write` only if the assistant should change things, and `ai` if it should start AI analysis.

A key with no scopes has its owner's full access. Do not give one to an assistant.

To let network clients present the key, set `TESTLOOKUP_MCP_API_KEY_AUTH=true` on the MCP server (in `.env` for Docker Compose) and restart it. Without the setting the server accepts only access tokens, which last 30 minutes. A server an assistant starts on your machine reads the key from `TESTLOOKUP_API_KEY` and needs no setting.

The examples below read the credential from an environment variable:

```bash
export TESTLOOKUP_MCP_TOKEN="qai_your_api_key_here"
```

### 3. Decide whether the assistant may change anything

| You want | Do this |
|---|---|
| Questions only | Give it a `project:read` key. The API refuses every write |
| A second lock | Start the MCP server with `TESTLOOKUP_MCP_READ_ONLY=true` |
| Some tools gone | List them in `TESTLOOKUP_MCP_DISABLED_TOOLS`, for example `invoke_agent,create_share_link` |
| Writes with a person in the loop | Give it `project:write`. Clients ask before a tool marked as a write, and decisions that belong to a QA lead still wait for approval in the TestLookup web app |

### 4. Check the server answers

```bash
curl -s http://localhost:8002/mcp \
  -H "Authorization: Bearer $TESTLOOKUP_MCP_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

The answer names the server (`"name":"TestLookup"`). `401` means the credential was refused; see [Troubleshooting](#troubleshooting).

## Claude Code

**With the plugin** (the MCP connection and three skills for triage, release readiness and flaky tests):

```text
/plugin install testlookup --marketplace test-intelligence/testlookup
```

Claude Code asks for the MCP URL and the credential and stores the credential as a secret. The [plugin's README](../integrations/assistants/plugin/README.md) has the details.

**Without the plugin**, add the server to a project in `.mcp.json`. Claude Code fills in the variable from your environment, so the key stays out of the file:

```json
{
  "mcpServers": {
    "testlookup": {
      "type": "http",
      "url": "http://localhost:8002/mcp",
      "headers": { "Authorization": "Bearer ${TESTLOOKUP_MCP_TOKEN}" }
    }
  }
}
```

Run `/mcp` in Claude Code to see the connection, then ask "Why did the latest run in my project fail?". Claude Code lists the server's prompts among its slash commands.

## Codex

```bash
codex mcp add testlookup --url http://localhost:8002/mcp --bearer-token-env-var TESTLOOKUP_MCP_TOKEN
```

Codex stores the variable's name and reads its value when it starts. [config.toml.example](../integrations/assistants/codex/config.toml.example) has the same entry with a longer tool timeout and approval before writes, and a stdio entry for when no server is running. Codex uses Streamable HTTP or stdio; it does not connect to `/sse`.

For the skills, install the plugin package:

```bash
codex plugin marketplace add test-intelligence/testlookup
codex plugin add testlookup@testlookup
```

## Claude Desktop

Claude Desktop starts the server on your machine. Copy [claude_desktop_config.example.json](../integrations/assistants/claude-desktop/claude_desktop_config.example.json) into its configuration file (**Settings › Developer › Edit Config**), set the path to `mcp/server.py`, the API address and the key, and restart Claude Desktop. Use the Python interpreter that has `mcp/requirements.txt` installed. The example starts read-only; remove `TESTLOOKUP_MCP_READ_ONLY` to allow the writes the key permits.

## Claude custom connector

A custom connector makes TestLookup available in Claude on the web, in the desktop app and on mobile. Anthropic's servers make the connection, so the MCP server has to be reachable from the internet:

1. Publish `/mcp` over HTTPS on port 443, behind your ingress or reverse proxy.
2. Set `TESTLOOKUP_MCP_ALLOWED_HOSTS` to the public host name (for example `testlookup-mcp.example.com`). The server refuses any other `Host` with `421`.
3. Set `TESTLOOKUP_MCP_API_KEY_AUTH=true`.
4. At your firewall, allow only the address ranges Anthropic publishes for its connector traffic.
5. In Claude, open **Settings › Connectors** and add a custom connector with the URL `https://testlookup-mcp.example.com/mcp`. For its sign-in choose the option that sends a fixed credential with each request, and give the API key. The server reads it from the `Authorization: Bearer` header.

This route was written from Anthropic's documentation and has not been tried against a live Claude account.

Everyone who uses that connector acts as the key's identity, so use an agent identity's read-only key. On Team and Enterprise plans an owner adds the connector for the organization.

## Claude API and OpenAI API

Both APIs can call a remote MCP server from a request, which is how you build your own bot or scheduled report. [The API examples](../integrations/assistants/api/README.md) show a Claude Messages API request and an OpenAI Responses API request that enable a short list of read tools. The server has to be reachable over public HTTPS, as for a custom connector. If it is not, the same page shows how to run the MCP client in your own process.

## ChatGPT

ChatGPT on the web cannot connect to TestLookup yet. For a custom MCP server ChatGPT offers sign-in with OAuth or no sign-in at all, and TestLookup's MCP server requires a credential and does not implement OAuth. Until it does:

- use **Codex**, which accepts a bearer credential, for work in a repository;
- use the **OpenAI API** route above for your own bot.

## What leaves your network

TestLookup sends nothing to an assistant by itself, and offline mode keeps TestLookup from calling out. A connected assistant calls in: the test names, errors, stack traces and analysis it reads are sent to the company that runs its model, under your agreement with them. Offline mode does not apply to that. See [Data and privacy](../DATA_AND_PRIVACY.md#what-can-leave-your-network-and-only-if-you-configure-it).

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| `401` with an API key | API-key sign-in is off, or the key is revoked, expired or has no `project:read` scope | Set `TESTLOOKUP_MCP_API_KEY_AUTH=true` and restart; check the key under **My API keys** |
| `401` with an access token after half an hour | Access tokens last 30 minutes | Use an API key, or sign in again |
| `421` | The request's `Host` is not allowed | Add the public host name to `TESTLOOKUP_MCP_ALLOWED_HOSTS` |
| A tool answers `HTTP 403` | The key's scope or project does not cover the request | Expected for a write with a read-only key. Otherwise check the key's project and scopes |
| A tool answers `code: read_only` | `TESTLOOKUP_MCP_READ_ONLY=true` | Unset it if the assistant should write |
| A tool answers with a review URL | The action belongs to a QA lead | Open the URL, approve in TestLookup, then let the assistant repeat the call |
| The client asks before every tool | It does not read the server's read-only hints, or its approval mode asks always | Change the client's approval setting; in Codex, `default_tools_approval_mode = "writes"` |
| Codex cannot connect to `/sse` | Codex does not use SSE | Use `/mcp` |
| `/health/ready` returns `503` | The MCP server cannot reach the TestLookup API | Check `TESTLOOKUP_API_URL` |
