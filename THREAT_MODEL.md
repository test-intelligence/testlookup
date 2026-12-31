# TestLookup Threat Model

This document describes where data flows, what guarantees the offline mode provides, and what boundaries the system enforces. It was last reviewed against the code on 2026-11-05 (commit 1ff1e78b); report a gap through the process in [SECURITY.md](SECURITY.md).

## Data flow summary

### Pull request drafting

Only opted-in projects with a current human sponsor can generate drafts. Signed
deliveries trigger a fresh read from the configured GitHub repository. The reader
applies the outbound policy and file exclusions. Source text, issue descriptions,
related documents and model replies are untrusted. The model cannot supply a
case ID, role or evidence excerpt. The server validates numbered references
against the pinned input before saving. Review and approval stay with people.

Draft comments use a project-specific marker separate from run summaries.
The worker rechecks opt-in, target and revision before writing. The outbound
message contains only counts, fixed status text and a dashboard link. For
reviewer alerts the relay rechecks subscription and reviewer access at delivery.
Project resets and exports do not transfer pending GitHub writes. See the
[design record](architecture/PR_TEST_DRAFTS.md).

### Run processing

```
Test Runner --> Ingest API (REST) --> Backend
                                       |
                        +--------------+--------------+
                        |              |              |
                   PostgreSQL       MongoDB        Valkey
                  (relational)     (event log)    (cache/broker)
                        |
                   Celery Worker
                        |
            +-----------+-----------+
            |                       |
         Ollama (local)     External LLMs (cloud)
         [offline-safe]     [requires AI_OFFLINE_MODE=false]
            |
         versitygw (S3-compatible object store)
```

## Trust boundaries

| Boundary | What crosses it | Protection |
|----------|----------------|------------|
| **User to Backend** | HTTP requests (JWT / API key) | TLS in production, JWT validation, role-based access control, project-scope tenant isolation |
| **Backend to PostgreSQL** | SQL queries | Async connection pool with timeout, parameterised queries (no string interpolation), row-level tenant isolation via `project_id` WHERE clauses |
| **Backend to MongoDB** | Pipeline event writes | Authenticated connection, write-only from backend (no user-facing reads bypass the backend) |
| **Backend to Valkey** | Cache reads/writes, Celery task dispatch, token denylist | Password-authenticated, private network only |
| **Backend to object storage** (versitygw, or any S3-compatible store) | Reports, attachments, exports, compliance packs, RAG documents | Authenticated via access key, bucket policy, private network |
| **Backend to Ollama** | LLM inference prompts | Private network only, no auth (Ollama doesn't support it), PII-redacted input |
| **Backend to External LLMs** | LLM inference prompts, and text to embed when OpenAI embeddings are selected (test and suite names, defect titles, knowledge chunks, search queries) | API key auth, HTTPS, PII-redacted input (embedding requests pass the same redaction), gated by `AI_OFFLINE_MODE`; a provider key from the environment is sent only to the provider's own endpoint, and a custom base URL needs a key stored in Settings > AI Configuration |
| **Backend to GitHub** | Check run posts | PAT auth, HTTPS, gated by `AI_OFFLINE_MODE` + `github_checks` flag |
| **Backend to Webhook receivers** | Event payloads | HMAC-SHA256 signed, HTTPS recommended, gated by `AI_OFFLINE_MODE` + `outbound_webhooks` flag |
| **Backend to Slack / Teams** | Notification title, body and failure metadata | Webhook URL held per deployment, per user or per team, gated by `AI_OFFLINE_MODE` (destination residency; `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` names exceptions for the deployment's own webhooks only) |
| **Backend to SMTP relay** | Notification, digest and report emails; the SMTP test email; the health probe's login | SMTP credentials, TLS/STARTTLS, gated by `AI_OFFLINE_MODE` (relay residency; `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` names exceptions; recipients judged by `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS`) |
| **MCP Server to Backend** | REST API calls | Stdio uses its configured login or API key; network MCP validates and forwards each caller's credential (an access token, or an API key or OAuth token where the operator allows it) without a shared service identity. An OAuth token goes with a proof keyed by a secret the MCP server shares with the API, and the API accepts the token only with it |
| **An assistant's OAuth client to Backend** (ChatGPT, Claude) | Authorization codes, refresh tokens | Off unless `MCP_OAUTH_ENABLED`. Public clients with PKCE (S256), identified by a metadata document on a host the operator lists or registered by an administrator; redirect addresses on an operator list; each connection approved by a signed-in person and bound to that person, one project, a scope set without `project:admin` and one MCP server. Threats and controls: [OAuth sign-in](docs/architecture/mcp-oauth-design.md#threats-and-controls) |
| **CLI to Backend** | REST API calls | Same JWT/API key auth |
| **SAML identity provider to Backend** (SSO) | Sign-in responses and logout requests | Signatures verified against the configured IdP certificate (signxml over lxml with entity resolution and network access off; defusedxml for the other SAML parsing); a response must answer a request TestLookup issued (`InResponseTo`), and replayed or unsolicited messages are refused; the relay state is burned before use |
| **SCIM client to Backend** (provisioning) | User and group create/update/deactivate | Bearer tokens issued by an ADMIN at `/api/v1/scim-tokens`, stored as hashes, checked on every `/scim` call |
| **Anyone holding a share link** | One shared run report (HTML), no JWT | 64-character random token, only its hash stored; default expiry 7 days; every view audited with an 8-character token hint. Creating a link needs the QA_LEAD role in the run's project. Treat the link as a bearer credential |
| **Backend to knowledge sources** (RAG connectors) | Fetches of external documents | Only while the `knowledge_rag` flag is on; URL sources of both kinds (`external_url` and `internal_url`) must pass a scheme check and the deployment-wide domain allow-list an ADMIN maintains, on create, on every sync and for each redirect target, and neither is fetched in offline mode. The allow-list is empty on a new install, and an empty list admits every host; what stops a fetch of an internal address then is the public-only transport, which refuses private, loopback and link-local targets at connect time. The allow-list narrows which public hosts may be fetched: set it before turning `knowledge_rag` on. Jira and Confluence ids must match the exact id shape before they go into a request path |
| **Backend to Jira, GitLab, Splunk, OpenShift** | Issue creation, comments, log searches, pod lookups | Admin-configured credentials over HTTPS; Splunk and OpenShift lookups are no-ops under `AI_OFFLINE_MODE`, and integration-health probes never dial these services while it is on. Jira uses one service account for the whole deployment: a project reaches only the Jira project in its Jira key (set by an administrator); a project without one uses the default Jira project, and only a QA lead or administrator may name another. Jira knowledge sources follow the same rule. Restricting the service account in Jira remains the outer limit |
| **Test runners and users to the upload endpoints** | Result files and ZIP archives | A request body is counted while it is received and refused with 413, before the credential is checked, once it passes the route's limit: 100 MiB on the result and archive upload routes (`REQUEST_BODY_UPLOAD_MAX_BYTES`) and 10 MiB on every other route (`REQUEST_BODY_MAX_BYTES`). One result file may be at most 50 MB; that check runs in the handler, after the body has been received, and bounds what is held in memory (the file is read in 1 MB chunks). One report may carry at most `INGEST_MAX_RESULTS_PER_UPLOAD` results. Report ZIP archives are capped at 200 MB uncompressed, 5,000 entries, 50 MB per entry and a 100:1 compression ratio (`MAX_ARCHIVE_*` settings); a project-data import archive is a different format with its own, larger caps: 1 GiB uncompressed, 10,000 entries, 64 MiB per entry and a 200:1 ratio, or with run history 8 GiB, 40,000 entries, 256 MiB per entry and 200:1. In an archive with run history, the files a test run attached are copied as they are and never unpacked, so one of them may itself be a ZIP and may pack better than the ratio; the size caps hold for them, and every member the import reads is held to all of the checks. An archive with the files attached to test cases and to results of test plan runs is held to the same caps as one with run history. Such a file is stored as it is and never unpacked, so it may itself be a ZIP; it is held to the ratio, and this deployment checks its type and size and scans it for malware before it is stored. XML formats (JUnit, TestNG, NUnit, TRX, xUnit, Robot) are parsed with defusedxml. There are two separate ingest rate limits, each per project per minute: 200 batches, shared by the JSON, file and live-batch ingest routes (`INGEST_RATE_LIMIT_PER_MINUTE`), and 20,000 single events on the live-event route (`INGEST_EVENT_RATE_LIMIT_PER_MINUTE`). A build written straight to the object store (`<project>/runs/<build>/`) is held to the same result cap and to 50 MiB per object (`INGEST_DROP_MAX_OBJECT_BYTES`). A test case import in the background takes a CSV file or workbook of up to 50 MB: the handler stops reading there, a workbook whose members expand past 200 MB is refused before it is opened, and the worker stops at 50,000 rows. The file is stored under a name the server makes, never the uploaded one, and is removed when its import is over |
| **Testers attaching files to a test plan result** | Images, videos, PDF, ZIP and text files of up to 25 MiB (`EVIDENCE_MAX_FILE_BYTES`) | Needs a signed-in session or an API key with the permission to record results in that project, and at most 10 files per result. The type comes from the extension and is checked against the first bytes; HTML, SVG and programs are refused. With `MALWARE_SCAN_ADDRESS` set, a ClamAV daemon checks the file before it is stored, and a scanner that does not answer refuses it; without a scanner the file is stored and marked as not scanned. TestLookup never unpacks a ZIP from here or reads the content of a file. A file is stored under its own id, never under the name the person gave it, and is always sent back as a download (`Content-Disposition: attachment`, `nosniff`, `no-store`), to members of the project only. Attaching, removing and downloading are audited |

## Public entry points

Every other route needs a signed-in session or an API key. The routers below are registered without that requirement (`PUBLIC_ROUTERS` in `backend/app/bootstrap.py`); each route on them either checks a credential of its own or is meant to be open. A test fails when a router is added to that list without a row here (`backend/tests/regression/test_threat_model_lists_public_routers.py`). This table was last checked against the code on 2026-12-09.

| Router | What it serves | What it accepts instead of a session |
|---|---|---|
| `routers/auth.py` | Sign-in, registration, token refresh, password reset, invitation acceptance | The credential being presented (password, refresh token, one-time reset or invitation token); rate-limited per address. Also `POST /api/v1/auth/demo-login`: a passwordless session for the account named in `DEMO_USERNAME`, answered with 404 unless `DEMO_MODE` is on; it refuses an administrator, a service account and an account with MFA, and the demo-mode middleware keeps the session read-only. Never enable `DEMO_MODE` on a deployment that holds real data |
| `routers/mfa.py` | Second-factor verification and forced enrolment | The short-lived interstitial MFA token issued after the password step; the remaining routes require a session themselves |
| `routers/sso.py` | SAML and OIDC metadata, login redirects, assertion and callback handlers | The identity provider's signed response; state, nonce and PKCE for OIDC |
| `routers/scim.py` | SCIM 2.0 provisioning | A SCIM bearer token issued by an administrator (hash stored) |
| `routers/oauth.py` (`public_router`) | OAuth sign-in for assistants: the authorization server's metadata, the token and revocation endpoints, and token introspection | An authorization code with its PKCE verifier, a refresh token, or the token being revoked (rate-limited per address); introspection needs a token with the MCP server's proof. Every route answers 404 unless `MCP_OAUTH_ENABLED` is on |
| `routers/stream.py` | Live result sessions from test runners | An API key (`X-API-Key`), then the session token it issues |
| `routers/live.py` | The live view WebSocket and live events | An access token sent in the first WebSocket message (checked like any session, then against project membership), or a project-scoped API key for events |
| `routers/webhooks.py` | The object-store upload notification (`POST /webhooks/minio`) | The shared webhook secret (`verify_webhook_secret`) |
| `routers/feedback.py` (`jira_webhook_router`) | Jira's issue-resolution webhook | An HMAC signature over the body |
| `routers/github_deliveries.py` | GitHub pull request notifications | HMAC-SHA256 over the raw body with a project or App secret. Match host, repository and App installation. The worker reads current state from GitHub. |
| `routers/gitlab_deliveries.py` | GitLab merge request notifications | The project signing secret authenticates the delivery ID, timestamp and raw body with HMAC-SHA256. The timestamp must be within five minutes. Only projects explicitly configured for legacy tokens accept `X-Gitlab-Token`, and only without signing headers. Matching deliveries queue a fresh read from the configured GitLab project. |
| `routers/bitbucket_deliveries.py` | Bitbucket Data Center and Cloud pull request notifications | The endpoint must match the configured edition. One `X-Hub-Signature` must authenticate the raw body with the project’s HMAC-SHA256 secret. Only a supported event for the configured destination repository queues a fresh read. |
| `routers/shared_reports.py` | One shared run report | The share link's 64-character token (see the share-link row above) |
| `routers/project_data_download.py` (`public_router`) | `GET /api/v1/project-data-downloads/{data_job_id}`: a browser download of a project export | A single-use ticket, valid for 60 seconds, bound to the job and the user who asked for it; that user's access is checked again before the first byte. Treat the URL as a bearer credential until it is used |
| `routers/test_case_export_jobs.py` (`public_router`) | `GET /api/v1/test-management-downloads/{job_id}`: a browser download of a background test case export | A single-use ticket, valid for 60 seconds, bound to the job and the account that started it; that account's access to the project is checked again before the first byte. Treat the URL as a bearer credential until it is used |
| `routers/agent_invoke.py` (`stream_router`) | Progress events of one agent invocation (server-sent events) | A short-lived, single-use ticket issued by the protected invocation route |
| `routers/observability.py` | Browser error and web-vitals reports from the web app | Nothing: open by design; each batch and each field is size-capped, and what it receives goes to the server log as untrusted text |
| `routers/sdk.py` | Downloads of the client SDKs and the CLI wheel | Nothing: the files hold no secret or customer data |
| `routers/health.py` | Liveness, readiness and version | Nothing: open by design; `/health/version` shows the version and commit |

The API reference pages (`/api-docs`, `/api-docs/redoc` and their assets under `/api-docs/assets/`) are also served without a session, by `routers/api_docs.py`, which `main.py` mounts only when `API_DOCS_ENABLED` is on. They are static files shipped in the image, checked against a manifest before serving, under a Content Security Policy that admits only this origin; the OpenAPI document they load lists route shapes, not data.

## Offline mode guarantees

When `AI_OFFLINE_MODE=true`:

| Category | Behaviour |
|----------|-----------|
| **LLM inference** | Only a local provider is used: Ollama, LM Studio, LocalAI or vLLM, and only at a loopback or private address. No cloud LLM calls (OpenAI, Gemini, etc.) are made regardless of `LLM_PROVIDER` config. |
| **GitHub Checks** | Silent no-op. `github_checks_service` returns early before any network call. |
| **Outbound webhooks** | Silent no-op. `webhook_service.emit_event` returns 0 without touching the DB. |
| **RAG faithfulness (Ragas)** | Falls back to Ollama evaluator regardless of `rag_faithfulness_evaluator` config. |
| **Weekly retro digest narrative** | Falls back to the deterministic template path without calling the LLM. |
| **Feature flags** | Still functional (flags resolve via Valkey/Postgres, both local). The offline gate is checked BEFORE the feature flag in every outbound service. |
| **Slack / Teams notifications** | Delivered only to a destination that resolves to a loopback or private address — a self-hosted webhook on the LAN still works, a public one is refused. The deployment's own webhooks may also go to a host the operator names in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`; a webhook set per user or per team never uses that list. |
| **Email (SMTP)** | Same rule: an internal relay is allowed, a public relay is refused unless the operator names it. Applies to every SMTP connection the application makes: notifications, digests, report emails, the settings page's test email and the health probe. The **recipients** are judged too: with `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` set, every recipient must be in it; without it, an on-box relay may deliver and a named off-box relay is refused, because it would deliver to any mailbox. |
| **Integration-health probes** | A probe never dials where its integration may not: Slack's API and the SMTP relay only when on-box; Jira, GitHub, Splunk and OpenShift not at all. It reports `skipped`, with the reason. |
| **OAuth sign-in for assistants** | The description an assistant publishes about itself is fetched only from hosts the operator names in `MCP_OAUTH_CLIENT_ID_HOSTS`, also in offline mode: naming a host is the written exception. The list is empty by default and nothing is fetched. |
| **Splunk log search, OpenShift pod lookups** | Silent no-op. The triage agent's Splunk search and the OpenShift pod lookups (ingestion and triage) return without a network call, whatever `SPLUNK_ENABLED` and `OCP_ENABLED` say. |
| **Ingestion** | Fully functional. No network calls. |
| **Analysis (rules/ML)** | Fully functional. No network calls. |
| **Dashboard / API / CLI / MCP** | Fully functional. All traffic is local. |

**The switch in Settings > AI covers LLM calls only.** Every guarantee in this table is tied to `AI_OFFLINE_MODE` in the deployment's environment. The "Offline" switch on the Settings > AI page can turn offline mode on for LLM calls (model inference and the Ollama availability probes) when the environment leaves it off, but it does not stop Slack, Teams, email, webhooks, GitHub, GitLab, Jira, Splunk, OpenShift or knowledge-source requests: those read the environment variable only. For a deployment that must make no outbound requests, set `AI_OFFLINE_MODE=true` in the environment.

**What CAN still egress when offline mode is on:**
- Docker image pulls (if the images aren't pre-cached)
- DNS lookups (if the host's DNS resolver isn't local)
- NTP time sync
- Ollama model pulls (if the model isn't pre-cached in the volume)

These are infrastructure-level, not application-level. An air-gapped deployment that pre-caches images and models, and names no host in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` will see zero application-level egress from those integrations. Offline mode governs the integrations the application itself calls (LLM providers, GitHub, GitLab, Jira, Splunk, OpenShift, webhooks, chat, mail, knowledge sources). It does not govern destinations an operator configures as infrastructure: a single sign-on identity provider (SAML or OIDC discovery, keys and token exchange), OpenTelemetry export (`OTEL_EXPORTER_OTLP_ENDPOINT`), a Vault server (`SECRET_PROVIDER_VAULT_ADDR`) and an external S3 endpoint. Fence those with network policy and list them in your processor inventory. (An on-box mail relay forwards wherever its own MTA policy sends mail; `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` fences that at the application too.)

Note on how the notification channels are gated: the check is **where the
destination resolves**, not what the channel is called. That is deliberate in
both directions — an air-gapped site's own Slack-compatible webhook or mail
relay is on the LAN and keeps working, while `smtp.gmail.com` is egress however
ordinary "email" sounds. A destination that cannot be resolved is refused, so
"we could not prove this stays on-box" denies rather than allows.

An operator who wants one hosted destination while keeping the rest of the
ceiling -- a SaaS Slack workspace, say -- names it in
`OFFLINE_NOTIFICATION_ALLOWED_HOSTS` (comma-separated; `.example.com` matches
subdomains). That is an exception the operator writes down, and the API warns
at startup about every configured destination offline mode will refuse.

The list is per host, and a hosted service puts every customer on the same
hosts: allow-listing `hooks.slack.com` admits every Slack workspace, and
`.webhook.office.com` every Teams tenant, not only the operator's. So the list
covers only the deployment's own destinations: the global Slack and Teams
webhooks and the SMTP relay, which an admin configures. A webhook a user sets
in their notification preferences, or a QA lead sets for a team, is judged by
residency alone, whatever the list says. For mail the relay is judged, not the
recipient: an allow-listed hosted relay delivers wherever an address points,
including a user's own email override.

Until 2026-09-10 these three channels were gated by nothing at all and were
absent from the table above, which is how it went unnoticed.

## Authentication and authorization

| Mechanism | Scope | Storage |
|-----------|-------|---------|
| **JWT** | Per-user session, short-lived (configurable expiry) | Signed with `JWT_SECRET_KEY`, refresh tokens in Postgres (hashes only); in the browser, `localStorage` (see below) |
| **API keys** | Per-user or per-project, long-lived | SHA-256 hash stored in Postgres, raw key shown once at creation |
| **Role hierarchy** | VIEWER < TESTER < QA_ENGINEER < QA_LEAD < ADMIN | Stored as `String(20)` on `users` and `project_members` |
| **Job roles** | RELEASE_MANAGER, PROJECT_MANAGER, PRODUCT_MANAGER, DEVELOPER, AGENT | Not ranks: each counts as VIEWER on a guard that names no permission (fail closed) and holds an explicit permission set (`backend/app/core/permissions.py`); extra job roles in `additional_roles`; on a project write the instance and project permissions intersect |
| **AI agent principals** | `principal_type = 'agent'` users with a human sponsor | Keys only (bound, scoped, expiring); effective permissions = grants ∩ sponsor ∖ `AGENT_FORBIDDEN`, rechecked every request; sign-in paths refuse agents; `agent_principals` flag is the kill switch (`backend/app/core/agent_principals.py`) |
| **Project scope** | Every data query is filtered by project membership | `require_project_access()` dependency, `get_accessible_project_ids()` returns None for ADMIN (no filter) |
| **Dual auth** | Endpoints accept either JWT or API key | `get_current_user_or_api_key()` tries JWT first, then API key |
| **MFA** | Optional per user, enforceable by policy | TOTP (RFC 6238) seed per user with one-time recovery codes; enrolling, disabling and reissuing codes are audited |
| **SSO / SCIM** | Sign-in through a SAML IdP; provisioning from the IdP | See the SAML and SCIM rows under trust boundaries |

### Where the browser keeps the session

The web app keeps the access token, the refresh token and the signed-in user's profile in the browser's `localStorage`, so a reload or a new tab stays signed in. Any script that runs on the app's origin can read `localStorage`. A script-injection flaw in the web app, or a compromised script in its bundle, would therefore expose both tokens, which an `HttpOnly` cookie would not. This is an accepted trade-off. What limits the damage:

- **Short access tokens.** An access token lasts 30 minutes by default (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`). The cloud example files suggest the same value.
- **Refresh rotation with replay detection.** A refresh token works once and is replaced on use. Presenting one that was already replaced immediately revokes every refresh token of that user and ends their access tokens, so a copied refresh token cannot create a second renewable session branch. The web app serializes refreshes within and across tabs. Signing out and changing the password revoke tokens as well. A token revoked that way is refused if presented again and changes nothing else. An administrator can end every session of an account without deactivating it (`POST /api/v1/users/{user_id}/revoke-sessions`). A person can list their own sessions and end one (`GET` and `DELETE /api/v1/auth/sessions`); the ended device's access token still runs out its remaining minutes. `SESSION_ABSOLUTE_LIFETIME_HOURS` (off by default) ends a session a set time after the sign-in however often it is refreshed.
- **Content Security Policy.** The page loads scripts only from its own origin (`script-src 'self'`, so no inline script and no `eval`), allows no plugins (`object-src 'none'`) and no foreign `<base>` or form target. It connects only to its own origin (`connect-src 'self'`, which covers the live view's same-origin WebSocket) and loads images only from itself, so an injected script has no direct channel to another host.

The stronger design, a refresh token in an `HttpOnly; Secure; SameSite=Strict` cookie with the access token held in memory only, is not implemented.

### Sign-in rate limits and the client address

The sign-in routes are limited per client address (10 sign-ins a minute), and `/api/v1/auth/login` also per typed account name (`LOGIN_ATTEMPTS_PER_USERNAME_PER_MINUTE`, 20 a minute by default), whatever address the attempts come from. In production and staging the counters are kept in Valkey, so a limit is one figure for every worker and pod; while Valkey cannot be reached each worker process counts on its own (`RATE_LIMIT_SHARED_STORAGE`). The account lockout after repeated wrong passwords is separate and stored in Postgres.

Behind a proxy, the client address used for these limits and written to audit rows comes from `X-Forwarded-For`, and only when the connection arrives from a peer listed in `TRUSTED_PROXY_IPS`: it is the right-most entry of the header that is not itself a trusted proxy. Every proxy placed in front of TestLookup must therefore overwrite `X-Forwarded-For` or append the address it saw to it; a trusted proxy that passes the header through unchanged lets a client pick its own address, and with it a fresh rate-limit budget.

## PII redaction

Uploaded and generated text passes through the redaction rules before:
- **Persistence**: uploaded results through the ingestion sanitiser (`ingestion_sanitization.sanitize_test_result_payload`), other text through `sanitize_for_persistence()`
- **Logging**: `redact_log_field()` / `redact_log_message()` in the structlog chain (`core/logging_config.py`). A log message gets credentials and e-mail addresses redacted, not the phone, card, SSN and IP patterns, which would eat byte counts, build numbers and host addresses
- **LLM prompts**: `sanitize_for_llm()` before any LLM call
- **Reports**: `sanitize_for_report()` before PDF/HTML rendering

A value redacted by its key name becomes `[REDACTED]`; text patterns use `[REDACTED_EMAIL]`, `[REDACTED_IP]`, `[REDACTED_PHONE]`, `[REDACTED_SSN]`, `[REDACTED_CC]`, `[REDACTED_JWT]` and `[REDACTED_AWS_KEY]`. Nested values are walked 10 levels deep (16 in stored evidence, 20 in project exports); anything deeper is replaced whole. A value is redacted by its key name when the name, however it is cased or separated (`clientSecret`, `client-secret`, `CLIENT_SECRET`), is a known secret or personal-data name or ends in a secret suffix such as `_token`, `_password`, `_secret` or `_api_key`; counters, flags and cursors that only contain such a word are kept. Text values also pass the pattern rules.

**What is NOT redacted:**
- Ordinary text in test names, step names, build labels and branch names. These are shown, searched and grouped on, so they get only the high-precision rules: provider token shapes, long random runs and credentials in a URL are removed, and e-mail addresses and other personal data in a name are kept
- Error messages (may contain user data embedded by the test runner -- the redactor catches common patterns like emails, IPs, tokens, but cannot guarantee coverage of arbitrary application data)
- Commit hashes
- Project and run metadata

## Secret storage

Secrets (PATs, SMTP credentials, LLM API keys) are stored via `secret_service` using Fernet symmetric encryption. The key is derived from `APP_SECRET_KEY` with PBKDF2-HMAC-SHA256, so the raw value is never used as a key, and a key below the minimum length fails closed. During a rotation, `APP_SECRET_KEY_PREVIOUS` keeps existing ciphertext readable (MultiFernet) until it is re-encrypted. Rotating `JWT_SECRET_KEY` signs users out but does not re-key stored secrets. Secrets are:
- Never logged (structlog filters by key name and by the known forms of a credential: this product's API keys and SCIM tokens, GitHub and GitLab tokens, provider keys, encrypted values)
- Never returned in API responses (only a `has_*` boolean hint)
- Never included in compliance pack exports
- Rotatable via the Settings UI (ADMIN only, audited)

## Pull request inputs

CI change uploads require an active project, its feature flag and a write-capable project key with ingest access. The server caps the streamed JSON body, validates paths and recomputes the manifest after exclusions and redaction. Build-supplied reports are isolated under the CI provider. They cannot supply a trusted review link, assert a host identity, close a host request, start model work or post a comment. A compromised build could misreport its own changes. Use a trusted pipeline with a scoped secret, keep untrusted code away from it and check the report against the source repository before relying on it.

The [pull request draft design](architecture/PR_TEST_DRAFTS.md) treats every title, path, patch, ticket and model output as untrusted. The storage layer keeps identifiers and file metadata separate from source content. A parent lock and a revision check protect against stale results. Project reset and expiry must remove source metadata without deleting independent case history.

Before enabling intake, verify the signature against the original request body, bind the current repository to each authorized project, and re-read host state before acting on a delivery. Prevent redirects to unapproved hosts and treat delivery IDs as untrusted. Render text without executing markup. Never give repository credentials or tools to the model. Redact inputs and validate references against the bounded source before saving evidence. Comments may expose counts and a review link only.

## Known limitations

1. **Ollama has no auth.** Anyone with network access to the Ollama port (default 11434) can send inference requests. Deploy behind a firewall or use Docker network isolation.
2. **Valkey has password auth but no TLS by default.** Production deployments should enable Valkey TLS or keep it on a private network.
3. **The MCP network transports (Streamable HTTP and SSE) expose privileged tools over the network.** Every request requires the caller's bearer credential; SSE binds the session to it and Streamable HTTP keeps no session. The stdio transport is implicitly local. The network transports still belong behind a TLS-terminating reverse proxy in production. With `TESTLOOKUP_MCP_API_KEY_AUTH=true` a long-lived API key is a valid network credential, so give assistants scoped, project-bound, expiring keys. With OAuth sign-in on, the web address's metadata, token and revocation routes have to be reachable from the assistant's provider as well. Whatever a connected assistant reads is sent to the provider of its model; offline mode does not govern that.
4. **A share link is a bearer credential.** Anyone who has the URL can read that report until the link expires or is revoked. Share only with people who may see the run.
5. **PII redaction is heuristic-based.** It catches common patterns but cannot guarantee 100% coverage of arbitrary user data embedded in test output. Customers with strict PII requirements should pre-sanitise test results before ingestion.
6. **`AI_OFFLINE_MODE` is a runtime flag, not a build-time flag.** A misconfigured deployment could toggle it off. For air-gapped environments, consider network-level egress controls as a defence-in-depth layer.
