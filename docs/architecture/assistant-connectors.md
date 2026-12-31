# Assistant connectors: Claude, ChatGPT and Codex

[Documentation home](../README.md) · [Integration map](integrations.md) · [MCP server](../../mcp/README.md) · [Set-up guide](../../user-guide/assistant-connectors.md)

This page sets the scope of TestLookup's integrations with AI assistants: which assistant products can connect, through which interface, as which identity, what they can read and change, and what is not built yet. The set-up steps are in the [assistant connectors guide](../../user-guide/assistant-connectors.md).

Statements about Anthropic's and OpenAI's products are taken from their public documentation as read on 2026-12-24. Those products change often, so check the vendor's page before you depend on one of them. Everything about TestLookup links to the code that does it.

## Summary

- **One integration surface.** Every assistant reaches TestLookup through the [MCP server](../../mcp/server.py), which turns each tool call into a REST call made as a TestLookup user or API key. The REST API stays the system of record and keeps every role, project and scope check. There is no second connector code path to keep in step.
- **Three transports.** stdio for an assistant that starts the server on the same machine; Streamable HTTP at `/mcp` for hosted assistants and API connectors; the older SSE transport at `/sse` for clients that still use it.
- **Three credentials.** A TestLookup access token (a person's sign-in, 30 minutes), a TestLookup API key (long-lived, scoped, limited to one project), or an OAuth token that a person gives an assistant by signing in and approving it. Network callers may use the last two only when the operator turns them on.
- **Built for:** Claude Code, Claude Desktop, Claude custom connectors, the Claude API, Codex and the OpenAI API; and, with OAuth sign-in turned on, ChatGPT on the web and per-person sign-in on a Claude custom connector.
- **Tried from both vendors' websites, for reading.** On 2026-12-30 Claude and ChatGPT each signed in with OAuth and called read tools. Writes, a renewal and a disconnect were not tried from either product. See [How this was checked](#how-this-was-checked).
- **Not listed** in either vendor's public directory. See [What is not built](#what-is-not-built).

```text
 Claude Code · Codex · Claude Desktop        Claude (web, desktop, mobile) · Claude API · OpenAI API
          │ stdio, or HTTP on your network                 │ HTTPS from the vendor's cloud
          ▼                                                ▼
 ┌──────────────────────── TestLookup MCP server (mcp/) ────────────────────────┐
 │  stdio            POST /mcp (Streamable HTTP)         /sse (older clients)   │
 │  tools · prompts · resources · read-only mode · write approval · marking     │
 └───────────────────────────────────┬──────────────────────────────────────────┘
                                     │ REST, as the caller: Authorization: Bearer <token>, or X-API-Key
                                     ▼
                     TestLookup API (/api/v1) → PostgreSQL · MongoDB · Redis · MinIO
```

## What an assistant can work with

The server publishes tools, prompts and resources. The [tool catalogue snapshot](../../mcp/tests/snapshots/tool_catalogue.json) is the exact list; the areas are:

| Area | Reads | Changes (each marked as a write) |
|---|---|---|
| Projects and runs | Projects, runs, test cases, steps, timing, search across tests, runs, suites, defects and releases, and `search` and `fetch` in [the shape ChatGPT's research features read](../../mcp/README.md#search-and-fetch-for-chatgpt) | Create a project |
| Failure analysis | Run intelligence, run summary, failure clusters, root-cause findings, AI history and version diffs, comparison with the previous run, the decision trail | Start AI analysis, deep analysis or an investigation; refresh run intelligence |
| Flaky tests | Flakiness leaderboard, step flips across runs, execution metrics, quarantine queue and statistics | Propose, approve, reject or release a quarantine; promote recovered tests |
| Release readiness | Stored release-gate verdict, project and run readiness, gate policies, dashboard metrics and trends | Record a new gate evaluation; create a share link |
| Defects and ownership | Defects, defect previews, assignment options, ownership rules, pending reviews | Assign a failure; correct an AI classification; record a fix outcome |
| Governance | Activity ledger, agent actions, feature flags, saved views, digest subscriptions, compliance packs and their verification | Generate a compliance pack; set a notification policy |
| Agents and cost | Agent catalogue and invocations, LLM usage and quota | Invoke an agent |

Seven prompts package whole workflows (failure investigation, release readiness report, weekly digest, flakiness investigation, defect triage, suite health, fixing one flaky test); their text is pinned in [prompts/templates.py](../../mcp/prompts/templates.py). Resources expose the same data by address (`testlookup://projects/{project_id}/flaky-tests`, `testlookup://runs/{run_id}/failures` and others).

Not every client uses all three. Hosted API connectors call tools only, so anything an assistant needs there has to be a tool; the plugin's skills carry the workflow guidance for clients that do not show prompts.

## Interfaces

| Interface | Address | Credential | Used by | Code |
|---|---|---|---|---|
| MCP over stdio | `python mcp/server.py` | `TESTLOOKUP_API_KEY`, or `TESTLOOKUP_USERNAME` and `TESTLOOKUP_PASSWORD` | Claude Desktop, Claude Code, Codex, Cursor, VS Code | [server.py](../../mcp/server.py), [client.py](../../mcp/client.py) |
| MCP over Streamable HTTP | `POST /mcp` on port 8002; stateless, JSON responses | `Authorization: Bearer <access token, API key or OAuth token>` on every request | Claude custom connectors, Claude Code, Codex, ChatGPT, Claude API, OpenAI API | `http_app` in [server.py](../../mcp/server.py) |
| MCP over SSE | `GET /sse` and `POST /messages/` on the same port | The same header | Older MCP clients | `http_app` and `sse_app` in [server.py](../../mcp/server.py) |
| Protected-resource metadata | `GET /.well-known/oauth-protected-resource/mcp` on the same port, with OAuth on | None | A client that has to find the sign-in | `build_auth_settings` in [token_verifier.py](../../mcp/token_verifier.py) |
| Authorization server | `GET /.well-known/oauth-authorization-server` on the web address, `/api/v1/oauth/*`, and the page `/oauth/authorize`, with OAuth on | See [OAuth sign-in](mcp-oauth-design.md#endpoints) | The client and the person's browser | [routers/oauth.py](../../backend/app/routers/oauth.py) |
| Health | `GET /health/live`, `GET /health/ready` | None | Load balancers, Kubernetes probes | [server.py](../../mcp/server.py) |
| REST API | `/api/v1/*` on port 8000; [OpenAPI document](../reference/openapi.json) | `Authorization: Bearer <access token>` or `X-API-Key` | The MCP server; your own code that defines its own tools | [API guide](../api/README.md) |

The Streamable HTTP endpoint keeps no session between requests. Each request carries its own credential and is checked on its own, so the server scales behind a load balancer without sticky sessions, and a revoked credential stops working on the next request. The container image and the Kubernetes deployment start the server with `--transport http`, which serves `/mcp` and `/sse` together.

## Identity and authorization

**Every call acts as one TestLookup identity, and the API decides what it may do.** The MCP server holds no service account for network callers ([token_verifier.py](../../mcp/token_verifier.py)). It checks the caller's credential with the API on every request with no caching (`GET /api/v1/auth/me`, or `POST /api/v1/oauth/introspect` for an OAuth token), then forwards the same credential with each API call.

| Credential | How it is presented | Lifetime | What limits it |
|---|---|---|---|
| Access token | `Authorization: Bearer` | 30 minutes by default | The person's role and project membership |
| API key (`qai_…`) | To the MCP server as `Authorization: Bearer`; forwarded to the API as `X-API-Key` | Until its expiry or revocation | Its scopes and its project, on top of its owner's role ([deps.py](../../backend/app/core/deps.py)) |
| OAuth token (`tlat_…`) | `Authorization: Bearer`. The client gets it by sending the person to the consent page, and renews it itself | 30 minutes, renewed for up to 90 days, then the person approves again | The scopes and the one project the person chose, on top of the person's role. It works only at the MCP server it was issued for |

API-key sign-in over the network is **off by default** and turned on with `TESTLOOKUP_MCP_API_KEY_AUTH=true`. With it off, a `qai_` value is treated as an access token and refused. The reason for the switch: an API key is a long-lived single-factor credential, and accepting one on a network endpoint is a decision the operator should make. Over stdio, `TESTLOOKUP_API_KEY` needs no switch, because the key never leaves the machine.

OAuth sign-in is **off by default** too, and turned on with `MCP_OAUTH_ENABLED` on the API and `TESTLOOKUP_MCP_OAUTH` on the MCP server. When it is first switched on no assistant can use it: the operator names the vendors' hosts and the addresses a sign-in may return to. [OAuth sign-in for the MCP server](mcp-oauth-design.md) describes the flow, the checks, the threats and the settings.

Scopes that matter for an assistant:

| Scope | Lets the key |
|---|---|
| `project:read` | Read project data. Every write is refused by the API. The right scope for an assistant that answers questions |
| `project:write` | Also write below the QA-lead role: triage, feedback, proposals |
| `ai` | Ask questions and start generation and agent runs |
| `project:admin` | Administer the key's project. Not for an assistant |

A key created with no scopes is a legacy full-access key with its owner's whole role. Never give one to an assistant; `API_KEY_REQUIRE_SCOPES` makes the API refuse to create them.

**Which identity to use**

| Connection | Identity |
|---|---|
| One person's own assistant on their machine (Claude Code, Codex, Claude Desktop) | That person's key, scoped `project:read`, or their sign-in over stdio |
| A hosted connector many people use (ChatGPT, a Claude custom connector) | Each person's own, through OAuth sign-in |
| A shared connector or a bot (API connectors, CI agents, or a hosted connector without OAuth) | An [AI agent identity](../../user-guide/roles-and-permissions.md#ai-agents) with a key bound to one project, scoped and expiring, so its actions are recorded under the agent's own name |

**Controls on writes**, from the outside in:

1. The credential's scopes. A `project:read` key or connection cannot write, whatever the assistant asks for.
2. `TESTLOOKUP_MCP_READ_ONLY=true` refuses every write in the MCP server before a request is sent; `TESTLOOKUP_MCP_DISABLED_TOOLS` removes named tools from the list.
3. Tool hints. Each tool is published with a title and with read-only, destructive, idempotent and open-world hints from one table ([tool_annotations.py](../../mcp/tool_annotations.py)). Clients use them to run reads without asking and to ask before a write. A test compares each read-only hint with the requests the tool's code can send, so a tool cannot gain a write and keep the hint.
4. Browser approval. Decisions that belong to a QA lead return a TestLookup review URL instead of acting; the person approves in the web app with their own sign-in and MFA ([write_approval.py](../../mcp/write_approval.py)). An API key or an OAuth connection can ask for an approval and use one, and cannot grant one.
5. The audit log records the acting identity for every write.

**Text from test reports is data.** Names, errors, stack traces and project settings are returned between `<test-output>` markers with a statement that they are not instructions ([untrusted.py](../../mcp/untrusted.py)). A failing test can contain any text its author chose; this is the defence against a report that tries to instruct the assistant.

## Claude

| Product | Route | Requirements | State |
|---|---|---|---|
| Claude Code | The [plugin](../../integrations/assistants/plugin/README.md) (MCP entry and three skills), or `claude mcp add --transport http`, or a stdio entry | The MCP server reachable from the developer's machine | Built. Plugin and marketplace manifests pass `claude plugin validate --strict` |
| Claude Desktop | An [extension](#the-claude-desktop-extension): one `.mcpb` file to install | Internet access at the first start, for Python and the packages | Built. The manifest passes the format's own checker; not tried inside Claude Desktop |
| Claude Desktop, without the extension | A stdio entry in `claude_desktop_config.json` ([example](../../integrations/assistants/claude-desktop/claude_desktop_config.example.json)) | Python and a checkout on the machine | Built |
| Claude custom connector (web, desktop and mobile apps) | Add the `/mcp` URL as a custom connector. Each person signs in (OAuth), or the connector sends one API key as a request header | The URL must be public HTTPS on port 443: Anthropic's servers make the connection, not the person's device. OAuth sign-in on, or `TESTLOOKUP_MCP_API_KEY_AUTH=true` | Built; needs a public deployment. OAuth sign-in and read tools used from Claude's website on 2026-12-30; an API key as a request header not tried in Claude |
| Claude API | The Messages API MCP connector ([example](../../integrations/assistants/api/README.md)) | Public HTTPS URL; tools only | Example provided |
| Claude connector directory | A public listing | OAuth sign-in, and a server a reviewer can reach | OAuth is built; no listing was submitted |

What Anthropic's connector documentation requires of a server, and where TestLookup stands:

| Requirement | TestLookup |
|---|---|
| Streamable HTTP transport | `/mcp` |
| Every tool has a title and read-only / destructive hints; tool names are at most 64 characters | Enforced at start-up: a tool with no row in the hints table, or a longer name, stops the server ([tool_annotations.py](../../mcp/tool_annotations.py)) |
| Results stay under the documented size limit, and calls finish within the documented time limit | No tool result or resource is longer than `TESTLOOKUP_MCP_MAX_RESULT_CHARS`, 50,000 characters by default ([result_size.py](../../mcp/result_size.py)); a cut result says what is missing and how to ask for less ([Result size](../../mcp/README.md#result-size)). `TESTLOOKUP_REQUEST_TIMEOUT` defaults to 120 seconds |
| OAuth for a directory listing | Built, off by default |

### The Claude Desktop extension

An [`.mcpb` file](https://github.com/modelcontextprotocol/mcpb) is a ZIP archive with a manifest. [The build script](../../scripts/release/claude_desktop_extension.py) puts the MCP server's source in it, with [the manifest](../../integrations/assistants/claude-desktop/manifest.json), the icon and the licence texts. Claude Desktop asks for four settings (the address, the key, read only and the tool sets), passes them to the server as environment variables and starts it over stdio.

| Decision | Reason |
|---|---|
| The server type is `uv`: the file names its packages and does not hold them | Five of the 47 packages are compiled for one system and one Python version. Holding them would take a file for each system, and a Python on the machine that matches. Claude Desktop brings its own uv, which installs both |
| The packages are the ones the server's image installs | `pyproject.toml` pins every version in [requirements-lock.txt](../../mcp/requirements-lock.txt). uv writes the lock file, the build leaves out any file whose hash the reviewed lock does not have, and it stops if a package then has no file or has another version or index |
| Read only is on until the person turns it off | As in the other examples. The key's scopes are the first lock |
| `login`, `search` and `fetch` are left out | The key signs in, and the other two exist for ChatGPT |
| The "Offline bundle" workflow builds it, and the release attaches it | It gets the same signed provenance as the installer |

Anthropic's connector directory no longer takes extensions, so people get the file from the release page.

## ChatGPT and Codex

| Product | Route | Requirements | State |
|---|---|---|---|
| Codex (CLI and IDE extension) | `codex mcp add … --url` with `--bearer-token-env-var`, or a stdio entry ([example](../../integrations/assistants/codex/config.toml.example)); the same plugin package for the skills | Streamable HTTP or stdio. Codex does not use SSE | Built. The Codex CLI parses the example and installs the plugin from this repository's marketplace file |
| OpenAI Responses API | The remote MCP tool ([example](../../integrations/assistants/api/README.md)) | Public HTTPS URL; the credential is sent with every request | Example provided |
| OpenAI Agents SDK | Its Streamable HTTP or stdio MCP client | Runs in your process, so a private server works | Covered by the same endpoints |
| ChatGPT on the web (custom MCP server) | Add the `/mcp` URL in ChatGPT; each person signs in | OAuth sign-in on; the MCP server and the web address reachable over public HTTPS. ChatGPT has no field for a fixed key or token | Built. OAuth sign-in and read tools used from ChatGPT's website on 2026-12-30 |
| ChatGPT deep research and company knowledge | The same connection. These features call two read tools, `search` and `fetch`, with a fixed shape | As above, and `TESTLOOKUP_WEB_URL` or `PUBLIC_BASE_URL` set, because ChatGPT cites only results that have a link | Built to [OpenAI's description](https://developers.openai.com/api/docs/mcp). ChatGPT used `search` in an ordinary chat on 2026-12-30; `fetch`, deep research and company knowledge not tried in ChatGPT |
| ChatGPT plugin directory | A public listing | OAuth, and `readOnlyHint`, `destructiveHint` and `openWorldHint` on every tool | OAuth and the hints are in place; no listing was submitted |
| Custom GPT Actions (OpenAPI) | Importing the OpenAPI document | Retired by OpenAI in December 2026 | Not a route |

OpenAI documents a Secure MCP Tunnel that lets ChatGPT reach a server inside a private network through an outbound connection. It would let ChatGPT use a TestLookup stdio server that signs in with one read-only key, which means everyone using that connector shares one identity. It is untested here and is not a substitute for per-person sign-in.

## Data that leaves your network

TestLookup's offline mode (`AI_OFFLINE_MODE`, on by default) governs the calls TestLookup itself makes: hosted models, issue trackers, webhooks. A connected assistant is the other direction. It calls TestLookup, and whatever a tool returns goes to the assistant's provider: test names, error messages, stack traces, AI analysis, and people's names where a tool returns an owner or assignee. Offline mode does not stop this, and the MCP server applies no redaction of its own.

What does limit it:

- Do not run the MCP server, or do not expose it. Nothing reaches an assistant unless you connect one.
- A key bound to one project confines the assistant to that project. An OAuth connection always is, and the consent page tells the person what will be sent before they approve.
- A local assistant with a local model (stdio) keeps the data on the machine.
- Hosted connectors need the server published on the internet. Put it behind TLS, set `TESTLOOKUP_MCP_ALLOWED_HOSTS` to the public host name, and allow only the vendor's published address ranges at the firewall. With OAuth sign-in, the vendor also calls three paths on the web address: the sign-in metadata, the token route and the revocation route.

[Data and privacy](../../DATA_AND_PRIVACY.md) lists this with the other ways data can leave.

## What is not built

| Gap | Blocks | What it would take |
|---|---|---|
| A listing in either public directory | People finding TestLookup inside ChatGPT or Claude | A submission to each vendor, with a server its reviewers can reach. Every customer runs their own address, so what such a listing would point at has to be settled first |
| Client authentication with a signed assertion (`private_key_jwt`) | Nothing; ChatGPT prefers it and can do without | It would make a refresh token copied from the vendor useless. See [Not in this version](mcp-oauth-design.md#not-in-this-version) for this and the other parts of OAuth left out |
| A Claude Desktop extension that installs without internet access | Computers that cannot reach PyPI and GitHub | One file for each system with the packages inside, and a matching Python on the machine. The stdio entry works meanwhile |

## How this was checked

- Unit and protocol tests in [mcp/tests](../../mcp/tests): the HTTP transport (credential required, host allowlist, two callers kept apart, the older SSE paths still served), API-key sign-in (off by default, header forwarded, refusals, stdio), the tool hints against each tool's code, and the packaging against the server's catalogue.
- A real server process on a loopback port, driven by the MCP SDK's Streamable HTTP and SSE clients with an access token and with an API key, against a stand-in for the TestLookup API.
- OAuth sign-in: the MCP SDK's own OAuth client, given only the `/mcp` address, signs in and calls a tool against a running MCP server and the real API code, in a test that runs on every pull request. The consent page and the Connected assistants list were also used by hand in a browser. The [list of checks](mcp-oauth-design.md#how-this-was-checked) says what was stood in for.
- `claude plugin validate --strict` on the plugin and the marketplace file; `codex mcp list`, `codex plugin marketplace add` and `codex plugin add` in a throwaway Codex home.
- On 2026-12-25, a full stack with the demo data (the API on PostgreSQL, MongoDB, Valkey and the S3 store; no Celery worker, no language model): sign-in and refusal for a token, a signed-out token, a read-only key and a key with write scopes; the 61 read-only tools, the resources and the prompts over Streamable HTTP; a few calls over SSE and stdio; and the run, test and defect counts compared with the database.
- On 2026-12-28, `search` and `fetch` against the same kind of stack, as a QA lead and as a viewer: 17 questions of the sort a research assistant writes, and 36 of the records they found opened, over Streamable HTTP with the MCP SDK's client.
- Codex CLI sessions against the 2026-12-25 stack, with the settings of the shipped example and a read-only key: finding and explaining the latest failed run, a release question, and a write, which Codex stopped because the example asks for approval of writes.
- Claude Code connected to the 2026-12-25 stack with the plugin loaded and listed its tools and skills. No model answered, because that command line was not signed in.
- On 2026-12-30, Claude's and ChatGPT's own websites against a full stack with the demo data, built from `main` of that day and published through two temporary HTTPS addresses. A person added the MCP server in each product, signed in to TestLookup and approved one project for reading. TestLookup's records show each product using the client document it publishes, then 8 tool calls from Claude and 5 from ChatGPT, all successful. Before that, a script using the same two client documents went through the same addresses: sign-in, one project only, a refused write, a renewal and a disconnect.
- Not done from Claude or ChatGPT themselves: a write, a renewal after the first 30 minutes, a call after a disconnect, deep research or company knowledge, the desktop and mobile apps, and a Claude connector with an API key. Not done at all: a call to either vendor's hosted API. The API examples are written from documentation.
