# Role-based email reports

## Epic ER — Configurable project and test email reports

Give each TestLookup project member enough context to act on a test result from their inbox. Let a project lead decide which report sections each role can receive and let each person choose among those sections. Apply those choices when TestLookup prepares the outgoing message, including messages queued before a role or preference changed.

### User stories and acceptance criteria

| Story | Acceptance criteria | Verification |
| --- | --- | --- |
| **ER-01** As a project member, I can tell which project and build need my attention. | When selected and available, the run report includes project identity and description, execution environment, branch and commit, CI build, timing, result counts, pass rate, and links. Missing optional metadata leaves a readable report. | Run-report renderer unit tests and PostgreSQL report-builder tests |
| **ER-02** As a tester, I can triage a failure without hunting for its context. | Suite counts, failed and broken tests, error excerpts, ownership, quarantine and flaky flags appear in their applicable sections. Large runs show the number of omitted rows. Selecting comparisons adds previous-build context when a comparable build exists. | Bounded-sample, previous-build and projection tests |
| **ER-03** As a release stakeholder, I can read the release impact or trends relevant to me. | A run can include its release verdict and blockers. A Trends export respects its selected project, window, suites and releases. Each addressee receives an individual message. Both mail formats label the reporting period and their data bounds. | Trends renderer, HTTP and PostgreSQL recipient-to-MIME tests |
| **ER-04** As a QA lead, I can set report content for each role in my project. | In **Email (SMTP) & channels → Email report sections by role**, selecting a role shows its supported sections. A saved change affects that role in that project. The API rejects attempts to expand the role beyond its supported sections and denies unauthorized editors. | Role-matrix API integration and Chromium management flow |
| **ER-05** As a member, I can tailor reports for one project. | **My notifications → My email report sections** shows my effective roles, available sections and saved choices. Reload retains a custom selection. Saving an empty selection yields a notice. **Use role defaults** restores inheritance, including later policy changes. Switching projects discards an unsaved draft. | Personal settings unit, API persistence and Chromium reload/reset tests |
| **ER-06** As a project lead, I can trust the copy that leaves the system. | Recheck membership, role policy and personal selection at dispatch. Mail addressed to an external or shared destination contains a neutral notice. Withheld sections stay out of the subject, both MIME alternatives and a digest's optional attachment. Existing run-level AI distribution decisions still apply. | Staged-delivery, offline-egress, AI review, digest attachment and mixed-recipient tests |
| **ER-07** As a digest subscriber, I can use the same choices for scheduled reports. | Daily, weekly and retrospective project emails limit their sections and include a readable plain-text alternative. Full analysis attachments require a whole-project report and all sections. A narrower selection or saved-view filter explains the omitted attachment. | Digest renderer, worker and delivery-observation tests |
| **ER-08** As a run report recipient, I can understand the result and its implications from my phone. | Both email formats explain the pass rate using the number evaluated, distinguish failed, broken and skipped tests, and show findings supported by the selected sections. A run with no evaluated tests is labeled unmeasured. The HTML can be read at a 320 px viewport. | Run email tests, role-specific MIME samples and Chromium layout checks |
| **ER-09** As a member of several projects, I can email myself one summary covering projects and suites I select. | Select two or more accessible projects and one reporting window. Choose suites separately for each project. Apply the recipient's email settings independently to each project's names, run counts, results and suite rows. Calculate the combined rate from the permitted execution counts. Send one multipart message to the signed-in member's account address. | Consolidated report aggregation, delivery, permission and settings UI tests |

## Configure a project

1. Choose the project in the top bar. A QA lead with management access to that project, or an instance admin, opens **Admin → Integrations → Email (SMTP) & channels → Email report sections by role**.
2. Select a project role, check the sections its members should receive by default, and choose **Save sections**. Repeat for other roles as needed.
3. Each member can open **Admin → Account → My notifications → My email report sections**, edit their own selection and save. Their existing channel subscriptions determine which notifications trigger an email.

### Initial role settings

| Role | Sections initially available |
| --- | --- |
| Viewer | Project details, test result totals, trends and comparisons |
| Tester | Viewer sections plus run and build details, suite breakdown, failing tests and diagnostics |
| Developer | Tester sections plus AI analysis |
| Release Manager, Project Manager, Product Manager | Viewer sections plus release and quality gate |
| QA Engineer, QA Lead, Admin | All eight sections |

These are outbound-email defaults. Additional job roles contribute their allowed sections. The server intersects what the account can receive, what its project roles allow, and the individual's saved choices. An instance admin without a project membership uses their instance roles for that project. Agents and service accounts are ineligible for personal report content. A person can belong to different roles in different projects, so switching the selected project can change the options on both settings pages. Changes affect future delivery attempts. Mail that has already reached an inbox cannot be recalled.

## Design and code review

| Area | Original behavior | Implemented design and review outcome |
| --- | --- | --- |
| Report generation | The run builder already had CI, test, release and AI data. Project context was sparse and capped failure or suite samples could misrepresent the size of the run. | Add project metadata, distinguish full counts from displayed examples, and fetch expensive run details only for sections needed by recipients. A run email shows up to 25 failing tests, 15 suites and 8 release blocking reasons. |
| Recipient authority | A rich run or Trends body could be reused across destinations. A notification override, team mailbox or typed address may belong to someone other than the subscriber. | Resolve identities and settings server-side. Bind personalized content to one eligible account mailbox. Shared routes, alternate addresses and unmatched typed addresses receive a neutral notice. A saved preference never grants access. |
| Persistence | Notification rows stored events and destinations. Those preferences also support global and project-specific subscriptions. | Two project-scoped tables keep the role policy and personal selection independent of event subscriptions. Missing rows inherit defaults. An explicit empty section list persists. Migration 0279 needs no per-user backfill. Foreign keys remove dependent settings when the project or account is removed. |
| Rendering and disclosure | Notification titles, short bodies, executive summaries, release reasons, CI links and attachments can carry details outside the main table. | Project the report before rendering. Build restricted wrappers from approved fields. Escape data in HTML, retain meaningful text alternatives, and use run AI review results when including analysis. These controls select sections. A free-text error or permitted AI summary can mention related builds or tests. |
| Fan-out and delivery | Manual Trends mail used one message with several addresses. A queued report could outlive its recipient's project access. | Build common data once, calculate current sections, and render per selection. Each Trends message has one recipient. Partial sends record the accepted count. Run delivery retains its claim, retry and review mechanisms. Recurring-failure reminders recheck the suite owner, mailbox and project access before sending. Rich content stays out of the durable notification row. |
| Digests and attachments | The attachment builder reads the entire project independently of the digest body. The plain-text alternative could consist solely of the subject. | Generate text from the recipient-filtered digest HTML. AI-generated blocker labels require the AI section. When human review is enforced, aggregate AI conclusions and the full attachment are withheld because they have no single approval for that period. Send the full attachment only when the body covers the whole project and all report sections are allowed. A workspace-wide admin email uses a neutral notice because several independent project policies can apply. |
| Settings interface | Channel subscriptions and the project event policy were configurable. There was no control over the report body. | Keep personal settings in My notifications and management in the existing notification settings page. Editors read their options from the API, identify the selected project, expose native labeled controls, and show save or failure feedback. |
| Run email layout | The fixed-width email measured 632 px on a 320 px screen. Build metadata preceded the findings, and the plain-text header combined failed and broken tests under one label. | Use a fluid table layout, headings and written outcome labels. Put the pass rate, its denominator and findings ahead of diagnostics and build metadata. Both formats derive findings from the recipient's selected report. |
| Multi-project reporting | The same person can hold a different role in each project. A simple average of project pass rates would also give small and large runs the same weight. | Resolve each project's allowed sections before aggregation. Sum the permitted execution counts over one UTC window and count each matching run once per project. Recheck the recipient, access and section settings immediately before sending. |

### Reading a sample

In Checkout Web build #142, 27 of the 30 evaluated tests passed, giving a 90.0% pass rate. Two tests failed, one broke during execution and two were skipped. The results section accounts for all 32. The previous build reached 96.7%, so the run lost 6.7 percentage points.

The QA Lead also sees that two failures are new and that two blockers prevent December Checkout from meeting its release gate. The release rate covers 48 evaluated tests across three runs, a different population from the 30 evaluated in this run. The Viewer receives the same run totals and comparison under their default settings. Open the [nine-role comparison](../../samples/email-reports/index.html) to inspect both formats.

### Email a multi-project summary

Open **Admin → Account → My notifications → Consolidated email report**. Select the last 7, 14 or 30 days and two to ten projects. The window starts at midnight UTC on the first day and includes the current partial day. Each project starts with all suites. Select individual suites where the project's email settings include suite details, then send the summary to your account email.

Each project can contribute a name, run count, result totals and suite breakdown according to its settings. Projects with none of these sections enabled are omitted. Up to six suites per project appear in the body, ordered by failed and broken executions. Combined totals include every matching execution from projects with result totals enabled.

The sample for December 5–11 includes four runs across Checkout Web and Orders API. Of 116 recorded executions, 101 passed, six failed, three broke and six were skipped. The resulting pass rate is 101 ÷ 110, or 91.8%. Each project has a Payments suite. Its executions and breakdown remain attributed to their own project.

A QA Lead in Checkout Web can also be a Viewer in Orders API. In that recipient's example, the Checkout Web section covers the selected Checkout and Payments suites. Orders API contributes its permitted project totals across all suites. [Open the mixed-role email](../../samples/email-reports/consolidated/mixed-roles.html).

### Verification map

- [Policy and role tests](../../backend/tests/test_email_report_content.py) and [PostgreSQL API integration](../../backend/tests/integration/test_email_report_content_postgres.py) cover defaults, permissions, removal of access and user/project isolation.
- [Run template tests](../../backend/tests/test_run_email_report.py), [run data tests](../../backend/tests/integration/test_run_email_report_postgres.py), and [staged delivery to MIME](../../backend/tests/integration/test_run_email_delivery_postgres.py) cover actual report content, bounded samples and send-time selection.
- [Email layout checks](../../frontend/tests/ci-e2e/email-report-layout.spec.ts) open the generated messages from disk, switch recipients, and check the gallery and the email itself at phone and desktop widths.
- [Consolidated rendering tests](../../backend/tests/test_consolidated_email_report.py), [aggregation against PostgreSQL](../../backend/tests/integration/test_consolidated_aggregation_postgres.py) and [delivery to the mail transport](../../backend/tests/integration/test_consolidated_report_delivery_postgres.py) verify mixed project roles, suite filters, window boundaries, weighted rates and recipient checks. The [settings component tests](../../frontend/src/components/notifications/ConsolidatedEmailCard.test.tsx) cover the project and suite selectors.
- [Trends HTTP and renderer tests](../../backend/tests/test_trends_email.py) and [Trends PostgreSQL tests](../../backend/tests/integration/test_trends_report_postgres.py) cover export scope, multiple recipients, failures and content at the mail transport boundary.
- [Digest email tests](../../backend/tests/test_digest_email_sections.py) and [worker observation tests](../../backend/tests/regression/test_digest_delivery_observation.py) cover both alternatives, attachment eligibility, failures and delivery outcomes.
- [Component tests](../../frontend/src/components/notifications/EmailReportContentCard.test.tsx) cover errors, an empty selection and project switching. [Chromium end-to-end tests](../../frontend/tests/ci-e2e/settings-notifications.spec.ts) exercise the settings screens and persistence interactions in the application shell using HTTP fixtures. The PostgreSQL delivery tests separately exercise the production API, renderer and MIME construction with the SMTP transport captured locally.

### Verification results

| Check on December 12, 2026 | Outcome |
| --- | --- |
| Backend notification, reporting, digest and related regression suites | 1,056 passed |
| PostgreSQL integration with a local Valkey instance | 42 passed |
| Frontend component, settings and service tests | 127 passed |
| Chromium notification settings and Trends flows | 20 passed |
| Production frontend build, theme checks, bundle budget and generated API reference checks | Passed |

The PostgreSQL tests captured the actual recipient, subject and both MIME alternatives at the transport boundary. Production relay delivery and rendering in individual mail clients were outside this verification.

The offline gallery contains nine individual run reports, nine multi-project summaries and one mixed-role summary. Each of the 38 HTML and plain-text previews matched the decoded email part byte for byte. All 19 standalone HTML messages fit at widths of 320, 390 and 740 pixels in Chromium. The settings browser tests exercised the consolidated form, and the PostgreSQL integration tests separately verified the resulting mail at the transport boundary.

### Rollout

Apply migration `0279`, then roll out the workers before the API and frontend. Updated workers can read already queued owner alerts. Newly queued owner alerts include the recipient account ID. The migration builds an index for case-insensitive mailbox matching.

### Operating limits

The consolidated report requires a unique personal account mailbox. If more than 128 historical address records plausibly identify the same recipient, delivery is withheld. Mailbox matching uses stored account addresses and cannot determine mail-provider forwarding rules.

The relay builds detailed reports for up to ten distinct runs in one claim. A run beyond that bound or a failed detail query gets a short email containing only the permitted envelope fields. Trends totals cover the selected window. Email displays the latest 30 daily rows, up to 15 suites, and up to eight names for each scope filter, with a count of the remainder. A skipped-only run has an unmeasured pass rate. SMTP acceptance confirms handoff to the relay. The tests inspect the generated MIME and do not depend on an external mailbox.
