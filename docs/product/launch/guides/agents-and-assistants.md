# Automate analysis with agent workflows and AI assistants

Main source: for the MCP server's settings and tools, [mcp/README.md](../../../../mcp/README.md); for the CLI's commands, [cli/README.md](../../../../cli/README.md); for connecting one assistant, [assistant-connectors.md](../../../../user-guide/assistant-connectors.md). This guide is the tutorial.

TestLookup is an open-source software test intelligence product. This guide shows what it analyses on its own after each upload, which workflows you can start yourself, how a person reviews the output, and how to drive all of it from an AI assistant, a CI job or a script. Most of it works with no language model. Each section says where a model is needed and what you get without one.

![Three ways to automate TestLookup, compared by how they sign in, read, write and get approval: the MCP server for AI assistants, where 16 tools wait for a person; the testlookup CLI for CI jobs; and the REST API for your own integration. All three end at the TestLookup API, which checks role, project and key scope on every call and records changes in the activity log.](../diagrams/agents-and-assistants.webp)

*The three automation surfaces, how each one signs in, and what each one may change.*

## What you need

- A running TestLookup instance and a project with at least one uploaded run. The examples use `https://testlookup.example.com` and `<project-id>`.
- A role. Reading pipeline runs and reports is open to every signed-in role. Starting a workflow needs **QA Engineer** or higher. Accepting or rejecting AI output, approving a quarantine, changing agent policies and the **Agent activity** and **AI agents** pages need **QA Lead** or higher. Registering an agent identity and the **Review gate** page need **Admin**.
- The **Admin** entry in the sidebar is shown to a QA Lead and an Admin only. Where this guide says **Admin**, then a page name, a QA Engineer opens the page by its address instead, when the page is open to that role.
- For the command line: the `testlookup` CLI, installed from a clone of the repository, and an API key. Create a key from the account menu at the top right: **My profile**, then **My API keys** (`/settings/my-api-keys`). It needs **QA Engineer** or higher. See [the developer guide](../getting-started/developer-sdet.md).
- For an AI assistant: the MCP server in `mcp/`, run from a clone or as the `mcp` service of the Compose stack, and a TestLookup user account for the assistant.
- A language model is optional. With none configured, the pipelines run on rules and stored data. Ask AI, model-written summaries, the Fixer and model-drafted test cases do need one. See [Set up AI analysis](ai-and-llm-setup.md).

## How it works

TestLookup has four kinds of automation. They are separate, and it helps to keep them apart:

- **Pipelines** are fixed sequences of analysis stages that run on one test run. The server starts one after every upload. You can start others.
- **Built-in agents**, the Investigator and the Fixer, work inside TestLookup under a policy that a QA Lead sets per project.
- **Ask AI** is a chat page that answers questions about a project by reading its data.
- **Outside callers** are your assistants, CI jobs and scripts. They reach TestLookup through the MCP server, the CLI or the REST API, as the diagram shows.

Every outside caller ends at the same API. The API checks the caller's role, project membership and key scope on each request. The MCP server adds one more step for sixteen tools that change data: a person must approve the exact action in the browser.

## 1. See what runs after every upload

When an upload is ingested, TestLookup queues the standard pipeline for the run. The app calls it **Offline Pipeline**. It has five stages. The second and third run side by side:

| Stage | What it does | Needs a model? |
|---|---|---|
| `ingestion` | Counts the stored results and prepares the failed tests for analysis. | No |
| `anomaly_detection` | Finds new failures and unusual patterns against earlier runs. | No |
| `root_cause_analysis` | Gives each failure a category, a cause and a confidence. | No. Rules or the trained classifier answer when no model is reachable. |
| `summary` | Writes the run summary shown on the run page. | No. A template built from the stored results is used when no model is reachable. |
| `triage` | Opens or updates an internal defect for analysed failures that meet the confidence threshold. With Jira configured and offline mode off, it can also ask for a Jira issue, which waits for a person's approval by default. | No. It is skipped when no failure qualifies. |

With no model, the summary ends with "This summary was built from the stored results; no language model is in use."

The analysis mode decides which engine the stages use. In **Auto** mode the server picks the best engine that is available and records the reason on the pipeline. An Admin sets the mode under **Admin → AI → AI configuration**.

One more thing can follow the pipeline without anyone asking:

- **The Investigator** starts when a run has newly failing tests. It tests five explanations (infrastructure, commit, environment, known flaky, regression) against the run's evidence and names a primary cause with a confidence. The verdict comes from fixed rules. A model, when one is available, may re-weigh each explanation once and write the narrative. By default a project gets at most 10 investigations a day. Past that, an automatic start is skipped.

Two things happen only after someone starts a deep investigation (section 2). The Investigator also starts when that run's recommendation is NO_GO. And the flaky stage can create a **quarantine proposal** for a test that flips between pass and fail. A QA Lead still approves it. See [Detect, score and quarantine flaky tests](flaky-tests.md).

To skip the pipeline and the automatic investigation for one upload, add `--no-ai` to `testlookup upload file`.

## 2. Start a workflow yourself

Each workflow below is a button in the app. The role is the minimum.

| Workflow | Where | Role | Without a model |
|---|---|---|---|
| Re-run the pipeline | Run page, **Analyse** menu, **Trigger pipeline**. Or **Pipeline runs** (`/agents`), **Analyse**. | QA Engineer | Same result as section 1. |
| Deep investigation | Run page, **Analyse** menu, **Deep investigation**, or **Deep analyse** on the run's **Analysis** tab. Or the **Root cause** page, **Deep analyse**. | QA Engineer | Completes. Every stage has a rule-based fallback. |
| Investigator | **Root cause** page, **Investigate this run**. | QA Engineer | Completes with a rule-based verdict. |
| One agent on one run | **Pipeline runs**, **Try an agent**. | QA Engineer | Depends on the agent. |
| Root cause of one failure | A failure's panel, **Analyse Root Cause** or **Analyse again**. | QA Engineer | Rules or the trained classifier answer. |
| Draft release phases from a PRD | **Releases**, a release, **Draft from a PRD…** | QA Lead | The heading parser drafts the phases. |
| Generate test cases | **Test cases**, **AI Generate**. | Tester | Needs a model. |
| The Fixer | **Admin → AI → AI agents**, Fixer card, **Run now**. | QA Lead in the app. The API route `POST /api/v1/projects/<project-id>/fixer/run` accepts a project QA Engineer. | Does nothing. |

Notes on each:

- **Deep investigation** runs the **Deep Pipeline**: 20 stages. Among others it adds `failure_clustering`, `contract_validation`, `log_intelligence`, `regression_watchman`, `change_ownership`, `gap_detection`, `test_health`, `release_risk`, `decision_report` and a critic stage that checks the report. With no model it completes with 0 model calls and a cost of $0.00. It is on by default. An Admin can turn it off under **AI configuration**.
- **The run's recommendation** in that report (GO, CONDITIONAL_GO or NO_GO) is computed by a fixed service from the risk score, pass rate and gate policy. No agents vote on it and no model decides it. A release has its own gate with GO, NO_GO or NOT_EVALUATED. See [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md).
- **Defect commander**, the stage that promotes failure clusters to defects, is off unless its feature flag is turned on for the project.
- **PRD drafting** and **test case generation** are covered in [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md) and [Manage test cases](test-case-management.md). Every generated test case is saved as a draft.
- **The Fixer** is disabled by default. It needs a model, the GitHub integration and a runner, and it only ever opens draft pull requests. See [Detect, score and quarantine flaky tests](flaky-tests.md).

The failure views themselves are described in [Find out why tests failed](failure-analysis.md).

## 3. Track a workflow run

Open **Pipeline runs** (`/agents`). It is in the sidebar: a tab of **Ask AI**, or its own item when Ask AI is not available. Pick a run in **Test suite & build**. The list shows every pipeline for that run with its type, start time, duration and status.

![The Pipeline runs page for build ag-101. Three pipelines are listed: Investigation Pipeline, completed and awaiting review, and Deep Pipeline and Offline Pipeline, both passed. Below, the Agent stages panel shows cost $0.0000 of a $5.00 budget, 0 LLM calls, 2 fallbacks and 0 stage errors, with Graph, Audit and Compare tabs.](images/agents-and-assistants-pipeline-runs.png)

*One run's pipelines, with the cost, model calls and fallbacks of the selected one.*

Select a pipeline to see two things:

- **Run Report**: the summary, key takeaways, next actions and, for a deep run, the decision section.
- **Agent stages**: the cost against the run budget, the number of model calls, fallbacks and stage errors, and three tabs. **Graph** shows each stage with its status, duration, tokens and cost. **Audit** shows the recorded decisions and events with input and output checksums for each stage. **Compare** sets two pipelines side by side.

A QA Engineer gets two actions on a pipeline row. **Retry** resumes a failed run from its last completed stage, or starts a new run if the configuration changed. **Stop** cancels a run that is still in progress.

Each pipeline has limits that are fixed when it starts. The defaults are 30 model calls, 60,000 tokens, $5.00 and 300 seconds of model time per run, a 25-minute deadline, and 5 attempts.

The Investigator and the Fixer have their own ledger. A QA Lead opens **Admin → AI → Agent activity**. Each row shows the agent, its mode, what triggered it, its status, a summary, tokens, cost and duration.

![The Agent Activity page listing four Investigator runs in Shadow mode. Triggers are auto:gate_no_go and auto:newly_failing. All are Completed with a primary cause and confidence in the summary, 0 tokens and $0.00 cost.](images/agents-and-assistants-agent-activity.png)

*Investigator runs that started on their own. With no model configured they used 0 tokens.*

A QA Lead sets each built-in agent's policy under **Admin → AI → AI agents**, on the **Policies** tab: enabled or not, the autonomy mode (**Shadow**, **Suggest** or, for the Investigator, **Act**), and budgets for runs per day, model calls, tokens and seconds per run. The Investigator starts in **Shadow**, which records its findings and changes nothing.

## 4. Review what the AI produced

Open **Inbox**, then the **Approvals** tab. It collects everything that waits for a person: run reports, quarantine proposals, test cases, defects and agent actions.

![The Inbox Approvals tab. Source filters show 8 items: 4 run reports, 1 quarantine proposal, 1 test case, 0 defects and 2 agent actions. Four Investigation Reports are listed as Awaiting review with Accept and Reject. One quarantine proposal for testCheckoutCase03 has Approve, Reject and File defect.](images/agents-and-assistants-inbox-approvals.png)

*The Approvals queue. The quarantine proposal on this page was created by a script through the REST API.*

- A QA Lead clicks **Accept** or **Reject** on a report. Until then the report carries the notice "AI-generated. This report is a draft until a human reviewer accepts it."
- A report from the standard or deep pipeline is not queued when the run resolved to **Rules** mode and no stage called a model. The pipeline settles as **PASSED** with no review request. In **ML** mode it is queued.
- An Investigator report is always queued, even when rules alone produced it, and it carries the same "AI-generated" notice.
- A QA Engineer can **Confirm** or **Correct** the category of a single failure. See [Find out why tests failed](failure-analysis.md).

By default the review is a record, and nothing is held back. An unreviewed report can still be exported, shared and sent. An Admin can change that on **Admin → AI → Review gate**: set a date under **Enforce from**, and from that date unreviewed AI reports stop leaving TestLookup through the 13 channels the page lists. The page also shows how many reports would have been withheld in the last 30 days. The environment setting `REVIEW_GATE_ENFORCED=true` forces enforcement on. Its default is `false`.

## 5. Ask AI about a project

**Ask AI** (`/chat`, in the sidebar under **Assist**) answers questions about the selected project in plain language. It needs a language model. Every role can use it.

- It reads data through ten read-only tools: recent runs, a run's failures, a test's history, a comparison of two builds, flaky tests, quarantine status, failure clusters, the release gate verdict, past failures of the same kind, and counts by failure category.
- It cannot change anything. When its findings point to a next step, it shows up to three suggested actions, such as proposing a quarantine or creating a Jira issue. You carry them out yourself.
- It answers about one project at a time. In **Rules** or **ML** analysis mode a question is refused, because those modes use no language model.
- A turn makes at most 4 rounds of tool calls and is limited to 120 seconds. The default limit is 120 questions per user per hour.
- Conversations are saved per user and listed on the page. They are kept until you delete them, unless the operator sets `CHAT_RETENTION_DAYS`.
- The feature flag `ask_ai_chat` is on by default. The sidebar entry also needs an analysis mode that can use a model.

With no model the page opens with its example prompts and a list of recent runs.

## 6. Connect an AI assistant with the MCP server

The MCP server lets an assistant or coding agent call TestLookup. It has 92 tools (69 read-only, 23 that write), 11 resources and 7 prompts; 24 read-only tools are loaded by default, and a setting loads the rest (**Tool sets**, below). Every tool call becomes a REST call as a TestLookup user, so the assistant sees and changes only what that user may.

**Start it.** From a clone:

```bash
pip install -r mcp/requirements.txt
python mcp/server.py                          # stdio, for a local client
python mcp/server.py --transport http --port 8002  # Streamable HTTP at /mcp and SSE at /sse, for a networked client
```

The Compose stack also runs it as the `mcp` service, published on `127.0.0.1:8002` with Streamable HTTP at `/mcp` and SSE at `/sse`.

**Sign in.** The server acts as the caller: a TestLookup user, or an API key.

- stdio: set `TESTLOOKUP_API_KEY` to a key created under **Admin → Account → My API keys**. A key can be limited to reading, bound to one project and given an expiry. `TESTLOOKUP_USERNAME` and `TESTLOOKUP_PASSWORD` work in its place for a server on your own machine: the server signs in on the first call and keeps the session token in memory. Set them in the environment the client starts from. A password is never written into a client's file.
- Network: send `Authorization: Bearer <credential>` on every request. The server checks it with the API each time. Access tokens last 30 minutes. An API key, an agent identity's key included, is accepted once the server runs with `TESTLOOKUP_MCP_API_KEY_AUTH=true`.
- Give each assistant its own user or key with the least access that does its job: a key with the `project:read` scope to answer questions, QA Lead if it must propose quarantines.

**Configure a desktop assistant** (stdio). Most clients take this block:

```json
{
  "mcpServers": {
    "testlookup": {
      "command": "python",
      "args": ["/absolute/path/to/testlookup/mcp/server.py"],
      "env": {
        "TESTLOOKUP_API_URL": "https://testlookup.example.com",
        "TESTLOOKUP_API_KEY": "qai_your_api_key_here",
        "TESTLOOKUP_MCP_READ_ONLY": "true"
      }
    }
  }
}
```

The block starts read-only; remove `TESTLOOKUP_MCP_READ_ONLY` to allow the writes the key permits. To keep the key out of the file, leave `TESTLOOKUP_API_KEY` out of `env` and set it in the environment the client starts from.

**Configure a coding agent over the network** (Streamable HTTP):

```json
{
  "mcpServers": {
    "testlookup": {
      "type": "http",
      "url": "https://testlookup-mcp.example.com/mcp",
      "headers": { "Authorization": "Bearer ${TESTLOOKUP_MCP_TOKEN}" }
    }
  }
}
```

Set `TESTLOOKUP_MCP_TOKEN` in your shell to the key, or to an access token where the server does not accept keys. The file names the variable, and the credential stays out of it. `TESTLOOKUP_ACCESS_TOKEN`, the name this guide used before, still works: the server reads only the header.

The file that holds the block depends on the client, and some clients name the top-level key `servers`. `mcp/README.md` lists the common ones. For a network transport, set `TESTLOOKUP_MCP_ALLOWED_HOSTS` to your public host name. The default allows loopback only.

**Tool sets.** `TESTLOOKUP_MCP_TOOLSETS` chooses which tools the server loads. Left unset, it loads `core` only. Name more sets separated by commas, for example `core,triage`, or `all`. `core` is always loaded. A call to a tool of a set that is not loaded is answered with the set it is in and the setting that loads it.

| Set | Tools | For |
|---|---|---|
| `core` | 24, all read-only | Projects, releases, runs, test results, failures, flaky tests, trends, search and release readiness |
| `triage` | 37 | More about one run, AI analysis and its history, investigations, defect previews, quarantine, assignment, classification feedback, notification policy, share links |
| `test-management` | 10 | Test cases, test plans and their runs, and test drafts for pull requests |
| `admin` | 21 | Sign-in, project creation, release gates and other governance, LLM cost, compliance packs, agents and the activity log |

The lists below cover every set.

**Read tools.** These answer directly:

| Area | Tools |
|---|---|
| Session | `whoami`, `health_check` |
| Projects and runs | `list_projects`, `get_project`, `list_releases`, `list_test_runs`, `get_run_details`, `list_test_cases`, `get_test_case`, `get_test_step_flips`, `get_run_timing` |
| Metrics | `get_dashboard_metrics`, `get_test_trends`, `get_flaky_tests`, `get_failure_categories`, `get_top_failing_tests`, `get_coverage_report`, `get_chart_data`, `get_execution_metrics` |
| Analysis | `get_ai_analysis_summary`, `get_run_intelligence`, `get_run_summary`, `get_ai_history`, `diff_ai_versions`, `compare_ai_with_previous`, `get_pipeline_status`, `get_failure_clusters`, `get_deep_findings`, `get_investigation`, `list_investigations` |
| Agents and reviews | `list_agents`, `get_agent`, `get_agent_invocation`, `list_agent_actions`, `list_pending_reviews` |
| Search | `search_tests`, `search_test_cases`, `global_search`; `search` and `fetch` for ChatGPT's deep research and company knowledge |
| Release | `get_release_gate`, `check_release_readiness`, `check_run_release_readiness`, `get_decision_trail`, `list_release_gate_policies` |
| Quarantine and defects | `list_quarantine_requests`, `get_quarantine_stats`, `get_defects`, `list_defects`, `preview_defect` |
| Activity and settings | `list_project_activity`, `get_activity_event`, `list_saved_views`, `list_digest_subscriptions`, `list_ownership_rules`, `list_feature_flags`, `check_feature_flag`, `get_assignment_options`, `get_transition_policy` |
| Test management | `list_managed_test_cases`, `get_managed_test_case`, `list_test_plans`, `get_test_plan_run` |
| Pull request drafts | `list_pull_requests`, `get_pr_draft_status` |
| Compliance packs | `list_compliance_packs`, `verify_compliance_pack` |
| Usage | `get_billing_overview`, `get_project_llm_usage`, `get_project_llm_quota` |

`get_coverage_report` reports which tests ran in each suite. It is not code coverage.

`whoami` says which account the connection uses, what it may do and which tool sets are loaded. `login` signs a stdio session in when no key or account is configured; the server counts it with the tools that write, although it changes nothing in TestLookup.

**Tools that write directly (6).** `create_project`, `trigger_ai_analysis`, `trigger_deep_analysis`, `refresh_intelligence`, `start_investigation` and `propose_quarantine`. They start analysis or create a proposal. `create_project` and `propose_quarantine` need an account with the QA Lead role. `trigger_ai_analysis`, `trigger_deep_analysis` and `start_investigation` need QA Engineer. `refresh_intelligence` needs only read access to the run, so any project member can call it. A quarantine proposal still waits for a QA Lead's approval.

**Tools that wait for approval (16).** `invoke_agent`, `assign_failure`, `generate_compliance_pack`, `correct_classification`, `record_fix_outcome`, `set_transition_policy`, `approve_quarantine`, `reject_quarantine`, `release_quarantine`, `promote_ready_quarantines` (when `dry_run` is false), `get_release_gate` (only with `evaluate=true`), `create_share_link`, `request_pr_drafts`, `create_draft_test_case`, `propose_test_case_edit` and `record_test_result`.

The approval works like this:

1. The assistant calls the tool. Nothing changes. It gets back an `approval_id`, a `review_url` and an expiry time 5 minutes ahead. The approval and the repeated call must both happen before it.
2. A person opens the review page in a separate signed-in browser session, not the one the MCP server uses. An API key cannot decide. It shows the action, the project and the exact arguments, and for a test case or a result also its name and its current values.
3. The person enters a fresh code from their authenticator app and clicks **Approve this exact action**, or clicks **Reject**. An account without MFA cannot approve.
4. The assistant repeats the same call with the same arguments and the `approval_id`. The approval works once. Changed arguments, a second use, an expired approval or a target that changed after the review do nothing.

![The review page for a sensitive MCP action titled Approve quarantine. An amber notice says approval requires MFA and a fresh authenticator code. Fields show status pending, the project, action code quarantine.approve, the expiry time and an argument digest. The exact action data is shown as JSON, followed by an Authenticator code field and the buttons Approve this exact action and Reject.](images/agents-and-assistants-mcp-approval.png)

*The page a person sees before an assistant may approve a quarantine.*

Both accounts need the role of the action in that project: the assistant's account to propose and to repeat the call, and the person's account to approve. That is QA Engineer for `invoke_agent`, `correct_classification`, `record_fix_outcome`, `request_pr_drafts`, `create_draft_test_case`, `propose_test_case_edit` and `record_test_result`, and QA Lead for the other nine. The person who runs the assistant may also be the approver, as long as the approval comes from a separate browser session with MFA.

**`preview_defect` only previews.** It returns the defect that would be filed, the status `pending_human_review` and `file_defect_url`, the address of the TestLookup page where a signed-in person files it. No MCP tool creates a Jira issue. The tool was named `create_defect` before and took a `dry_run` argument; a call to the old name is answered with the new one.

**Read-only mode.** Set `TESTLOOKUP_MCP_READ_ONLY=true` and the server refuses every call that would change data and says so. Structured results carry the code `read_only`. `TESTLOOKUP_MCP_DISABLED_TOOLS` removes named tools.

## 7. Give an agent its own identity

An agent identity is an account for a program. It has a person who answers for it, and it expires.

An Admin opens **Admin → AI → AI agents**, then the **Agent identities** tab, and clicks **Register an agent**. The form asks for a **Name**, a **Sponsor**, a **Purpose**, the **Projects** and the **Permissions in those projects**. Then **New key** creates a key for one project with chosen scopes. The key is shown once. A QA Lead can open the tab too. It lists the agents that person sponsors, and the sponsor can create and revoke their keys.

![The Agent identities tab with one registered agent named Nightly triage bot. It is Active and shows its sponsor, an expiry date 90 days ahead, one active key, its purpose, and its permission in the Mobile Banking App project. Buttons are Register an agent, Revoke all agents, New key and Revoke.](images/agents-and-assistants-agent-identities.png)

*A registered agent with one key. The sponsor or an Admin can revoke it at any time.*

- A registration lasts 90 days by default and 365 at most. A key lasts 7 days by default and 30 at most.
- A key is bound to one project. Its scopes can be `project:read`, `project:write` and `stream:write`. It can never hold `project:admin`.
- The agent never holds more than its sponsor. If the sponsor loses access to the project or is deactivated, the agent's keys stop working.
- The agent ranks as a Viewer. It cannot approve, sign, decide a release, administer or create keys.
- Its calls appear in the project activity log as API key actions under the agent's name.
- **Revoke** stops one agent. **Revoke all agents** stops every one. The feature flag `agent_principals` is on by default, and turning it off also stops every agent key.

An agent key with `project:read` and `project:write` can read the project's runs, quarantine list and run intelligence, request a run comparison report and open an Ask AI session. Starting a pipeline, a deep investigation or an Investigator run, uploading a result file and proposing a quarantine are refused with a role message, even with the matching permissions granted. The tab's introduction says an agent's writes wait for a person to approve them. In this version there is no such step for agent keys: the writes listed above are refused outright.

Plan on an agent identity for reading today. For a script that must upload or propose, use an API key of a person with the right role. Two write paths are open to an agent: streaming ingest, with a `stream:write` key and the `run.ingest` permission, and asking for pull request test drafts, with a `project:write` key and the `testcase.request_drafts` permission, in a project that allows it.

## Reading the numbers

- **Cost / budget** on **Pipeline runs**: money spent on model calls by the selected pipeline, against its limit. $0.0000 means no model was called.
- **LLM calls**: model calls the pipeline made. 0 with a completed pipeline means every stage used rules.
- **Fallbacks**: stages that could not produce a full answer and returned a rule-based or "not enough evidence" result instead. It is not an error count.
- **Stage errors**: stages that failed.
- **Audit · N gaps**: items the audit record does not hold for this pipeline. The run is still listed in full.
- **Tokens** and **Cost** on **Agent activity**: model usage of one Investigator or Fixer run.
- **Confidence** in an Investigator summary: a score from 0 to 100 for the primary cause. A value computed by rules alone is recorded with the basis `heuristic_estimate`.

## Automate it

The CLI and the REST API use the same API keys. Send a key as `X-API-Key`, or set `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY` for the CLI. A key acts with its owner's role, narrowed by its scopes: `project:read` to read, `project:write` to upload and start analysis, `project:admin` for QA Lead actions.

### Recipe 1: upload, wait and gate a CI job

Use a key with `project:read` and `project:write`, owned by a QA Engineer or higher.

```bash
export TESTLOOKUP_URL=https://testlookup.example.com
export TESTLOOKUP_API_KEY=qai_your_api_key_here

RUN_ID=$(testlookup upload file results/junit.xml \
  --project <project-id> --build "$BUILD_NUMBER" \
  --idempotency-key "$BUILD_NUMBER-junit" --wait -o json \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['run_id'])")

testlookup ci-verdict --run "$RUN_ID" --project <project-id>
```

`--wait` returns when the results are stored. The JSON holds `run_id`, `state` and the result counts. Repeating the upload with the same `--idempotency-key` and the same file returns the first run and creates no second one. `ci-verdict` exits 0 when the only failures are quarantined tests, 1 when a real failure remains, and 2 on an error.

To gate on a whole release, use `testlookup release gate "<release name>" --project <project-id>`. It exits 0 for GO, 1 for NO_GO, 3 when the release has no verdict yet, and 2 on an error. To add a deeper analysis, run `testlookup deep start <run-id>` and read it later with `testlookup deep status <run-id>` or `testlookup intelligence show <run-id>`.

### Recipe 2: let an assistant read a release verdict

With the MCP server connected, ask the assistant whether a release is ready. The tools involved are read tools:

- `get_release_gate(release="<release name>", project="<project-id>")` returns the stored verdict (GO, NO_GO or NOT_EVALUATED), the pass rate, the blockers and when it was decided. For a release that was never evaluated it returns `evaluated: false`.
- `check_release_readiness(project_id="<project-id>")` reports each in-progress release as evaluated, unevaluated or unavailable, or as stale when you pass `max_age_hours`.
- `get_run_intelligence(run_id="<run-id>")` returns one run's summary, clusters and recommendation.

If the assistant asks to record a fresh verdict, it calls `get_release_gate` with `evaluate=true`. That waits for a QA Lead's approval in the browser, as in section 6.

### Recipe 3: propose quarantines from a nightly script

The CLI can list, approve, reject and release quarantines. It has no command to propose one. A script proposes through the REST API with a key that holds `project:admin` and belongs to a QA Lead:

```bash
curl -s "https://testlookup.example.com/api/v1/analytics/flaky-tests?project_id=<project-id>&days=30&limit=20" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY"

curl -s -X POST "https://testlookup.example.com/api/v1/quarantine" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" -H "Content-Type: application/json" \
  -d '{"project_id": "<project-id>", "test_fingerprint": "<test_fingerprint from the list>",
       "test_name": "<test name>", "suite_name": "<suite name>",
       "rationale": {"reason": "Failed 8 of 22 runs in 30 days", "source": "nightly-script"}}'
```

The answer has the status `PROPOSED`. The proposal appears in **Inbox**, **Approvals** and on the **Flaky tests** page, where a QA Lead approves or rejects it. `testlookup quarantine list --project <project-id> --status PROPOSED` shows the open ones. A key with only `project:read` and `project:write` is refused with a message naming the missing `project:admin` scope. An assistant whose account is a QA Lead can do the same with the MCP tool `propose_quarantine`.

To see what your automation did, run `testlookup activity list --project <project-id> --actor-type api_key`.

## Good to know

- **Offline mode.** `AI_OFFLINE_MODE=true` is the default. While it is on, no hosted model is called and outbound integrations such as Jira, Slack and webhooks do nothing. The pipelines still run on rules.
- **Human approval is not mandatory by default.** The review gate records reviews and withholds nothing until an Admin sets an enforcement date or `REVIEW_GATE_ENFORCED=true`.
- **A rule-written report can still show a draft banner.** The deep pipeline's report shows "Draft: awaiting human review" on **Pipeline runs** even when no review request exists for it because no model wrote it.
- **Text from test reports is treated as data.** The root-cause, summary, release-risk and Fixer stages and inline agent input wrap test names, error text and logs in data markers, remove secrets and personal data, and neutralise the marker characters before the text reaches a model. The Investigator and Ask AI redact their inputs without the markers. Output from tools is cut to a length limit, and listed instruction phrases such as "ignore previous instructions" are replaced with `[SANITIZED_INPUT]`. The MCP server wraps report text in `<test-output>` tags with a note that it is data. These measures lower the risk. They do not remove it, so keep the approval step and low-privilege accounts for assistants.
- **Rate limits.** Defaults per user per hour: 120 Ask AI questions, 60 model generations, 120 agent invocations. Ingest allows 200 batches per project per minute. A refused request answers 429 with a `Retry-After` header. The MCP server sets no limit of its own.
- **The approval step is an MCP feature.** A plain REST or CLI call is governed by role and key scope. One optional setting adds to that: `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` makes approving a quarantine, overriding a run's verdict and changing a gate policy refuse API keys. It is off by default. Give automation keys the narrowest scopes that work.
- **Audit.** Changes are recorded in the project activity log with the actor: a person, an API key, a built-in agent or the system. An agent identity's calls are listed as API key actions under the agent's name. Pipeline stages keep input and output checksums. A QA Lead or Admin reads the log under **Admin → Security & access → Activity log**. The Inbox also has an **Activity** tab.
- **An upload can join the active release.** A run that names no release lands in the project's active release when no other rule matches. That marks the release's stored verdict as stale until someone evaluates the gate again. Pass `--release` to choose the release yourself.
- **Nothing here is installed from a package registry.** The CLI and the MCP server are run from a clone of the repository or from the Compose stack.

## Related

- [Getting started for developers and SDETs](../getting-started/developer-sdet.md)
- [Getting started for QA engineers](../getting-started/qa-engineer.md)
- [Find out why tests failed](failure-analysis.md)
- [Detect, score and quarantine flaky tests](flaky-tests.md)
- [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md)
- [Manage test cases](test-case-management.md)
- [Set up AI analysis](ai-and-llm-setup.md)
- [Report on testing and share the results](reports-and-sharing.md)
- [Agent cookbook](../../../../user-guide/agent-cookbook.md)
- [CLI, SDKs and MCP](../../../../user-guide/cli-sdk-mcp.md)
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md)
- [Configuration reference](../../../operations/configuration.md)
- The in-app guides at `/docs/ai-agents` and `/docs/ask-ai` on your instance
