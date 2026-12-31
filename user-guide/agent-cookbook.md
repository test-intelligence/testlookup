# Agent cookbook

Recipes for driving TestLookup from an AI agent — Claude Code, Claude Desktop, Cursor, VS Code, or any MCP-capable client — through the [MCP server](cli-sdk-mcp.md#the-mcp-server). The server's tools cover the read path (runs, failures, flakiness, release gates), the **write path** — an agent can complete a triage loop end-to-end: investigate a failure, correct a wrong AI classification, propose a quarantine, preview the Jira ticket for a person to file, and re-route the failure to the right engineer — the **Investigator agent** (start and poll shadow-mode investigations), and the **fix-outcome learning loop** (`record_fix_outcome`) that lets a coding agent's merged fix teach the classifier. The complete list of tools, resources and prompts is in [mcp/README.md](../mcp/README.md).

Everything here is **local-first**: the MCP server talks to *your* TestLookup backend on *your* network. TestLookup sends nothing out — the recipes work against a default `AI_OFFLINE_MODE=true` deployment with no LLM configured at all (the agent on your side does the reasoning; TestLookup supplies the data and the actions). What the agent reads goes to whatever model backs it, so the data stays on your network only when that model runs there too.

## Connecting your agent

Main source: [mcp/README.md](../mcp/README.md) for the server and its settings, and [Connecting AI assistants](assistant-connectors.md) for the steps for each assistant product. In short: the server lives in the repo's `mcp/` directory and supports three transports.

- **stdio** — the client launches `python mcp/server.py` as a subprocess. Use for desktop clients and IDEs on the same machine.
- **Streamable HTTP** — `python mcp/server.py --transport http` listens on port **8002** (`https://your-host/mcp` behind the ingress). Use for networked agents, CI and hosted assistants. Each client must attach its own TestLookup credential.
- **SSE** — the same command also serves `https://your-host/sse`, for clients that do not use Streamable HTTP yet.

Start with a key: create one under **Admin → Account → My API keys**, bound to one project, with an expiry and only the scopes the job needs (`project:read` for the read-only recipes; `project:write` for the ones that change something, and `ai` to start AI analysis). Stdio authenticates to the backend with that key in `TESTLOOKUP_API_KEY`. A user name and password (`TESTLOOKUP_USERNAME` / `TESTLOOKUP_PASSWORD`) work in its place for a server on your own machine; set them in the environment the client starts from, and never write a password into a client's file. The network transports have no configured service identity: each client sends its own credential, an API key when the server runs with `TESTLOOKUP_MCP_API_KEY_AUTH=true`, otherwise an access token. **Give each agent its own identity** with exactly the access its job needs — see [Security model](#security-model-rbac-and-audit) below.

**Tool sets.** The server has 92 tools (69 read-only, 23 that write); 24 read-only tools are loaded by default, the `core` set. The recipes below also use tools of the `triage` set, so start the server with `TESTLOOKUP_MCP_TOOLSETS=core,triage`. Add `admin` for `get_release_gate`, `invoke_agent` and compliance packs, and `test-management` for test cases, plans and pull-request drafts; `all` loads everything. A call to a tool of a set that is not loaded is answered with the set it is in and the setting that loads it. See [Toolsets](../mcp/README.md#toolsets).

> **Agent identities.** TestLookup can also register an agent as its own principal, with the AI Agent role, a human
> sponsor, chosen permissions and project-bound expiring keys (**Admin → AI → AI agents → Agent identities**; see
> [Roles and permissions](roles-and-permissions.md#ai-agents)). Those keys work with the REST API (`X-API-Key`)
> and with the MCP server: as `TESTLOOKUP_API_KEY` on stdio, or as the client's bearer credential on the network
> once `TESTLOOKUP_MCP_API_KEY_AUTH=true` is set. A dedicated user, as above, is the alternative.

### Claude Code

Add to your project's `.mcp.json` (or run `claude mcp add`):

```json
{
  "mcpServers": {
    "testlookup": {
      "command": "python",
      "args": ["/absolute/path/to/testlookup/mcp/server.py"],
      "env": {
        "TESTLOOKUP_API_URL": "http://localhost:8000",
        "TESTLOOKUP_API_KEY": "qai_your_api_key_here",
        "TESTLOOKUP_MCP_TOOLSETS": "core,triage"
      }
    }
  }
}
```

To keep the key out of the file, leave `TESTLOOKUP_API_KEY` out of `env` and set it in the environment the client starts from.

### Claude Desktop

Install the [extension](assistant-connectors.md#install-the-extension), one file with the server in it. Or put the same block under `mcpServers` in `claude_desktop_config.json` (**Settings → Developer → Edit Config**).

### Cursor

Same block in `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global).

### VS Code

Add to `.mcp.json` at the root of the folder you open in VS Code. Claude Code reads the same file, so one file serves both:

```json
{
  "mcpServers": {
    "testlookup": {
      "type": "stdio",
      "command": "python",
      "args": ["/absolute/path/to/testlookup/mcp/server.py"],
      "env": {
        "TESTLOOKUP_API_URL": "http://localhost:8000",
        "TESTLOOKUP_API_KEY": "${TESTLOOKUP_API_KEY}",
        "TESTLOOKUP_MCP_TOOLSETS": "core,triage"
      },
      "tools": ["*"]
    }
  }
}
```

`${TESTLOOKUP_API_KEY}` takes the key from the environment VS Code was started in, so it stays out of the file. On Windows, write the path with forward slashes. To have TestLookup in every folder, put the block in `~/.copilot/mcp-config.json` instead.

Trust the folder when VS Code asks; it starts no server in a folder you have not trusted. Then run **Chat: Open Customizations** from the Command Palette: **MCP Servers** starts the server and shows its output, and **Tools** lists its tools and turns them on or off.

An older setup in `.vscode/mcp.json` names the top-level key `servers` instead of `mcpServers` and writes `${env:TESTLOOKUP_API_KEY}`. It still works, but VS Code keeps that format only for its Local agent mode, which it plans to remove in February 2027.

These steps follow [VS Code's documentation](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) of 15 December 2026. `.mcp.json` and `.vscode/mcp.json` were tried in VS Code 1.151.1, which listed the tools and called two of them; that trial passed a user name and a password the same way, before this guide moved to a key. Neither was tried from a Copilot chat.

### Networked / CI agents

```json
{
  "mcpServers": {
    "testlookup": {
      "type": "http",
      "url": "https://your-host/mcp",
      "headers": { "Authorization": "Bearer ${TESTLOOKUP_MCP_TOKEN}" }
    }
  }
}
```

Set `TESTLOOKUP_MCP_TOKEN` to the credential in the environment the client starts from; the file names the variable and the credential stays out of it. It is sent with every request: an API key when the server runs with `TESTLOOKUP_MCP_API_KEY_AUTH=true`, otherwise an access token, which lasts 30 minutes. `TESTLOOKUP_ACCESS_TOKEN`, the name this guide used before, still works: the server reads only the header. A client that only speaks SSE uses `https://your-host/sse` and must send the credential on both `/sse` and `/messages/`; reconnect after rotating it. The server refuses an absent, expired, revoked, or cross-session credential.

| Variable | Default | Purpose |
|---|---|---|
| `TESTLOOKUP_API_URL` | `http://localhost:8000` | Backend URL; the address you open TestLookup at works too |
| `TESTLOOKUP_API_KEY` | — | Local stdio: the API key the server calls the backend with |
| `TESTLOOKUP_USERNAME` / `TESTLOOKUP_PASSWORD` | — | Local stdio login only, in place of a key. Set them in the environment, never in a client's file |
| `TESTLOOKUP_MCP_TOOLSETS` | `core` | Which tool sets are loaded: `core`, `triage`, `test-management`, `admin`, separated by commas, or `all` |
| `TESTLOOKUP_REQUEST_TIMEOUT` | `120.0` | HTTP timeout (seconds) |

## Security model: RBAC and audit

The MCP server holds **no privileges of its own** — every tool call becomes a REST call authenticated as the stdio user or the network caller's bearer token, and the backend enforces role and project membership server-side exactly as it does for the web UI:

- Quarantine writes (propose / approve / reject / release / promote) require **QA_LEAD+**; direct defect submission in TestLookup requires **QA_ENGINEER+**; reassignment requires **QA_LEAD/ADMIN on the failure's project**. An agent logged in as a VIEWER simply gets a 403 — the tools surface the backend's verdict rather than working around it.
- Every write lands in the audit trail under the agent's user id (quarantine transitions write settings-audit entries; corrections write `ai_feedback` rows; defects record their creator), so "what did the agent do last night?" is answerable from **Admin → Security & access → Audit dashboard**.
- Humans stay in the loop by design: `propose_quarantine` files a *proposal* for QA Lead review (it cannot quarantine directly), `preview_defect` files nothing (it returns a preview and the address of the TestLookup page where a signed-in person files the defect), and `promote_ready_quarantines` defaults to a dry-run.
- Sensitive writes need a browser approval first: `approve_quarantine`, `reject_quarantine`, `release_quarantine`, `promote_ready_quarantines` (when not a dry run), `correct_classification`, `assign_failure`, `set_transition_policy`, `record_fix_outcome`, `invoke_agent`, `generate_compliance_pack`, `get_release_gate` (with `evaluate=true`), `create_share_link` and `request_pr_drafts`. The first call changes nothing and returns a review URL and an `approval_id`. A person opens the URL in a signed-in browser session and approves with a fresh MFA code; the agent then repeats the call with the same arguments and the `approval_id`. In the recipes below, each of these steps includes that approval. See [mcp/README.md](../mcp/README.md).

Modern and legacy MCP clients receive the same normal `pending_human_review` result from `preview_defect`; neither receives a server-initiated prompt. Even if a client can synthesize an acceptance, TestLookup ignores it because only the signed-in application's **Create Jira issue** submission can reach Jira or a defect webhook.

---

## Recipe 1 — Triage the latest run

> **Prompt:** "Last night's CI run for *payments-service* is red. Triage it: what actually broke, what's just flaky, and who should look at each real failure?"

**What fires:**

1. `list_projects` → resolve the project id.
2. `list_test_runs` → find the latest run.
3. `get_run_intelligence` — AI summary, clusters, risk score in one call.
4. `get_failure_clusters` — group the failures by root cause.
5. `get_flaky_tests` / `list_quarantine_requests` — separate known-flaky from real.
6. For each real failure: `get_assignment_options` → `assign_failure` to route it to the suite owner or the engineer you name (after the browser approval).

**Outcome:** a cluster-by-cluster verdict ("1 product bug, 2 infra failures, 3 known-flaky") and the real failures sitting in the right people's [Inboxes](../frontend/src/content/guide/inbox.md).

## Recipe 2 — Investigate a cluster and correct a bad classification

> **Prompt:** "Dig into the `ConnectionResetError` cluster in run #482. The AI labelled it INFRASTRUCTURE but I think the new connection-pool change is a product bug — verify and fix the classification."

**What fires:**

1. `get_failure_clusters` / `get_deep_findings` on the run — the cluster's representative errors.
2. `get_test_case` (with `include_steps=True`) — the exact failing assertion and stack trace.
3. `trigger_ai_analysis` — fresh root-cause pass if the evidence is stale.
4. `correct_classification(project_id, fingerprint, corrected_category="PRODUCT_BUG", comment=...)` — overrides the verdict, once a person has approved it in the browser.

**Outcome:** the analysis row now says PRODUCT_BUG, the stale verdict is evicted from the analysis cache so similar failures aren't mislabelled, and the correction is stored as a human label for the ML classifier's next training run, nightly or **Train now** ([how the ML classifier learns](ai-features.md#how-the-ml-classifier-learns)).

## Recipe 3 — Quarantine a flaky test and file the Jira ticket

> **Prompt:** "`test_checkout_retries` has flipped 6 times this week. Propose it for quarantine with the flip history as rationale, and file a Jira bug so it doesn't get lost."

**What fires:**

1. `get_flaky_tests` / `get_test_step_flips` — gather the flip evidence.
2. `propose_quarantine(project_id, fingerprint, reason="flipped 6x over 40 runs this week, step 'submit order' is the flicker point")` — files a **proposal**; the test stays in rotation until a QA Lead approves.
3. `approve_quarantine(request_id)` — *if* your agent user is a QA Lead and you tell it to approve, and a person then confirms it in the browser with an MFA code; otherwise the proposal waits in the [review queue](flaky-tests.md#the-quarantine-workflow).
4. `preview_defect(project_id, fingerprint=...)` — files nothing. It shows you the prefilled Jira summary/description and whether an open ticket already exists (dedup), and returns `pending_human_review`, the normalized proposal and `file_defect_url`, the address of the TestLookup page where a person files it. It sends no Jira or webhook write.
5. Open `file_defect_url`, sign in, find the failing test on **Failures**, open **Create Jira issue**, compare the fresh application preview, and submit there. The application applies deduplication, so it may add a recurrence comment instead of filing a duplicate.

**Outcome:** the test is out of your release signal (once approved), and a person can create a deduplicated Jira ticket through TestLookup's normal reviewed flow. MCP cannot file it unattended, and client prompt acceptance is never approval.

## Recipe 4 — Release-readiness Q&A before a deploy

> **Prompt:** "We want to release 2.9.0 at 3pm. Is run #519 safe? If it's a conditional go, what exactly is the condition — and is anything in the failure list quarantined?"

**What fires:**

1. `check_run_release_readiness(run_id)` — GO / CONDITIONAL_GO / NO_GO with risk score and blocking issues.
2. `check_release_readiness(project_id)` — the wider project-window rollup.
3. `get_decision_trail(run_id)` — *why* the AI reached each verdict, engine by engine.
4. The `testlookup://projects/{id}/quarantine-manifest` resource — which failures are quarantine-excused.
5. `get_dashboard_metrics` / `get_test_trends` — trend context ("worse than yesterday?").

**Outcome:** a sourced go/no-go answer you can paste into the release channel — this recipe is read-only by design. See [Release gates](release-gates.md) for how the verdict is computed.

## Recipe 5 — Weekly flaky-debt review

> **Prompt:** "It's Friday. Review our flaky debt: what's quarantined and stale past its SLA, what's ready to come back, and release the ones that have proven themselves. Then make sure quarantine-lifecycle notifications are on."

**What fires:**

1. `get_quarantine_stats` + `list_quarantine_requests(live_only=True)` — the current debt, including `stale` (past the SLA) and `ready_to_promote` (hit the consecutive-pass threshold) flags.
2. The `testlookup://projects/{id}/quarantine-manifest` resource — the same lifecycle flags as CI sees them.
3. `promote_ready_quarantines(project_id, dry_run=True)` — lists the promotion candidates with their pass streaks. **Review this with the human.**
4. `promote_ready_quarantines(project_id, dry_run=False)` — releases them after the browser approval (max 10 per call, each reported individually); or `release_quarantine(request_id, reason)` for hand-picked ones.
5. For stale entries: `list_defects`, then `preview_defect` for each, and a person files it in TestLookup at the address the tool returns, to make sure each has an owner and a ticket.
6. `get_transition_policy` → `set_transition_policy(project_id, enabled_events=[..., "test.quarantine_stale", "test.ready_to_unquarantine"])` — so next week's review starts from notifications instead of a manual sweep.

**Outcome:** recovered tests back in rotation, stale quarantines escalated with tickets, and the team subscribed to the lifecycle events that keep the debt visible. Background: [Quarantine policy and CI gating](flaky-tests.md).

## Recipe 6 — Investigate a regression end-to-end

> **Prompt:** "Run #612 went red after the 14:20 deploy. Run the Investigator on it, tell me what it concludes, and act on the verdict — but show me before you change anything."

**What fires:**

1. `start_investigation(run_id)` — launches the shadow-mode hypothesis-loop Investigator. The tool's failure modes are answers, not errors: a **409** means one is already running (its id is in the detail — poll that instead), a **403** means the project's agent policy has the Investigator disabled (a QA Lead can enable it), a **429** means today's investigation budget is spent.
2. Poll `get_investigation(investigation_id)` until the status is terminal — you get the five hypothesis boards (infra / commit onset / environment drift / known-flaky / regression) filling in with confidence scores and evidence as they are weighed.
3. Read the verdict: `primary_cause`, `confidence`, a narrative, and `recommended_actions`. The `testlookup://runs/{run_id}/investigation` resource carries the same detail as passive context for follow-up questions.
4. **The Investigator never acts — you do**, via the existing write tools, with the human confirming:
   - verdict `known_flaky` → `propose_quarantine` with the investigation's evidence as the reason;
   - verdict `regression` → `preview_defect(...)` for the preview and the address where the human files the defect in TestLookup, before assigning the failure;
   - verdict `infra`/`environment` → `correct_classification` on any failure the fast path mislabelled as a product bug.
5. `list_investigations(project_id)` — the project's recent investigations, for "did we already investigate this yesterday?" checks (the full governance ledger lives in the UI's agent pages).

**Outcome:** a budgeted, auditable diagnosis (every investigation is logged in the agent-runs ledger with its prompt versions and spend) and human-approved actions taken on it — the agent boundary stays exactly at the shadow line.

## Recipe 7 — Fix a flaky test and close the loop

> **Prompt:** "Use the `fix_this_flaky_test` prompt for fingerprint `a1b2c3d4e5f60718` in *payments-service* — I want it actually fixed, not parked."

This is the packaged **`fix_this_flaky_test` prompt** (pass `project_id` + `fingerprint`); it walks any MCP agent through the whole loop, or you can drive the phases yourself:

1. **Evidence:** `get_flaky_tests` → `get_test_case(include_steps=True)` on a failing occurrence → `get_test_step_flips` (the flickering step is usually the bug). If a recent red run exists, `start_investigation` → `get_investigation` for the hypothesis-weighed verdict.
2. **History:** `list_quarantine_requests` + `get_defects` — earlier quarantines or a "resolved" ticket that recurred mean the previous diagnosis didn't hold.
3. **Containment:** `propose_quarantine` with the flip evidence (a proposal for QA Lead review — the test stays in rotation until approved), unless it's already quarantined.
4. **The actual fix (your coding agent's job, outside TestLookup):** reproduce in a loop, fix the root cause — await/poll over sleeps, isolate shared state, pin nondeterministic inputs; no blind retries — and merge through normal review.
5. **Close the loop:** once merged and verified green, `record_fix_outcome(project_id, fingerprint, outcome="fixed", reference="org/repo#734")`. If the fix didn't hold, record `not_fixed` or `reverted` — the negative signal is just as valuable. The outcome lands as an `ai_feedback` row (source `fix_outcome`) that the [feedback label system](../architecture/AI_EVALUATION.md) buckets as **human_indirect**: it informs the next classifier training cycle but never outranks an explicit human correction.
6. If the diagnosis category itself was wrong, also `correct_classification`; when the test has proven stable, `release_quarantine` (or let pass-streak promotion return it).

**Outcome:** the test is genuinely fixed, the quarantine debt shrinks instead of growing, and the classifier learned from a verified real-world outcome — the fix loop feeds the triage loop.

---

## Tips

- **Start every session with `health_check`** — it verifies connectivity and reports per-dependency backend health.
- **Fingerprints are the lingua franca.** Failure, flaky, and quarantine tools all identify tests by the stable fingerprint (`sha256(class::test)[:16]`) shown in their output — pass it between tools verbatim.
- **Prefer dry runs in prompts.** Phrasing like "show me what you *would* release" maps onto `promote_ready_quarantines`' `dry_run` parameter and onto `preview_defect`, and keeps the human-approval step meaningful.
- **Write-tool results are structured.** Failures come back as `{ok: false, status_code, detail}` with the backend's real reason (role missing, state conflict, validation) — an agent can read `detail` and tell you exactly what it wasn't allowed to do.
