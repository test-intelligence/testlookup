# TestLookup plugin for Claude Code and Codex

Ask an assistant about the test runs, failures, flaky tests and release decisions stored in your own TestLookup workspace. The plugin connects the assistant to the TestLookup MCP server you run and adds three skills that tell it how to use the server well.

| Skill | Use it for |
|---|---|
| `testlookup-triage-run` | Why a run failed, what is new since the previous run, which failures share a cause |
| `testlookup-release-readiness` | The stored release-gate verdict, its blockers and the evidence behind it |
| `testlookup-flaky-tests` | The flakiest tests, the unstable step in one test, the quarantine queue |

The server publishes its own tools and prompts as well; the [MCP server guide](../../../mcp/README.md) lists them.

## Before you install

1. Run TestLookup and its MCP server with the Streamable HTTP transport. The Docker Compose stack does this on `http://localhost:8002/mcp`; from source it is `python mcp/server.py --transport http`.
2. Choose the credential the assistant signs in with:
   - **An API key (recommended).** Set `TESTLOOKUP_MCP_API_KEY_AUTH=true` on the MCP server, then create a key under **Settings › API Keys** with the `project:read` scope, bound to one project and with an expiry. Add `project:write` only if the assistant should change things.
   - **An access token.** Works without the setting, and lasts 30 minutes.

## Install in Claude Code

```text
/plugin install testlookup --marketplace test-intelligence/testlookup
```

On Claude Code older than 2.1.275, add the marketplace first:

```text
/plugin marketplace add test-intelligence/testlookup
/plugin install testlookup@testlookup
```

Claude Code asks for two values: the MCP URL (the default is the local stack) and the credential, which it stores as a secret. Check the connection with `/mcp`, then try "Why did the latest run in my project fail?".

## Install in Codex

```bash
codex plugin marketplace add test-intelligence/testlookup
codex plugin add testlookup@testlookup
```

Codex installs the three skills from this package. Add the MCP server yourself, because the server entry in this package is filled in from Claude Code's install prompts:

```bash
export TESTLOOKUP_MCP_TOKEN="<your TestLookup API key or access token>"
codex mcp add testlookup --url http://localhost:8002/mcp --bearer-token-env-var TESTLOOKUP_MCP_TOKEN
```

[codex/config.toml.example](../codex/config.toml.example) shows the same entry with timeouts and write approval.

## What the assistant can change

Most tools only read. The ones that start analysis, propose or decide a quarantine, correct a classification or change a setting are marked as writes, so a client can ask before it runs one. Decisions that belong to a QA lead also stop for a review in the TestLookup web app. To rule writes out entirely, give the assistant a `project:read` key or start the server with `TESTLOOKUP_MCP_READ_ONLY=true`.

## Privacy

TestLookup is self-hosted and sends nothing to its maintainers. Once an assistant is connected, the test names, errors, stack traces and analysis it asks for are sent to that assistant's provider, under your agreement with them. See [Data and privacy](../../../DATA_AND_PRIVACY.md).

## More

The [assistant connectors guide](../../../user-guide/assistant-connectors.md) covers Claude on the web and desktop, the Claude API, ChatGPT and the OpenAI API.
