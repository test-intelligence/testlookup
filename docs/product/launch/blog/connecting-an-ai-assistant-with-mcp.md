# Connecting an AI assistant to TestLookup through MCP, with writes under a person's control

*How the TestLookup MCP server signs in, what its 92 tools may do (24 read-only tools are loaded by default), and how sixteen of them wait for a person to approve the exact action in a browser.*

An assistant that can approve a quarantine or record a release verdict reads error messages and log lines that anyone with upload rights can write, and a single sentence in a stack trace can try to steer it. Before you connect one, you want to know whose permissions it runs with and what stands between a model's decision and a write.

Main source for the server's settings and tools: [mcp/README.md](../../../../mcp/README.md). This article explains the design.

TestLookup is an open-source software test intelligence product. Its MCP server, in `mcp/`, is the part that lets an assistant or coding agent call it. This article covers its identity model, its tools, the approval protocol and its limits.

![How a person approves an AI assistant's change, in four steps. The assistant calls a tool and TestLookup saves the exact action, which expires in 5 minutes. A person reviews it in a separate signed-in session with a fresh MFA code. The assistant calls the tool again with the approval ID, and the same arguments are checked and used once. The API then checks everything again inside the same write. Expired, used, changed or unconfirmed approvals are refused and nothing changes.](../diagrams/blog-connecting-an-ai-assistant-with-mcp.webp)

*One gated call, from proposal to the guarded write. The names are the function names and refusal codes in the approval service.*

## A thin server that acts as a user

The MCP server holds no data and no permissions of its own. Every tool builds a REST request to the TestLookup API and formats the answer. It runs in one of three ways (`mcp/server.py`):

| Transport | How it starts | Who the caller is |
|---|---|---|
| stdio (the default) | `python mcp/server.py`, started by the client as a subprocess | The API key in `TESTLOOKUP_API_KEY`, or the account in `TESTLOOKUP_USERNAME` and `TESTLOOKUP_PASSWORD` |
| Streamable HTTP | `python mcp/server.py --transport http --port 8002`, or the `mcp` service of the Compose stack. Serves `/mcp`, and `/sse` for older clients | Whoever owns the bearer credential on each request |
| SSE alone | `python mcp/server.py --transport sse --port 8002` | Whoever owns the bearer credential on each request |

Port 8002 is the default for `--port` and the port the container image starts on. On the network transports the server binds `0.0.0.0`. Only the Compose port mapping keeps it on `127.0.0.1:8002`.

**The MCP server calls the API as the caller, with an access token or an API key:**

- On stdio, the server sends the API key in `TESTLOOKUP_API_KEY` if one is set. Otherwise the first tool call posts the configured username and password to `/api/v1/auth/login` and keeps the access token in process memory.
- On the network there is no server-wide identity. Each request must carry `Authorization: Bearer <credential>`, and the server checks it against `GET /api/v1/auth/me` every time, with no cache, so a deactivated account or a revoked key stops working at once. The credential is an access token, which lasts 30 minutes by default (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`), or an API key once the operator sets `TESTLOOKUP_MCP_API_KEY_AUTH=true`. That setting is off by default.

An assistant that signs in as a user has exactly the role and project memberships of its account. One that uses an API key is also held to the key's scopes and project: a key with only `project:read` cannot write. A key with no scopes has its owner's full access, so do not give one to an assistant. The API checks every request either way. Give each assistant its own user or its own key.

The stdio configuration from the repository's own documentation looks like this:

```json
{
  "mcpServers": {
    "testlookup": {
      "command": "python",
      "args": ["/absolute/path/to/testlookup/mcp/server.py"],
      "env": {
        "TESTLOOKUP_API_URL": "http://localhost:8000",
        "TESTLOOKUP_API_KEY": "qai_your_api_key_here",
        "TESTLOOKUP_MCP_READ_ONLY": "true"
      }
    }
  }
}
```

The key is created under **Admin → Account → My API keys**. To keep it out of the file, leave `TESTLOOKUP_API_KEY` out of `env` and set it in the environment the client starts from. A password is never written into a client's file.

The server reads one env file, next to `server.py` or named by `TESTLOOKUP_ENV_FILE`, and never one from the working directory, where a planted `.env` could point the login at another host. For SSE, the `Host` header must match `TESTLOOKUP_MCP_ALLOWED_HOSTS`, which allows loopback only by default.

## 92 tools in three groups

The server has 92 tools (69 read-only, 23 that write), 11 resources and 7 prompts; 24 read-only tools are loaded by default. Those 24 are the `core` set. `TESTLOOKUP_MCP_TOOLSETS` adds `triage` (37 tools), `test-management` (10) and `admin` (21), or `all`; a call to a tool of a set that is not loaded is answered with the set it is in and the setting that loads it, and nothing is sent to TestLookup. The MCP SDK is pinned at `mcp==2.4.1`.

| Group | Count | What happens on a call |
|---|---|---|
| Read-only | 69 | A read, a defect preview, or the one `POST` that only verifies a compliance pack. The answer comes straight back. |
| Direct write | 6 | The request is sent at once, under the account's role. |
| Gated | 16 | Nothing is sent to the target route until a person approves the exact action. |

The 23 that write are these 22 and `login`, which signs a stdio session in and changes nothing in TestLookup; the server does not mark it read-only.

The six direct writes are `create_project`, `trigger_ai_analysis`, `trigger_deep_analysis`, `refresh_intelligence`, `start_investigation` and `propose_quarantine`. `create_project` creates a project at once, `propose_quarantine` creates a proposal that a QA Lead still has to approve, and the other four start analysis. `create_project` and `propose_quarantine` need the QA Lead role, `trigger_ai_analysis`, `trigger_deep_analysis` and `start_investigation` need QA Engineer, and `refresh_intelligence` needs only read access to the run, so a Viewer account can call it.

The sixteen gated tools map to sixteen action codes in `ACTION_SPECS` (`backend/app/services/mcp_write_approval_service.py`), each with the role it needs:

| Tool | Action code | Role |
|---|---|---|
| `approve_quarantine`, `reject_quarantine`, `release_quarantine` | `quarantine.approve`, `.reject`, `.release` | QA Lead |
| `promote_ready_quarantines` with `dry_run=False` | `quarantine.promote` | QA Lead |
| `get_release_gate` with `evaluate=True` | `release.evaluate` | QA Lead |
| `generate_compliance_pack` | `compliance.generate` | QA Lead |
| `create_share_link` | `report.share` | QA Lead |
| `assign_failure` | `failure.assign` | QA Lead |
| `set_transition_policy` | `notifications.transition_policy` | QA Lead |
| `invoke_agent` | `agent.invoke` | QA Engineer |
| `correct_classification` | `classification.correct` | QA Engineer |
| `record_fix_outcome` | `classification.outcome` | QA Engineer |
| `request_pr_drafts` | `pr_drafts.request` | QA Engineer |
| `create_draft_test_case`, `propose_test_case_edit` | `case.create`, `case.update` | QA Engineer |
| `record_test_result` | `plan_run.record_result` | QA Engineer |

There is no tool to accept or reject an AI report, and none to decide an agent action; the server instructions say both are "deliberately not available through MCP". And `preview_defect` only previews. It reads `GET /api/v1/projects/{project_id}/defects/jira/preview` and returns the preview with `filed: false`, `write_performed: false`, `status: "pending_human_review"` and `file_defect_url`, the address of the TestLookup page where a signed-in person files the defect. It was named `create_defect` and took a `dry_run` argument before; a call to the old name is answered with the new one. No MCP tool creates a Jira issue.

## The review gate, step by step

The gate lives in two files: `mcp/write_approval.py` on the MCP side and the approval service on the API side. The MCP server's module comment states the rule it is built on: "Client elicitation and tool booleans never participate in authorization." The model or the client can produce a confirm flag or an accept click, so neither counts.

Here is the protocol for `approve_quarantine`, described from the code. It is not captured output.

1. **The assistant calls the tool without `approval_id`.** The MCP server posts `{"action": "quarantine.approve", "arguments": {...}}` to `/api/v1/mcp/write-approvals`. The API hashes the canonical arguments (`argument_digest`) and the target row's state (`state_digest`), checks that the caller holds the action's role in that project, and stores a row with the status `pending`. `expires_at` is five minutes ahead (`APPROVAL_TTL`). The tool returns a handoff of this shape:

   ```json
   {
     "ok": false,
     "mcp_human_approval": true,
     "status": "pending",
     "approval_id": "<uuid>",
     "review_url": "https://testlookup.example.com/mcp-approvals/<uuid>",
     "expires_at": "<ISO 8601 time, 5 minutes ahead>",
     "action": "quarantine.approve",
     "argument_digest": "<64 hex characters>",
     "note": "Open the review URL in a different TestLookup browser session and use a fresh MFA code to approve this exact action, or reject it."
   }
   ```

2. **A person opens the review URL.** The API accepts a decision only from a signed-in session, so an API key is refused with `browser_session_required`. It also refuses the session that proposed the action, with `independent_browser_session_required`. The check is per sign-in session (the token's `sid`), not per account: the session that proposed can never approve its own proposal, but the same account can from a second sign-in. The reviewer needs the action's role in the project as well.

3. **The person approves or rejects.** Approving in the page needs a fresh authenticator code. The decision endpoint also accepts a `recovery_code`, but the page has no field for it. An account without MFA gets `approval_mfa_required`, and a TOTP step that was already used is not accepted again. Rejecting needs no code.

4. **The assistant repeats the same call with `approval_id`.** The MCP server reads the status. Only the proposing session gets a `receipt`, an HMAC over the approval's fields, and only while the status is `approved`. The server then posts the action, the arguments and the receipt to `/consume`. The API checks the receipt, the argument digest, the expiry, the target state and the role, and moves the row to `consumed`.

5. **The MCP server sends the original request**, `POST /api/v1/quarantine/{request_id}/approve`, with the header `X-MCP-Write-Approval`. Inside the same database transaction as the write, with the target rows locked, `enforce_execution` compares the arguments, the target state, the role and the expiry again, then sets the status to `executed`.

![The review page for a sensitive MCP action titled Approve quarantine. An amber notice says approval requires MFA and a fresh authenticator code. Fields show the status pending, the project, the action code quarantine.approve, the expiry time and the argument digest. The exact action data is shown as JSON, followed by an Authenticator code field and the buttons Approve this exact action and Reject.](../guides/images/agents-and-assistants-mcp-approval.png)

*The page the reviewer sees in step 2.*

Three properties follow:

- **Five minutes covers everything.** The same `expires_at` is checked at the decision, at `consume` and at the write.
- **A changed target voids the approval.** For a quarantine, the state digest covers the request's status, `consecutive_passes`, `ready_to_promote` and `updated_at`. The digest is taken at the proposal and the decision does not recompute it. If anything changes the request after the proposal, even before the review, the call fails with `approval_target_drifted` and a new review is needed.
- **The approval is for one exact call.** Different arguments give `approval_arguments_mismatch`. A second use gives `approval_replayed`.

Once a proposal is rejected, executed or failed, its stored arguments are erased. The arguments of an expired proposal are erased the next time the approval routes are used. The digests stay.

## What an assistant reads, and what a model sees

Test names, error messages, stack traces and log lines come from whoever uploads a report. The MCP server treats all of it as data (`mcp/untrusted.py`):

- Tools put such text between `<test-output>` and `</test-output>`. Inside, anything shaped like the delimiter is defused, so the text cannot close the block early.
- Every tool is registered through a wrapper, `MarkedTools`, that adds a notice to any result that lacks one. A markdown result ends with it, and a JSON result gets a `content_notice` key. JSON resources wrap their payload as `{"untrusted_content_notice": ..., "data": ...}`.
- Ids are checked before a request is built. `client.path()` percent-encodes every value and requires a UUID where the route takes one, so an argument such as `../reviews/<id>/accept` cannot move a call to another route.

TestLookup's own model calls get similar treatment. The root-cause, summary, release-risk and Fixer stages, and inline agent input, wrap report text in `<<data>>` and `<</data>>` markers after secrets and personal data are redacted. The Investigator and Ask AI redact their inputs without the markers.

These measures lower the risk of prompt injection. They do not remove it. The gate does not rely on the model behaving, but only for calls made through the MCP server and only while the model cannot reach the account's credential. The limits below say why.

## What gets recorded

- **The write itself** goes to the project activity ledger like any other change, for example a `quarantine.approved` event. The actor is the assistant's account, with the type `user` for an ordinary account. Nothing marks it as made through MCP.
- **The approval** leaves a row in the settings audit log for each transition, keyed `mcp_approval:<approval_id>`: `proposed`, `approved` or `rejected`, `consumed`, `executed` or `failed`, and `replayed`. The `approved` row names the reviewer. An Admin sees the rows in **Admin → Security & access → Audit dashboard** (`/settings/audit`) and its CSV export, with the event, the actor and the credential kind. The action and argument digest are in the row's `after` value, which `GET /api/v1/settings/audit-log?setting_key=mcp_approval:<approval_id>` returns to an Admin. A QA Lead gets the rows from that route without values. They are not in the project activity ledger.
- **The MCP server** writes one `mcp_tool_execution` event per call to stderr: tool name, outcome, transport and duration, with no arguments.

## Switches for operators

| Setting | Default | Effect |
|---|---|---|
| `TESTLOOKUP_MCP_TOOLSETS` | empty: `core` | Which sets of tools are registered: `core` (the 24 read-only tools), `triage`, `test-management`, `admin`, separated by commas, or `all`. `core` is always loaded. |
| `TESTLOOKUP_MCP_READ_ONLY` | `false` | The server refuses every changing request before it is sent. A structured result carries `code: "read_only"`. |
| `TESTLOOKUP_MCP_DISABLED_TOOLS` | empty | The named tools are never registered. A misspelt name is reported on stderr at start. |
| `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` | `false` | An API setting. Approving a quarantine, overriding a run's verdict and changing a gate policy refuse API keys. It does not restrict an MCP server that signs in with a session token, which counts as a signed-in session. An MCP server that sends an API key is refused like any other API key, and so is an assistant connected through OAuth. |

Rate limits are the API's, and few apply here. Of its per-user hourly limits, only the agent-invocation limit (120 by default, `AGENT_INVOCATIONS_PER_USER_PER_HOUR`) guards a route an MCP tool calls, `invoke_agent`. It answers 429, and it lets requests through when Redis is unreachable. `start_investigation` answers 429 when the project's `max_runs_per_day` for the Investigator is used up. `trigger_ai_analysis` and `trigger_deep_analysis` have no per-user request limit. The MCP server sets no limit of its own.

## What it does not do

- **It gates calls made through the MCP server, not the account.** The API enforces the approval only when a write carries the `X-MCP-Write-Approval` header. Without it, fifteen of the sixteen routes treat the request as an ordinary API call, governed by role alone. Only `POST /api/v1/quarantine/promote-ready` makes the header mandatory. So anyone or anything that holds the assistant account's credential can call those routes directly with no approval: the password on stdio, where the model can also call the `login` tool with any credentials it learns once the `admin` tool set is loaded, or the bearer token on SSE.
- **The account's role is the real limit.** Give the assistant account the lowest role that does the job. A Viewer account cannot make any of the gated writes, through MCP or around it. Grant QA Engineer or QA Lead only when you accept that the credential alone carries that power.
- **An agent identity is mostly for reading.** It has only a project-bound key and never a session token, so it connects with that key: `TESTLOOKUP_API_KEY` on stdio, or the bearer credential where the operator allows keys. Its keys can hold `project:read`, `project:write` and `stream:write`, never `project:admin`. Two write paths are open to an agent: streaming ingest, with a `stream:write` key and the `run.ingest` permission, and asking for pull request test drafts, with a `project:write` key and the `testcase.request_drafts` permission, in a project that allows it. Role-gated writes are refused whatever permissions were granted.
- **The CLI has no `quarantine propose` command.** It has `list`, `approve`, `reject` and `release`. A proposal comes from `propose_quarantine`, the REST route or the app.
- **MFA cuts both ways.** stdio cannot sign in an account that has MFA, so such an account connects over SSE with its own bearer token. A reviewer without MFA cannot approve.
- **The six direct writes need no approval.** Three of them start work that can call a language model when one is configured. `TESTLOOKUP_MCP_DISABLED_TOOLS` removes any you do not want.
- **The two people can be one person.** The gate requires a separate sign-in and a fresh MFA code, not a second account.

## Try it

1. Clone the repository and install the server's requirements: `pip install -r mcp/requirements.txt`. The server is not on a package registry.
2. Create a user for the assistant with the Viewer role, add it to one project, and put the stdio block above in your MCP client.
3. Ask the assistant to run `health_check`, then `list_projects`, then `get_flaky_tests` for a project.
4. To see the gate, give the assistant's account the QA Lead role in the project. Your own account needs QA Lead there too, with MFA enabled. Ask the assistant to approve a proposed quarantine, then open the `review_url` in your own browser session.

The [agents and assistants guide](../guides/agents-and-assistants.md) has the full tool list and the setup steps.

## Related

- [Automate analysis with agent workflows and AI assistants](../guides/agents-and-assistants.md)
- [Detect, score and quarantine flaky tests](../guides/flaky-tests.md)
- [Set up AI analysis](../guides/ai-and-llm-setup.md)
- [Getting started for developers and SDETs](../getting-started/developer-sdet.md)
- [Agent cookbook](../../../../user-guide/agent-cookbook.md)
- [CLI, SDKs and MCP](../../../../user-guide/cli-sdk-mcp.md)
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md)
- [Configuration reference](../../../operations/configuration.md)
- [MCP server README](../../../../mcp/README.md)
