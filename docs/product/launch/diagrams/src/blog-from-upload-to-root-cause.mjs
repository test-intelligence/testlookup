// Blog post "From upload to root cause": the tasks, queues and stores one uploaded failure passes through.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 742, {
  title: 'The tasks, Celery queues and stores behind one uploaded test failure',
  desc: 'Five numbered steps run in order. Step 1, POST /api/v1/ingest/file in the API process, stores the payload and a receipt and answers 202. Step 2, the task ingest_uploaded_file on the ingestion queue, parses the report, computes a fingerprint for each test and upserts the rows. Step 3, finalize_run in the same task, updates aggregates, assigns owners, links the release and stages outbox rows. Step 4, the task relay_run_downstream_outbox on the default queue, is started by Celery beat every minute and publishes the staged rows. Step 5, the task run_agent_pipeline on the ai_analysis queue, runs the offline workflow. Three side tasks follow: reindex_search after step 2, and dispatch_transition_notifications and precompute_suite_comparisons_for_run after step 4. A lower row lists what each store holds: the object store, PostgreSQL, Valkey, MongoDB and ChromaDB.',
});
d.heading('One uploaded failure: tasks, queues and stores', 'Task, queue, table and collection names are the ones in the backend code. The badge on a task is its Celery queue.');

// Row A: the main chain. A title starts with a line break so that it sits under the queue badge.
const ay = 124, ah = 140, widths = [196, 196, 170, 250, 208], xs = [];
widths.reduce((x, w) => { xs.push(x); return x + w + 20; }, 40);
d.frame(24, 104, 1152, 318, 'What runs, in order');
const chain = [
  ['POST /api/v1/ingest/file', ['Checks role and limits, stores the payload and a receipt, answers 202.'], 'blue', 'API process'],
  ['ingest_uploaded_file', ['Parses the report, computes a fingerprint for each test, upserts the rows.'], 'neutral', 'ingestion'],
  ['finalize_run', ['Same task. Aggregates, owners, release link. Stages outbox rows.'], 'neutral', 'ingestion'],
  ['relay_run_downstream_outbox', ['Started by Celery beat every minute. Publishes the staged rows.'], 'neutral', 'default'],
  ['run_agent_pipeline', ['Workflow offline: ingestion, anomaly_detection, root_cause_analysis, summary, triage.'], 'purple', 'ai_analysis'],
];
chain.forEach(([title, lines, tone, badge], i) => {
  d.box(xs[i], ay, widths[i], ah, '\n' + title, lines, { tone, badge, titleSize: 12.5 });
  d.step(xs[i] + 24, ay + 19, i + 1, { color: tone === 'purple' ? C.purple : tone === 'blue' ? C.blue : C.muted });
  if (i) d.arrow([[xs[i - 1] + widths[i - 1], ay + ah / 2], [xs[i] - 2, ay + ah / 2]]);
});

// Row B: side tasks
const by = 304, bh = 100;
d.box(xs[1], by, 250, bh, '\nreindex_search', ['Queued by step 2. Updates the semantic index.'], { badge: 'default', titleSize: 12.5 });
d.box(516, by, 296, bh, '\ndispatch_transition_notifications', ['A newly failing test starts run_agent_investigation on ai_analysis.'], { tone: 'purple', badge: 'default', titleSize: 12.5 });
d.box(832, by, 308, bh, '\nprecompute_suite_comparisons_for_run', ['Compares this run with earlier runs of the suite.'], { tone: 'purple', badge: 'ai_analysis', titleSize: 12.5 });
d.arrow([[xs[1] + 98, ay + ah], [xs[1] + 98, by - 2]]);
d.arrow([[xs[3] + 60, ay + ah], [xs[3] + 60, by - 2]]);
d.arrow([[xs[3] + 222, ay + ah], [xs[3] + 222, by - 2]]);

// Row C: stores
const sy = 478, sh = 188, bw = 204, ax = (i) => 40 + i * (bw + 20);
d.frame(24, 454, 1152, 232, 'Where each piece is stored');
const stores = [
  ['Object store', ['Step 1: the queued payload of the upload.', 'Step 2: a copy of the report, unless the project sets discard_raw_uploads.']],
  ['PostgreSQL', ['upload_dispatch_receipts', 'test_runs, test_cases, test_case_history', 'run_downstream_outbox', 'ai_analysis, ai_analysis_versions', 'ai_feedback (confirmations and corrections)']],
  ['Valkey', ['The Celery broker for every queue.', 'Rate-limit counters for ingest.', 'Live-stream events until the session is persisted.']],
  ['MongoDB', ['run_summaries: the report of the summary stage.', 'pipeline_event_log: one document per pipeline event.', 'ai_analysis_payloads: prompt and tool steps, model path only.']],
  ['ChromaDB', ['test_case_search: embeddings of test names, suites, error messages and step text.', 'Optional. Used by Similar failures and by Semantic and Hybrid search.']],
];
stores.forEach(([title, lines], i) => d.box(ax(i), sy, bw, sh, title, lines, { tone: i === 4 ? 'teal' : 'neutral', lineSize: 12 }));

d.footer('With run_ai=false (the CLI flag --no-ai) step 5 and the suite comparison are not staged, and no investigation starts. Steps 1 to 4 still run.');
d.save(new URL('../blog-from-upload-to-root-cause.svg', import.meta.url).pathname);
