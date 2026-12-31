# TestLookup plugin for Claude Code and Codex

Ask an assistant about the test runs, failures, flaky tests and release decisions stored in your own TestLookup workspace. The plugin connects the assistant to the TestLookup MCP server you run and adds three skills that tell it how to use the server well.

| Skill | Use it for |
|---|---|
| `testlookup-triage-run` | Why a run failed, what is new since the previous run, which failures share a cause |
| `testlookup-release-readiness` | The stored release-gate verdict, its blockers and the evidence behind it |
| `testlookup-flaky-tests` | The flakiest tests, the unstable step in one test, the quarantine queue |

The server publishes its own tools and prompts as well; the [MCP server guide](../../../mcp/README.md) lists them.

## Tool sets the skills need

The MCP server loads only its `core` tool set by default: 24 tools that read. The skills also use tools of the `triage` and `admin` sets, so start the server with `TESTLOOKUP_MCP_TOOLSETS=core,triage,admin` to use all three skills in full (for the Docker Compose stack, put the line in `.env` and run `docker compose up -d mcp`). A skill whose sets are not loaded still works as far as its `core` tools go; the assistant is told which set a missing tool is in.

| Skill | `TESTLOOKUP_MCP_TOOLSETS` | Tools it uses outside `core` |
|---|---|---|
| `testlookup-triage-run` | `core,triage`; add `admin` for the two agent tools | `triage`: `get_deep_findings`, `compare_ai_with_previous`, `get_run_timing`, `get_decision_trail`, `get_pipeline_status`, `get_investigation`, `trigger_ai_analysis`, `trigger_deep_analysis`, `start_investigation`, `refresh_intelligence`. `admin`: `invoke_agent`, `get_agent_invocation` |
| `testlookup-release-readiness` | `core,triage,admin` | `admin`: `get_release_gate`, `list_release_gate_policies`, `list_compliance_packs`, `verify_compliance_pack`. `triage`: `list_quarantine_requests`, `get_ai_analysis_summary` |
| `testlookup-flaky-tests` | `core,triage` | `triage`: `get_test_step_flips`, `get_execution_metrics`, `list_quarantine_requests`, `get_quarantine_stats`, `propose_quarantine`, `approve_quarantine`, `reject_quarantine`, `release_quarantine`, `promote_ready_quarantines`, `record_fix_outcome`, `correct_classification` |

Each skill's own file lists every tool it uses, by set. [Toolsets](../../../mcp/README.md#toolsets) in the MCP server guide describes the sets.

## Before you install

1. Run TestLookup and its MCP server with the Streamable HTTP transport. The Docker Compose stack does this on `http://localhost:8002/mcp`; from source it is `python mcp/server.py --transport http`.
2. Choose the credential the assistant signs in with:
   - **An API key (recommended).** Set `TESTLOOKUP_MCP_API_KEY_AUTH=true` on the MCP server, then create a key under **Admin → Account → My API keys** with the `project:read` scope, bound to one project and with an expiry. Add `project:write` only if the assistant should change things.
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
