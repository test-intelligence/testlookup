# Connecting AI assistants: Claude, ChatGPT and Codex

Connect an AI assistant to TestLookup so people can ask it about test runs, failures, flaky tests and release readiness, and have it carry out triage steps you allow. Every assistant connects through the [MCP server](../mcp/README.md), which acts as one TestLookup user, API key or approved connection, so the assistant sees and changes only what that identity may.

This page is the main source for connecting an assistant. The main source for the MCP server itself (transports, settings, every tool) is [mcp/README.md](../mcp/README.md). The design, the interfaces and the list of what is not built are in [Assistant connectors](../docs/architecture/assistant-connectors.md). Worked triage recipes are in the [agent cookbook](agent-cookbook.md).

The steps for a Claude custom connector and for ChatGPT on the web follow Anthropic's and OpenAI's help pages as read on 30 December 2026, the day both were connected this way. The steps inside Claude Desktop, Claude Code and Codex follow the vendors' documentation as read on 24 December 2026. Their menus and names change; the TestLookup side of each step is described from the code.

## Choose a route

| Assistant | How it connects | Where the MCP server has to be reachable from |
|---|---|---|
| [Claude Code](#claude-code) | Plugin, or one command | Your machine |
| [Codex](#codex) | One command, or a config entry | Your machine |
| [Claude Desktop](#claude-desktop) | An extension: one file to install. Or a config entry | Nowhere: it runs locally |
| [Claude on the web, desktop and mobile](#claude-custom-connector) | A custom connector | The internet, over HTTPS |
| [Claude API](#claude-api-and-openai-api) and [OpenAI API](#claude-api-and-openai-api) | An MCP entry in the request | The internet, over HTTPS |
| [ChatGPT on the web](#chatgpt) | A custom MCP server; each person [signs in](#sign-in-with-oauth) | The internet, over HTTPS |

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

- **A shared assistant or a bot:** register an [AI agent identity](roles-and-permissions.md#ai-agents) under **Admin → AI → AI agents → Agent identities** and create a key for it there. Its actions are recorded under its own name, and its key lasts at most 30 days.
- **Your own assistant:** create a key under **Admin → Account → My API keys** and choose the `project:read` scope. Add `project:write` only if the assistant should change things, and `ai` if it should start AI analysis.
- **ChatGPT, or a Claude connector that several people use:** no key. Each person [signs in with OAuth](#sign-in-with-oauth).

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
| More than the 24 read-only tools the server loads by default | Set `TESTLOOKUP_MCP_TOOLSETS` on the MCP server, for example `core,triage`, or `all`. See [Tool sets](cli-sdk-mcp.md#tool-sets) |
| Writes with a person in the loop | Give it `project:write`. Clients ask before a tool marked as a write, and decisions that belong to a QA lead, new and edited test cases and recorded results wait for approval in the TestLookup web app. The person has 5 minutes to approve, and the assistant then has 10 minutes to make the change |

### 4. Check the server answers

```bash
curl -s http://localhost:8002/mcp \
  -H "Authorization: Bearer $TESTLOOKUP_MCP_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

The answer names the server (`"name":"TestLookup"`). `401` means the credential was refused; see [Troubleshooting](#troubleshooting).

## Sign in with OAuth

With OAuth sign-in a person connects an assistant by signing in to TestLookup in their browser and approving it. Nobody copies a key, and each person's assistant acts as that person. ChatGPT on the web can connect only this way.

It is off by default. These steps are for whoever runs TestLookup.

### Turn it on

1. **Publish two addresses over HTTPS.** The MCP server (`https://testlookup-mcp.example.com/mcp`), as for any hosted connector, and the TestLookup web address. The assistant's servers call three paths there: `/.well-known/oauth-authorization-server`, `/api/v1/oauth/token` and `/api/v1/oauth/revoke`. Each person's browser opens `/oauth/authorize`.
2. **Set these on the API.** Take only the lines for the assistants you want.

   ```bash
   PUBLIC_BASE_URL=https://testlookup.example.com
   MCP_OAUTH_ENABLED=true
   MCP_OAUTH_RESOURCES=https://testlookup-mcp.example.com/mcp
   # Generate this value with: openssl rand -hex 32
   MCP_OAUTH_RESOURCE_SECRET=
   MCP_OAUTH_CLIENT_ID_HOSTS=chatgpt.com,claude.ai
   MCP_OAUTH_REDIRECT_URIS=https://chatgpt.com/connector_platform_oauth_redirect,https://claude.ai/api/mcp/auth_callback
   ```

   The hosts and addresses are the ones OpenAI and Anthropic published on 24 December 2026, and the ones both used on 30 December 2026. If the assistant's own connection screen shows another callback address, use that one.
3. **Set the matching values on the MCP server.** With Docker Compose, put the lines above in `.env`, add `TESTLOOKUP_MCP_ALLOWED_HOSTS`, and the rest is filled in for you. Otherwise:

   ```bash
   TESTLOOKUP_MCP_OAUTH=true
   TESTLOOKUP_MCP_RESOURCE_URL=https://testlookup-mcp.example.com/mcp
   TESTLOOKUP_MCP_OAUTH_ISSUER=https://testlookup.example.com
   # The same value as MCP_OAUTH_RESOURCE_SECRET
   TESTLOOKUP_MCP_RESOURCE_SECRET=
   TESTLOOKUP_MCP_ALLOWED_HOSTS=testlookup-mcp.example.com
   ```

4. **Restart both.** If a value is missing or unsafe, the server that needs it does not start and names the setting.
5. **Check it.** The first command names the second address; the second lists the sign-in endpoints.

   ```bash
   curl -s https://testlookup-mcp.example.com/.well-known/oauth-protected-resource/mcp
   curl -s https://testlookup.example.com/.well-known/oauth-authorization-server
   ```

A connection can only read until you add to `MCP_OAUTH_SCOPES`: `project:read,project:write,ai` lets people also tick "Triage and write below the QA-lead role" and "Ask questions and start AI runs". All settings are in the [configuration reference](../docs/operations/configuration.md#oauth-sign-in-for-assistants).

**Command-line tools** such as Claude Code can sign in this way too. They receive the answer on the person's own computer, which any program there could imitate, so that is a separate switch: `MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS=true`. A key works for them without it.

**An assistant that publishes no description of itself**, or a TestLookup that cannot reach the vendor's site: an administrator registers the assistant under **Admin → Security & access → Connected assistants → Register an assistant** (a name and its callback addresses, which must also be in `MCP_OAUTH_REDIRECT_URIS`) and types the client ID it shows into the assistant. The same through the API is `POST /api/v1/oauth/clients`.

### Connect

Each person does this for themselves. The same steps are in the product, under **Admin → Account → My assistants**: the page shows this TestLookup's MCP server address (every address in `MCP_OAUTH_RESOURCES`) with **Copy**, and the steps inside ChatGPT, Claude and Claude Desktop. While `MCP_OAUTH_ENABLED` is off the page says that signing in from an assistant is turned off and that the person who runs the server turns it on.

1. In the assistant, add the MCP server's address. It opens TestLookup in your browser.
2. Sign in if you are not signed in already.
3. Read the page. It names the application and the site it belongs to, where the answer goes, and your account. Continue only if you started this yourself.
4. Choose **one project** and tick what the assistant may do besides reading. If your account has two-factor authentication, enter a fresh code.
5. Choose **Allow**.

The assistant can never do more than you can, and it works for that project only. Connect again for another project.

### Disconnect

**Admin → Account → My assistants** lists every assistant connected as you, with its project, its permissions and when it was last used; the same list is under **Admin → Account → Profile → Connected assistants**. **Disconnect** stops its next request.

A connection also ends by itself after 90 days (`MCP_OAUTH_GRANT_MAX_DAYS`), after 30 days without use, when you change or reset your password, when you leave the project, and when an administrator deactivates your account or ends your sessions.

Administrators see everybody's connections under **Admin → Security & access → Connected assistants**, can end any of them, and can disable one assistant for everybody, which ends all of its connections. A connection that the settings above no longer allow is marked there as not working. The same through the API: `GET /api/v1/oauth/connections`, `DELETE /api/v1/oauth/grants/{id}` and `DELETE /api/v1/oauth/clients/{id}`. `MCP_OAUTH_ENABLED=false` stops all of them at once.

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

Claude Desktop starts the MCP server on your machine, so there is no server to run or publish. It only needs to reach the TestLookup API from your computer.

### Install the extension

1. Get `testlookup-claude-desktop.mcpb` from the [release page](https://github.com/test-intelligence/testlookup/releases). Releases up to 0.1.1 do not have it: build it from a checkout with `make claude-desktop-extension` (needs [uv](https://docs.astral.sh/uv/)), which writes it to `dist/`.
2. Open the file, or drag it into the Claude Desktop window, and choose to install it. In **Settings › Extensions › Advanced settings**, **Install Extension…** does the same.
3. Fill in its settings:

   | Setting | What to enter |
   |---|---|
   | TestLookup address | The address you open TestLookup at, such as `https://testlookup.example.com`; for Docker Compose on the same computer that is `http://localhost:3000`. The address of the API works too (`http://localhost:8000` for Docker Compose); **Admin → Account → My assistants** shows it under **Claude Desktop**, with **Copy**. The web server of the production image (`docker-compose.release.yml`, Kubernetes) passes `/api/` and `/health/` on to the API, so there the two are one address. The development server that `docker-compose.yml` runs passes `/api` on and not `/health`. Port 3000 works in both: when a web page answers where the API was expected, the extension finds the API that page belongs to and uses it. Where the API has its own host name, either address works |
   | Tool sets | `core`: the read-only tools for projects, runs, failures, flaky tests, trends and release readiness, 22 of them in the extension. Add `triage`, `test-management` or `admin`, separated by commas, or enter `all`: see [Tool sets](cli-sdk-mcp.md#tool-sets). A tool that changes something also needs **Read only** turned off |
   | TestLookup API key | A personal key made for this under **Admin → Account → My API keys**, as in [step 2](#2-create-a-credential-for-the-assistant). An upload key from **Admin → Project → Streaming API keys** does not work: it sends results and reads nothing. Claude Desktop keeps the key in the system's secure storage |
   | Read only | On: every request that would change something is refused. Turn it off to allow the writes the key permits |

4. Turn the extension on, and ask: "Which projects can you see in TestLookup?"

The first start downloads Python and the server's packages from GitHub and PyPI, which can take a minute. Later starts use the copy on your machine. A computer that cannot reach them needs the config entry below.

The extension is not signed, so Claude Desktop may warn about it. To check that the file came from this repository's release workflow:

```bash
gh attestation verify testlookup-claude-desktop.mcpb \
  --repo test-intelligence/testlookup \
  --signer-workflow test-intelligence/testlookup/.github/workflows/offline-bundle.yml \
  --source-ref refs/heads/main
```

On Team and Enterprise plans an owner can block extensions installed from a file, or allow only listed ones.

To update, install the newer file over it.

### Or use a config entry

This runs the server from a checkout with your own Python. Copy [claude_desktop_config.example.json](../integrations/assistants/claude-desktop/claude_desktop_config.example.json) into its configuration file (**Settings › Developer › Edit Config**), set the path to `mcp/server.py`, the API address and the key, and restart Claude Desktop. Use the Python interpreter that has `mcp/requirements.txt` installed. The example starts read-only; remove `TESTLOOKUP_MCP_READ_ONLY` to allow the writes the key permits.

## Claude custom connector

A custom connector makes TestLookup available in Claude on the web, in the desktop app and on mobile. Anthropic's servers make the connection, so the MCP server has to be reachable from the internet:

1. Publish `/mcp` over HTTPS on port 443, behind your ingress or reverse proxy.
2. Set `TESTLOOKUP_MCP_ALLOWED_HOSTS` to the public host name (for example `testlookup-mcp.example.com`). The server refuses any other `Host` with `421`.
3. Choose how people are identified:
   - **Each person signs in (recommended).** [Turn on OAuth sign-in](#turn-it-on) with the Claude lines.
   - **One key for everybody.** Set `TESTLOOKUP_MCP_API_KEY_AUTH=true`.
4. At your firewall, allow only the address ranges Anthropic publishes for its connector traffic.
5. In Claude, open [claude.ai/customize/connectors](https://claude.ai/customize/connectors), choose **+ Add**, then **Add custom connector**, and enter the URL `https://testlookup-mcp.example.com/mcp`.
   - **With OAuth sign-in,** choose **OAuth**. If Claude asks which client to use, choose **Claude's OAuth client (CIMD)**. Choose **Add**, then **Connect**. TestLookup opens: [approve the connection](#connect).
   - **With a key,** choose the sign-in option that sends a fixed credential with each request, and give the API key. The server reads it from the `Authorization: Bearer` header.
6. In a new chat choose **+**, then **Connectors**, and switch TestLookup on. Ask: "Which projects can you see in TestLookup?"

With one key, everyone who uses the connector acts as the key's identity, so use an agent identity's read-only key. The Free plan allows one custom connector. On Team and Enterprise plans an owner adds the connector for the organization.

The way with OAuth sign-in was used from Claude's website on 30 December 2026, against a TestLookup with demo data and a read-only connection. The way with a key was written from Anthropic's documentation and has not been tried in Claude.

## Claude API and OpenAI API

Both APIs can call a remote MCP server from a request, which is how you build your own bot or scheduled report. [The API examples](../integrations/assistants/api/README.md) show a Claude Messages API request and an OpenAI Responses API request that enable a short list of read tools. The server has to be reachable over public HTTPS, as for a custom connector. If it is not, the same page shows how to run the MCP client in your own process.

## ChatGPT

ChatGPT on the web connects with OAuth sign-in. It has no field for a key.

1. Publish `/mcp` and the web address over HTTPS, and [turn on OAuth sign-in](#turn-it-on) with the ChatGPT lines.
2. Set `TESTLOOKUP_MCP_ALLOWED_HOSTS` to the MCP server's public host name.
3. In ChatGPT, open [chatgpt.com/plugins](https://chatgpt.com/plugins), choose the plus button, then **Add custom MCP server**. If that choice is missing, your plan does not include it or your workspace's administrator has not allowed it. OpenAI's help page names the Business, Enterprise and Edu plans.
4. Give it a name, enter the URL `https://testlookup-mcp.example.com/mcp` and choose **OAuth**. Leave the client ID and secret empty.
5. Confirm that you understand the warning, then choose **Create as a plugin**.
6. ChatGPT opens TestLookup. [Approve the connection](#connect).
7. Install the plugin if ChatGPT asks. In a new chat type `@`, choose TestLookup and ask: "Which projects can you see in TestLookup?"

**Deep research and company knowledge** search TestLookup with two tools made for them, `search` and `fetch`. They find test results, test runs and releases, and open one at a time. ChatGPT cites a result only when it has a link, so the MCP server has to know your web address: Docker Compose and Kubernetes take it from `PUBLIC_BASE_URL`; on another setup, set `TESTLOOKUP_WEB_URL`. Name a test, an error message, a build or a release in the question; that finds more than a general one.

This connection was used from ChatGPT's website on 30 December 2026, against a TestLookup with demo data and a read-only connection. In an ordinary chat ChatGPT listed projects and test runs and used `search`. Deep research, company knowledge and `fetch` have not been tried in ChatGPT; they follow OpenAI's documentation as read on 28 December 2026.

Without OAuth sign-in:

- use **Codex**, which accepts a bearer credential, for work in a repository;
- use the **OpenAI API** route above for your own bot.

## What leaves your network

TestLookup sends nothing to an assistant by itself, and offline mode keeps TestLookup from calling out. A connected assistant calls in: the test names, errors, stack traces and analysis it reads are sent to the company that runs its model, under your agreement with them. Offline mode does not apply to that. See [Data and privacy](../DATA_AND_PRIVACY.md#what-can-leave-your-network-and-only-if-you-configure-it).

## Troubleshooting

This section is listed in the one index of symptoms, [Troubleshooting](../frontend/src/content/guide/troubleshooting.md#index-by-symptom) in the in-app guide; look there for a symptom that is not below.

| What you see | Cause | Fix |
|---|---|---|
| `401` with an API key | API-key sign-in is off, or the key is revoked, expired or has no `project:read` scope | Set `TESTLOOKUP_MCP_API_KEY_AUTH=true` and restart; check the key under **My API keys** |
| `401` with an access token after half an hour | Access tokens last 30 minutes | Use an API key, or sign in again |
| The assistant asks to sign in again and again, or says the server has no OAuth | OAuth sign-in is off on one of the two servers, or their addresses or secrets differ | Run the two commands under [Turn it on](#turn-it-on). `authorization_servers` in the first answer must equal `issuer` in the second, and `resource` must be the address given to the assistant |
| The page says "This assistant cannot be connected" | Its site is not in `MCP_OAUTH_CLIENT_ID_HOSTS`, its callback address is not in `MCP_OAUTH_REDIRECT_URIS`, or it was disabled | The page gives the reason and the address. Add it if you trust the assistant |
| The page says "Connecting assistants is turned off" | `MCP_OAUTH_ENABLED` is off on the API | Turn it on |
| An assistant that worked must be connected again | The connection ended: see [Disconnect](#disconnect). It also ends when a renewal is sent twice, which protects against a copied token | Connect again |
| `421` | The request's `Host` is not allowed | Add the public host name to `TESTLOOKUP_MCP_ALLOWED_HOSTS` |
| A tool this guide, a skill or the [agent cookbook](agent-cookbook.md) names is not in the assistant's list, or a call to it is answered with the name of a toolset | The MCP server loads only the `core` set by default: 24 read-only tools | Set `TESTLOOKUP_MCP_TOOLSETS` on the MCP server to the sets you need, for example `core,triage`, or `all`, and restart it: in `.env` for Docker Compose, in **Tool sets** for the Claude Desktop extension. The `whoami` tool lists the sets and says which are loaded. See [Tool sets](cli-sdk-mcp.md#tool-sets) |
| A tool answers `HTTP 403` | The key's scope or project does not cover the request | Expected for a write with a read-only key. Otherwise check the key's project and scopes |
| A tool answers that the server is read-only (`code: read_only`) | `TESTLOOKUP_MCP_READ_ONLY=true`, or **Read only** is on in the Claude Desktop extension | Turn it off if the assistant should write |
| The Claude Desktop extension does not start | The first start could not download Python or the packages, or your organization blocks it | Open **Settings › Developer** and read the server's log. Behind a proxy that blocks PyPI or GitHub, use [the config entry](#or-use-a-config-entry) |
| A tool answers with a review URL | The action belongs to a QA lead, or it creates or edits a test case or records a result | Open the URL. The page says in one sentence what will change and counts down: you have 5 minutes to approve. Then let the assistant repeat the call; it has 10 minutes from your approval. After either limit the assistant has to ask again |
| The approval page says "This request expired" | The 5 minutes to approve passed. Nothing was changed | Ask the assistant to send the request again |
| The client asks before every tool | It does not read the server's read-only hints, or its approval mode asks always | Change the client's approval setting; in Codex, `default_tools_approval_mode = "writes"` |
| The assistant says a result was cut to fit | The result was longer than `TESTLOOKUP_MCP_MAX_RESULT_CHARS` (50,000 characters by default) | Ask for fewer days, fewer rows or one suite. If your assistant takes more, raise the setting; see [Result size](../mcp/README.md#result-size) |
| ChatGPT finds TestLookup results but does not cite them | The results have no link, because the MCP server does not know the web address | Set `PUBLIC_BASE_URL` (Compose, Kubernetes) or `TESTLOOKUP_WEB_URL` to the address people open, with `https://`, and restart the MCP server |
| ChatGPT has no **Add custom MCP server** choice | Your ChatGPT plan does not include it, or your workspace's administrator has not allowed it | Ask the administrator, or use Codex or the OpenAI API |
| Codex cannot connect to `/sse` | Codex does not use SSE | Use `/mcp` |
| `/health/ready` returns `503` | The MCP server cannot reach the TestLookup API | Check `TESTLOOKUP_API_URL` |
