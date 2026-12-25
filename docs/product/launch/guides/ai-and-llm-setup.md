# Set up AI analysis: no model, a local model, or a hosted provider

TestLookup is an open-source software test intelligence product. It classifies test failures with three engines: a rules engine, a machine-learning (ML) classifier, and a language model. Only the language model needs extra setup, and you choose where it runs. As an administrator you make that choice. The sections below cover the three setups, every setting on the **AI configuration** page, what offline mode blocks, and what is sent to a model.

![Three columns compare running with no language model, with a local model, and with a hosted provider. Each column shows what you do, which engines classify failures, which model features are available, and where prompts go. With offline mode on, only the hosted column sends prompts across the edge of your network.](../diagrams/ai-and-llm-setup.svg)

*The three setups side by side. With offline mode on, only a hosted provider sends prompts outside your network.*

## What you need

- A running instance. See the [platform administrator guide](../getting-started/platform-administrator.md).
- The **Admin** role to save settings, train the ML classifier, or rebuild the search index. A **QA Lead** can read the **AI configuration** page and its API, with every control disabled. Lower roles get `403` from the settings API, except for the three values in `GET /api/v1/settings/ai/mode`.
- Access to the backend environment (`.env` or your deployment's variables) and the ability to restart the backend and workers. You need this to turn offline mode off.
- For a local model: about 8 GB of free RAM for the default 7b model. Disk: about 5 GB for the 7b model and the embedding model, and about 16 GB for everything `make dev-llm` pulls. A GPU is optional.
- For a hosted provider: an API key from OpenAI, Google (Gemini), Anthropic or OpenRouter.

## How it works

**Three engines.** The rules engine matches error patterns and run history. It needs nothing and always answers. The ML classifier is trained on your own instance from your team's reviewed results and runs on the CPU. The language model adds written explanations and the features in the table under [What needs a language model](#what-needs-a-language-model).

**One engine per analysis.** The **Analysis Engine** card has four modes. An explicit mode (**LLM (AI Agent)**, **Machine Learning**, **Rules-Based**) is used as chosen. **Auto** picks one engine when an analysis starts, in this order: a trained ML classifier, then the language model, then rules. Auto probes only Ollama before it picks. With any other provider it picks the language model whenever no ML classifier is trained. The probe is made when a pipeline starts, in the worker. **Re-analyse** on one test does not probe: it tries the model and falls back to rules.

**Fallback.** If the chosen engine fails for one test, that test is classified by rules, and the result records where it fell back from and why (for example `llm_error: TimeoutError`, `llm_model_not_available`, `context_window_exceeded` or `ml_model_unavailable`). Analysis does not stop because a model is down.

**Offline mode.** `AI_OFFLINE_MODE` is `true` by default. While it is on, the four hosted providers are refused, and a local provider is accepted only at a loopback or private-network address. It is a rule inside the application, not a firewall.

**Every model call passes the same checks,** in this order: the stage's budget of model calls, tokens and cost, the circuit breaker, a pattern filter that redacts secrets and personal data from the prompt, the project's cost reservation, a concurrency slot, then the provider call with a timeout.

## 1. Choose a setup

| | No language model | Local model | Hosted provider |
|---|---|---|---|
| What you do | Nothing. `make dev`, `make quickstart` and a plain release install start this way. | Start a model server and pull a model (section 3). | Turn offline mode off, choose a provider, store a key (section 4). |
| Failure classification | Rules, and ML once trained | Rules, ML and the language model | Rules, ML and the language model |
| Ask AI, written explanations, generated test cases and plans | Not available | Available | Available |
| Search by meaning (Semantic, Hybrid) | Needs ChromaDB and an embedding model, not a language model (section 5) | Yes, after one **Re-embed now** (section 5) | Yes, once ChromaDB runs. With offline mode off the bundled MiniLM file is downloaded on first use. |
| Fixer, the Investigator's model steps, Jira, GitHub, GitLab, outbound webhooks | Refused while `AI_OFFLINE_MODE=true` | Refused while `AI_OFFLINE_MODE=true` | Allowed |
| Where prompts go | No model call is made | A model on your own network | The provider's API |

You can move between setups later. Results already stored keep the engine that produced them.

## 2. Read the AI configuration page

Open **Admin**, then **AI configuration** (`/settings/ai`). The page has seven cards and one **Save Configuration** button, which only administrators see. A save stores every field on the page at once. Next to a value, **Set here** means it is stored and **Server default** means it comes from the environment.

![The Analysis Engine card with Auto selected, the LLM mode marked Unreachable, Machine Learning marked Not Trained, and the ML classifier panel showing 234 of 200 samples and a Train now button](images/ai-and-llm-setup-analysis-engine.png)

*The Analysis Engine card on an instance with no model. The badges come from a live check.*

| Card | Field | Default | Notes |
|---|---|---|---|
| **Analysis Engine** | **Auto**, **LLM (AI Agent)**, **Machine Learning**, **Rules-Based** | Auto (`ANALYSIS_MODE=auto`) | **Machine Learning** and **Rules-Based** also turn off Ask AI. Buttons that write with a model still use the configured model. |
| **Analysis Engine** | **ML classifier**, **Train now** | Not trained | Section 6. |
| **Model Availability & Fallback Chain** | **Re-check** | | Read-only. Section 7. |
| **LLM Provider** | **Provider** | `ollama` (`LLM_PROVIDER`) | One of eight values. |
| **LLM Provider** | **Model** | `qwen2.5:7b-instruct` (`LLM_MODEL`) | One model name for every provider. Change it when you change provider. |
| **LLM Provider** | **Temperature (0.0 - 2.0)** | 0.1 (`LLM_TEMPERATURE`) | |
| **LLM Provider** | **Max Tokens** | 4096 (`LLM_MAX_TOKENS`) | 256 to 32768. |
| **Embedding** | **Provider**, **Model** | Ollama, `nomic-embed-text:v1.5` | The configured embedder. A new install still uses Bundled MiniLM until you select **Re-embed now**. Section 5. |
| **Pipeline Settings** | **Confidence Threshold (0-100)** | 80 (`AI_CONFIDENCE_THRESHOLD`) | Automation acts on a result only at or above this score. Applies to new pipelines. |
| **Pipeline Settings** | **Timeout (seconds)** | 300 (`AI_TIMEOUT_SECONDS`) | 5 to 1800. Applies to every model call in new pipelines. |
| **Pipeline Settings** | **Offline** | On (`AI_OFFLINE_MODE=true`) | Shows **Pinned by environment** when the variable is `true`. |
| **Pipeline Settings** | **Deep Investigation** | On (`DEEP_INVESTIGATION_ENABLED`) | Applies within a minute. |
| **Knowledge-Grounded Generation** | **Enable Knowledge RAG** | Off | Writes the `knowledge_rag` feature flag. |
| **Knowledge-Grounded Generation** | **Faithfulness evaluator** | Single-prompt judge | The choice appears only when the `rag_faithfulness_gate` flag is on. |
| **Cloud API Keys** | **OpenAI API Key**, **Google API Key**, **Anthropic API Key**, **OpenRouter API Key** | Empty | Write-only. **(set)** appears after you save. After a reload it is shown only for a key that comes from the environment. |

The confidence threshold is a policy setting. A score of 80 means the engine claimed 80, not that it is right 80 times in 100.

![The Pipeline Settings card with a confidence threshold of 80, a timeout of 300 seconds and the Offline box marked Pinned by environment, next to the Knowledge-Grounded Generation card with Knowledge RAG disabled](images/ai-and-llm-setup-pipeline-knowledge.png)

*Pipeline Settings and Knowledge-Grounded Generation on a default install.*

## 3. Run a local model

**From a clone.** Run:

```bash
make dev-llm
```

It starts the stack with the `local-llm` Compose profile, which adds two services: `ollama` (port 11434 on `127.0.0.1`) and `chromadb` (port 8001 on `127.0.0.1`). Then it pulls three models into Ollama:

| Tag | Used for |
|---|---|
| `qwen2.5:7b-instruct` | The default language model (`LLM_MODEL`). |
| `qwen2.5:14b-instruct-q5_K_M` | A larger model. Nothing uses it until you put its tag in the **Model** field or in a project's agent configuration. |
| `nomic-embed-text:v1.5` | Embeddings for search by meaning, once you select **Re-embed now** (section 5). |

`make pull-llm` pulls the same three again, and `make list-llm` lists what is installed.

**From a release install.** Add the profile when you install: `TL_PROFILE=local-llm`. To have the demo projects as well, use `TL_PROFILE=demo,local-llm`. The 0.1.1 installer takes only one name: with it, install with `TL_PROFILE=demo` and add the model services afterwards with the first command below. The installer does not pull models, and a release install publishes no ChromaDB port on the host. From the `testlookup` directory, run:

```bash
docker compose -f docker-compose.release.yml -f docker-compose.images.yml --profile local-llm up -d
docker compose -f docker-compose.release.yml -f docker-compose.images.yml exec ollama ollama pull qwen2.5:7b-instruct
docker compose -f docker-compose.release.yml -f docker-compose.images.yml exec ollama ollama pull nomic-embed-text:v1.5
```

**Then check.** Open **AI configuration** and select **Re-check**. You should see *Ollama reachable at …* with the number of installed models, and **Installed** next to each required model. Tags are matched exactly: `qwen2.5:7b` does not satisfy `qwen2.5:7b-instruct`.

**Another local server.** Choose `lmstudio`, `localai` or `vllm` under **Provider**, type the model name your server offers, and save. The address comes from the environment (see the table in section 4). The defaults are `localhost` addresses, so in Compose set it to an address the backend container can reach. The page reports these three as **Unverified**, because it does not ask them which models they hold.

**No internet at all.** Build a model pack on a connected machine and restore it on the sealed host. See the [offline model pack guide](../../../../user-guide/offline-model-pack.md).

## 4. Use a hosted provider

1. Set `AI_OFFLINE_MODE=false` in the backend environment. Restart the backend and the workers (with Compose: `docker compose up -d`, which recreates them).
2. Open **AI configuration**. If **Offline** is still ticked under **Pipeline Settings**, clear it.
3. Under **LLM Provider**, choose `openai`, `gemini`, `anthropic` or `openrouter`, and type a model name that provider offers. The **Model** field does not change by itself.
4. Under **Cloud API Keys**, enter the key for that provider.
5. Select **Save Configuration**. You should see the toast *AI configuration saved*.

**The stored-override catch.** Offline mode is on when the environment variable is `true` or a stored value is `true`. Any save made while the variable was `true` stored `true` as well. So after step 1, hosted providers can stay blocked until you clear the **Offline** box and save. In the API, `ai_offline_mode_source` tells you which one holds it: `env`, `override` or `not_offline`.

The eight provider values:

| Provider | Runs | Address | Key |
|---|---|---|---|
| `ollama` | Local | `OLLAMA_BASE_URL`, default `http://localhost:11434`. Compose sets `http://ollama:11434`. | None |
| `lmstudio` | Local | `LMSTUDIO_BASE_URL`, default `http://localhost:1234/v1` | None |
| `localai` | Local | `LOCALAI_BASE_URL`, default `http://localhost:8080/v1` | None |
| `vllm` | Local | `VLLM_BASE_URL`, default `http://localhost:8000/v1` | None |
| `openai` | Hosted | The provider's own address | **OpenAI API Key** or `OPENAI_API_KEY` |
| `gemini` | Hosted | The provider's own address. Cannot be changed. | **Google API Key** or `GOOGLE_API_KEY` |
| `anthropic` | Hosted | The provider's own address. Cannot be changed. | **Anthropic API Key** or `ANTHROPIC_API_KEY` |
| `openrouter` | Hosted | `OPENROUTER_BASE_URL`, default `https://openrouter.ai/api/v1` | **OpenRouter API Key** or `OPENROUTER_API_KEY` |

- **Keys.** A key saved on the page is encrypted with a key derived from `APP_SECRET_KEY` and is never returned by the API. A key stored on the page wins over the environment variable. An administrator can store a `vault:<path>#<key>` reference in place of a key.
- **Base URL.** The page has no address field. An administrator can store one with `base_url` in the API (see [Automate it](#automate-it)). A refused address returns `422`. A provider key that comes from the environment is never sent to a custom address. The stored address is not shown on the page or returned by `GET /api/v1/settings/ai`, and the next save that does not send `base_url` again removes it, including every **Save Configuration** on the page. For a local server, prefer the provider's environment variable.
- **Allow-lists.** `AI_LLM_PROVIDER_ALLOWLIST` is a comma-separated list of permitted provider values. `AI_LLM_ALLOWED_BASE_URLS` is a comma-separated list of permitted origins for a custom address. Both are empty by default, which adds no limit. Neither can admit what offline mode refuses.
- **OpenRouter** also sends `OPENROUTER_SITE_URL` (default: the project's GitHub address) and `OPENROUTER_APP_NAME` (default `TestLookup`) as request headers.

## 5. Set up embeddings and search by meaning

Semantic and Hybrid search, and the knowledge features, need two things: a ChromaDB server and an embedding model. They do not need a language model.

- **ChromaDB** is part of the `local-llm` profile. A stack started without that profile has none, and search falls back to keyword results with a banner that says so. To use your own ChromaDB server, set its host and port under **ChromaDB (Vector Store)** on **Data & storage** (`/settings/storage`), or set `CHROMA_HOST` and `CHROMA_PORT` in a deployment that does not fix them. Both Compose files fix them to `chromadb:8000`, so there you need a Compose override file.
- **The embedding model** is chosen on the **Embedding** card: **Bundled MiniLM** (`all-MiniLM-L6-v2`), **Ollama**, or **OpenAI**. OpenAI embeddings are refused while offline mode is on and need the OpenAI key. The MiniLM model file is downloaded on first use, and offline mode blocks that download. Place the file on the server and set `CHROMA_ONNX_MODEL_DIR`, or use an Ollama embedding model.
- **A new install uses Bundled MiniLM,** whatever the **Provider** box shows. The box shows the configured embedder; the sentence under it names the one in use. After `make dev-llm`, open the **Embedding** card and select **Re-embed now** to build the index with the Ollama model. Until then search answers with keyword results.
- **Changing the embedder** rebuilds the index. Saving a changed **Provider** or **Model** starts the rebuild, and search keeps the old index until it finishes. **Re-embed now** starts it when the configured embedder is not the one in use, and resumes a stalled build.

![The Embedding card with provider Ollama and model nomic-embed-text:v1.5. Under the fields: Selected: Bundled MiniLM, its model file is not on this server and offline mode blocks the download, so search by meaning is off; Configured Ollama nomic-embed-text:v1.5 is not in use yet. A Re-embed now button follows.](images/ai-and-llm-setup-provider-embedding.png)

*A new install. The **Provider** box shows the configured embedder (Ollama). The sentence under it names the one in use (Bundled MiniLM, whose file is missing). **Re-embed now** switches to the configured one.*

**Knowledge-grounded generation.** Tick **Enable Knowledge RAG** and save. This turns on the `knowledge_rag` feature flag, which is off by default. It lets QA engineers generate test cases from synced requirement sources. It needs ChromaDB, an embedding model and a language model. While `AI_OFFLINE_MODE=true`, only uploaded documents are read. Jira, Confluence and URL sources are skipped.

## 6. Train the ML classifier

The ML classifier needs no language model. It learns from two sources on your instance: results your team confirmed or corrected, and unreviewed results that an engine scored at 80 or higher. The second source counts for less and is capped at 30% of the training set.

1. Open **AI configuration** and read the **ML classifier** panel. It shows the sample count against the minimum, for example *Samples 234 / 200*.
2. Wait for the nightly run at 03:10 UTC, or select **Train now** (administrators).
3. The new model goes into service only if it scores at least 0.80 on a held-out fifth of the samples. Otherwise the previous state stays.

| Setting | Default | Effect |
|---|---|---|
| `ML_MIN_TRAINING_SAMPLES` | 200 | Training does not start below this. |
| `ML_ACCURACY_THRESHOLD` | 0.80 | The bar a new model must reach on held-out samples. |
| `ML_RETRAIN_ENABLED` | `true` | Set `false` to stop the nightly run. **Train now** still works. |

To keep one project out of training, a QA lead opens **Admin**, then **Projects**, edits the project and ticks **Keep this project out of model training**. The project's failures are still classified. A model already trained keeps what it learned until the next run.

Fine-tuning a language model on your data is a separate, operator-only path that is off by default (`FINETUNE_ENABLED=false`). See [fine-tuning](../../../operations/fine-tuning.md). **AI evaluation** (`/settings/ai-eval`) measures the engines against datasets built from your team's feedback. QA leads can read it and administrators can run evaluations. See [AI configuration](../../../../user-guide/ai-features.md#ai-evaluation).

## 7. Check that the model is healthy

Select **Re-check** on the **Model Availability & Fallback Chain** card. It runs a live check and shows the offline state, the provider, the mode, each required model, and the fallback chain with the engine in use marked **Active**.

![The Model Availability and Fallback Chain card showing offline mode on, Ollama unreachable, the required model missing, Machine Learning and LLM unavailable, and Rules-Based available and Active](images/ai-and-llm-setup-model-availability.png)

*With no model server, the chain ends at Rules-Based, which is marked Active.*

| Badge on the LLM mode | Meaning |
|---|---|
| **Unreachable** | The Ollama server did not answer. This says nothing about which models are installed. |
| **Model Missing** | Ollama answered, and the exact tag is not installed. The card shows the pull command. |
| **No API Key** | A hosted provider is selected and no key is stored or set. |
| **Blocked Offline** | A hosted provider is selected and offline mode is on. |
| **Unverified** | `lmstudio`, `localai` or `vllm`: the address is configured, the model is not checked. |
| **Unknown Provider**, **Unavailable** | The stored provider value, or the reason the server gave, is not one the page knows. |

While Ollama is unreachable, each required model is listed as **Missing**. A key stored only on the page is not seen by this check: the badge can read **No API Key** while model calls work. A key in the environment variable is seen.

For a hosted provider, the check confirms that a key exists and offline mode is off. It does not call the provider.

**When the model goes down.** Each call is bounded by the timeout. After five failed calls in a row to one provider address (timeouts, connection errors, HTTP 404, 408, 429 or 5xx), the circuit breaker opens for 120 seconds and later calls are refused at once, then one trial call is let through. During that time failure analysis falls back to rules per test, and Ask AI returns an error instead of an answer.

## What needs a language model

| Feature | Without a model | Flag or switch | Default |
|---|---|---|---|
| Failure classification in **LLM (AI Agent)** mode | Rules classify each test | Analysis mode | Auto |
| Written root-cause explanation and run summary | Rules and ML content only | None | |
| Ask AI | The question returns an error | `ask_ai_chat` | On |
| Deep investigation of a run | Runs without a model: every stage has a rules fallback | **Deep Investigation** | On |
| Investigator: model-weighed hypotheses and the written verdict | The evidence-based verdict only. Also the case whenever `AI_OFFLINE_MODE=true`, even with a local model. | Per-project agent configuration | |
| AI narrative of a run-to-run comparison | A deterministic summary | None | |
| **AI Generate**, **Run AI Review**, **AI Create Plan** | The request fails. Nothing is saved. | None | |
| **Generate Strategy** | It runs in the background, and no strategy appears. | None | |
| Test cases generated from knowledge sources | Refused | `knowledge_rag` | Off |
| Faithfulness scoring of those cases | Not scored | `rag_faithfulness_gate` | Off |
| Release phase draft from a requirements document | A rules parser drafts it, marked *Drafted by rules* | None | |
| Weekly retro digest paragraph | A fixed sentence with the week's numbers. Also the case whenever `AI_OFFLINE_MODE=true`, even with a local model. | `weekly_retro_digest` | Off |
| Fixer patch generation | Nothing is generated. Also idle whenever `AI_OFFLINE_MODE=true`, even with a local model. | Per-project Fixer configuration | Off |

Everything else runs without a model: failure groups and categories, flaky detection, release verdicts, dashboards, reports, and keyword search.

## Reading the numbers

- **Samples 234 / 200** on the ML panel: samples available for training against the minimum. **human labels** counts results a person confirmed or corrected.
- **Ready (N% accuracy)** on the Machine Learning mode: the score the model in service reached on its held-out samples when it was trained. It is a training-time figure, not a measure of today's results.
- **Confidence Threshold**: compared as *confidence at or above threshold*. A result with no confidence never passes.
- **Concurrency.** `LLM_MAX_CONCURRENT_ANALYSES` (3) is the base number of tests one analysis stage classifies in parallel. With a local provider the stage runs one at a time unless you set the variable yourself. `LLM_CLUSTER_MAX_CONCURRENT` (4) limits them per provider across all workers, and `0` turns that limit off.
- **Time limits.** `AI_TIMEOUT_SECONDS` (300) bounds one call. `AI_PIPELINE_DEADLINE_SECONDS` (1500) bounds a whole pipeline. `AI_MAX_RETRIES` (3) is the retry count.
- **LLM cost budget** (`/settings/billing`): spend per project for the calendar month in UTC. Local providers are metered at zero cost. A hosted model with no known price is also counted at zero; set prices with `LLM_PRICE_OVERRIDES`.

**The cost budget in detail.** The `llm_cost_budget` flag is on for a new install and keeps its stored value, usually off, on an upgraded one. An administrator sets a project's **Cap** on **LLM cost budget**. A project with no cap shows **UNLIMITED**. When spend crosses the soft-warn threshold (a percentage of the cap: the page's form starts at 80, the API default is 100), the project's chosen action applies: warn only, downgrade to ML (the default), downgrade to rules, or block. With the threshold at 100 the hard cap is reached at the same moment, so only the block applies. At the hard cap model work for that project is blocked for the rest of the month, the pipeline's root-cause stage records `cost_budget_blocked`, and a `quota.exceeded` webhook event is sent if webhooks are on.

## Automate it

Send a personal API key in the `X-API-Key` header; it acts with your role. A key bound to one project is refused on the administrator requests. Replace `https://testlookup.example.com` with your address.

```bash
# Read the effective configuration (QA lead or administrator)
curl -s https://testlookup.example.com/api/v1/settings/ai -H "X-API-Key: $TESTLOOKUP_API_KEY"

# The three values every signed-in user can read
curl -s https://testlookup.example.com/api/v1/settings/ai/mode -H "X-API-Key: $TESTLOOKUP_API_KEY"

# Live model check, and ML classifier state (QA lead or administrator)
curl -s https://testlookup.example.com/api/v1/settings/ai/model-status -H "X-API-Key: $TESTLOOKUP_API_KEY"
curl -s https://testlookup.example.com/api/v1/settings/ai/ml/status -H "X-API-Key: $TESTLOOKUP_API_KEY"

# Change settings (administrator). Send only the fields you want to change.
curl -s -X PUT https://testlookup.example.com/api/v1/settings/ai \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" -H 'Content-Type: application/json' \
  -d '{"llm_provider": "vllm", "llm_model": "<model-name>", "base_url": "http://10.0.0.12:8000/v1"}'
```

- `PUT /api/v1/settings/ai` returns `409` if you send `"ai_offline_mode": false` while `AI_OFFLINE_MODE=true` is set in the environment.
- Other administrator requests: `POST /api/v1/settings/ai/ml/retrain` (same as **Train now**) and `POST /api/v1/settings/ai/embedding-index/rebuild`. `GET /api/v1/settings/ai/embedding-index` reads the index state.
- **Cost budget:** `GET` and `PUT /api/v1/projects/<project-id>/llm-quota` (`PUT` needs an administrator), `GET /api/v1/projects/<project-id>/llm-usage`, and `GET /api/v1/billing/overview`.
- **Per-agent models:** by default every agent uses the one model on the page. A QA lead of a project can give one agent its own small-model and large-model settings with `PUT /api/v1/projects/<project-id>/agent-configs/<agent-id>`. Addresses still come from the instance settings.
- **Health:** `GET /health/details` (any signed-in user or API key) reports `ollama` and `chromadb` under its checks. `GET /health/ready` does not look at either.
- **Metrics:** `testlookup_llm_requests_total`, `testlookup_llm_request_duration_seconds`, `testlookup_llm_circuit_breaker_state` and `testlookup_llm_unpriced_calls_total` on the Prometheus endpoint.
- **MCP:** the MCP server has read-only tools for the billing overview and a project's LLM usage and quota. It has no tool that changes AI settings, and the CLI has no command for them.

## Good to know

- **What is sent to a model.** Prompts are built from the failures under analysis: test names, error messages, stack traces, log excerpts, run history, and for the writing features your requirement documents and test cases. With a hosted provider this text goes to that provider.
- **What the filter removes.** Before every model call, local or hosted, a pattern filter replaces text shaped like a credential (bearer tokens, API keys, passwords in assignments and URLs, AWS keys, JWTs, webhook URLs, cookies) and like personal data (email addresses, phone numbers, card numbers, IBANs, IPv4 addresses). It matches shapes. It does not remove test names, source code, host names, or a secret in a form it does not know.
- **Offline mode covers more than models.** The environment variable also gates Jira, GitHub, GitLab, Splunk, outbound webhooks, knowledge connectors, the Fixer and the Investigator's model steps, among others. The **Offline** box on the page gates hosted models only. Slack, Teams and email to hosts outside your network are refused while offline unless you list them in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` and `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS`.
- **A local provider must be local.** While offline, its address must resolve only to loopback or private-network addresses. Link-local and cloud metadata addresses are refused, and so is a name that cannot be resolved.
- **A trained ML classifier comes before the model in Auto.** Once it is trained, Auto uses it for classification even when a language model is reachable. Choose **LLM (AI Agent)** if you want the model to classify. Ask AI and the writing features use the model in either case.
- **A new install has no trained ML classifier,** even when it already holds more than 200 samples. It trains at the next 03:10 UTC run or when you select **Train now**.
- **The first save fixes the defaults.** A save stores every field, so later changes in the environment to `LLM_PROVIDER`, `LLM_MODEL`, `LLM_TEMPERATURE`, `LLM_MAX_TOKENS`, `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `AI_CONFIDENCE_THRESHOLD`, `ANALYSIS_MODE`, `AI_TIMEOUT_SECONDS`, `DEEP_INVESTIGATION_ENABLED` or `FINETUNE_ENABLED` no longer apply. Change them on the page or through the API.
- **Changes take up to a minute.** The effective configuration is cached for 60 seconds. A running pipeline keeps the threshold and timeout it started with.
- **Ask AI has its own limits:** 120 questions per user per hour, and 60 generations per user per hour for the writing features. `CHAT_LLM_MODEL` gives Ask AI a different model from analysis.
- **The health endpoint reports Ollama as `skipped` when `AI_OFFLINE_MODE=false`,** whichever provider is selected. Use the model check on the page or `GET /api/v1/settings/ai/model-status` instead.

## Related

- [Platform administrator: getting started](../getting-started/platform-administrator.md)
- [QA engineer: getting started](../getting-started/qa-engineer.md)
- [Failure analysis](failure-analysis.md)
- [Test case management](test-case-management.md)
- [Agents and assistants](agents-and-assistants.md)
- [AI configuration (user guide)](../../../../user-guide/ai-features.md)
- [Offline model pack](../../../../user-guide/offline-model-pack.md)
- [The Fixer](../../../../user-guide/fixer.md)
- [Configuration reference](../../../operations/configuration.md)
- [Feature flags](../../../operations/feature-flags.md)
- [Docker Compose deployment](../../../operations/deploy-compose.md)
- [Fine-tuning](../../../operations/fine-tuning.md)
- The in-app guide at `/docs/ask-ai` and `/docs/ai-agents` on your instance
