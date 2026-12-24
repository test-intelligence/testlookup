// Platform administrator guide: what a default Compose install runs and where data lives.
// Service names and host ports are the ones in docker-compose.yml.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 690, {
  title: 'What a default TestLookup install runs',
  desc: 'A browser reaches the frontend on port 3000, which passes API calls to the backend on port 8000. An MCP client reaches the mcp service on port 8002. The backend hands tasks to the worker, worker-children and beat services. Data lives in PostgreSQL, MongoDB, Valkey and an S3-compatible object store. Ollama and ChromaDB are optional and local. While AI_OFFLINE_MODE is true, hosted model providers and outbound integrations are refused.',
});
d.heading('What a default TestLookup install runs', 'Compose service names and host ports. Every port binds to 127.0.0.1 unless you change it.');

// Clients
d.box(40, 122, 190, 76, 'Browser', ['People using the web app'], { tone: 'blue' });
d.box(40, 222, 190, 76, 'MCP client', ['An AI assistant that reads test data'], { tone: 'blue' });

// Application services
d.frame(280, 104, 530, 312, 'TestLookup services');
d.box(300, 122, 200, 82, 'frontend', ['Port 3000', 'Web app, sends /api on'], { tone: 'white' });
d.box(300, 218, 200, 82, 'mcp', ['Port 8002', 'MCP server over SSE'], { tone: 'white' });
d.box(570, 122, 220, 178, 'backend', ['Port 8000', 'The API for the web app, CI, the CLI and SDKs', 'Health: /health/ready', 'API reference: /api-docs'], { tone: 'white' });
d.box(300, 328, 490, 70, 'worker, worker-children, beat', ['Background workers and the scheduler: ingestion, analysis, digests'], { tone: 'white' });

d.arrow([[230, 163], [298, 163]]);
d.arrow([[230, 259], [298, 259]]);
d.arrow([[500, 163], [568, 163]]);
d.arrow([[500, 259], [568, 259]]);
d.arrow([[680, 300], [680, 326]], { label: 'tasks', labelAt: [716, 314] });

// Data stores
d.frame(40, 462, 770, 172, 'Where data lives');
const stores = [
  ['postgres', 'PostgreSQL 16', 'Port 5433', 'Users, projects, runs, results, test cases, audit'],
  ['mongo', 'MongoDB 7', 'Port 27017', 'Raw results, logs, AI analysis documents'],
  ['redis', 'Valkey 8', 'Port 6379', 'Task queue, live streams, caches'],
  ['minio', 'S3-compatible store', 'Port 9000', 'Uploaded reports, attachments, exports'],
];
stores.forEach((s, i) => d.box(56 + i * 187, 482, 177, 138, s[0], s.slice(1), { tone: 'neutral' }));
d.arrow([[545, 398], [545, 460]], { label: 'read and write', labelAt: [612, 430], both: true });

// Optional local AI
d.frame(860, 104, 300, 226, 'Optional: local-llm profile', { tone: 'purple' });
d.box(876, 124, 268, 96, 'ollama', ['Port 11434', 'Local models, default qwen2.5:7b-instruct'], { tone: 'white' });
d.box(876, 230, 268, 84, 'chromadb', ['Port 8001 (source-built stack only)', 'Vector index for search by meaning'], { tone: 'white' });
d.arrow([[790, 163], [874, 163]], { color: C.green, label: 'allowed', labelAt: [832, 147] });

// Offline boundary
d.frame(860, 366, 300, 268, 'Refused in offline mode', { tone: 'red', dashed: true });
d.text(876, 402, 'AI_OFFLINE_MODE=true, the default', { size: 13, weight: 700, fill: C.red, maxW: 270 });
let y = 436;
[
  ['Hosted models', ['openai, gemini, anthropic, openrouter']],
  ['Integrations', ['Jira, GitHub, GitLab, outbound webhooks']],
  ['Notifications', ['Slack, Teams and mail relays outside', 'your network, unless allow-listed']],
].forEach((r) => {
  d.text(876, y, r[0], { size: 13, weight: 700 });
  r[1].forEach((l, k) => d.text(876, y + 19 + k * 17, l, { size: 12.5, fill: C.muted, maxW: 270 }));
  y += 19 + r[1].length * 17 + 22;
});
d.arrow([[790, 384], [858, 384]], { color: C.red, dashed: true, label: 'refused', labelAt: [826, 368] });

d.footer('Not shown: one-time jobs (db-budget-check, db-migrate, minio-setup, and seed-init for demo data) and, in the source-built stack, the Flower worker monitor on port 5555.');
d.save(new URL('../deployment-overview.svg', import.meta.url).pathname);
