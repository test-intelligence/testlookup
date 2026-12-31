# Report a pull request from CI

Use this when TestLookup cannot reach the Git host. The build reads its local Git objects and sends one JSON report to TestLookup. No Git host credentials are needed in TestLookup. The report works with `AI_OFFLINE_MODE=true`.

## Before the first build

1. Enable `pr_test_drafts` for the receiving project in **Feature flags**. The GitHub connection and automatic generation switch are separate. They are unnecessary for a build report.
2. Create a **project-bound** API key with `stream:write` for an active user with at least QA Engineer access both on the instance and in the project. A read-only key, a personal key or a key for another project is refused.
3. Put `TESTLOOKUP_API_KEY` in the CI system's protected secret store. Set `TESTLOOKUP_URL` to the trusted HTTPS base URL of TestLookup and `TESTLOOKUP_PROJECT_ID` to the project UUID. Use an isolated CLI profile. An existing saved profile takes precedence over the environment. Keep credentials away from fork builds, unreviewed build scripts and commands supplied by the pull request.
4. Install the CLI from this release in a trusted build image. Use a checkout containing the actual PR head, the target revision and their common ancestor. If the CI system checks out a test merge, specify the original PR head with `--head`. The command never fetches missing revisions. Choose exclusions before uploading.

Run from the checkout or pass `--root`. For a build system without automatic detection, supply the repository and number too.

```bash
testlookup upload change --project "$TESTLOOKUP_PROJECT_ID" \
  --repo team/shop --pr 42 --base origin/main --head HEAD \
  --title 'Check order totals' --exclude 'private/*' --exclude 'credentials/*'
```

## Jenkins multibranch

Use a trusted pipeline with the key bound as a secret text credential. This example assumes the PR head is checked out and the target branch is available under `origin`.

```groovy
when { changeRequest() }
steps {
  withCredentials([string(credentialsId: 'testlookup-project', variable: 'TESTLOOKUP_API_KEY')]) {
    sh 'testlookup upload change --project "$TESTLOOKUP_PROJECT_ID" --base "origin/$CHANGE_TARGET"'
  }
}
```

## GitLab CI

Use a trusted merge request pipeline with an image that includes Git and the CLI. Protected variables must be available to this job. The CLI reads the project path, merge request IID, title, base and source revision when supplied.

```yaml
report_change:
  variables:
    GIT_DEPTH: "0"
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
  script:
    - testlookup upload change --project "$TESTLOOKUP_PROJECT_ID"
```

## Bitbucket Pipelines

Use a trusted PR step with the CLI installed. The CLI reads the repository, PR ID, destination and source commit from Bitbucket's build variables.

```yaml
clone:
  depth: full
pipelines:
  pull-requests:
    '**':
      - step:
          name: Report the change
          script:
            - testlookup upload change --project "$TESTLOOKUP_PROJECT_ID"
```

## Verify a report

Reports expire after 60 days without a change, subject to project holds. This allows cleanup even when TestLookup cannot see the request close.

A successful upload prints the snapshot ID and included and omitted counts. Open **Test Management → More → Pull requests** and look for **Build report · Unverified**. This is the build's view of an open request. TestLookup cannot confirm its status or authorship. No host link, model call, comment or generation retry is created. Host-verified requests remain separate even when repository and number match.

The CLI sends patch hunks and changed text at the committed head, including the contents of matching files. Uncommitted edits are ignored. Protect sensitive files with repeated `--exclude` patterns. Server-side project exclusions are applied after transfer. TestLookup retains file paths, hashes of redacted material and reasons for omissions. It discards patch text and file bodies. A report may include up to 3,000 paths, 40 file bodies, 64 KiB per patch, 128 KiB per file and 1 MiB of combined source. The server limits the JSON request to 4 MiB. Binary, generated, locked dependency, excluded and unavailable files can be omitted. The build cannot fetch additional files later.

If no snapshot appears, check the command's diagnostic, the flag, the target project, key scope and Git history. The CLI returns success on collection and upload failures so this optional step cannot turn a successful build into a failure. A repeat of the same manifest returns the same snapshot. A conflicting report for that head or a replay of an already superseded head is refused. To use verified changes and draft generation, see [GitHub pull request drafting](pull-request-drafts.md).
