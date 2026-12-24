// AI and LLM setup guide: the three ways to run AI analysis, side by side, and what crosses the edge of your network in each.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 800, {
  title: 'Three ways to run AI analysis, and what leaves your network',
  desc: 'Three setups side by side. With no language model you change nothing: the rules engine classifies every failure, the ML classifier joins once it has trained on 200 samples, the features that write with a model are not available, and no model call is made. With a local model you run make dev-llm or the local-llm Compose profile and use the provider ollama, lmstudio, localai or vllm: the language model becomes a third engine, Ask AI and the writing features work, the Fixer and the model steps of the Investigator stay idle, and prompts go only to a loopback or private-network address while AI_OFFLINE_MODE stays true. With a hosted provider you set AI_OFFLINE_MODE=false, restart, choose openai, gemini, anthropic or openrouter and store an API key: the same features work, and each prompt, after a pattern filter for secrets and personal data, crosses the edge of your network to the provider.',
});
d.heading('Three ways to run AI analysis, and what leaves your network', 'The same product in each column. With offline mode on, only the third sends prompts to a service outside your network.');

const cols = [
  {
    x: 40, label: '1. No language model', tone: 'green',
    doTitle: 'Nothing to set up',
    doLines: ['make dev, make quickstart or a plain release install. AI_OFFLINE_MODE=true is the default.'],
    engTitle: 'Rules, then ML',
    engLines: ['The rules engine answers from the first upload. The ML classifier takes over once it has trained on 200 samples.'],
    featTitle: 'Not available',
    featLines: ['Ask AI, written root-cause explanations, generated test cases and plans.'],
    endTitle: 'No model call is made',
    endLines: ['Rules and ML run inside TestLookup, on the CPU.'],
  },
  {
    x: 420, label: '2. Local model', tone: 'green',
    doTitle: 'Start a model server',
    doLines: ['make dev-llm, or the local-llm Compose profile. Provider ollama, lmstudio, localai or vllm.'],
    engTitle: 'Rules, ML and the model',
    engLines: ['In Auto mode a trained ML classifier still comes first, then the model, then rules. A failed model call falls back to rules.'],
    featTitle: 'Available',
    featLines: ['Ask AI, written explanations, generated test cases and plans. The Fixer and the Investigator\u2019s model steps stay idle while AI_OFFLINE_MODE is true.'],
    endTitle: 'Model on your own network',
    endLines: ['Only a loopback or private-network address is accepted while offline mode is on.'],
  },
  {
    x: 800, label: '3. Hosted provider', tone: 'amber',
    doTitle: 'Turn offline mode off',
    doLines: ['AI_OFFLINE_MODE=false and a restart. Provider openai, gemini, anthropic or openrouter, and an API key.'],
    engTitle: 'Rules, ML and the model',
    engLines: ['The same order and the same fallback to rules. A per-project cost budget can cap what is spent.'],
    featTitle: 'Available',
    featLines: ['Everything in column 2. Jira, GitHub, GitLab, webhooks, the Fixer and the Investigator are no longer refused, because offline mode is off.'],
    endTitle: 'Prompt leaves your network',
    endLines: ['Test names, error text, stack traces and history, after a pattern filter for secrets.'],
  },
];
const W = 360, top = 124, inner = 16, bw = W - inner * 2;
const rowH = 112, rowY = [0, 1, 2, 3].map(i => top + 22 + i * 128);
const edgeY = 690;
for (const c of cols) {
  d.frame(c.x, top, W, 534, c.label, { tone: 'white' });
  const bx = c.x + inner;
  d.box(bx, rowY[0], bw, rowH, c.doTitle, c.doLines, { tone: 'blue', badge: 'You do' });
  d.box(bx, rowY[1], bw, rowH, c.engTitle, c.engLines, { tone: 'purple', badge: 'Classifies failures' });
  d.box(bx, rowY[2], bw, rowH, c.featTitle, c.featLines, { tone: 'neutral', badge: 'Model features' });
  d.box(bx, rowY[3], bw, rowH, c.endTitle, c.endLines, { tone: c.tone, badge: 'Prompts go to' });
  for (let i = 0; i < 3; i++) d.arrow([[c.x + W / 2, rowY[i] + rowH], [c.x + W / 2, rowY[i + 1] - 2]]);
}
// Edge of the network
d.raw(`<line x1="40" y1="${edgeY}" x2="1160" y2="${edgeY}" stroke="${C.muted}" stroke-width="1.5" stroke-dasharray="7 6"/>`);
d.raw(`<rect x="52" y="${edgeY - 10}" width="196" height="20" rx="4" fill="${C.bg}"/>`);
d.text(60, edgeY + 4, 'EDGE OF YOUR NETWORK', { size: 11, weight: 700, fill: C.muted });
// Below the edge
d.pill(40 + W / 2 - 62, edgeY + 22, 'No prompt crosses', { tone: 'green' });
d.pill(420 + W / 2 - 62, edgeY + 22, 'No prompt crosses', { tone: 'green' });
d.box(800 + inner, edgeY + 16, bw, 44, 'The provider\u2019s API', [], { tone: 'red', align: 'center' });
d.arrow([[800 + W / 2, rowY[3] + rowH], [800 + W / 2, edgeY + 14]], { color: C.red });
d.footer('Offline mode is a rule inside the application, not a firewall. The pattern filter runs on every prompt in every setup; it does not remove test names, code or host names.');
d.save(new URL('../ai-and-llm-setup.svg', import.meta.url).pathname);
