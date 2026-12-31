# Draft tests from pull requests and merge requests

TestLookup can propose manual test cases for a change. A human decides which drafts to keep and reviews them before activation. Drafting does not block a merge. Start with comments off and use a repository approved for your chosen model.

## Private Git reads in offline mode

An administrator can allow a private GitHub Enterprise, GitLab or Bitbucket Data Center server while keeping `AI_OFFLINE_MODE=true`. Review the existing `INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITHUB`, `INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITLAB` and `INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_BITBUCKET` settings before enabling drafting. An empty list blocks offline reads. The same exact origin must be listed separately for each provider using it. Enter comma-separated HTTPS origins such as `https://git.corp.example:8443`, without paths or wildcards. Apply the configuration to the API and workers.

Use a project token, a permitted local model and the project opt-in below. GitHub App token exchanges, comments, commit statuses, checks, Jira ticket reads and hosted model calls stay blocked. Polling and authenticated webhook refreshes can read the change. All DNS answers must be private IPv4 or unique local IPv6 addresses, including at connection time. Redirects, public Git services, loopback and link-local addresses are refused. Check polling in **Integration health**. The ordinary outbound integration probe can remain offline.

## Set up a GitHub project

For isolated installations, [report a snapshot from the build](build-reported-changes.md) without a GitHub connection.

1. Ask an administrator to enable `pr_test_drafts` for your project in **Feature Flags**. Public GitHub requires outbound access and `AI_OFFLINE_MODE=false`. Configure a permitted model, credentials where needed and a project budget. A paid model requires verified prices for its input and output. Make sure the scheduler and workers for the default and AI analysis queues are running.
2. Select the project. As its QA lead or an administrator, open **Admin → Integrations → GitHub** (`/settings/github`). Connect the repository with the installed GitHub App or a project token, enable the integration, save and test access. Allow reading pull requests and file contents in that repository. For an enterprise host, check the configured API base and the installation's outbound policy.
3. In the draft settings check the repository, provider, model and any blockers. Confirm the provider is authorized to receive this project's source excerpts. Set a limit of one to eight drafts per attempt. Add repository-relative exclusion patterns, one per line, such as `private/*`, and any bot logins to ignore. Exclude sensitive material at the source, even when using redaction.
4. Enable drafts and choose **Save draft settings**. The person enabling the project sponsors its dedicated draft author. If their access changes, ask an active QA lead to check the settings. A change of GitHub connection can require a fresh opt-in.
5. For faster updates, configure pull request events with JSON payloads. Use the URL shown in **GitHub webhook**. For a project webhook, choose **Create webhook secret**, copy the value directly to GitHub's secret field, then hide it. For an App, use its configured webhook and secret. Update both ends when rotating a secret. Never include it in a ticket. GitHub needs a reachable HTTPS endpoint. The local signed test checks the configuration. Verify an actual delivery in GitHub separately.
6. If a webhook cannot reach your installation, use the automatic polling fallback. The scheduler checks for updates roughly every five minutes, with a short offset per project. Rate limits can delay it.
7. Open or update a small pull request in the configured repository. Check **Test Management → More → Pull requests** for the number, head commit and drafting status. Open the PR row and select **Review attempt**. A successful attempt can also explain that no new cases are needed.

## Set up a GitLab project

1. Enable `gitlab` and `pr_test_drafts` for this project. Check the model, budget and worker prerequisites above. One Git host can sponsor drafting per project. Turn off drafting on the previous host before switching. Other integration features can coexist.
2. In **Admin → Integrations → GitLab**, save and test the HTTPS base URL, full project path or numeric ID, and a credential that can read merge requests, diffs and files through the API. Include any installation path in the base URL. Allow that destination in the outbound policy. A repository change requires new consent.
3. Check the exclusions and model destination, enable drafting and save. Polling starts with open merge requests. Later polls include closed and merged requests. A title edit with unchanged commits does not start a new attempt.
4. For faster delivery, create a webhook secret and configure merge request events at the displayed HTTPS URL. Use a signing token with the Standard Webhooks headers `webhook-id`, `webhook-timestamp` and `webhook-signature`. Keep both clocks within five minutes. On older installations that support only `X-Gitlab-Token`, explicitly select the plain token option and generate a separate secret. A failed signature cannot fall back to the plain token. Verify an actual delivery on your GitLab version. The test button checks local configuration only.
5. In **Test Management → More → Pull requests**, find the merge request by its `!` number and check the cited commit. For a single updating note, set `PUBLIC_BASE_URL`, permit the credential to read its own identity and write notes, and select **Update one merge request note for this project**. An incomplete listing or a matching note owned by another account stops the write. Drafting continues.

## Try Bitbucket in a test repository

Both adapters are in preview. The minimum supported Data Center release, Atlassian support dates and Cloud token compatibility still need confirmation against current documentation and live hosts. Keep the feature off for production repositories during that validation.

1. Ask an administrator to enable `pr_test_drafts` for your project. As a project QA lead or administrator, select that project and open **Admin → Integrations → Integrations → Bitbucket pull request drafts**.
2. Select the edition. For Data Center, enter the HTTPS base including any context path, `PROJECT/repo-slug` and a dedicated user's personal access token. The adapter uses REST 1.0. For Cloud, enter `workspace/repo-slug` and a repository access token. The adapter uses the fixed `https://api.bitbucket.org/2.0` API. Both adapters send bearer tokens. Grant repository and pull request read access. Keep comments off for the first test.
3. Save the connection. This stores the encrypted credential. Review the destination model, exclusions and limits. Only one host per project can have drafting enabled. Switch off any previous host, select **Enable drafts** and **Save draft settings**. A change to the connection requires a new opt-in and webhook secret.
4. For faster updates, create a webhook secret, copy it once and configure a JSON webhook at the URL shown. Both adapters require a SHA-256 HMAC of the raw body in `X-Hub-Signature` and an event name in `X-Event-Key`. **Check signature locally** tests the saved secret. Confirm actual delivery at the provider.
5. Open a small pull request. In **Integration health**, look for the edition and project. The status comes from the scheduled poll. A successful poll over 15 minutes old shows as unknown. No separate probe runs. Review the source and citations in **Test Management → More → Pull requests**. Check that a second delivery for the same head adds no second batch.
6. For optional counts-only comments, set `PUBLIC_BASE_URL`, grant comment write access and supply the token owner's numeric user ID on Data Center or canonical user UUID in braces on Cloud. Use a dedicated automation identity. Re-enable drafting after changing a connection, then opt in to one updating comment per project. A different author, multiple matching comments or incomplete pagination stops the write. Offline mode blocks comments and all Cloud reads.

The Data Center receiver recognizes `pr:opened`, `pr:modified`, `pr:from_ref_updated`, `pr:merged`, `pr:declined` and `pr:deleted`. The Cloud receiver recognizes `pullrequest:created`, `pullrequest:updated`, `pullrequest:fulfilled` and `pullrequest:rejected`. These events schedule a fresh read. An inaccessible or deleted pull request cannot supply a verified new head. Polling also runs without a webhook. Cloud uses the provider's last update time as an approximation of closure time. Bitbucket supports manual case drafts only.

## Check authorship

Use the **Authorship** filter on the Pull requests tab. Expand a row for the reason. A label is a hint. It cannot prove who wrote the code and never changes permissions or approval requirements.

- **Agent** indicates an exact login in **Agent accounts**, a bot account, a recognized credit in the head commit’s final Git trailers, or an agent branch prefix such as `codex/`. List one login per line in draft settings. **Excluded bot logins** separately controls which authors skip drafting.
- **Person** indicates a user account with a readable head commit and no recognized agent signals.
- **Unknown** indicates insufficient information, including a build report without host verification. Older requests start here until refreshed.

A signed-in project QA engineer or lead can choose **Correct authorship** and **Save label**. The correction appears in project activity and stays with the request across new commits. Refresh if the head or label has changed. **Review measures** groups requests first seen in the selected period by their current label.

## Request drafts as a project agent

Register a project agent with **Request PR test drafts** (`testcase.request_drafts`). Its human sponsor must hold the permission in the same project. Issue a short-lived key for that project with `project:read` and `project:write`. An agent account named in the Git settings is only an authorship hint. It grants no access.

1. Find the tracked change with `list_pull_requests` and call `get_pr_draft_status` with its ID. Requests already queued or running need no further action.
2. For an open, eligible change in a terminal drafting state, pass the current snapshot ID and revision to `request_pr_drafts`. A person reviews the request in another browser session with MFA. Repeat the same call with the returned approval ID. A new head, a changed revision or a reused approval requires a fresh review.
3. Poll status for the next attempt. The ordinary generation worker checks project settings, exclusions, budget, prices and case limits. A signed-in reviewer makes the case decisions. The access audit records refused agent attempts without storing notes or case text.

For direct API clients, use `GET /api/v1/projects/{project_id}/change-requests/{change_request_id}/status` and send its `snapshot_id` and `revision` to `POST` on the sibling `/generate` endpoint. A direct request requires a valid grant and key scopes. Browser approval applies to the MCP write. With `API_KEY_AI_SCOPE_REQUIRED=true` the server refuses project agent generation because the agent key policy excludes the general `ai` scope. Reviewers can still request drafts through the application.

## Hide a case from coding agents

Open an accepted PR case in **Pull requests**. A signed-in project QA lead or administrator can select **Hide from coding agents** and confirm. **Show to coding agents** reverses the decision. Project activity records who changed visibility. Refresh the case if someone else has changed it.

While any case is hidden, the following restrictions apply to **every registered agent key in that project**. Existing project permissions, budgets and approval requirements still apply. Other projects keep their own policy.

| Surface | What an agent can access |
| --- | --- |
| Account and PRs | Its own identity at `GET /api/v1/auth/me`, the tracked change list, the status endpoint and the generate request above. |
| MCP | `list_pull_requests`, `get_pr_draft_status` and `request_pr_drafts`, including their proposal, status, consumption and execution receipts under `/api/v1/mcp/write-approvals`. Only a person can approve. |
| Case library | Case details, versions, source files, quotes, search, links, suites, plans and review actions are blocked. Hidden cases are excluded from PR context and coverage lookups. |
| Shared content | Reports, exports, old download tickets, indexed knowledge, cached answers, chat, run details, failures, alerts, logs, streams and other API and MCP operations are blocked. Older copies can still exist on these surfaces for human readers. |
| Repository | Optional PR comments show hidden sandbox pass and failure counts only. TestLookup blocks patches and repository delivery for hidden cases. Once repository delivery starts, hiding is unavailable even if the host response is lost. |

Use the isolated pytest worker for hidden checks. Keep them out of product CI. Accepting a file while hidden creates no CI link. Status counts the latest checked file per hidden case for the current version, head and attempt. A repeatable assertion failure with verified intent counts as a failure. Two zero counts provide no evidence of a pass. An edit invalidates the previous result.

Hide cases before distributing copies. TestLookup cannot recall an earlier download, a forwarded report or information already read by an agent. A person or a shared human key can still disclose content. Give each agent its own registered key.

## Decide on drafts

Check the commit and compare the expected result with the evidence beside the case. Switch between citations to check the exact lines before and after the change. A case labelled **Describes current behaviour** relies on implementation evidence. Check it against the intended requirement before accepting. Review omitted files and similar cases before deciding.

- **Accept** keeps the draft for normal case review. **Edit and accept** saves your changes and decision together. **Select drafts** is available for eligible intent-based cases only.
- **Reject** requires a reason. A separate comment can explain the decision. If a colleague decided first, refresh to see their decision.
- Use **Open case** to request human review. Approval is required for PR-generated cases even where ordinary drafts can be activated directly.
- Use **Earlier attempt** to find preserved work. A successful new attempt replaces only untouched drafts. Edits, comments, assignment and decisions protect your work. A failed attempt leaves earlier drafts available. Closing without merging retires untouched drafts. Merging preserves drafts for review.
- If cited lines change, an accepted draft gets a review note. An approved or active case moves to **Needs update**. Check the latest commit, revise and request review again. An omitted file cannot establish that a citation changed.

## Review a generated test file

On an accepted PR case or its saved case details, select **Show generated tests**. A file first appears when the checking worker reports that it builds, repeats reliably, catches a fault and detects at least one fault the existing suite missed. Review the Python source, commit, revision and fault IDs. An empty list means there are no files available to review. This view alone does not start a generator or a runner.

In a single project, QA engineers and above can edit the source and **Save edit**. Saving clears all results. **Not checked** means a result is unavailable. Use **Refresh test files** to see any new results. Only the exact revision that passed all four checks can be accepted. **Reject file** asks for confirmation.

For a visible case, **Accept file** links the discovered test identity to the case for matching future runs. It does not publish code or mark the case as automated. Accepted files stay with the case after the original snapshot expires, subject to erasure. Other proposals expire with the snapshot.

### Request a draft or a recheck

With the isolated worker enabled, open **Show generated tests** on an accepted case from the current PR or MR. Select **Draft pytest file** and review the cost notice. **Generate and check** sends selected code and the case to the configured model. Each of the two possible calls is limited to $0.50 and subject to the project budget. Unpriced paid models are blocked. On a fork, a project QA lead or administrator must start the work.

After saving an edit, choose **Recheck saved file**. This checks only the saved revision. **Refresh test files** shows progress. Requests wait up to 15 minutes for a worker. Interrupted work expires after 40 minutes and is never retried automatically. Check usage before requesting another draft. A filtered initial proposal stays hidden.

### How the checks work

The worker collects one named pytest test and checks its assertions. It runs the candidate three times on its own, then twice with a healthy existing suite in shuffled order. It injects at most four small faults into changed Python lines at the reviewed commit. It changes a comparison, a Boolean value or an integer return value, then runs the same fault against both suites. The worker records which faults the candidate catches, which it misses and which were missed by the existing suite. No eligible fault or an unavailable comparison leaves the result **Not checked**.

A failed initial proposal can receive one automatic correction. A correction must pass all checks again. Human edits are never automatically rewritten. The limits shown in project settings are provisional. A repeated assertion failure cannot be accepted as a passing test.

### Review a possible bug

**Possible bug found** means the named test failed an assertion on three runs and TestLookup could verify an intent excerpt for the case. Read that excerpt and inspect the test. The test itself can be wrong. A passing base comparison suggests a regression. A failure on both commits may predate the change. **Not checked** includes missing code, inconsistent results and setup problems. If the intent was erased or changed, the report cannot be confirmed.

Choose **Dismiss bug** or **Confirm bug** and confirm the decision. You can also create a medium-severity project defect when confirming. The defect includes the case identifier, commits and base result. It omits the test code and intent text. Only the confirmed count can appear in an enabled project comment. No comment is triggered by detection or dismissal. **Review measures** shows confirmed and dismissed reports for the selected period.

### Deliver accepted pytest files

**Download patch** retrieves the current accepted file. Review it before applying it to a checkout of the tested commit. Use `git apply --check <patch-file>` to check that the file can be added safely. The download remains available after snapshot expiry while the accepted file exists.

For an open GitHub PR within the same repository, a project QA lead or administrator can choose **Review draft PR delivery**. Check the target commit and every file listed. **Authorize delivery** records consent for that exact set of accepted files for 15 minutes. Send the approval ID to the delivery operator. Prepare the complete set before authorizing. GitLab, forks, offline installs, unavailable snapshots, closed PRs and changes to the tested revision use the patch download instead.

The delivery operator runs the following command from the backend directory in a dedicated process with the application database configuration and a separate repository-scoped token. The token needs read and write access to contents and pull requests, and access to the authenticated user endpoint. Supply it through standard input from the operator's secret store. Keep it out of command arguments, the web app, model configuration, shared workers and test containers. Review the destination repository's visibility and CI permissions before authorizing.

```sh
python -m app.worker.deliver_pytest \\
  --project "$PROJECT_ID" --approval "$APPROVAL_ID" \\
  --api-base https://api.github.com --repository "$OWNER_AND_REPO" \\
  < "$DELIVERY_TOKEN_FILE"
```

The command checks that the original PR still points to the tested commit. It creates one new `testlookup/pytest-…` branch from that commit and opens a draft PR into the author's branch. It never updates an existing branch, merges, or marks a draft ready. If the same draft exists, the command returns its link. If additional files have been accepted, it adds a notice to that draft and leaves the files available as patches. TestLookup ignores its own delivery branches when discovering changes.

A timeout can leave a branch or a draft on GitHub. Check the repository before retrying. A branch without a matching draft is left untouched. Download the patch if the command cannot verify the target or if the bundle exceeds 16 files or 512 KiB.

For the separate browser feasibility study, see [the sample cart, Chromium checks and deployment trade-offs](../docs/architecture/browser-test-study.md).

## Optional GitHub comment

Configure `PUBLIC_BASE_URL` with the browser-facing TestLookup URL. Give the integration permission to write issue comments on pull requests and confirm the installation approved the permission. Enable **Update one PR comment for this project**. Each enabled project has a separate comment even on a shared repository. The comment includes counts, fixed status text and a project-specific link. Test run summaries have a separate comment. Readers still need access to the TestLookup project.

## Review PR tests for a release

In **Releases**, open the release gate and evaluate it. **PR tests** shows the decisions, approvals, passes, failures, missing results and unresolved possible bugs for each matching PR and head at evaluation time. A QA lead can re-evaluate after a review or a new run. The compliance pack keeps the original counts and the decision history in `release_gate_decision.json`. Older evaluations without PR evidence say so.

The release uses its primary runs. Supply the repository path, full head or recorded merge commit and, where available, the PR number. A missing, ambiguous or conflicting match leaves a gap. A newer head cannot borrow an earlier head's results. A visible case needs a matching test identity on a release run. Hidden cases need an accepted sandbox file for the current case version. Approval can advance that version. Run a fresh check for the approved version before evaluating. Reviewers must resolve repeatable failures even if a later version is approved.

PR evidence is advisory by default. To enforce it, an administrator adds **PR test review (release only)** to a project policy and publishes it. Pending decisions, unapproved cases, failures and unresolved possible bugs block the release gate. Incomplete inputs, absent results and PRs without a reviewed passing test leave the signal unevaluated. Other blockers still apply. The rule applies only to release evaluations. Run simulations and phase gates keep their existing behavior.

## Check the results

As a project QA lead or administrator select **Review measures**. The initial period is 30 days. Choose 7, 30, 90 or 365 days.

- **Acceptance** is the number accepted divided by all accept and reject decisions in that period. Pending and automatically retired drafts do not count. A warning appears below the project's target. Change **Warn below acceptance (%)** in **Admin → Integrations → GitHub**. The default is 50%. A warning does not pause generation.
- **Median time to decision** starts when the batch finishes and ends with the first decision for each case. Half of the measured decisions took that long or less. Time spent waiting for subsequent approval is separate.
- **PRs awaiting review** counts distinct tracked requests with at least one still-pending draft generated in the period.
- **Generation cost** uses metered attempts that finished in the period, including failures. Estimated tokens are labelled. If usage is incomplete or no model calls were recorded, the panel shows **No data**. A zero cost can be a measured result, such as a local model with no token charge.
- Check **Rejection reasons** before adjusting scope or pausing drafting. If most rejections say “already covered”, compare linked cases and file exclusions.

For review alerts, open **My notifications** and select **Pull request drafts are ready for review** for your project and preferred channel. Only subscribed human QA engineers, QA leads and administrators with review access receive the count and link. A batch with no drafts sends no alert.

### Trust report by PR author

A project QA lead or administrator can expand **Trust report by PR author** in **Review measures**. Choose 7, 30, 90 or 365 days. A label describes the PR author. It says nothing about who reviewed a draft. A correction changes the breakdown. Erased, expired and unclassified authors appear under **Unknown**.

Each rate shows a numerator, denominator and sample size. The provisional minimum for each rate is **10 samples** within its group and period. Below it, only counts are shown. The overall acceptance measure above the report still shows the project's operational alert. There is no overall trust score.

| Measure | What is counted | One sample |
| --- | --- | --- |
| Drafts accepted | Accepted drafts among accept and reject decisions made in the period | One decision |
| Injected faults detected | Faults caught among all faults tested in completed mutation checks in the period, including filtered proposals | One checked revision, even when it tested many faults |
| Bug reports confirmed | Confirmations among human confirmations and dismissals in the period | One decided report |
| Later retired | Cases subsequently deprecated or archived among drafts accepted in the period | One accepted case |
| Rejected after acceptance | Cases subsequently rejected in human review among drafts accepted in the period | One accepted case |
| Merged PRs with linked defects | PRs with a defect recorded after merge on a linked execution, among PRs merged in the period with a draft accepted by merge time and an observed test on the exact merge commit | One observed merge |

The two later-outcome rows can overlap. A restored case keeps its earlier history. A reviewer may reject a test for reasons unrelated to a product defect. The defect count includes resolved defects. A run must match the project, repository, full merge commit, time window and PR number when supplied. No link proves the PR caused a defect.

Activity history supplies measured checks and bug decisions. Checks predating this instrumentation have no sample. The post-merge measure needs the original PR metadata. After the 60-day snapshot retention period it cannot include that PR. Older or partially retained periods can understate these counts. Prefer recent periods for comparisons and check sample sizes. No result changes the requirement for human review.

## Troubleshooting

This section is listed in the one index of symptoms, [Troubleshooting](../frontend/src/content/guide/troubleshooting.md#index-by-symptom) in the in-app guide; look there for a symptom that is not below.

| Symptom | Check |
| --- | --- |
| No pull request appears | Check the selected project, repository, webhook delivery and polling status. Check the worker queues and outbound policy. |
| Skipped or no new drafts | Check whether the PR is open, marked as a draft, or excluded by bot rules. Check excluded paths, file omissions and exact duplicates. |
| Generation failed | Check model access, verified prices and budget. After a timeout, check provider usage before using **Generate again**. |
| The comment is missing | Check project opt-in, the public URL and GitHub write access. Delivery retries independently. An incomplete search through existing comments prevents a duplicate post. Review cases in TestLookup meanwhile. |
| The link does not open | Sign in to the correct installation and check project membership. Older PR history expires after closure. |
| You need to pause generation | Disable drafts in project settings and save. Existing cases remain in the library. |
