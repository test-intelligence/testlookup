# Decision record for pull request test drafts

**Status** — Approved design. Implementation is incremental. This document describes the target behavior. The presence of database tables alone does not enable GitHub access or case generation.

## Scope and trust

GitHub is the first source. A project opts in under a QA lead's sponsorship, subject to an installation-wide switch. Disabling either stops new work. A project can exclude paths and dependency-update bots. Agent-authored changes remain eligible. The initial trial uses this repository with comments off.

A signed GitHub App delivery, a signed project webhook and polling all cause a read of authoritative PR state. A delivery ID only filters obvious repeats. The current project integration binds the repository, host and credentials. One repository can serve several projects. Each enabled project owns separate settings, snapshots, budgets and at most one updating draft comment per PR. Comment failure leaves drafts intact. A later CI upload must be labelled as reported by the build.

## Identity and concurrency

- `change_request_settings` holds a project's opt-in, exclusions, sponsor, draft limit and comment preference. An absent setting is off.
- `draft_comment_deliveries` coalesces updates per project PR. A three-minute lease covers GitHub I/O outside database transactions. New decisions advance the revision during an in-flight update. A failed delivery retries from a fresh listing, up to four attempts. A missing marker past the scan limit of 300 comments is inconclusive and prevents a new post. The worker requires an explicit `PUBLIC_BASE_URL`, rechecks consent before writing, and sends only counts, fixed status text and a project-specific review link. Project exports exclude the queue.
- `change_requests` uses project, provider, repository and number as its key. `change_snapshots` uses the request and head commit. Serialize observations on the parent. Keep the head and base together and require a matching revision before applying a worker result.
- A changed head supersedes the old snapshot, including a failed or skipped one. A new base for the same head invalidates inputs. A reopened request or a draft marked ready can resume when its skip condition clears. A return to a previous head reuses its row with a new revision. Duplicate observations do not restart completed work.
- The processing path is received, fetching, ready, generating, then drafted or no tests. Record skipped or failed outcomes with a safe reason. Explicit regeneration increments the attempt before producing another batch. Never replace edited or decided cases. Replace untouched drafts only after the replacement batch saves successfully.
- Network calls run outside database transactions. A provider implements `ChangeSource` and returns a bounded snapshot. Repository content stays in memory during generation. Persist file metadata and hashes, never a full patch. Run the 60-day retention window from closure, respecting project holds. Keep accepted evidence with the case until case deletion, subject to erasure.

## GitHub read limits

Read GitHub.com or Enterprise through the project's configured API base. Keep credentials on that origin, with redirects disabled. Use the immutable blob IDs from the PR file listing. Re-read the PR after the last page. Discard the entire read if the head, base or request details moved and try up to three times in total.

List up to 3,000 paths in pages of 100. Count any additional paths as unlisted. Read at most 40 file patches and their blobs per attempt. Skip excluded paths on either side of a rename. Allow up to 64 KiB per patch, 128 KiB per blob and 1 MiB combined before redaction. Limit the description to 16,384 characters. Fail the read if a JSON response exceeds 8 MiB or the total transfer exceeds 32 MiB. The snapshot worker has a two-minute deadline. These are reader limits. Model context and spending checks apply separately.

### GitHub verification still required

The following is a checklist for E0-S1. The links identify where to check the assumptions. No source review date or live delivery has been recorded. Keep comments disabled during read-only verification. Use a test repository, replace real names and omit signatures, secrets and source code from any saved receipt.

| Check | Current TestLookup behavior | Evidence to collect |
|---|---|---|
| [Pull request events](https://docs.github.com/en/webhooks/webhook-events-and-payloads#pull_request) | The receiver accepts a signed `pull_request` event with a positive top-level `number`, a `pull_request` object and matching `repository.full_name` and `repository.html_url`. App deliveries also need `installation.id`. The action never sets state. | Capture redacted examples for opening, updating the head, editing the base, marking ready, converting to draft, closing, merging and reopening. Confirm a metadata-only update does not repeat generation. |
| [Validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries) and [delivery](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks) | Verify one `X-Hub-Signature-256` over the raw body. Use `X-GitHub-Event` and `X-GitHub-Delivery`. Coalesce by delivery ID and body digest per target. Return HTTP 202 after queuing the read. Local limits are 2 MiB and 120 receipts per peer per minute. | Record acknowledgement time, the documented response deadline, redelivery behavior and the ID on a repeated delivery. Confirm recovery through polling after one missed event. |
| [Changed files](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files) and [rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) | The local caps above apply even if the host permits more. The reader handles missing patches, 429 and rate-limited 403 responses. | Record the host's page and total limits, missing or truncated patches, headers for each credential type and any undocumented limits. |
| [Permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps) and [comments](https://docs.github.com/en/rest/issues/comments#create-an-issue-comment) | Drafting reads PRs, commits and blobs. Optional comment delivery lists, creates and edits an issue comment. The separate draft-PR delivery command writes repository content. | Confirm minimum App and fine-grained token permissions for each operation independently. Test read-only drafting first. Verify comment creation and update with a dedicated identity in an approved trial before changing setup guidance. |

Repeat for GitHub.com and the oldest supported Enterprise Server version. For each finding, record the documentation URL and read date, exact host version, credential class, observed result and any difference from this contract. Keep unanswered items pending. Do not convert a simulated response into a compatibility claim.

## Generation and review

### Input selection

Use the project’s explicit Jira key to limit ticket reads. An unbound project sends no Jira request. Take up to four distinct, in-scope keys from the title, source branch and description. Release database connections before calling the connector. A missing ticket leaves an omission. Verify the sponsor, repository, exclusions, Jira scope, revision and file manifest before saving the context hash.

Use project traceability links and active, synced knowledge previews only where the corresponding feature is enabled. Limit previews to public and internal sources. Exclude archived and restricted sources and old Jira mirrors. Retrieve nearby case titles and test names, deduplicating cases by their content fingerprint.

Reserve space for instructions, message framing and the response before giving the collector a UTF-8 byte allowance. The collector counts the final encoded values and separators. It includes up to 100 complete items of at most 16 KiB each. Intent comes first, then numbered changes and finally surrounding functions and nearby tests. Removed lines use base coordinates. Added lines and functions use head coordinates. All ranges are inclusive and start at one.

Use Python syntax trees and a conservative block scanner for common braced function declarations. Unrecognized syntax falls back to numbered changes. Repository data is never executed. Keep context text in memory and store its digest on the snapshot. Neutralize model delimiters after redaction and preserve scrubbed source punctuation for human review.

### Evidence and retention

The `pr_test_drafts` prompt accepts one JSON object of at most 65,536 UTF-8 bytes. Validate the whole answer before writing. Each case and behaviour cites one to eight numbered items. The server selects the exact lines, up to 1,000 characters per excerpt. A code-only case carries the label “Describes current behaviour” even when the behaviour cites intent. Only a case's own citations go to the optional faithfulness judge. This check measures support in the supplied material. It cannot prove that a requirement is correct.

The snapshot digest binds the scrubbed excerpts and model input to the project, job account, sponsor, repository configuration, exclusions and case limit. Recheck them and the current head before retries, scoring calls and the final transaction. Record the batch, cases, versions, audit entries, evidence and snapshot outcome atomically. A reasoned empty result records a completed batch with zero cases.

The snapshot owns unaccepted citations until expiry. Acceptance releases the expiry link in the decision transaction, keeping the case link and commit SHA. Case deletion removes its evidence. Subject erasure removes the source, excerpt and hash when a stored citation identifies the account by email or mention. A full project reset clears PR batches and evidence. Project transfer excludes both as AI history.

### Draft decisions

PR text and Jira supply intent. A diff alone can show existing behavior but cannot establish a correct expected outcome. The server checks evidence IDs and excerpts, removes exact duplicates and labels close matches. A sponsored service account creates up to eight drafts per attempt. Calculate actual project cost and enforce the budget before a paid call. Refuse unknown rates. Keep the minimum quality recommendation separate from price admission.

Human QA engineers or leads decide drafts, with reasons on rejection. Acceptance leaves the case in Draft. PR-generated cases always require human lifecycle review before activation. The proposed project routes are `change-requests`, `change-requests/{id}`, `change-requests/{id}/generate` and `change-request-settings`. Signed intake uses separate `webhooks/github/app` and `webhooks/github/projects/{project_id}` paths. Draft decisions reuse generation batches. Do not count unreviewed drafts as coverage.

Runnable tests come later. Separate the author from the executor. Use Kubernetes Jobs in a dedicated deny-all namespace with gVisor, no credentials and no network. Require a maintainer to start fork code. Tests kept hidden from agents must stay out of repository delivery and agent-visible output.

## Release evidence

The [versioned benchmark and scoring guide](../backend/tests/fixtures/pr_drafts/README.md) cover 30 real merges and ten known regression scenarios. At least two project testers score a common sample blind and reconcile disagreements. Record the model decision separately from description-prompt evaluations. Run a trial, then a two- or three-project pilot with comments on. Require at least 50% acceptance of reviewed drafts and no open security tests for general availability.
