# From upload to root cause: what happens to one failed test

*One failed test, followed through the code from parsing to review, and which steps need a model.*

A failed test in CI is a line in an XML file. Before anyone can act on it, something has to decide whether it is the same test that failed yesterday and whether the cause is the product, the test or the environment. TestLookup is an open-source software test intelligence product that does this work after every upload. Here is one failure traced through its code.

![Five numbered steps in a row: POST /api/v1/ingest/file in the API process; the task ingest_uploaded_file on the ingestion queue; finalize_run in the same task; the task relay_run_downstream_outbox on the default queue, started by Celery beat every minute; and the task run_agent_pipeline on the ai_analysis queue. Below them, three side tasks: reindex_search, dispatch_transition_notifications and precompute_suite_comparisons_for_run. A lower row lists what the object store, PostgreSQL, Valkey, MongoDB and ChromaDB each hold.](../diagrams/blog-from-upload-to-root-cause.svg)

*The tasks one upload starts, the Celery queue each one runs on, and the store each piece of data lands in.*

The example used throughout is one test case in a JUnit file:

```xml
<testsuite name="OrderSuite" tests="1" errors="1">
  <testcase classname="com.shop.OrderApiTest" name="test_create_order" time="2.31">
    <error message="Connection refused: orders-db:5432 (attempt 3)">java.net.ConnectException: ...</error>
  </testcase>
</testsuite>
```

## Three ways in

**A report file.** `POST /api/v1/ingest/file` takes a multipart upload. The `format` field accepts `junit`, `testng`, `allure`, `cypress`, `playwright`, `pytest`, `robot`, `cucumber`, `nunit`, `trx`, `xunit` and `auto`, the default. Auto-detection reads the file name and the first 4 KB, testing the XML formats first and JUnit last among them. The CLI command `testlookup upload file` and the **Upload report** button both call it.

**A JSON batch.** `POST /api/v1/ingest` takes results already in structured form.

**A live stream.** The reporter SDKs (Python, Java, JavaScript and Go) send events in batches while the suite runs. Events are buffered in Valkey. When the session closes, the task `persist_live_session` writes them as rows, on a queue chosen from an MD5 hash of the project id. All three paths end in the same function, `finalize_run`.

After the role check, the file endpoint applies two admission gates: memory backpressure, then a limit of 200 batches per project per minute (`INGEST_RATE_LIMIT_PER_MINUTE`). It then reads at most 50 MB, reserves a receipt row in `upload_dispatch_receipts`, writes the bytes to the object store, publishes one Celery task and answers `202 Accepted` with a `run_id` and a `task_id`. Every file upload creates a new run. The task message carries the storage key, not the file, and `GET /api/v1/ingest/uploads/{task_id}` reports the outcome.

## Parsing, identity and the first rows

The task `ingest_uploaded_file` runs on the `ingestion` queue. Before parsing, it copies the report to `uploads/<project>/<run>/` in the object store, unless the project sets `discard_raw_uploads`.

Each parser returns dictionaries with the same keys. JUnit and TestNG share one parser. For the example it produces:

| Key | Value |
|---|---|
| `test_name` | `test_create_order` |
| `class_name` | `com.shop.OrderApiTest` |
| `suite_name` | `OrderSuite` |
| `status` | `broken` |
| `duration_ms` | `2310` |
| `error_message` | `Connection refused: orders-db:5432 (attempt 3)` |
| `stack_trace` | the text of the `<error>` element, at most 8,000 characters |

The status is `broken`, not `failed`, because the parser keeps the JUnit distinction: `<failure>` becomes `failed` and `<error>` becomes `broken`. A parser error, an empty report or more than 50,000 results marks the receipt `failed` with a code such as `parse_error` or `empty_report`. Other errors are retried up to three times.

**Identity.** A test needs a name that survives across runs:

```python
key = f"{class_name or ''}::{test_name}"
return hashlib.sha256(key.encode()).hexdigest()[:16]
```

For the example, the SHA-256 of `com.shop.OrderApiTest::test_create_order` starts with `0b34cb92e65c2d5f`, and that string is the test's `test_fingerprint` in every run. The suite name is not part of it.

A row in `test_cases` is unique per run and fingerprint, so a report that names the same test twice has to be reduced to one row. Retry frameworks write the failed attempt and the passing retry side by side. Duplicates are collapsed before storing and the worst outcome wins (failed, then broken, then skipped, then passed), so a failure is not hidden by a later pass.

The write produces a `test_cases` row and one `test_case_history` row per test and run, which the history rules read later.

## After the rows: finalize, an outbox and a relay

Still inside the same task, `finalize_run` updates the run's totals and then runs a series of steps, each in its own database session so that one failure does not stop the others. They include assignment of each failed test to an owner, tags and release linking.

It does not start the analysis. In the same transaction as the totals it writes rows to `run_downstream_outbox`, with status `waiting`, and switches them to `pending` only when every step has finished:

| Operation | Task | Queue | Staged when |
|---|---|---|---|
| `run_notifications` | `dispatch_run_notifications` | `default` | always |
| `transition_notifications` | `dispatch_transition_notifications` | `default` | always |
| `run_completed_webhook` | `dispatch_run_completed_webhook` | `default` | always |
| `suite_comparison` | `precompute_suite_comparisons_for_run` | `ai_analysis` | `run_ai` is true |
| `agent_pipeline` | `run_agent_pipeline` | `ai_analysis` | `run_ai` is true |

Celery beat starts `relay_run_downstream_outbox` every minute, and that task publishes the pending rows. So for an uploaded file, analysis is queued up to a minute after finalize ends. Once finalize has committed, a worker crash loses nothing: the intent is a database row and the relay publishes it.

The table also defines `--no-ai`. The CLI flag sends `run_ai=false`. The last two rows are then never staged, and `transition_notifications` carries `run_ai: false`, which stops the automatic Investigator run. Everything else is unchanged.

## One category for each failure

`run_agent_pipeline` runs a LangGraph workflow of type `offline` with five stages: `ingestion`, then `anomaly_detection` and `root_cause_analysis` in parallel, then `summary`, then `triage`. `triage` runs only when an analysis passes the confidence gate and is not flaky, so a run answered only by keyword rules skips it.

`root_cause_analysis` gives each failed or broken test one of six categories: `PRODUCT_BUG`, `INFRASTRUCTURE`, `TEST_DATA`, `AUTOMATION_DEFECT`, `FLAKY` or `UNKNOWN`. For each test it checks, in this order:

1. **A stored correction** for this fingerprint in this project. If one exists it is used with confidence 95, and no engine runs.
2. **A classification hint**, a project rule of the form "this field contains this text", written by a QA lead. A match is used with confidence 90.
3. **One engine**, chosen by the analysis mode.

The mode is `auto` by default (`ANALYSIS_MODE`). Auto resolves once, when the pipeline starts, and the result is frozen for the run:

1. the ML classifier, if a trained model is loaded;
2. otherwise the language model, if a provider is configured and the cached probe has not reported it unavailable;
3. otherwise the rules engine.

If the classifier or the model fails on a test, the rules engine answers and the stored record names the fallback.

**The rules engine** reads the test's own history first (a regression after a passing streak, or a flaky mix of passes and failures), then looks for keywords in the lower-cased error message. The first match wins. Its duration and suite-level rules sit before the keywords, but the pipeline does not pass their inputs, so they are never reached. Each rule has a fixed confidence in `confidence_bands.py`. The example message contains "connection refused", which is the rule `pattern.connection_refused`: `INFRASTRUCTURE`, confidence 70.

**The ML classifier** is a scikit-learn `HistGradientBoostingClassifier` trained on the instance's own confirmations and corrections, plus unreviewed `ai_analysis` rows with confidence 80 or more, down-weighted and capped at 30% of the set. Celery beat starts training each night at 03:10 UTC (`ML_RETRAIN_ENABLED`, on by default). It needs at least 200 samples (`ML_MIN_TRAINING_SAMPLES`), and a new model goes into service only if it scores at least 0.80 on held-out data (`ML_ACCURACY_THRESHOLD`).

**The language-model path** makes one fast classification call. If its confidence is below the agent's minimum (80 by default), or the test carries more than one kind of evidence, a tool-using agent capped at 6 iterations writes the explanation. If a model call fails, the rules engine answers.

Two checks then apply to an engine's answer. Confidence is capped where the evidence is thin: an answer with no evidence reference cannot exceed 50, and `UNKNOWN` cannot exceed 40. Then the confidence gate compares the final number with the threshold, 80 by default (`AI_CONFIDENCE_THRESHOLD`), and sets `requires_human_review` when it is lower. No keyword rule scores above 75, so with default settings every keyword answer carries the review marker.

## The stored analysis

The result is upserted into `ai_analysis`, one row per test case, and earlier answers are kept in `ai_analysis_versions`. MongoDB holds the run summary (`run_summaries`) and, for a model call only, the prompt and tool steps (`ai_analysis_payloads`). `GET /api/v1/analyze/{test_case_id}` returns the stored row without running anything. For the example, answered by the rules engine in Auto mode, the response has this shape (trimmed; field names from the `AnalysisResponse` schema):

```json
{
  "test_case_id": "<test-case-id>",
  "analysis_id": "<analysis-id>",
  "failure_category": "INFRASTRUCTURE",
  "root_cause_summary": "Network connectivity issue: connection refused or reset. Check upstream service health.",
  "confidence_score": 70,
  "is_flaky": false,
  "evidence_references": [
    {"source": "rules_engine", "excerpt": "Connection refused: orders-db:5432 (attempt 3)"}
  ],
  "tools_used": [],
  "llm_provider": "none",
  "llm_model": "rules_engine",
  "requires_human_review": true,
  "provenance": {
    "mode_requested": "auto",
    "mode_resolved": "rules",
    "mode_used": "rules",
    "fallback_from": null,
    "fallback_reason": null,
    "confidence_basis": "heuristic_estimate",
    "threshold_check": {"threshold": 80, "observed_confidence": 70, "passed": false, "source": "env_default"}
  },
  "low_confidence": true,
  "confidence_gate_status": "below_threshold"
}
```

`provenance` separates the mode that was asked for, the mode Auto resolved to and the engine that answered. `threshold_check` is the gate as evaluated when the analysis ran, and `confidence_gate_status` is evaluated again against the current threshold each time the row is read.

The review marker is `requires_human_review`. **Correct** writes an `ai_feedback` row with a `corrected_category` and updates the `ai_analysis` row: the new category, confidence 95, marker off. **Confirm** writes an `ai_feedback` row too, but leaves the analysis and its marker as they are.

A correction is not copied forward. At the start of the next run's `root_cause_analysis` stage, one query joins `ai_feedback` to `ai_analysis`, `test_cases` and `test_runs` and returns the newest correction for each failing fingerprint in the project. Both kinds of feedback are also labels for the next classifier training.

## Similar failures: three different mechanisms

**Failure groups** on the Failures page are text matching. The signature is the first line of the error message with hex ids, timestamps and runs of digits replaced by `#`, lower-cased and cut to 80 characters. The example becomes `connection refused: orders-db:# (attempt #)`. The signature is computed inside the SQL statement and nothing is stored.

**Clusters** belong to the deep analysis, a 20-stage workflow that a person starts for one run. Its `failure_clustering` stage embeds the run's error messages into an in-memory collection and groups messages whose squared L2 distance is 0.5 or less. Without an embedding model it falls back to word overlap (Jaccard similarity of 0.75 or more).

**The semantic index** is a ChromaDB collection, `test_case_search`, that holds an embedding of each test's name, suite, error message and step text. `reindex_search` updates it after each successful ingest and hourly. It serves the **Similar failures** tab of a test and the Semantic and Hybrid search modes. It is built by an embedding model. On a new install that is ChromaDB's bundled `all-MiniLM-L6-v2`, run inside the backend. No language model is involved, and the index does not change how a failure is classified.

## The Investigator, and what runs with no model

When a run contains a newly failing test, `dispatch_transition_notifications` starts an investigation (`run_agent_investigation`, queue `ai_analysis`), subject to the agent's policy and daily budget. It is shown as **Agent Investigation** on the Root cause page and starts in Shadow mode, which records findings and changes nothing.

It tests five explanations, each with a pure function over data gathered once. The thresholds are constants in `hypotheses.py`:

| Hypothesis | Validated when |
|---|---|
| `infra` | the larger of the broken share and the infrastructure share of the run's failures is at least half (a wide spread across suites adds 0.1) |
| `commit` | the commit differs from the baseline run and at least half of the failures are new |
| `environment` | the namespace, node or environment differs from the baseline, or the run took at least twice as long |
| `known_flaky` | at least 60% of the new failures are quarantined or known flaky tests |
| `regression` | a core of new failures that are neither flaky nor infrastructure covers at least half of the new failures |

Synthesis is also code. Only validated hypotheses compete and the highest confidence wins. If the top two are fewer than 10 points apart and come from different families (platform, tests, product code), the verdict is `unknown` with confidence 25. A configured model may re-weigh each hypothesis once and write the narrative. With `AI_OFFLINE_MODE=true`, the default, those calls are skipped.

What each part needs:

| Step | Needs |
|---|---|
| Parsing, fingerprint, storage, owners, release linking | nothing beyond the worker |
| Failure groups (signatures) | nothing; SQL |
| Corrections and classification hints | nothing |
| Rules engine | nothing |
| ML classifier | a model trained on this instance; no language model |
| Run summary | nothing; it is built from stored results when no model is in use |
| Investigator verdict | nothing; a model only adds a re-weighing and a narrative |
| Clusters in a deep analysis | an embedding model, or the word-overlap fallback |
| Similar failures, Semantic and Hybrid search | ChromaDB and an embedding model |
| LLM analysis mode | a language model |

## What it does not do

- **The fingerprint knows only the class name and the test name.** Renaming a test or moving it to another class starts a new history, and an earlier correction no longer applies.
- **A correction does not generalise.** It is reused for the same test in the same project.
- **Confidence is not a probability.** A rule band, a classifier score, 90 for a hint and 95 for a correction share one field.
- **The rules engine does not read stack traces.** A failure with an empty or generic message comes back as `UNKNOWN` at 30.
- **Two things are not immediate or automatic.** Analysis waits for the once-a-minute relay, and embedding clusters need a deep analysis that someone starts.
- **The semantic index can be empty.** The default Compose stack starts ChromaDB only with the `local-llm` profile, and offline mode blocks the download of the MiniLM model file.
- **The review marker is a label.** By default nothing waits for a person to approve an analysis.

## Try it

Install the CLI as described in [Getting started for developers and SDETs](../getting-started/developer-sdet.md), then upload a report with a failure and read the stored analysis:

```bash
testlookup upload file results.xml --project "$TESTLOOKUP_PROJECT" --build build-101 --wait
testlookup tests list <run-id> --status BROKEN
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/analyze/<test-case-id>"
```

The analysis endpoint needs the QA Engineer role and answers 404 until the test has been analysed. To see a correction reused, select **Correct** on the result, upload the report again under a new build label and read the new analysis: `provenance.mode_used` is `human_corrected`.

## Related

- [Find out why tests failed](../guides/failure-analysis.md): the rule order, hints, the Failures page.
- [AI and LLM setup](../guides/ai-and-llm-setup.md): analysis mode, models, the embedding model.
- [Agents and assistants](../guides/agents-and-assistants.md): the deep analysis and the Investigator.
- Reference: [Getting results in](../../../../user-guide/getting-results-in.md), [AI features](../../../../user-guide/ai-features.md), [Ingestion pipeline](../../../pipelines/ingestion.md), [AI pipeline](../../../pipelines/ai.md), [Getting started for QA engineers](../getting-started/qa-engineer.md), [Configuration](../../../operations/configuration.md).
