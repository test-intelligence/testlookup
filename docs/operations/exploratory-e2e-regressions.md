# Exploratory defect regressions on every application build

The December 29 application fixes (#922) and asynchronous tab-readiness fix
(#927) have a bounded browser regression lane in `.github/workflows/ci.yml`:
**Frontend — Exploratory defect regressions** (`e2e-regression`). It tests the
current checkout, including GitHub's merge candidate for a pull request.
It never checks out the historical SHA used by the temporary QA helper.

## Execution and acceptance

The job runs whenever application CI runs: pull requests targeting `main`,
pushes to `main` or `develop`, and manual dispatches. It is a dependency of
both `CI — Policy result` and image publication. A failure blocks both.
The existing documentation-only policy is unchanged: documentation-only
pushes do not start application CI; documentation-only PRs report deliberate
skips and do not publish images. Feature branch pushes are tested through
their PR or a manual CI dispatch, as before.

```sh
cd frontend
npm ci
npx playwright install chromium
npm run test:e2e:regression
```

The lane starts a fresh Vite server on loopback, uses Chromium and synthetic
API fixtures, and fails on unexpected requests or page errors. It has one
worker, no automatic retries, a ten-minute suite limit and a twenty-minute
job limit. The report verifier requires at least **45 executed cases across
eight named spec files**, with no skips, expected failures, global errors or
retries. A collection-only report or a narrowed test selection cannot pass.
Guard self-tests exercise these rejection paths before the browser run.

Each CI attempt retains JSON, JUnit, checkout SHA/tree, and failure screenshots
and traces for 14 days under an artifact named with the run ID and attempt.
Earlier attempts remain distinct. The broad four-shard hermetic suite still
discovers these specs as well.

## Coverage

| Defect or prior failure | Browser assertion | Spec |
| --- | --- | --- |
| TL-03, TL-04 | Received-run age agrees in the heading and empty-window notice; no sample is unavailable while five failed executions mean measured 0% | `exploratory-analytics.spec.ts` |
| TL-27 | Inconsistent summary/trend shows a conflict; Refresh re-reads both and restores populated metrics | `exploratory-analytics.spec.ts` |
| TL-08 | Unknown and cached freshness; Refresh sends the 30-day request, shows its receipt and reload reads the refreshed timestamp | `exploratory-analytics.spec.ts` |
| TL-15, TL-16 | Nullable and legacy flaky percentages remain a history count; 40% over all tests and 80% over evaluated tests retain their denominator labels across aggregation modes | `exploratory-analytics.spec.ts` |
| TL-14 | Audit record identity, changed-field names, old/new detail and explicit absence of historical change details | `exploratory-administration.spec.ts` |
| TL-20 | Retention preview normalizes year boundaries, leap day and offset timestamps into full UTC dates; no purge is requested | `exploratory-administration.spec.ts` |
| TL-21 | Active project loads membership immediately; All Projects makes no membership request until selection and never sends the sentinel as a project ID | `exploratory-administration.spec.ts` |
| TL-12 | Negative and fractional minutes block writes and focus feedback; corrected, zero and cleared values are read back | `exploratory-test-management.spec.ts` |
| TL-13 | Reversed dates block creation; equal dates submit and display the new plan | `exploratory-test-management.spec.ts` |
| TL-18 | Viewer/tester integration handoff and QA-lead Skip/Restore behavior | `getting-started-journey.spec.ts` |
| TL-19 | Personal minimum-pass-rate preference, saved values and related notification flows | `settings-notifications.spec.ts` |
| TL-22 | Detail bounds, heading wrapping and horizontal-scroll reset at 320px and 390px, before and after expansion | `qa-mobile-failure-detail.spec.ts` |
| #927 readiness regression | Similar failures and HTTP exchanges wait for permission-dependent tabs; destinations, empty/error states, request counts and nearby controls | `test-case-similar.spec.ts`, `test-case-http-exchanges.spec.ts` |

The 13 additional cases extend the previous 32 cases selected from these files.
The browser talks to the real frontend/router but scripted endpoints. Reload
readback proves frontend state and requests against stateful fixtures; it does
not prove database persistence or backend authorization. Existing backend
service/API tests still verify date validation and nullable report contracts;
PostgreSQL integration verifies daily windows and bucket counts. Existing
component and visual suites cover the remaining application presentation
findings (TL-01/02/05/06/07/09/10/11/17). These complementary lanes remain in CI.
The website findings TL-23–26 belong to the separate website repository and
are not claimed by this application suite. Live deployment and release
qualification remain separate.

## Validation record

Implementation baseline: `8e4ec6414c9dc93b93238222278b2e81040c3f88`.
The source checkout was isolated from existing user edits. Local Windows
validation uses the matching lockfile's installed dependencies and a separately
managed Vite child process; CI uses a clean `npm ci` and the committed server
configuration. The browser, runtime and API fixture limits above apply to all
reported browser results.

The final local run passed **45/45**, with zero skips, failures or retries;
the report verifier accepted the complete inventory. Seven verifier self-tests,
the cross-cutting quality gate, changed-file ESLint, and the frontend quick
preflight (ESLint, TypeScript and theme tokens) passed. CI policy tests passed
166 cases with one Windows-only skip. The full backend, production build and
visual matrices were not rerun locally for this tests/workflow-only change;
they remain required GitHub CI checks.

For a fail-before check, four application files were temporarily restored to
their pre-fix implementations from `3b7108e9654214cfb9d2c7b42c67db9a8faabed4`
within the otherwise current checkout. Five cases failed for the intended
reasons: missing complete retention timestamps, missing initial membership,
missing dashboard inconsistency warning, and both invalid flaky percentage
presentations. Two nearby controls still passed. The four files were restored
byte-for-byte before the final complete passing run. This is a selective
reversion comparison, not a claim that the entire historical build was run.
