# Testing and release verification

[Documentation home](../README.md)

The repository combines behavior tests, architecture/contract guards, browser tests and deployment checks. A passing unit suite cannot establish deployed queue connectivity or model accuracy. What the documentation checks cover is in [verification](../maintainers/verification.md).

Browser CI and the required exploratory regression lane own a Vite server in the Playwright process. Startup refuses an occupied port 4179; teardown awaits server shutdown. This avoids shell process-tree termination hangs on Windows. `npm run test:e2e:ci` first runs startup, port-release and occupied-port controls; run those alone with `node --test scripts/test-playwright-server.mjs` from `frontend`.

## Test map

| Layer | Location and purpose | Typical command |
|---|---|---|
| Backend unit/regression | `backend/tests`, mocked services and targeted local databases | From backend: `python -m pytest tests -m 'not integration and not live'` |
| Backend integration/live | `backend/tests/integration`, live-tagged tests | Run selected tests only with their explicitly configured disposable services |
| API on a running server | `backend/tests/running_server`, over HTTP only ([how to run it](#api-tests-on-a-running-server)) | From backend: `python -m pytest -c tests/running_server/pytest.ini tests/running_server` |
| Frontend unit | Colocated Vitest tests under `frontend/src` | `npm test` from frontend |
| Frontend type/build | TypeScript and Vite | `npm run type-check`, `npm run build` |
| Browser E2E | `frontend/tests`, Playwright configs | `npm run test:e2e:ci` or explicitly configured live target |
| Exploratory bug regressions | [45-case required browser lane](exploratory-e2e-regressions.md) | `npm run test:e2e:regression`; no retries or skipped cases |
| CLI | `cli/tests` | `python -m pytest cli/tests` with CLI installed |
| Client SDK | `client/tests` and language-specific packages | Python pytest plus each language's build/test instructions |
| MCP | `mcp/tests` | `python -m pytest mcp/tests` with MCP dependencies |
| Architecture ratchets | `scripts/quality_gate.py`, baseline files and self-tests | `python scripts/quality_gate.py` |
| Image/deployment | `scripts/release`, Compose/Kustomize contracts | `python scripts/release/check_image_drift.py` |
| Documentation | Generated references, links, schemas and Mermaid | [maintenance commands](../maintainers/maintenance.md) |
| AI quality | Agent/decision eval suites, manifests and golden fixtures | Select the exact offline/mock/live evaluator; preserve provenance |

Backend pytest sets `TESTING=true`, disables OTel and supplies a non-routable placeholder DB URL when unset. This allows imports; it does not create a real database or prove every test is service-free. Integration/live markers are assigned by config/hooks. Inspect fixtures before running large suites against any external infrastructure. Separate SDK/MCP/CLI test runs can avoid Python import-path collisions.

The backend CI job measures PR drafting and background test case imports on a fresh PostgreSQL database, then appends coverage from the full backend suite on the same checkout. Both runs must pass, the PostgreSQL subset must run without skips, and combined coverage must reach 94%. The protected PostgreSQL suite and migration rollback checks run independently.

### API tests on a running server

`backend/tests/running_server` holds 170 tests that know TestLookup only through its API. They cover what a mocked service cannot show: the same facts on every view of a run, live runs, upload receipts and repeated deliveries, report formats, API keys and agents, redaction, and who may read or change what. Three sweeps take their routes from `docs/reference/openapi.json`, so a new route that names a project is asked as an outsider and with another project's key from its first pull request.

The CI job **Backend — API tests on a running server** starts the API and a Celery worker from the checkout, with PostgreSQL, MongoDB, Valkey and the S3 store, and runs all of them. The unit run (`pytest tests/`) does not collect this folder.

To run them yourself, start a development server and a worker with `DEV_AUTO_LOGIN_ENABLED=true`, then from `backend/`:

```sh
export TESTLOOKUP_TEST_SERVER=http://127.0.0.1:8000
python -m pytest -c tests/running_server/pytest.ini tests/running_server
```

Name one file in place of the folder to run a part. Use a throwaway server: the tests sign in as administrator, switch settings of the whole instance for a moment and create people, projects and runs. Only an address on this machine is accepted, and without `TESTLOOKUP_TEST_SERVER` the run fails rather than skips.

A few tests name a public issue in a comment where they leave something out. Add that part back when the issue is fixed.

## High-value regression scenarios

Ingestion should test duplicate/concurrent delivery, malformed and empty reports, expanded archive limits, cross-project denial, source identity collision, partially rejected rows and parameter-boundary batch sizes. Live flows should test missing completion, multiple API processes, auth revocation, ordered fan-out, materialization recovery and producer retry.

Agent tests should cover frozen plan/authority changes, lease loss, checkpoint eligibility, budget/deadline handling, child queue starvation, cancellation, bounded retries and deterministic terminal report behavior. Report tests should cover rejected/superseded authority, pending draft exceptions, export/search/notification/MCP consumers and review changes before delayed delivery.

Release/test management tests should cover evidence floors, aggregation denominators, attribution windows, current-decision uniqueness, stale overrides, lifecycle concurrency and tenant boundaries. Test happy-path responses alongside negative credential/scope/stale-version cases; source-text guards alone are not a substitute for behavior.

## AI-native pilot verification

The pilot covers evidence-first failure triage, grounded Draft review, and
Jenkins intake with advisory release evidence. Use disposable projects and
deterministic provider fixtures in PR checks. Record the role, project,
provider mode, source SHA, applicable flags and outcome for each check.

| Workflow | Focused verification | Candidate evidence |
|---|---|---|
| Failure triage | `backend/tests/test_triage_evidence.py`, `TriageEvidencePanel.test.tsx`, `triage-evidence.spec.ts`, `TL-AI-002`, `TL-AI-003`, `TL-AI-004` and `backend/tests/integration/test_model_claims_fall_back_to_facts_postgres.py` | Read a failed test from its persisted run, verify scope and provenance, and exercise unavailable history without starting a model call. `TL-AI-003` grades stored history built from hint-classified analyses and corrections. `TL-AI-004` follows feedback identity, a budget stop, cancellation and refused retries. Both recheck access after a membership is removed. At pull-request time, `test_model_claims_fall_back_to_facts_postgres.py` asks for an analysis against a stand-in model on a real socket that answers, refuses, stalls, cannot be reached, has an address the policy refuses, or never answers in the asked form. A category only the model vouches for must be kept for review and not put on the test. An outage must leave the rules engine's answer, labelled as a fallback with a short reason code and none of the error's text. The stored analysis and the evidence panel must read the same through each fault. No release journey shows this on a running stack. |
| Grounded Draft | RAG project-scope tests, lifecycle review integration, `TL-TCM-002` to `TL-TCM-010` and `reviewed-generation-draft.spec.ts` | Read the saved Draft and citations after reload. Use two authorized actors to exercise disposition and the separate case lifecycle. Hold one admitted generation across a pause and confirm a fresh request is refused. `TL-TCM-004` accepts, rejects and batch-accepts generated Drafts, then takes one through review by a second person, activation and re-review after an edit. `TL-TCM-005` makes a source sync fail once on purpose and reads the source until the worker's retry has synced it. `TL-TCM-006` generates from a selected stored document and refuses a wrong-project, missing, or archived one; a Draft whose source changed is marked stale. `TL-TCM-007` turns a pasted description into a Draft with the documents feature off. `TL-TCM-008` makes the fixture's model and index refuse, stall and disappear, and checks the refusal, its time bound and that stored Drafts read back unchanged. `TL-TCM-009` checks that pasted text, prompts and evidence are in no service log line other than the development profile's statement echo, which a production install does not write. |
| Jenkins and releases | CLI upload and release commands, advisory read service tests and `TL-CLI-004`/`TL-CLI-005`/`TL-CLI-007`/`TL-GATE-003`/`TL-GATE-004`/`TL-GATE-005`/`TL-GATE-006` | Reconcile the exact receipt and commit, exercise conflicting replay, revoke the upload key while its receipt is pending, and compare stored release decisions across complete, missing, stale and mismatched evidence. `TL-GATE-004` follows one CLI upload from its receipt to the release evidence and compares the CLI's output with the API's. `TL-GATE-005` compares the evidence's suite counts with the report file, the run's stored test list and the decision. `TL-GATE-006` reads one stored decision through the API, the CLI and the MCP server, as a member and as someone outside the project. `TL-CLI-007` has other members of the project read a paused upload's receipt, resume it and replay it with a new key after the sending key was revoked, and ends on one stored run. At pull-request time, `test_release_decision_client_bodies_postgres.py` keeps one file of the API's real answers, and the CLI and MCP tests replay that file. |

### Two projects holding the same names

Each workflow has a positive case and a refusal case on one fixture set: two
projects of the same QA lead, `project` and `second_project`
(`e2e-runner/live/conftest.py`). Nobody else is a member of either until a
journey adds them, so a person added to the first is outside the second. Both
projects hold the same names, so a read that ignored the project would find
the wrong row.

| Workflow | Positive case, in the member's own project | Refusal case, for the same name in the other project | Journeys |
|---|---|---|---|
| Failure triage | The member reads the triage evidence of a failed test from its stored run. | The same-named failure answers 403 with no evidence, and its run answers 404. Stored history of the same test name in the other project is not read into this project's evidence. | `TL-ROLE-004`, `TL-AI-002`, `TL-AI-003` |
| Requirement to reviewed test | The member finds the case that carries the requirement key, claims the review and approves it. | The same-titled case answers 403 on its detail, history, allowed transitions, requirement links, list, a new link and a review claim. Its lead reads it unchanged, still waiting for review. | `TL-ROLE-004` |
| Jenkins upload to advisory release evidence | The project's key uploads a report in Jenkins context, the lead records a decision, and the member reads evidence that names that run. | The same key is refused an upload aimed at the other project (CLI exit 4), which stores no run. The same-named release's evidence and standing verdict answer 403, and its lead still reads it as never evaluated. A run of the other project is refused as one side of a comparison. | `TL-ROLE-004`, `TL-FLAKY-002` |

`TL-ROLE-004` covers the three rows in one journey with one member. It uses a
manual case for the middle row. The generated path, from an indexed
requirement and a held valid model response to a saved Draft, is `TL-TCM-003`
in one project, and `TL-TCM-004` takes generated Drafts through review.

Reviewer membership is checked against a real database at pull-request time
in `backend/tests/integration/test_review_decisions_need_the_project_role_postgres.py`.
It gives each person an instance role and a project role and checks that the
lower of the two decides who claims a review, who withdraws another
person's request or releases another person's claim, who retires, archives
or reinstates a case, and who approves their own case. It covers a person
who is a lead on the instance and a tester in the project, the same person
in a second project where they are a lead, a project role changed between
two requests, a lead of the instance who only views the project, and a
person with no membership. `TL-ROLE-004` does not repeat it: its member
holds the same role on the instance and in the project.

A lost upload answer has its own journey, `TL-CLI-008`, described in the
[release runner's README](../../e2e-runner/README.md). It keeps five facts
apart: the producer's exit code, the exit code of the job that lost the
answer, the receipt's state, the stored counts and the release verdict.

For advisory run comparison, run the labelled backend cases
(`backend/tests/test_run_advisory.py`), the brief unit test
(`frontend/src/components/runs/runAdvisoryBrief.test.ts`), the browser copy brief
cases (`frontend/tests/ci-e2e/run-compare-advisory.spec.ts`) and `TL-FLAKY-002`
(`e2e-runner/live/test_run_compare_advisory.py`). For the signal review summary,
run `backend/tests/test_pilot_signal_review.py`. The
[advisory evidence guide](../architecture/advisory-run-evidence.md) records what each
signal and insufficient result means.

Who may call the pilot's routes is kept as a record.
`backend/tests/integration/test_pilot_route_authorization_record_postgres.py`
asks 23 routes of the three workflows as 19 callers, through the real
application on PostgreSQL: seven people on a session (each rank, a QA engineer
who is a viewer in the project, a person outside it and an administrator),
nine API keys (by scope, one bound to another project, a revoked one, an
expired one and one whose owner left the project) and three AI agents. The
status and refusal text of all 437 answers are stored in
`golden/pilot_route_authorization_record.json` with each caller's role,
membership, credential, scopes and grants and the flags that were on, and a
changed answer fails the pull request. Further cases check that a refused
write stored nothing and that a stored one names its caller. The record is of
this test profile. It does not show which roles, keys and agents a deployment
has in use; record those for the approved profile itself. `TL-ROLE-003` asks
the same question on the disposable stack through the API, the CLI and the
MCP server, for a project key and an AI agent's key. An agent's key that one
route accepts is not accepted by the next one: of the routes that take test
results, only `POST /api/v1/stream/ingest` reads the agent's `run.ingest`
grant, and the MCP server takes no API key at all.

Run focused frontend specs under the CI Playwright configuration. That lane uses
mocked API data and verifies client behavior. Run the disposable release
campaign using verified upstream image digests after merge. Use the checked-in
fixture providers and the release runner's existing promotion result.

Record the same-candidate regression, upgrade and disable/recovery evidence
with its image and manifest digests. Confirm the sealed profile with prestaged
weights and permitted platform storage, then separately test the model-unavailable
state. Use frozen pilot data and owner-approved thresholds for model quality,
latency, cost and reviewer effort. Qualification and pilot enablement each
require their own evidence on the intended build and profile. Use the
[pilot evidence packet](../../e2e-runner/README.md#prepare-the-pilot-evidence-packet)
to check matching artifacts and recorded recovery outcomes. The checker requires
a first-attempt pass of `TL-AI-002`, `TL-CLI-004`, `TL-CLI-005`,
`TL-DEPLOY-001`, `TL-GATE-003`, `TL-TCM-001`, `TL-TCM-002` and `TL-TCM-003` in
the same results.

## CI and deployment evidence

### Test-case import regressions

The December exploratory import findings have controls at the parsing and persisted-data layers:

| Finding | Regression obligation |
| --- | --- |
| C1: numbered multiline steps | LF/CRLF boundaries, ordinary semicolons and continuation text, step ordering, and Steps JSON precedence |
| C2: requirement link boundaries | Odd/even trailing backslashes, embedded semicolons, legacy file spelling, all link types, CSV/Excel export and committed link-set equality |
| C3: severity warning | Preview names the lowercased value, standard values need no warning, and export agrees with committed data |
| C4: literal apostrophe edit | Preview identifies the change, exactly one saved version, unchanged exports remain unchanged, and undo restores the original text |

From `backend/`, run the focused controls:

```sh
python -m pytest tests/test_test_case_import_exploratory.py tests/test_test_case_file_columns.py tests/test_test_case_import.py tests/test_test_case_import_upsert.py tests/test_test_case_export_v2.py
python -m pytest tests/integration/test_test_case_import_exploratory_postgres.py
```

The second command needs the disposable PostgreSQL lane described above, migrated to head, with `TESTLOOKUP_POSTGRES_TEST_DSN` and the application's `DATABASE_URL` pointing to that same test database. Configure the lane's disposable cache and MongoDB services too. It runs 16 combinations of CSV/Excel and direct/worker imports. Each database assertion uses a fresh session. The object store and task dispatch are deterministic substitutes; the routes, worker, export, versioning and undo are real. It does not claim deployed-browser or real-broker coverage. CI includes this module in both the PostgreSQL integration inventory and the PostgreSQL coverage lane.

The protected PostgreSQL suite retains `integration-results.xml` in the `postgres-integration-results` artifact for 14 days, including failed runs. Use its test names and tracebacks to diagnose failures without downloading the full SQL log.

[CI workflow](../../.github/workflows/ci.yml) runs multiple jobs including quality ratchets, image pin/drift checks, package tests/builds and docs validation. Release and deployment workflows have separate credentials, image/provenance and environment requirements. Some expensive queue/large-ingestion proofs are manually selectable workflow inputs; their existence does not imply they run on every commit.

### Which jobs a pull request runs

The CI workflow starts for every pull request to `main`. Its first job, **CI — Change classification**, lists the paths the pull request changes and compares them with the `paths-ignore` list under `push` in the workflow: root-level `*.md`, `CHANGELOG.md` and `qa/**`. `*` does not cross `/`, so Markdown under `docs/`, `user-guide/` or a component folder is not on the list.

| Changed paths | Scope | Jobs that run |
|---|---|---|
| Only root-level Markdown or `CHANGELOG.md` | `docs-only` | The two policy jobs; every other CI job is skipped |
| Only files under `qa/` | `qa-only` | The two policy jobs; every other CI job is skipped |
| Only paths from the two rows above | `docs-and-qa-only` | The two policy jobs; every other CI job is skipped |
| Anything else, or a change the classifier cannot judge | `full` | Every job |

The Docs, secret scan and DCO workflows are separate and run as before. A renamed file counts under both its old and its new path. The list is read from the base branch, so a pull request cannot widen the rule that judges it. A classifier that fails skips nothing: the jobs run and the policy result fails.

**CI — Policy result** checks the classifier, the individual jobs listed in `REQUIRED_JOBS`, the combined Linux visual regression result, the exploratory defect regression lane and the API tests on a running server. The visual shards keep their own check names. A failed or cancelled shard or regression lane blocks the policy result. Full runs require success for every policy check. Documentation and QA changes may skip the checks after a successful classification. A missing result always fails the policy. Other jobs, such as the JS SDK build, report separately. Check the full workflow before approving a release.

The classifier and verdict live in `scripts/ci_policy.py`. Run `python -m pytest scripts/test_ci_policy.py` to exercise the trigger matrix against the workflow file.

A skipped job satisfies a required check, which is what lets a documentation-only pull request merge. It also means a run cancelled during classification leaves the required jobs skipped although nothing was decided. Requiring **CI — Policy result** closes that case, and it is a repository setting that only an owner can change: in Settings, Rules, Rulesets, open the `main` ruleset and add `CI — Policy result` to the required status checks with GitHub Actions as its source. Keep the existing checks. Add it after the check has reported on a pull request, because a required check that nothing reports blocks every merge. An open pull request whose last CI run is older than this job shows the check as expected until it gets a new run.

A push to `main` or `develop` is filtered by `paths-ignore` before the workflow starts, and a manual run executes every job.

For a release, identify the exact source SHA, images/digests, migration head, selected deployment topology, worker queue proof and full representative ingest → persist → analysis → review → report journey. Archive evidence with timestamps and environment, and state mock/offline vs live provider clearly. Evidence recorded for an earlier SHA is not proof for a new one.
