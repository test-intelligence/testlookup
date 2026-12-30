# TestLookup release checks

The regression inventory covers thirteen journeys, J01 to J13. `catalogue.yaml` holds 55 case IDs across them: 24 P0 and 31 P1. With the role, format and framework expansions, a regression or full run on the disposable stack records 90 cases: 59 P0 and 31 P1. The disposable suite exercises onboarding, ingestion, triage, AI review, failure investigation, release decisions, quarantine, membership, test management, administration, search and streaming. A separate installation and rollback drill supplies the thirteenth journey. Each case has a stable ID in `catalogue.yaml`. An unexecuted required check remains visible in the release decision.

## Report ingestion coverage

| Path through TestLookup | Inputs exercised | What the check observes |
| --- | --- | --- |
| Browser upload form | JUnit XML, TestNG, NUnit 3, TRX, xUnit v2, pytest JSON, Robot XML, Playwright JSON, Cypress/Mochawesome, Allure and Cucumber JSON | Each native producer file goes through explicit format selection and automatic detection. The receipt, run, selected project, persisted names and status counts must agree. |
| Browser archive upload | ZIP of native Allure results and a multi-file selection of JUnit and Robot | The form and worker unpack the reports and materialize the expected tests. |
| CLI file upload | All 11 native formats listed above, one required result per format | The installed `testlookup upload file --wait` command returns a successful receipt. The stored build, project, leaf names and status counts must match the producer. |
| Python SDK | pytest plugin and Robot Framework listener | Real framework execution and completed build readback. |
| Java SDK | JUnit Jupiter 5, JUnit Jupiter 6 and TestNG | The release fixture loads the repository's reporter JAR in each framework. |
| JavaScript/TypeScript SDK | Jest, Mocha, Playwright, Vitest, Cypress and Cucumber.js | Each runner loads its own adapter from the locally built SDK and reports a deliberately passing and failing case. |
| Go SDK | Go testing package | A compiled test binary reports through the SDK's testing helper. |

The .NET producers generate native NUnit, TRX and xUnit files for the browser path. Producer versions, inputs and regeneration instructions are in [native report fixtures](fixtures/native/README.md). The SDK producer sources are in [reporters](reporters).

The container image prepares native dependencies during the build. To run the disposable checks from an external test host, use Node, npm, Go, JDK 17 and Maven with the Python and Playwright dependencies below, then run `python e2e-runner/reporters/prepare.py`. Keep the prepared fixtures and Cypress binary cache available to that runner. Each execution creates its own named project for readback.

## Run a disposable candidate with Podman

Use Python 3.12, PyYAML 6.0.3, Git, Podman with a working Linux engine, and a Compose provider. Use the release-manifest.json from the successful upstream main CI run for the intended full SHA. It contains source_sha, version, and digest-qualified backend, frontend and MCP references. The launcher validates it with the repository's release manifest validator. The isolated runner bundles Node 26.13.0, Python 3.12.3 and Playwright 1.64.1. The initial image build requires package registry access.

```sh
python -m pip install PyYAML==6.0.3
python e2e-runner/launch.py --env ephemeral --tier smoke --manifest /path/to/release-manifest.json --out /path/to/results/rc-smoke
python e2e-runner/launch.py --env ephemeral --tier regression --manifest /path/to/release-manifest.json --out /path/to/results/rc-regression
```

Use a new output directory each time. The launcher builds the runner, provisions a randomly named project, waits for migrations and services, completes the generated local admin's forced first sign-in, runs on the private network, and removes the project and volumes in a finally block. On Windows the engine's reported forwarded port can be unreachable for an internal network. Running the browser in the same network also tests the deployed nginx route. The checked-in Compose template is the source of the stack layout. Environment credentials are generated in a temporary directory and isolated from the user's existing deployment.

The equivalent Make command is `make e2e-release ENV=ephemeral TIER=regression TL_MANIFEST=/path/to/release-manifest.json E2E_OUT=/path/to/new-results`. Podman is the default. The deployment drill uses a second disposable stack with an independently verified previous main build. See the [upgrade drill instructions](upgrade_README.md) for baseline selection and snapshot verification.

## Run a shared target

Install the matching client and browser dependencies first. Use a virtual environment so the MCP SDK matches the server source.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r e2e-runner/requirements-lock.txt
python -m pip install --no-deps ./cli
(cd frontend && npm ci && npx playwright install chromium)
export TL_API=https://your-test-host.example
export TL_WEB=https://your-test-host.example
python e2e-runner/launch.py --env k3s --tier regression --manifest /path/to/release-manifest.json --out /path/to/results/k3s-rc
```

In PowerShell activate with `.\.venv\Scripts\Activate.ps1` and assign environment variables with `$env:TL_API` and `$env:TL_WEB`. For Compose use separate backend and frontend origins. For an external deployment use `--env external`. Supply TL_USER_VIEWER and TL_TOKEN_VIEWER, and corresponding pairs for TESTER, QA_ENGINEER, QA_LEAD and ADMIN via a credential manager. Values must identify dedicated test principals. The runner compares /auth/me to both the expected username and role. Missing values appear as BLOCKED. Shared runs use read-only requests and open the public login form.

## CI and K3s

Every new stable release tag (`vMAJOR.MINOR.PATCH`) starts the repository's `Promote verified release` workflow. After tag and CI manifest validation, the image scan and functional regression jobs run independently. Regression creates a disposable Podman deployment, exercises its five test roles, uploads HTML, Markdown, JSON and JUnit results, and removes the stack. Open the workflow run's summary for the decision. Promotion requires both jobs and checks the tested manifest hash. The trigger takes effect for tags pointing to commits that contain these workflows.

GitHub Actions and Jenkins use `e2e-runner/release_campaign.py` for every regression and full verification. Each run selects the nearest eligible distinct ancestor with a successful main CI build and an unexpired verified-images archive. The upgrade rehearsal uses its own disposable Podman stack. The ordinary journeys run on a fresh candidate stack even if baseline selection or the upgrade fails. Both outcomes feed the same JSON, JUnit, HTML and Markdown release decision.

An example declarative pipeline is [`Jenkinsfile.release-e2e`](Jenkinsfile.release-e2e): point a Pipeline job's Script Path at `e2e-runner/Jenkinsfile.release-e2e` (it runs from the repository root), and rename the agent label and credential id below to your own. The Jenkins agent labeled `podman` needs Python 3.11+, PyYAML, Git, the GitHub CLI, a working Podman Compose provider and registry pull access. Configure the checkout with full candidate ancestry, supply the upstream verified manifest and SHA, and install the Credentials Binding, HTML Publisher and JUnit plugins. Create the Jenkins Secret text credential `testlookup-release-actions-read` with read access to repository contents and GitHub Actions artifacts for `test-intelligence/testlookup`. The job binds it to `GH_TOKEN` for baseline discovery and verification. Private operator files remain in a temporary directory. Jenkins publishes the four public reports.

The GitHub workflow accepts a verified source SHA through dispatch or workflow_call. The nightly workflow runs the same verification on the newest `main` commit whose CI has passed, with the journeys of that commit. Its run summary names the commit. Promotion requires a passing functional decision for the candidate manifest hash.

For a shared target, set TL_DEPLOYMENT_IMAGES to a read-only JSON file containing one observation per component. Each entry includes component, candidate (the full manifest reference), running (the observed image ID), and children (verified platform digests from that candidate's registry index). Missing evidence or a digest mismatch blocks promotion.

For the in-cluster Job, build the image in this directory with repository root as context and publish it to your own registry. Supply its immutable digest, candidate ConfigMap, credential Secret and results PVC. Render the template below with the environment values set in the shell. Review the generated namespace, image and mount names before creating the Job.

```sh
envsubst < e2e-runner/job.yaml > /tmp/testlookup-release-job.yaml
kubectl --context "$K3S_KUBE_CONTEXT" -n "$K3S_NAMESPACE" create -f /tmp/testlookup-release-job.yaml
```

Template inputs are RUNNER_DIGEST_REF (repository@sha256:digest), TL_WEB, TL_API, MANIFEST_CONFIGMAP (contains release-manifest.json and the observed deployment-images.json), TEST_SECRET_NAME, RESULTS_PVC and a fresh RUN_ID. This template targets the persistent deployment's read-only lane.

For write journeys, give each concurrent release campaign its own disposable namespace and datastores. The AI test temporarily changes deployment-wide offline mode, and the private receiver exercises a one-shot Jira timeout. Configure the five test principals and allow `testlookup-mcp:8002` in the MCP service's host settings. Install fixtures once before starting the Job. Use the same namespace and UID that the deployment created. If a write Job is interrupted, recreate its disposable environment for the next run.

```sh
python e2e-runner/fakes_k8s.py --context "$K3S_KUBE_CONTEXT" --namespace "$K3S_NAMESPACE" \
  --namespace-uid "$K3S_NAMESPACE_UID" --manifest "$VERIFIED_MANIFEST"
test "$(kubectl --context "$K3S_KUBE_CONTEXT" get ns "$K3S_NAMESPACE" -o jsonpath='{.metadata.uid}')" = "$K3S_NAMESPACE_UID" || exit 1
export TL_WEB=http://testlookup-frontend TL_API=http://testlookup-backend:8000
envsubst < e2e-runner/job.yaml | kubectl set env --local -f - TL_TARGET=ephemeral \
  TL_MCP=http://testlookup-mcp:8002 TL_FAKE_URL=http://release-fixture:8080 -o yaml | \
  kubectl --context "$K3S_KUBE_CONTEXT" -n "$K3S_NAMESPACE" create -f -
```

The Job writes its results to the named PVC. Run the Kubernetes upgrade drill
in its own disposable namespace and use `merge_upgrade.py --platform kubernetes`
to combine both results for the same candidate. Pass the Job container's actual
exit code as `--suite-exit` and the operator's actual exit code as
`--operator-exit`. The merge records an ordinary exit of 1 separately when the
upgrade is the only pending obligation. Promotion still requires the verified
upgrade result and the combined release verdict.

The Job has no worker hold. Only `ephemeral.py` serves `TL_CONTROL_DIR`, by
freezing the `worker` container of its own Compose project. On Kubernetes
**TL-CLI-005** therefore reports BLOCKED and the regression verdict is NO_GO.
The pilot readiness checker needs a first-attempt pass of TL-CLI-005, which
this lane does not produce.

## Repeat independent campaigns

To check whether results hold across fresh stacks, set `repeat` to `2` or `3` when dispatching **Release functional verification**. Use `regression` or `full` for release evidence. The equivalent command on a runner with Podman and access to the verified images and Actions artifacts is

```bash
python e2e-runner/release_campaign.py --manifest /path/to/release-manifest.json \
  --tier regression --repeat 3 --out /path/to/new-results
```

Every iteration uses the same verified candidate manifest and starts a fresh campaign, including its previous-build upgrade and rollback rehearsal. An iteration failure leaves the remaining iterations running and keeps the overall result failed. The output directory must not exist yet. Its root holds `iterations.json` and `summary.md`, both rewritten after each campaign, and no `results.json`, `index.html` or `release-junit.xml`. Each campaign's reports are under `iterations/run-NN/`. `iterations.json` records `source_sha`, `manifest_hash`, `tier`, `requested_iterations`, an overall `verdict` (`IN_PROGRESS`, then `GO` only if every campaign passed, otherwise `NO_GO`) and one row per campaign with `exit_code`, `verdict`, `status` (`PASSED`, `FAILED` or `BLOCKED`) and `reason`. A campaign is `BLOCKED` when it left no readable report, or its report names a different tier, target, manifest, build or image set. The command exits 0 only for `GO`. The workflow gives a repeated run 360 minutes and adds `iterations.json` and the `iterations/run-NN/` reports to the `release-functional-evidence` artifact. Nightly and promotion runs use one campaign.

On the disposable stack the private network's name service can fail for a moment when a container joins or leaves it. Hosted repeat runs showed three effects: a runner request failing with "Temporary failure in name resolution" during a worker hold, a 503 from `auth/me` in the first seconds of a campaign, and a first-attempt failure of the public login case. The runner therefore waits, for up to a minute, until `/health/ready` has answered ready five times in a row before the first case (`settle` in `run.py`), and the live clients retry a connection that could not be opened (`connecting_transport` in `live/conftest.py`). A failed connect sent nothing, so the retry cannot repeat a request. Neither change retries a case or an answered request.

The worker runs a failed knowledge sync again, up to five times, and the source reads `syncing` with a `sync_error` while a retry is queued. It reads `failed` only when no retry follows. A journey that starts a sync waits with the `source_synced` fixture (`settle` in `source_sync.py`): `failed` fails the case at once, and a source that is being retried gets the time all five retries can take (about 18 minutes). A build from before this rule can read `failed` while a retry is queued, so use a build that has it. The case's public evidence line then ends with `source sync retried after <word>` or `source sync failed: <word>`. The word comes from the fixed list `CATEGORIES` in `source_sync.py`, for example `fetch_name_resolution`, `fetch_http_status`, `index_connection_refused` or `queue`; the error text stays in the private logs. A case that passed although one of its syncs needed a retry is `FLAKY`, not `PASSED`, and the note says after which failure. The policy counts only `PASSED` as a pass, so a `FLAKY` P0 case makes the campaign `NO_GO` and a `FLAKY` P1 case needs a waiver, as for a browser case that passed on its second attempt. **TL-TCM-005** makes two syncs fail on purpose and checks their retries inside the case. It records neither, so it stays `PASSED`, and the note in a report still means a retry that nobody planned.

## Read the report

For stability measurements on one disposable stack, add `--repeat 10` to the ephemeral regression command. Use `python e2e-runner/history.py /path/to/repeated-results --out /path/to/stability.json` to summarize completed runs of the same manifest, target and tier. The reported times cover test execution and exclude provisioning.

Start with index.html or summary.md, then results.json. Compare observed_build.revision with the verified manifest and check manifest_hash. Review each priority's blocked and retry counts. A retry pass is FLAKY. Local Playwright HTML, JSON, JUnit, client JUnit and private logs retain diagnostic detail under the run directory. Keep raw outputs private. Publish only public summary artifacts; use release-junit.xml for a sanitized CI test display.

## Prepare the pilot evidence packet

Run the existing disposable regression or full release campaign against the
verified candidate and verified previous release. Use its final merged
`results.json`, including the `TL-DEPLOY-001` upgrade and rollback proof.
Check the workflow provenance and archive the result with the immutable image
manifest before creating the pilot receipts.

Save a sanitized profile JSON object with `name`, `migration_head`,
`fixture_version`, `dependency_mode`, `egress_mode` (`sealed` or `allowed`),
boolean `flags` and `model_mode` (`disabled`, `local` or
`hosted`). Match the profile to the measured deployment, including whether
egress was sealed or allowed under the selected policy. If a model is enabled,
also record `model_arm` (`baseline` or `candidate`), `model_workflow`,
`model_config_sha256`, `model_corpus_sha256` and `model_rubric_sha256`.
A local model also requires `model_artifact_sha256` for its weights. The
selected arm's settings hash and source revision must identify the tested
configuration and this candidate. Use the complete measured evaluator report.
The pilot verifies held-out case counts, measurements against the recorded
thresholds and reconciled serious-error counts for the selected arm. See the
[AI evaluation guide](../architecture/AI_EVALUATION.md).

Create a `receipts.json` object with integer `schema_version: 1` and a `checks`
object. Each check has `status: "PASSED"`, `source_sha`, `manifest_sha256`,
`profile_sha256` and `evidence_sha256`. Hash the original file bytes with
`sha256sum` or `Get-FileHash -Algorithm SHA256` and store lowercase hex.

| Check | Evidence |
| --- | --- |
| `release_profile` | The supplied merged `results.json` digest, recorded by the operator who checked the deployed profile. |
| `disable_recovery` | A JSON file beside the receipts, named by `evidence_file`. Use the recovery record described below. |
| `offline_boundary` | Required for sealed profiles. Set `evidence_file` to the operator's offline observation record beside the receipts. |
| `model_evaluation` | Required for an enabled model. Set `evidence_file` to the measured evaluator report beside the receipts. |

The recovery record is a JSON object with integer `schema_version: 1`,
`evidence_kind: "operator_disable_recovery"`, `status: "PASSED"`, and the same
`source_sha`, `manifest_sha256` and `profile_sha256` fields as its receipt.
Record the operator-observed outcomes in its `outcomes` object. Each required
boolean is true only after observing the corresponding result on this profile.

| Outcome | Required observation |
| --- | --- |
| `new_work_refused` | Pause the chosen project-scoped entry points. For Jenkins, revoke only the pilot upload key. Confirm a fresh submission is refused. |
| `authorized_readback_preserved` | Read the original receipt/run, any retained report and the saved Draft as an authorized project actor. |
| `pending_work_reconciled` | Reconcile accepted receipt IDs and open work to a recorded terminal outcome or a supported retry with the original identity. |
| `manual_and_legacy_readback_preserved` | Verify manual case creation and the applicable existing report and case readers on the paused profile. |

In a sealed profile, use the same operator record format for
`evidence_kind: "operator_offline_boundary"`. Record
`allowed_storage_succeeded`, `denied_provider_contact_absent` and
`sanitized_degraded_outcome_observed` after running the positive and negative
controls in the [offline model pack runbook](../user-guide/offline-model-pack.md).
Retain the applicable network observations for both API and worker.

The recovery record also needs a boolean `receipt_pending_at_revocation`. Set it
to `true` only if an authorized read showed the accepted receipt in state
`pending` both before and after the key was revoked. Set it to `false` if the
receipt had already settled. The checker refuses a record without it and
repeats the value in its output, so the owner can see which kind of recovery
was observed.

For the Jenkins pause control, **TL-CLI-005** creates its own scoped key, asks
the orchestrator to hold this run's ingestion worker and waits for the
acknowledgement, then submits an upload. While the worker is held, the API can
answer 503 "Upload queue confirmation is unavailable" instead of 202; the test
then repeats the same request with the same `Idempotency-Key`, which is the
supported recovery, and requires every such answer to name the task that is
finally accepted. An independent project session reads
the receipt as `pending` before the key is revoked and again after. The
revoked key is refused for a new upload and for the receipt. The test then
asks for the worker's release and follows the same task and run IDs to one
persisted run. The hold is a file handshake in the directory named by
`TL_CONTROL_DIR` (`e2e-runner/worker_barrier.py`): `ephemeral.py` freezes and
thaws only the `worker` container of its own Compose project, through the
container engine, and thaws it if the runner exits during a hold. The worker is
frozen, not stopped, because a container that leaves the private networks can
leave Podman's name service slow for many seconds, and the API then cannot
confirm a queue write inside its limit. Without that directory the case reports
BLOCKED. During the operator rehearsal on the pilot profile, record the same
observations with the profile's own controls.

**TL-CLI-007** uses the same hold and asks who else may act on the paused
upload. One project key sends a report while the worker is held. The lead, a
QA engineer and a viewer of the project each read the same pending receipt. A
signed-in tester outside the project is refused it, and a task that does not
exist answers 404, so the two are told apart. The key is then revoked and is
refused a new upload, the receipt and a resume. The viewer and the tester are
refused the resume (`POST ingest/uploads/{task}/retry`), which needs the role
that may upload. The engineer, who did not send the upload, resumes it while
it is still held and is answered with the original task and run. After the
release the receipt settles on that run, stored once although the task was
queued twice, and a resume of the settled upload starts nothing. A key issued
afterwards for the same person sends the original request again and gets the
first receipt, a changed request under the same `Idempotency-Key` gets 409,
and the project holds one run for the build. It runs after every journey the
pilot readiness check requires, and the check does not require it. It does
not cover a resume by a key, a receipt whose stored report has expired, a
second key that belongs to another person, or the CLI.

**TL-CLI-008** uses the same hold for an upload whose answer never reaches
the job. The installed CLI uploads a failing producer's report through a
forwarder in the runner (`e2e-runner/lost_response.py`). The forwarder sends
every request on to the API unchanged, keeps the API's answer to the upload
for the test and closes the CLI's connection without a byte. The CLI exits
1, says the outcome may be uncertain, names its `--idempotency-key` and
prints no receipt. The receipt the API reserved, which only the forwarder
saw, reads `pending` for the project's lead. The job's key is then revoked:
the same command exits 3, and the receipt is the same task and run, still
pending. After the release a replacement key of the same account runs the
same command with the same idempotency key and is given the original task
and run, succeeded. Changed content under that key answers 409. The project
holds one run with the report's own counts and the Jenkins context, and the
release decision the lead then records names that run. Five facts are
asserted apart: the producer's exit code, the exit code of the job that lost
the answer, the receipt's state, the stored counts and the release verdict.
It runs after every journey the pilot readiness check requires, and the
check does not require it. It does not cover a request that never reached
the API, an answer lost by a real proxy or load balancer, a replacement key
that belongs to another account (an idempotency key is scoped to the
project, the account and the route), `upload dir`, or the browser's upload
form. The forwarder and the CLI's side of it are also checked without a
stack, against a stand-in API (`e2e-runner/test_lost_response.py`).

For grounded generation, hold the synthetic model response until the pause is
effective for the pilot project. Confirm a fresh request is refused, then
release the original response. Read the resulting Draft and its saved citations
as an authorized project actor and check that the Draft still follows the
normal review lifecycle. Use a separate request for readback.

The release fixture has the two controls this needs, both off by default and
reachable only on the disposable stack's private network. `POST
/_release/generation-hold` holds the next grounded generation at the model,
`GET` reports `entered` once the request is waiting there, and `DELETE`
releases it (an abandoned hold releases itself after two minutes). A grounded
prompt is answered with one Draft per evidence item, citing only that item.
`POST /_release/semantic-index` turns the fixture's Chroma routes from 503
into a small in-memory index for ten minutes, and `DELETE` clears it. Only
the `knowledge_chunks` collections answer queries.

For failure checks the fixture has two more controls, private and off by
default like the others. `POST /_release/model-fault` changes how the model
answers a generation prompt: with a status (`{"mode": "status", "status":
503}`, one of 429, 500, 502, 503 and 504), after a hold (`{"mode": "stall",
"seconds": 25}`, at most 60) or with text that holds no case list (`{"mode":
"malformed"}`). `GET` and `DELETE` report `hits`, the number of generation
prompts the fault answered. `DELETE` clears the fault, and an abandoned one
clears itself after two minutes. Other prompts, the embedder and the model
list answer as before. `POST /_release/semantic-index-delay` (`{"seconds":
50}`, at most 60) holds each query of the `knowledge_chunks` collections that
long and counts them the same way. A description with no evidence is answered
with one Draft named after its first line. The private Jira fixture accepts
an edit of an issue's summary and description (`PUT /rest/api/3/issue/{key}`),
under the rules of a new issue.

The file handshake of `TL_CONTROL_DIR` also answers one question about the
stack's logs: which of the `backend`, `worker` and `worker-children` services
logged a given token (`WorkerBarrier.services_logging`). `ephemeral.py` reads
the logs of its own Compose project and answers with service names only. No
log line reaches the test or the report. One request names at most 16 tokens
of 8 to 120 plain characters. The stack runs the product's development
profile, in which the database driver echoes every statement and its values
into the service log. A request therefore says which lines to read: all of
them, only that echo (lines that name the `sqlalchemy.engine` logger), or
every other line.

The fixture decodes the JSON description sent with the registered case
generation prompt before reading individual evidence records. The extraction
prompt shares the description format and stays outside the generation
controls. The older plain-text generation format is still accepted.

For J09, `results.json` records up to 64 `generation_events` per journey.
Each event carries an operation, HTTP status, fixed outcome category and,
when available, the request UUID and counts for chunks, proposals, created
IDs and citations. Use the UUID to find the service in `log_evidence`.
Prompt text, response bodies, task IDs and project IDs stay out of these
events. A returned count alone does not prove persistence. The journeys
read the stored records separately.

**TL-TCM-003** uses both controls on the disposable stack. It files one
synthetic requirement on the private Jira fixture, makes the fixture's model
route the embedder (the stack has no model file for the built-in one, and the
test leaves the fixture embedder in place), syncs the issue as a knowledge
source and checks it is retrievable. It then holds one admitted generation at
the model, pauses the project, sees a fresh request refused while the first is
still held, releases it, and reads the saved Draft, batch, coverage and review
lifecycle with a second actor. **TL-TCM-002** covers refusal and the manual
case.

**TL-TCM-004** uses the index control without the hold. The disposable
model uses a 16,384-token context so the input budget includes five Jira
headers, their five descriptions and JSON framing after reserving output.
The application still enforces its normal input limit. The journey files five
synthetic requirements, one knowledge source each, and generates one cited
Draft per requirement. It then follows what people do with generated Drafts.
The author accepts one with a correction, a second person rejects one with a
reason, and a batch accept takes two more. The corrected Draft goes through
the separate review with a stale version, two reviewers claiming at once, and
approval attempts by the author and by the reviewer who lost the claim. After
approval and activation it reads back the versions, the saved citation and the
review record, edits the active case and has it reviewed again. Last, it
turns review off for the project and activates an accepted Draft directly. It
runs after TL-TCM-003 and TL-TCM-002, and the pilot readiness check does not
require it. It does not cover the user interface, imported cases or a real
model, and it asserts nothing about activating a generated Draft that nobody
accepted.

**TL-TCM-005** makes a knowledge-source sync fail on purpose. The private Jira
fixture refuses the first read of one synthetic requirement with 503 and of
another with 429 (`POST /_fake/faults`, one request each). After the failed
attempt the source must read `syncing` with the reason, never `failed`, and
its history must hold one `retrying` attempt. The worker's own retry then
syncs it, about 30 seconds later: the history ends `synced`, the fixture was
read exactly twice, and the requirement can be retrieved. The wait that every
journey uses (`settle`) must report the retry by its category. As the control,
a source for an issue that does not exist must read `failed` at once, with one
`failed` attempt, and nothing may read the fixture for it again. The case adds
about a minute to a campaign. It runs after TL-TCM-003 and TL-TCM-002, and the
pilot readiness check does not require it. It does not cover a source that
fails on every retry (that takes more than 15 minutes), a failure after the
fetch, or Confluence and URL sources.

**TL-TCM-006** generates from a selected stored document. The product has no
upload route, so the journey uses a real object of its own project in the
knowledge bucket: the stored text of a requirement it synced first. A document
source with that key must sync to the same text, selected retrieval must
return only the document's chunks, and the Draft generated from the selection
must cite the document and nothing else. Four controls follow. Wrong project:
the same key, and a key that climbs out of its prefix, are refused for a
second project, and this project's source cannot be selected from there.
Unavailable: a document whose object does not exist must not sync, must keep
no stored copy, return no evidence and ground no generation, and a selection
that names one source that is not there is refused whole. Stale: a second
requirement is edited on the Jira fixture after a Draft was generated from it;
its next sync must mark that Draft and no other, a new selection must read
the new text, and dismissing the mark must leave the citation's own record.
Withdrawn: the archived document can no longer be selected, and the Draft and
its citation stay readable. No refusal may save a case or a generation batch.
It does not cover a file upload, a PDF or a DOCX, or the dialog. A hosted run
builds the product from `main`, so the journey cannot hold what a change to
the product adds in the same pull request. Two such rules are pinned by
regression tests on a real store instead: a missing object ends the sync in
one attempt, and an archive marks the Drafts that cite the source.

**TL-TCM-007** covers a description a tester typed or pasted, with generation
from documents off for the project. Without `persist` the proposed case is
not saved. With it the tester gets one Draft at version 1 with no citation,
and the queued route used by the dialog saves one more. The worker's batch
receipt must name the same new Draft the project owner reads back.
A viewer, a person outside the project and a description of two characters
are refused on both routes. It does not cover what the dialog shows or a
model that fails on this path.

**TL-TCM-008** checks how a generation from documents fails. After one cited
Draft is saved, the fixture's model refuses with 503, refuses with 429 and
answers with no case list. Each request must be refused with its own reason
inside fifteen seconds, after exactly one model request. With the model
timeout in Settings set to five seconds, a model that holds its answer for
twenty-five must be given up on at the bound, and an answer two seconds late
must still be accepted. An index that answers after fifty seconds must be
given up on at the product's thirty-second retrieval bound, and an index that
is gone must be refused at once; in both the model is never asked. After every
refusal the case and batch counts are unchanged, a fresh sign-in reads the
stored Draft, its history, its citation and its batch as they were, and a
person outside the project reads none of them. The journey saves the model
timeout back to its earlier value. It adds about a minute and a half to a
campaign. It does not cover a database or object-store outage, or a model
that fails partway through an answer.

**TL-TCM-009** checks that generation text stays out of the service logs,
apart from the development profile's statement echo.
Five unique tokens are put into a pasted description answered in the request,
one answered by the worker, the prompt of a saved generation, the prompt of a
generation the model refuses, and the indexed evidence. The orchestrator then
answers which services logged each one, reading the statement echo apart from
every other line. A line reaches the engine's log a moment after its service
wrote it, so the scan is repeated, for up to a minute, until the other lines
hold the id of the journey's last request: the scan has then read the
backend's log past every request before it. In those lines the refused
request's id must be found, and none of the five tokens may be. In the
statement echo the pasted text the backend stored must be found,
which shows the scan finds a token that is there. The echo exists because
this stack runs the development profile (`APP_ENV=development`); a staging or
production install does not write it, which
`backend/tests/regression/test_statement_echo_only_in_development.py` pins.
The journey does not show what a production install logs. It needs
`TL_CONTROL_DIR` and reports BLOCKED without it, as on the Kubernetes Job. It
does not cover the logs of the database, the object store or the model
server, or traces sent elsewhere.

All four run after every journey that the pilot readiness check requires, and
the check requires none of them.

**TL-TCM-010** reads what the three pilot workflows stored, before and after a
pause. It gives one project an analysis that a project hint classified (no
model is called for it) with a person's correction, a release whose one build
was uploaded by a project key and whose decision the lead recorded, a
comparison of two runs, and one grounded Draft with its citation, made the
way TL-TCM-003 makes it. It takes eleven reads as a project member: the
stored analysis, the triage evidence of the same test in a later run, the
release decision, its advisory evidence, the run comparison, the uploaded
run's tests, and the Draft with its citations, history, batch and coverage.
The pause is grounded generation switched off for the project and the key
revoked. A fresh generation is then refused with 503 and a fresh upload with
401. Each of the eleven reads must answer exactly as it did, read twice. A
viewer of the project reads the decision, the evidence, the Draft and its
citation. A signed-in tester outside the project is refused each read and
given only a `detail`; the two analysis reads refuse a tester for the role
alone, so the engineer's removal below is the check of the project there.
The project must hold the same runs, cases, analysis,
correction and decision as before, and the failure that was never analysed
must still have no analysis, so no read wrote one. A manual case written
during the pause is then sent for review by its author and claimed and
approved by the lead, and the generated Draft is unchanged by it. Last, the
engineer who read the records is removed from the project and is refused
each of the eleven reads, then added back. It runs after every journey the
pilot readiness check requires, and the check does not require it. It does
not cover the browser, legacy report generation, a release decision or a
Draft made by a real model, or a pause made by any other switch.

Pilot triage and advisory release evidence read existing records and create
no report jobs. Verify those reads on the paused profile. If the profile
also uses legacy report generation, identify its separate admission control
and reconcile any unfinished report under its existing identity.

Capture initial state, pause control, final state and stable IDs in private
operator notes. Record the named project, accountable operator, enabled
workflow and stop criteria in the owner's decision record. The local regression
tests exercise these transitions with synthetic collaborators. Candidate receipts
require observations on the exact disposable build and deployment profile.

```bash
python e2e-runner/pilot_readiness.py \
  --manifest release-manifest.json --results results.json \
  --profile pilot-profile.json --receipts receipts.json
```

The command prints one JSON object. With exit code 0 it holds
`status: "READY_FOR_OWNER_REVIEW"`, the `candidate` (`source_sha`,
`manifest_sha256`, `profile_sha256`), `previous_source_sha`,
`previous_manifest_sha256`, `release_verdict`, `release_lane`
(`execution_backend`, `tier`, `case_counts`), `evidence_sha256` for each check
and `disable_recovery.receipt_pending_at_revocation`. With exit code 1 it holds
`status: "BLOCKED"` and one `reason`, which never repeats input data.

The checker answers `BLOCKED` when:

- the results are not from the `ephemeral` target at tier `regression` or `full` on `podman` or `kubernetes`, or their `manifest_hash`, `observed_build.revision` or `images` differ from the manifest;
- the results lack `verdict: "GO"`, an empty `errors` list or `suite_exit: 0`, or the recorded cases do not give `GO` under `policy.py`;
- `upgrade_proof` is not a `PASSED` **TL-DEPLOY-001** for this source SHA, manifest and backend with `cleanup_verified: true`, or names no different previous source SHA and manifest hash;
- any of **TL-AI-002**, **TL-CLI-004**, **TL-CLI-005**, **TL-DEPLOY-001**, **TL-GATE-003**, **TL-TCM-001**, **TL-TCM-002** or **TL-TCM-003** is not `PASSED`;
- the case IDs and priorities differ from the runner's inventory for that tier, an ID repeats, or a passing browser case has more than one attempt;
- the negative controls did not detect the wrong build (**TL-DEPLOY-002**) and each wrong identity (**TL-ROLE-002**, one per role);
- on Kubernetes, or when the results carry image evidence, `image_verification` is not `matched`;
- the profile lacks a field, has a flag that is not a boolean, or sets `egress_mode: "sealed"` with `model_mode: "hosted"`;
- a required receipt is missing, is not `PASSED`, names another source SHA, manifest or profile hash, or its evidence is not a `.json` file beside the receipts whose bytes match `evidence_sha256`;
- an operator record lacks a `true` outcome, or the recovery record has no boolean `receipt_pending_at_revocation`;
- the model report is not `evidence_kind: "measured"` for the profile's workflow, corpus and rubric; the selected arm's `source_revision`, `settings_sha256` or, for a local model, `artifact_sha256` differ; the arm, its held-out set or its guardrails did not pass; a held-out case is `not_attempted`; a required threshold is missing or unmet; or a serious-error kind has no `safe` result, or has an `unsafe` or `unreviewed` one;
- an input file is over 16 MiB, is not a JSON object, repeats a key or holds a non-finite number.

`READY_FOR_OWNER_REVIEW` means the criteria recorded in the supplied artifacts
match the build and profile. The verifier checks the full release inventory,
including role and format expansions, first-attempt browser results and
build and role negative controls. For Kubernetes, it also checks the
observed application image digests against the verified candidate. It
includes the outcome counts and test lane in the packet. The receipts record
operator observations, so
review their provenance and supporting evidence before signing off. The
existing release campaign determines release eligibility. The pilot owner records
the project scope, evidence dispositions and enablement decision in the
[pilot owner decision record](pilot-decision-template.md). Re-run affected
checks whenever the build, profile, fixtures, relevant flags or model settings
change.

## Add a test

Give the case a stable TL ID, priority, journey, area, role, tier and environment eligibility. Add the expected case to the run registry before execution. A new Playwright case uses frontend/tests/release. A Python client case goes in e2e-runner/live. Match its JUnit name in run.py. Register disposable-only Python cases under the ephemeral marker. Keep fixture production separate from the app parser and compare the positive data created in the run. Add a negative control on the disposable stack. Update the catalogue, README and changelog along with the case.

**TL-CLI-004** runs a failing producer with synthetic Jenkins context. It verifies the original producer status, same-key upload replay, conflicting replay refusal, and persisted CI metadata and test counts on the disposable stack. See [Jenkins upload and receipt handling](../cli/README.md#jenkins-pilot-upload).

**TL-GATE-003** checks advisory release evidence against a stored decision. **TL-GATE-004** follows one upload from end to end: a producer writes a JUnit report, the CLI uploads it in Jenkins context against a release, and the receipt's run is read back with the report's own counts, the commit and the Jenkins context. After the lead records a decision, the release evidence names that run, and `testlookup release evidence` prints the same body as the API. It checks the same for a release that was never evaluated and for a stored `NOT_EVALUATED`, that the upload key (`project:write`, with `project:read` for the CLI's reads) cannot record a decision, and that a failing producer still uploads and leaves its release `NO_GO`. The pilot readiness check does not require it. **TL-GATE-005** follows the evidence counts of one build. Its report holds a suite that ran, one that ran in part and one that was only skipped. The journey compares the evidence's count for each suite with the report file, with the run's stored test list and with the lead's decision, and checks that a suite nobody uploaded has no counts. It uploads the same build again and checks that every result is counted, that the repeat is reported and that the decision counts each test once. It adds a run on another commit and checks that it changes none of the build's counts. **TL-GATE-006** reads one release through the API, `testlookup release gate --json`, `testlookup release evidence` and the MCP tools `get_release_gate` and `check_release_readiness`, signed in as the same person. It checks that a release never evaluated is no decision in each of them, that a stored `NOT_EVALUATED` is a decision with its own id and time, and that a stored `GO` has the same id, time, verdict and counts in all three. Someone outside the project is refused by each client and gets no part of the decision, and after every read the decision is the one the lead recorded. The pilot readiness check requires neither. Neither covers a quarantined test, a deleted run, a run linked to the release after its decision, or a stored `NO_GO`: those are checked against a real database in `backend/tests/integration/test_release_advisory_evidence_counts_postgres.py` and `test_release_decision_client_bodies_postgres.py`. **TL-AI-002** checks the scoped failure evidence read and confirms it does not create analysis. **TL-AI-003** reads the same evidence over five runs of one test. The history is built from analyses classified by a project hint and from people's corrections, so no model is called. It checks the grade the evidence reports (insufficient, available, conflicting), that a correction is listed under the id of its feedback record and keeps it when edited, that a withdrawn correction is dropped, that only the newest three earlier analyses are read, and that nothing comes from another project's test of the same name. **TL-AI-004** follows feedback and single agent invocations: who may rate and who may correct, the replay of a correction on a later run, an invocation that is allowed no model calls and still finishes with the stop reason on its stage, idempotent replay, the refusals for retrying or cancelling a finished or cancelled invocation, and a disabled agent. Both remove the reader's project membership and check that every request is refused afterwards. The pilot readiness check requires neither. Neither covers the UI, a deleted source run, evidence that is unavailable, or the accepted retry of a failed invocation: the release fixture's model always answers, so no invocation fails there. Neither measures a real model.
**TL-TCM-002** checks the paused grounded-generation boundary with authorized
manual case readback and review. **TL-TCM-003** checks a successful grounded
generation admitted before the pause, against the release fixture's model and
index. **TL-TCM-004** checks what happens to generated Drafts afterwards:
acceptance with a correction, rejection, batch acceptance, the separate
two-person review, activation and re-review after an edit. **TL-TCM-005**
checks that a failed knowledge-source sync the worker can run again is
retried, and that one it cannot run again reads `failed`. **TL-TCM-006**
checks a selected stored document with wrong-project, unavailable, stale and
withdrawn controls, **TL-TCM-007** a typed or pasted description,
**TL-TCM-008** the refusals when the model or the index cannot answer, and
**TL-TCM-009** that generation text stays out of the service logs outside the
development profile's statement echo. **TL-TCM-010**
checks that stored triage, release and Draft records read the same after a
pause. None of the nine measures a real model: that needs an approved model
lane. **TL-CLI-007** checks who else in the project may read, resume and
replay an upload whose key was revoked while it was pending.
**TL-FLAKY-002** checks that stored runs produce a sourced advisory skip and
that an incompatible comparison returns insufficient evidence.

**TL-ROLE-003** asks for one run as four callers, through the API, the CLI and
the MCP server: a QA engineer of the project and a person outside it, each on
a session, the engineer's key bound to the project, and the key of an AI
agent the engineer sponsors. Both keys hold `project:read` and
`stream:write`, so where their answers differ the agent's own rules decide.
The member reads through all three clients and the outsider through none.
Both keys read through the API and the CLI, and the MCP server's network
door refuses both, sent as `X-API-Key` or as a bearer token: it takes a
session. The person's key also reads triage evidence, streams and uploads.
The agent's key is refused triage evidence and the upload. It cannot be made
with the streaming scope until the agent holds `run.ingest`, and it streams
only while the agent holds it: with the grant taken away the same key reads
on and streams no more. Agents are off on a new deployment, so the journey
switches `agent_principals` on for its own steps. Switched off again, the
agent's key gets 401 from the API and the CLI while the person's key works
on. After a revoke the agent's record reads inactive with no key, the
project's activity names the administrator for each step taken on the
agent, and the project still holds the one run it started with. The switch
ends as it was found. An accepted stream or upload is shown by the service's
own refusal of a run name or an empty file, so no call here stores a run. It
does not cover the browser, an agent that is given write grants, or what an
agent may do on routes outside the three pilot workflows. It runs after
every journey the pilot readiness check requires, and the check does not
require it.

A journey that needs a second project asks for the `second_project` fixture
beside `project` (`e2e-runner/live/conftest.py`). Both belong to the same QA
lead, and nobody else is a member of either until the journey adds them, so
a person added to one is outside the other. **TL-AI-002**, **TL-AI-003** and
**TL-FLAKY-002** use it for the same test name or suite in a project the
reader is outside of. **TL-ROLE-004** uses it for all three pilot workflows
at once: one QA engineer is a member of the first project only, and both
projects hold a failed test, a test case with a requirement key waiting for
review, and a release, each under the same name. In their own project the
engineer reads the triage evidence, finds, claims and approves the case, and
reads the evidence of the release the lead decided. In the other project
every one of those reads and writes is refused with 403, and the run is
answered 404 so that it is not said to exist. The first project's upload key
is refused an upload aimed at the second, and no run is stored there. The
second project's case, history and evidence are read by its lead before and
after, and must be what they were. TL-ROLE-004 does not cover the browser,
generation of a Draft from a requirement (**TL-TCM-003** makes one, in one
project), or a person whose role in a project is lower than their role on
the instance. That rule is checked against a real database in
`backend/tests/integration/test_review_decisions_need_the_project_role_postgres.py`.

The sample XML fixture comes from actual pytest output. Recreate it with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest e2e-runner/fixtures/producer.py --junitxml=e2e-runner/fixtures/pytest-junit.xml`. The producer intentionally returns exit 1 with a failing leaf. That failure is input to TestLookup. It is separate from the release test's own pass or fail.
