# TestLookup operator and administrator guide

This folder is for the people who **run** a TestLookup instance and **configure** it: platform administrators, QA leads who own projects and policies, and the engineers who wire CI into it.

> **Using TestLookup day to day?** The end-user guide is built into the app: open **? → Documentation** in the top bar, or go to `/docs` on your instance (for example `http://localhost:3000/docs`). Its source is [frontend/src/content/guide/](../frontend/src/content/guide/introduction.md) in this repository. It covers signing in, sending results, runs, the inbox, failures, flaky tests, dashboards, reports, releases, Ask AI and every settings page.

Installing the stack is covered elsewhere: start with [GETTING_STARTED.md](../GETTING_STARTED.md), then the deployment guides under [docs/operations/](../docs/operations/deployment.md). Internals are in [architecture/](../architecture/README.md).

## One main page per subject

Each subject has one main page. Every other page that touches the subject says so in a line that starts **Main source:** and gives only a short summary. Where the main page lives follows from what the reader wants to do:

- **Use a screen** (what a page shows, what a button does, what your role can do): the in-app guide, at `/docs` on your instance, source [frontend/src/content/guide/](../frontend/src/content/guide/introduction.md).
- **Configure and operate** (what a QA lead or administrator sets up, CI wiring, integrations, the rules behind a page, upgrades): this operator guide, with deployment under [docs/operations/](../docs/operations/deployment.md).
- **Learn a job from start to finish**, with screenshots: the launch guides, [by role](../docs/product/launch/getting-started/README.md) and [by task](../docs/product/launch/guides/README.md).
- **Look up every command, tool or setting of a client**: the README beside its code.

| Subject | Main page | Other pages that touch it |
|---|---|---|
| Where to start | [Start here](../README.md#start-here) in the README | [GETTING_STARTED.md](../GETTING_STARTED.md), the in-app guide's Start here |
| Roles: what each role can do, the permission table | In-app guide, [Roles and permissions](../frontend/src/content/guide/roles.md) | [roles-and-permissions.md](roles-and-permissions.md) |
| Roles: giving roles, AI agent identities | [roles-and-permissions.md](roles-and-permissions.md) | In-app guide, Roles and permissions |
| Test management: using **Suites** and **Test cases** | In-app guide, [Test management](../frontend/src/content/guide/test-management.md) | [test-management.md](test-management.md), the launch guide [Manage test cases](../docs/product/launch/guides/test-case-management.md) |
| Test management: the rules, flags, file formats and API behind those pages | [test-management.md](test-management.md) | In-app guide, Test management |
| The CLI | [cli/README.md](../cli/README.md) | [cli-sdk-mcp.md](cli-sdk-mcp.md#the-cli), [getting-results-in.md](getting-results-in.md#3-cli), in-app guide [API, CLI, SDKs and MCP](../frontend/src/content/guide/integrations.md#cli) |
| The MCP server: transports, settings, every tool | [mcp/README.md](../mcp/README.md) | [cli-sdk-mcp.md](cli-sdk-mcp.md#the-mcp-server), in-app guide [API, CLI, SDKs and MCP](../frontend/src/content/guide/integrations.md#mcp-server), the launch guide [agents and assistants](../docs/product/launch/guides/agents-and-assistants.md) and the [MCP article](../docs/product/launch/blog/connecting-an-ai-assistant-with-mcp.md) |
| Connecting an assistant, step by step | [assistant-connectors.md](assistant-connectors.md) | [agent-cookbook.md](agent-cookbook.md) (recipes once connected) |
| The reporter SDKs | [client/README.md](../client/README.md) | [cli-sdk-mcp.md](cli-sdk-mcp.md#the-sdks), [getting-results-in.md](getting-results-in.md#4-live-streaming-sdks) |
| API keys: the two kinds, and which client uses which | In-app guide, [API keys](../frontend/src/content/guide/administration.md#api-keys) | Every page that names a key links there |
| Troubleshooting | In-app guide, [Troubleshooting](../frontend/src/content/guide/troubleshooting.md), the one index by symptom | [troubleshooting.md](troubleshooting.md) (operator-side answers), each guide's own troubleshooting section |
| Terms | In-app guide, [Concepts and terminology](../frontend/src/content/guide/concepts.md), one alphabetical glossary | |

Menu paths are written as on screen, in one form: the sidebar item, the group and the item, joined by arrows in one bold span, for example **Admin → Project → Streaming API keys**. `scripts/check_doc_menu_paths.py` fails a path that is not on screen, in these guides and in what the product itself says (a message of the web app, the API, the CLI or the MCP server). **Admin** is shown to QA leads and administrators; anyone else reaches the **Account** pages through **My profile** in the account menu.

## Guides in this folder

| Guide | What it covers |
|---|---|
| [Roles and permissions](roles-and-permissions.md) | The ten roles (five ranks, four job roles, the AI agent role), extra roles, how access in a project is worked out, what each role can do today, the full permission reference, giving roles, and AI agent identities |
| [Administration & settings](administration.md) | Who can open which settings page, projects and people, SSO and SCIM, MFA and lockout, integrations and notifications, GitHub and GitLab, AI agents, data and storage, retention, backup, restore and upgrades, and the admin checklists |
| [Connecting CI and test frameworks](getting-results-in.md) | Supported report formats, the REST ingest calls, the CLI in a pipeline, live-streaming SDKs, CI context for pull requests, and commit ranges |
| [CLI, SDKs & MCP](cli-sdk-mcp.md) | The `testlookup` CLI, the reporter SDKs and their shared configuration, and the MCP server |
| [Connecting AI assistants](assistant-connectors.md) | Connecting Claude Code, Claude Desktop, Claude custom connectors, Codex and the Claude and OpenAI APIs; the credential to give an assistant; limiting what it can change; what ChatGPT on the web still needs |
| [Agent cookbook](agent-cookbook.md) | Connecting an AI agent (Claude Code, Claude Desktop, Cursor) to the MCP server, the write-tool safety model, and worked triage recipes |
| [AI configuration](ai-features.md) | Analysis modes and providers, the confidence gate, Ask AI server settings, the LLM cost budget, AI evaluation, the human review gate, and how the ML classifier learns |
| [Quarantine policy and CI gating](flaky-tests.md) | Turning on quarantine proposals, the quarantine manifest, and failing CI only on real (non-quarantined) failures with `testlookup ci-verdict` |
| [Gate policies and CI gating](release-gates.md) | Writing release-gate policies, overrides, release phase enforcement, and blocking a pipeline on the verdict |
| [Issue trackers and defect automation](defects.md) | Jira one-click issues, recurrence de-duplication and status sync, the outbound-webhook fallback, and automatic defect promotion |
| [Test catalog governance and ownership](test-management.md) | The authored test-case lifecycle and its flag, ownership rules, the auto-assignment chain, and the default QA lead |
| [Draft tests from GitHub](pull-request-drafts.md) | Project opt-in, delivery, evidence review, acceptance measures and troubleshooting |
| [Report changes from CI](build-reported-changes.md) | Offline snapshot uploads from Jenkins, GitLab CI and Bitbucket Pipelines |
| [Knowledge base & test generation](knowledge-base.md) | Registering knowledge sources and generating grounded, cited test cases |
| [Fixer](fixer.md) | The agent that proposes validated fixes for flaky tests as draft pull requests |
| [Compliance & governance](compliance.md) | Compliance packs and the SOC 2 / GDPR / HIPAA control-family mapping, with its limits |
| [Sizing & capacity](sizing.md) | Reference hardware profiles, per-service CPU and memory, and disk-growth math for retention planning |
| [Air-gapped install](air-gapped-install.md) | Building and importing the offline bundle for Compose, Kubernetes and OpenShift |
| [Offline model pack](offline-model-pack.md) | Side-loading the local LLM and embedding models into an air-gapped deployment |
| [Troubleshooting](troubleshooting.md) | Operator-side symptoms: workers and queues, integrations that do not fire, AI features that are unavailable, stale bundles |

Four older pages moved into the in-app guide and now only point there: [dashboards.md](dashboards.md), [working-with-runs.md](working-with-runs.md), [triaging-failures.md](triaging-failures.md) and [value-metrics.md](value-metrics.md).

## Feature flags you will meet first

Several workflows are switched by feature flags (**Admin → System → Feature flags**, administrators only). These are **off** on a new install unless marked otherwise, so the pages behind them say so until you turn them on; an upgraded install keeps the value it had:

| Flag | Turns on |
|---|---|
| `flaky_auto_quarantine` | Quarantine proposals and the review workflow on **Flaky tests** (on unless an administrator changed it) |
| `outbound_webhooks` | Outbound webhook subscriptions (**Admin → Integrations → Outbound webhooks**) (on for a new install) |
| `llm_cost_budget` | Enforcement of the per-project LLM cost budget (on for a new install) |
| `release_phase_gate_enforcement` | Asking for a reason to complete a release phase without a GO verdict, or to skip one (on for a new install) |
| `release_compliance_pack` | Compliance pack generation (on for a new install) |
| `github_checks` | GitHub check runs and test-run summary comments (on for a new install) |
| `pr_test_drafts` | GitHub pull request drafting (off by default). Each project also opts in. Draft comments are optional. |
| `gitlab` | GitLab merge-request notes and commit statuses (on for a new install) |

`manual_upload` (the **Upload** button on Runs) and `ask_ai_chat` (the Ask AI page) are **on** by default. The full list, with what each flag gates and how flags are evaluated, is the [feature-flag reference](../docs/operations/feature-flags.md).

## Conventions in these guides

- The dashboard runs at `http://localhost:3000` and the API at `http://localhost:8000` in a default Compose install. Substitute your own URLs, for example `https://testlookup.example.com`.
- API examples use `curl` with an API key sent in the `X-API-Key` header. Create keys under **Admin → Project → Streaming API keys** (for CI) or **Admin → Account → My API keys** (your own). Examples use the placeholder `qai_your_api_key_here`.
- `AI_OFFLINE_MODE=true` is the default. In that mode no outbound integration (Jira, Slack, Teams, webhooks, GitHub, GitLab, a hosted LLM) is called, whatever its own setting says. The one exception: the deployment's own Slack, Teams or email destination on a private address or on the offline allow-list is still delivered. Guides that depend on outbound calls say so.
- Roles, from least to most: `VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`. Each includes the abilities of the ones below it. "QA lead or above" means `QA_LEAD` and `ADMIN`.

## Legal notice

TestLookup is provided "as is", without warranty, under the [Apache License 2.0](../LICENSE). The [legal notice](../frontend/src/content/guide/legal.md), at `/docs/legal` on your instance, quotes the license's no-warranty and limitation-of-liability terms (sections 7 and 8). It is not legal advice.
