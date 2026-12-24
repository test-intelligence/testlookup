// Blog post "Connecting an AI assistant to TestLookup through MCP":
// the life of one gated tool call, from proposal to the guarded write.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 768, {
  title: 'The review gate for a gated MCP tool call',
  desc: 'Three lanes: the MCP server, the TestLookup API and a person in a browser. Step 1: the tool is called without approval_id and the MCP server posts the action and arguments to /api/v1/mcp/write-approvals; the API stores a pending approval that expires in 5 minutes, takes a digest of the target state, and returns approval_id and review_url. Step 2: a person opens the review page in a different signed-in session and approves with a fresh authenticator code, or rejects. Step 3: the tool is called again with the same arguments and approval_id; the MCP server reads the receipt and consumes the approval. Step 4: the MCP server sends the original REST request with the X-MCP-Write-Approval header and the API checks the approval again inside the transaction of the write, then marks it executed. An expired, replayed, changed or drifted approval is refused and nothing changes.',
});
d.heading('The review gate for a gated MCP tool call', 'One approval row moves through pending, approved, consumed and executed. Each step re-checks what the person reviewed.');

const LW = 350, GAP = 35, X0 = 40;
const lx = (i) => X0 + i * (LW + GAP);
const FY = 114, FH = 598, bx = 14, bw = LW - 2 * bx;
const RH = 126, RG = 16, ry = (i) => FY + 26 + i * (RH + RG);
const mid = (i) => ry(i) + RH / 2;

d.frame(lx(0), FY, LW, FH, 'MCP server (mcp/)');
d.frame(lx(1), FY, LW, FH, 'TestLookup API (approval service)');
d.frame(lx(2), FY, LW, FH, 'Person in a browser');

// Step 1: propose
d.box(lx(0) + bx, ry(0), bw, RH, '1. Tool call without approval_id', [
  'POST /api/v1/mcp/write-approvals with the action code and the arguments, as the assistant\'s user.',
], { tone: 'blue' });
d.box(lx(1) + bx, ry(0), bw, RH, 'propose: status pending', [
  'Checks the action\'s role in the project. Stores argument_digest, state_digest and the proposer\'s session.',
  'expires_at is 5 minutes ahead.',
], { tone: 'neutral' });
d.box(lx(2) + bx, ry(0), bw, RH, 'What the handoff carries', [
  'approval_id, review_url, expires_at, action and argument_digest. No arguments and no proof of approval.',
], { tone: 'neutral' });

// Step 2: decide
d.box(lx(0) + bx, ry(1), bw, RH, 'Nothing has changed yet', [
  'The tool result of step 1 has ok: false, mcp_human_approval: true and status pending. The assistant waits.',
], { tone: 'amber' });
d.box(lx(1) + bx, ry(1), bw, RH, 'decide: approved or rejected', [
  'Session credential only, and not the proposer\'s session. The reviewer needs the action\'s role too.',
  'Approving needs a fresh MFA code.',
], { tone: 'amber' });
d.box(lx(2) + bx, ry(1), bw, RH, '2. Review at /mcp-approvals/{id}', [
  'The page shows the action, the project and the exact arguments.',
  'Approve this exact action, or Reject.',
], { tone: 'blue' });

// Step 3: consume
d.box(lx(0) + bx, ry(2), bw, RH, '3. Same call, with approval_id', [
  'GET the status to read the receipt, then POST …/consume with the action, the arguments and the receipt.',
], { tone: 'blue' });
d.box(lx(1) + bx, ry(2), bw, RH, 'consume: status consumed', [
  'Checks the receipt, the argument digest, the expiry, the target state digest and the role.',
  'Works once.',
], { tone: 'neutral' });

// Step 4: execute
d.box(lx(0) + bx, ry(3), bw, RH, '4. The original REST request', [
  'For example POST /api/v1/quarantine/{request_id}/approve, with the header X-MCP-Write-Approval.',
], { tone: 'blue' });
d.box(lx(1) + bx, ry(3), bw, RH, 'enforce_execution: status executed', [
  'Runs in the write\'s own transaction with the target rows locked. Arguments, target, role and expiry are checked again.',
], { tone: 'green' });

// Refusals, right lane rows 3 and 4
d.box(lx(2) + bx, ry(2), bw, RH * 2 + RG, 'Refused, and nothing changes', [
  'approval_expired: past the 5 minutes.',
  'approval_replayed: already consumed.',
  'approval_arguments_mismatch: the call differs from what was reviewed.',
  'approval_target_drifted: the target changed after the proposal, when its state digest was taken.',
  'browser_session_required: an API key.',
  'independent_browser_session_required: the proposer\'s own session tried.',
  'approval_mfa_required: no MFA.',
], { tone: 'red' });

// Arrows between lanes
const a = lx(0) + bx + bw, b = lx(1) + bx, c = lx(1) + bx + bw, e = lx(2) + bx;
d.arrow([[a, mid(0) - 14], [b, mid(0) - 14]]);
d.arrow([[b, mid(0) + 22], [a, mid(0) + 22]], { dashed: true });
d.arrow([[e, mid(1)], [c, mid(1)]], { color: C.amber });
d.arrow([[a, mid(2)], [b, mid(2)]]);
d.arrow([[a, mid(3)], [b, mid(3)]]);
d.arrow([[c, mid(2)], [e, mid(2)]], { color: C.red, dashed: true });

d.footer('Each transition writes a settings audit row, mcp_approval:<approval_id>. A direct REST request without the header skips the gate on 11 of the 12 routes; the account role is the limit.');
d.save(new URL('../blog-connecting-an-ai-assistant-with-mcp.svg', import.meta.url).pathname);
