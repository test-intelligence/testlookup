# Project-bound assistant OAuth lab

This draft stages a separate read-only MCP application. No listener, issuer, client registration, scheduler, connector or public route is enabled by this change. Keep it that way during review. The existing MCP listener and its Claude, Codex and API-key paths keep their current configuration.

## Review order

1. Read migration 0307 and `app/models/assistant_storage.py`. The database enforces one project, user, link, client, resource and policy per grant. The only scope here is `testlookup.project.read`. SQLAlchemy metadata alone omits required triggers.
2. Follow `assistant_grants`, `assistant_consent`, the native and federated proof adapters and the unregistered link and owner pages. A verified identity still needs explicit project consent. Account, session, membership and revocation checks also apply to administrators. Review the subject export and project export classifications together.
3. Inspect `mcp/research_profile.py` at the repository root. The application needs an explicit registration and live policy. Default gates disable access and export and select offline mode. A verified access token stays at the MCP boundary. The private exchange uses a digest and short-lived, single-use, mutually authenticated delegation. No upstream bearer token is forwarded.
4. Inspect `assistant_access`, `assistant_routes`, `assistant_audit` and `assistant_search`. Each read must bind the authenticated user and project, recheck authority and persist an audit decision. A decision is not proof of delivery. The search adapter is unmounted. It rejects incomplete samples and restricts the projected fields. Scoped fetch, production SDK mapping, citations and final limits remain open. Do not attach a general-purpose search backend.
5. Review the existing audit dashboard's fixed labels for grant events and read outcomes. This change does not route the consent pages through the production UI.

## Reproduce in isolation

Use a fresh unprivileged Linux sandbox, a clean source checkout, a private output directory outside the checkout and Python 3.12. Use only synthetic data. Keep all real settings and credentials out of the sandbox. The runner creates a separate loopback-only PostgreSQL cluster and temporary password per invocation. It sends the bootstrap password to `initdb` through an anonymous stdin pipe (`/dev/stdin`), without writing a password file. It does not accept an existing DSN. Run each profile separately. Ordinary pytest collection stays under `backend/tests`. This lab needs its own database roles, schema lifecycle and independent event loops.

Provide a trusted PostgreSQL 16 binary directory with `initdb`, `pg_ctl`, `postgres`, `pg_dump` and `pg_restore`, plus pgcrypto and pg_trgm. Set `PGBIN` to that directory and `RESULTS` to an empty private directory. Set `PY` to a clean virtual environment's Python with the backend test dependencies. Use a separate environment for the SDK profile with the MCP lock installed with hash checking and compatible backend dependencies. Run from the repository root.

```bash
set -eu
umask 077
lab=backend/labs/assistant/run.py
"$PY" -sB "$lab" --chain "$PGBIN" "$RESULTS/chain.json"
for profile in search storage process rollover
do
  "$PY" -sB "$lab" --focus "$profile" "$PGBIN" "$RESULTS/$profile.json"
done
"$SDK_PY" -sB "$lab" --sdk "$PGBIN" "$RESULTS/sdk.json"
```

CI also runs the chain and four focused profiles against the hosted runner's PostgreSQL binaries, selected with `pg_config --bindir`. It checks the required executables and extensions and records the server and dump versions. Each invocation still creates its own disposable cluster. The protected integration job independently tests PostgreSQL 16. To append in-process application coverage to an existing measurement, pass `--coverage-file /absolute/path/backend.coverage`; the parent directory must exist. The runner does not inherit a coverage destination from the environment. Child interpreters are not included by this option, and the final combined CI run enforces the unchanged 94% floor.

The chain covers a fresh install, upgrade from a seeded 0306 database, storage and privacy lifecycle, delegation and wire checks. The focused runs exercise SQL scoping, invalidation after restore, worker isolation and key and certificate rotation. The SDK profile uses a synthetic provider. The runner rejects skips, failures, duplicate labels, empty results and existing output files. Discard the sandbox after testing.

For the optional intercepted consent UI profile, install Playwright for Python 1.62.0 only in the lab and supply the unpacked Linux x64 Chromium executable from `@sparticuz/chromium` 158.0.1. The runner checks its SHA-256 before launch. No remote browser or live assistant is used.

```bash
"$PY" -sB "$lab" --chromium "$CHROMIUM" "$PGBIN" "$RESULTS/browser.json"
```

## Migration and remaining gates

Migration 0307 follows 0306 (test run assignments and environments). It adds tables and installs triggers on existing lifecycle paths even with access disabled. Never reuse databases from earlier draft revisions. Before any rollout, verify the migration head, back up the database and audit history, rehearse restore, check lock duration and least-privilege roles, and test mixed versions. Keep all access disabled if reverting code. Preserve revocations and transaction history. Downgrade refuses populated history. After a restore, quiesce writes, invalidate restored authority, reconcile later revocations and audit, withdraw provider sessions and require fresh login and consent.

Main now contains the native OAuth connection design from PR #849. This lab keeps separate assistant tables and an unmounted application; native OAuth retains its existing routes and credential kind. Migration 0307 follows main without replacing native OAuth storage. Resolve production issuer selection and lifecycle integration before enabling this separate application. This draft still needs complete service-backed regression, production provider and disconnect integration, privacy and recipient approval, real client registration and network review. A lab pass grants no permission to enable access.
