# Factory shadow evidence

The composite action records one independent JUnit lane for one TestLookup backend artifact. It verifies the candidate identity and compares the deployed digest with the build's manifest before sending any report. Its output is advisory. The step uses the same receipt-aware CLI as ordinary CI uploads and verifies the persisted case IDs, outcomes and counts through scoped reads.

## Run the pilot

1. Keep the approved inventory, its history and the harness in a protected verifier repository. Record the approval owner, revision, fixture version and the public requirement mapped to each protected case. Pin the approval's raw SHA-256 in protected configuration. A changed approval or harness SHA needs a new verifier evaluation.
2. In the protected controller, read the candidate PR and its build run from GitHub. Confirm the repository ID, successful expected build workflow, base, selected head or merge SHA, and build artifact provenance. Take the release manifest only from that build. Pin the separate verifier workflow ID, revision, run ID and run attempt. The example inputs below represent this controller's output.
3. Start a disposable environment from the backend image pinned in the manifest. Independently record the deployed image's repository digest and the observed build revision. With Podman, inspect the running container's image ID and read the image's repository digests, then confirm the manifest reference is among them. With a registry index, establish that the running image belongs to that index before recording the index digest. Record the observation within the current verifier attempt and keep the deployment fixed until the lane finishes. Collect one JUnit report from the protected harness. Delete the deployment and its data on success, failure or cancellation.
4. Hand the report and evidence to a fresh publisher job from the protected verifier workflow. Keep candidate code, candidate-owned workflow steps and publisher credentials in separate jobs and environments. Use a project dedicated to restricted factory evidence. Supply a short-lived project write key to ingest and a project read key to verify readback. Scope runner access and retention to the report's audience.

Step 2 assigns one of three event names. Use push with null base and PR number for a direct build, pr_head when the head was built, and pr_merge when the built SHA is the exact test merge of the recorded head and base. The action validates those shapes. The protected controller is responsible for authenticating the provider data and establishing Git parentage. Keep its context, approval, observation and JUnit in access-controlled artifacts. The action compares data furnished by that controller and produces an advisory result.

The publisher needs Python and the repository's installed TestLookup CLI. From a verified checkout and a virtual environment, install the release runner's hashed dependencies and the CLI wheel as described in the release runner documentation. Pin the action by full commit in the verifier workflow.

Also fetch `scripts/release/release_manifest.py` as it stands at the tested commit, pass it as `image_lock`, and record its raw SHA-256 in the candidate as `image_lock_sha256`. A release manifest names each bundled service image, and the pinned action knows only the names of its own commit. Without the lock, a valid build made after a service image bump is refused as `RELEASE_MANIFEST_INVALID`. The action reads one literal mapping from the file and never runs it. For example:

~~~yaml
- id: shadow
  uses: test-intelligence/testlookup/integrations/github/factory-shadow@FULL_REVIEWED_COMMIT_SHA
  continue-on-error: true
  env:
    FACTORY_TESTLOOKUP_ORIGIN: https://verification.testlookup.example
    FACTORY_PUBLISH_KEY: ${{ secrets.FACTORY_PUBLISH_KEY }}
    FACTORY_READ_KEY: ${{ secrets.FACTORY_READ_KEY }}
  with:
    candidate: protected/candidate.json
    approval: protected/approval.json
    inventory: protected/inventory.json
    manifest: protected/release-manifest.json
    observed: protected/observed.json
    junit: protected/verifier-junit.xml
    image_lock: protected/release_manifest.py
~~~

Use the same flags on the Python script for a local pilot. The optional --disposable flag allows HTTP on loopback or on the release runner's private backend hostname. Otherwise use an HTTPS origin. The publisher accepts only TestLookup credentials. Candidate SHA and PR details stay in the advisory evidence, and TestLookup stores the associated verifier URL and stable build label. The uploaded run is ineligible for the ordinary commit-check and sticky PR publishers.

## Input and output contract

JSON files use schema_version 1, except the existing release manifest which uses the release manifest schema. Hashes are lowercase SHA-256 of the exact file bytes, with a sha256: prefix on the backend image digest only.

| File | Fields beyond schema_version |
| --- | --- |
| Candidate | repository, repository_id, event, head_sha, base_sha, tested_sha, pr_number, build_run_id, verifier_repository, verifier_workflow_id, verifier_run_id, verifier_attempt, verifier_revision, environment, project_id, approval_sha256, release_sha256, junit_sha256, and image_lock_sha256 when a lock is supplied |
| Approval | repository_id, project_id, verifier_repository, verifier_workflow_id, verifier_revision, environment, approval_revision, owner, fixture_version, inventory_sha256, shard, trial, requirements |
| Inventory | obligations, the scenario_id, shard and trial rows used by the scenario reconciliation utility |
| Observed runtime | source_sha, manifest_sha256, backend_digest, verifier_run_id, verifier_attempt |

The lock and its digest go together: one without the other is refused as `IMAGE_LOCK_INCOMPLETE`, changed bytes as `IMAGE_LOCK_DIGEST_MISMATCH`, and a file without a usable mapping as `IMAGE_LOCK_INVALID`. The lock only decides which service image names the manifest may carry. The source revision and backend digest checks stay the same. A commit that adds or removes a bundled service needs a newer pin of the action.

The approval's requirements object maps protected case names to public requirement IDs. Supply one JUnit testsuite with up to 200 uniquely named cases, using those names and the suite's actual test count. Mark failures, errors and skips with direct child elements on the case. The adapter rejects status or result attributes, misplaced outcome markers and conflicting totals on the suite or its optional testsuites wrapper. Each case is one measured assertion attempt. Start another GitHub run attempt for a new measurement. Retain the original output in the verifier's history.

The evidence output carries the selected GitHub identities, pinned digests, coarse timing, aggregate results and public failed requirement IDs. It leaves out raw JUnit, protected scenario names, server messages, secrets and receipt IDs. Valid evidence may be RECONCILED, FAILED or INSUFFICIENT. Exit status 0 means the adapter recorded and checked the report. Input or transport refusals emit INSUFFICIENT with a fixed reason and exit status 2.

The publisher retries an uncertain transport result once with the same inputs. If it remains uncertain, preserve the original candidate context and exact report bytes and retry the publisher step against that same verifier run attempt. One logical shard and trial reuse the same upload key. Preserve the verifier attempt explicitly when recovering publication inside a later workflow run. Changed upload bytes under that identity return UPLOAD_CONFLICT. A new verifier measurement uses its own run attempt and receipt. The adapter disables inference and supplemental repository scanning.

## Verification

Run the focused release script tests with:

~~~sh
python -m pytest scripts/release/tests/test_factory_shadow.py scripts/release/tests/test_factory_scenarios.py
~~~

The disposable release journey TL-CLI-006 uses a synthetic proof and real pytest JUnit, uploads with a scoped writer and checks through a separate reader. It covers a healthy assertion, an intentional held-out failure, a mismatched runtime digest, same-input replay and same-key changed bytes. Use the protected pilot workflow to qualify the real GitHub build selection, scenario repository access, deployment observation and cleanup.
