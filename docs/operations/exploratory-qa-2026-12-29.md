# December 29 exploratory QA remediation

Application baseline: `3b7108e9654214cfb9d2c7b42c67db9a8faabed4`.
Feature branch: `feat/exploratory-qa-fixes-2026-12-29`.
The source report observed an older deployment; these fixes were reviewed
against current source. A passing local check does not certify a deployment.

## Defect ledger

| ID | Correction and acceptance check |
| --- | --- |
| TL-01 | Keep the project-selection hint inside the Flaky tests metric card; assert card containment. |
| TL-02 | Align multi-day dashboard summaries and charts to the same UTC calendar window. Current main already accounts for unknown statuses; preserve that reconciliation. The original difference cannot be attributed to one cause from screenshots alone. |
| TL-03 | Derive both latest-run ages from the received-run timestamp and use consistent wording. |
| TL-04 | Display an unavailable average for an empty sample, distinct from a measured zero percent. |
| TL-05 | Show a distinct run identifier in each approval row and retain the exact report destination. The queue API does not currently supply build labels. |
| TL-06 | Render historic escaped final-decision paragraphs correctly while preserving literal backslashes elsewhere. The current producer already writes real newlines. |
| TL-07 | Mark explicitly empty intelligence as having no AI draft or applicable review state. Preserve review requirements for actual content and uncertain reads. |
| TL-08 | Expose cached analysis timestamps, unknown freshness and the receipt of a requested refresh. |
| TL-09 | Label suite status totals as test executions, not pipeline runs. |
| TL-10 | Generate exactly N UTC daily buckets for an N-day suite chart. |
| TL-11 | Add an Open managed case link to the canonical test's linked state, available to readers. |
| TL-12 | Reject negative or fractional estimated minutes with field feedback and focus; preserve valid zero and blank values. Tests verify correction and saved values. |
| TL-13 | Reject reversed planned dates in the form and API. Partial API edits are checked against the stored other boundary; equal dates and explicit clearing remain valid. |
| TL-14 | Show each audit record ID and available changed-field names; distinguish absent details from a blank dash. Do not invent historical values. |
| TL-15 | Remove the percentage that divided a history-based flaky count by an unrelated window count. Label the history scope and return null for the unavailable percentage. |
| TL-16 | Explicitly label all-test and evaluated-only denominators while retaining their established calculations. |
| TL-17 | Count completed and skipped stages from their actual states, independently of the selected stage. |
| TL-18 | Gate onboarding integration links by the existing settings permission and give other roles a role/handoff explanation. |
| TL-19 | Rename the notification threshold to Minimum pass rate, matching its behavior. |
| TL-20 | Include year, time and UTC in destructive-operation cutoff previews. |
| TL-21 | Initialize membership scope from the active concrete project; never use the All Projects sentinel as a project ID. |
| TL-22 | Fit detail panes to phone widths, reset horizontal scrolling on open/expand, and wrap phone tabs and long titles. Preserve desktop split views. |
| TL-23 | Website: render highlighted snippet text using text and attribute-free mark nodes. |
| TL-24 | Website: use the same version manifest as documentation for selector and result labels. |
| TL-25 | Website: keep each search label and control in one field group. |
| TL-26 | Website: constrain search fields and wrap long results at 390px and 320px. |
| TL-27 | Detect a zero dashboard summary beside populated trends and show an explicit inconsistency with refresh controls. The public demo's precise backend cause and deployed build remain unverified. |

The four website changes belong to the companion repository
`test-intelligence/testlookup-website`, on the same branch name. Its verified
local baseline is `b56284f8da228a6de1da083a325eb64192858d1e`; remote access was
unavailable, so reconciliation with live main is required before publication.

## Repeatable fix and verification loop

1. Select the failing obligation above and inspect its first-attempt evidence.
2. Correct the implementation and add a regression plus a nearby valid control.
3. Run the bounded command below. It stops at the first failed step and preserves logs; it does not automatically modify source or retry failures.
4. Review the failure, fix its cause, and start a new invocation. Keep previous result directories so a retry is never presented as a first-attempt pass.

```powershell
python scripts/verify_exploratory_qa.py --iterations 2 --browser --browser-channel chrome --build
```

Use the repository-supported Python and installed frontend dependencies.
Omit `--browser-channel chrome` to use Playwright's installed Chromium. The
browser lane builds a fresh bundle and serves it on loopback port 4185. Its
synthetic, fail-closed fixtures do not contact the homelab or integrations.
An existing verified local candidate can be supplied with `--base-url`.
`--iterations` accepts 1-5. No browser retries are allowed; source changes
during a pass invalidate it. Results, failure traces and individual logs are retained under
ignored `.qa-validation/<UTC timestamp>/`, with baseline and candidate-change
checksums. Each browser iteration has its own artifact directory. External
servers are explicitly marked as having unverified runtime identity.

For the companion website, `npm run search:regression` rebuilds and checks
both hosting profiles at desktop, 390px and 320px. It covers all four website
findings with 24 browser assertions and writes machine-readable results.

## Evidence and remaining gates

The application uses service/API tests, React component tests and hermetic
browser journeys. Plan-date regressions fail on the baseline: invalid create
returns 201 and partial updates accept reversed ranges. The fixed candidate
rejects them with 422. UI baseline checks also detect the original form and
audit defects. Independent review caught an initial zero-minute compatibility
regression; the final correction preserves zero.

The bounded application loop passed twice: each pass ran 85 backend tests,
592 frontend tests and 10 browser journeys, without skipped tests or browser
retries. Type checking, production builds, licenses, bundle budgets and theme
checks passed. Pre-PR review additionally corrected the PostgreSQL suite-trend
expectations and its parity golden to enforce exactly N daily buckets.

The expanded follow-up loop passed 85 backend tests, 631 frontend tests and
14 browser cases, without skips or browser retries. It adds the read-only
onboarding handoff and the renamed personal-notification threshold to the
bounded browser lane. The complete notification file separately passed all
seven cases against the development server used by CI; its SMTP inventory
intentionally depends on development StrictMode and is not run against the
production preview.

The first full PR run at `bd851afe7ace6af1b000657dfc1d7ba40498d662` passed
36,290 backend tests (3,362 recorded skips), with 94.24% coverage, and 3,335
database integration tests (five recorded skips and 40 deselections). The
frontend coverage/build, cross-cutting quality, DCO and dependency checks also
passed. Browser checks exposed stale onboarding/notification assertions and
Linux visual baselines; these are separate follow-ups, not an overall CI pass.
The original failure and cancellation evidence is retained for comparison.

Twenty Linux screenshot baselines were reviewed and imported byte-for-byte
from all-eight-shard successful capture run `52653237126`, pinned to the
same source SHA above. Manifest source attribution and image/ZIP checksums
were verified. The reviewed changes cover analytics labels and table wrapping,
plus a one-pixel capture-boundary shift and small icon raster differences in
the Coverage charts. The six Overview/Summary images also match the first CI
failure and retry images exactly. Capture mode establishes baseline provenance;
the next normal CI run must still compare against these committed images.

That normal run, `52657813724` at `07bc5e5`, passed all 875 visual cases,
both backend lanes, frontend coverage/build and the other quality checks.
Hermetic browser checks passed 2,106 cases but failed two unchanged page-height
limits on both attempts: Coverage measured 1,404 px against 1,400 and Flaky
Tests 916 px against 900. The successful CI policy summary did not override
these failures. PR #923 was opened from the temporary screenshot helper branch
and closed without merging; application fixes remain in PR #922.

The follow-up keeps font sizes and copy, tightens execution-count line height,
and groups the Flaky freshness and quarantine notices with compact line height.
Coverage now measures 1,388 px and Flaky Tests 899 px in both development and a
fresh production preview. The final local checks passed 115 component tests,
25 existing browser cases and five readability inspections, with no failures,
skips or retries. Preview separately passed six page journeys and four unchanged
height/overflow checks. Changed-file lint had no errors and two existing export
warnings. Desktop, mobile and presentation screenshots were reviewed for readable
text and overlap. An earlier 901 px Flaky attempt remains recorded as a failure.

The bounded loop now selects 24 browser cases: 19 page journeys, one personal
notification case and four Coverage/Flaky height and overflow controls. The
expanded full loop still requires validation on the final committed candidate.
No thresholds or snapshot tolerances were relaxed.
Current main `2f0a046e27e64bdaa746ddc45e7848ac1e182ba3` was reconciled before
the follow-up; its request-reference changes also passed 75 local focused tests.

Targeted Linux capture `52667445699`, pinned to source
`f62d73f56dda2fade7857e78bc4d26f87d6e02fa`, passed ten functional checks and
17 visual cases with zero retries. Linux measured Coverage at 1,388 px and
Flaky Tests at 898 px; both 1280 px overflow controls passed without clipping.
The capture produced sixteen reviewed PNG changes: two suite-breakdown crops
are 16 px shorter, twelve adjacent Coverage chart crops are 1 px shorter and
two Flaky table crops are 1 px taller. The chart crops lose one background row
and differ only at expand-icon antialiasing. Flaky table crops gain one border
row with at-most-one-pixel vertical raster placement and icon/badge-edge
antialiasing. Data, labels, row counts, column widths and readability are
unchanged; no content is removed.
Artifact ZIP digests, exact source attribution and all image hashes were
verified before byte-for-byte import. The temporary read-only capture workflow
is excluded from the application branch. Normal full PR CI remains required.

The final bounded pass at local `f890d10a` (remote `1e582471`, tree `1321cf80`)
passed 85 backend, 631 frontend and all 24 browser cases, with no failures,
skips or retries. Builds, types, licenses, bundle budget and theme checks also
passed; the source and detached test checkout stayed clean. Its quick preflight
passed all 13 checks plus reference drift; this is quick-mode evidence, separate
from the full CI suites.

Full CI `52668589764` tested synthetic merge `e5684b1` with main `cc0666b9`.
Backend passed 36,360 tests with 3,362 recorded skips; integration passed 3,335
with five recorded skips and 40 deselections. All 2,108 hermetic browser cases
passed across four shards, without skips or retries. Visual shard 1 passed 442 cases
but failed two Fix tagging cases; shard 2 was cancelled by fail-fast after also
recording two Flaky inline-panel failures. These six PNGs were outside the
initial capture's three-file selection. Original failures and retry evidence
are retained, and the failed/cancelled comparisons are not counted as passes.

Capture `52672686047`, pinned to `1e582471`, expands coverage to all 20 cases
and 37 image regions of the two changed pages across six visual spec files.
All 20 visual and ten functional checks passed without retries. Exactly six
known inline-panel PNGs changed; the other 31 regions were unchanged. Independent
review confirmed preserved text, values, controls, wrapping and readability:
the two Fix tagging images retain their dimensions with a one-pixel vertical
shift and 1-2 checkbox-edge pixels; the four Flaky details/proposal crops lose
one boundary row with vertical raster rounding and minor corner antialiasing.
No content was removed. The tagging PNGs also exactly match both failed CI
attempts. ZIP/source/image hashes were verified before byte-for-byte import.

Main `cc0666b9` was then incorporated as the exact already-tested composition
tree `6086e94e`; its additional changes are runbook links, monitoring fixtures,
tests and changelog entries, with no runtime, dependency or migration changes.
The follow-up changes only these six reviewed PNGs and this ledger. The existing
code-validation evidence is reused explicitly; final-delta quality, docs,
secret and integrity checks plus a fresh full CI run on the final head remain
separate gates. This is a deliberate check-scope decision under the documented
pre-push bypass allowance, not a claim that the full local preflight ran again
on a PNG-only revision. No hook or CI requirement was weakened.

Website browser checks passed 24/24 twice. The same checks against its baseline
failed 18 times across all four finding IDs. Full local validation of signed
website commit `a44b522c513bdc76b265b783b115ab4023388bab` subsequently passed:
190 Node tests, Astro diagnostics with zero errors or warnings, 24 generated
documentation outputs, 1,723 generated API pages and a 1,795-page preview build.
The 11 output checks verified 84,076 internal links, 24,435 fragment links and
1,137 distinct pinned-source links. The apparent preparation stall was resolved
using the supported local source checkout at the exact documentation pin.
Remote website access, reconciliation, CI, publication and deployment remain
unverified; these local results do not claim them.

The application changes `flaky_rate_pct` to a required nullable response field;
clients must accept null. No direct CLI, SDK or MCP consumer was found. The two
changed OpenAPI/schema properties and affected API source links were regenerated
using an isolated Python 3.14.2 environment with the hash-locked backend
dependencies. UPGRADING.md describes the nullable-field compatibility change.
Full backend CI and release qualification remain separate gates. No deployment,
merge or publication is claimed by the local test results.

Before release, reconcile the website branch with its remote, run pinned CI
and the required disposable release lane, then repeat the reported historical
data, role and public-demo comparisons on the deployed candidate.


## Merged revision and browser-readiness follow-up

PR #922 was merged by the repository owner as
`22c27d3d91100b07394b2032a09bf7ac75fdf65a`. Its tree
`92b0621ee0a47c2336d0b84f97ec4b8ebea657c6` is identical to the reviewed
`32395da1` head and CI composition. Full PR CI `52674517401` succeeded:
36,360 backend tests passed with 3,362 recorded skips; integration passed
3,335 with five recorded skips and 40 deselections; all 875 visual cases
passed. Hermetic browser results were 2,107 passed plus one flaky case that
passed on retry. That retry is preserved, not counted as a first-attempt pass.

The first Similar failures test read its six-tab inventory before the
asynchronous run/project-role permissions exposed Triage evidence. Its
heading and selected History tab do not establish permission readiness.
The follow-up waits for that already-required tab to be visible before
reading the unchanged inventory assertion. It does not change application
behavior, fixtures, timeouts, retries or the bounded loop's 24-case scope.

Hosted proof `52681274426` checked out immutable candidate
`04a23ce23a8c71f48234b64b54ca52967a0c25cc` (tree `668ab840`).
A controlled 1,500 ms project-permission delay reproduced exactly the
missing-tab assertion with the original read. The same delayed fixture passed
with the visibility wait. All 12 existing Similar failures cases then passed
five repetitions (60 executions), with zero retries, failures, flaky results
or executed skips. Collection-only listing is separate from execution.
Targeted ESLint passed, and HEAD/tree/tracked and untracked source stayed clean.
Artifact `18211826800` retains the negative trace, reports and positive results;
its recorded ZIP SHA-256 is
`915dca4f40da8dead82382d6c42072accbe64b030f99e9409e24203dfe706033`.

The Windows executor became unavailable after clean local `76369afc`.
This follow-up was prepared through the connected GitHub object API, with
its exact test content round-trip verified. No later local execution is
claimed. Main push CI `52680743712` and the additional hosted exact-merge
retest are distinct from the candidate proof. The latter uses an isolated
fresh runner and database; it does not deploy to or certify the homelab.
