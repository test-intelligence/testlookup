# Getting started for security reviewers

This guide is for the security or risk reviewer who decides whether TestLookup may be installed at your company. TestLookup is open-source (Apache-2.0), self-hosted software test intelligence. You will not use it every day, so this page gives you one evaluation path: what to read and in what order, what is on or off on a new install, what can leave the deployment, and what the project does not have. It describes TestLookup 0.1.1.

**How this guide was checked:** checked in code only, at commit `efda6699e`. Nothing here was tested on a running instance.

The setting names below are environment variables read by the backend (`backend/app/core/config.py`) unless a row says otherwise. Check each one on your own instance before you rely on it.

## 1. Read these, in this order

All of these files are in the repository. Read the first five before you look at anything else.

| Order | Document | What it answers |
|---|---|---|
| 1 | [SECURITY.md](../../../../SECURITY.md) | Which versions get fixes, how to report a vulnerability, response targets, scope |
| 2 | [THREAT_MODEL.md](../../../../THREAT_MODEL.md) | Trust boundaries, every route that needs no session, what offline mode covers, known limitations |
| 3 | [DATA_AND_PRIVACY.md](../../../../DATA_AND_PRIVACY.md) | What is stored, where, what can leave your network, export and erasure |
| 4 | [user-guide/compliance.md](../../../../user-guide/compliance.md) | A mapping of controls to code, and a long section on what TestLookup does not provide |
| 5 | [docs/maintainers/limitations.md](../../../maintainers/limitations.md) | Operational limits the maintainers have written down |
| 6 | [docs/architecture/security.md](../../../architecture/security.md) | A short overview of the implemented boundaries, with links into the code |
| 7 | [architecture/SECURITY.md](../../../../architecture/SECURITY.md) | The long design record for authentication, authorization and audit |
| 8 | [user-guide/roles-and-permissions.md](../../../../user-guide/roles-and-permissions.md) | What each role can do |
| 9 | [docs/operations/configuration.md](../../../operations/configuration.md) | Every setting and its default |
| 10 | [docs/operations/feature-flags.md](../../../operations/feature-flags.md) | Every feature flag, with its default on a new install and on an upgraded one |
| 11 | [docs/operations/audit-protection.md](../../../operations/audit-protection.md) | Database protection of audit records, and what it does not stop |
| 12 | [docs/operations/audit-archive-custody.md](../../../operations/audit-archive-custody.md) | Keeping audit records outside the instance |
| 13 | [docs/operations/identity-event-retention.md](../../../operations/identity-event-retention.md) | Which sign-in records can expire, and which are always kept |
| 14 | [user-guide/administration.md](../../../../user-guide/administration.md#backup-restore--upgrades) | Backup, restore, upgrades and retention policies |
| 15 | [k8s/components/backup/README.md](../../../../k8s/components/backup/README.md) | The Kubernetes backup job |
| 16 | [user-guide/air-gapped-install.md](../../../../user-guide/air-gapped-install.md) | Installing from the offline bundle with no internet access |
| 17 | [docs/operations/deploy-kubernetes.md](../../../operations/deploy-kubernetes.md) | Network policies, secrets and pod settings on Kubernetes |
| 18 | [user-guide/assistant-connectors.md](../../../../user-guide/assistant-connectors.md) | What an AI assistant connected through the MCP server can read |
| 19 | [RELEASING.md](../../../../RELEASING.md) | How a release is built, scanned and promoted, and how to verify an image |
| 20 | [THIRD_PARTY_NOTICES.md](../../../../THIRD_PARTY_NOTICES.md), [NOTICE](../../../../NOTICE), [LICENSE](../../../../LICENSE) | Licences of the product and its dependencies |
| 21 | [GOVERNANCE.md](../../../../GOVERNANCE.md), [MAINTAINERS.md](../../../../MAINTAINERS.md), [SUPPORT.md](../../../../SUPPORT.md) | Who maintains the project and what support exists |

The threat model says when it was last reviewed against the code. Compare that date with the release you install.

## 2. On or off by default

"Off" means a new install does not do it until an administrator or operator changes the named setting.

| Area | Default | Setting or flag |
|---|---|---|
| Offline mode | **On** | `AI_OFFLINE_MODE=true` |
| Hosted model providers (OpenAI, Gemini, Anthropic, OpenRouter) | **Refused** while offline mode is on. The default provider is the local one | `LLM_PROVIDER=ollama`, `AI_OFFLINE_MODE` |
| Outbound integrations (Jira, GitHub, GitLab, webhooks, Splunk, OpenShift, knowledge sources) | **Blocked** while offline mode is on. The flags `github_checks`, `gitlab` and `outbound_webhooks` are on for a new install, so turning offline mode off is the step that opens them | `AI_OFFLINE_MODE`, `SPLUNK_ENABLED=false`, `OCP_ENABLED=false` |
| Slack, Teams and email | Email is **off**. While offline mode is on, the deployment's own Slack and Teams webhooks and mail relay reach only a loopback or private address, or a host you list | `SMTP_ENABLED=false`, `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` (empty) |
| Single sign-on (SAML, OIDC) | **Off** | `SSO_ENABLED=false` |
| SCIM provisioning | **Off** | `SCIM_ENABLED=false` |
| Self-service registration | **Off** | `REGISTRATION_ENABLED=false` |
| Requiring MFA | **Off**. Any signed-in user can enrol in TOTP for their own account | `require_mfa` in the MFA policy (**Admin → Security & access → MFA & lockout**, `/settings/mfa-policy`) |
| Account lockout | **On**: 10 wrong passwords, locked for 15 minutes | `lockout_enabled`, `lockout_threshold`, `lockout_duration_minutes` in the same policy |
| Password hashing | Argon2id for every password set now. An older account can still hold a bcrypt hash until its password is changed | Not a setting. Minimum length 8, `PASSWORD_MIN_LENGTH` |
| Access token lifetime | 30 minutes, refresh token 7 days | `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `JWT_REFRESH_TOKEN_EXPIRE_DAYS` |
| Session idle timeout | **Off** | `SESSION_IDLE_TIMEOUT_MINUTES=0` |
| Session absolute lifetime | **Off**: a session lasts as long as it is refreshed | `SESSION_ABSOLUTE_LIFETIME_HOURS=0` |
| API keys | Available. Only a SHA-256 hash of a key is stored | |
| API key scopes | **Not required**. A key with no scopes has full access with its owner's role | `API_KEY_REQUIRE_SCOPES=false` |
| API key expiry | **Not required** | `API_KEY_MAX_LIFETIME_DAYS=0` |
| Review before a report is shared | **Recorded, not enforced**. A would-be refusal is written to the audit log and the report is still sent | `REVIEW_GATE_ENFORCED=false` |
| The approver of a quarantine or a defect must differ from the person who proposed it | **Off** | `QUARANTINE_APPROVER_MUST_DIFFER=false` |
| Signed-in person required for governance actions | **Off**: an API key can approve a quarantine or a defect, override a run recommendation or publish a gate policy | `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=false` |
| Signed-in person required to change users, memberships, SSO and SCIM tokens | **Off** | `IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION=false` |
| MCP server, API key from a network caller | **Off** | `TESTLOOKUP_MCP_API_KEY_AUTH` (MCP server) |
| MCP server, OAuth sign-in for assistants | **Off**: every OAuth route answers 404 | `MCP_OAUTH_ENABLED=false` (API), `TESTLOOKUP_MCP_OAUTH` (MCP server) |
| Database protection of audit tables | **Off** | **Admin → Security & access → Audit dashboard → Protection in the database** (administrators) |
| Signed checkpoints over audit tables | **Off** | `AUDIT_SEAL_ENABLED=false` |
| Sending audit rows to your collector | **Off** | `AUDIT_STREAM_URL` (empty) |
| Secret store (Vault) | **Off**. Stored credentials are encrypted with a key derived from `APP_SECRET_KEY` | `SECRET_PROVIDER_VAULT_ADDR` (empty) |
| Trace export | Nothing is exported until you name a collector | `OTEL_EXPORTER_OTLP_ENDPOINT` (unset) |
| API reference pages | **On**, served without a session | `API_DOCS_ENABLED=true` |
| Read-only public demo | **Off**. Never turn it on where real data is held | `DEMO_MODE=false` |
| Refusing to start on weak configuration | Strict baseline **off**. Placeholder secrets in production or staging, and a placeholder `JWT_SECRET_KEY` in development, always stop the start. Other faults are only reported until you set `SECURITY_BASELINE=strict` | `SECURITY_BASELINE=off` |
| Telemetry to the project | **None**. The code has no analytics, crash reporting or update check. The vector store client is created with its own telemetry off, and the bundled Ollama container runs with `OLLAMA_NO_CLOUD=1` | |

Feature flags are stored in the database, and an upgraded install keeps the values it had. Read [feature flags](../../../operations/feature-flags.md) for both columns.

## 3. Offline mode: what it covers and what it does not

Offline mode is a rule inside the application. It is not a firewall, and it can be turned off by whoever controls the deployment's environment.

**What it covers.** While `AI_OFFLINE_MODE=true`:

- A hosted model provider is refused. A local model server (Ollama, LM Studio, LocalAI, vLLM) is used only at a loopback or private address.
- GitHub checks and outbound webhooks do nothing. The threat model says the same for GitLab, Jira, Splunk, OpenShift and knowledge-source fetches.
- Slack, Teams and email are judged by where the destination resolves. A private address is allowed. A public one is refused unless you list the host in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`. That is for the deployment's own Slack and Teams webhooks and mail relay. A webhook set by a user or a team never uses that list, and reaches a private address only if its origin is in `WEBHOOK_PRIVATE_ALLOWED_ORIGINS`. Mail to an outside domain also needs the domain in `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS`.

**What it does not cover.** These never read the setting:

- Sign-in through your SAML or OpenID Connect provider.
- A Vault server (`SECRET_PROVIDER_VAULT_ADDR`).
- Trace export (`OTEL_EXPORTER_OTLP_ENDPOINT`).
- The object store endpoint and the database URLs. Point them at a managed service outside your network and the data goes there.
- An AI assistant connected through the MCP server. Whatever it reads is sent to the provider of its model.
- Container image pulls, DNS, time sync and model downloads.

Three more things to know:

- The **Offline** switch on the AI settings page covers model calls only. Integrations and notifications follow the environment variable.
- A host you name in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` or `MCP_OAUTH_CLIENT_ID_HOSTS` is a written exception that offline mode honours. Both lists are empty by default.
- The Kubernetes base network policy denies by default, but it allows the backend and the workers to reach any address outside the cluster except the cloud metadata address (`k8s/base/networkpolicy.yaml`). If you need a hard limit, add your own egress policy or firewall.

The [threat model](../../../../THREAT_MODEL.md#offline-mode-guarantees) has the full table. The post [a local model and offline mode](../blog/local-model-and-offline-mode.md) walks through the same checks.

## 4. What leaves the deployment

| Configuration | What can leave |
|---|---|
| New install, nothing changed | Nothing is sent to the project. The application calls no hosted model and no integration. Image pulls, DNS, time sync and model downloads still happen unless you install from the offline bundle |
| Offline mode on, with infrastructure you configured | Sign-in traffic to your identity provider, traces to your collector, secret reads from your Vault, and data to the object store and databases you named |
| Offline mode on, with exceptions you listed | Slack, Teams or email to the listed hosts. Audit rows to `AUDIT_STREAM_URL` when its origin is on the private-origin allow-list. Assistant descriptions fetched from the hosts in `MCP_OAUTH_CLIENT_ID_HOSTS` |
| Offline mode off, hosted model selected | Prompts to that provider. Redaction of secrets and personal data runs first and is pattern matching, so it can miss things. If an administrator selects the OpenAI embedder, test names, suite names, defect titles and search queries are sent for embedding too |
| Offline mode off, integrations configured | What each integration sends: issues and comments to Jira, check runs and comments to GitHub or GitLab, notifications to Slack, Teams and email, signed event payloads to webhook receivers, log searches to Splunk |
| MCP server with an assistant connected, in any mode | Test names, errors, stack traces and analyses that the assistant reads go to the provider of the assistant's model |
| A share link, in any mode | One run report, to anyone who holds the link, until it expires or is revoked |

Stored credentials for these services are encrypted. Test results, error text, reports and audit rows are not encrypted by the application (see section 7).

## 5. Supply chain

These facts come from `.github/workflows/`.

- **Images.** CI builds three images, `backend`, `frontend` and `mcp`, on a push to `main` and pushes them to `ghcr.io/test-intelligence/testlookup`. The build steps name no target platform and run on an x86-64 runner, so the images are linux/amd64 only.
- **SBOM and provenance.** Each build sets `sbom: true` and `provenance: mode=max`. The release workflow also writes a CycloneDX SBOM for each image and keeps it as a workflow artifact for 90 days.
- **Signed build attestation.** CI records a signed build provenance attestation for each of the three image digests (`actions/attest-build-provenance`). The images are not signed with Cosign.
- **Release.** A release tag does not rebuild. The release workflow scans the exact digests CI built, runs the release checks, then adds the version tag to those digests.
- **Pinning.** Python dependencies are installed with `pip install --require-hashes` from lock files. JavaScript dependencies are installed with `npm ci` from the committed lock file. Base images in the Dockerfiles and the GitHub Actions in the workflows are pinned by digest or commit. Dependabot proposes updates weekly for most ecosystems.
- **Scanners that run.** Trivy scans dependencies on every CI run, builds and scans the images on a pull request that changes what goes into them, and scans the release digests again at release. It fails on a HIGH or CRITICAL finding that has a fix. Accepted findings are listed in `.trivyignore.yaml`. gitleaks scans the commits of each pull request and of each push to `main`, and the full history weekly. A Trivy job (weekly, and when the image list changes) reports on the third-party images the stack pulls (PostgreSQL, Valkey, MongoDB and others) and does not fail on findings. OpenSSF Scorecard runs on each push to `main` and weekly.

To verify an image, use the form given in [RELEASING.md](../../../../RELEASING.md), once for each of `backend`, `frontend` and `mcp`:

```bash
gh attestation verify oci://ghcr.io/test-intelligence/testlookup/backend:vX.Y.Z \
  --repo test-intelligence/testlookup \
  --signer-workflow test-intelligence/testlookup/.github/workflows/ci.yml \
  --source-ref refs/heads/main
```

`--repo` alone accepts a signature from any workflow run in the repository. The two extra flags require that the CI workflow signed it in a run on `main`. The offline bundle has its own attestation and its own command, also in RELEASING.md. After you verify, deploy by digest, not by tag.

## 6. Report a vulnerability

Do not open a public issue, discussion or pull request. Use GitHub private vulnerability reporting: on the repository page open the **Security** tab and click **Report a vulnerability**, or go to `https://github.com/test-intelligence/testlookup/security/advisories/new`.

[SECURITY.md](../../../../SECURITY.md) states these targets: acknowledgement within 72 hours, a status update within 7 days, and for a confirmed critical vulnerability a fix or mitigation within 30 days of confirmation. Disclosure is coordinated, with a default embargo of 90 days from confirmation or until a fix is released. Only the latest release line and `main` get security fixes, on a best-effort basis.

## 7. What the project does not have

Each point is stated in the repository file linked next to it.

- **No certification.** No SOC 2 report, no ISO certificate, no HITRUST, and no claim of GDPR or HIPAA compliance. A compliance pack is a signed bundle of the evidence behind one release decision. It does not make anything compliant with a standard. ([compliance guide](../../../../user-guide/compliance.md#what-testlookup-does-not-provide), [DATA_AND_PRIVACY.md](../../../../DATA_AND_PRIVACY.md))
- **No penetration test and no independent audit.** The security pages describe what the code does. The repository records no assessment by anyone outside the project. ([compliance guide](../../../../user-guide/compliance.md#what-testlookup-does-not-provide), [docs/architecture/security.md](../../../architecture/security.md), [messaging guide](../marketing/messaging.md#what-we-do-not-say))
- **One maintainer.** [MAINTAINERS.md](../../../../MAINTAINERS.md) lists one person. [GOVERNANCE.md](../../../../GOVERNANCE.md) says one maintainer's approval and a green CI run are enough to merge.
- **Volunteer support, no SLA.** There is no paid support and no service-level agreement. Nobody is on call for your incident. ([SUPPORT.md](../../../../SUPPORT.md))
- **Pre-1.0.** The current version is 0.1.1. Security fixes are best effort. ([SECURITY.md](../../../../SECURITY.md))
- **No cloud install run by the project.** CI renders the Kubernetes overlays for EKS, GKE and AKS with `kustomize build` and does not deploy them. The AWS Terraform is a skeleton validated without an AWS account. ([infra/aws/STRATEGY.md](../../../../infra/aws/STRATEGY.md), [messaging guide](../marketing/messaging.md))
- **No encryption of stored data by the application.** Only stored credentials are encrypted. Test data, error text, reports and audit rows in PostgreSQL, MongoDB and the object store are written in the clear. Encrypted volumes or storage encryption are your job, and nothing warns you if they are missing. ([compliance guide](../../../../user-guide/compliance.md#what-testlookup-does-not-provide))
- **No TLS between services.** The application serves plain HTTP behind your ingress. There is no mutual TLS between services and datastores. Valkey has no TLS. The release Compose file requires a password for it; the development one runs without one unless `REDIS_PASSWORD` is set, and Ollama has no authentication. ([compliance guide](../../../../user-guide/compliance.md#what-testlookup-does-not-provide), [THREAT_MODEL.md](../../../../THREAT_MODEL.md#known-limitations))
- **Audit records are append-only in the application only.** TestLookup adds audit records and does not change them, but somebody with database access can. The database protection is off by default, and when it is on it does not stop a person who holds the table owner's password. There is no write-once storage. ([audit protection](../../../operations/audit-protection.md))
- **Session tokens are kept in the browser's `localStorage`.** A script-injection flaw in the web app would expose them. The cookie-based design is not implemented. ([THREAT_MODEL.md](../../../../THREAT_MODEL.md#where-the-browser-keeps-the-session))
- **Redaction is pattern matching.** It can miss personal data in a shape it does not know. ([THREAT_MODEL.md](../../../../THREAT_MODEL.md#known-limitations))
- **Backups are only partly built.** Nothing copies a backup off the host or encrypts it. The restore job checks the archive's checksums, but nothing tests that a restored instance works. ([compliance guide](../../../../user-guide/compliance.md#what-testlookup-does-not-provide))
- **No Cosign signatures and no arm64 images.** See section 5.

## 8. Evaluate it in a day

Do these on a test instance with no real data. The [platform administrator guide](platform-administrator.md) shows how to install one. Each check names the page or endpoint.

1. **Verify what you pulled.** Run the `gh attestation verify` command from section 5 for the three images. Open `GET /health/version` and compare the version and commit with the release.
2. **Read the configuration report.** As an administrator, call `GET /api/v1/settings/security-posture`. It grades the security settings as pass, note, warn or fail and names settings without printing secrets. There is no page for it in the web app. On a new install, expect a note for the session, API key, governance and identity switches in section 2, and a warning if `APP_ENV` is `development`. The report does not cover MFA, audit sealing, audit streaming or the review gate.
3. **Try the strict baseline.** Start a copy with `SECURITY_BASELINE=strict` and `APP_ENV=development`. The process should refuse to start.
4. **Check the sign-in policy.** As an administrator, open `/settings/mfa-policy` (or `GET /api/v1/settings/mfa-policy`). Confirm lockout is on and required MFA is off. Enrol your own account in MFA, then turn the requirement on and sign in as a second user.
5. **Check sessions.** Call `GET /api/v1/auth/sessions` to list your sessions. As an administrator, end another account's sessions with `POST /api/v1/users/{user_id}/revoke-sessions`.
6. **Check API key scopes.** Create a key through the API with one scope: `POST /api/v1/keys` with `"scopes": ["project:read"]`. Use it to send a write request. It should be refused. The page at `/settings/api-keys` creates keys with the `stream:write` scope, for sending results.
7. **Check offline mode at the network.** Leave `AI_OFFLINE_MODE=true`, select a hosted model provider at `/settings/ai` if the page lets you, and run an analysis. No request should reach the provider. Run the instance behind an egress firewall or a packet capture for the day, and list every destination you see. This is the only check that covers what section 3 says offline mode does not.
8. **Review the flags.** As an administrator, open `/settings/feature-flags` and compare with [feature flags](../../../operations/feature-flags.md).
9. **Check the audit trail.** Open `/settings/audit` (QA Lead or above). Change a setting and find the record. Export the log as CSV (`GET /api/v1/audit-dashboard/export`, administrator). Turn on **Protection in the database**, then try an `UPDATE` on `settings_audit_log` in PostgreSQL. It should be refused.
10. **Read the routes that need no session.** Compare the [public entry points](../../../../THREAT_MODEL.md#public-entry-points) table with `/api-docs` on your instance. Decide whether to set `API_DOCS_ENABLED=false`.

## What you have now

- A reading order for the repository's own security documents.
- The default of each security setting, with its name.
- A list of what offline mode does not cover, and what leaves the deployment in each configuration.
- The supply chain facts and a command to verify an image.
- A plain list of what the project does not have.
- Ten checks to run on a test instance.

## Next steps

- [Getting started for platform administrators](platform-administrator.md): install an instance to test.
- [Compliance guide](../../../../user-guide/compliance.md): the control mapping and its limits.
- [Configuration](../../../operations/configuration.md): every setting named here.
- Other getting-started guides: the [index](./README.md).
