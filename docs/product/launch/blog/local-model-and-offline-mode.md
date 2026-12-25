# Running TestLookup with a local model: what offline mode blocks, and what it does not

*How one environment variable, one model factory and a connection-level address check keep prompts and integration calls on your own network, and which destinations the variable never looks at.*

Test failure data is awkward to send anywhere. A stack trace carries host names, and a log excerpt carries a token someone printed by mistake. Many teams may not post that text to a hosted API, and some run on networks with no route out.

TestLookup is an open-source software test intelligence product. A default install refuses hosted models and outbound integrations, and it classifies failures without a model. A local model is optional. The sections below follow the code that enforces this and list what it leaves to your network controls.

![On the left, six numbered checks that one model call passes in code order while AI_OFFLINE_MODE is true: get_llm, enforce_provider_policy_async, BudgetedLLM.ainvoke, sanitize_invocation, cost.reserve with cluster_llm_slot, and LocalOnlyNetworkBackend.connect_tcp, ending at a model server on a loopback or private address. On the right, a refusal becomes a rules result, and the other outbound paths fall into three groups: switched off, judged by where the destination resolves, and never checked against the variable.](../diagrams/blog-local-model-and-offline-mode.svg)

*One model call in code order. Of the other outbound paths, two groups read the variable and the third does not.*

## One variable, on by default

`AI_OFFLINE_MODE` is a boolean in `backend/app/core/config.py` and its default is `True`.

The AI configuration page also has an **Offline** box, stored in the database. `resolve_offline_mode` in `services/ai_config_resolver.py` merges the two, and not as "the database wins":

```
effective_offline = AI_OFFLINE_MODE (environment)  OR  stored ai_offline_mode
```

The stored value can only tighten. `architecture/SECURITY.md` records why: before this rule, an administrator could turn hosted model calls back on from the settings page while the integrations stayed blocked. `PUT /api/v1/settings/ai` now returns `409` for `"ai_offline_mode": false` while the variable is `true`, and the clamp is applied again to a configuration read from the Redis cache.

The two switches differ in scope. Model calls use the merged value. The integrations read the environment variable only.

## The model path has one construction point

Every chat model in the backend is built by `get_llm()` in `services/llm_factory.py`. The LangChain constructors (`ChatOllama(`, `ChatOpenAI(`, `ChatAnthropic(`, `ChatGoogleGenerativeAI(`) appear in that file and nowhere else under `backend/app`. The checks sit on that one choke point, in this order:

1. **Policy before construction.** `enforce_provider_policy_async` knows two fixed sets. `ollama`, `lmstudio`, `localai` and `vllm` are local. `openai`, `gemini`, `anthropic` and `openrouter` are remote, and a remote provider with offline mode on raises `LLMPolicyViolation` before any client exists.
2. **Residency of the address.** A local provider's name proves nothing, so the policy resolves the host in its base URL and requires every answer to be a loopback or private address. The code calls that "on-box", and it means any private-network address, not only this machine. Link-local addresses and cloud metadata endpoints are refused first, and so is a name that does not resolve.
3. **The same rule again at connect time.** A check and a client that each resolve the name can get two answers. With offline mode on, the Ollama client and the OpenAI-wire clients for LM Studio, LocalAI and vLLM connect through `LocalOnlyNetworkBackend` in `services/llm_egress.py`. It resolves the name itself, applies the same rule to every answer, dials the validated numeric address and checks the connected peer.

The object `get_llm()` returns is a `BudgetedLLM` wrapper, and its `ainvoke` adds the per-call checks, local model or not:

| Order | Check | Default |
|---|---|---|
| 1 | Pipeline budget: stop if the run's budget of calls, tokens or cost is spent | Set per pipeline stage |
| 2 | Circuit breaker for this provider address | Opens after 5 failures in a row, for 120 seconds |
| 3 | `sanitize_invocation`: redact the prompt | Always on |
| 4 | Cost reservation against the project's monthly cap | Local providers are priced at zero |
| 5 | Cluster-wide concurrency slot, held as a Redis lease | `LLM_CLUSTER_MAX_CONCURRENT=4`, `0` turns it off |
| 6 | The call, under a timeout | `AI_TIMEOUT_SECONDS=300` |

Redaction runs before a local call too. It is a pattern filter (`redaction_service.redact_text`) for credential shapes (bearer tokens, `password=` and `api_key=` assignments, AWS key ids, JWTs, webhook URLs, cookies) and personal-data shapes (email addresses, phone and card numbers, IBANs, IPv4 addresses). Test names, host names and secrets in an unknown format pass through.

`LLM_MAX_CONCURRENT_ANALYSES` defaults to 3, but the analysis stage runs a local provider one test at a time unless you set that variable yourself. A comment in `analysis_agent.py` gives the reason: parallel calls on one machine push each other into the timeout.

## Each integration checks the variable itself

Integrations have no single choke point. Each one reads `settings.AI_OFFLINE_MODE` at its own call site, before any feature flag, and `architecture/SECURITY.md` requires a new integration to do the same.

| Path | Behaviour while `AI_OFFLINE_MODE=true` | Where |
|---|---|---|
| Outbound webhooks (signed event deliveries) | No-op, whatever the `outbound_webhooks` flag says | `webhook_service.py` |
| Jira (defects, release sync, knowledge sources) | Refused with reason `offline_mode` | `defect_jira_service.py`, `jira_release_sync.py` |
| GitHub and GitLab (check runs, comments, release sync) | Refused or skipped | `github_auth.py`, `gitlab_integration_service.py` |
| Splunk, OpenShift and Prometheus lookups | Return without a request | `integration_config_service.py`, `ocp_client.py` |
| Confluence and URL knowledge sources | Skipped, only uploaded documents are read | `knowledge_sync_service.py` |
| Fixer, and the Investigator's model steps | Idle, even with a local model | `agents/fixer/`, `agents/investigator/` |
| Agent actions with an external side effect | Refused with `offline_mode_blocked` | `agent_action_ledger_service.py` |
| Audit-log streaming | Sent only to a private origin the operator has listed | `audit_stream.py` |
| Slack and Teams webhooks | Judged by where the destination resolves (below) | `notification/egress.py` |
| Email | Allowed through a relay on a loopback or private address | `notification/egress.py` |

The last two rows are not a plain block. Notifications are judged by where the destination resolves, not by channel name, so the deployment's own Slack-compatible receiver or mail relay on a loopback or private address keeps working. Three variables adjust this, all empty by default:

- `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` names public hosts the deployment's own Slack and Teams webhooks and SMTP relay may reach. It never applies to a webhook a user or a team lead typed in, because naming `hooks.slack.com` would admit every Slack workspace.
- `WEBHOOK_PRIVATE_ALLOWED_ORIGINS` is for those personal and team webhooks. Offline, one is delivered only to a loopback or private address whose exact origin is listed. A public one is always refused.
- `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` fences recipients. With it set, every recipient must match. Without it, only a relay on a loopback or private address may deliver.

A refused notification raises `OfflineEgressBlocked` and is recorded as a failed delivery with the reason, not dropped. At startup the API logs `offline_notification_destination_refused` for each configured destination it will refuse.

## Running with no model, then adding a local one

With no model server, failure classification still runs. The rules engine matches error patterns and run history and always answers. The ML classifier trains on your own instance once it has 200 labelled samples, nightly or on **Train now**, runs on the CPU, and goes into service only at 0.80 accuracy or better on held-out samples. Flaky scoring, the release gate, dashboards, reports and keyword search make no model call. What you lose is the written explanation, Ask AI and the generation features.

A local model is two Compose services behind the `local-llm` profile: `ollama` and `chromadb`. Both Compose files set `OLLAMA_NO_CLOUD=1` on the Ollama container. The comment beside it says that without it Ollama contacts `ollama.com` at startup and about every four hours. Ollama's port is published on `127.0.0.1` by default.

```bash
# From a clone: starts the profile, then pulls three models
make dev-llm

# From a release install: add the profile, then pull the models yourself
TL_PROFILE=local-llm   # set when you run the installer
docker compose -f docker-compose.release.yml -f docker-compose.images.yml exec ollama ollama pull qwen2.5:7b-instruct
docker compose -f docker-compose.release.yml -f docker-compose.images.yml exec ollama ollama pull nomic-embed-text:v1.5
```

- **A list in `TL_PROFILE` needs an installer newer than 0.1.1.** With one, `demo,local-llm` starts both profiles. The 0.1.1 installer passes the value as a single `--profile` argument outside the `TL_GCP_VM=1` path, so there the same list starts no profile. No installer pulls models.
- **`make dev-llm` pulls more than the defaults read:** `qwen2.5:7b-instruct` (the `LLM_MODEL` default), `nomic-embed-text:v1.5` (the `EMBEDDING_MODEL` default) and `qwen2.5:14b-instruct-q5_K_M`, which no default setting reads. About 16 GB in all.
- **The address is not on the page.** The AI configuration page sets provider, model, temperature and token limit. The address comes from the environment (`OLLAMA_BASE_URL`, default `http://localhost:11434`, set to `http://ollama:11434` by Compose; or `LMSTUDIO_BASE_URL`, `LOCALAI_BASE_URL`, `VLLM_BASE_URL`) or from `base_url` in `PUT /api/v1/settings/ai`.

## How a model is judged reachable, and what happens when it is not

The default mode, **Auto**, picks one engine when an analysis starts: a trained ML classifier, then the language model, then rules. The model is picked unless the app knows it is unusable, and it only ever knows that for Ollama.

When the worker starts a pipeline for an uploaded run, `refresh_analysis_mode_from_cache` runs `_probe_ollama_model_async`: one `GET {base_url}/api/tags` with a 3 second timeout, through the same policy check and pinned client as a real call. The answer is kept for 60 seconds per process. A refusal, no answer or a missing model all count as `False`, and Auto then resolves to rules for the whole run. For `lmstudio`, `localai` and `vllm` there is no probe, so Auto picks the model whenever no ML classifier is trained.

If the model still fails for a test, `_classify_llm` catches the error and the rules engine answers for that test. The stored routing record keeps `fallback_from` and a `fallback_reason` such as `llm_error: TimeoutError`, `llm_model_not_available` or `context_window_exceeded`.

**Re-analyse** on a single test runs in the API process and never calls the refresh, so in Auto it does not know the model is down. It tries the model, waits for the failure, then falls back to rules.

The pipeline probe accepts any installed tag of the same model family. The **Model Availability & Fallback Chain** card and `GET /api/v1/settings/ai/model-status` match the exact tag.

![The Model Availability and Fallback Chain card with offline mode on, provider ollama and mode auto. Ollama is unreachable, the required model qwen2.5:7b-instruct is listed as Missing, Machine Learning and LLM are unavailable, and Rules-Based is available and marked Active.](../guides/images/ai-and-llm-setup-model-availability.png)

*The card on a backend run outside Compose, where the address is the `localhost` default, with no model server. The chain ends at Rules-Based.*

The API returns the same facts (field names from `build_model_status`, trimmed):

```json
{
  "ollama_reachable": false,
  "offline_mode": true,
  "llm_provider": "ollama",
  "analysis_mode": "auto",
  "fallback_chain": [
    {"mode": "ml", "available": false, "reason_code": "not_trained"},
    {"mode": "llm", "available": false, "reason_code": "unreachable"},
    {"mode": "rules", "available": true, "reason_code": "ok"}
  ]
}
```

## Embeddings and ChromaDB are a separate system

Semantic and Hybrid search need a ChromaDB server and an embedding model, not a language model. The embedder is one of three: `default` (ChromaDB's all-MiniLM-L6-v2 ONNX model, labelled **Bundled MiniLM**), `ollama` or `openai`. OpenAI embeddings are refused while offline mode is on, and the Ollama embedder goes through the same provider policy and connection pinning as chat.

"Bundled" hides a download. `services/local_embedder_guard.py` records that ChromaDB fetches the MiniLM file, about 79 MB, from an S3 bucket on first use, and that this was once observed with offline mode on. The guard wraps ChromaDB's one download method and raises `OfflineModelUnavailable` unless the file is already present. On a sealed host, place the file on the server and set `CHROMA_ONNX_MODEL_DIR`.

The ChromaDB server itself is a different matter. Its host is a free-text value, from `CHROMA_HOST` or from the **Data & storage** settings (Admin), and nothing checks it against offline mode. Failure text is stored next to the vectors, so a ChromaDB host outside your network receives that text with offline mode on.

A new install uses the MiniLM embedder whatever the **Provider** box shows. After pulling `nomic-embed-text:v1.5`, an administrator selects **Re-embed now** on the **Embedding** card to build the index with the Ollama model. Until then, search answers with keyword results.

## Checking what can still leave

These paths never read the variable:

- single sign-on (OIDC and SAML)
- a Vault server
- OpenTelemetry export from the backend and the MCP server, when an endpoint is set
- the object-store endpoint and the ChromaDB host, both changeable on **Data & storage**
- the PostgreSQL, MongoDB and Redis URLs
- the integration-health probe of `OLLAMA_BASE_URL`, which uses the plain HTTP client, not the pinned one
- tracing that a library turns on from its own environment variables (LangSmith is in the dependency lock)

For these, the control is your network. A checklist for a sealed install:

1. Keep `AI_OFFLINE_MODE=true` in the environment. `GET /api/v1/settings/ai` should return `"ai_offline_mode_source": "env"`.
2. Keep the ChromaDB host, the object-store endpoint, the database URLs and `OLLAMA_BASE_URL` on your own network.
3. Leave `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`, `WEBHOOK_PRIVATE_ALLOWED_ORIGINS` and `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` empty.
4. Add your own egress rule. `k8s/base/networkpolicy.yaml` admits only the backend and workers to Ollama and to an in-namespace ChromaDB, but its `allow-backend` and `allow-workers` policies permit egress to `0.0.0.0/0` except the cloud metadata address. Narrow them in your overlay, on a cluster whose network plugin enforces NetworkPolicy, or use a firewall. In `docker-compose.release.yml` the ChromaDB container sits on an internal network with no route out, but the backend and the workers are also on an ordinary bridge network, which sets no egress limit.
5. Watch the logs for refusals: `offline_egress_blocked`, `offline_private_webhook_blocked`, `offline_email_recipient_blocked`, `embedder_weights_blocked_offline`.

```bash
curl -s https://testlookup.example.com/api/v1/settings/ai -H "X-API-Key: $TESTLOOKUP_API_KEY"
curl -s https://testlookup.example.com/api/v1/settings/ai/model-status -H "X-API-Key: $TESTLOOKUP_API_KEY"
curl -s https://testlookup.example.com/health/details -H "X-API-Key: $TESTLOOKUP_API_KEY"
```

The first two need QA Lead or higher. `/health/details` accepts any signed-in user or API key and reports `ollama` and `chromadb` under `checks`. `/health/ready` looks only at PostgreSQL, MongoDB and Redis.

Everything above was checked by reading the source, not by packet capture. The claim is "the code refuses these calls". A capture on your own network is the test that counts.

## What it does not do

- **It is not a firewall, and it does not mean no outbound traffic.** Only the call sites that check the variable obey it. `THREAT_MODEL.md` recommends network-level egress control as a second layer.
- **It does not cover infrastructure destinations.** The list is in the section above, and it includes ChromaDB, which holds failure text.
- **It does not stop pulls.** Image pulls and `ollama pull` need a route out. A sealed host uses the offline bundle and the model pack.
- **The SMTP relay is not pinned at connect time.** The mail libraries dial it by name. `architecture/SECURITY.md` lists this as an accepted limit.
- **A local model does not turn everything on.** The Fixer, the Investigator's model steps and the weekly digest paragraph stay idle while the variable is `true`.
- **The health endpoint skips Ollama with offline mode off.** `/health/details` reports `skipped` whenever `AI_OFFLINE_MODE=false`, even if Ollama is the provider. Use the model-status endpoint.

## Try it

1. From a clone, run `make quickstart`. On **Admin**, **AI configuration**, **Offline** shows **Pinned by environment** and the fallback chain ends at Rules-Based.
2. Upload a failing run and open a failed test. The category comes from the rules engine.
3. Run `make dev-llm`, select **Re-check**, and upload another run. In Auto the model classifies it unless an ML classifier has been trained. See the [AI and LLM setup guide](../guides/ai-and-llm-setup.md).
4. Stop the `ollama` container and select **Re-analyse** on a test. The result falls back to rules and records why.

## Related

- [AI and LLM setup](../guides/ai-and-llm-setup.md)
- [Failure analysis](../guides/failure-analysis.md)
- [Platform administrator: getting started](../getting-started/platform-administrator.md)
- [Air-gapped install](../../../../user-guide/air-gapped-install.md)
- [Offline model pack](../../../../user-guide/offline-model-pack.md)
- [Configuration reference](../../../operations/configuration.md)
- [Integrations](../../../operations/integrations.md)
- [Kubernetes deployment](../../../operations/deploy-kubernetes.md)
