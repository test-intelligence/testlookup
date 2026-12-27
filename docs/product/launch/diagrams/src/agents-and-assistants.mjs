// Use-case guide "Automate analysis with agent workflows and AI assistants":
// the three automation surfaces, how each signs in, and what each may change.
import { Diagram } from './lib.mjs';
const d = new Diagram(1200, 922, {
  title: 'Three ways to automate TestLookup: the MCP server, the CLI and the REST API',
  desc: 'Three columns. An AI assistant or coding agent uses the MCP server, which signs in as a user (username and password on stdio, a bearer access token on port 8002) or with an API key where the operator allows it; its read tools answer directly, six tools write directly, thirteen tools wait for a person to approve in the browser with a fresh MFA code, and create_defect only previews. A CI job or script uses the testlookup CLI with an API key or a saved login; it writes with the role and scopes of that key. An integration or a registered agent identity uses the REST API with an API key or a session token. All three end at the same API, which checks role, project and key scope on every call and records changes in the activity log.',
});
d.heading('Three ways to automate TestLookup', 'Each one signs in differently. All three end at the same API, with the same role and project checks.');

const X0 = 40, GAP = 20, W = 360, bx = 16, bw = W - 2 * bx;
const cx = (i) => X0 + i * (W + GAP);
const TY = 112, TH = 82;           // who uses it
const FY = TY + TH + 42, FH = 522; // surface frame

// Who uses it
const who = [
  ['AI assistant or coding agent', ['A desktop assistant, an IDE agent, or a', 'networked agent that speaks MCP.']],
  ['CI job or shell script', ['A pipeline step, a nightly job, or a person', 'at a terminal.']],
  ['Your own integration', ['Any HTTP client, or a registered agent', 'identity with its own project key.']],
];
who.forEach(([t, l], i) => {
  d.box(cx(i), TY, W, TH, t, l, { tone: 'blue' });
  d.arrow([[cx(i) + W / 2, TY + TH], [cx(i) + W / 2, FY - 12]]);
});

d.frame(cx(0), FY, W, FH, 'MCP server (mcp/)');
d.frame(cx(1), FY, W, FH, 'testlookup CLI (cli/)');
d.frame(cx(2), FY, W, FH, 'REST API (/api/v1)');

// Row 1: how it signs in
const r1 = FY + 24, h1 = 128;
d.box(cx(0) + bx, r1, bw, h1, 'Signs in as a user or an API key', [
  'stdio: a username and password, or TESTLOOKUP_API_KEY.',
  'Port 8002: an access token on every request,',
  'or an API key where the operator allows it.',
], { tone: 'neutral' });
d.box(cx(1) + bx, r1, bw, h1, 'API key or saved login', [
  'TESTLOOKUP_URL and TESTLOOKUP_API_KEY in the environment,',
  'or a profile saved by testlookup auth login.',
], { tone: 'neutral' });
d.box(cx(2) + bx, r1, bw, h1, 'API key or session token', [
  'X-API-Key: a personal key, a project key, or an agent identity key.',
  'Or Authorization: Bearer with a session token (30 minutes).',
], { tone: 'neutral' });

// Row 2: reads
const r2 = r1 + h1 + 14, h2 = 86;
d.box(cx(0) + bx, r2, bw, h2, 'Read tools answer directly', [
  'Runs, failures, flaky tests, release gate, activity. Report text is marked as data.',
], { tone: 'green' });
d.box(cx(1) + bx, r2, bw, h2, 'Reads need project:read', [
  'runs get, intelligence show, ci-verdict, release gate.',
], { tone: 'green' });
d.box(cx(2) + bx, r2, bw, h2, 'Reads need project:read', [
  'An agent identity reads only the project its key is bound to.',
], { tone: 'green' });

// Row 3: writes
const r3 = r2 + h2 + 14, h3 = 128;
d.box(cx(0) + bx, r3, bw, h3, '6 tools write directly', [
  'QA Engineer account; QA Lead for the first and the last.',
  'create_project, trigger_ai_analysis, trigger_deep_analysis, refresh_intelligence, start_investigation, propose_quarantine.',
], { tone: 'purple' });
d.box(cx(1) + bx, r3, bw, h3, 'Writes follow the key\'s scopes', [
  'upload file and deep start need project:write and QA Engineer.',
  'QA Lead commands need project:admin.',
], { tone: 'purple' });
d.box(cx(2) + bx, r3, bw, h3, 'Writes follow the key\'s scopes', [
  'Same checks as the CLI. Send an Idempotency-Key with an upload so a retry does not create a second run.',
], { tone: 'purple' });

// Row 4: approval / limits
const r4 = r3 + h3 + 14, h4 = 96;
d.box(cx(0) + bx, r4, bw, h4, '13 tools wait for approval', [
  'A person approves the exact action in the browser with a fresh MFA code. create_defect only previews.',
], { tone: 'amber' });
d.box(cx(1) + bx, r4, bw, h4, 'No approval step', [
  'Give a CI key only the scopes it needs. A QA Lead key with project:admin can approve and reject.',
], { tone: 'amber' });
d.box(cx(2) + bx, r4, bw, h4, 'No approval step', [
  'An agent identity ranks as Viewer. It cannot approve, sign, decide a release or create keys.',
], { tone: 'amber' });

// Common API
const AY = FY + FH + 40, AH = 84;
for (let i = 0; i < 3; i++) d.arrow([[cx(i) + W / 2, FY + FH], [cx(i) + W / 2, AY - 2]]);
d.box(X0, AY, 1120, AH, 'TestLookup API', [
  'Every call is checked for role, project membership and key scope.', 'Changes are recorded in the project activity log with the actor: a person, an API key, a built-in agent or the system.',
], { tone: 'neutral' });

d.footer('TESTLOOKUP_MCP_READ_ONLY=true makes the MCP server refuse every change. Outbound integrations stay off while AI_OFFLINE_MODE=true, the default.');
d.save(new URL('../agents-and-assistants.svg', import.meta.url).pathname);
