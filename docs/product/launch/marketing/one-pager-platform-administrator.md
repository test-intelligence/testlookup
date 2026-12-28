# TestLookup for platform administrators

[Marketing material](README.md)

*A test results service you install, inspect and back up yourself, with hosted models and outbound integrations refused until you allow them.*

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release, on your own servers.

## The problem

Test reports hold stack traces, host names and test data, and your security team asks where each of those goes. A tool that calls a hosted model by default is hard to approve. You also need to know what runs on the host, who can change what, how to restore it, and whether the images you pulled are the ones the project built.

## What you get

- **Install paths for each stage.** `make quickstart` from a clone builds a development stack with demo projects. The release install runs published images and checks their signed build attestations before it starts anything. Kubernetes and OpenShift overlays and an offline bundle cover team and air-gapped installs.
- **A known set of services.** The frontend, the backend API, the MCP server, workers and a scheduler, with data in PostgreSQL, MongoDB, Valkey and an S3-compatible store. `/health/ready` names each critical dependency.
- **Roles and identity controls.** Five ranks from `VIEWER` to `ADMIN`, set for the instance and for each project. SAML 2.0 or OpenID Connect sign-on, SCIM provisioning and a multi-factor requirement are there when you turn them on.
- **Offline mode and model choice.** `AI_OFFLINE_MODE` is `true` by default and refuses hosted model providers, Jira, GitHub, GitLab and outbound webhooks. Analysis runs with no model, with a local one (`ollama`, `lmstudio`, `localai`, `vllm`) or with a hosted provider.
- **Backup and retention you control.** From a clone, `make backup` writes one archive with a PostgreSQL dump, a MongoDB dump and the object-store data. No run, result or analysis is purged until you turn on a retention policy under **Retention & purge**.

![What a default TestLookup install runs. A browser reaches the frontend on port 3000 and an MCP client reaches the mcp service on port 8002; both call the backend API on port 8000, which hands background jobs and schedules to the workers. Data lives in PostgreSQL, MongoDB, Valkey and an S3-compatible store. Ollama and ChromaDB are optional. Hosted models, Jira, GitHub, GitLab, outbound webhooks, and chat and mail outside your network are refused in offline mode, the default.](../diagrams/deployment-overview.webp)

## How it fits your work

| When you | TestLookup |
|---|---|
| run `make quickstart` from a clone | creates `.env` with random local secrets, builds and starts the stack, and uploads the sample reports |
| create a project | adds a shared `qalead-<slug>` account, so failures that nobody owns still reach an inbox |
| leave offline mode at its default | sends nothing to hosted models, Jira, GitHub, GitLab or outbound webhooks |
| change a feature flag | audits the change and applies it to every process within 30 seconds |
| check an application image (backend, frontend or mcp) | `gh attestation verify` confirms it was built by the repository's own CI workflow |

## What it needs

- The Admin role. The install creates the first administrator.
- Docker with Compose v2, about 8 GB of free memory, and a linux/amd64 host for the published images. The release install also needs a current, signed-in GitHub CLI (`gh`). On Kubernetes you provide PostgreSQL, MongoDB, Valkey or Redis, and S3-compatible storage.
- No language model. A hosted provider needs `AI_OFFLINE_MODE=false`.
- Off until you turn them on: single sign-on, SCIM, a multi-factor requirement, SMTP, self-registration and retention.

## What it does not do

- Offline mode is not a firewall. Single sign-on, Vault, trace export, the object-store endpoint, the ChromaDB host and the database URLs do not read the setting, so use network controls too.
- Compose has no TLS built in and schedules no backups. Add a reverse proxy and a cron job.
- An upgrade does not roll back automatically, so take a backup first.

## Start here

- [Getting started for platform administrators](../getting-started/platform-administrator.md)
- [Set up AI analysis: no model, a local model, or a hosted provider](../guides/ai-and-llm-setup.md)
- [Automate analysis with agent workflows and AI assistants](../guides/agents-and-assistants.md)
- Blog: [Running TestLookup with a local model: what offline mode blocks, and what it does not](../blog/local-model-and-offline-mode.md)
