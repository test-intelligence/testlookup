// Developer / SDET guide: how results get from a test run into TestLookup, and how CI is gated.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 712, {
  title: 'How test results reach TestLookup',
  desc: 'Three ways to send results: a report file through the Upload report button, POST /api/v1/ingest/file or testlookup upload file; a JSON batch through POST /api/v1/ingest; or a live stream from a reporter SDK. Files and batches return 202 with an upload receipt, a worker parses them, and the run appears on the Runs page. A live stream shows on the Live page while it runs. In CI, testlookup ci-verdict then exits 0, 1 or 2.',
});
d.heading('How test results reach TestLookup', 'Three ways in, one run page out. Then CI asks one question: did anything really fail?');

// Row 1: the three ways in (blue = what you send).
const x0 = 40, gap = 20, w = (1200 - 80 - gap * 2) / 3;
const X = [x0, x0 + w + gap, x0 + 2 * (w + gap)];
d.box(X[0], 112, w, 132, 'Report file', [
  'Runs page: Upload report',
  'POST /api/v1/ingest/file',
  'testlookup upload file',
  '11 formats or a .zip, auto-detected',
], { tone: 'blue', badge: 'after the run' });
d.box(X[1], 112, w, 132, 'JSON batch', [
  'POST /api/v1/ingest',
  'Results from your own runner or',
  'script, up to 50,000 per batch',
], { tone: 'blue', badge: 'after the run' });
d.box(X[2], 112, w, 132, 'Live stream', [
  'Reporter SDK in the test process',
  'POST /api/v1/stream/sessions',
  'POST /api/v1/stream/events/batch',
], { tone: 'blue', badge: 'during the run' });

// Row 2: what the server does.
const y2 = 300, h2 = 92;
d.box(X[0], y2, w, h2, '202 Accepted, with a receipt', [
  'The answer carries run_id and task_id',
  'GET /api/v1/ingest/uploads/{task_id}',
]);
d.box(X[1], y2, w, h2, 'Worker parses the upload', [
  'Receipt state: pending, parsing,',
  'ingesting, then succeeded or failed',
]);
d.box(X[2], y2, w, h2, 'Live page', [
  'Tests appear as they finish',
  'Closing the session ends the run',
]);
d.arrow([[X[0] + w / 2, 244], [X[0] + w / 2, y2]]);
d.arrow([[X[1] + w / 2, 244], [X[1] + w / 2, 272], [X[0] + w - 60, 272], [X[0] + w - 60, y2]]);
d.arrow([[X[2] + w / 2, 244], [X[2] + w / 2, y2]]);
d.arrow([[X[0] + w, y2 + h2 / 2], [X[1], y2 + h2 / 2]]);

// Row 3: the run.
const y3 = 448, h3 = 76;
d.box(x0, y3, 1120, h3, 'The run on the Runs page', [
  'Open /runs/{run_id}. Tabs: Tests, Analysis, Changes, Evidence, Timing',
], { titleSize: 16, lineSize: 13, align: 'center' });
d.arrow([[X[1] + w / 2, y2 + h2], [X[1] + w / 2, y3]]);
d.arrow([[X[2] + w / 2, y2 + h2], [X[2] + w / 2, y3]]);

// Row 4: the CI gate.
const y4 = 596, h4 = 60;
d.box(x0, y4, 330, h4, 'testlookup ci-verdict', ['--run <run-id> --project <project-id>'], { tone: 'blue', mono: true, lineSize: 11.5 });
d.arrow([[x0 + 165, y3 + h3], [x0 + 165, y4]], { label: 'in CI, after the upload', labelAt: [x0 + 165, (y3 + h3 + y4) / 2 - 2] });
const fx = 420, fw = 1160 - fx, pad = 14, ew = (fw - pad * 4) / 3;
d.frame(fx, y4 - 16, fw, h4 + 32, 'exit code');
d.box(fx + pad, y4, ew, h4, '0', ['No real failures'], { tone: 'green' });
d.box(fx + pad * 2 + ew, y4, ew, h4, '1', ['A failure is not quarantined'], { tone: 'red' });
d.box(fx + pad * 3 + 2 * ew, y4, ew, h4, '2', ['Run not ready, or an error'], { tone: 'amber' });
d.arrow([[x0 + 330, y4 + h4 / 2], [fx, y4 + h4 / 2]]);
d.save(new URL('../developer-sdet-results-flow.svg', import.meta.url).pathname);
