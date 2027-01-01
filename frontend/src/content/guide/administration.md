# Administration

Every page in the settings index, who can open it, and what it changes. Settings that need a QA lead or an administrator are marked; most of them are open to QA leads, and only a few are for administrators alone.

## Who can open what

- **Your own pages** — **Profile** and **My notifications** — are open to every role, from the account menu. **My assistants** is open to every role too, in the side navigation of those pages. **My API keys** is for `QA_ENGINEER` and above.
- **Job roles** — release manager, project manager, product manager and developer — open what a viewer opens, unless the person's role is a rank that opens more. What each role may do is in [Roles and permissions](/docs/roles).
- **Admin** in the sidebar, the settings index (`/settings`), and every other settings page need **`QA_LEAD` or `ADMIN`**. Anyone else who opens one is sent to Home.
- On several of those pages a QA lead can **look** but only an **administrator** can **change** things: AI configuration, Jira and the other integrations, email (SMTP), data and storage, gate policies, LLM cost budgets, and the audit export. A few pages are **administrator only** altogether: **SSO & identity**, **Feature flags**, **MFA & lockout**, **Retention & purge**, **System health**, the import and reset of **Project data** (a QA lead can export) and binding new API keys to a project.

The sections below follow the groups of the settings index.

## The settings index

**Admin** opens `/settings`, which lists every settings page you can open, grouped as **Account**, **Project**, **Release governance**, **Integrations**, **AI**, **Security & access** and **System**, each with a one-line description. Every settings page repeats the same groups as a side navigation, so you can move between them directly. Pages that work on one project use the project selected in the top bar; most ask you to pick one in **All Projects**.

## Account

### Profile

**My profile** (`/settings/profile`): your full name and avatar colour (username and email are read-only), **Change Password** (current password, then the new one twice, at least 8 characters), and **Two-Factor Authentication**:

1. **Enable two-factor authentication** shows a QR code and the secret for your authenticator app.
2. Enter the code the app shows, then **Verify and enable**.
3. Save the ten recovery codes shown **once** (**Download .txt**); each works once if you lose the authenticator.

Once enabled, the section shows how many recovery codes remain. **Regenerate recovery codes** requires your password and a current code, and invalidates the previous set. Linked accounts with a local authenticator also have this option. Manage your SSO factor with your identity provider. Workspace MFA policy prevents turning off a required local authenticator.

**Your data**, the last card: **Download my data** prepares a signed archive of what TestLookup holds about you (kept for 72 hours). Below it, **Ask to have your account erased** asks the administrators to erase your account; you confirm in the card (**Send request**), and nothing is erased yet. The card then reads *You asked on Sep 18, 2026. An administrator will review it.* and offers **Withdraw request**. An administrator either erases the account — you are signed out at once, it cannot be undone, and audit records are kept, as the law allows — or declines with a reason, which the card shows (*Declined on Sep 19, 2026: …*, plus a bell entry). After a decline or a withdrawal you may ask again. The only administrator cannot ask: make someone else an administrator first.

### My notifications

**My notifications** (`/settings/my-notifications`) decides what reaches you, per channel: **Email**, **Slack** and **Microsoft Teams**.

- Turn a channel on, and optionally give your own email address or your own Slack or Teams webhook URL; blank uses the shared channel an administrator configured.
- **Notify me when**: run failed or passed, high failure rate (with a threshold, 80% by default), analysis complete, quality gate failed, the state changes (a test newly failing, recovered, newly flaky, quarantined, [quarantine](/docs/concepts#q) ended), the quarantine lifecycle (past its SLA, ready to end quarantine) and a test or suite becoming slower.
- **Save**, then **Send test** to check delivery. **Remove** deletes the channel's settings.
- **My email report sections** (for the project in the top bar): the report sections your roles allow, and which of them you want in run reports, Trends emails and scheduled [digests](/docs/concepts#d). **Use role defaults** follows the project's choice for your roles again, including later changes to it.
- **Consolidated email report**: if you belong to several projects, send yourself one summary across the projects and suites you pick, for a reporting window you choose. Each project contributes only the sections your role there allows.

**Quality gate failed** is sent when a gate's recorded [verdict](/docs/concepts#v) turns into `NO_GO`: a QA lead evaluates a release or phase gate and the verdict recorded before it was not `NO_GO`, or a run's release-readiness decision becomes `NO_GO` (published by the [analysis pipeline](/docs/concepts#a), or set by a QA lead's override). Evaluating again while the gate stays `NO_GO` sends nothing more, and a preview never sends. The entry names the release (or the build) and the top blocking reason; in the bell it opens the release (for QA leads and administrators) or the run's [release gate](/docs/concepts#r). It is not ticked for you by default, and the project's notification policy does not govern it.

There is no longer a **Flaky test detected** choice: it never sent anything. **Test newly flaky** is the event for a test that becomes flaky, and anyone who had ticked the old choice now has **Test newly flaky** ticked instead.

With one project selected in the top bar, an event the project's notification policy will not send carries a note under its name: `Not sent in Checkout: per-run notifications are off`, `Not sent in Checkout: state-change notifications are off` or `Not sent in Checkout: this state change is turned off`. A QA lead or administrator also gets **Change it in Email (SMTP) & channels**. In **All Projects** one line says that run and state-change events depend on each project's notification policy. If the policy cannot be read, no note is shown (the server then sends, so a note would be wrong).

These are your defaults for every project. **View notification history** lists recent notifications, with **Mark all read**. The bell in the top bar shows the same notifications.

### API keys

This section is the main source for API keys. Other pages give one line and link here.

Every key starts with `qai_`, is sent in the `X-API-Key` header and is shown **once**, when it is created. The reporters use the prefix to tell a key from a sign-in token. There are two kinds, each with its own page:

- **Personal key.** Created under **Admin → Account → My API keys** (`/settings/my-api-keys`, `QA_ENGINEER` and above). If you do not see **Admin** in the sidebar (it is shown to QA leads and administrators), open **My profile** from the account menu and choose **My API keys** in the side navigation. The key acts as you: your role and your projects, narrowed by its scopes. **Generate key** asks for a name, an optional expiry (1–365 days; blank never expires) and optional scopes (`project:read` for reads only, `stream:write`, `project:write`, `project:admin`, `ai`, `testcase:write`, `testplan:execute`; none means full access). The form says what each scope you choose allows. For a pipeline that only writes test cases, choose `testcase:write` and `project:read`; for one that only starts test plan runs and records results, `testplan:execute` and `project:read`. Neither key can approve a test case, delete anything or change a plan.
- **Project key** (also called a [streaming key](/docs/concepts#s)). Created under **Admin → Project → Streaming API keys** (`/settings/api-keys`), with one project selected. Only an **administrator** can bind a key to a project for the first time. The key is bound to that project, has one scope, chosen under **Access**: **Upload results from CI** (`stream:write`: it sends results and reads nothing) or **Read only** (`project:read`, for a dashboard or a security review). It expires after 90 days by default. An administrator sees every key bound to the project, anyone else sees their own.

Which key for which client:

| Client | Key | Why |
|---|---|---|
| CLI (`testlookup`) | Personal key with the scopes `project:read` and `project:write` | The CLI reads as well as writes: `upload` sends results and `ci-verdict` reads the answer. A project key can run `upload` but no command that reads |
| Reporters (pytest, TestNG and JUnit 5, Jest and Mocha, Go) | Project key | Streaming accepts only a key bound to a project. A personal key is refused with `Streaming requires a project-scoped API key. Re-issue the key with a project binding.` |
| MCP server and assistants | Personal key with the scope `project:read`; add `project:write` or `ai` only for what the assistant should do | The assistant then acts as you and cannot change anything. An assistant that signs in with OAuth needs no key, and a registered agent gets its own key under **Admin → AI → AI agents → Agent identities** |

A key uses its owner's current permissions, narrowed by its scopes. API keys are never asked for a second factor. Revoke a key immediately if you suspect exposure.

**Revoking a key** also stops every key it created, including keys those keys created, at any depth. You can revoke your own keys. Before you confirm, **My API keys** and **Streaming API keys** show how many other active keys will stop. The count reflects the last refresh and includes keys created for other owners.

**Replacing a CI key.** To revoke the old key after switching CI, create an independent replacement while signed in. For a project key, ask an administrator to do this. Update the CI secret store and verify a run before revoking the old key.

A project key can also create its own replacement by sending just a name to `POST /api/v1/keys`. Unless the owner is an administrator, they must still be a QA engineer or above both on the instance and in the project. The replacement keeps the same project and owner, with the same or fewer scopes and no later expiry. For routine rotation this way, let the old key expire. Revoking it would also stop the replacement.

### My assistants

**My assistants** (`/settings/my-assistants`, every role) connects ChatGPT, Claude or another assistant to TestLookup as you. If you do not see **Admin** in the sidebar, open **My profile** from the account menu and choose **My assistants** in the side navigation.

1. **Copy the server address** — the address of this TestLookup's MCP server, with **Copy**. It is the address the person who runs the server set, so it is the one to paste into the assistant. If the page says that signing in from an assistant is turned off, there is no address to paste: it is a server setting (`MCP_OAUTH_ENABLED`), and the person who runs the server turns it on.
2. **Add it in your assistant** — the steps for **ChatGPT**, **Claude**, **Claude Desktop** and **Claude Code and Codex**. ChatGPT and Claude sign in: the assistant opens TestLookup, where you choose one project and what the assistant may do, then **Allow**. Claude Desktop uses an extension on your computer and a personal key from **My API keys** with the `project:read` scope; the page gives the value for the extension's **TestLookup address**. An upload key from **Streaming API keys** does not work, because it sends results and reads nothing.

**What the assistant can do** says what a connection gets here: it works as you in one project and never does more than your role allows, which permissions you can tick besides reading, and when a connection ends by itself. A change that waits for you (a decision that belongs to a QA lead, a new or edited test case, a recorded result) comes as a link to a page that says in one sentence what will change, shows each field now and after approval, who asked, and counts down. You have 5 minutes to approve; after that the assistant has to ask again. Once you approve, the assistant has 10 minutes to make the change.

**Connected assistants**, the last card, lists every assistant connected as you, with its project and permissions. **Disconnect** stops its next request. The same card is on **Profile**. An assistant that uses an API key is not listed: revoke the key under **My API keys**.

## Project

### Projects

**Projects** (`/projects`, `QA_LEAD` and above): **New Project** asks for a name, a slug (fixed after creation), and optionally a description, Jira project key and OpenShift namespace. The creator becomes a member, and the project gets a default QA-lead account that failures fall back to. Edit a project for its dates, tags and Jira key, its two integration fields, and **Require review before a test case becomes Active**: when it is on, a test case needs an approved review before it can be made Active (a QA lead or administrator can approve their own case with a reason). It is off by default for every project, so cases move straight between Draft and Active; see [Test management](/docs/test-management#authored-test-cases-and-reviews). **Suggest Jira epics for recurring failure clusters**, also in the project's **Edit**, shows **Create epic for this cluster** on the **Failures** page's systemic flake [clusters](/docs/concepts#c) whose tests failed together in 3 or more runs. Nothing is filed until someone clicks it. It is off by default for every project; see [Investigating failures](/docs/failure-analysis#epics-for-recurring-clusters).

The two integration fields decide what the AI's log and cluster look-ups ask for in this project:

- **Splunk Index**: the index the Splunk look-ups search for this project's failures. Empty uses the deployment's index. Letters, digits, `_` and `-` only (1-80 characters).
- **OCP Namespace**: the OpenShift namespace used when a run names a pod but no namespace. Empty uses the deployment's default namespace (**Default Namespace** under [Integrations](#jira-splunk-openshift-slack-and-teams)). It must be a DNS label: lowercase letters, digits and `-`, at most 63 characters.

A value that breaks its rule is refused with the reason under the field, and nothing is saved. To clear a field, empty it and **Save Changes**. **Jenkins Job Pattern** is no longer on the form: TestLookup never used it, and a value saved earlier is kept.

**Archive** hides a project without deleting it, and revokes its credentials. **Archiving is a soft delete** — rows remain but the project disappears from listings and its runs stop appearing in run lists. An administrator can bring an archived project back with **Restore** on the **Archived** tab of **Projects**. Members, runs and history come back as they were. Its API keys stay revoked, so create new ones; its shared QA-lead account stays off until an administrator uses **Reset QA Lead password** under **Users** › **Members & access**. While a project is archived, that reset is refused.

> **Warning.** Archived projects are invisible but not gone. If historical runs "disappeared", check whether the project was archived before assuming data loss. To actually remove data, use **Retention & purge** or **Project data**.

### Users and roles

Ten roles: five ranks, four job roles and the AI agent role. [Roles and permissions](/docs/roles) explains each one, how a person's access in a project is worked out, and every permission each role holds. The ranks, each including those below it:

| Role | Can |
|---|---|
| `VIEWER` | Read dashboards and reports, including run reports that already exist (creating one needs `QA_ENGINEER`) |
| `TESTER` | Read runs and failures; write, edit and comment on test cases and change their status (not deprecate, archive or reinstate) |
| `QA_ENGINEER` | Send results, own API keys, triage, correct classifications, file defects, manage suites and test cases |
| `QA_LEAD` | Everything above, plus releases, ownership, quarantine and run-report decisions, overrides, deprecating, archiving and reinstating test cases, and most settings pages |
| `ADMIN` | Everything, including user roles, SSO, feature flags and the administrator-only settings |

The **job roles** — **Release Manager**, **Project Manager**, **Product Manager** and **Developer** — count as a viewer wherever a page or action asks for a rank, and add their own permissions where an action names one (today: **Generate comparison report** for release managers and developers, and each role's report email sections). They are usually given as **extra roles** on top of a rank: a QA engineer who is also the release manager. **AI Agent** belongs only to agents registered under [Agent identities](#ai-agents-and-agent-activity); it is never given to a person.

Users see only projects they are a member of. Project membership, not role alone, decides visibility.

**Users** (`/users`): QA leads see the list; extra roles show beside each role, and AI agents are not listed (they are managed under **AI agents**). Administrators **Add User** (a temporary password is shown once, and the user must change it at first sign-in), change a user's role inline, edit (role and **Extra roles**), and activate or deactivate accounts. **Add User** and **Invite User** also take extra roles; an invitation's extra roles, for the instance and for each project, apply when it is accepted. Deactivating someone who sponsors AI agents revokes those agents and their keys. An account's e-mail must be on an ordinary domain: the server refuses reserved ones such as `.local`, `.test` and `.localhost`, and the form shows its reason.

**Members & access** (`/users?tab=project-members`): pick a project to see its members and its **Default QA Lead**. Administrators and QA leads add members and set each member's project role, with **Extra roles** under a member for job roles in that project; only administrators remove members and change the default QA lead. A QA lead may give a role only when they hold every permission it carries in that project, and never the release manager, project manager or product manager role (administrators give those); the role list offers a QA lead only what they may give. Nobody changes their own role. **Reset QA Lead password** is for administrators only: it gives the project's shared QA-lead account a new password, and whoever has it signs in as that account, so what they do is recorded under the account rather than their own name. The reset itself is recorded under the administrator.

**Erasure requests** (`/users?tab=erasure-requests`, administrators): the people who asked on their Profile to be erased — **Pending** (the default, oldest first), **Decided** or **All**. A new request puts an in-app bell entry (never an e-mail) in front of every other administrator, linking here. **Review** opens that person's **Personal data** under the row; its erasure preview says *This person asked for erasure on Sep 18, 2026.*, and erasing there (type the username, **Erase permanently**) is the approval — the row then reads **Accepted — erasure started**. Erasing the person from the Users tab closes the request the same way. **Decline** asks for one of four reasons (legal obligation, work in progress, identity not confirmed, other) and shows the sentence the person will read; there is no free text. Your own request offers nothing: *Another administrator must review your own request.* An erasure started by your identity provider reads **Requested by Your identity provider (SCIM)** in Personal data.

Self-registration is off unless the deployment turns it on (`REGISTRATION_ENABLED`). When it is on, the sign-in page offers **Register**; such an account is a Viewer in no project until someone adds it here.

### Ownership

**Ownership** (`/ownership`, `QA_LEAD` and above, one project): rules that map tests to a service and team, which decide who is assigned a failure and which team channel hears about it. **Add Rule**: a match type (**Suite Name**, **Component / Class**, **Package**, **Full Path**, **Feature / Epic Label**), a pattern (glob), the service and team name, a team contact, and a priority (higher is tried first). **Import CODEOWNERS** (paste the file or fetch it from GitHub) creates path rules, replacing earlier imported ones. Rules can be disabled without deleting them.

**Java source roots** (under the rules): a Java, Kotlin, Groovy or Scala stack trace names a class and a file (`at com.acme.pay.CheckoutTest.pays(CheckoutTest.java:42)`), not a path, so a path rule cannot own it until TestLookup knows where your test sources live. List up to 20 roots in priority order, each an optional package prefix and a repository-relative directory: `com.acme.pay` → `payments/src/test/java`, and an empty prefix (**any package**) → `src/test/java`. A frame uses the root with the longest prefix that is its package or a parent of it, else the any-package root; JDK, JUnit, TestNG, Spring, Gradle and similar library frames are skipped, so the first frame of your own code wins. **Test on recent failures** checks the edited list against the last 30 days' failures (`12 of 15 recent Java failures map to a path; 9 match a path rule`) without saving it; **Save** applies it everywhere TestLookup locates a failure: the **Coverage** badge, the owner a new failure is assigned to, the Inbox's "via CODEOWNERS" reason and the GitHub check annotations. Removing every root restores the old behaviour (Java failures unlocated). Members below QA lead see the list read-only; each change is recorded in the activity feed as `Project settings changed: Java source roots`.

### Team channels

**Team channels** (`/settings/team-channels`, `QA_LEAD` and above, one project): for each team named in the ownership rules, a **Slack webhook**, **Teams webhook** or **Email** destination. A failing test's alerts go to the channel of the team that owns it; a failure cluster goes to the team owning more than half of its tests. If a team has no channel, the test has no owner, ownership is mixed, or delivery fails, alerts fall back to each person's own notification settings.

### Retention and purge

**Retention & purge** (`/settings/retention`, administrators, one project): how long the project keeps raw events, runs and their analysis, artifacts, and audit records (each in days; audit must be at least as long as runs). Nothing is purged until you tick **Enable scheduled purging for this project** and **Save policy**; the purge then runs once a day in the project's **Purge window (UTC)** (02:00 unless you pick another hour).

- **Preview purge** is a dry run: it shows what would be deleted now, without deleting anything.
- **Purge now** (policy enabled) asks you to type the project's name, then queues the purge. It ignores the window and a pause.
- **Pause 7 days** stops the scheduled purge for a week (**Paused until …**); **Resume** ends the pause. The line beside it says when the next scheduled purge runs.
- **Delete by criteria** removes a selected subset.

**Instance defaults**: a field the project does not set uses the instance default, field by field. The card marks each one — **180 days (instance default) · Override**, **365 days (default) · Override**, or **Project value · Reset to inherited**. **Override** makes the inherited value the project's own when you save; **Reset to inherited** goes back to the instance default. Administrators set the defaults in the **Instance defaults** card at the bottom of the page (**Open**; an empty field means the built-in default; **Used by N projects** shows who inherits it). The instance default is **off**: **Turn on for every project without its own setting…** lists every project it would switch on, and you type the phrase shown (for example **enable retention for 7 projects**) before **Turn on**. A project that explicitly turned scheduled purging off stays off. **Turn off** asks once, inline.

**Export before delete**: after a **Delete by criteria** preview, choose **Delete without an archive** (the default), **Download an archive first**, or **Keep an archive in storage**, and a tier — **Summary** (runs and test results), **Evidence** (plus failure details and reports) or **Full** (plus raw payloads and text attachments after secret redaction; binary attachments are listed, not copied). Each shows its estimated size and what the deletion reclaims. **Archive, not a backup — it cannot be re-imported.** An archive is built and verified before anything is deleted; a failed archive deletes nothing.

- **Deletion jobs** lists every deletion: status, archive (tier, verified) and bytes reclaimed.
- A **Download an archive first** job waits as **Awaiting collection**: **Collect** → **Download archive** → **I have saved it** (enabled once the whole archive has downloaded). Only then are the runs deleted. Collect within 72 hours; after that nothing is deleted and the archive is removed.
- Archives cover at most 2000 runs and 512 MB; a tier over the limit is disabled.

**Search usage rows** (the per-search records behind the Search page's usage tiles: no query text, no user) are not on a clock you set: every deployment keeps them 30 days and deletes older ones nightly, whatever the policy. The preview lists the project's rows older than that as **Search usage rows (kept 30 days)**, and a purge deletes them with the rest.

**Unlabelled shadow pairs** (live outputs of two model tiers waiting for a label on **AI evaluation › Tiers**) are on a fixed clock too: a pair nobody labelled within 30 days is deleted nightly. The preview lists them as **Unlabelled shadow pairs (kept 30 days)**, and a purge deletes them with the rest. Labelled pairs are evidence for tier changes and are kept.

**Analysis history** keeps every analysis of a run as a version: up to 20 per run (per kind: the analysis digest and the run summary) and 10 per test result by default, each settable from 1 to 100. The oldest go first; version 1, the newest and any version a published decision report cites never do. The caps apply whenever a version is stored, even with scheduled purging off, and analysis history goes with its run.

**Always keep the last N runs** (default 10, 0–1000): the scheduled purge always keeps the project's newest N runs, its latest passing run and the latest passing run of each suite (0 keeps only those passing runs). It protects runs only: a kept run still loses old raw events and audit records on their own clocks. Deleting runs yourself (**Delete by criteria**) is not limited by it, and the preview says so.

**Legal holds** (also called retention holds) stop every purge and deletion of what they cover until an administrator releases them:

- **Legal holds** card: **Place legal hold** puts the whole project on [legal hold](/docs/concepts#l) (a reason, and an optional expiry date); **Release** (with a reason) lifts a live hold. The card lists **Live**, **Expired** and **Released** holds. QA leads place release and compliance-pack holds from the release page; run holds are placed through the API.
- A release hold also keeps the release's runs, their decision reports and baselines, and its [compliance packs](/docs/concepts#c); a run hold keeps the run and its baseline.
- While a hold is live, the purge skips what it covers (the preview shows **Kept by hold**), and every deletion refuses with **Held:** and the hold's reason — **Delete by criteria**, deleting a run through the API, retiring or deleting a compliance pack, deleting a release, unlinking a run from a release, and **Project data** resets.
- Holds do not cover analysis caches, search-index documents, search usage rows, unlabelled shadow pairs or expired agent memory. An expired hold stops applying on its own.

**Reference warnings**: the preview and **Delete by criteria** list links that the deletion would leave empty, such as **3 runs lose their baseline link**. They never block a deletion. A run whose baseline was purged says so on its **Changes** tab.

Purging is irreversible. The operator guide in the repository (`user-guide/administration.md`) lists exactly what each class covers.

### Expected runs

**Expected runs** (`/settings/expected-runs`, `QA_LEAD` and above edit, one project) says when TestLookup expects a run, so a missing one is noticed. It only observes: nothing here starts, stops or pauses your CI.

- **Add expected cadence**: the scope (**Any run of the project**, or **Runs of suite** and its name — a run counts when it is labelled with the suite or has results in it), the days and an **Expected by** time in a **Time zone**, and a **Grace** (0–720 minutes, default 60). **Cron (advanced)** takes `minute hour * * day-of-week` (0 = Sunday), at most 24 times a day. One cadence for any run, and one per suite.
- A run that arrives by the time plus the grace counts for that day; a run 20 minutes late inside the grace is still that day's. Any result counts: the expectation is that a run arrives, not that it passes.
- Daylight-saving changes never cause a false miss: a time that does not exist that day, or occurs twice, counts at its later instant.
- Every 15 minutes TestLookup decides the windows that ended. A miss is recorded once in the activity feed (`2 expected run(s) of nightly-regression missed (Tue 27 Oct, Wed 28 Oct)`) and sent to whoever ticked **An expected run was missed** under **My notifications** — nobody by default.
- **Pause** (until a time at most 90 days away, with a reason) stops expecting runs and sending alerts; **Resume** expects the next run again. Days decided while paused stay paused. **Edit** changes the expectation from now on: earlier days keep what was decided. **Delete** removes the cadence and its history.
- The table shows each cadence's last 14 days (`Last 14 days: 12 met · 2 missed (Tue, Wed)`). **Trends** and **Coverage** use the same cadences; without one they say **No expected cadence configured**. Members below QA lead who open the page read it without actions.

### Test case fields

**Test case fields** (`/settings/test-case-fields`, one project) holds the project's own test case fields and its test case templates. Every member reads them; a `QA_LEAD` changes the fields, a `QA_ENGINEER` the templates.

- **Add field**: a name, a type (**Text**, **Number**, **Date**, **Single choice**, **Multiple choice** or **Person**), the options of a choice (one per line), an optional help text shown under the field, and **Required**. A project has at most **30** fields. The type of a field cannot be changed later; its name, options and help text can.
- A **Required** field needs a value in every new test case and in every imported one, and cannot be emptied. Test cases that had no value stay as they are.
- The arrows set the order the forms show the fields in. **Test cases** counts the cases with a value.
- An option you take out stays on the test cases that have it, until their field is edited.
- **Remove** takes a field out of the forms, the filters and the exports. The values stay in the history, and **Bring back** shows the field and its values again.
- **Add template**: a name, and whatever a new test case should start with: test type, priority, preconditions, steps (shared steps too), expected result, tags and your own fields. A project has at most **50** templates. They are offered under **Template** in **New Test Case**; a template and the test cases made from it do not follow each other afterwards.
- Both are on for a new installation. After an upgrade an administrator turns them on with the feature flag `test_case_custom_fields`.

### Project data

**Project data** (`/settings/project-data`, one project) exports a project's settings, test catalogue and — if you choose — its run history, imports an export as a **new** project, and resets a project. QA leads see **Export** only; **Import** and the **Danger zone** are for administrators.

**Export project data** (administrators, and QA leads who are QA lead in the project too). **Export** builds a signed ZIP in the background (`Exporting… 12 of 30 tables`), then offers **Download (2.1 MB)** until the date shown (72 hours), with the row and table counts and `Signed by this deployment`. One export of a project runs at a time; pressing **Export** while one runs follows that one. **Export again** starts a fresh one.

- **Included**: the project's settings and catalogue — suites, managed test cases with their versions, requirement links and dismissed duplicate pairs, the [canonical test](/docs/concepts#c) catalogue, test plans and strategies with their saved versions, baselines, releases with their phases, test environments, gate policies and [attribution](/docs/concepts#a) rules, quarantine and notification-transition policies, team channels, outbound webhooks, the GitHub and GitLab settings, ownership rules, the retention policy, workflow defaults and definitions, agent settings, expected-run cadences, value-metric assumptions, classification hints and the LLM quota. People appear only as usernames (who wrote what).
- **Include run history** adds the runs of the last **30, 90 or 365 days**, **All history**, or **One release** (90 days by default). **One release** shows a second list — the releases of the project, as in the top bar — and exports the runs linked to the release you choose (the same runs its release page lists) instead of a time window; **Export** waits until you choose one. History carries the runs with their test results and steps, AI analyses and their versions, failure clusters, finished AI pipeline runs with their stage results, decision reports, release links, the stored documents (raw Allure results, HTTP exchanges, live events, run summaries, AI versions and payloads, decision evidence) and the attachments stored with each run. At most the newest **2,000** runs of the window travel; a run still in progress and an AI pipeline still running are left out and counted.
- Before you export, the card estimates the archive: `About 412.3 MB · 412 runs · 9,120 documents · 1,830 attachments`. A store that could not be read says so (`Size unknown: the document store could not be read.`) — it never reads 0. An archive with history may be up to **2 GB** with at most **40,000** files inside; a larger estimate disables **Export** (`Larger than 2 GB — choose a shorter window.`). Progress follows the phases (`Runs and results… 120 of 412`, `Stored documents… 5,000 of 9,120`, `Attachments…`, `Verifying…`). Above 512 MB, **Download** saves the archive straight to your disk through a one-time link that lasts 60 seconds (if the browser was too slow, click **Download** again), and the card notes that the CLI also works.
- **Include members and suite owners (with their e-mail addresses)** adds the project's members (people, not service accounts) with their project roles, and the suite owners; **Include test case reviews and comments** adds the managed test cases' reviews and comments. Both are off by default and do not depend on run history.
- **Include test plan runs and their results** adds the runs of the project's test plans: each run with its state, environment, release and build, the test cases of the run, and every result with its step results and notes. It is off by default and does not depend on run history. Links to defects are not included, and files attached to results only when you also tick the next box; the import says how many stayed behind.
- **Include files attached to test cases and results** adds the files attached to the project's test cases and to their saved versions and, when the test plan runs are included too, the files attached to results. It is off by default and does not depend on run history. An archive with attached files may be up to **2 GB**, like one with run history; a larger one fails with `This export with attached files is larger than 2 GB. Export it without the attached files.` before a file is read. Files are copied as they are stored and are not searched for secrets. A file that can no longer be read from storage is left out, and the import says so.
- **Never included**: raw report uploads (the files a run was ingested from — its parsed results travel), pipeline scratch files, defects and defect candidates (tickets in the source's Jira), retention holds, electronic signatures, the runs of test plans and the files attached to test cases and to results unless you tick their boxes, AI feedback, share links, ingest queues, API keys and SCIM mappings, members and reviews unless you tick their boxes, activity and audit logs, knowledge sources, digests and personal preferences. **No secret travels**: tokens, passwords and signing secrets are removed from rows and stored documents, and a Slack or Teams channel's webhook address reads `[REDACTED]`. **Attachments are copied as stored, unscanned**: a screenshot or result file with a token in it travels as it is — exactly as every member of the project can already download it.
- **The attachment files of runs uploaded through the web page do not travel.** Such a run keeps its attachment files only inside the uploaded report ZIP, which an export never carries: the copy lists that run's attachments, but their files are missing. Runs streamed from CI, or uploaded with separate result files, keep their attachment files.
- An export without history and without attached files larger than **50 MB** fails with `This project's export is larger than 50 MB, the import limit.` A project with very many test plan runs can pass that limit; tick **Include run history** as well, and the archive may be up to 2 GB.

**Import as a new project** (administrators). Choose an export ZIP (at most **2 GB** — a larger file is refused before anything is sent) and, optionally, a name; **Import** creates a NEW project — nothing is ever merged into an existing one. The default name is `<source name> (imported)`, then `(imported 2)`… Choosing the same file again does not create a second copy. A file over 50 MB is checked (its SHA-256) and sent in parts of 32 MB (`Uploading… 3 of 12 parts`); if the page is closed or reloaded mid-upload, choose the **same file** again (`Choose the same file to resume the upload.`) and only the missing parts are sent. The archive is checked before anything is written (its signature, every file against its manifest, the format version, every row, stored document and attachment); a refused or failed import leaves no project, no stored document and no attachment behind and says why. When it finishes, **Open** (with the new project's name) selects the new project and opens **Test management**, and the card lists what was imported, switched off, skipped and cleared. Signatures stay with the project they were made in, and the list says how many there were. A baseline gets a new digest, because the copy's test cases have new ids; its page keeps the one it had as **Digest in the source project**.

- **Run history arrives as history**: every run, result and analysis keeps its original date, and nothing runs — no ingest, analysis, notification, digest, webhook, gate, defect or Jira call. The report's **History** block reads `412 runs from Aug 3, 2026 to Nov 1, 2026`, then the stored documents and attachments written and anything skipped (`1 attachment was skipped: it is larger than 256 MB`).
- **Retention**: the new project's purge is **paused for 90 days** (the **Retention** page shows *Paused until …* and you can resume it there), so old imported runs are not purged the night they arrive; the report says when runs older than the project's retention window would be purged.
- **Digests**: imported runs from the last 7 days can be listed by an all-projects digest — the report says how many (`4 imported runs are from the last 7 days; an all-projects digest can list them.`).
- **Search**: `Search is being rebuilt for the new project.` — the new project's search index is rebuilt once after the import; if it could not be queued, use **Reindex** on the **Search** page. Its [flakiness scores](/docs/concepts#f) and coverage history are computed once after the import too, so they do not wait for the night.
- **Worker disk**: a history export holds its archive twice while it is built and verified, an import once plus its parts — up to about 4 GB of temporary disk per job on the worker.

- **Nothing in an import can send or call out**: webhooks, team channels, the GitHub and GitLab integrations, notification transitions and quarantine auto-defects arrive **switched off** (a webhook reads *Secret required — add it, then switch this on.*), and expected-run cadences arrive **paused for 90 days** (*Imported — resume when this project receives runs.*). Switch each on after adding its secret.
- The new project's only members are you (plus the service accounts and its default QA lead, as for any new project) — an archive never grants access unless you tick **Add members who have an account here (matched by e-mail)**. Then each archived member whose e-mail address matches exactly one active account here is added with their archived project role, never above that person's own role, and the suite owners follow when they are QA leads of the new project; anyone else is listed as skipped with the reason (`1 row was skipped: no active account here has this e-mail address`). Authorship maps to the user with the same username here, or is cleared; assignments are always cleared.
- Managed test cases waiting for review arrive as drafts, unless you tick **Keep test case reviews** (for an export made with **Include test case reviews and comments**): the reviews and comments come along, and a case whose reviewer is not a reviewing member of the new project returns to **Review requested** (`1 row returned to Review requested — the reviewer is not a member here`).
- Test plan runs arrive as they were, when the export included them: a closed run stays closed and an open run stays open, each result keeps its date, its notes and its author (matched by username), and runs that were started together for several environments are still one set. Nobody is assigned in the new project. A plan shows the result of its newest run, as in the source. Links to defects stay behind, and so do files attached to results unless the export included the attached files; the list says how many (`2 rows were skipped: a file attached to a result stays with the project it was added in`).
- Attached files are checked again when they arrive, as an upload here would be: the type must be one that can be attached and must match the content, the size must be within this server's limit for one file, and the malware scanner, when one is set up, must find nothing. A file that passes is stored for the new project and shows on its test case or result as before. A file that does not pass is left out, and the list says why (`1 row was skipped: its type cannot be attached here, or its content is not what its name says`, then `1 row no longer names a file: the file was not imported` for its test case). If the scanner does not answer, nothing is imported: `The malware scanner did not answer, so the attached files could not be checked; nothing was imported. Try again in a few minutes.`
- An option the file cannot honour is said, never an error: `Add members: this file lists no members — export it again with Include members.`
- Imported catalogue tests have no runs, so **Coverage** shows them without history until the project's first runs arrive.

From a terminal (an administrator's personal API key for import; CLI 0.4.0): `testlookup projects export <project> --out-file payment.zip [--history] [--days 30|90|365|all] [--release <id>] [--max-runs N] [--include-members] [--include-reviews] [--include-plan-runs] [--include-files]` and `testlookup projects import payment.zip [--name NAME] [--add-members] [--keep-reviews]`. A file over 50 MB is uploaded in parts; running the same import again after an interruption resumes it (`Resuming upload: 7 of 12 parts already received.`), and after it finished answers `Already imported as <name>`; `--new-copy` makes a deliberate second copy. Exports written by older versions import as before. A version older than the export's format refuses it: `This export was written by a newer TestLookup (schema 4); … Upgrade, then import again.`

**Danger zone** (administrators):

- **Delete test runs** removes every run and what hangs off it, keeping suites, the catalogue, releases, policies, baselines and knowledge sources.
- **Wipe project data** (**Reset project to fresh state**) also removes the catalogue, releases, policies, baselines, test cases, plans, strategies and knowledge sources. The project, its members, API keys, AI and SSO configuration and flag overrides stay.

Both ask you to type the project's name. Both are refused while any retention hold of the project is live.

## Release governance

**Gate policies** (`/policies`) — the rules the release gate applies. QA leads can read them; creating, publishing and simulating policies needs an administrator. See [Releases and gates](/docs/releases#gate-policies).

## Notifications and webhooks

Where each kind of message is configured:

| You want | Page |
|---|---|
| Your own alerts, by email, Slack or Teams | **Account → My notifications** |
| A team's alerts in the team's own channel | **Project → Team channels** |
| The mail server and the shared Slack and Teams channels | **Integrations → Email (SMTP) & channels** and **Integrations → Integrations** |
| Scheduled summaries | **Integrations → Digests & views** |
| Events sent to your own systems | **Integrations → Outbound webhooks** |

Notification content can include test error text — consider that when choosing a channel.

## Integrations

Everything here that reaches outside the deployment is **switched off by offline mode**, which is on by default: with it on, nothing outbound is sent, whatever the page says. An administrator decides that in the deployment's configuration.

### Jira, Splunk, OpenShift, Slack and Teams

**Integrations** (`/settings/integrations`): QA leads can read it; administrators change it and **Save Integrations**. One card per integration, each with **Enabled**: **Jira** (domain, email, default project key, API token), **Splunk** (base URL, API token), **OpenShift / Kubernetes** (API URL, default namespace, service-account token), **Slack** (webhook URL) and **Microsoft Teams** (webhook URL). Tokens are stored encrypted and shown only as **(set)**. **Save Integrations** sends only the fields you changed; with nothing changed it says `No changes to save` and sends nothing. Use **Integration health** to check a connection.

**Which value applies**, first rule that fits:

1. **Offline mode** refuses every outbound call, whatever is saved here.
2. A **project's own value** comes before the deployment's: the project's **Splunk Index**, and for OpenShift the run's own namespace, then the project's **OCP Namespace** (see [Projects](#projects)).
3. A **value saved here** comes before the deployment's environment setting. A switch (**Enabled**) once saved always counts, so saving it off turns the integration off even when the environment turns it on.
4. The **environment** applies to a field never saved here, or saved empty. Such a field says **From the deployment environment** under it, and a token reads **(set in the environment)** instead of **(set)**. To hand a field back to the environment, empty it and save.

The Splunk and OpenShift look-ups of the analysis, the Jira tickets the pipeline files, and **Integration health** all read these values. A save reaches the rest of the deployment within 30 seconds. GitHub and GitLab are set per project instead ([below](#github-and-gitlab)).

A **Base URL**, **API URL** or Jira **Domain** that resolves to a private or otherwise non-global address is refused with `Target host is not allowed` under the field unless the deployment operator listed its exact `scheme://host[:port]` origin in that integration type's scoped `INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_<TYPE>` setting. Project settings cannot widen these lists, and an approval for one integration type does not authorize another. Loopback (`localhost`, `127.0.0.1`), link-local (`169.254.x.x`, where cloud metadata lives), multicast, and unspecified addresses remain refused even when listed; the same check runs again before every call, before a token is sent. A URL must start with `http://` or `https://` and have no user information, query, or fragment; the Jira domain is a host name such as `your-company.atlassian.net`, without `https://`.

**Slack** has one field: an incoming webhook always posts to the channel it was created for. The line under it says so, with a link to **Team channels**, where a team's alerts go to the team's own channel.

### GitHub and GitLab

**GitHub** (`/settings/github`) and **GitLab** (`/settings/gitlab`), per project: a repository and an access token, after which runs carrying pull-request (or merge-request) context get a single sticky comment with newly failed, known-flaky and fixed tests, and commits get a check run (GitHub) or commit status (GitLab). Both are controlled by feature flags (`github_checks` and `gitlab`): on for a new install, while an upgraded install keeps the value it had. Neither posts anything while [offline mode](/docs/concepts#o) (`AI_OFFLINE_MODE`) is on, which is the default. Setup and token scopes are in the operator guide in the repository (`user-guide/administration.md`). Each project's connection has its own row on [Integration health](#integration-health), and a run's **Changes** tab lists its commits through the project's GitHub integration (see [Runs and run detail](/docs/runs#changes)).

### Outbound webhooks

**Outbound webhooks** (`/settings/webhooks`, one project) send events to your own HTTPS endpoints: `run.completed`, `defect.promoted`, `defect.create_requested`, `release.decided`, `flaky.quarantined` and `quota.exceeded`, and from test management `test_case.approved`, `test_case.status_changed`, `test_case.imported`, `test_case.import_undone`, `test_plan.completed`, `test_plan_run.closed` and `baseline.created`. The form says when each is sent and what it carries; none of the test management events names a person. **New webhook**: a name, the target URL, an HMAC secret (deliveries are then signed in the `X-TestLookup-Signature` header), the events, **Max retries** and **Pause after (consecutive failed deliveries)**. Each subscription shows delivered and failed counts, its last error, **Test**, and **Recent deliveries** with **Replay** for failed ones. Failed deliveries are retried with backoff up to **Max retries** (5 by default). Creating and changing subscriptions needs `QA_LEAD`.

**The circuit breaker.** A subscription is paused after **Pause after** deliveries in a row end failed (1-100, 10 by default). A delivery counts **once**, when it ends: after its last retry, or at once for a refused or private target, a missing signing secret or a 4xx answer. A retry still pending does not count, and a successful delivery sets the count back to zero. The row then reads **PAUSED**, with `Paused after 10 consecutive failures (a refused or unreachable target counts too). Last error: …` and **Re-enable**, which turns it back on and sets the count to zero. While it is paused, events are not sent to it; **Test** says no delivery was enqueued, and earlier failed deliveries can be replayed once it is re-enabled. The subscription's last editor and the project's QA leads are notified when it pauses, the activity log records `Webhook <name> paused after 10 consecutive failures`, and **Integration health** lists it under **Paused webhooks**. An enabled row that has started failing shows how far it is (`✓ 4 · ✗ 6 · 2/10 in a row`). Turning a subscription off yourself is not a pause: its count is kept.

> **On for new installs.** Outbound webhooks are switched by the `outbound_webhooks` feature flag, on for a new install since W10 and off on an install upgraded with it off until an administrator turns it on, and by offline mode. The page does not say when the flag is off; **Test** answers "No delivery enqueued" until both allow delivery. See the feature-flag reference in the repository docs (`docs/operations/feature-flags.md`).

### Email (SMTP) and channels

**Email (SMTP) & channels** (`/settings/notifications`): the mail server (**Enable SMTP email delivery**, host, port, from address, optional username and password, and **Implicit TLS** or **STARTTLS**; port 465 picks implicit TLS and 587 or 25 STARTTLS, and plain SMTP is not supported). **Send test email** sends to your own address using the **saved** settings, so save first. QA leads can read and test it; saving needs an administrator. The **Shared channels** card shows whether the shared Slack and Teams channels are delivering, with a link to edit them under Integrations. Per-event choices are on each person's **My notifications**.

**Email report sections by role** (for the project in the top bar; QA leads with that project and administrators): pick a role, tick the report sections its members receive by default, and **Save sections**. Each person can narrow their own choice under **My notifications**, and every message is checked against the recipient's roles again when it is sent.

The **Project notification policy** card decides, for the project selected in the top bar, which events are sent at all, whatever each person ticked. A project that never saved one reads `Using defaults: state changes ON, every run OFF.` QA leads and administrators change it and **Save**; each change is recorded in the activity feed (`Notification policy changed: every run`).

| Switch | Governs | Off means |
|---|---|---|
| **Notify on every run** | Run failed, Run passed and High failure rate, once per run | None of the three is sent in this project |
| **Notify on state changes** | The state changes: newly failing, recovered, newly flaky, quarantined, quarantine ended, quarantine past its SLA, ready to end quarantine | None of the seven is sent |
| The seven state-change boxes (with state changes on) | Each state change on its own | That one is not sent |
| **Failed runs in a row before "Test newly failing"** | How many consecutive failed runs make a test newly failing (1-20, 2 by default) | — |

Analysis complete, quality gate failed and a test or suite becoming slower are not governed by the policy. A project that existed before state changes were introduced kept its old behaviour (state changes off, every run on) until someone changes its policy. In **All Projects** the card asks you to pick a project.

### Digests and views

**Digests & views** (`/settings/digests`): scheduled summaries to email, Slack or Teams — **Daily**, **Weekly**, **Per Run** (all runs, failed only, or degraded only), **Per Release** or **Per Suite**, and **Weekly Retro** when the `weekly_retro_digest` flag is on. For a daily or weekly email to one project, **Attach analysis report** adds the HTML analysis report (see [Reports and outputs](/docs/reports#summary-report-files)). Pause, resume or unsubscribe each digest. **Preview Digest** shows what one will look like. Every role can open the page: a subscription is your own, and its email goes to your account's address. Below QA lead, open it from **My notifications**; Slack and Teams are offered to QA leads and administrators.

- **Per Release** names a release: pick it from the top bar project's releases (active and in-progress first). The digest goes out after the run summary of each run of that release, including a run linked to it as a secondary release. In **All Projects** you are asked to pick a project first.
- **Per Suite** needs a suite name.
- A subscription that cannot deliver says so in its row (`Not delivering — choose a release`, `Not delivering — choose a suite`, `Not delivering — its release no longer exists`), with the fix in the row: choose, then **Save**.

The **Saved Views** tab lists the project's saved report views: the ones saved on Trends, Failures, Coverage and the other reports, plus older empty views (`No filters — edit to add some`). Each row shows where it was saved and its scope (`Releases: 2026.10 · Suites: checkout · Last 7 days`). **New view** opens an editor at the top of the tab: a name, releases, suites (comma-separated), a window (1, 7, 14, 30 or 90 days) and **Shared with the project**; **Edit** opens the same editor in the row.

A **Daily** or **Weekly** digest can use a [saved view](/docs/concepts#s) (**Saved view (optional)**): it then covers only that view's releases, suites and window, and says so (`Filtered by view: Checkout regressions — release 2026.10 · suite checkout · last 7 days`). A release in the view that no longer belongs to the project is left out, with a note; project-wide sections (flaky debt by team, hours saved) are left out of a filtered digest. If the view is deleted, or you can no longer read it, the row says so (`View deleted — this digest covers the whole project`) and the digest covers the whole project until you **Change view**. **Preview Digest** takes the same view.

### Integration health

**Integration health** (`/settings/integration-health`): whether each connection works — Jira, Splunk, GitHub, OpenShift, Slack, Teams, SMTP, the local model server and the vector store — as **healthy**, **degraded**, **down**, **auth error**, **timeout**, **unknown** or **skipped**, with latency. Tabs: **Current Status**, **Trends (7d)** (uptime and failure counts) and **Probe History**. Connections are probed every 15 minutes; **Probe All Now** or **Probe now** on one card checks immediately. Start here when "the webhook didn't fire".

Under the deployment-wide cards, **Current Status** has one row per project integration: each project's **GitHub** (or GitHub Enterprise) and **GitLab** connection, titled with the project (`GitHub · Payment Service`) and the API it reaches (`ghe.corp.example.com/api/v3`), probed with that project's own token. A row never probed yet reads **Not probed yet**, not healthy. **Probe now** checks that one project; **Open GitHub settings** (or **Open GitLab settings**) switches to the project and opens its settings. **Paused webhooks** lists every outbound webhook the circuit breaker paused, how many failures in a row paused it, its last error and **Open Outbound webhooks**. An administrator sees every project; a QA lead sees the projects they are a member of. **Probe History** offers the project rows too; **Trends (7d)** covers the deployment-wide connections only.

## AI

### AI configuration

**AI configuration** (`/settings/ai`): QA leads can read it; administrators change it.

- **Analysis Engine**: **Auto**, **LLM (AI Agent)**, **Machine Learning** or **Rules-Based**, each showing whether it is ready. Machine Learning and Rules-Based change how failures are analysed and turn off Ask AI; buttons that write with a model, such as **AI Create Plan**, still use the configured model, and **offline mode** keeps those on a local model.
- **Model Availability & Fallback Chain**: whether the model server answers and each required model is installed.
- **LLM Provider**: provider, model, temperature, max tokens.
- **Embedding**: the model that turns test results, knowledge chunks and agent memory into vectors for semantic search, similar failures and knowledge-grounded generation. **Provider** is **Bundled MiniLM** (`all-MiniLM-L6-v2`, runs inside TestLookup, the default), **Ollama** (a model on your own Ollama server) or **OpenAI** (refused while offline mode is on). Under it, **In use** names the embedder every search uses now. A change does not apply at once: **Save Configuration** starts a **re-embed** into new collections, the card shows its progress per index (*Re-embedding to Ollama · nomic-embed-text:v1.5: 1,200 / 2,290.*), and semantic search keeps the current model until it finishes. Cached AI analyses, the open-defect duplicate check and failure clusters start empty in the new collections and refill as they are used. If a re-embed fails, the card says why and the model in use stays in use; **Retry** tries again. When the configured embedder is not the one in use (*… is not in use yet.*), an administrator's **Re-embed now** applies it.
- **Pipeline Settings**: confidence threshold, timeout, offline mode, and toggles.
- **Knowledge-Grounded Generation**: **Enable Knowledge RAG** for generating test cases from documents. It is the global switch of the `knowledge_rag` flag and covers every project. To pause generation for one project, edit that flag's project list under [Feature flags](#feature-flags). While the `rag_faithfulness_gate` feature flag is on, **Faithfulness evaluator** chooses how drafts are scored: the single-prompt judge (the configured model, works offline) or Ragas (the configured model too, several calls per case, each inside the cost cap; needs offline mode off and the `ragas` package, which only an image built with `INSTALL_RAGAS=1` has). The badge shows the one in use.
- **Cloud API Keys** for hosted providers, stored encrypted.

Two switches are worth understanding:

- **Analysis mode and provider** — whether AI-assisted analysis uses a language model at all. Without one, analysis falls back to ML or rules and still works. Ask AI needs **Auto** or **LLM**.
- **Offline mode** — a hard ceiling on outbound calls, on by default. With it on, a model is only reached on your own network, and integrations that would reach outside the deployment are gated.

> **Important.** Offline mode is a boundary, not a preference. It is on unless your administrator turned it off; check it here before assuming test data stays local. See [Security and privacy](/docs/security).

### AI agents and agent activity

**AI agents** (`/settings/ai-agents`, one project) sets the policy for the two agents that can act on failures:

- **Investigator** — investigates failure clusters. On by default, in **Shadow** mode: it reasons and records what it *would* do, without acting or proposing. **Suggest** files typed proposals (quarantine a flaky offender, reassign a failure to its suite owner, promote an internal defect) to **Inbox › Approvals › Agent actions**, where a QA lead approves or rejects each one; nothing runs. **Act** runs an approved proposal, but only of the action types ticked on the card: **Quarantine flaky offenders**, **Reassign failures to the suite owner**, **Promote an internal defect** (never Jira), each off until a QA lead ticks it. A person still approves every action, every run is audited, and **Undo** reverses it. Budgets: runs a day, model calls, tokens and seconds per run. It starts on its own when a test newly fails or the release gate decides NO_GO, within its runs-a-day budget (shared with investigations started by hand), except for a run uploaded with **Skip analysis**. Each investigation makes model calls.
- **Fixer** — proposes fixes for flaky tests, validated by re-running the test, as draft pull requests that a person must merge. Off by default. Its card sets the mode, a schedule (**Off (manual only)**, **Daily**, **Weekly**) and budgets.

Saving a policy needs `QA_LEAD`.

**Agent identities** (the second tab, `/settings/ai-agents?tab=identities`) is for AI agents that call TestLookup from outside: a CI bot, a scheduled triage job, an assistant. Each gets its own identity with the AI Agent role instead of a borrowed person's account.

- **Register an agent** (administrators): a name, its purpose, its **sponsor** (the person accountable for it), its projects, the permissions it gets there and when it stops working (90 days by default, at most 365). Permissions an agent may never hold — signing, deciding, approving, administering, deleting, creating keys — are shown disabled, and the server refuses any the sponsor does not hold in a chosen project.
- **New key** (the sponsor or an administrator): bound to one of the agent's projects, with scopes (`project:read`, `project:write`, `stream:write`; `stream:write` needs the agent to hold `run.ingest` there) and an expiry of at most 30 days. The key is shown once. An agent never signs in and cannot create keys.
- **Revoke** (the sponsor or an administrator) stops the agent and every key at once, with a reason. **Revoke all agents** (administrators) is the incident switch. Deactivating or erasing a sponsor revokes their agents too.
- An agent may do only what its permissions allow and its sponsor can still do in that project, checked on every request; when the sponsor loses access to the project, the agent's keys stop working. Every change is recorded with who made it and the permissions before and after.
- Someone who is not an administrator sees only the agents they sponsor. The `agent_principals` feature flag turns the whole feature off: agent keys are refused and the tab's actions are unavailable.

**Agent activity** (`/settings/agent-activity`) lists every agent run: agent, mode, trigger, status, tokens, cost and duration, with the **Actions proposed** and **Actions taken** for each, and the Fixer's attempts. In shadow mode, actions taken is always zero; the gap is the evidence for promoting an agent.

### Review gate

**Review gate** (`/settings/review-gate`, administrators only) decides when AI reports nobody has accepted stop leaving TestLookup: PDF exports, shared links, AI summary e-mails and digests, webhooks, and the AI labels in PR / MR comments.

- **Current state** says **Audit only** or **Enforced**, and why. Until a date is set nothing is withheld; the page counts what *would* have been withheld in the last 30 days: how many runs' AI reports, and how many distribution attempts, by channel. If the audit log cannot be read it says **Not measured** instead of a number.
- **Enforcement date**: **Enforce from** takes a date and time in your time zone (stored as UTC). A future date schedules enforcement; a date in the past enforces at once, so the page asks you to confirm first (**Enforce now**). **Clear date** goes back to audit only. A change takes effect on every server within 30 seconds and is recorded on **Admin → Security & access → Audit dashboard**.
- **Gated channels** lists every place the gate applies. Enforcement also turns the release value CI reads into `PENDING_REVIEW` for an unreviewed decision.

The server setting `REVIEW_GATE_ENFORCED=true` enforces the gate whatever the date; the page says so while it is on. When a QA lead accepts a run's AI report, TestLookup also updates the run's existing comment on its pull or merge request with the reviewed labels and a *Reviewed by a person* line (never the reviewer's name); the run's activity records each update or the reason it was skipped. More in the administrator guide's AI configuration page.

### Workflow editor and pipeline runs

**Workflow editor** is listed here too. **Pipeline runs** is not a settings page: it is in the sidebar, as a tab of **Ask AI**, or as its own item when Ask AI is not available. See [AI agents and the pipeline](/docs/ai-agents#pipeline-runs).

### AI evaluation

**AI evaluation** (`/settings/ai-eval`) measures how well the AI answers, in six tabs:

- **Overview**: agreement between people and the AI, training-label health, drift, and recent evaluation runs, each marked **Legacy label agreement** or **Replay**.
- **Datasets**: build a dataset from your team's corrections or seed the golden sets. **Run label agreement** scores the labels stored in the dataset (the legacy metric). **Evaluate candidate** replays the dataset through the real engine of one tier (rules, ML, or the configured language model; under offline mode only a local one), up to 200 items, using the LLM budget and release policy of the project chosen in the top bar. **Items** shows each item's expected and candidate output.
- **Gate**: the pre-release gate for classification, root cause, duplicate detection or release decisions, on the legacy metric or on a completed candidate run. It answers **PASS**, **FAIL** or **Not enough evidence** (for example when the baseline uses the other metric or another dataset). **Set as baseline** makes a result or a candidate run the baseline.
- **Agent stack**: **Run gate** runs the four gates for one change and records it; a history row opens its manifest.
- **Tiers** (one project): the G2 tier comparison, its recorded results, and **Label live pairs**: outputs of a local SLM and a language model on the same case, recorded in shadow mode. Choose **Incumbent correct**, **Candidate correct**, **Both correct** or **Neither**; a label is final. **Include live labels** adds the labelled pairs to the comparison.
- **Reviewer** (one project): the reviewer agent's quality history, read only.

QA leads can read every tab and label live pairs (signed in, not with an API key). Evaluating a candidate, running a gate, setting a baseline, changing datasets and opening a run's items need an administrator; those controls are shown disabled with **Needs an administrator.**

### LLM cost budget

**LLM cost budget** (`/settings/billing`) shows each project's language-model spend this month against its budget (**OK**, **SOFT_WARN**, **CAPPED** or **UNLIMITED**). Administrators set a project's monthly budget: the included amount, a hard cap, a soft-warn threshold, and what happens past it (**Soft warn**, **Auto-downgrade to ML**, **Auto-downgrade to rules** or **Hard block**). At the hard cap, model calls are blocked, and Ask AI says the project's budget for the month is used up.

> **On for new installs.** Budgets are recorded and enforced while the `llm_cost_budget` feature flag is on: on for a new install since W04, off on an install upgraded with it off until an admin turns it on. With it off, the page shows no spend and every project as **UNLIMITED**.

## Security & access

### SSO and identity

**SSO & identity** (`/settings/sso`, administrators) configures SAML 2.0 single sign-on. Tabs:

- **SSO Configuration** — display name, the identity provider's entity ID, SSO URL and certificate, TestLookup's own entity ID and ACS URL, an optional group attribute for role mapping, the enforcement (**Optional (password login allowed)** or **SSO Required (admin fallback only)**) and the default role for new SSO users. **Test Connection** checks the certificate and reaches the identity provider; **Activate** turns a configuration on.
- **SCIM Tokens** — tokens your identity provider uses to provision users automatically (shown once; revocable), and **When your identity provider deletes a user**: **Deactivate the account (default)** — the person can no longer sign in, and an administrator can reactivate the account — or **Erase the person's data — cannot be undone**, the same erasure as Users › Personal data, for every SCIM token. Choosing erase shows a warning; tick **I understand an erasure cannot be undone** to **Save**. Only a signed-in administrator can change it (an API key cannot). When a delete cannot erase someone (a service or synthetic account, a running export, the last administrator), the account is deactivated instead and **Identity Events** records the refusal.
- **Identity Events** — sign-ins, provisioning and role changes from the last 30 days.

Group-to-role mapping (on **SSO Configuration**, and for SCIM groups) can name a rank or a job role. A job-role group adds that job as an extra role; the highest mapped rank still sets the person's role, and the mapping preview lists both.
- **Sync Status** — federated users, last SSO sign-in, last SCIM sync and recent failures.

SSO also has to be enabled in the deployment's configuration; the operator guide covers it. **Sign in with SSO** sends people to the identity provider and brings them back to the page they started from. Single logout works one way: when the identity provider ends someone's session and the configuration has an IdP SLO URL, their TestLookup sessions end too. Signing out of TestLookup leaves the identity-provider session alone.

### MFA and lockout

**MFA & lockout** (`/settings/mfa-policy`, administrators) can require MFA for everyone or for a role and above (a policy from QA lead up also covers release and product managers, who sign releases; **Also require it from** adds job roles whatever their rank), and configure lockout after repeated failed sign-ins (10 attempts and 15 minutes by default). Sessions established through SSO are exempt from local MFA. Linked accounts using a password must satisfy the local policy.

### Connected assistants

**Connected assistants** (`/settings/assistants`, administrators) shows every assistant, such as ChatGPT or Claude, that someone lets use TestLookup as them.

- **Connections** — whose it is, which assistant, for which one project, with which permissions, from which address it was allowed, when it was last used and when it ends by itself. Search by person, project or assistant. **Disconnect** refuses its next request; the person can connect the assistant again. *Not working: the server's settings no longer allow it.* means it has not ended, and its requests are refused until the setting is put back.
- **Assistants** — the ones that have asked to connect, and how many connections each has. **Disable** ends all of an assistant's connections and stops new ones. **Enable** lets people connect it again; ended connections stay ended.
- **Register an assistant** — only for one that asks for a client ID. Give its name and the return address it shows, then type the client ID into it. If a line under the assistant says that a sign-in cannot return to an address, the server's settings do not list that address yet.

Everyone connects an assistant, and sees and ends their own connections, under **Admin → Account → My assistants**; the list is also on **Profile**. To end everything one person has open, deactivate the account under **Users**. The page says so when signing in from an assistant is turned off, which is the default; the operator guide covers turning it on.

### Audit

**Audit dashboard** (`/settings/audit`): who changed what — access, settings, test management, identity, notification, release and report events — filterable by category (each event is listed once, under one category: report exports and share-link views are under report) and by the last 7, 14, 30 or 90 days, and a **Project Observability** tab. A QA lead reads both for the projects they lead. **Export CSV** needs an administrator. Audit rows are append-only by design: a correction adds a record rather than editing one.

**Protection in the database**, the card at the top (administrators): **Turn on** has the database refuse every change to audit records, signatures and saved versions of test cases, test plans and test strategies, also when the change comes from outside TestLookup. It is off until you turn it on. Records that reach their retention period are still removed, and a full project reset still works. A repair by hand in the database needs the protection off first: **Turn off** asks for a reason and keeps it in the audit log. Turn it on again when the work is done. The card shows what the database does at this moment, so it also says when the protection was switched off in the database itself.

**Check of the audit records**, the card below it (administrators): **Check now** compares all audit records with their signed checkpoints and names each period in which a record was changed, removed or added since. It runs in the background, and the result stays on the page. The checkpoints are off until `AUDIT_SEAL_ENABLED=true` is set for the API and the worker; until then the card says that there is nothing to compare. `testlookup audit verify` does the same from a terminal.

### Activity log

**Activity log** (`/activity`, one project): everything that happened in the project, in order — runs, analysis, releases, quality, configuration, membership, test management, integrations and agent actions. Search it (three characters or more), filter by category, by who did it (a user, an API key, a service account, the system or an agent) and by window, and open an event to see what changed. **Export CSV** needs `QA_LEAD` on the project.

**Live** (the last button of the filter row) shows new events as they happen: each one appears at the top of the list about a second after it is saved, if it matches your filters, without a reload. It is off until you turn it on, and your browser remembers the choice. While it is connecting or reconnecting, or when live updates are unavailable, a line under the filters says so and the list keeps refreshing every 30 seconds. A live view reconnects by itself every 15 minutes (sooner when your sign-in token runs out) and picks up where it stopped; you can have 3 live views open at once. Your own activity across projects, and what involves you, is in the Inbox's **Activity** tab ([Inbox](/docs/inbox#activity)).

## System

### System health

**System health** (`/settings/system-health`, administrators only) is the place to start when TestLookup itself seems wrong. **Refresh** reads everything again.

- **Status** says in one line whether every service is working, with the version, the build, the environment and how long the API process has been running. If the health check does not answer, the page says **Unknown** and shows no service as working.
- **Dependencies** lists each service TestLookup uses. A **Required** one (PostgreSQL, MongoDB, Redis) that is **Failing** stops pages from loading. An **Optional** one (MinIO object storage, Ollama, ChromaDB) that is **Not answering** costs one feature.
- **Active alerts** lists what your Prometheus reports as firing or pending, the most severe first, each with its **Runbook** link when the alert rule has one. It says *No alert is firing or pending* only when Prometheus answered. Otherwise it says why the list was not read: no address is set, offline mode is on, or Prometheus did not answer.
- **Monitoring tools** links to your dashboards, alerts, logs and traces. An operator sets each address in the server's environment; a tool with no address reads *Not set* and names the setting. When someone quotes a **Reference ID** from an error message, search for it in the log and trace tools.
- **Ingestion** shows whether results are being accepted, how full the cache is, how many tasks are waiting, and how many failed for good. **Not read** means the number could not be read, never zero.
- **Logging** shows the log level set at start-up and any temporary level an administrator has set for one logger, with the time it has left.

### Data and storage

**Data & storage** (`/settings/storage`): whether the databases and the cache are connected, and where results and artifacts are stored — the object storage (endpoint, bucket, SSL) and the vector store (host, port, **Collection prefix**). QA leads can read it; administrators change it.

**Collection prefix** (in the **ChromaDB (Vector Store)** card): up to 8 lower-case letters, digits or `-`, starting with a letter or a digit, put in front of every vector collection's name, so two deployments can share one ChromaDB server. Empty means no prefix. Like an embedding change, a new prefix re-embeds every index into new collections while search keeps using the current ones until it finishes; the card then reads *In use: collections start with "demo_".* (or *In use: collections carry no prefix.*). A value stored by an earlier version that is not a valid prefix is ignored, and the card says so.

**Data from earlier versions** (administrators): after an upgrade from 0.1.1, the last card shows how much of the older test management data is left to bring into the newer tables.

- **Test plan results** go into a run of their plan, named *Imported results*, with the earlier results that the audit trail still has.
- **Test plan history** and **Test strategy history** give each plan and strategy its first version.
- **Requirements** makes a record for each requirement key that test cases link.

**Bring in** starts one of them in the background. You can go on working, and your existing records do not change. If it is cut off, **Bring in** goes on where it stopped. **Compare now** checks the older data against the newer tables, as the server does every night; **Show differences** names what does not match. With a difference in a row, leave the feature it belongs to turned off and open an issue. The [upgrade guide](https://github.com/test-intelligence/testlookup/blob/main/docs/operations/upgrade-test-management.md) has every step.

### Performance

**Performance** (`/settings/performance`) is read-only: the latency budgets per operation, the search and connection-pool configuration, and reference scale scenarios.

### Feature flags

**Feature flags** (`/settings/feature-flags`, administrators) lists every flag with its description, a global on/off switch, a rollout percentage, and its scope. **Edit** limits a flag to listed projects or roles; **New Flag** adds one.

A flag is evaluated as: **the global switch is the master switch**, then the project list and the role list **narrow** an enabled flag (an empty list means all), and the rollout percentage must be above zero.

> **Note.** Setting only the project list does nothing — with the global switch off the flag is off everywhere. To enable a flag for one project you need all three: global on, that project listed, rollout 100.

A flag with no record at all evaluates **off**, except for a few older flags that a deployment setting can still switch on. **Upload report** (`manual_upload`), Ask AI (`ask_ai_chat`) and quarantine proposals (`flaky_auto_quarantine`) are on by default; so are, on a new install, LLM cost budgets (`llm_cost_budget`), release phase enforcement (`release_phase_gate_enforcement`: completing a phase over a failing gate, or skipping one, asks for a reason), compliance packs (`release_compliance_pack`), outbound webhooks (`outbound_webhooks`) and the GitHub and GitLab integrations (`github_checks`, `gitlab`). An upgraded install keeps the values it had, so on an older install some of these can still be off until an administrator turns them on. The full list is the feature-flag reference in the repository docs (`docs/operations/feature-flags.md`). Changes can take up to about 30 seconds to reach every page.

### `defect_commander`

The one pipeline stage that mutates state beyond its own records. Enabled, deep runs create defect records. Ticket filing additionally requires Jira to be enabled.

> **Warning.** Enable this only when you want defects created automatically. Test it on one project first.

### Seed data

**Seed data** loads, resets or deletes demo data. It exists only in development builds against a development server.

## Related

- [Security and privacy](/docs/security)
- [API, CLI, SDKs and MCP](/docs/integrations)
- [Finding your way around](/docs/navigation)
