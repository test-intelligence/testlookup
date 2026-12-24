// Blog post "Running TestLookup with a local model: what offline mode blocks, and what it does not": the checks one model call passes, in code order, and which other outbound paths read the variable.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 890, {
  title: 'What stands between a prompt and the network when AI_OFFLINE_MODE is true',
  desc: 'Left, top to bottom: the six checks one model call passes. get_llm reads the effective configuration, where offline is the environment variable or the stored override. enforce_provider_policy_async refuses openai, gemini, anthropic and openrouter and any address that does not resolve only to loopback or private addresses. BudgetedLLM.ainvoke checks the pipeline budget and the circuit breaker. sanitize_invocation redacts secret and personal-data shapes. cost.reserve and cluster_llm_slot take a cost reservation and a concurrency slot. LocalOnlyNetworkBackend resolves the name again, requires every answer to be a loopback or private address, dials that address and checks the peer. The call then reaches a model server on a loopback or private address. Right: when a step refuses, the rules engine classifies that test and the reason is stored. Below it, the other outbound paths fall into three groups: a hard gate for Jira, GitHub, GitLab, outbound webhooks, Splunk, OpenShift, Prometheus, knowledge sources, the Fixer and the Investigator model steps; a destination check for Slack, Teams and email; and no check at all for single sign-on, Vault, OpenTelemetry export, the object-store endpoint, the ChromaDB host and the database and Redis URLs.',
});
d.heading('What stands between a prompt and the network', 'One model call with AI_OFFLINE_MODE=true, in code order, and which other outbound paths read the variable.');

const LX = 40, LW = 560, top = 128, inner = 18, bw = LW - inner * 2, bh = 78, pitch = 94;
const steps = [
  ['get_llm()', 'Reads the effective configuration. Offline is the environment variable OR the stored override, so a setting can only tighten it.', 'neutral'],
  ['enforce_provider_policy_async()', 'Refuses openai, gemini, anthropic and openrouter. A base URL must resolve only to loopback or private addresses.', 'red'],
  ['BudgetedLLM.ainvoke()', 'Stops if the pipeline budget is spent, or if the circuit breaker is open after 5 failed calls in a row (120 s).', 'amber'],
  ['sanitize_invocation()', 'Replaces text shaped like a credential, an email address, a phone or card number, or an IPv4 address.', 'purple'],
  ['cost.reserve() and cluster_llm_slot()', 'Reserves the call against the project cost cap, then waits for one of LLM_CLUSTER_MAX_CONCURRENT (4) slots.', 'amber'],
  ['LocalOnlyNetworkBackend.connect_tcp()', 'Resolves the name again, requires every answer to be loopback or private, dials that address and checks the peer.', 'red'],
];
const fh = inner + 10 + steps.length * pitch + 94;
d.frame(LX, top, LW, fh, 'One model call', { tone: 'white' });
const sy = i => top + 24 + i * pitch;
steps.forEach(([title, line, tone], i) => {
  d.box(LX + inner + 34, sy(i), bw - 34, bh, title, [line], { tone });
  d.step(LX + inner + 13, sy(i) + bh / 2, i + 1, { color: C.muted });
  if (i) d.arrow([[LX + LW / 2 + 17, sy(i - 1) + bh], [LX + LW / 2 + 17, sy(i) - 2]]);
});
const dy = sy(steps.length);
d.arrow([[LX + LW / 2 + 17, sy(steps.length - 1) + bh], [LX + LW / 2 + 17, dy - 2]]);
d.box(LX + inner + 34, dy, bw - 34, 78, 'Model server on a loopback or private address', ['ollama, lmstudio, localai or vllm. Default http://ollama:11434 in Compose.'], { tone: 'green' });

const RX = 660, RW = 500;
d.box(RX, top, RW, 112, 'A refusal becomes a rules result', ['In failure analysis, an error at any step is caught per test. The rules engine classifies that test and the stored result records fallback_from and fallback_reason.'], { tone: 'green', badge: 'Fallback' });
d.arrow([[LX + LW, top + 56], [RX - 2, top + 56]], { label: 'refused', labelAt: [(LX + LW + RX) / 2, top + 44] });

const oy = top + 150, oh = fh - 150;
d.frame(RX, oy, RW, oh, 'Other outbound paths', { tone: 'white' });
const obw = RW - inner * 2, ox = RX + inner;
d.box(ox, oy + 26, obw, 150, 'Switched off', ['Jira, GitHub, GitLab, outbound webhooks, Splunk, OpenShift and Prometheus lookups, Confluence and URL knowledge sources, the Fixer and the Investigator\u2019s model steps. Each call site checks the variable itself and returns before any request.'], { tone: 'red', badge: 'Hard gate' });
d.box(ox, oy + 200, obw, 160, 'Judged by where the destination resolves', ['Slack, Teams and the SMTP relay. The deployment\u2019s own destination is allowed on a loopback or private address, or on a host in OFFLINE_NOTIFICATION_ALLOWED_HOSTS. A personal or team webhook must be on a private address with its origin in WEBHOOK_PRIVATE_ALLOWED_ORIGINS.'], { tone: 'amber', badge: 'Residency' });
d.box(ox, oy + 384, obw, oh - 384 - inner, 'Never reads the variable', ['Single sign-on (OIDC, SAML), Vault, OpenTelemetry export, the object-store endpoint, the ChromaDB host, the PostgreSQL, MongoDB and Redis URLs. Your network is the control.'], { tone: 'neutral', badge: 'Your network' });
d.footer('The stored Offline setting tightens model calls only. The integrations and notifications on the right read the environment variable; the last box reads nothing.');
d.save(new URL('../blog-local-model-and-offline-mode.svg', import.meta.url).pathname);
