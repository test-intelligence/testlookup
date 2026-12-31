# Troubleshooting (operators)

Main source: the one index of symptoms is **Troubleshooting** in the in-app guide (`/docs/troubleshooting` on your instance, source [troubleshooting.md](../frontend/src/content/guide/troubleshooting.md#index-by-symptom)). It lists every symptom the documentation answers and links to the one place with the answer.

This page holds only the answers that need someone with access to the deployment, its configuration or the settings pages. For symptoms an end user can check alone (an empty page, a project selector on All Projects, a narrow time window, counts that differ between pages), send them to the in-app page.

## First checks

For missing GitHub events, skipped drafts, model pricing or comment failures, see the [PR drafting checks](pull-request-drafts.md#troubleshooting).

- **`/health/details`** on the API (for example `http://localhost:8000/health/details`) reports every dependency and the running build. `/health/ready` is the readiness probe; `/health/live` only says the process is up; `/health/version` is the build identity without probes.
- **Admin → Integrations → Integration health** shows whether each configured integration is reachable and delivering.
- **Admin → Security & access → Audit dashboard** shows whether an event or a settings change was recorded at all.
- The observability stack (metrics, traces, alerts) is described in [architecture/OBSERVABILITY.md](../architecture/OBSERVABILITY.md).

## A run shows totals but no per-test rows

The run finalised its totals but the per-test rows lagged or failed.

- **Just now?** Wait a few seconds; processing is asynchronous.
- **Persistently?** Per-test rows are queued to an ingestion **shard** queue, and every ingestion worker must subscribe to **all** shard queues. A worker listening only to the plain `ingestion` queue produces exactly this symptom. See [architecture/INGESTION_SCALE.md](../architecture/INGESTION_SCALE.md). A recovery task re-stages such runs within a couple of minutes once a worker picks the queue up.

## Suites or Coverage are empty while Runs is populated

Same root cause as above: the shard-queue subscription on the workers. It is not a problem with the upload.

## The Upload button is missing on Runs

Main source: [There is no Upload report button on Runs](../frontend/src/content/guide/troubleshooting.md#there-is-no-upload-report-button-on-runs). In short: the `manual_upload` feature flag is off; an instance upgraded from an older version keeps its stored value. See [Connecting CI and test frameworks](getting-results-in.md#1-upload-from-the-dashboard).

## A workflow page says it is turned off

Several workflows sit behind feature flags. All of these are **on** for a new install: quarantine (`flaky_auto_quarantine`), outbound webhooks (`outbound_webhooks`), GitHub checks (`github_checks`), GitLab (`gitlab`), LLM cost-budget enforcement (`llm_cost_budget`), release phase enforcement (`release_phase_gate_enforcement`) and compliance packs (`release_compliance_pack`). An instance upgraded from an older version keeps its stored value for each, so any of them may still be off there. The one exception is `flaky_auto_quarantine`, which an upgrade turns on unless an administrator had changed it. The [feature-flag reference](../docs/operations/feature-flags.md) lists every flag and what it gates.

A flag that "does nothing" after you set it: see [A feature flag seems to do nothing](../frontend/src/content/guide/troubleshooting.md#a-feature-flag-seems-to-do-nothing).

## A webhook, Jira issue or chat notification did not fire

1. **Offline mode.** `AI_OFFLINE_MODE` defaults to `true`, and it is a hard switch above every integration setting: in a default install nothing outbound fires. Turn it off deliberately, or use the narrow allow-lists described in the [integrations reference](../docs/operations/integrations.md).
2. **The feature flag** for that integration (`outbound_webhooks`, `github_checks`, `gitlab`).
3. **Integration health** for reachability and the last error.
4. **The audit dashboard** for whether the event was recorded.

## AI features are unavailable

Rules and the ML classifier run offline by default. The **language-model** tier (Ask AI, narrative reports, generated test cases, investigation narratives) needs a reachable model:

- **No local model running.** On Compose, start the local-LLM profile (`make dev-llm`); on an air-gapped install, side-load the models ([Offline model pack](offline-model-pack.md)).
- **Analysis mode is Rules or ML.** Ask AI says so and stays hidden from the sidebar until **Admin → AI → AI configuration** uses LLM or Auto mode.
- **A hosted provider is configured while `AI_OFFLINE_MODE` is on.** Offline mode only lets the app reach a model endpoint whose address is loopback or private, so a hosted API is refused.

Analysis never hard-fails on a missing model; it falls back from the language model to ML to rules and records why. See [AI configuration](ai-features.md).

## Generated test cases look wrong or do not appear

- **Generation needs the language-model tier.** Without a reachable model the request is refused ("test case generation provider is unavailable" or "test case generation timed out") and no draft is saved.
- **"Knowledge RAG feature is not enabled"** means the `knowledge_rag` flag is off for this project: either it was never enabled, or an administrator paused generation ([Pausing generation for a project](knowledge-base.md#pausing-generation-for-a-project)). Drafts saved before the pause are still in the catalogue.
- **"One or more selected knowledge sources are not available in this project"**: a selected source was archived or deleted. Select the sources again.
- **Low faithfulness** is the signal to reject the draft: it is not supported by its citations. Read the cited passages.
- **No relevant results**: the wrong project, or the source has not been indexed yet (check its sync status in the source picker). See [Knowledge base & test generation](knowledge-base.md).

## Changes are not showing in the app

A stale browser bundle. Hard-refresh. If it persists, confirm the frontend container runs the image you expect, for example with `docker compose images frontend`. The build in the Help menu and `/health/version` both describe the backend, so they do not tell you which frontend is running.

## Sign-in problems for everyone at once

- **`503` "MFA is enabled but its stored secret cannot be read"**: `APP_SECRET_KEY` was rotated without carrying the old key in `APP_SECRET_KEY_PREVIOUS`. See [Administration → If MFA stops working for everyone at once](administration.md#if-mfa-stops-working-for-everyone-at-once).
- **`503` on every request after sign-in**: the server cannot check whether sessions were revoked, and it refuses by design rather than guess. The message names the cause: the token cache (Valkey) cannot be reached, the database cannot be reached, or the server is overloaded and has no free database connection. Restore that service, or reduce the load, and retry.

## Related

- [Administration & settings](administration.md)
- [Sizing & capacity](sizing.md)
- [Offline model pack](offline-model-pack.md)
