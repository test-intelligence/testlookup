# Should TestLookup generate browser journeys?

Start with TypeScript and Playwright against an application built from the reviewed commit. Run the browser and the application together inside one disposable sandbox. Limit the first trial to applications that can start from a fixture database and local assets. Treat a shared preview as a separate integration that needs an explicit network policy and a way to prove the deployed revision.

A browser test can prove something an API test misses. In the checkout example, the stock rule controls whether the **Add** button becomes disabled. Checking only the price response misses that control. Keep fast calculation and input-validation checks in pytest.

## Reproduce the example

The [sample cart](../../frontend/tests/fixtures/pr-drafts/checkout.html) runs directly in a browser. It has a $25 notebook, three units in stock, a $5 shipping fee and free shipping at $50. The [Chromium study](../../frontend/tests/ci-e2e/pr-checkout-study.spec.ts) loads the same fixed application into a fresh page for every trial. From a checkout with the frontend dependencies and matching Playwright Chromium installed, run

```sh
cd frontend
npx --no-install playwright test -c playwright.ci.config.ts pr-checkout-study.spec.ts --workers=1 --retries=0
```

The repository's CI configuration starts its usual development server. The example loads HTML from the fixture, takes the browser context offline, blocks requests and asserts that none occurred. A browser setting alone cannot isolate untrusted code. This is a trusted, hand-written example. No generated program or arbitrary project build runs here.

The control journey reads the quantity and total of one notebook. The first new check adds another notebook and reads the shipping fee and total at the threshold. The second reaches the stock limit, checks that **Add** is disabled, removes a notebook, verifies that **Add** is enabled again and returns to the initial quantity. Each trial changes a single expression in memory. The source file on disk stays intact.

| Trial | One-item total | Free shipping at two | Stock limit at three |
| --- | --- | --- | --- |
| Unmodified application | Pass | Pass | Pass |
| Change unit price to $26 | Detects fault | Detects fault | Misses |
| Require a subtotal greater than $50 | Misses | Detects fault | Misses |
| Allow adding a fourth unit | Misses | Misses | Detects fault |

All four rows matched in Chromium on the first run and on three consecutive repeats with retries disabled. Add `--repeat-each=3` to the command above to reproduce the repeat check.

Each test verifies the entire expected row. A broken navigation, missing control, unexpected network call or page error fails the study. None earns fault-detection credit. The two new checks detect two faults the control misses. These are deliberately chosen examples. They cannot estimate the field performance of a model, an application or a language.

## Where to run

| Requirement | Application beside the browser | Separate preview environment |
| --- | --- | --- |
| Revision | Bind app image, browser and fixtures to immutable digests. Recreate from the same inputs. | Require a signed deployment record tying the preview to the exact commit. Recheck before and after each run. A redeploy invalidates the result. |
| State | Seed a disposable local database per run and reset the clock and user state. | Require an isolated tenant for each run, reset hooks and cleanup on cancellation. Shared data makes comparisons unreliable. |
| Network | A browser can reach an app on loopback in the same network namespace. Deny external ingress, egress and DNS. Serve assets locally. | Allow only a controlled gateway to the designated preview origin. Recheck DNS and redirect destinations. Refuse private infrastructure, metadata and all other destinations. |
| Secrets | Run without Git, model, cluster or deployment credentials. Build separately from execution. | Use a short-lived test identity limited to the tenant. Keep identity injection at the gateway. Treat traces as sensitive. |
| Cost | Pay image preparation and startup once per immutable build. Use fresh writable storage per run. | Avoid some startup time but pay provisioning, networking and state reset costs for every variant. |

Do not relax the existing pytest runner's network policy. Use a separate approved browser image and runtime. Verify loopback, process isolation, no service account token, no host mounts, resource limits, output limits and teardown under the selected runtime. A Kubernetes network policy applies to the pod. Two containers in one pod share its network. Keep credentials outside both. Never expose a browser debugging port to other pods. Disable arbitrary test configuration, browser extensions and model-supplied setup scripts. Retain only sanitized outcomes by default.

## Measure useful detections on a time budget

1. Establish a healthy control with three independent runs from the same state. Run the candidate alone and with existing journeys in different orders. A skip, timeout or environment error is **Not checked**.
2. Select one or two deterministic faults per touched journey from changed lines. Prefer a threshold, an omitted state transition or an inverted permission check. Reject equivalent or non-executable changes when recognizable. Record the selection and omissions before seeing results.
3. Build each variant once. Run the existing and candidate checks on the same variant with fresh state. Repeat an apparent kill to separate a repeatable assertion from instability. A failure on the original app requires intent review. It cannot count as a fault detected.
4. Count new detections only when existing checks pass and the candidate fails on the same fault. Report tested, skipped, unstable and unavailable counts alongside new detections and elapsed minutes. Stop at the configured time budget. An unfinished comparison remains unknown.
5. In a trial, record median and slow-tail startup and run time, cost per additional detection, reviewer acceptance and false alarms. Expand coverage only after a reviewer examines the misses. This example sets no release threshold.

## Proposed next release

| Order | Story | Evidence required before enabling |
| --- | --- | --- |
| 1 | Build a pinned app and resettable fixtures | Two launches produce the same visible state. A changed digest blocks the run. |
| 2 | Run the browser beside the application | The three journeys pass repeatedly on Docker and a deny-all gVisor Job. External requests fail, and cancellation removes all resources. |
| 3 | Compare one changed journey against existing tests | A reviewed fault missed by the control is caught twice. The report distinguishes failures, skips and timeouts and records total minutes. |
| 4 | Review and deliver a generated browser test | A human approves the exact checked revision. Hidden tests cannot leave the sandbox. Unavailable execution blocks acceptance. |

Prioritize **TypeScript** for the first implementation because this repository already uses typed Playwright fixtures and Chromium in CI. Add **JavaScript** second using the same browser, isolation and reporting contracts with separate source validation. Add **Java** third after evaluating a pinned JVM, offline dependency cache and JUnit discovery. This order estimates implementation reuse. Customer demand and measured runtime should inform the next prioritization. Defer remote previews until revision attestation, tenant isolation, gateway enforcement and cleanup have separate integration tests.
