# Upgrading TestLookup

How to move an existing install to a newer version, and what each version
changes that you may have to act on. Release mechanics for maintainers are in
[RELEASING.md](RELEASING.md); every change is listed in
[CHANGELOG.md](CHANGELOG.md).

## The supported path

Upgrade one release line at a time (for example 0.1.x to 0.2.x), always to the
latest patch release of the target line.

1. **Read this file's section for every version you cross.**
2. **Back up first.** Compose: `make backup` (PostgreSQL, MongoDB and the object
   store into `backups/`; see
   [user-guide/administration.md](user-guide/administration.md)). Kubernetes:
   run the backup CronJob on demand
   ([k8s/components/backup/README.md](k8s/components/backup/README.md)).
3. **Check readiness.** Compose: `make preflight`.
4. **Upgrade.** Compose from a clone: `git pull` then `make upgrade` (it runs
   `alembic upgrade head` before restarting the application). Compose release
   images installed with `install.sh`: `export TL_INSTALLER_VERSION=vX.Y.Z` and
   rerun the installer, which replaces the image digests in
   `docker-compose.images.yml` and keeps `.env`
   ([details](docs/operations/deploy-compose.md#upgrading-a-release-install)).
   Only if you installed the release images by hand, without that file: set
   `TESTLOOKUP_VERSION=vX.Y.Z` in `.env` and run
   `docker compose -f docker-compose.release.yml up -d`. Either way the
   `db-migrate` service migrates first. Kubernetes: `scripts/deploy-k8s.sh` or the overlay
   of your choice (the migration Job runs before the rollout; see
   [docs/operations/deployment.md](docs/operations/deployment.md)). Single-node
   K3s: `./k3ssetup/deploy-k3s.sh --skip-registry --skip-models`.
5. **Verify.** `GET /health/ready` is `ok` and `GET /health/version` reports
   the new commit.

Database migrations only move forward in production. To roll back, restore the
backup taken in step 2 together with the previous version's images.

## Unreleased

### Live runs and report identities

Before updating or rolling back, pause new reports, finish active live
sessions and wait for pending live events and the dispatch outbox to drain.
Update the API, consumers and workers together. The Redis outcome sets and
the IDs used to store live results have changed. Mixing versions during a run
can double-count a test or make a link to it point to the wrong ID.

New live results use the same class and test name fingerprint as uploads.
The new .NET readers keep display names and theory arguments. When several
tests in one report share a class and name, the reader uses the suite,
example or parameter identity supplied by the format to separate them. A
partial report containing only one of those tests can still use the original
fingerprint. Send a complete report for consistent comparisons.

Existing runs keep their original IDs. Earlier live histories can stay
separate from upload histories, and an old result shared by multiple tests
cannot be split reliably. After a complete new run, compare the affected
tests with the source report and review active quarantines, assignments
and managed test links. Reapply them only to the intended tests. No database
migration rewrites these links. (#1111, #1112, #1119)

### Live counts and upload retries

For a running session, `total_tests` counts tests with results. Read
`planned_tests` for the runner's estimate when available. A changed
outcome on a rerun now retains retry evidence. Without a producer count,
the retry count is a lower bound. Earlier overwritten results cannot be
recovered. (#1135–#1137)

Pause uploads until every API replica has been updated. Each account now
uses one upload key namespace per project across the batch and file routes.
Retry on the original route with the same fields and file bytes. A receipt
issued by an older server can compare only the fields it originally kept
in its digest. Older replicas cannot check the new digest or enforce the
shared namespace. (#1140)

### Kubernetes migration pods have a separate label

The migration Job now uses `app=testlookup-migrate`. On the first upgrade,
the deploy script installs the [migration policies](k8s/base/migration-networkpolicy.yaml)
before the Job runs and relabels retained, finished migration pods so the
API autoscaler stops counting them. It keeps their logs. A deployer without
pod patch permissions can wait for those old Jobs to expire (up to seven days).

If you manage policies separately, install both policies before migrating.
For PostgreSQL on a port other than 5432, allow that port in the migration
egress policy and your overlay. See [Kubernetes migrations](docs/operations/deploy-kubernetes.md#migrations-scriptsrun-k8s-migrationssh).

### Project archives have format 5

A project archive written by this version says `schema_version: 5`. Beside what format 4 held, it carries the saved versions of test plans and strategies, baselines and test environments, and, when the export asks for them, the runs of test plans and the files attached to test cases and results. Archives of the formats 1 to 4, which 0.2.0 and earlier versions write, import as before: a project from one of them starts with no saved versions, no baselines, no test environments and no runs of its plans.

0.2.0 and older versions refuse an archive of format 5 and say which formats they read. To move a project to an install that has not been upgraded, upgrade that install first.

The notes for 0.2.0 below say that an archive does not carry plan versions, strategy versions or baselines. From this version on it does.

Migration `0321` adds the empty column `test_baselines.source_content_digest`. No row is rewritten, and the downgrade drops the column.

- **Saved versions arrive as they were written.** A plan or strategy keeps its version number and its history. Each version names the test cases of the new project. A case that was deleted in the source is still listed, with no title, as it is there.
- **A baseline's digest is written again.** The digest is taken over the ids of the test cases, and a copy has new ids. The import checks the digest against the archive first. When it matches, the baseline gets the digest of the new ids, and the page shows the digest it had before as **Digest in the source project**. When it does not match, the baseline keeps the digest it came with and the page says that its test cases no longer match, as it did in the source. The import report counts these baselines.
- **Signatures stay behind.** A signature belongs to the project it was made in. The archive says how many there were (`left_out` in `manifest.json`), and the import report has a line for them.
- **Test plan runs travel when you ask for them.** **Include test plan runs and their results** on the export card (`include_plan_runs` in the API, `--include-plan-runs` in the CLI) adds every run of the project's test plans with its test cases, results and step results. It is off by default, so an export made without it is the same as before, and a plan in the copy then reads as never run. With it, a closed run arrives closed and an open run arrives open, results keep their dates and their authors (matched by username), nobody is assigned, and each plan shows the result of its newest run. An archive without run history is limited to 50 MB; a project with very many runs can be exported with **Include run history** as well, up to 2 GB.
- **A broken archive with runs fails as a whole.** The test cases of a run, the results and the step results get their new ids computed from the ids in the archive, so the import keeps no list of them in memory. A result that names a test case of a run which the archive does not hold is refused by the database, and the import leaves nothing behind. An export never writes such an archive.
- **Attached files travel when you ask for them.** **Include files attached to test cases and results** on the export card (`include_files` in the API, `--include-files` in the CLI) adds the files attached to test cases and to their saved versions and, together with test plan runs, the files attached to results. It is off by default. The archive holds each file as it is stored, under `files/`. It may be up to 2 GB and runs with the time limits of an export with run history; the worker needs temporary disk for it as for that one. The export compares each file with the size and the SHA-256 of its row and leaves out one that cannot be read or does not match; `attached_files` in `manifest.json` says how many.
- **An import checks every attached file again.** What the archive says about a file's type is not relied on, and its scan result is not in the archive. Each file must have a type that can be attached, content that matches the type, and a size within this install's `EVIDENCE_MAX_FILE_BYTES`. When `MALWARE_SCAN_ADDRESS` is set, the scanner checks it too; when it is not, the file is stored as not scanned, like an upload. A file that fails is left out and listed in the import report, and its test case or result arrives without it. When the scanner is set and does not answer, the import stops before it writes anything. The files are written to the object store under `test-case-files/<project>/` and `test-evidence/<project>/` after all rows are in; when an import fails after that, they are removed again.
- **Still not in an archive:** the links from a result to a defect, and the files attached to results when the export has the test plan runs without the attached files. The archive says how many there were (`left_out` in `manifest.json`), and the import report has a line for each.

### Test case imports read a TestRail XML export

Migration `0322` lets `test_case_imports.format` also be `xml`. No row is rewritten. The downgrade keeps the imports of TestRail exports, with their report and **Undo**, and calls their format `csv`.

- **Restart the workers with the API.** A worker of the version before cannot read a TestRail export in the background.
- **An `.xml` file gets another answer.** The import routes used to answer `400` for every `.xml` file. They now import a TestRail export, and answer `422` with a sentence for an XML file that is not one, that cannot be read, or that has no test case.
- **The sentence of that `400` changed** for the files that still get it: "Upload a .csv, .xlsx or .feature file, a TestRail .xml export, or a .zip of feature files."
- **Update the CLI with the server.** `testlookup cases import export.xml` needs this version of the server. An older server answers the `400`.
- Nothing is installed: the reader uses `defusedxml`, which the backend already has.

### Test case imports read a Zephyr Scale XML export

No migration: `test_case_imports.format` already allows `xml`.

- **Restart the workers with the API.** A worker of the version before answers a Zephyr Scale export in the background with "This XML file is not a TestRail export of test cases…".
- **Two sentences changed**, for a client that compares them. The `400` for a file of no kind that is read: "Upload a .csv, .xlsx or .feature file, an .xml export of TestRail or Zephyr Scale, or a .zip of feature files." The `422` for an XML file that is no export the import reads: "This XML file is not an export of test cases that the import reads. Of XML files, it reads the ones that Export to XML writes in TestRail and in Zephyr Scale."
- **An `.xml` file whose outermost element is `<project>` is no longer refused at its first bytes** by the background route (`POST /api/v1/test-management/case-imports`), because a Zephyr Scale export starts that way. A Maven project that names no namespace is therefore stored, and its check ends as `failed` with the `422` sentence above; the stored file is removed with the failed check. The direct route answers the `422` as before.
- **`mapping_report` has a new key, `tool`**, for an import of a tool's export: `TestRail` or `Zephyr Scale`. It is absent for every other file and in the stored report of an import made before this version; the page then says "Each case of the export is one row…" without a tool's name.
- **Update the CLI with the server.** `testlookup cases import` against an older server gets the refusal for a Zephyr Scale export. A newer CLI with an older server prints no line about the tool.
- Nothing is installed: the reader uses `defusedxml` and Python's own HTML parser.

### Test case imports read Xray's tests and a qTest workbook

No migration, and nothing is installed.

- **Restart the workers with the API.** A worker of the version before answers Jira's XML export in the background with "This XML file is not an export of test cases that the import reads…", and reads a qTest workbook as a spreadsheet, which ends with "The first row must name the columns, and one of them must be Title."
- **A workbook that qTest wrote is now read as qTest's.** Until now it was a spreadsheet like any other: its first sheet, a test case for each row, so with a mapping of `Name` to **Title** the first row of a case was a test case without its steps, and every further step row was a row without a title. Now every sheet is read, the step rows of a case become its steps, the `Id` is kept as the external reference (`qtest:TC-7`) and the module of a sheet becomes the folder. A workbook is taken for qTest's when its first sheet has a `Name` column and no `Title` column, and a step column, sheets named `MD-<number> <name>`, or IDs like `TC-7`. A saved mapping still applies to the columns it names; a name that is no longer a column (`Test Step Description`, for example, which is now part of `Test Steps`) is ignored. Cases that an earlier version imported from such a workbook have no external reference: importing the workbook again adds its cases beside them. [Undo the earlier import](user-guide/test-management.md#undoing-an-import) first, or delete those cases.
- **A workbook is read by the cells it holds.** A sheet can state its own size, and the import used to believe it. A stated size that was too small dropped the cells outside it without a word: they are imported now. A stated size that was far too large made a small file slow to read: it costs nothing now. A workbook whose cells really lie far below or beside its rows, more than twice the import's limit of rows as full rows (65,536,000 cells on the direct route), answers `422` "The workbook has far more cells than its test cases fill: some are a long way below or beside them. Delete the unused rows and columns, save the workbook and upload it again."
- **An `.xls` file gets its own sentence.** Still `400`, now "An .xls workbook is not read. Open it in a spreadsheet program, save it as an Excel workbook (.xlsx) and upload that file."
- **A `.zip` with a spreadsheet or an export in it and no feature file** still answers `422`, now with "The .zip file has no .feature file. To import the spreadsheet or the export that is in it, unzip it and upload that file." qTest downloads its export as a `.zip`.
- **Two sentences changed**, for a client that compares them. The `400` for a file of no kind that is read: "Upload a .csv, .xlsx or .feature file, an .xml export of TestRail, Zephyr Scale or Xray, or a .zip of feature files." The `422` for an XML file that is no export the import reads: "This XML file is not an export of test cases that the import reads. Of XML files, it reads the ones that Export to XML writes in TestRail and in Zephyr Scale, and the one that Jira's XML export writes of Xray's tests."
- **An `.xml` file whose outermost element is `<rss>` is no longer refused at its first bytes** by the background route (`POST /api/v1/test-management/case-imports`), because Jira's export starts that way. A news feed that names no namespace is therefore stored, and its check ends as `failed` with the `422` sentence above; the stored file is removed with the failed check. The direct route answers the `422` as before.
- **`mapping_report.tool` has new values**: `Xray`, `Zephyr Squad` or `Jira` for Jira's XML export, and `qTest` for a qTest workbook, whose `format` is `xlsx`. A row of a qTest import has `source_file` with its sheet and row (`MD-2 Homepage, row 5`) and no `source_line`; until now only a row of a `.zip` of feature files had `source_file`.
- **The Import page's line under the file chooser changed**: "CSV (UTF-8), Excel (a qTest export too) or an XML export of TestRail, Zephyr Scale or Xray, up to 50 MB and 50,000 rows, or Gherkin feature files: …".
- **Update the CLI with the server.** An older CLI imports both files and prints the server's lines; its help does not name them.

### A key limited to one project can export that project's version history

Nothing to migrate. `GET /api/v1/test-management/cases/history/export` and `POST /api/v1/test-management/case-exports/history` used to answer `403` to every API key bound to one project. They now serve such a key for its own project, when its owner is a QA lead, by the role of the account and in that project (or is an administrator), and the key has no scope list or holds `project:admin`.

- **A pipeline key that should not read the version history** needs a scope list without `project:admin`, for example `project:read`. Such a key is refused as before.
- The key is refused every other project (`403`), and each download is recorded in the settings audit log under the key's owner.

### Defaults, names and addresses that changed (issues 981 to 1000)

Nothing here needs a migration. Each item is a default or a name that a script, a bookmark or an assistant's configuration may rely on.

- **The MCP server lists 24 tools by default.** It listed every tool (91). The 24 are the read-only `core` set. To keep what you had, set `TESTLOOKUP_MCP_TOOLSETS=all` on the MCP server; to add one set, name it (`triage`, `test-management`, `admin`; `core` is always loaded). Docker Compose and the Kubernetes base manifest pass the variable through. A call to a tool that is not loaded is answered with its set and the exact setting.
- **The MCP tool `create_defect` is now `preview_defect`.** It never filed anything, and it has no `dry_run` argument. A prompt or an allow-list that names `create_defect` has to name `preview_defect`.
- **An assistant's change has two time limits.** A person has 5 minutes to approve, and the assistant then has 10 minutes from the approval to make the change. One 5-minute limit covered both before.
- **CLI: an unknown `--output` value exits 2.** Most commands used to print something and exit 0. A file to write is `--out-file`; `--format` as the output format, `-o <file>` and `reports pdf --out` still work and print one note on standard error.
- **CLI: an upload in CI sends the branch and the commit.** When `--branch` or `--commit` is absent, `upload` reads `TESTLOOKUP_BRANCH` / `TESTLOOKUP_COMMIT`, then the CI system's own variables, then git. A project with pull-request checks or comments configured can therefore start to receive them. `--no-commit-range` stops the git lookups.
- **Web: the selected project and time window are in the address** (`?project=<id>`, `?window=<days>`), beside `?release=`. Old links open as before, in the reader's own stored project and window. A script or a test that compares a whole address after choosing a project has to allow for the two parameters.
- **Web: page names.** The sidebar item **Release gate** is **Run gate** (the address `/release-gate` is unchanged), and about 36 pages have the title of the menu item that leads to them (**Home**, **Runs**, **Failures**, **Root cause**, **Test cases**, **Admin** and others). The browser tab titles follow. A test or a script that finds a page by its heading or tab title has to use the new name.
- **API: the sentences of shared refusals changed, and an unexpected error answers JSON** (issue 983). A role that is too low reads "This needs the QA Lead role or higher. Ask an administrator to change your role." where it read "Requires at least QA_LEAD role", and a refusal that carried only its status phrase ("Forbidden", "Not Found", "Not authenticated") is one plain sentence per status. A `500` answers `{"detail": "<sentence>", "request_id": "<id>"}` where it answered the plain text `Internal Server Error`. Status codes, headers and the `X-Request-ID` header are unchanged, and SCIM answers are unchanged. A script that compares these sentences, or reads the body of a 500 as text, has to change.
- **API: the library health tag uses the bands of every other health score** (issue 992). The `tag` of the test library health answer is `Healthy` from 66, `At risk` from 33 and `Blocked` below. It was `Healthy` from 85, `Needs attention` from 70 and `At risk` below, so `Needs attention` is no longer sent and `At risk` now names the middle band.
- **Web: Pipeline runs is in the sidebar** (issue 991), as a tab of **Ask AI**, or as its own item where Ask AI cannot run. It was under **Admin → AI**. The address `/agents` is unchanged.

### Sentences and stored texts that changed (issue 1075)

- **API key and scope refusals.** Clients that compare the whole `detail` of a 401 for an API key, of a scope 403, or of a role refusal must compare the new text or, better, the status code. The three key refusals keep their opening words, so a prefix match on "Invalid API key", "API key is inactive" or "API key has expired" still works. The `blocked_reason` of a test case's switched-off action changed from "Requires QA_LEAD or ADMIN" and "Insufficient permissions" to "Needs the QA Lead role or higher in this project" and "Your role in this project does not allow this action".
- **Run comparison sentences.** The sentences in `diff.provenance.note`, `narrative.executive_summary` and `ai_changes` (run AI history diff, AI compare, run compare report) name engines, verdicts and categories by their labels ("Rules-Based", "No-Go", "Product bug") for comparisons made after the upgrade. A script that reads a stored value out of those sentences should read the structured fields beside them (`provenance.engine`, `verdict.from` and `verdict.to`, each test's `category`), which are unchanged. Reports stored before the upgrade keep their text.
- **Migration `0324`** rewrites three stored texts and no data: the descriptions of the feature flags `suite_membership_legacy_writes` and `agent_principals`, and the hint of the audit protection's refusal, now "An administrator can turn the protection off under Admin > Security & access > Audit dashboard." A description an administrator changed is kept. If a script matches the old hint text ("Settings > Audit"), update it.
- **CLI tables.** Scripts that parse the table output of `testlookup ai-history` or `compare-ai` should read `-o json`, where the engine keys are unchanged.

### Smaller changes to check

- **Migration `0325`** adds the empty column `dismissed_at` to the table of follow-up work. No row is rewritten, and the downgrade drops the column.
- **Migration `0326`** fills gaps in the test history of completed live runs using the original result dates. Flaky counts may change. Where a suite named `Default Suite (project name)` prevented the creation of a default, the migration makes it the default and links previously unlinked live results without a suite to the library. The regular assignment job can then assign outstanding failures. Existing defaults and assignments stay in place. Downgrading keeps these repairs.
- **Alerts for old failures end when you dismiss the failure.** A dead letter or failed follow-up work from before the upgrade keeps its alert until an administrator retries it or dismisses it with a reason: `POST /api/v1/admin/dlq/{entry_id}/dismiss`, `POST /api/v1/admin/maintenance/outbox/dismiss`. The web UI has no button for it.
- **`POST /ws/events/{run_id}` refuses what it does not know.** A client that sends another event type or status, or a `test_result` without a status, now gets 422 where it got 202 and lost the result.
- **Audit records are kept 2,557 days by default** (2,555 before), as compliance packs are. A number you saved yourself does not change.
- **`GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` and `QUARANTINE_APPROVER_MUST_DIFFER` now cover defects.** If either is on, an API key can no longer approve or reject a defect, or the person who raised a defect can no longer approve it. Defects raised before the upgrade have no recorded person.
- **Defects without a severity have no P-level.** `priority` in `GET /api/v1/analytics/defects` is now null for them, and the P0 and P1 counts of the defect trend fall by the number of such defects. Until now the level was guessed from the AI's category and confidence. The release gate did not use the guess and does not change. Set a level under **Defect actions → Change severity**.
- **Finished backup and restore Jobs are removed after three days** on Kubernetes. Read their logs before then.

### Kubernetes: the API asks for more memory

Each API pod now requests 1600Mi (512Mi before) with a limit of 3Gi (2Gi before). That is what four idle API processes use; with the old request a node was filled with pods that did not fit. Check that your nodes have the room, or patch the value in your overlay together with `workers` in `backend/gunicorn_conf.py`. The autoscalers now follow CPU only, so an idle install goes down to its lowest replica count. Disruption budgets use `maxUnavailable: 1`; with one replica, a node drain now takes that pod down while its replacement starts.

## 0.2.0

0.2.0 is a minor release and contains breaking changes. Take a backup and read
this whole section before you upgrade from 0.1.1.

The migration step applies `0283` through `0320`. Database migrations only move
forward in production: to go back, restore the backup together with the 0.1.1
images. An install that has test plans from 0.1.1 can try the upgrade on a copy
first with `make rehearse-upgrade`
([upgrade test management](docs/operations/upgrade-test-management.md)).

Most new features are behind a flag that is on for a new install and off after
an upgrade. Nothing in this list turns itself on when you upgrade.

### Requirement links containing backslashes (exploratory QA C2)

CSV/XLSX exports now mark requirement cells needing backslash escaping with `testlookup-requirements-v2:`. Import those files with this version or newer; old importers do not understand the marker. Unmarked files retain their legacy decoding. For old exports with ambiguous trailing backslashes, re-export the stored cases instead of guessing the original link boundaries. No database migration is required.

### Summary report flaky percentage

The Summary report response still includes the required `flaky_rate_pct` field,
but its value is now `null` to mean unavailable. The history-based flaky count
and the selected report window have different populations, so their ratio was
not a valid percentage. External API consumers and generated clients must accept
`null` and show an unavailable value rather than treating it as zero. Regenerate
clients from the updated OpenAPI schema or update their nullable field type.
`flaky_test_count` remains available. No database migration is required.

### Deployment scripts and manifests

Changes to the deployment scripts and manifests. No application behaviour
changes.

- **Generic Kubernetes and OpenShift overlays.** `make k8s-deploy-dev`,
  `-staging`, `-prod` and `-openshift` now run `scripts/deploy-k8s.sh`. They
  need `testlookup-secrets` in the namespace first, refuse an overlay that still
  names example hosts, wait for every rollout and create the first admin when
  there is none. The database must be reachable before the first deploy, because
  the migration always runs before the apply.
- **`dev` and `staging` overlays** pin the release tag. To follow `main`, pass
  `IMAGE_TAG=<commit sha>`. Their example hosts changed; set yours again if you
  patched the old names.
- **`scripts/deploy-k8s.sh --namespace`** now moves the workloads too. An
  install that was made with this flag has its workloads in the overlay's own
  namespace: leave the flag out to keep updating them there.
- **AWS reference Terraform.** The default Kubernetes version is 1.36. EKS
  upgrades one minor version at a time, so set `cluster_version` to the version
  your cluster runs before the next plan, then raise it in steps. The plan also
  adds an IAM role for the EBS CSI driver.
- **OpenShift with one Artifactory.** The script refuses a `NAMESPACE` other
  than `testlookup` (the overlay deploys there only), and exits non-zero when a
  Deployment, the buckets or the admin is not ready. An environment variable now
  wins over `artifactory.env` even when it is empty. A certificate named in
  `ROUTE_TLS_CERT` and `ROUTE_TLS_KEY` is now put on the Routes, which never
  worked before: check both files before the next run, or empty both settings.
  The script stops when only one is set or a file is missing.
- **`make upgrade TAG=...`** refuses an install whose images are pinned by
  digest, as `install.sh` makes them. It used to report success and change
  nothing. Rerun the installer instead.

### Access follows the role someone has in the project now

Some reads and keys looked at an account's role on the instance alone, or at
the role it had earlier. Nothing has to be set. Check these before you upgrade:

- **CI keys.** An API key stops sending live results, with 403, once its owner
  is below `QA_ENGINEER` on the instance or in the project. A session that is
  open during the upgrade keeps the old rules until it ends.
- **Keys bound to a project** get 404 for bulk analyses and AI tasks of other
  projects, also those their owner started. Use a key of that project, or one
  bound to none.
- **QA leads** read a project's export, its team's failures and its settings
  changes only where they are `QA_LEAD` in the project too. Give the role to
  those who relied on the instance role, under **Members & access**.
- **Every other read that asks for a role** asks for it in the project too, as
  changes have done since [0.1.1](#project-roles-decide-writes-together-with-the-instance-role).
  `QA_LEAD` in the project: agent actions and defects awaiting approval, the
  audit events and metrics of a project, the audit log and case history exports,
  integration check history, search usage, tier comparisons, shadow pairs and
  reviewer quality. `QA_ENGINEER` in the project: a stored analysis, triage
  evidence, the analysis report download and the Jira project list. Anyone lower
  gets 403 from the API, and the pages leave these parts out or say whom they are
  for. A list over several projects answers with those where the role is held. The
  query under the link lists the members whose project role is lower.

### Evidence bundles wait for the report review

`GET /api/v1/runs/{run_id}/evidence-bundle` follows the same rule as the run's
PDF. Where the review gate is enforced, it answers 409 instead of the file while
the run's AI report awaits review. Accept the report first, or pass
`include_unreviewed=true` as a QA lead or an administrator: the bundle is then
marked as a draft, and the download is audited. Installs that do not enforce
the gate are not affected.

### Direct exports of test cases have a size limit, and larger ones run on a worker

Migration `0283` adds the table `test_case_export_jobs`. It changes no existing table, and its downgrade drops the table together with the list of exports people have run (the files themselves expire on their own).

`GET /api/v1/test-management/cases/export/excel` and `GET /api/v1/test-management/cases/export/v2` now refuse a selection of more than 10,000 cases with `422` and `{"code": "export_too_large", "message", "limit"}`. They had no limit. The **Test cases** page and `testlookup cases export` (from this version of the CLI) continue with a background export on their own. A script that calls either route for a larger project must narrow its filters, or start a background export with `POST /api/v1/test-management/case-exports/cases` and fetch the file from `GET /api/v1/test-management/case-exports/{job_id}/download` once the job reads `succeeded`. An older CLI prints the refusal and exits `2`.

Background exports need three things that a default install already has:

- **Workers on the same version as the API.** The API queues the task `app.worker.tasks.export_test_cases_job` on the `default` queue. Deploy the workers with the API or before it. A job queued for a worker that does not know the task yet is sent again by the janitor after ten minutes, at most three times, and then fails with "The export was interrupted before it finished. Start it again."
- **Celery beat.** The schedule gains `sweep-test-case-export-jobs`, hourly at minute 5. It removes expired files, fails a job whose worker stopped and sends a lost job again. Without beat, files are not removed after their 24 hours.
- **The object store.** Files are written to the compliance bucket under `test-management-exports/<project id>/` and kept for 24 hours. A job fails with "The export could not be stored" when the bucket cannot be written; the direct exports do not use the object store and are not affected.

### Test plans keep a history, and new plan items are pinned to a case version

Migration `0284` adds the table `test_plan_versions` and two columns: `test_plans.version` (every existing plan reads 1) and `test_plan_items.pinned_case_version` (empty on every existing item). Both columns are added with a default or as nullable, so the migration rewrites no row. Its downgrade drops the table and the two columns, and with them the history and the pins; plans, their items and their results stay.

What changes for an existing install:

- **Existing plans and items keep working as they did.** An item from before the upgrade has no pinned version and follows its case, as before. Its **Pinned to** cell reads `follows the case` and offers **Pin to vN**. Nothing pins it on its own.
- **Items added from now on are pinned** to the case's version at that moment, whether added by hand, by **Link Suite** or by **AI Create Plan**. Editing the case afterwards does not change what the plan is pinned to; **Update to latest** does, and is recorded in the plan's history and the audit trail.
- **A plan's history starts at its next change.** A plan from before the upgrade has no version row. Just before its first change after the upgrade, the plan as it stands is written as its first version (`baseline`, with no author), and the change as the next. Reading a plan or recording a result never writes a version, so `GET …/plans/{id}/history` answers an empty list until then.
- **A new item goes after the last one.** `POST /api/v1/test-management/plans/{id}/items` without `order_index` used to store position 0 for every item. Items already stored keep their position; the list is ordered by position, then by when the item was added, so plans whose items all sit at position 0 now list them in the order they were added.
- **`PATCH /api/v1/test-management/plans/{id}` takes `expected_version`.** A client that sends it gets `409` with `{current_version, expected_version, message}` when the plan changed since it was read. A client that does not send it is served as before. The page sends it.
- **Workers before the API.** The AI plan task now writes the plan's first version and pins its items. A plan created by an older worker after the API upgrade has unpinned items and gets its first version at its next change, which is correct but not what the new page describes.

To give every existing plan its first version now, instead of at its next change, an instance administrator can run the backfill. It is optional: nothing waits on it.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$TESTLOOKUP_URL/api/v1/admin/maintenance/backfill-test-plan-baselines"
```

That is a dry run (the default): it answers how many plans have no history and queues nothing. Add `?dry_run=false` to queue the task `app.worker.tasks.backfill_test_plan_baselines` on the `default` queue. It writes one `baseline` version per plan in batches of 500, skips a plan someone is changing at that moment, and can be stopped and run again: a plan with a version is never selected twice. The counter `testlookup_test_plan_baselines_backfilled_total` counts the versions written, and the trigger is recorded in the settings audit log. The backfill does not pin existing items.

A project archive (export and import of a project) carries each item's pinned version. It does not carry plan versions: an imported plan starts at version 1 with no history, like a plan from before the upgrade.

### Test strategies keep a history, and case versions record their requirement links

Migration `0285` adds the table `test_strategy_versions` and four columns: `test_strategies.version` (every existing strategy reads 1), `test_strategies.approved_version`, `test_case_versions.requirement_links` and `test_case_versions.label` (all three empty on existing rows). The columns have a default or are nullable, so the migration rewrites no row. Its downgrade drops the table and the columns, and with them the strategy history, the approval's version, and the links and labels recorded on case versions; strategies, cases and their versions stay.

What changes for an existing install:

- **A strategy's version is a number.** The text that used to be called its version (`version_label`, for example `1.0`) stays as a display name and is shown as **Label**.
- **A strategy's history starts at its next change.** Just before the first change after the upgrade, the strategy as it stands is written as its first version (`baseline`, with no author), and the change as the next.
- **Approvals from before the upgrade have no record.** Who approved a strategy and when was never stored. A strategy that already reads `approved` keeps its status, and the page and the exports say that the approval was not recorded. To record one, a QA lead sets the status to another value and back to **Approved**.
- **The Word and PDF exports of a strategy have a different second line** and one more: `Version: 4 (1.0) | Status: approved`, then `Approval: …`. A script that reads the old `Version: 1.0` text needs an update.
- **Case versions from before the upgrade record no requirement links.** They answer `requirement_links: null` ("not recorded", which is not the same as an empty list), and the **History** tab does not compare them. Links are recorded from each case's next save; there is no backfill, because the links a case had at an older version are not known.
- **The version history file has two more columns**, **Label** and **Requirements**, after **Status**.
- **`PUT /api/v1/test-management/strategies/{id}` takes `expected_version`.** A client that sends it gets `409` with `{current_version, expected_version, message}` when the strategy changed since it was read. A client that does not send it is served as before.
- **Workers before the API.** A strategy generated by an older worker after the API upgrade gets its first version at its next change, and a case saved by one records no links for that version.

To give every existing strategy its first version now, an instance administrator can run the backfill. It is optional, like the one for plans, and works the same way: a dry run by default, `?dry_run=false` to queue the task `app.worker.tasks.backfill_test_strategy_baselines`, batches of 500, safe to stop and run again. The counter is `testlookup_test_strategy_baselines_backfilled_total`.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$TESTLOOKUP_URL/api/v1/admin/maintenance/backfill-test-strategy-baselines"
```

A project archive does not carry strategy versions: an imported strategy starts at version 1 with no history. Who approved it and when are carried, as before; which version was approved is not. Archives written before the upgrade import as before.

### Baselines of test cases are off until you turn them on

Migration `0286` adds the tables `test_baselines` and `test_baseline_items` and the feature flag `test_baselines`. It changes no existing table. Its downgrade drops the two tables, and with them every baseline; test cases and their versions stay.

- **The flag is off on an upgraded install.** Turn it on in **Settings › Feature flags**, for every project or for chosen ones. A new install has it on. While it is off, the page does not offer **Baselines** and the routes answer `404`; baselines made before it was turned off are kept.
- **A test case from before version history gets its first version when a baseline first freezes it.** That version has the change type `baseline` and holds the case as it stands. It is written once per case, and the case itself does not change.
- **Resetting a project deletes its baselines.** The full reset names `test_baselines` in its list. A project archive does not carry baselines: an imported project starts with none.

### Test plan runs are off until you turn them on, and older results are kept

Migration `0287` adds the tables `test_plan_runs`, `test_plan_run_items`, `test_plan_run_results`, `test_plan_run_step_results` and `data_backfills`, and the feature flag `test_plan_runs`. It changes no existing table and rewrites no row. Its downgrade drops the five tables, and with them every run, every step result and every result but the newest of each plan item; plans, their items and the newest results stay.

- **The flag is off on an upgraded install.** Turn it on in **Settings › Feature flags**, for every project or for chosen ones. A new install has it on. While it is off, an open plan does not offer **Runs** and the run routes answer `404`; a plan looks and works as before.
- **Results go to both places, with the flag on or off.** A result recorded on a plan is written to the plan item, as before, and to the plan's newest run. A plan without a run gets one at its first result (`Run 1`). Turning the flag on or off later therefore loses nothing.
- **A plan now shows its newest run.** Starting a run sets the plan's items back to "not run" and its counts to zero; the earlier run keeps its results. This happens only when somebody starts a run.
- **A closed run refuses results.** With the flag on, `PATCH /api/v1/test-management/plans/{id}/items/{item}/execute` answers `409` when the plan's newest run is closed. A script that records results on a plan has to expect that, or somebody starts a new run first. With the flag off there is nobody to reopen a run, so the result reopens it and the audit trail says why.
- **The plan's Results file has a row per result.** With the flag on and at least one run, `GET …/plans/{id}/export/xlsx` and `…/csv` write one row per result of every run, and one for each test case of a run that has no result. The columns keep their places; **Run**, **Run Number**, **Run State**, **Release**, **Build**, **Environment**, **Assigned To**, **Result Number** and **Step Results** come after them. With the flag off the file is unchanged.
- **Results recorded before the upgrade** stay on the plan item, where only the newest is visible, and in the audit trail, which has them all. They are brought into a run named `Imported results` the next time somebody records a result, starts a run or removes a test case from that plan. To bring them in for every plan now, an instance administrator can run the backfill. It is optional.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$TESTLOOKUP_URL/api/v1/admin/maintenance/backfill-test-plan-runs"
```

That is a dry run (the default): it answers how many plans have results to bring in (`plans_to_import`) and how many recorded results the audit trail holds for them (`audited_results`), and changes nothing. Add `?dry_run=false` to queue the task `app.worker.tasks.backfill_test_plan_runs` on the `default` queue. It imports one plan per transaction, goes on by itself until none is left, and can be stopped and run again: a result is imported once. It does not change a plan, its items or its counts. The counter is `testlookup_test_plan_run_results_imported_total`. A result the audit trail no longer holds is taken from the plan item, so for such a plan only the newest result of a test case is known; the report counts those (`latest_only`) and names the plans.

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" "$TESTLOOKUP_URL/api/v1/admin/maintenance/data-backfills?name=test_plan_runs"
```

Every night at 04:40 UTC the task `app.worker.tasks.check_test_management_data` compares each plan with its newest run and stores the answer, which the same route shows with `?name=test_plan_run_parity`. `drift: 0` means that both agree. It compares the histories and the requirements too ([Bring in the older test management data](#bring-in-the-older-test-management-data)).

**`PATCH /api/v1/test-management/plans/{id}/items/{item}/execute` is deprecated.** It works as before in this version. A later version takes the results off the plan items and this route with them. Move scripts to `POST /api/v1/test-management/plan-runs/{run}/items/{run item}/results`, which needs the flag `test_plan_runs`.

**Workers and the API** can be upgraded in either order. **To go back,** turn the flag off: the plan keeps the results of its newest run. A project archive does not carry runs: it carries each plan item with its newest result, as before, and the copy's first run is made from them.

### The MCP server cuts results over 50,000 characters

A tool result or resource of the MCP server now holds at most 50,000 characters. A longer one is cut and says what is missing and how to ask for less. No client setting changes. A script that calls the MCP server and needs long results whole can set `TESTLOOKUP_MCP_MAX_RESULT_CHARS` higher, or to `0` for no limit as before; the REST API has never had this limit and has none now. Any other value under `10000` stops the MCP server at start.

### Uploaded archives must be packed with Deflate

A report archive sent to the upload API and a project archive given to the project import are refused when one of their entries is packed with bzip2, LZMA or Zstandard: the upload fails with the code `unsupported_compression`, the import with `unsafe_archive`. On Python 3.14.7 and older, one piece of an entry packed that way unpacks all of the entry, so a small upload could take gigabytes of memory. From 3.14.8 a piece is bounded, and the shipped image has 3.14.10, so this guards a server that runs an older Python and keeps the limit from depending on that. `zip`, 7-Zip, Python's `zipfile` and this server's own exports write Deflate (or store an entry unpacked) unless asked otherwise, so nothing changes for them. A job that asks its tool for another method (`zip -Z bzip2`, `7z a -tzip -mm=LZMA`) has to drop that option. No setting brings the old behaviour back.

### Assistants can sign in with OAuth, once you turn it on

Migration `0288` adds four tables (`oauth_clients`, `oauth_grants`, `oauth_authorization_codes`, `oauth_tokens`) and changes no other. OAuth sign-in is off by default, and nothing about access tokens or API keys changes, whether it is on or off.

The shipped web server and ingresses send one more path to the API: `/.well-known/oauth-authorization-server` on the web address. If you run your own proxy with a list of paths, add it there before you turn OAuth on. The API answers it with `404` until then. [Sign in with OAuth](user-guide/assistant-connectors.md#sign-in-with-oauth) has the steps.

### Pull request drafts are opt-in

After OAuth sign-in (`0288`), migrations `0289` through `0305` add pull request
drafting, review and evidence storage. Back up PostgreSQL before migrating.
Apply the migrations and update the workers and API before enabling
`pr_test_drafts` for a project. See [Draft tests from pull requests and merge requests](user-guide/pull-request-drafts.md)
for repository access, model pricing and project consent.

### Check the schema if you tested an unpublished branch

Some drafts used `0287` or `0288` for change snapshots, and others used
`0288` for run assignments or project-bound assistant grants. Check the
tables as well as `alembic current` before upgrading a draft database.

- At `0287`, test plan runs exist. Change snapshots start at `0289`.
- At `0288`, all four native OAuth tables listed above must exist.
  Neither `test_environments` (`0306`) nor `assistant_identity_link` (`0307`)
  belongs at that revision.

If the schema disagrees, stop and back up the database. Restore the pre-branch
backup or rebuild a disposable database. Do not stamp a different revision
or edit `alembic_version`. Either action can skip migrations.

### Six unused assistant tables come and go

Migration `0307` made six tables (`assistant_*`) and triggers for a second way to sign assistants in, which nothing ever used. Migration `0315` drops them. Assistants keep signing in through the four `oauth_*` tables of `0288`; no connection ends, and there is nothing to set.

- **From 0.1.1 or earlier** you never had them. One upgrade makes and drops them.
- **An install that follows `main`** loses the empty tables, and the triggers on `users`, `projects`, `project_members`, `sso_configurations`, `federated_identities`, `settings_audit_log` and `auth_token_revocations`. Each is dropped in a short transaction of its own. Until the last old API and worker process has stopped, erasing a person's data or exporting it can fail, because the old code still looks for the tables; start it again afterwards.
- **If the upgrade stops with "these tables hold rows"**, somebody ran the design's test lab against that database. Nothing was dropped. Copy what you want to keep, drop the tables yourself (`DROP TABLE … CASCADE`) and upgrade again.

The downgrade makes the tables and triggers again, empty. Downgrading below `0288` drops all four `oauth_*` tables, and with them every connection.

### Test plan runs can be assigned, and can count for a release

Migration `0306` adds the table `test_environments`, three columns to `test_plan_runs` (`environment_id`, `environment_name`, `matrix_id`) and three to `test_plan_run_items` (`assigned_to_id`, `assigned_by_id`, `assigned_at`). All six are empty for the rows that exist, so no row is rewritten, and the three indexes are built without blocking writes. Its downgrade drops the table, the columns and with them every environment and assignment; runs and results stay. It has no flag of its own: `test_plan_runs` covers it.

- **An assigned test case is no longer open to every tester.** When a QA lead assigns a test case of a run to a person, another tester who records its result gets `403` with the person's name, in the run and with `PATCH …/plans/{id}/items/{item}/execute`. A script that records results as a tester has to use the assigned person's account, or an account with the QA engineer role. Test cases that nobody was assigned to are as before, and nothing is assigned until a QA lead does it.
- **No release verdict changes.** Test plan runs are shown on a release's gate and count only once an administrator publishes a policy with **Test plan runs block the release** (`"manual_runs": {"blocking": true}`).
- **Removing a member unassigns their test cases** in open runs of that project.

### Test plan results can have files and defects

Migration `0308` adds the tables `test_plan_run_evidence` and `test_plan_run_result_defects` and changes no other. Its downgrade drops both: the defects stay, and the attached files stay in the object store under `test-evidence/`. It has no flag of its own: `test_plan_runs` covers it.

- **Attached files are in the object store**, in the bucket the test results use, under `test-evidence/<project id>/`. Include that folder in your backups. A project archive does not carry them.
- **Files are not checked for malware until you set up a scanner.** Set `MALWARE_SCAN_ADDRESS` to the `host:port` of a ClamAV daemon (`clamd`) that the API can reach. From then on every file is checked before it is stored, and while the scanner does not answer no file can be attached. Set the daemon's `StreamMaxLength` to at least `EVIDENCE_MAX_FILE_BYTES` (25 MiB by default); a larger file is otherwise refused.
- **If your proxy limits request bodies per path,** let `POST /api/v1/test-management/plan-runs/{id}/results/{id}/files` take `EVIDENCE_MAX_FILE_BYTES`. The shipped web server lets 55 MiB through on every API path.
- **A tester can raise a defect,** which always waits for a QA lead in **Inbox › Approvals**. Until now only a QA engineer or a role above could create one.
- **A new nightly task,** `app.worker.tasks.sweep_test_evidence` at 04:50 UTC, removes stored files that no result has any more. Restart the workers and Celery beat with the API so that it runs.

### Electronic signatures are off until a project requires them

Migration `0309` adds the table `test_signatures` and the column `projects.require_electronic_signatures`, `false` for every project. Nothing asks for a signature until a QA lead turns the setting on for a project. The downgrade drops both, and with them every signature.

- **Before you turn it on,** check who approves tests in that project. A person needs a password in TestLookup or an authenticator app on their TestLookup account. Someone who only signs in through an identity provider has neither until they set one up.
- **Scripts that approve or reject test cases, approve strategies, create baselines or close test plan runs** with an API key get `403` in a project that requires signatures. An API key cannot sign.
- **`AUDIT_SEAL_ENABLED`** also seals `test_signatures` from now on, and a retention policy that deletes old audit records deletes signatures of the same age.

### Requirements have records of their own

Migration `0310` adds the table `requirements`, the column `test_case_requirement_links.requirement_id` with an index that is built without blocking writes, the column `test_baseline_items.requirement_links`, and three columns on `projects` for the look-up in a tracker. All of the new columns are empty for the rows that exist, so no row is rewritten. Its downgrade drops them, and with them every title, description and link of a requirement; the keys on test cases stay. It has no flag of its own: `test_case_requirement_traceability` covers it, which is off on an upgraded install until you turn it on. The results in the matrix need `test_plan_runs` as well.

- **No count changes.** The keys on test cases stay the source of the coverage numbers. The card in **Insights** now says **Requirements covered**, because it counts links; **Verified** is used for what closed test plan runs say.
- **Keys from before the upgrade have no record yet.** They are listed and counted as before. A key gets its record when somebody links it again or adds it. To give all of them one now, an instance administrator can run the backfill. It is optional.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$TESTLOOKUP_URL/api/v1/admin/maintenance/backfill-requirements"
```

That is a dry run (the default): it answers how many links there are (`links`) and how many have no record (`without_record`), and changes nothing. Add `?dry_run=false` to queue the task `app.worker.tasks.backfill_requirements` on the `default` queue. It makes one record per key and project, with the title of the oldest link (which is then the title that the page and the export show for that key), 500 links per transaction, and can be stopped and run again. The counter is `testlookup_requirement_links_backfilled_total`.

- **Nothing is looked up in a tracker until somebody chooses one** for a project, under **Test Management › More › Requirements**. From then on the workers read issues from Jira, GitHub or GitLab over the project's existing connection, hourly at minute 25, by the task `app.worker.tasks.look_up_requirements`. Restart the workers and Celery beat with the API so that it runs. In offline mode it contacts nothing.
- **Baselines store their requirement links from now on.** For a baseline from before the upgrade the links are read from the frozen case versions; the page says when a version recorded none.
- **A project archive carries the requirements.** An archive written before the upgrade imports as before, with its links and without records. Where a project's keys are looked up is not carried.
- **Resetting a project deletes its requirements.** The full reset names `requirements` in its list.

### Test cases can be kept in folders

Migration `0311` adds the table `test_case_folders` and five empty columns: `managed_test_cases.folder_id`, `cloned_from_id` and `cloned_from_version`, `test_case_versions.folder_id` and `test_plans.cloned_from_id`. No row is rewritten, and the three indexes on existing tables are built without blocking writes. Its downgrade drops the table and the columns, and with them the folders, which case was in which, and what a clone was made from; cases and plans stay.

- **Folders are off on an upgraded install.** The flag `test_case_folders` is on for a new install and off for an upgraded one. Turn it on for the instance or for some projects in **Settings › Feature flags**, or with `PATCH /api/v1/feature-flags/test_case_folders` (`{"enabled_global": true}`).
- **No folder exists after the upgrade**, and suites do not change. Folders can be made from the suites or the feature areas a project's cases have, one project at a time: **Test Cases › Folders › Create from suites** (`QA_ENGINEER`), which shows what it will do first. The same over the API, as a dry run:

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"project_id": "<project id>", "source": "suite"}' "$TESTLOOKUP_URL/api/v1/test-management/folders/set-up"
```

Add `"dry_run": false` to the body to make them. Only cases that are in no folder are moved.

- **Files change only where folders are on.** The exports **Excel, all fields**, **CSV, all fields** and **JSON** then end with the folder's path. The plain **Excel** workbook keeps its columns.
- **A project archive carries the folders.** An archive written before the upgrade imports as before. A full project reset deletes the folders with the cases.
- **Clone** on a test case and on a test plan is available to testers at once; it has no flag.

### Test cases can have fields of your own

Migration `0312` adds the tables `test_case_field_definitions` and `test_case_templates`, and an empty column `custom_fields` on `managed_test_cases` and on `test_case_versions`. No row is rewritten and no index is built on an existing table. Its downgrade drops the tables and the columns, and with them the fields, the templates and every value; the cases and their versions stay.

- **Custom fields and templates are off on an upgraded install.** The flag `test_case_custom_fields` is on for a new install and off for an upgraded one. Turn it on for the instance or for some projects in **Settings › Feature flags**, or with `PATCH /api/v1/feature-flags/test_case_custom_fields` (`{"enabled_global": true}`).
- **No field exists after the upgrade.** A QA lead adds the fields of a project in **Settings › Test case fields**; a QA engineer adds the templates there.
- **A required field also counts for API clients and imports.** From the moment a field is required, `POST /api/v1/test-management/cases` without a value for it answers 422 with the field's name, and an imported row without one is reported as invalid. The cases there are already are not refused. Leave a field optional while a script that creates cases does not send it.
- **Files change only where a project has fields.** The exports **Excel, all fields**, **CSV, all fields** and **JSON** then end with one column for each field, `Field: <name>`, which the import reads back. The plain **Excel** workbook keeps its columns.
- **A project archive carries the fields, the values and the templates**, except a person who is named in a field, as the owner of a case is not carried either. An archive written before the upgrade imports as before. A full project reset deletes the cases and keeps the fields and the templates.
- **Electronic signatures stay valid.** A version without custom fields is checked as it was signed.

### Test cases can use shared steps and hold files

Migration `0313` adds the tables `shared_step_blocks`, `shared_step_versions` and `test_case_files`, and an empty column `file_ids` on `managed_test_cases` and on `test_case_versions`. No row is rewritten and no index is built on an existing table. Its downgrade drops the tables and the columns: the test cases keep all of their steps, and the attached files stay in the object store under `test-case-files/`, where you can delete them by hand.

- **Both are off on an upgraded install.** The flags `test_case_shared_steps` and `test_case_files` are on for a new install and off for an upgraded one. Turn them on for the instance or for some projects in **Settings › Feature flags**, or with `PATCH /api/v1/feature-flags/{key}` (`{"enabled_global": true}`).
- **Attached files are in the object store**, in the bucket the test results use, under `test-case-files/<project id>/`. Include that folder in your backups. A project archive and the test case exports do not carry them.
- **The rules for files are those of test plan results:** `EVIDENCE_MAX_FILE_BYTES` (25 MiB by default) is the size limit, and files are checked for malware only while `MALWARE_SCAN_ADDRESS` names a scanner. If your proxy limits request bodies per path, let `POST /api/v1/test-management/case-files` take `EVIDENCE_MAX_FILE_BYTES`.
- **The nightly task** `app.worker.tasks.sweep_test_evidence` now also removes files that no test case and no saved version has, a day after they were sent. Restart the workers with the API.
- **Steps have two more keys where they are shared.** `shared_block_id` and `shared_block_version` stand beside the text of a step that comes from shared steps, in `GET /cases`, in **Steps JSON** and in the JSON export. A client that saves steps without them makes the steps the test case's own. Every step still has its text.
- **A project archive carries the shared steps.** An archive written before the upgrade imports as before. A full project reset deletes the test cases with their files and keeps the shared steps.
- **Electronic signatures stay valid.** A version without files is checked as it was signed.

### Bring in the older test management data

An install that has test plans, strategies or requirement links from before this version can bring them into the newer tables. [Upgrade test management from 0.1.1](docs/operations/upgrade-test-management.md) has the order of work, the way back and measured times. It adds no migration.

- **Try the upgrade first.** `make rehearse-upgrade` (Compose) and `scripts/rehearse-k8s-upgrade.sh` (Kubernetes) restore a backup into a second database, do the whole upgrade there with the new version and say whether it is safe. The live database is not touched. The copy needs as much disk space as the database.
- **One card for all of it.** **Settings › Data & storage › Data from earlier versions** shows an administrator how much is left of each kind of data, starts the four backfills described in the sections above and compares old and new. The API behind it is `GET /api/v1/admin/maintenance/data-upgrades` and `POST /api/v1/admin/maintenance/data-upgrades/check`.
- **The backfills keep a report.** `GET /api/v1/admin/maintenance/data-backfills` lists each run of a backfill and of the nightly comparison with its counts.
- **The nightly comparison covers all four kinds of data.** The task is `app.worker.tasks.check_test_management_data`, at 04:40 UTC, and the counter is `testlookup_data_parity_checks_total` with the labels `data` and `status` (`clean`, `drift`, `failed`). Restart the workers and Celery beat with the API so that it runs. If you ran an unreleased build with `check_test_plan_run_parity` and `testlookup_test_plan_run_parity_checks_total`, change alerts to the new name.

### Project archives have format 4

A project archive written by this version says `schema_version: 4`. It carries what test management added: requirements, folders, custom fields, templates and shared steps. Archives of the formats 1 to 3, which 0.1.1 and earlier versions write, import as before.

An older version refuses an archive of format 4 and says which formats it reads. To move a project to an install that has not been upgraded, upgrade that install first.

### The database can protect the audit records, once you turn it on

Migration `0314` adds two triggers to ten tables: the audit tables, the signatures and the saved versions of test cases, plans and strategies. They are **switched off**, so nothing changes with the upgrade. It takes a lock on one table at a time, for a moment.

- **An administrator turns the protection on** under **Settings › Audit** or with `scripts/audit_protection.py on`. The database then refuses every change to those records that is not one of TestLookup's own removals (retention, a full project reset, the deletion of a test plan without results). [Protection of audit records](docs/operations/audit-protection.md) has the details.
- **Repairs by hand** in those tables need it turned off first, with a reason.
- **Before you start an older version on the same database**, turn it off: an older retention purge and project reset would be refused.

### Case files have more columns, and a case can have an ID from another system

Migration `0316` adds the column `manifest` to `test_case_export_jobs` and lets a job export the audit trail. Migration `0317` adds the empty column `external_ref` to `managed_test_cases` and `test_case_versions`, with a unique index that is built without blocking writes. No row is rewritten. The downgrades drop the columns, and with them the IDs from other systems and the jobs that exported the audit trail.

- **Excel, all fields**, **CSV, all fields** and **JSON** have new columns after **Parameters JSON**: **Owner**, **External Ref** and, while a project has requirement links on, **Requirements**. **Folder path** and the **Field:** columns come after them, so they moved. A script that reads these files should find a column by its name. The first 21 columns and the plain **Excel** workbook are as before.
- **The Excel file with all fields has a second sheet**, **Steps (to read)**. The first sheet is still the one with the cases.
- **An import now reads Owner, External Ref and Requirements.** They were reported as unknown columns before, so a file of your own with a column of that name sets them now.
- **A file that nobody edited is reported as unchanged**, also when a case was saved after the export. Such a row used to be a conflict.
- **An audit export that is too large** answers `422` with `{"code": "export_too_large", "message", "limit", "rows"}` in `detail`, as the other exports do. It was a sentence before. Such an export can now be written in the background.
- **Signatures stay valid.** A signature on a case covers its external ref when it has one; the signatures you have are checked as before.

### Large imports of test cases, and undo

Migration `0318` adds two tables, `test_case_imports` and `test_case_import_rows`. Nothing existing changes, and the downgrade drops both tables.

- **Every import is recorded from now on**, small ones included, with one row for each row of the file. That is what the list of imports, the report and undo read. Imports made before the upgrade are not in the list and cannot be undone.
- **Restart the workers and Celery beat with the API.** Files above 5 MB or 2,000 rows are imported by a worker on the default queue, and `app.worker.tasks.sweep_test_case_import_jobs` runs every five minutes: it picks up an import whose worker stopped and removes checks that nobody applied.
- **The uploaded file is kept in the compliance bucket** under `test-case-imports/` until its import is over. Nothing has to be created for it.
- **The upload may be up to 50 MB.** The routes and proxies in this repository allow it. If you run your own reverse proxy in front of the API, its limit on the request body must allow it too.
- **`POST /api/v1/test-management/cases/import` says why a file is too large in a new form**: `413` and `422` carry `{"code": "import_too_large", "message"}` in `detail`. It was a sentence before.

### A mapping for files with other column names

Migration `0319` adds the empty column `mapping` to `test_case_imports`. No row is rewritten, and the downgrade drops the column.

- **A file without a title column is refused in a new form**: `POST /api/v1/test-management/cases/import` answers `422` with `{"code": "import_no_title_column", "message", "mapping_report"}` in `detail`. It was a sentence before. The message is the same.
- **Update the CLI with the server.** `cases import --map`, `--map-value` and `--mapping` need this version of the server. An older server ignores a mapping and reads the file by its own column names.

### Import of Gherkin feature files

Migration `0320` lets `test_case_imports.format` also be `gherkin`. No row is rewritten. The downgrade keeps the imports of feature files, with their report and **Undo**, and calls their format `csv`.

- **One new Python package**, `gherkin-official`, the parser of the Cucumber project. The published images have it. If you run the backend from source, install `backend/requirements.txt` again before you start it.
- **Restart the workers with the API.** A worker of the version before cannot read a feature file.
- **The report of an import has two more columns**, `File` and `Line`, after `Undo note`. They are filled for an import of several feature files and empty otherwise. A script that reads the report by the names of its columns, or by the first ten, goes on working.
- **Update the CLI with the server.** `cases import <folder>` and a `.zip` of feature files need this version of the server. An older server refuses them: "Upload a .csv or .xlsx file."

### Scripts in the backend image start by path

`python scripts/verify_audit_seal.py`, `python scripts/scrub_stored_names.py` and `python scripts/lock_out_restored_accounts.py` ended with `No module named 'app'` in the published images. They now start. In an image of 0.1.1, use `python -m scripts.verify_audit_seal`.

**If you restored a backup with `make restore` on 0.1.1** and use `ERASURE_LEDGER_DIR`: the restore said `ACTION NEEDED` and that erased accounts are locked out, but that check never ran. The hourly maintenance task did it later. `make restore` now runs the check, and says so when it cannot. `lock_out_restored_accounts.py` ends with status 3, not 1, while an erasure has to be run again.

### The migration Job no longer receives API requests

On Kubernetes, the pod of `scripts/run-k8s-migrations.sh` has the API's label, because the network policies need it, and counted as an API pod, so a request could be sent to it and fail while a migration ran. The pod now never reports ready, so the Service leaves it out. Nothing has to be set.

### Outgoing webhooks can report test management events

Six event types are new: `test_case.approved`, `test_case.status_changed`, `test_case.imported`, `test_plan.completed`, `test_plan_run.closed` and `baseline.created`. No existing subscription receives them until you select them under **Integrations › Outbound webhooks**. The payloads are in [Integrations](docs/operations/integrations.md).

## 0.1.1

0.1.1 has a patch number but is larger than a patch. Besides bug and security
fixes it adds features, and its security fixes change what some roles may do
and what some API calls answer. Plan it as you would a minor release: take a
backup and read this section first.

The migration step applies `0257` through `0282`. Each one has a downgrade, but
several discard what was written after the upgrade (new roles, agent
identities, audit checkpoints). To go back, restore the backup together with
the 0.1.0 images.

Check these before you start:

- [the sign-in settings in `.env`](#check-env-if-you-installed-the-release-images-by-hand),
  if you installed the release images by hand;
- [project roles lower than the instance role](#project-roles-decide-writes-together-with-the-instance-role),
  and the [API keys your pipelines upload with](#deactivated-accounts-and-read-only-api-keys);
- `REDIS_PASSWORD` in a hand-made `.env`, and the
  [other install and deployment files](#install-and-deployment-files);
- the frontend container port, now 8080, and the password changes for
  [cluster installs](#cluster-installs-k3s-openshift-kubernetes);
- the rollout order: migrations, then
  [ingestion workers](#upgrade-ingestion-workers-before-enabling-uploads-on-the-new-api)
  and [email report workers](#upgrade-email-report-workers-before-the-api),
  then the API and the frontend.

### Accounts created by single sign-on or SCIM are marked as having no local password

Migration `0281` adds `users.has_local_password` (default `true`) and sets it `false` for accounts whose identity events show they were created by single sign-on (`JIT_PROVISIONED`) or SCIM (`SCIM_USER_CREATED`) and have not changed or reset their password since. Those accounts can no longer start, disable or re-key local two-factor authentication: the routes answer 409 with an explanation instead of "Password is incorrect". Nothing else about how they sign in changes.

An older account whose creation event has already been removed by identity-event retention keeps the default and behaves as before. If a person who signs in through your identity provider should use local two-factor authentication, have them set a password with the forgot-password link (where single sign-on is not enforced, or for administrators with `SSO_ADMIN_FALLBACK_ENABLED`); that marks the account as having one.

### AWS reference Terraform: the buckets refuse plain HTTP

If you provisioned with `infra/aws/terraform`, the next `terraform apply` adds a bucket policy to the telemetry and knowledge buckets that denies every request made without TLS. Review the plan: it should show two `aws_s3_bucket_policy` resources to add and nothing to change or destroy. A client that reads or writes those buckets over `http://` is refused afterwards; for the application that means `MINIO_USE_SSL=true`. If you had attached your own bucket policy to either bucket outside Terraform, the apply replaces it: merge your statements into the module first.

### Upgrade email report workers before the API

Apply migration `0279`, then deploy workers before the API and frontend. The new API queues recurring-failure reminders with an owner account ID. Updated workers can also process older jobs. Existing subscriptions inherit the project's role defaults. Shared destinations receive a neutral notice, and full analysis attachments require an eligible whole-project digest. See [email report settings and rollout](docs/product/email-report-content.md).

### Upgrade ingestion workers before enabling uploads on the new API

Apply `0265` and upgrade every worker that consumes the ingestion queue before
opening the new API to uploads. Workers on the previous release can reject the
new upload task argument. New workers continue to consume jobs queued by the
previous API. If your rollout replaces API and worker roles together, pause
uploads until all ingestion workers and the API report the candidate revision.
Keep PostgreSQL connections in direct or session mode and allocate at least two
connections per ingestion worker child. [Upload dispatch and recovery](docs/operations/upload-dispatch-recovery.md).

### Uploads, reads after a create, and live run lists

- **Uploads.** `POST /api/v1/ingest` and `POST /api/v1/ingest/file` take an optional `Idempotency-Key` header; the same key with different content answers 409. When the queue write cannot be confirmed they answer 503 with `Location`, `X-Upload-Task-ID` and `X-Upload-Run-ID`: poll that task, or repeat the identical keyed request, and do not upload again. A client that treats every 503 as "nothing happened" can create a duplicate run.
- **Reads after a create.** A request's database changes are committed before its response starts, so a read made straight after a create no longer answers 404. A commit that fails answers 500 where the request used to report success.
- **Live run test list.** `GET /api/v1/runs/{run_id}/tests` on a run that is still streaming also lists the tests still in the live buffer, after the stored ones, and `total` counts both.

### Check `.env` if you installed the release images by hand

The by-hand steps in `docker-compose.release.yml`, the offline bundle's "Next
steps" and the air-gapped guide used to run `scripts/gen-dev-env.sh` without
`--release`. That writes the local-development settings. Open `.env`; it must
have:

```
APP_ENV=production
APP_DEBUG=false
DEV_AUTO_LOGIN_ENABLED=false
```

If it has `APP_ENV=development` and `DEV_AUTO_LOGIN_ENABLED=true`, anyone who
can reach the UI port can sign in as an administrator without a password.
Correct the three lines and run
`docker compose -f docker-compose.release.yml up -d`. Installs made with
`install.sh` already have the safe values.

### GitHub App on GitHub Enterprise Server

The deployment's GitHub App now signs in only at `GITHUB_APP_API_BASE_URL`
(default `https://api.github.com`). On GitHub Enterprise Server set
`GITHUB_APP_API_BASE_URL=https://<your-host>/api/v3` for the API and the
workers. A project whose integration names another API base gets no App token.
Personal access tokens are not affected.

### Integration tokens and base URLs

Changing a GitHub or GitLab integration's base URL to a different host clears
the stored token; enter it again in the same form. A `vault:` reference is
accepted only on the administrator settings pages, not in a project's
integration token or a webhook signing secret.

### Default QA lead password reset

The reset on Projects > Members works only for the shared, auto-created
QA-lead account. For a project whose default QA lead is a person's own account
it answers 409.

### Project roles decide writes together with the instance role

A user has a role on the instance and a role in each project. A write into a
project now needs the route's role in both; before, the instance role and any
membership were enough. An instance ADMIN is not affected, and reads are
unchanged in this version ([a later one](#access-follows-the-role-someone-has-in-the-project-now)
applies the rule to them too). A member whose project role is lower than their instance role gets
403 "Requires at least <role> role for this project" on actions their project
role does not cover.

Before upgrading, list those members and raise the project role where needed:

```sql
SELECT u.username, u.role AS instance_role, p.slug, m.role AS project_role
FROM project_members m
JOIN users u ON u.id = m.user_id
JOIN projects p ON p.id = m.project_id
WHERE u.role <> 'ADMIN' AND m.role <> u.role;
```

People added through the app normally have the same role in both places: a
project's creator and service accounts get their instance role, and an invited
member gets the role chosen in the invitation.

### Job roles, extra roles and AI agent identities (migrations 0266 and 0267)

Nothing changes for existing accounts: the five ranks (`VIEWER` to `ADMIN`) keep exactly what they could do.
The upgrade adds four job roles (`RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`), extra
roles on users, project members and invitations (`0266`), and AI agent identities with the `AGENT` role (`0267`).
See [Roles and permissions](user-guide/roles-and-permissions.md).

- `0267` adds four columns to `users` (metadata-only), the `agent_permission_grants` table and an index built
  `CONCURRENTLY`, and seeds the `agent_principals` feature flag **on**. Turn the flag off afterwards if agents
  should not be registered yet; a flag row an administrator created before the upgrade is left as it is.
- `GET /api/v1/users` leaves AI agents out, and the user and member routes answer 409 for one.
- API keys accept a new scope, `project:read` (reads only).

**Rolling back.** Below `0267`, the agent columns and grants are dropped; agent accounts stay as users with the
`AGENT` role, which the older code treats as a read-only viewer, so their keys keep reading in their projects.
Revoke the agents (**Settings › AI agents › Agent identities › Revoke all agents**) before rolling back if they
should stop. Below `0266`, every stored new role becomes `VIEWER` (users, project members, invitations, the SSO
default role and SCIM group mappings) and extra roles are dropped, because older code reads roles through the
five ranks only.

### Actions that now need a role

| Action | Needs | Before |
|---|---|---|
| Create or edit a test plan, add or remove items, record an execution; edit a test strategy | TESTER | any member |
| Set a suite-review verdict; start AI plan, strategy or coverage generation; run the duplicate-case sweep; recover a live run | QA_ENGINEER | any member |
| Change a strategy's status; create a public share link; read a webhook's delivery history | QA_LEAD | any member |
| Queue the training export or a fine-tune; probe the deployment-wide integrations | ADMIN | QA_LEAD |

Members below QA_LEAD see a webhook's target URL as `https://host/...`.

### Sessions

- Access tokens last 30 minutes by default (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`,
  was 720). A value set in your `.env` or manifests stays as it is; the 0.1.0
  `.env.example` set 720, so check it. `expires_in` in token responses follows
  the setting.
- The web app, the CLI and the MCP server renew on their own. The Python, JS
  and Go SDKs do not refresh a password sign-in: a run longer than the token
  lifetime should use an API key.
- A refresh token used again after it was rotated signs the user out of every
  device. The web app serializes refreshes within and across tabs so ordinary
  concurrent requests share the first rotated pair.
- The SSE and WebSocket live streams refuse a logged-out token, a refresh
  token and an account on a temporary password, and an SSE stream ends when
  its token expires. Clients reconnect with a fresh access token.
- A live ingestion session ends 24 hours after it was opened, and at once when
  its API key is revoked or its owner is deactivated or removed from the
  project. A run longer than 24 hours opens a new session.

### Deactivated accounts and read-only API keys

- **Deactivating an account revokes its sessions and API keys.** Before this
  release a deactivated account kept them, and reactivating it brought them
  back. Now they are revoked with the account (in Users, through the API and
  through SCIM), and reactivating the account does not restore them. If a CI
  pipeline uploads with a key that belongs to a person you deactivate, create
  a new key for it; a key of an account that is deactivated *before* the
  upgrade is not touched and works again if that account is reactivated, so
  revoke such keys by hand if you do not want that.
- **A `project:read` key can no longer upload results.** A scoped key needs
  `stream:write`, `project:write` or `project:admin` on the ingest routes;
  one with only `project:read` gets 403. Before upgrading, list the keys your
  pipelines use (**Settings → API keys**) and replace any that hold only
  `project:read` with a `stream:write` key. Keys without scopes are unchanged.
- **A project-bound key stops working when its owner leaves the project**,
  unless the owner is an administrator. Removing a member switches off the
  keys they bound to that project, and a bound key of someone who is already
  no longer a member stops reading it. Before upgrading, check who owns the
  keys your pipelines use (**Settings → API keys**).
- **Uploading needs the QA engineer role in the project.** An account that is
  a QA engineer on the instance but a tester or viewer in a project can no
  longer upload results into that project, or open a live session for it.
  New members get QA engineer by default; check the project role of any
  uploader account whose role was lowered by hand (**Users → Members &
  access**).
- **Trained models published before the upgrade are not pulled by other
  pods.** A model now comes down from object storage only with a signature
  made with `APP_SECRET_KEY`. Pods that already hold a model keep using it; a
  new or restarted pod runs without the ML classifier until the next training
  run publishes a signed model. Either run **Train now** after the upgrade or
  set `ML_MODEL_ALLOW_UNSIGNED=true` until the next nightly run, then remove
  it. Changing `APP_SECRET_KEY` has the same effect unless the old value is
  in `APP_SECRET_KEY_PREVIOUS`.

### Very large releases, project managers and defect links

- **A release with more than 2,000 runs or 500,000 results** is graded NOT_EVALUATED where it could show GO: the gate reads up to those limits and no longer calls the part it read the whole release. A failure in the part that was read still gives NO_GO. Split such a release into phases, or compare by phase, to get a verdict.
- **`PUT /api/v1/projects/{id}` with a new `manager_user_id`** answers 400 unless that user is an administrator or a QA lead of the project. A value that is sent back unchanged is accepted.
- **`POST /api/v1/analytics/defects` with a `jira_ticket_url` that is not an http or https address** answers 422. Stored values are not changed; the Quarantine page shows the issue key without a link for one that is not a web address.
- **A custom outbound webhook receiver or OIDC provider** is asked for an uncompressed answer and is read up to 64 KiB (512 KB for OIDC documents) within 30 seconds. A receiver's acknowledgement longer than that is cut in the delivery log's preview; an OIDC document longer than that is refused, as before.
- **Audit CSV export:** three columns are added after `created_at` (`actor_id`, `success`, `detail`), and an export over 50,000 events ends with a row whose first cell is `truncated`. A script that reads the file by column position for the first five columns is not affected; one that counts rows should read `X-Audit-Export-Total`.
- **Agent memory:** on the first hourly run after the upgrade, entries already past their expiry date lose their search vector, and those more than 30 days past it lose their text, in every project. Each entry's date was fixed when it was written, so changing `AGENT_MEMORY_RETENTION_DAYS` now does not move it. Before, this happened only in projects with a retention policy turned on, and the text was never cleared.
- **K3s and air-gapped OpenShift:** the frontend nginx ConfigMap changed (`Referrer-Policy`). Re-run the deploy script, or apply the overlay, so the frontend pods pick it up.
- **Reassigning failures:** an account whose instance role is below QA lead can no longer reassign a failure, or triage one assigned to someone else, even as a project QA lead. Raise the person's instance role to QA lead if they should keep doing it. An API key with a scope list needs `project:admin` for both.
- **Removing a project member** now also returns their open failures to unassigned and clears their suite ownership in that project. Assignments left by members removed before this release are not cleaned up; they can no longer be triaged by that person, and a QA lead can reassign them.
- **Fixer command templates** need no change. A test whose name begins with `-` is refused instead of being run.
- **Live view behind many viewers:** a new limit, `WS_MAX_PENDING_CONNECTIONS` (500), applies to sockets that are still signing in, and a socket has 5 seconds to do so. After a backend restart with more viewers than that reconnecting in the same few seconds, some are closed with code 1013 and reconnect. Raise the setting if you see that. The live SSE stream allows 10 open streams per person.
- **SMTP with `HTTP_VERIFY_TLS=false` or `HTTP_CA_BUNDLE` set:** SMTP now follows them. With `HTTP_VERIFY_TLS=false` the relay's certificate is no longer checked either; with a bundle, a relay signed by that CA is now accepted.
- **Backup and restore on a host without registry access:** `scripts/ops/backup.sh` and `restore.sh` now run `busybox:1.36` by digest. An image loaded from the offline bundle has no registry digest, so set `TL_VOLUME_HELPER_IMAGE=busybox:1.36` (or the name you loaded it under) for those two scripts. With registry access nothing changes except that the image is pulled by digest.
- **Stronger GCP single-VM startup checks:** the authenticated GCP override now sets `REQUIRE_HTTPS_PUBLIC_URLS=true`, so a non-loopback `http://` value in `PUBLIC_BASE_URL` or `CORS_ORIGINS` is `CRITICAL` and stops the backend regardless of `APP_ENV`. Set both fields to the public `https://` URL before starting that deployment. HTTPS and loopback-only Compose access through `localhost`, `127.0.0.1` or `::1` remain supported; other deployment modes retain the existing plain-HTTP warning unless they opt into the same control. Existing GCP installs that published Compose port 80, including load-balancer backends, must follow the [maintenance cutover](docs/operations/deploy-single-vm.md#cut-over-an-existing-public-port-80-installation): authenticate and stage a capable release before downtime, preserve `.env` and volumes, free the old listener, move the proxy or load balancer, and verify TLS and readiness before using credentials.
- **Live view after revoking access:** a viewer whose token is revoked, whose account is deactivated or who is removed from the project now loses the live stream within about two minutes. No setting changes.
- **Seeding demo data on a production install by hand** (`python /app/scripts/seed_dev_data.py` in a release container) now stops with exit code 2. Add `-e TL_ALLOW_DEMO_SEED=true` if you mean it. `TL_PROFILE=demo` and `make seed` on a development stack are unaffected.
- **Expired session and reset records:** the first hourly run after the upgrade deletes refresh-token and password-reset rows that expired more than 30 days ago, 5,000 per table per run until the backlog is gone. No sign-in is affected.
- **Another startup warning:** `WARNING: /metrics is served without authentication` on a production or staging backend with no metrics token. Set `METRICS_TOKEN` (and give it to your scraper as a bearer token) or keep the API port reachable only by the scraper.

### API answers that changed

| Call | Now | Before |
|---|---|---|
| Sign-in on a locked account, wrong password | 429 with `Retry-After` | 401 |
| `POST /auth/change-password`, `/auth/mfa/disable`, `/auth/mfa/recovery-codes` after repeated wrong guesses | 429 | 400 without limit |
| `POST /auth/first-time-reset`, `/auth/change-password`, `/auth/logout` with an API key | 403 | accepted |
| Create a user, register or accept an invitation with a username containing other than letters, digits, `.`, `_`, `-` | 422 | accepted |
| Gate evaluate with an unknown phase id | 404 | 200 "no such phase" |
| Link a run, or evaluate a gate, with a phase of another release | 404 | accepted |
| `GET .../ownership/resolve/{cluster_id}` when the project has no such cluster | 404 | answered from another project's cluster |
| `POST /search/reindex?project_id=` as QA_LEAD | 403 | queued an instance-wide reindex |
| `GET /test-management/cases/ai-task/{task_id}` for a task that is not yours | 404 | the task's result |
| `GET /webhooks/{id}/deliveries?limit=` above 200 | 422 | accepted |
| Create an `uploaded_document` knowledge source with a key outside the project | 422 | accepted |
| `GET /ai-eval/runs/{id}` for another project's run, as QA_LEAD | 404 | 200 |
| A second project's `run_start` on `/ws/events` with a run id another project uses (project-bound keys) | 202 | 409 |
| MCP `create_share_link` without `confirm=true` | returns a notice, creates nothing | created the link |
| `POST /deep-investigate/{run_id}` with a `mode` other than `deep` or `offline` | 422 | queued as `deep` |
| `GET /runs?status=`, `GET /runs/{id}/tests?status=`, `GET /quarantine?status_filter=`, `GET /analytics/defects?resolution_status=` with a value that is not a status | 422 | 200 with an empty list |
| The same four filters with a status in lower case | the matching rows | 200 with an empty list (runs, quarantine) |
| `GET /runs/{id}/summary` or `/export` with a `mode` other than executive, developer or manager | 422 | the executive summary |
| `GET /agents/pipelines?status=` with an unknown status | 422 | the failed pipelines |
| `GET /digests/preview?period=` other than `daily` or `weekly` | 422 | a one-day digest |
| `POST /training/promote` with a `track` other than classifier, reasoning or embedding | 422 | recorded as promoted |
| Promote a cluster to a defect with a `severity` other than CRITICAL, HIGH, MEDIUM or LOW (any case) | 422 | stored as sent |
| Create or update a notification preference with an event name that does not exist | 422 | stored, never fired |
| Create or update a release or phase with a `status` in mixed case | stored lower-case | stored as sent |
| Create or edit a test case with a `priority` other than critical, high, medium, low or P0 to P3 | 422, unless the edit sends the value the case already has | stored as sent |
| Create or edit a test case with an `automation_status` outside the four values, a `test_type` with other characters or over 50, or a `severity` over 20 characters | 422 | stored, or a database error |
| Create or edit a test case with `priority`, `severity`, `test_type` or `automation_status` in upper or mixed case | stored lower-case (`P1` as `high`) | stored as sent |
| `GET /test-management/plans?status=` or `GET /search?status=` with a value that is not a status | 422 | 200 with an empty list |

Existing usernames that contain `@` keep working for sign-in.

### Failure classification without a model

- **Auto mode classifies with rules when no model answers.** A model service
  that does not resolve, refuses the connection or is refused by the provider
  policy now counts as unavailable, and a model call that fails falls back to
  the rules engine. Failures analysed before the upgrade keep their "Analysis
  failed" text until they are analysed again.
- **Deep investigation runs in Rules mode.** `POST /deep-investigate/{run_id}`,
  the bulk deep trigger and the estimate's gate no longer refuse Rules mode
  (`reason_code` `rules_mode` is gone); only the Settings › AI toggle refuses.
- **History is read from the test's own project, last 30 days.** A test that
  passed and then failed every run since one change reads Product Bug, not
  Flaky. Categories, confidence and the flaky flag of re-analysed failures can
  change.
- **Migration `0258`** adds `test_cases.failure_category_source` and marks test
  cases with a human correction as `human`. The pipeline now replaces an earlier
  analysis's category on the test case but never one a person set. Categories
  set with the bulk Classify before the upgrade are not marked and can be
  replaced by a later analysis.

| Call | Now | Before |
|---|---|---|
| `POST /deep-investigate/{run_id}` in Rules mode | accepted | 422 "requires LLM or Auto mode" |
| `POST /analyze` for a test with a human correction | returns the correction | the engine's answer, replacing the correction |

### QA-lead reset and the API-only AI plan route (owner decisions)

- **`POST /api/v1/projects/{project_id}/default-qa-lead/reset-password` is
  administrators only.** A QA lead used to be able to call it; it now answers
  403 for every role below ADMIN, and **Members & access** shows the button to
  administrators only. The password it returns is a shared login whose actions
  are recorded under the project's shared QA-lead account, not a person.
- **`POST /api/v1/test-management/plans/ai-create`** (the synchronous route; the
  app uses the async one) now refuses with 409 when no model can answer, like
  the async route, and answers 502 when the model call fails or its answer
  cannot be read. Before, it answered 201 and saved a plan with no order.

### Release gate and gate policies (batch 8)

- **The quick look follows a published gate policy whole.** A project with a
  published policy can see a different quick-look verdict for the same run:
  its thresholds and weights now apply, not only its pass-rate bands and P0
  cap. Projects without a policy see no change. Stored decisions are not
  re-evaluated. `GET /api/v1/release-readiness/{run_id}` names the policy really
  used (`policy_level`, `policy_id`, `policy_version`) and lists the rules a
  quick look cannot check in `input_snapshot.rules_not_checked`.
- **The same response gains `analysis_changed_since` and
  `analysis_changed_at`** for a stored decision whose run had a category
  correction saved after its analyses were read, and `pass_rate_bands` /
  `band_held_back` for the pass-rate band applied at read time.
- **`DELETE /api/v1/release-gate-policies/{policy_id}`** (administrators)
  deletes a never-published draft and answers 409 for any other version; the
  delete is recorded as `policy.updated`.
- **Decision trail stages gain an optional `mode_distribution`**, and a
  root-cause stage answered by more than one engine stores `analysis_mode`
  `mixed`.

### The local model path (batch 7)

- **`AI_TIMEOUT_SECONDS` in `.env.example` is now 300** (the code default). An
  install that copied the old example keeps 120 s until it changes the value.
- **A local provider analyses one failure at a time** unless
  `LLM_MAX_CONCURRENT_ANALYSES` is set; set it on a GPU host to keep parallel
  calls (at most 3 is used).
- **`POST /api/v1/test-management/plans/ai-create/async`** now answers 400 when
  the project has no approved cases and 409 when no model can answer, instead of
  queueing a task that cannot succeed; the task itself ends as `failure` with a
  sentence rather than `success` with an error object.
- **Agent pipelines** (`GET /api/v1/agents/pipelines...`) gain an optional
  `stage_quality_detail` for degraded pipelines.
- **The CLI's `ci-verdict` table** no longer prints `Class Name`; use `-o json`
  for it.

### Follow-ups to batches 5 and 6

- **A history import queues two more tasks** after it commits, both scoped to
  the imported project: `recompute_flaky_scores` and `take_coverage_snapshot`
  (which now takes an optional `project_id`). Workers that route tasks by name
  need no change; both run on the `default` queue.
- **Agent-proposed quarantines** (`detection_method: "agent_action"`) record no
  `proposed_by_user_id`; the approving person is still `approved_by_user_id`.
- **Sentences the API returns changed wording**: agent-action outcomes and the
  `review_not_accepted` error ("Accept the run report first ..."), the review
  gate's audit lines ("runs' reports would have been withheld"), the
  observability card header, the `analysis.retried` / `analysis.cancelled`
  activity sentences and the analysis-compare messages ("has no analysis to
  compare"). Codes and fields are unchanged; match on those, not the text.
- **Guide anchors renamed**: `#ai-reports` is now `#run-reports`,
  `#ai-history` `#analysis-history`, and
  `#root-cause-ai-deep-investigation` `#root-cause-deep-investigation`.

### Wording and small UI (batch 6)

- **Plan items** (`GET /api/v1/test-management/plans/{id}/items`) gain an optional
  `test_case_title`; null when the case no longer exists.
- **Quarantine conflicts** (approve, reject, release on a request in the wrong
  state) still answer 409, with a sentence that says where the request stands
  ("This request is quarantined now, so it cannot be approved. ...") instead of
  "Cannot approve from status QUARANTINED". Scripts that matched the old text
  should match the status code.
- **Runs list:** the "AI verdict" column and filter are now "Verdict"; the
  values are unchanged.
- **Embedding index** (`GET /api/v1/settings/ai/embedding-index`, and the same
  body in `GET /settings/ai`) gains `embedder_available`: whether this server
  can load the built-in embedder in use; null for Ollama and OpenAI.

### Counts that agree (batch 5)

- **Migration 0260** adds a nullable `proposed_by_user_id` to flaky-test
  quarantine requests. Existing rows keep it empty: a manual proposal made
  before the upgrade reads "Proposed manually", a detected one "Detected
  automatically".
- **The suite catalogue (`GET /api/v1/test-management/suites`) counts each
  test under its own suite.** A multi-suite upload used to file every test
  under the run's largest suite, so that suite's `test_count`, `passed_count`,
  `failed_count` and `pass_rate` described the whole run. Expect those numbers
  to drop for the largest suite of mixed uploads. Authored (managed) cases are
  no longer added to `test_count` or used as `last_run_at`; they are counted in
  the new `authored_count`. A suite with only authored cases has `test_count`
  0 and a null pass rate and last run.
- **Trends and the Home tiles ignore days before a project's first run.** The
  trend summary gains `first_run_day` and `history_days`. A tile trend is
  `null` with `trend_direction: "none"` when the previous window is not fully
  inside the project's history or held fewer than 3 runs.
- **Value metrics › By team** carries `available` and
  `insufficient_data_reason`, the same as the Overview headline; hours are
  still in the body but the page hides them while the headline is withheld.
- **Library health scores automation against the project's target**
  (`min(100, share / target × 100)`), so scores rise for libraries near their
  target. A library with fewer than 10 cases is tagged "Getting started"
  instead of being rated.
- **Inbox:** the per-test "×N" count no longer depends on who is looking; it
  counts the test's failures in the window for every viewer.
- **Flaky tests › Refresh** also queues a flakiness-score recompute for that
  project, and a project's first finished run records its first coverage
  snapshot.

### Permissions, configuration and admin (batch 4)

- **`.env.example` no longer sets sample integration and SMTP values.** The 17
  placeholder lines are commented out. Known sample values (for example a
  `your-...` token or an `example.com` address) now read as "not configured"
  wherever the app decides whether an integration or SMTP is set up, so a new
  install no longer shows "Password saved." or "A webhook is set". If you
  copied the sample file unchanged, those integrations now show as off; set
  real values to turn them on. A release install's generated `.env` carries an
  installer banner instead of "DO NOT use this file in production".
- **The Compose front end proxies `/api-docs` and `/health/`** to the API, so
  `http://localhost:3000/api-docs` works. `/metrics` is still not proxied.
- **Lists in "All Projects"** (test plans, strategies, gate policies) show the
  rows of every project you belong to; they were empty for everyone but
  admins. Naming a project you are not a member of is still a 403.
- **QA engineers can open Releases, read-only.** A QA engineer opens the
  Releases page and a release, with no write controls; the Gate policies tab
  stays QA lead only. Viewers and testers are still sent to the overview, and
  a release notification stays plain text for them.
- **An admin's default QA lead password reset re-enables the account**
  (after a restore, for example). A project QA lead's reset of a turned-off
  account is a 409 and changes nothing, so it cannot undo an admin's
  deactivation. Any reset on an archived project is a 409. The answer adds
  `is_active`.
- **A claim correction on a decision report needs QA_ENGINEER** in the run's
  project (403 below it). Rating a report stays open to every member.
- **Integration health and AI configuration speak plainly.** Probe errors read
  "Can't reach the host..." instead of errno text, the detail goes to the
  server log, and the model status has a new `not_used` code when a provider is
  not used. The Ollama probe is skipped when nothing uses Ollama.

| Call | Now | Before |
|---|---|---|
| `PATCH` a test plan's `status` | 200 (one of the five statuses, else 422) | 500 |
| `POST /onboarding/{project}/skip`, `/restore` | QA_LEAD | any member |
| `POST /onboarding/{project}/complete` (steps other than `view_intelligence`) | QA_ENGINEER | any member |
| `POST /projects/{project_id}/fix-outcomes` | QA_ENGINEER | any member |
| Deep investigation or admin maintenance, queue unreachable | 503 with a plain sentence | 500 with the exception text |
| Legacy Jira issue create, Jira error | 502 with a plain sentence | 500 with the exception text |

A run's release change and a suite move now write `run.release_changed` and
`suite.cases_moved` entries to the Activity log. The audit dashboard shows a
live account's current name on every row; the name stored at the time is kept
as `actor_name_recorded`.

### Results, history and run names (batch 3)

- **Charts, dashboard windows and the Runs list window use a run's execution
  time** (`coalesce(start_time, created_at)`) instead of its upload time. A
  back-filled run moves to the day it ran. Migration `0259` adds the matching
  index `ix_test_runs_project_run_time` (built `CONCURRENTLY`). The Summary
  report still windows on upload time. In chart-rows answers, `created_at`
  now holds the run time.
- `POST /api/v1/ingest` accepts `executed_at`, and its `task_id` can be polled
  at `GET /api/v1/ingest/uploads/{task_id}` (it always answered 404). A batch
  for a deleted build fails at once with `run_deleted` instead of retrying; a
  failed batch leaves a `run.ingest_failed` activity and its queued object is
  deleted. On `POST /ingest/file`, a `commit_range` that is not JSON is a 422.
- The regression diff's baseline is the newest earlier passing run on the
  same branch by execution time; its answer adds `baseline_kind`,
  `baseline_threshold` and `first_failing_test`. The bisect compare can answer
  `state: "supplied"` with the commits stored with the builds.
- Project export keeps commit SHAs, `sha256:` digests and long file paths
  instead of redacting them. Real tokens are still redacted.
- Search returns one hit per test (with its run count), not one per execution.
- **MCP tools default to a 30-day window** (was 7) to match the API, and say
  which window they read. `testlookup runs list` gains `--days` (default 30).
- The CLI warns when a saved profile overrides `TESTLOOKUP_API_KEY` or
  `TESTLOOKUP_URL`; `ci-verdict` also takes the run id as an argument.

### Overrides, reports and approvals (batch 2b)

- An override now queues a snapshot rebuild on the `default` queue; the Runs
  list shows the override without opening the run.
- `executive_panel.status_signal` and `layer2_incident.release_impact` are the
  run's stored decision or `null`; they no longer default to `CONDITIONAL_GO`.
- `ReleaseCouncilResponse` adds `project_id`. Phase gate results add
  `release_blockers` and `exit_criteria_evaluated` (always `false`).
- Compliance pack verify summaries name manifest.json and signature.json
  beside the file count.
- Pipelines in Rules mode stage no report review; existing "Offline Report"
  review rows are left as they are.

### Release verdicts (score model 2)

- **A run with an open critical or high defect reads No-Go**, as its release
  already did. The defect count is the project's open defects, so one open high
  defect holds every run of the project until it is resolved or reclassified.
- **A run with an unquarantined failure not classed flaky or infrastructure
  reads at best Conditional Go.** Quarantine a known flaky test, or correct its
  category, to clear it.
- Open defects weigh by severity in `user_impact`; risk scores of runs with open
  high or critical defects rise.
- Decisions stored before the upgrade keep score model 1 and evaluator v2, and
  their policy replay reports the version difference rather than re-judging
  them. Run a deep investigation again to store a model 2 decision.
- `POST /release-gate-policies/simulate` adds `release_readiness_band` and
  `band_downgrades`; `original_recommendation` is now the verdict the gate shows
  (with the active policy's bands), not the stored one.

### Outbound calls, MCP and the Fixer

- **Custom LLM endpoint.** If `openai` or `openrouter` points at a gateway (a base URL that is not the provider's own) and the key is only in the environment, store the key in Settings > AI Configuration, or set `OPENAI_API_BASE` / `OPENROUTER_BASE_URL` in the environment to the gateway. Otherwise model calls to that endpoint are refused.
- **Knowledge sources.** `internal_url` sources stop syncing in offline mode and must be on the domain allow-list when one is set. Removing a domain from the allow-list now also stops existing sources on it. A Jira or Confluence source whose stored `external_id` is not an issue key or page id takes the id from its URL, and fails to sync if the URL has none.
- **Fixer.** Suggest mode opens pull requests only with the `docker` runner. With `workflow_dispatch`, attempts end as errors marked "baseline only". Docker command templates that write outside `/work` and `/tmp` fail under the read-only root filesystem.
- **OpenShift.** For a project with a saved namespace, reports naming another namespace are no longer enriched with pod data.
- **CI job link.** A `ci_run_url` that is not an http(s) address is dropped. Runs are then matched by job and build number, as they are when no link is sent.
- **MCP.** Put the MCP env file next to `server.py` or name it in `TESTLOOKUP_ENV_FILE`; a `.env` in the working directory is no longer read. Clients that parse resource bodies read the previous body under `data`. Ids passed to tools must be the UUIDs the list tools return.
- **`GET /settings/ai/model-status`.** `ollama_error` is one of `refused_by_policy`, `unreachable`, `unexpected_status`, `invalid_response`.

### Live stream, knowledge sources and logs (security review of 20 November 2026)

- **Live-session SSE.** A client that reads `GET /api/v1/stream/sse/{project_id}?token=...` gets 400. Send the same access token as `Authorization: Bearer <token>` and drop the query parameter. `Last-Event-ID` and the events are unchanged. The web UI uses the WebSocket and is not affected.
- **Confluence knowledge sources stop syncing until you approve their spaces.** As an administrator, send the space keys once:

  ```bash
  curl -X PUT "$TL_URL/api/v1/knowledge-sources/governance/confluence-spaces" \
    -H "Authorization: Bearer $TL_TOKEN" -H "Content-Type: application/json" \
    -d '{"default": ["QA", "DOCS"], "projects": {"<project id>": ["TEAM"]}}'
  ```

  `default` applies to every project; a project listed under `projects` uses its own list instead. `*` in a list means any space the Confluence account reads. Until a space is approved, creating a Confluence source answers 422, and the next sync of an existing source fails with the reason and removes that source's indexed content from knowledge search. After you approve the space, **Sync** on the source indexes it again.
- **Jira knowledge sources.** A source whose issue was moved to another Jira project fails its next sync, and its indexed content is removed from knowledge search; recreate the source with the issue's current key. An epic source no longer includes child issues from other Jira projects.
- **Frontend access log format.** The request is logged as method, path and protocol, without the query string, and the Referer field is gone; three fields are added at the end (`rt=`, `us=`, `urt=`). The nginx error log is at level `crit`. Update a log parser that expects nginx's combined format.
- **Logs you already have.** Access logs written before this release can hold report share tokens (in `/api/v1/shared/reports/...` paths) and, if a client used the SSE route, access tokens. Access tokens expire on their own (30 minutes by default). Restrict or delete those logs, and revoke share links that were open while the logs were readable by people who should not open the reports.

### Install and deployment files

- **Installer default.** `install.sh` with nothing set installs the latest published release, with that release's images, instead of `main` and `:latest`. To install the unreleased tip as before, set `TL_REF=main`. A mirror sets `TL_LATEST_RELEASE_URL`, or names the release with `TL_REF=vX.Y.Z`.
- **First admin without a password.** The release stack with an empty `INITIAL_ADMIN_PASSWORD` no longer creates an admin with a password printed in the `db-migrate` log; it creates none. Set `INITIAL_ADMIN_PASSWORD` in `.env` (the installer does), or run `docker compose -f docker-compose.release.yml exec backend python /app/scripts/create_admin.py` in a terminal, which shows a generated password once.

- **Redis password in Compose.** `docker-compose.release.yml` and the single-VM stack refuse to start without `REDIS_PASSWORD`. Installs made with `install.sh` or the offline bundle already have one. For a hand-made `.env`, set `REDIS_PASSWORD` and put it in `REDIS_URL`, `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` (`redis://:<password>@redis:6379/0`), then restart the stack.
- **Request body limit.** A request body over 10 MiB (100 MiB on the ingest and import routes) answers 413. Raise `REQUEST_BODY_MAX_BYTES` / `REQUEST_BODY_UPLOAD_MAX_BYTES` if you send larger ones, and keep them at or above your proxy's limit.
- **Installer and release tags.** `TL_REF=v0.1.0` alone now also selects the `0.1.0` images (it used to run `:latest`), and the files are checked against the release's `SHA256SUMS`.
- **Cloud ingresses.** EKS, GKE and AKS publish `/health/live`, `/health/ready`, `/health/version` and `/health/details` only. A monitor that called another `/health/...` path through the ingress must use one of these or the Service directly. GKE answers http with a redirect to https.
- **`dev` overlay.** Its Ingress uses the `nginx-internal` class; reach a dev deploy through that class or `kubectl port-forward`.
- **NetworkPolicy.** Check that your cluster enforces NetworkPolicy (EKS: the VPC CNI setting; AKS: a network policy option; GKE: Dataplane V2 or network policy). On EKS, read the guide before setting `enable_network_policy = true`: the load balancer's addresses must be admitted to the frontend and backend first.

### Health routes, rate limits, CLI and SDKs

- **Monitoring.** A monitor that read `/health/details` or `/health/ingestion` without a credential gets 401. Send an API key in `X-API-Key`, or use `/health/ready` (public; it names the data store that is down).
- **Rate limits in Redis.** In production and staging the API opens a second, synchronous Redis connection for rate-limit counters. `RATE_LIMIT_SHARED_STORAGE=off` keeps per-process counters. Sign-in answers 429 after 20 attempts a minute for one account name (`LOGIN_ATTEMPTS_PER_USERNAME_PER_MINUTE`).
- **`ci-verdict` in pipelines.** A step that ran `testlookup ci-verdict` right after an upload, with no `--timeout-seconds`, now exits 2 while the run is still in progress. Add `--timeout-seconds N` to wait for the run, or `--allow-partial` to keep the old behaviour.
- **`testlookup auth logout`** also removes the API key stored in the profile. Scripts that expected the key to remain must set it again.
- **JS and Go SDKs.** An endpoint that answers with a redirect to another host, port or scheme (for example http to https) now fails with a message that names the target. Configure the final address.
- **Bucket-drop ingestion.** A dropped build with a file over 50 MiB, or over the result limit, is refused. A project whose slug is `uploads` no longer has its dropped builds ingested.
- **Failure clusters.** The stored `failure_clusters` vector collection is no longer written; an existing one stays until it is dropped with its collection generation and can be deleted.
- **Shared report pages** are sent with `Cache-Control: no-store`, so proxies and browsers no longer cache them.

### Single sign-on, SCIM and Jira

- **SSO and existing accounts.** A person whose first SSO sign-in carries the e-mail of an account that already exists is refused until an administrator turns on "Link existing accounts by verified e-mail" on the SSO configuration (Settings, SSO). Administrator accounts are never linked and keep signing in with their password. With SAML the NameID must be the account's e-mail for a link.
- **SAML needs HTTPS.** Sign-in is tied to the browser with a `Secure` cookie. On a plain-HTTP site set `SAML_BROWSER_BINDING=false`, or `/sso/login-url` answers 400. The ACS URL and the OIDC redirect URI (from `SAML_BASE_URL`) must be on the host the browser uses for the API, and a proxy of your own must pass `Cookie` and `Set-Cookie` for `/api/v1/sso`. A sign-in in flight during the upgrade fails once.
- **SAML assertions.** An identity provider whose assertions lack `Recipient` or `NotOnOrAfter`, or stay usable for more than 10 minutes with no shorter `SubjectConfirmationData` time, is refused. Shorten the lifetime at the provider or raise `SAML_MAX_ASSERTION_LIFETIME_SECONDS`. Test a sign-in after the upgrade while the admin fallback is on.
- **SCIM with an unbound token.** Accounts that were created in TestLookup (not over SCIM) and have never signed in through SSO are invisible to it: a `userName eq` filter returns nothing and the provider's follow-up create fails with 409. Bind the token to the SSO configuration and have those people sign in through SSO once, or manage those accounts in TestLookup. Renames and e-mail changes pushed with an unbound token fail with 403. Do not prune `identity_events` by hand: the `SCIM_USER_CREATED` rows mark the accounts such a token manages.
- **SCIM and the last administrator.** A provider that tries to deactivate or delete the only active administrator gets 409. Make a second administrator active first.
- **Jira keys.** Before upgrading, an administrator should set the Jira key on each project (Projects, edit) whose team files into a Jira project other than the default. Afterwards QA engineers on a project without a key can file and link only in the default Jira project, and QA leads can no longer set the key. One key per project: for a team that files into several Jira projects leave the key empty and have a QA lead file the exceptions. A pending approval that carries another Jira project is approved without a ticket and shows the reason.
- **Jira knowledge sources.** A Jira issue or epic source is accepted only for an issue in the Jira project the project may use. On a project with a Jira key, existing sources that point at another Jira project stop syncing and show the reason; the text they already brought in stays searchable until you archive the source. Archive them, or have an administrator set the project's Jira key to the Jira project they belong to. An epic source on such a project no longer brings in child issues from other Jira projects at its next sync.
- **API clients.** New 422 answers on the Jira filing, linking and release-sync routes; 403 from the Jira picker route for viewers and testers; the Jira status sync result has an `out_of_scope` count; `/sso/login-url` and `/sso/oidc/login` can answer 429.

### Cluster installs (K3s, OpenShift, Kubernetes)

- **K3s `--skip-build`.** A build now records the image digests it pushed in `.k3s-build-records`, beside the credentials file, and `--skip-build` deploys from that record. A tag built before this release has no record, so the first `--skip-build` after upgrading stops with the choices: build once without `--skip-build`, supply `K3S_BACKEND_DIGEST`, `K3S_FRONTEND_DIGEST` and `K3S_MCP_DIGEST`, or accept the registry's answer for that run with `K3S_TRUST_REGISTRY_DIGESTS=true`. If you deploy from more than one checkout, point `K3S_CREDENTIALS_FILE` (or `K3S_BUILD_RECORD_DIR`) at one shared place so they see the same records.
- **K3s deploy output.** The script no longer prints the database, object-store or admin password. Read them from the credentials file (`k3ssetup/.k3s-credentials` by default) or from the Secret `testlookup-secrets`. If an earlier deploy's output was saved somewhere other people can read (a CI log, a ticket), change the passwords it shows.
- **K3s with TLS.** If you serve TLS for the site, set `K3S_PUBLIC_SCHEME=https` in your site file. Deploys then keep your redirect Ingress and Middleware and write `https://` as the public URL and CORS origin. Without it the script behaves as before, except that it no longer deletes the Secret `testlookup-tls-cert`.
- **Generic Kubernetes and OpenShift.** A generated admin password is no longer shown, on a terminal or in the summary. It is in the Secret `testlookup-initial-admin`; the script prints the command that reads it. Delete that Secret after the first sign-in.
- **Kubernetes restore.** `verify` refuses an archive that holds anything but `manifest.json` and the three component files. Archives written by the backup CronJob pass; an archive you repacked by hand (an extra file, a `./` prefix on the names) must be repacked with exactly those four names.
- **EKS.** If you keep your own copy of the `aws-eks` overlay, add the two new rules that admit the load balancer to `allow-frontend` and `allow-backend` before you set `enable_network_policy = true`.

- **K3s.** The next `k3ssetup/deploy-k3s.sh` run adds Redis and MongoDB passwords to `testlookup-secrets` and to the credentials file, creates the MongoDB root user, restarts both stores with authentication and rolls the application pods. Take a backup first. The script checks that the Traefik pods carry the label `app.kubernetes.io/name=traefik` and stops before changing anything if they do not. Do not delete `testlookup-secrets` to start clean: the MongoDB volume keeps its user.
- **OpenShift.** The first deploy with the new script needs cluster-admin, restarts every data store once and adds a Redis password. Afterwards remove the old grant: `oc adm policy remove-scc-from-user anyuid -z default -n <namespace>` (or one run with `REVOKE_DEFAULT_ANYUID=true`). An offline-bundle install must grant `anyuid` to `testlookup-anyuid` before applying the new manifests, and should add `REDIS_PASSWORD`, `REDIS_URL`, `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` to its Secret.
- **Frontend container port.** nginx listens on 8080 inside the container. If you publish or route to the container port yourself (your own `ports:` line, a numeric `targetPort`, a pod NetworkPolicy), change the container side from 80 to 8080, and keep the Compose file and the frontend image on the same version. A file of your own in `/etc/nginx/conf.d` must `listen 8080`.
- **Read-only containers.** A custom patch that replaces a whole `volumes` or `volumeMounts` list on the TestLookup Deployments removes the new `emptyDir`s; append with `/-`. A pod of your own in the namespace that uses `hostPath`, a host namespace, a host port or privileged mode is refused by the `baseline` rule when next created.
- **Backups.** With MongoDB authentication on, `MONGO_URI` in the Secret must carry the credentials (the deploy scripts write it that way).
- **Project reset** removes the runs' uploaded files and search-index entries on the worker after the reset returns, so the bucket empties a little later than the page reports success. A worker must be consuming the `default` queue. Uploads left behind by resets made before this release are not found by it: their run records are gone, so remove what remains under `uploads/<project id>/` in the bucket by hand if a project was reset and its uploads must go.
- **Session length:** nothing changes unless you set `SESSION_ABSOLUTE_LIFETIME_HOURS`. If you do, sessions already open are counted from their first refresh after the upgrade, and people are returned to the sign-in page once the limit passes. Scripts should use API keys, which the limit does not touch.
- **Kubernetes RBAC:** the base no longer renders `Role/testlookup-pod-reader` and `RoleBinding/testlookup-pod-reader-binding`. `kubectl apply -k` does not delete objects it no longer renders, so remove them once: `kubectl -n <namespace> delete rolebinding testlookup-pod-reader-binding; kubectl -n <namespace> delete role testlookup-pod-reader`. If you had saved a token of `testlookup-sa` itself as the integration's Service Account Token to read pods in TestLookup's own namespace, create a dedicated reader account first (`docs/operations/integrations.md`).
- **Security baseline:** nothing changes unless you set `SECURITY_BASELINE=strict`. Before you do, read the report at `GET /api/v1/settings/security-posture` as an administrator: every `fail`, and every `warn` whose `strict` field is true, would stop the next start.
- **Personal notification webhooks (migration `0270`):** the two webhook columns of `notification_preferences` become `TEXT` and their values are encrypted with `APP_SECRET_KEY` by the first hourly maintenance run after the upgrade (500 preferences per run). API clients: `GET /api/v1/notifications/preferences` returns the URL fields as null with `*_webhook_set` and `*_webhook_host` beside them, and a `PUT` or `POST` that sends a null URL now keeps the saved webhook; send an empty string to remove it. After a downgrade the earlier release cannot read an encrypted value and treats that preference as having no webhook of its own until its owner saves the URL again.
- **Sessions (migration `0271`):** five nullable columns and one index are added to `refresh_token_records`; nothing is backfilled. A session open at the upgrade appears in its owner's list without an address or browser until that device signs in again. The sign-in's client address and user agent are now stored with the session and are deleted with it (sign-out, expiry clean-up, account erasure).
- **Uploaded report files (migration `0272`):** `projects.discard_raw_uploads` is added, `false` for every project, so uploads are archived as before. A QA lead can turn it on per project in Edit Project. It applies to files uploaded through the API, the CLI and the page; results delivered through a bucket (sentinel or drop folder) stay where the uploader put them.
- **Project integrations:** a QA lead can no longer set or change a project's Splunk index or OpenShift namespace; an instance administrator can. Stored values are unchanged. Automation that sets either with a project-bound API key now gets a 403: have an administrator set them once, in Edit Project.
- **Security notices:** with an SMTP relay configured, people now receive an email when their password is changed or reset, two-step sign-in is turned on or off, or an API key is created for them in a signed-in session. Set `SECURITY_NOTICE_EMAILS=false` to keep the previous behaviour.
- **Settings audit (migration `0275`):** two nullable columns are added to `settings_audit_log`; existing rows keep them empty. From this release a change to the SMTP, AI, integrations or storage settings stores the changed fields' old and new values there (host names, addresses, model names; never a secret). The two columns are not part of a sealed audit row's digest, so checkpoints written before the upgrade keep verifying.
- **Agent invocations:** one person or API-key owner can start 120 new agent invocations an hour; the next answers 429 until the hour ends. An integration that invokes agents more often needs `AGENT_INVOCATIONS_PER_USER_PER_HOUR` raised, or `0` for no limit.
- **AI generation:** a person can start 60 AI generations an hour (cases, strategies, plans, case reviews, coverage analysis and grounded generation together); the next answers 429 until the hour ends. Set `AI_GENERATIONS_PER_USER_PER_HOUR` higher if a script or a service account generates more, or to `0` for no limit.
- **Chat:** a person can ask the Ask-AI chat 120 questions an hour; the next answers 429 until the hour ends. Set `CHAT_QUESTIONS_PER_USER_PER_HOUR` higher if a script or a shared account asks more, or to `0` for no limit.
- **Operational records:** four optional periods (`NOTIFICATION_LOG_RETENTION_DAYS`, `WEBHOOK_DELIVERY_RETENTION_DAYS`, `INVITATION_RETENTION_DAYS`, `USAGE_EVENT_RETENTION_DAYS`) default to `0`, so nothing is deleted on upgrade. Setting one starts deleting rows older than that many days on the next hourly retention run; that cannot be undone, so take a backup first if you may need the history.
- **Passwords:** a new password that is one of the most commonly used (for example `password1`, `12345678`, `qwertyuiop`) or one repeated character is now refused with a 422 wherever a password is set. Existing passwords are unaffected. Scripts that create accounts with such a password need a different one. `PASSWORD_MIN_LENGTH` raises the minimum length above 8.
- **Audit credential (migration `0276`):** two nullable columns are added to each of `settings_audit_log`, `access_audit_logs`, `test_case_audit_logs` and `identity_events`; existing rows keep them empty. They are not part of a sealed audit row's digest, so checkpoints written before the upgrade keep verifying. With the audit stream on, the collector starts receiving the two fields on each event.
- **Tokens:** new tokens carry an issuer (`iss`). Tokens issued before the upgrade keep working, and the previous release accepts the new ones, so a rolling upgrade or a rollback signs nobody out. After the refresh-token lifetime has passed you can set `JWT_REQUIRE_ISSUER=true`. To rotate `JWT_SECRET_KEY`, set `JWT_SECRET_KEY_PREVIOUS` to the old value for the same period.
- **Chat (migration `0278`):** the key from `chat_sessions` to `projects` becomes `ON DELETE CASCADE`. From this release, deleting a project deletes its Ask-AI conversations; before, they were kept without a project. The migration removes no rows. Conversations are otherwise kept as before unless you set `CHAT_RETENTION_DAYS`, which deletes those with no message for that many days; that deletion cannot be undone.
- **Sessions:** refresh tokens now carry an issue time. Tokens issued before the upgrade keep working, and the previous release accepts the new ones. `SESSION_IDLE_TIMEOUT_MINUTES` is off by default; when you set it, sessions unused for longer than that end at their next refresh, including sessions that were already open.
- **Model training (migration `0277`):** `projects.exclude_from_model_training` is added, `false` for every project, so training reads the same failures as before. Set it to `true` with `PATCH /api/v1/projects/{id}` to leave a project out from the next training run on; to remove what an existing model learned from it, start a training run afterwards ("Train now").
- **Commit authors (migration `0273`):** `projects.pseudonymise_commit_authors` is added, `false` for every project, so author names are stored as before. With it on, pseudonyms depend on `APP_SECRET_KEY`: after a key rotation the same person gets a new pseudonym in ranges stored from then on.
- **Audit sealing and streaming (migration `0274`):** three empty tables are added (`audit_checkpoints`, `audit_prunings`, `audit_stream_cursors`). Nothing is sealed or sent until you set `AUDIT_SEAL_ENABLED=true` or `AUDIT_STREAM_URL` with `AUDIT_STREAM_SECRET`. The first sealing runs work through the existing audit rows 100,000 per table per hour. Checkpoints are signed with the deployment's signing key (the one that signs compliance packs; one is created if there is none), so keep `APP_SECRET_KEY` and its backups as you do today: rotating the signing key keeps old checkpoints verifiable, losing the public key rows does not. Run `python scripts/verify_audit_seal.py --heads` after each backup, or use the stream, and keep the output outside the database.
- **Test names:** from this release a credential inside an uploaded test name is replaced by `[REDACTED]` in what is stored and shown. Names already stored keep what they had until you run `python scripts/scrub_stored_names.py` in the backend container, which applies the same rule to stored test and canonical-test names page by page (`--dry-run` first reports how many rows would change). A test whose name changes this way keeps its history, because history is keyed by the hash of the uploaded name.
- **Erasure ledger:** nothing changes unless you set `ERASURE_LEDGER_DIR`. If you do, mount the same directory into the backend and every worker, keep it out of your backups' restore path, and note that erasures completed before you set it are not in the ledger.
- **Run labels:** a build number, branch, job name, repository, CI actor or environment that contains a credential is stored with `[REDACTED]` in its place from this release. A run stored earlier under such a label keeps it, so the next upload of that same build creates a new run under the scrubbed label instead of joining the old one.
- **Live runs during the upgrade** keep sending: a session opened by the earlier release is still accepted and can still be revoked. After a rollback to the earlier release, sessions opened by this one are refused and the runner opens a new session.

### Development starts need real secrets

With `APP_ENV=development` (the default when the variable is unset) the API
refuses to start while `JWT_SECRET_KEY` is the placeholder from the source.
`scripts/gen-dev-env.sh` writes generated secrets; `ALLOW_INSECURE_DEV_SECRETS=true`
starts anyway and is only for a machine nobody else can reach. Production and
staging already refused placeholder secrets.

## 0.1.0 — the first public release

0.1.0 is the first tagged release. If you run a snapshot built from the
repository before this release (any commit before the `v0.1.0` tag), these
changes apply.

### Redis → Valkey 8

The bundled broker and cache is now **Valkey 8.1** (BSD-3-Clause) instead of
`redis:7-alpine`. Settings (`REDIS_*`, `CELERY_*`) and `redis://` URLs are
unchanged.

Valkey cannot load the data files written by Redis 7.4 or later (Valkey
reads Redis 2.x–7.2 data), and `redis:7-alpine` was 7.4 running with
append-only persistence, so Valkey would refuse to start on the old volume.
TestLookup keeps working state in Redis — Celery queues and results, live-run
buffers (drained to PostgreSQL every 30 seconds), live session tokens, the
dead-letter queue, the token-revocation list, leases, rate limits and caches;
the durable records live in PostgreSQL and MongoDB. Before switching:

1. Stop new work: pause CI uploads and let live runs finish.
2. Let the workers drain (`celery -A app.worker.celery_app inspect active` and
   `inspect reserved` are empty) and wait at least 30 seconds after the last
   live run.
3. Export anything you want from the dead-letter queue
   (`GET /api/v1/admin/maintenance/dlq`).
4. Stop the stack and **remove the old Redis data volume** (Compose:
   `docker volume rm <project>_redis_data`; Kubernetes: the `redis-data` PVC)
   so Valkey starts empty.
5. Start the new version.

Starting empty means: access tokens revoked by a logout or a password change
are accepted again until they expire (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`,
720 by default in 0.1.0) — rotate `JWT_SECRET_KEY` during the upgrade to force everyone to
sign in again if that matters; a promoted fine-tuned model falls back to
`LLM_MODEL` until it is promoted again; the next search-index pass re-scans from
the start; live sessions that were open must reconnect.

To keep the old server instead (its license is then your choice), pin it:
Compose — a `docker-compose.override.yml` for the `redis` service that sets
`image:`, `command:` (`redis-server ...`) and the healthcheck (`redis-cli
ping`), because the new Compose files call `valkey-server` / `valkey-cli`;
single-node K3s — a site patch that sets the `testlookup-redis` container image
back (its command and probes still use the `redis-*` names); OpenShift with
Artifactory — the image plus the command and probes.

### MinIO-compatible server → versitygw

The bundled S3-compatible store is now **versitygw** (Apache-2.0) instead of
the AGPL-licensed `pgsty/silo` server and `pgsty/mc` client. `MINIO_*`
settings and the `minio` / `testlookup-minio` service names are unchanged.
versitygw stores objects as plain files under the `s3/` sub-directory of the
same volume, so it never reads or modifies the old server's files, and it
starts **empty**. Copy your objects across once:

Compose:

1. `docker compose up -d` with the new version (versitygw starts, and the
   setup service creates the empty buckets).
2. Run the old server once more on the old data, on the same network:

   ```bash
   docker run -d --name legacy-s3 --network <project>_testlookup_net \
     -v <project>_minio_data:/data \
     -e MINIO_ROOT_USER=<MINIO_ACCESS_KEY> -e MINIO_ROOT_PASSWORD=<MINIO_SECRET_KEY> \
     <the image you ran before> server /data
   ```

   (PGSTY Silo images name the binary `silo`: `... silo server /data`.)
3. Copy every object across with the backend image's setup script:

   ```bash
   docker compose run --rm \
     -e S3_COPY_FROM_ACCESS_KEY=<MINIO_ACCESS_KEY> -e S3_COPY_FROM_SECRET_KEY=<MINIO_SECRET_KEY> \
     minio-setup python scripts/s3_setup.py --copy-from-endpoint http://legacy-s3:9000
   ```

   It skips objects that are already present with the same content, so it is
   safe to re-run; a failed object makes it exit non-zero.
4. `docker rm -f legacy-s3`. Once you have checked the new store, everything
   on the volume except `s3/` can be deleted.

Kubernetes: run the same copy from a one-off Pod on the node that holds the
`minio-data` PVC, with the old server and the backend image
(`python /app/scripts/s3_setup.py --copy-from-endpoint http://127.0.0.1:9000`,
credentials from `testlookup-secrets`) as two containers.

Kubernetes / K3s installs that cannot migrate yet can pin the previous server
with a site patch on the `testlookup-minio` Deployment (see
[docs/operations/deploy-k3s.md](docs/operations/deploy-k3s.md#site-patches)).
The legacy bucket-notification webhook (`make setup-minio`) is not configured
for versitygw: the default ingest path never needed it.

### MongoDB in the offline bundle

The air-gapped offline bundle no longer contains the MongoDB image (it is
licensed SSPL-1.0). Mirror `mongo:7` into your registry yourself before running
`import-bundle.sh`; see
[user-guide/air-gapped-install.md](user-guide/air-gapped-install.md).

### Chroma's data volume

`chromadb/chroma` 1.x keeps its data in `/data` (`persist_path` in the image's
`/config.yaml`); the Chroma 0.x settings `IS_PERSISTENT` /
`PERSIST_DIRECTORY` are ignored. The manifests mounted the volume at
`/chroma/chroma`, so a 1.x server wrote its collections into the container
and lost them whenever the container was recreated.

The volume is now mounted at `/data`: Compose uses a new named volume,
`chroma_data_v1`, and Kubernetes mounts the same claim on a fresh `chroma-1x`
sub-path. Nothing is deleted: the old `chroma_data` volume, and the 0.x files
at the claim's root, stay as they were. Remove them once you no longer need
them.

Chroma holds derived data only, so after upgrading:

- **Semantic search:** reindex each project with
  `POST /api/v1/search/reindex?project_id=<id>&full=true` (QA lead or admin
  token).
- **Knowledge sources:** sync each source again
  (`POST /api/v1/knowledge-sources/<id>/sync`).
- **Analysis and semantic caches** refill as they are used.
- **Duplicate and defect indexes and agent memory** repopulate as new runs,
  defects and investigations arrive.

### Default local model

The default `LLM_MODEL` is now `qwen2.5:7b-instruct` (Apache-2.0) instead of
`qwen2.5:3b-instruct-q5_K_M` (Qwen Research License, non-commercial). If you
never set `LLM_MODEL`, pull the new model before upgrading
(`ollama pull qwen2.5:7b-instruct`, or `make pull-llm`), or set `LLM_MODEL` to
the model you already have. It needs about 5 GB of disk and 6–8 GB of RAM
during inference; see [user-guide/offline-model-pack.md](user-guide/offline-model-pack.md).

### Feature flag `manual_upload`

New installs start with manual upload **on**. An existing install keeps its
stored value; turn it on in **Settings → Feature flags** if you want the Upload
button.

### Fine-tuning switch moved to the admin API

**Settings → AI** no longer shows the **Fine-Tuning Pipeline** toggle.
Fine-tuning itself is unchanged and stays off by default: an administrator
turns it on or off with `PUT /api/v1/settings/ai` and
`{"finetune_enabled": true}` (or `false`), and `GET /api/v1/training/status`
shows the effective value and where it comes from. A value stored with the old
toggle is kept, and saving the page never changes it. See
[docs/operations/fine-tuning.md](docs/operations/fine-tuning.md).

### Admin accounts and deploy scripts

No script creates an admin with a built-in default password any more. On a
fresh install the deploy generates a random password, shows it once and asks
for a change at first sign-in. **An existing admin is never modified** by a
deploy. If you relied on the old default password anywhere (scripts, tests,
bookmarks), change that account's password now.

A release install (`install.sh`) created before 0.1.0 used the local/demo
`.env`: `APP_ENV=development` with passwordless dev-login. Upgrading keeps your
`.env`, so it keeps that behaviour. To switch to the secure defaults, set
`APP_ENV=production` and `DEV_AUTO_LOGIN_ENABLED=false`, add a strong
`INITIAL_ADMIN_PASSWORD`, and restart: the `db-migrate` service creates the
`admin` account if none exists yet.

### Single-node K3s (`k3ssetup/`)

Site-specific values moved out of the repository into a local env file
(`TESTLOOKUP_K3S_ENV`, template `k3ssetup/k3s.env.example`). Before
your next deploy, create that file with at least the host your install serves
(`K3S_HOST`) and any registry address you used; put the AI provider settings
your overlay used to carry into a site patch (`K3S_PATCHES_DIR`). If the file
is missing, the deploy stops before changing anything because the host would
change. The `make k8s-stop-homelab` / `k8s-restart-homelab` targets were
removed (their scripts were never in the repository).

The path itself was renamed from `homelabsetup/` and `k8s/overlays/homelab/`
to `k3ssetup/` and `k8s/overlays/k3s/`: run `./k3ssetup/deploy-k3s.sh` (was
`deploy-homelab.sh`) and `make k8s-deploy-k3s` (was `k8s-deploy-homelab`), and
point any script of your own at the new paths. Nothing else needs to change:

- `TESTLOOKUP_HOMELAB_ENV`, `~/.config/testlookup/homelab.env` and
  `HOMELAB_NODE<n>_PASS` are still read when their new names
  (`TESTLOOKUP_K3S_ENV`, `k3s.env`, `K3S_NODE<n>_PASS`) are not set;
- an existing `homelabsetup/.homelab-credentials` is still used (git leaves
  the ignored file in place), so no second admin password is generated;
- the rendered manifests keep every resource name, so the next deploy
  updates in place (only comments inside two ConfigMaps change).

### Kubernetes, Terraform and dev-login defaults

- **`testlookup-secrets` is no longer rendered** by `k8s/base` (it held placeholders). Create the Secret before `kubectl apply -k`, as the deploy guide and `scripts/deploy-k8s.sh` already required. The Secret in your cluster stays: `kubectl apply -k` deletes nothing it no longer renders unless you apply with `--prune`.
- **Backend and worker egress excludes the cloud metadata service.** If those pods get cloud credentials from it (an EC2 instance role, GKE Workload Identity, an Azure IMDS managed identity), add an egress rule for it to `allow-backend` and `allow-workers` in your overlay; see [network policies](docs/operations/deploy-kubernetes.md#network-policies). IRSA, EKS Pod Identity and Azure Workload Identity are not affected.
- **`public_access_cidrs` is required** by `infra/aws/terraform`: set your office or VPN CIDRs in your tfvars file (Terraform asks for it otherwise). To keep the old, internet-wide endpoint, set `["0.0.0.0/0"]` explicitly.
- **`DEV_AUTO_LOGIN_ENABLED` defaults to `false`.** The development stacks write `true` to `.env`, so `make dev`, `make dev-lite` and Codespaces are unchanged. If you start the API another way and use Quick Login, set `DEV_AUTO_LOGIN_ENABLED=true` with `APP_ENV=development`.
- **The dev-lite MongoDB requires a password** (`MONGO_USER`/`MONGO_PASSWORD` from `.env`, as in `docker-compose.yml`). MongoDB creates the user only on an empty volume, so remove the old MongoDB volume once, which deletes the local test logs (PostgreSQL's volume stays): `make dev-lite-stop`, `docker volume rm testlookup_lite_mongo_data`, then `make dev-lite`. An `.env` from before `MONGO_PASSWORD` existed needs it added (`scripts/gen-dev-env.sh` writes it for a new `.env`).

### Go reporter module path

The Go reporter's module path is `github.com/test-intelligence/testlookup/client/go`; it was `github.com/testlookup/testlookup-go`, which nothing served, so every user had a `replace` directive pointing at a clone. Rename the path in your `go.mod` (`require` and `replace`) and in your imports:

```go
import "github.com/test-intelligence/testlookup/client/go/testlookup"
```

You can drop the `replace` directive and run `go get github.com/test-intelligence/testlookup/client/go@main` (or `@vX.Y.Z` once `client/go/vX.Y.Z` is tagged); keep it if you build from a clone or from your server's SDK Downloads ZIP.

### Install locations

`install.sh` and `docker-compose.release.yml` now use
`github.com/test-intelligence/testlookup` and
`ghcr.io/test-intelligence/testlookup`. An install created with the old
namespace keeps working only while those images exist; set
`TESTLOOKUP_IMAGE=ghcr.io/test-intelligence/testlookup` in `.env`.
