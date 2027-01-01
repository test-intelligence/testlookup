# Getting started for platform administrators

This guide is for the person who installs TestLookup, keeps it running and sets it up for a team. TestLookup is an open-source software test intelligence platform: it collects test results from CI, groups and classifies failures, tracks flaky tests and supports release decisions. At the end of the first hour you have a running instance that passes its health checks, one project with members in the right roles, an API key for CI, a decision on how AI analysis runs, and a short list of what to plan next: retention, backups and sizing.

![What a default TestLookup install runs. A browser reaches the frontend on port 3000 and an MCP client reaches the mcp service on port 8002; both call the backend API on port 8000, which hands background jobs and schedules to the workers. Data lives in PostgreSQL, MongoDB, Valkey and an S3-compatible store. Ollama and ChromaDB are optional. Hosted models, Jira, GitHub, GitLab, outbound webhooks, and chat and mail outside your network are refused in offline mode, the default.](../diagrams/deployment-overview.webp)

## Before you start

- **A host.** Docker Engine or Docker Desktop with Compose v2 (`docker compose version`) and Bash. On Windows, run commands from Git Bash or WSL. The published images are built for linux/amd64.
- **Memory.** [GETTING_STARTED.md](../../../../GETTING_STARTED.md) asks for about 8 GB of free memory for the core services. Local models need more.
- **Free ports.** 3000 (web app), 8000 (API), 8002 (MCP server), 5433 (PostgreSQL), 27017 (MongoDB), 6379 (Valkey) and 9000 (object store). All of them bind to `127.0.0.1` by default. The Compose services use fixed container names, so one copy of TestLookup runs per machine. A clone also uses 5555 for the Flower worker monitor.
- **Your role.** Everything in this guide is done as an `ADMIN`. The first administrator is created by the install (step 2).

## 1. Choose an install path

| You want to | Use | What you get |
|---|---|---|
| Evaluate on one machine without a clone | The authenticated release install (`install.sh`) | Published images, production mode, random secrets in `./testlookup/.env`, user `admin`. Builds nothing. |
| Evaluate or develop from source | `make quickstart` from a clone | Images built from source, development mode, three demo projects, sample JUnit uploads. |
| Run it for one team on one host | Release images on Compose | The same release stack, plus a TLS reverse proxy and scheduled backups that you add. |
| Run it for several teams | Kubernetes overlays | You provide PostgreSQL, MongoDB, Valkey or Redis, and S3-compatible storage. |
| Run on OpenShift, or with no internet | OpenShift overlays, or the offline bundle | Routes with edge TLS, or one tarball with images and manifests. |

**Release install.** It needs release 0.1.1 or later, `curl` or `wget`, and a current GitHub CLI that has `gh release verify-asset` and `gh attestation verify` (Ubuntu 24.04's stock `gh` 2.45 is too old). Sign the CLI in with `gh auth login`, or set `GH_TOKEN`. The installer command pins a specific installer version, so copy it from [GETTING_STARTED.md](../../../../GETTING_STARTED.md#2-start-testlookup) rather than from here. That command includes `TL_PROFILE=demo`, which loads the demo projects. Remove it for an empty instance, or use `TL_PROFILE=local-llm` for local models.

**From a clone.** This needs Git and GNU Make, plus `curl` and `python3` on the host for the sample upload:

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
make quickstart
```

`make quickstart` creates `.env` with random local secrets in development mode, builds and starts the stack, waits for `http://localhost:8000/health/ready`, and uploads the reports in `samples/junit/`. The first build takes 10 minutes or more.

**Team deployments.** Pick a mode in the [deployment guide](../../../operations/deployment.md): [Compose release images](../../../operations/deploy-compose.md#release-images-without-a-clone), [Kubernetes](../../../operations/deploy-kubernetes.md), [single-node K3s](../../../operations/deploy-k3s.md), [OpenShift](../../../operations/deploy-openshift.md), [managed clouds](../../../operations/deploy-cloud.md) or the [air-gapped install](../../../../user-guide/air-gapped-install.md). Compose has no TLS built in. Before other people use a Compose host, follow [Before other people use it](../../../operations/deploy-compose.md#before-other-people-use-it).

## 2. Sign in for the first time

Open `http://localhost:3000`.

| Install path | How you sign in |
|---|---|
| Release install | User `admin`, with the password stored in `testlookup/.env` as `INITIAL_ADMIN_PASSWORD`. Read it with `grep '^INITIAL_ADMIN_PASSWORD=' testlookup/.env`. You choose a new password at the first sign-in. Afterwards, delete that line from `.env`. |
| Clone (`make quickstart`, `make dev`) | The stack runs in development mode, so the sign-in page offers passwordless quick login buttons for the demo accounts. Choose **Admin**. |
| Kubernetes, OpenShift | The deploy script creates the user `admin` at first install. It does not print the generated password: it stores it in the Secret `testlookup-initial-admin`. Read it with `kubectl -n <namespace> get secret testlookup-initial-admin -o jsonpath='{.data.password}' \| base64 -d`, change it at the first sign-in, then delete the Secret. If you set `ADMIN_PASSWORD` before the deploy, that password is used instead. The [single-node K3s](../../../operations/deploy-k3s.md) script saves the login in `k3ssetup/.k3s-credentials`, not in a Secret. |

Quick login exists only when `APP_ENV=development` and `DEV_AUTO_LOGIN_ENABLED=true`. A production-mode instance has no passwordless sign-in, and the backend refuses to start in production with quick login enabled or with placeholder secrets. If a production instance has no administrator yet, create one from a terminal, where a generated password is shown once. Release install, from `./testlookup`: `docker compose -f docker-compose.release.yml -f docker-compose.images.yml exec backend python /app/scripts/create_admin.py`. From a clone: `make create-admin`. Kubernetes: `make create-admin-k8s` (namespace `testlookup`).

## 3. Check health

```bash
curl -s http://localhost:8000/health/ready
```

A healthy instance answers HTTP 200 with each critical dependency named:

```json
{"status":"ready","checks":{"postgres":{"status":"ok"},"mongo":{"status":"ok"},"redis":{"status":"ok"}},"timestamp":"2026-12-24T03:15:10.441211+00:00"}
```

From a clone, `make smoke` runs the wider check:

```text
OK: Smoke check passed -- the stack is up.
  [PASS] backend readiness (/health/ready)
  [PASS] backend liveness (/health/live)
  [PASS] API schema (/api-docs/openapi.json)
  [PASS] frontend (/)
  [info] dependency details -- postgres=ok, mongo=ok, redis=ok
```

`/health/version` reports the version and environment. `/health/details` gives a longer dependency report and needs a signed-in user. With a release install there is no `make`: run `docker compose -f docker-compose.release.yml -f docker-compose.images.yml ps` from `./testlookup`.

## 4. Create a project and add people

A project is the boundary for data and access: it has its own runs, members, policies and API keys.

1. Open **Admin → Project → Projects**, and select **New Project**.
2. Fill in **Project Name** and **Slug**. The slug is suggested from the name, is used in links and API calls, and cannot be changed later.
3. Select **Create Project**. You become a member, and TestLookup creates a shared account named `qalead-<slug>` as the project's **Default QA Lead**, so failures that nobody owns still reach an inbox. Nobody can sign in to that account until an administrator sets its password with **Reset QA Lead password**.

Now add people. Open **Members & access** (a tab of **Users**), choose the project under **Select Project**, and select **Add Member**. Pick the user, a **Project Role** and any **Extra roles**, then select **Add Member** again.

![The project access table for the Platform Guide Demo project, listing six members with project roles TESTER, QA_LEAD, ADMIN, QA_ENGINEER and VIEWER, and one member with the extra role Developer](images/platform-administrator-project-members.png)

*Project members and their roles. The first QA lead row is the shared account that TestLookup creates with the project.*

**Roles.** A person has one role on the instance and one in each project.

| Role | Kind | What it is for |
|---|---|---|
| `VIEWER` | Rank 1 | Reads everything in their projects. |
| `TESTER` | Rank 2 | Writes test cases and records manual results. |
| `QA_ENGINEER` | Rank 3 | Sends results, owns API keys, triages failures, files defects. |
| `QA_LEAD` | Rank 4 | Creates projects, manages releases, gate overrides, quarantine decisions, webhooks. Can open the settings area. |
| `ADMIN` | Rank 5 | Users, feature flags, SSO, retention, AI configuration, project keys. |
| `RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER` | Job roles | Added on top of a rank as extra roles. On their own they count as `VIEWER`. |

Each rank includes the ranks below it. In a project, what someone may change is what both their instance role and their project role allow, so the lower of the two decides. An instance `ADMIN` is not lowered. Only administrators give the three manager roles.

**New accounts.** On the **Users** tab:

- **Add User** creates an account with a temporary password that is shown once and must be changed at first sign-in.
- **Invite User** creates an invitation for an email address, with a role and optional projects. If SMTP is not configured, the page shows the link for you to copy and send. The link works once, expires in 7 days, and opens the `/accept-invite` page, where the invitee chooses a username and password and selects **Create account and sign in**. Open invitations are listed under **Pending invitations**, where you can **Resend** or **Revoke** them.
- **Self-registration** is off by default (`REGISTRATION_ENABLED=false`). If you turn it on, a self-registered account is a `VIEWER` in no project. It sees no data until you add it to a project.

## 5. Create API keys for CI

Keys are sent in the `X-API-Key` header and are shown once, when they are created.

| Key | Where | Who can create it | Use it for |
|---|---|---|---|
| Streaming key, bound to one project | **Admin → Project → Streaming API keys** (`/settings/api-keys`) | `ADMIN` only | CI pipelines that send results into that project. Carries the `stream:write` scope, or `project:read` when **Access** is **Read only**. |
| Personal key | **My API keys** (`/settings/my-api-keys`) | `QA_ENGINEER` or higher | A person's own scripts. The key acts as that person, narrowed by its scopes. |

To create a CI key, choose the project, select **Generate streaming key**, keep **Access** on **Upload results from CI**, give it a **Name** such as `ci-main-pipeline`, and keep or change **Expires (days)**. The form starts at 90 days; leave it blank for no expiry. Select **Generate**, then copy the key into your CI secret store. The page also shows a ready `testlookup.properties` file and a `curl` example with the key filled in.

A quick test from a shell, with a JUnit file from the repository. The new project's empty **Home** page shows this upload command with the project ID filled in:

```bash
export TESTLOOKUP_API_KEY="<the key you copied>"

curl -sS --fail-with-body -X POST http://localhost:8000/api/v1/ingest/file \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -F file=@samples/junit/auth-suite.xml -F project_id=<project-id> \
  -F build_number=first-upload -F format=auto
```

HTTP 202 with a `run_id` and a `task_id` means the upload is accepted and queued. The run appears under **Runs** a few seconds later, when the workers have stored it. The [developer and SDET guide](developer-sdet.md) covers CI wiring in full.

## 6. Review the feature flags

Open **Admin → System → Feature flags** (`/settings/feature-flags`). Each row has a **Global** switch, a **Rollout %** and a **Scope** that you change with **Edit**. Changes are audited, and you can type a reason first. A change takes up to 30 seconds to reach every process.

![The feature flags table with the columns Key, Description, Global, Rollout %, Scope and Last changed, showing the agent stage flags, with defect_commander and async_decision_report_supersession off and the others on](images/platform-administrator-feature-flags.png)

*The top of the feature flags page on a new install. `defect_commander` is off on every install.*

Flags worth knowing on day one, with their state on a new install:

| Flag | New install | What it controls |
|---|---|---|
| `manual_upload` | On | The report upload button on **Runs**. |
| `flaky_auto_quarantine` | On | The quarantine workflow. A test is quarantined only after a QA lead approves it. |
| `outbound_webhooks`, `github_checks`, `gitlab` | On | Outbound webhooks, GitHub check runs and pull-request comments, GitLab notes and commit statuses. They send nothing while offline mode is on. |
| `llm_cost_budget` | On | Per-project metering and caps for model spend. |
| `test_case_folders` | On | Folders for authored test cases, on **Test Management**, **Cases**. |
| `test_case_custom_fields` | On | A project's own test case fields and its templates, on **Admin → Project → Test case fields**. |
| `test_case_shared_steps` | On | Steps written once and used in many test cases, on **Test Management**, **More**, **Shared steps**. |
| `test_case_files` | On | Files on authored test cases. |
| `test_case_requirement_traceability` | On | Requirements: keys on authored test cases, and **Test Management**, **More**, **Requirements**. |
| `knowledge_rag` | Off | Test-case generation grounded in your documents. Needs a model. |
| `defect_commander` | Off | Automatic promotion of failure clusters to defects. |
| `weekly_retro_digest`, `drop_folder_watcher` | Off | The weekly retro digest, and ingestion by polling a bucket folder. |

An install that was upgraded from an older version keeps its stored values, so `manual_upload`, `outbound_webhooks`, `github_checks`, `gitlab`, `llm_cost_budget` and `test_case_requirement_traceability` may be off there. A flag with no row is off, except for a few older flags that then follow their environment variable. The full list is in the [feature flag reference](../../../operations/feature-flags.md).

## 7. Decide how AI runs

Open **Admin → AI → AI configuration** (`/settings/ai`). QA leads can read this page; only administrators can save it. The **Analysis Engine** card offers **Auto**, **LLM (AI Agent)**, **Machine Learning** and **Rules-Based**. **Auto** uses the first engine that is available for each run, and rules are always available, so analysis never stops when a model is missing. The **Model Availability & Fallback Chain** card shows which engine is active right now.

| Option | What you do | What works |
|---|---|---|
| No language model | Nothing. This is what `make quickstart`, `make dev` and a plain release install give you. | Failure classification by rules, and by the machine-learning classifier once it has 200 labelled samples. Training runs each night at 03:10 UTC, so with the demo projects loaded it is trained after the first night. Ask AI and the buttons that write with a model are not available. |
| Local model | From a clone, run `make dev-llm`. It starts Ollama and ChromaDB (the `local-llm` Compose profile) and pulls `qwen2.5:7b-instruct`, `qwen2.5:14b-instruct-q5_K_M` and `nomic-embed-text:v1.5`. With the release installer, use `TL_PROFILE=local-llm`, then pull the models into the `ollama` service as shown in the [Compose guide](../../../operations/deploy-compose.md#release-images-without-a-clone). | Every AI feature whose flag is on, with prompts answered by a model on your own host. The default provider is `ollama` and the default model is `qwen2.5:7b-instruct`. The other local provider values are `lmstudio`, `localai` and `vllm`. |
| Hosted provider | Set `AI_OFFLINE_MODE=false` in `.env` and restart the backend and the workers. On **AI configuration**, clear **Offline** under **Pipeline Settings** if it is still ticked. Then choose `openai`, `gemini`, `anthropic` or `openrouter` under **LLM Provider**, enter the key under **Cloud API Keys**, and select **Save Configuration**. | Everything, with test data sent to that provider. |

The provider list is exactly these eight values: `ollama`, `lmstudio`, `localai`, `vllm`, `openai`, `gemini`, `anthropic`, `openrouter`.

![The Pipeline Settings card on the AI configuration page, with a confidence threshold of 80, a timeout of 300 seconds, and the Offline switch ticked and marked Pinned by environment](images/platform-administrator-ai-offline.png)

*When `AI_OFFLINE_MODE=true` is set in the environment, the Offline switch is pinned and cannot be turned off from the page.*

**What offline mode blocks.** `AI_OFFLINE_MODE` is `true` by default. While it is on, TestLookup refuses hosted model providers, Jira, GitHub, GitLab, outbound webhooks, Splunk lookups, and Slack, Teams and mail relays outside your private network unless you allow-list them (`OFFLINE_NOTIFICATION_ALLOWED_HOSTS`, and `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` for mail). Local model endpoints on loopback or private addresses keep working. The environment variable is the switch for everything in this list. The **Offline** box on the page can add a block on hosted model providers when the variable is `false`, but it does not block integrations or notifications, and it cannot turn off a value that the environment pins.

## 8. Plan retention, backups and sizing

**Retention.** Nothing is purged until you turn on a policy. Open **Admin → Project → Retention & purge**, and choose a project. A new project shows **Retention is off**, with the default windows ready: raw events 90 days, runs and analysis 365 days, artifacts 180 days, audit trail 2557 days, and the last 10 runs always kept. Select **Review what would be deleted** before you enable scheduled purging. Changing a policy needs `ADMIN`. A retention hold on a project, release or run keeps that data out of every purge until the hold expires or an administrator releases it.

**Backups.** From a clone, `make backup` writes one archive under `backups/` with a PostgreSQL dump, a MongoDB dump, the object-store data and a manifest. `make restore FILE=backups/<name>.tar.gz` restores it. Nothing schedules backups for you on Compose, so add a cron job and copy the archives off the host. The archive is not encrypted and holds password hashes, so encrypt the copy that leaves the host. Valkey and ChromaDB are not in the archive. A release install has no `make`: the [Compose guide](../../../operations/deploy-compose.md#backups-restore-and-upgrades) shows how to run the same backup against it. Before an upgrade, take a backup. A clone builds its images from source: run `make backup`, check out the tag of the new version, then run `make preflight` and `make upgrade`. Add `TAG=vX.Y.Z` to those two only on a stack that selects release images by tag. For a release install, rerun the installer for the new version ([Upgrading a release install](../../../operations/deploy-compose.md#upgrading-a-release-install)). An upgrade does not roll back automatically; the backup is the way back. On Kubernetes, use the [backup component](../../../../k8s/components/backup/README.md). Keep `APP_SECRET_KEY` in your secrets store: without it, saved integration tokens cannot be read after a restore.

**Sizing.** The [sizing guide](../../../../user-guide/sizing.md) starts at 4 vCPU, 8 GB of memory and 100 GB of SSD for up to 50,000 results a day on one Compose host, and adds 4 vCPU, 8 GB and 10 GB for local models. It labels the large profile and the disk-growth figures as estimates.

**Later, when the team needs them.** All of these are off until you configure them:

- Single sign-on (SAML 2.0 or OpenID Connect) and SCIM provisioning: **SSO & identity**, after setting `SSO_ENABLED=true`, and `SCIM_ENABLED=true` for SCIM.
- A multi-factor requirement: **MFA & lockout**. Account lockout is already on: 10 failed sign-ins lock an account for 15 minutes.
- Email: **Email (SMTP) & channels**, or the `SMTP_*` settings.
- Jira, Slack, Teams, GitHub, GitLab and outbound webhooks: the **Integrations** group. Each needs offline mode off, or an allow-list entry for notifications.

The [administration guide](../../../../user-guide/administration.md) covers each of them.

## What you have now

- A running instance that answers `/health/ready`, with a named administrator and no leftover bootstrap password.
- A project with members in the right ranks, and a shared default QA lead account for unowned failures.
- A project-bound streaming key in your CI secret store, tested with one upload.
- A reviewed list of feature flags, and a decision on AI: no model, a local model, or a hosted provider.
- A plan for retention, backups, upgrades and host size.

## Good to know

- **Offline mode is a policy in the application, not a firewall.** It refuses outbound calls that TestLookup itself would make. Use network controls as well if the host must be isolated.
- **Verifying a release.** CI records a signed build attestation for each application image (backend, frontend and mcp), and the release workflow does the same for the installer, its checksum file, the digest manifest and the offline bundle. The other images (PostgreSQL, MongoDB, Valkey, the object store, Ollama, ChromaDB) are pinned by digest in that manifest. The release installer checks these before it starts anything. To check an image yourself, on release 0.1.1 or later:

  ```bash
  gh attestation verify oci://ghcr.io/test-intelligence/testlookup/backend:vX.Y.Z \
    --repo test-intelligence/testlookup \
    --signer-workflow test-intelligence/testlookup/.github/workflows/ci.yml \
    --source-ref refs/heads/main
  ```

- **No telemetry.** TestLookup sends nothing to the project: no telemetry, analytics or update check.
- **Encryption.** Integration tokens and MFA seeds are encrypted with a key derived from `APP_SECRET_KEY`. Other data at rest is not encrypted by the application, so use disk or volume encryption. TLS is your reverse proxy's or ingress's job.
- **Job roles read as viewers.** The pages built for release, project and product managers and developers are not there yet. Give those people a rank as their role and the job role as an extra role.
- **Default member role.** The **Add Member** form starts at `TESTER`. An invitation starts at `QA_ENGINEER`, and invitees join the selected projects with the role you chose on the invitation.
- **MongoDB and model weights are separate in an air-gapped install.** The offline bundle does not include the MongoDB image or any model weights. See the [offline model pack](../../../../user-guide/offline-model-pack.md).
- **A green health check proves that services answer.** An upload that becomes a finished run is the stronger check that queues and workers are healthy.

## Next steps

- Hand the instance to the team: [developer and SDET guide](developer-sdet.md), [QA engineer guide](qa-engineer.md), [QA lead and release manager guide](qa-lead-release-manager.md). The index of guides is [README.md](./README.md).
- Operate it: [administration](../../../../user-guide/administration.md), [roles and permissions](../../../../user-guide/roles-and-permissions.md), [troubleshooting](../../../../user-guide/troubleshooting.md).
- Deploy it for a team: [deployment guide](../../../operations/deployment.md), [Compose](../../../operations/deploy-compose.md), [Kubernetes](../../../operations/deploy-kubernetes.md), [OpenShift](../../../operations/deploy-openshift.md).
- Configure AI and integrations: [AI features](../../../../user-guide/ai-features.md), [integrations](../../../operations/integrations.md), [configuration reference](../../../reference/configuration.md).
- Know what is stored: [Data and privacy](../../../../DATA_AND_PRIVACY.md), [compliance notes](../../../../user-guide/compliance.md), [upgrading](../../../../UPGRADING.md).
- In the app, the in-app guide at `/docs` on your instance explains every page, and the API reference is at `/api-docs`.
