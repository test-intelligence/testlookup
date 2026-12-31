# Feature inventory

[Launch content](../README.md)

The fact base for the launch content. Every guide, blog post and piece of marketing copy in this folder is checked against these five files, and the files were checked against the code, not against the website or the older narrative pages.

- **Checked against:** `main` at commit `efda6699e` (`VERSION` 0.1.1 plus the Unreleased section of the changelog), on 30 December 2026. The files were first written at `ff9f251` on 24 December 2026. In the re-check, every statement about code that changed between the two commits was read again; statements about files with no change were kept. Each file's first lines say which of its sections were read in full.
- **How:** each file was written by reading source code, with a repository path and line for each claim. Nothing in these five files was run. The getting started guides were walked on a running instance of `ff9f251`, not of the later commit.
- **Each file ends with** "Doc/code disagreements and things not to claim". Read that section before writing about its subject.

| File | Covers |
|---|---|
| [01 Getting results in, and the clients](01-ingestion-clients.md) | Report formats, REST ingest, upload receipts, UI upload, live streaming, reporter SDKs, the CLI, CI context, API authentication, the MCP server, first-run install paths |
| [02 Analytics and reports](02-analytics-reports.md) | Navigation, Home dashboard, Runs, Run compare, Suites, Live, Trends, Explorer, Coverage, Search, Failures, Inbox, metrics, reports and exports, Value metrics, notifications |
| [03 Flaky tests and releases](03-flaky-release.md) | Flaky detection and scores, quarantine, `ci-verdict`, the Fixer, releases and phases, the per-run recommendation, the release gate, gate policies, overrides, compliance packs |
| [04 AI analysis and agents](04-ai-agents.md) | Analysis modes and fallback, the confidence gate, corrections, LLM providers, offline mode, the agent workflows, Ask AI, AI agent identities, knowledge sources and generated test cases, AI evaluation |
| [05 Test management, administration and deployment](05-testmgmt-admin-deploy.md) | Observed and authored test cases, review lifecycle, traceability, ownership, defects and Jira, integrations, roles and permissions, SSO, SCIM, MFA, retention, backup, deployment modes, release verification |

## Core use cases

The use cases the launch content is organised around, with where each is described.

| Use case | What a user does | Inventory |
|---|---|---|
| Collect results from every pipeline | Upload report files (11 formats, auto-detected), post a JSON batch, or stream live from a reporter SDK; follow the upload receipt | 01 §1–8 |
| See quality over time | Home dashboard, Runs, Suites, Trends, Explorer, Search | 02 §2–11 |
| Find out why tests failed | Failures grouped by error and classified into six stored categories; analysis by rules, the ML classifier and an optional language model; corrections that are reused | 02 §12, 04 §1, §9 |
| Deal with flaky tests | Flaky tests page, scores, quarantine with a QA lead's approval, CI that fails only on real failures | 03 Part A |
| Track a release and decide Go or No-Go | Releases and phases, evidence, the release gate, the per-run recommendation, gate policies, decision history for runs | 03 Part B |
| Manage test cases | Observed tests from runs and authored cases with a review lifecycle, folders, custom fields, templates, shared steps, files on test cases, import, bulk edit, test plans with manual results, typed requirement keys | 05 §1 |
| Report and share | Summary report (PDF, Excel), run PDF, evidence ZIP, digests, chart export, Value metrics | 02 §15–17 |
| Use AI on your terms | No model needed for rules and ML; a local model by default; eight provider values; offline mode on by default | 04 §2 |
| Automate with agents and assistants | Agent workflows, Ask AI, AI agent identities, the MCP server with approved writes | 04 §3–5, 01 §13 |
| Run it yourself | Compose, Kubernetes, OpenShift, managed clouds, air-gapped; roles, SSO, retention, backup | 05 §4–6 |

## Claims checklist

Short version of the "things not to claim" sections. A piece of launch content that says any of these is wrong today.

**Results and clients**
- The CLI, SDKs and MCP server are not on PyPI, npm, Maven Central or an MCP registry. A deployment serves the CLI wheel and SDK downloads; otherwise install from a clone.
- There is no general GitHub Action and no Jenkins plugin. Jenkins, GitHub Actions and GitLab pipelines upload results with the CLI or `curl`.
- GitHub checks, pull request comments, GitLab notes and statuses post nothing while `AI_OFFLINE_MODE=true`, which is the default.
- The MCP server accepts an API key from a network caller only when the operator turns that on (`TESTLOOKUP_MCP_API_KEY_AUTH`). OAuth sign-in for ChatGPT and Claude connectors is built and off by default (`MCP_OAUTH_ENABLED`). Both products connected from their websites on 2026-12-30, for reading only. Its `preview_defect` tool only previews. By default the server loads 24 read-only tools of its 92 (69 read-only, 23 that write); the operator loads the other sets with `TESTLOOKUP_MCP_TOOLSETS`. Sixteen MCP write tools need approval in the browser with a fresh MFA code.

**Analytics and reports**
- There is no code coverage. "Coverage" means which tests ran.
- The requirements matrix counts results of closed test plan runs only, not of automated runs. It is behind a flag that is off on upgraded installs.
- Failure groups on the Failures page come from the normalised first error line, not from a model.
- Stored failure categories are six: `PRODUCT_BUG`, `INFRASTRUCTURE`, `TEST_DATA`, `AUTOMATION_DEFECT`, `FLAKY`, `UNKNOWN`.
- Share links exist only on the Run gate page. Email needs SMTP, which is off by default.
- Value metrics is an estimate from default minutes per task. It is not a measured saving and has no currency figure.

**Flaky tests and releases**
- A release or phase verdict is `GO`, `NO_GO` or `NOT_EVALUATED`. `CONDITIONAL_GO` exists only for a run.
- The release gate uses a fixed rule and cannot be overridden. It reads two settings of the gate policy in force for the project, and they can only make it stricter: pull request test review, and test plan runs that block the release (`backend/app/services/release_gate_service.py`). The thresholds, bands and weights of a gate policy drive the per-run recommendation only, and only an administrator can change a policy.
- The "council" is a deterministic service that assembles a run's decision inputs. It is not a group of agents voting.
- Quarantine always needs a QA lead's approval.
- The Fixer is disabled by default, has `shadow` and `suggest` modes only, and generates nothing in offline mode.
- A compliance pack is a signed bundle of the evidence behind the decision on one release. The product holds no SOC 2, GDPR or HIPAA certification.

**AI**
- No tracked file states a measured accuracy figure. Do not quote one.
- In `auto` mode the order is ML classifier, then language model, then rules.
- The provider values are `ollama`, `lmstudio`, `localai`, `vllm`, `openai`, `gemini`, `anthropic` and `openrouter`. There is no Azure value and no generic OpenAI-compatible value.
- Human approval of AI output is not mandatory by default: the review gate records, and blocks only when an administrator enforces it.
- Ask AI needs a language model. Knowledge sources are registered through the API, and the flags behind them are off by default.

**Test management and administration**
- There are no UAT features, and manual runs cannot be scheduled. A result for each step exists in test plan runs (flag `test_plan_runs`, on for a new install and off after an upgrade). With the flag off, a plan item holds one manual result.
- Jira one-click issues need Jira Cloud and offline mode off. Automatic defect promotion is off on every install.
- SSO, SCIM, required MFA, retention and audit sealing are off until an administrator turns them on.
- Images are published for linux/amd64. Release verification uses `gh attestation verify` and needs release 0.1.1 or later.

## Corrections found while writing the guides

The five inventory files were written from the code first. Walking the product and a second review against the code then found these points where an inventory file is wrong or incomplete. Where a guide and an inventory file disagree, the guide is right.

**Ingestion and clients**

- A key needs `project:read` as well as `project:write` to list projects or call `ci-verdict`.
- The Developer and Tester roles get 403 on `/api/v1/keys`. A personal key needs QA Engineer.
- The CLI does not detect the branch or commit by itself.
- The button on the Runs page is **Upload report**.
- `TESTLOOKUP_RELEASE` is read by the reporter SDKs, not by the CLI.

**Analysis**

- In Auto mode one engine is chosen when an analysis starts. It is not a per-test chain.
- The ML classifier's 200 samples include unreviewed stored results at confidence 80 or more, not only human labels. With the demo data it is trained on the first night.
- Classification hints have a page: Failures, Categories tab, **Classification hints** (QA lead).
- The full stored analysis of a test (evidence, recommended actions) can be read from QA Engineer up, not by a Viewer or Tester. Every project member still sees a short version in the test's history and in **Export analysis history**: category, confidence, model and the first 300 characters of the root cause.
- The Ask AI sidebar entry depends on the analysis mode and the flag, not on a reachable model.
- **Create Jira Defect** in the test panel has no form and always waits for approval.

**Flaky tests and releases**

- The pipeline can also propose a quarantine. Approval needs the QA Lead role, and by default an API key with that role is accepted.
- An approved quarantine lasts 14 days by default and is then rechecked.
- The Home banner uses its own built-in rule (95% and 85%, every open defect, 5 flaky tests). It is a different rule from the run recommendation.
- The run floor counts the project's open Critical and High defects. The release gate counts defects that affect the release.
- A new release becomes active when the project has none or only the automatic placeholder.
- The release gate does not stop a release from being marked Released.
- The share dialog offers 1, 7, 14 or 30 days and covers one run's report.
- The compliance pack button is labelled **ZIP**. Phase statuses include **Failed**.

**Administration and deployment**

- The Kubernetes and OpenShift deploy scripts store the first password in the Secret `testlookup-initial-admin`. They do not print it.
- A release install has no Makefile: `make backup`, `make create-admin` and the upgrade targets need a clone.
- The **Offline** box on the AI page blocks hosted models only. Integrations and notifications follow the `AI_OFFLINE_MODE` environment variable.
- CI records signed build attestations for the backend, frontend and mcp images. It does not sign images.
- ChromaDB's port 8001 is published only by the source-built stack.
- The Add Member form starts at Tester. An invitation starts at QA Engineer and gives the role chosen on it.

## Corrections found while writing the use-case guides

The eight [use-case guides](../guides/README.md) went through the same walk and review. These further points are wrong or missing in the inventory files. Where a guide and an inventory file disagree, the guide is right.

**Analysis and agents**

- **Confirm** records agreement as a label. It does not clear the review marker; only a correction does.
- The rules engine's bands for duration anomaly, suite-level failure and cross-suite failure are never reached: the pipeline does not pass their inputs.
- **Analyse again** in Auto mode does not check that the model is reachable. It tries the model and falls back to rules.
- The Investigator (the *hypothesis loop* on the Root cause page, headed **Agent Investigation**) decides each hypothesis without a model. Its model steps are skipped whenever `AI_OFFLINE_MODE=true`.
- A deep report made in Rules mode with no model call settles as passed with no review request. Investigator reports are always queued for review.
- After an upload only the newly-failing Investigator trigger can follow. The No-Go trigger and the automatic quarantine proposal come from a deep run.
- The grants on an AI agent identity do not widen what its key may write. Plan on agent identities for reading.
- Semantic and Hybrid search need the embedding model and the vector store, not a language model. A new install uses the bundled embedder until an administrator selects **Re-embed now**.
- The address of a provider (`base_url`) can be set through the API or the environment, not on the page.

**Flaky tests and releases**

- The Detected list is rebuilt by **Refresh**, or when the project has no stored list. A new upload does not update it. One scoring pass reads at most 200,000 results and scores every test in them; there is no limit on the number of tests.
- The "consistent failure" mark means fewer than 2 flips in the newest 10 stored results.
- The quarantine window is `quarantine_duration_days` (default 14, 1 to 90). The SLA sets the stale date only. The page has no field for the length; the API and `testlookup quarantine approve --days` set it.
- QA Lead actions with a scoped API key need the `project:admin` scope. That includes `testlookup release gate --evaluate` and the quarantine commands.
- A quarantine tag is written when a result is stored. Quarantining a test afterwards does not clear a blocker already recorded.
- Linking a run to another release by hand keeps the old link as a secondary one. The old release still lists and counts the run; the gate, phase gates and baseline read primary links only.
- The cut-off window step of run attribution does not check the release's status.
- `stale` and `runs_added_since` are in the API and CLI output only. No page shows them.
- Release sync also accepts GitLab.
- A compliance pack needs one linked run, and either a run with a stored decision or an evaluated release gate.

**Analytics and reports**

- The Failures banner works out its pass rate from passed, failed and broken results; skipped results are left out. Any flaky test turns the banner to "Flaky".
- Home shows change against the previous period as relative percent. Trends shows percentage points.
- Pages do not share one clock. Home, Trends, Explorer charts and the Runs list count by execution time. Coverage totals, Top failing, the Execution time tab and New failures in 24 hours count by received time.
- The Coverage pass rate is per execution. The Suites list divides by every test with a latest result, skipped and broken included.
- With a published gate policy, the Home banner uses the policy's bands. The built-in rule applies only without one.
- A test absent from the suite's last 5 received runs is marked Deleted. It stays listed.
- **Export analysis history** calls `/api/v1/runs/{id}/ai-history/export`.
- The run PDF and the shared page leave broken tests out of their counts.
- A share link for a run that was never analysed opens and shows counts. It does not return 404.
- Saving SMTP settings, saving shared Slack or Teams channels and exporting the audit CSV need the Admin role.
- Accepting or rejecting a review needs a signed-in session. An API key is refused.

**Test management**

- **Export** contains authored cases only. It applies the list's filters, the **Suite** filter and the **AI drafts** view included. Every project member can export, a Viewer included.
- The short New test case form saves severity Medium, which is not one of the five listed severities. Choose one in Edit.
- With test plan runs off, the Plans page adds cases a whole suite at a time and offers passed, failed and blocked; single cases, skipped, notes and duration exist in the API only. With test plan runs on, a run offers passed, failed, blocked and skipped, with a note, for each step.
- Manual plan results do not reach runs or pass rates. They count in a release's gate only when test plan runs are on, the run names that release and the project's gate policy says test plan runs block. They do count as a case's **Last run**.
- The automated health part is the share of automated cases against its target, capped at 100.

**Deployment**

- The 0.1.1 installer takes one profile name in `TL_PROFILE`: a comma-separated value starts no profile unless `TL_GCP_VM=1`. Later installers take a list.
- `make dev-llm` pulls about 16 GB of models. No default setting reads the 14b tag it pulls.

## Corrections found while writing the blog posts

The five [technical blog posts](../blog/README.md) were checked against the code by independent reviewers. These further points are wrong or missing in the inventory files and in earlier pages. Where a post and an inventory file disagree, the post is right.

**Release gate**

- A release has no pass-rate threshold. The gate policy and its bands apply to a run's recommendation only.
- `testlookup release gate --evaluate` returns the evaluation response, which has no `stale` or `runs_added_since` field. Those fields are in the stored verdict that the command returns without `--evaluate`.
- The list of quarantined failures that were set aside is in the evaluation response only. It is not stored.
- A later skipped result replaces an earlier passed one. Only a failed or broken result is kept against a later skip.
- The Pass rate tile on a release is the average of its runs' pass rates, not passed divided by total.

**Flaky tests**

- Only the Playwright JSON and Allure parsers feed the retry signal. The JavaScript reporters send a retry count that the server does not read.
- The duration signal is fed only while performance regression detection is on.
- An environment can come from the CI provider and the branch class, so builds of `main` and of feature branches on one CI system count as two environments.
- JUnit XML from a single known environment can score at most 0.55.
- A skipped result is passed over. Only passed, failed and broken results count, so a failure followed by a skip is not a flip.
- The likely cause and label are worked out on each page load from the newest 30 results. They are not stored.

**Ingestion and analysis**

- Every file upload creates a new run.
- After a file upload, analysis starts when a once-a-minute relay task publishes the staged work. Only the close of a live-stream session publishes at once.
- No keyword rule scores above 75 and the default review threshold is 80, so on a default install every keyword-rule answer is marked for review.
- The fingerprint of a test does not include the suite name.
- With a language model, the upload pipeline makes one fast classification call first. The agent runs when confidence is below 80 or the evidence is of more than one kind.

**Offline mode**

- Offline mode does not mean no outbound traffic. Single sign-on, Vault, trace export, the object-store endpoint, the ChromaDB host and the database URLs never read the setting.
- Slack, Teams and email are judged by where the destination resolves. A destination on a loopback or private address is allowed.
- The Kubernetes base network policy leaves backend and worker egress open.
- In offline mode the allowed local providers are `ollama`, `lmstudio`, `localai` and `vllm`.

**MCP server**

- Over stdio the MCP server sends `TESTLOOKUP_API_KEY` when one is configured, and otherwise signs in as a user with a session token. A network caller's API key is accepted only with `TESTLOOKUP_MCP_API_KEY_AUTH` on, and an OAuth token only with `TESTLOOKUP_MCP_OAUTH` on.
- A gated tool call receives an approval id. The reviewer approves in a browser with their own multi-factor code.
- The approval is enforced when the write carries the approval header. A direct REST call with the same account's credential is governed by the account's role alone, on fifteen of the sixteen routes.
- `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` does not restrict an MCP server that signs in with a session token. It refuses one that sends an API key or an OAuth token.
- `refresh_intelligence` needs only read access to the run.

## Corrections found while writing the marketing material

The [marketing material](../marketing/README.md) was checked against the code by independent reviewers. These further points were wrong or missing in this file or in earlier pages.

- A compliance pack is the evidence behind the decision on one release, not on one run. It needs the `release_compliance_pack` flag, one linked run, and either a run with a stored decision or an evaluated release gate.
- In the release gate only the test checks run in order. The defect verdict is worked out separately and the worse of the two is kept, so an open Critical or High defect that affects the release gives No-Go at any test count.
- The five-test floor of the release gate counts tests with a passed, failed or broken result. A skipped result does not count.
- `testlookup upload file` needs `--project` and `--build`.
- Search usage events and upload receipts are cleaned up after 30 days with no retention policy set. Runs, results and analyses are kept until an administrator sets one.
- The release install needs a signed-in GitHub CLI.
- Email follows the same offline rule as Slack and Teams: a relay on a private or allow-listed address only.
- Outbound webhooks need the `outbound_webhooks` flag as well as offline mode off.
- **Mute test** and **Root cause** are labels in the product.
- A local model keeps prompts on your own host. It is not a statement that no data leaves: see [what offline mode does not check](../blog/local-model-and-offline-mode.md).
