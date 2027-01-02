# Security and privacy

What TestLookup holds, who can see it, and what may leave the deployment.

## What it holds

Test results, and test results are not neutral data. They routinely contain:

- **Error messages and stack traces** — which often include file paths, hostnames, internal URLs, and sometimes values from your test fixtures.
- **Test and suite names** — which describe your product's features.
- **Branch and build metadata** — which describes your development activity.

Treat the contents as you would your source repository.

## Isolation

- **Projects are the boundary.** Runs, tests, failures, defects and search results belong to one project.
- **Membership decides visibility.** A user sees only projects they belong to; role determines what they can do within them.
- **Scoping is enforced server-side**, including when a project is named explicitly in a request — a caller cannot read another project's runs by supplying its id.

## Authorisation

Five ranks, least to most: `VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`; four job roles (`RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`) that count as `VIEWER` wherever a rank is asked for and add named permissions; and `AGENT` for registered AI agents. In a project, a change needs what both your instance roles and your project roles allow, and a read kept for a rank needs that rank in both. Endpoints handling a project resource check access to *that* project, not merely that you are signed in. See [Roles and permissions](/docs/roles).

An **AI agent** has its own identity and a human sponsor. It never signs in, uses project-bound, scoped keys that expire within 30 days, holds only the permissions it was granted and its sponsor still holds, and can never sign, decide, approve, administer, delete or create keys. The `agent_principals` feature flag turns agents off.

## API keys

A key uses its owner's permissions, limited by its scopes, and is displayed once. Revoking it also stops every key it created, directly or indirectly. See [how to replace a CI key](/docs/administration#api-keys).

> **Warning.** A key in a build log is a leaked credential. Store keys in your CI secret store, never in the repository, a ticket, or a chat message. Revoke on any suspicion.

## What leaves the deployment

This is the part worth reading carefully.

| Configuration | What leaves |
|---|---|
| **No AI provider** | Nothing. Analysis falls back to rules |
| **Local / self-hosted model** | Nothing leaves your network |
| **External AI provider** | Failure evidence — error text, stack traces, test names — is sent to that provider for analysis |
| **Issue tracker enabled** | Defect titles and descriptions go to that tracker |
| **Webhooks / notifications** | Whatever the event carries, to the destination you configured |
| **MCP client** | Whatever the client queries may reach the model behind it |

> **Important.** With an external provider configured, **the content of your failures is sent to a third party**. That may be entirely acceptable — it is a decision to make deliberately, with the same care as any other data-processing choice, not one to discover later.

An **offline mode** setting acts as a hard ceiling on outbound calls. It is **on** in a default installation: the app then only reaches a model on your own network, and Jira, Slack, Teams, email to outside relays, webhooks, GitHub and GitLab are all blocked. Your administrator may have turned it off; **Admin → AI → AI configuration** shows its current state.

## Report sharing

A shared report carries its contents, including error text and stack traces.

> **Warning.** Review a report before sharing it outside the team.

## Retention and deletion

Retention is administrative. Project deletion is a **soft delete** — data remains until purged. If you need data genuinely removed, purge it; do not rely on deletion alone.

## Audit

Administrative actions and decision overrides are recorded, append-only. A correction adds a record rather than editing one, so the trail shows both the original and the change.

## Administrator responsibilities

- Decide whether an external AI provider is acceptable, and confirm the offline setting matches that decision.
- Keep project membership current — it is the isolation boundary.
- Rotate API keys and revoke unused ones.
- Set retention deliberately.
- Review what notification and webhook destinations receive.

## Limitations

- Redaction is best-effort. Free text such as error messages and stack traces is redacted at named boundaries — when it is stored, logged, put into an AI prompt, or written into a report — by matching common shapes (email addresses, phone numbers, card numbers, IP addresses, tokens and passwords) and sensitive key names. It will miss secrets in unusual forms and sometimes hides text you wanted to keep. Keep secrets out of test output rather than relying on it.
- Isolation is per project. A user in two projects sees both.
- Shared reports are as protected as the link.

## Related

- [Administration](/docs/administration)
- [API, CLI, SDKs and MCP](/docs/integrations)
