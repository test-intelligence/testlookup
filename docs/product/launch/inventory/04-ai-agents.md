# Feature inventory 04 — AI analysis, LLM integration and agentic workflows

Scope: TestLookup `main` at commit `efda6699e` (VERSION `0.1.1` plus the Unreleased CHANGELOG section), re-checked on 30 December 2026.
Every statement below was checked against source code. Paths are repo-relative. Where a fact comes only from a
narrative doc and I did not open the code behind it, the line says **(doc only)**.

Conventions used here:
- "Standard pipeline" = workflow type `offline`. "Deep pipeline" = workflow type `deep`.
- Roles are the ranked ladder `VIEWER < TESTER < QA_ENGINEER < QA_LEAD < ADMIN`.
- "Model" or "language model" = the LLM configured under **Admin → AI → AI configuration**.

---

## 0. One-paragraph summary (safe to reuse)

TestLookup analyses every failed test with one of three engines: a deterministic rules engine, a locally trained
ML classifier, or a language model. In the default **Auto** mode it prefers a trained ML model, then a reachable
language model, then rules, and it falls back down that chain instead of failing. Each stored analysis records
which engine was asked for, which one actually answered and why. A confidence threshold (default 80) decides
whether a result is marked as needing human review. People can confirm or correct any verdict, and a correction
is re-applied automatically the next time the same test fails. The language-model tier is optional and local by
default (`AI_OFFLINE_MODE=true`, provider `ollama`, model `qwen2.5:7b-instruct`). A LangGraph pipeline of
agent stages runs after each run is ingested; a longer "deep" pipeline, an Investigator, a Fixer, an Ask AI chat,
knowledge-grounded test generation and an MCP server for external assistants sit on top.

---

## 1. Analysis modes (rules, ML, LLM, auto)

### 1.1 The four modes

| Mode value | UI label (Admin → AI → AI configuration → Analysis Engine) | What runs |
|---|---|---|
| `auto` (default) | **Auto** | Trained ML model if one is available, else the language model if a provider is configured and not known to be unavailable, else rules |
| `llm` | **LLM (AI Agent)** | The language-model path (fast single-call classifier, then the ReAct agent) |
| `ml` | **Machine Learning** | The scikit-learn classifier; falls back to rules if no model is loaded |
| `rules` | **Rules-Based** | Pattern matching and history heuristics only |

- Default: `ANALYSIS_MODE: str = "auto"` — `backend/app/core/config.py:1041`.
- Mode constants: `backend/app/services/analysis_router.py:45-49`.
- Auto resolution order and the exact reason strings (for example `auto: trained ML model available — preferred over LLM`,
  `auto: no trained ML model; LLM provider '<p>' configured and not known-unavailable`,
  `auto: no trained ML model and no LLM provider configured — fell back to rules`) —
  `backend/app/services/analysis_router.py:497-573`.
- An invalid `ANALYSIS_MODE` value is treated as `auto` — `analysis_router.py:522-527`.
- A mode saved on the Settings page is kept until changed; it does not silently revert to the environment default —
  `analysis_router.py:505-510`.

**Important wording point.** In Auto mode the order is **ML → LLM → Rules**. Do not write "LLM first". An install
that has never trained an ML model (fewer than 200 labelled samples) uses the LLM when one is configured, else rules.

### 1.2 Rules engine

- What it does: classifies a failure from its error text, test name, duration, severity, the test's history and the
  run's context, with no model and no network call.
- Code: `backend/app/services/rules_engine.py:168-172` (`RulesEngine.classify_test`), dispatched from
  `analysis_router.py:891-902`.
- Confidence values come from one table, `backend/app/services/confidence_bands.py`:
  - 6 heuristic bands (`confidence_bands.py:80-93`): `heuristic.historical_flakiness` (dynamic,
    `min(85, 50 + 2*history_size)`), `heuristic.regression_after_streak` 70, `heuristic.duration_anomaly` 60,
    `heuristic.suite_level_failure` 70, `heuristic.cross_suite_blast` 60, `heuristic.unknown_fallback` 30.
  - 17 keyword-pattern bands (`confidence_bands.py:111-132`): `pattern.oom` 75, `pattern.connection_refused` 70,
    `pattern.timeout` 65, `pattern.http_5xx` 70, `pattern.dns` 75, `pattern.disk_full` 75,
    `pattern.network_unreachable` 75, `pattern.resource_exhaustion` 70, `pattern.tls` 70, `pattern.not_found` 65,
    `pattern.setup_fixture` 60, `pattern.null_reference` 65, `pattern.ui_locator` 65,
    `pattern.missing_dependency` 70, `pattern.flaky_keywords` 55, `pattern.assertion` 55, `pattern.auth` 60.
  - Every band's basis is `heuristic_estimate` (an engineering estimate, not measured precision).
- **Consequence worth knowing:** the highest static rule band is 75 and the default confidence threshold is 80. So with
  default settings every keyword-pattern verdict from the rules engine is below the gate and is marked as needing
  human review. Only the dynamic historical-flakiness heuristic can reach 80 or more (from 15 runs of history,
  capped at 85). This follows from `confidence_bands.py:76-132` and `config.py:635`.

### 1.3 ML classifier

- What it does: a classifier trained on the install's own labelled failures. Runs on the CPU, needs no language
  model and makes no outbound call.
- Algorithm: scikit-learn `HistGradientBoostingClassifier` — `backend/app/services/ml/classifier.py:2`.
- Defaults (`backend/app/core/config.py:1051-1066`):
  - `ML_MIN_TRAINING_SAMPLES = 200` (minimum labelled samples before training)
  - `ML_RETRAIN_ENABLED = True` (nightly retrain)
  - `ML_ACCURACY_THRESHOLD = 0.80` (a new model is put in service only at or above this held-out accuracy)
  - `ML_PSEUDO_LABEL_CAP = 0.30`, `ML_PSEUDO_LABEL_WEIGHT = 0.3` (unreviewed high-confidence AI verdicts are capped
    and down-weighted so human labels dominate)
  - `ML_HUMAN_LABEL_FLOOR = 50` (below this many human labels the model reports "bootstrap" maturity)
  - `ML_MODEL_SYNC_ENABLED = True` (model shared through object storage), `ML_MODEL_ALLOW_UNSIGNED = False`
- Nightly schedule: 03:10 UTC — `backend/app/worker/celery_app.py:242-253`.
- Where a user finds it: **Admin → AI → AI configuration** (`/settings/ai`), the **ML classifier** card with
  **Train now**. Endpoints `GET /api/v1/settings/ai/ml/status` (QA lead and above) and
  `POST /api/v1/settings/ai/ml/retrain` (ADMIN; a project-bound API key is refused) —
  `backend/app/routers/ml_training.py:3-6`.
- Fallback: if the model cannot be loaded or errors, the result comes from rules and the routing record says
  `fallback_from: "ml"` with `fallback_reason: "ml_model_unavailable: …"` or `"ml_error: …"` —
  `analysis_router.py:905-958`.
- Maturity tag stored per analysis: `routing["ml_maturity"]` — `analysis_router.py:918-932`.

### 1.4 Language-model path

Three steps, in this order (`backend/app/services/agent.py:248-455`):

1. **Caches.** An exact-match Redis cache, then a semantic (ChromaDB) cache, both scoped to the project. A hit
   returns the cached analysis without calling the model (`agent.py:294-343`).
2. **Fast classifier.** One model call. If its confidence is at or above `CLASSIFIER_CONFIDENCE_THRESHOLD` (85,
   `config.py:999`) the answer is returned with `execution_path: "fast_classifier"` and an empty `tools_used`
   (`agent.py:347-395`).
3. **ReAct agent.** A LangChain ReAct agent with up to 6 tools and a hard cap of 6 iterations
   (`_REACT_MAX_ITERATIONS = 6`, `agent.py:907`), bounded in time by the **Admin → AI → AI configuration** timeout (`agent.py:423-438`).

The six ReAct tools (`agent.py:226-245`):

| Tool name | What it reads |
|---|---|
| `fetch_allure_stacktrace` | The stored stack trace of the failed test |
| `fetch_rest_api_payload` | Stored REST request/response evidence |
| `query_splunk_logs` | Splunk logs (disabled while `AI_OFFLINE_MODE` is on — `backend/app/tools/query_splunk.py:42,70`) |
| `check_test_flakiness` | The test's pass/fail history |
| `analyze_openshift_pod_events` | OpenShift pod events |
| `recall_similar_failures` | Earlier analyses of similar failures in the same project (agent memory) |

A project's agent configuration can remove tools from this list (`tool_allowed`, `agent.py:244`).

Inside a pipeline the root-cause stage uses tiered routing: a small model ("SLM") owns category and confidence, and
the larger ReAct explanation runs only for low-confidence or multi-artifact cases
(`backend/app/agents/analysis_agent.py:972-976`; default tiers in
`backend/app/services/agent_capability_registry.py:184-215`).

Fallback: when the model errors, times out or is refused, the rules engine answers and the routing record says
`fallback_from: "llm"` with a short reason code (`llm_error: <type>`, `llm_model_not_available`,
`context_window_exceeded`) — `analysis_router.py:961-1032`. The Unreleased CHANGELOG fixes two cases where a rules
answer was stored as the model's; on current `main` it is recorded as a fallback.

### 1.5 What is stored for each analysis

Table `ai_analysis`, one row per test case (`backend/app/models/postgres.py:1804-1840`):

| Column | Meaning |
|---|---|
| `failure_category` | One of `PRODUCT_BUG`, `INFRASTRUCTURE`, `TEST_DATA`, `AUTOMATION_DEFECT`, `FLAKY`, `UNKNOWN` (`postgres.py:80-86`) |
| `root_cause_summary` | Text explanation |
| `confidence_score` | Integer 0–100 |
| `is_flaky`, `backend_error_found`, `pod_issue_found` | Flags |
| `recommended_actions`, `role_actions` | Suggested next steps |
| `evidence_references` | What the verdict rests on |
| `tools_used` | Tools the ReAct agent called (empty for the fast classifier) |
| `llm_provider`, `llm_model` | Which model answered, when one did |
| `requires_human_review` | True when the confidence gate did not pass |
| `routing_metadata` | The routing record below |

The routing record (`analysis_router.py:759-772`, `:794-853`):

```
mode_requested, mode_resolved, mode_used, fallback_from, fallback_reason,
auto_probe {ollama_model_available, probe_age_seconds},
prompt_versions, threshold_check {threshold, observed_confidence, passed, source}
```

`mode_used` can also be `hint` (a project classification hint matched) or `human_corrected` (an earlier human
correction was re-applied) — `analysis_router.py:747-753`, `backend/app/services/analysis_corrections.py:120-128`.

Every analysis is also kept as an immutable version in `ai_analysis_versions` (`postgres.py:1846-1942`), and the
agent's prompt, answer and steps are written to a MongoDB audit trail (`agent.py:1016`).

### 1.6 The confidence gate

- What it does: marks an AI result as needing human review when its confidence is below a threshold, and stops
  automation acting on it.
- Default `AI_CONFIDENCE_THRESHOLD = 80` — `config.py:635`. Changed under
  **Admin → AI → AI configuration → Pipeline Settings → Confidence Threshold (0-100)**.
- Rule: `confidence >= threshold` passes; a missing confidence never passes —
  `backend/app/services/confidence_gate.py:83`.
- Each check is recorded as `{threshold, observed_confidence, passed, source}` where `source` is `ai_config` or
  `env_default` — `confidence_gate.py:93-155`.
- The persisted field is `requires_human_review = not check["passed"]` — `analysis_router.py:834-850`.
- A pipeline freezes the threshold when it starts; a running or resumed pipeline keeps it
  (`backend/app/agents/workflow.py:339`).
- This is a policy setting, not a calibration: "confidence ≥ 80" means the engine claimed 80, not that it is right
  80% of the time (stated in `user-guide/ai-features.md:74`; consistent with `confidence_bands.py` bases).

### 1.7 Human review, corrections and how they are reused

| Feature | What it does | Where | Evidence |
|---|---|---|---|
| Confirm / correct a verdict | A person rates an analysis `correct`, `incorrect` or `partially_correct`; an `incorrect` rating with a replacement category is a correction | Failed test → **Correct** → **Record correction**, or **Confirm**; `POST /api/v1/feedback/{analysis_id}`, `PUT /api/v1/feedback/{analysis_id}`; MCP `correct_classification` | `backend/app/routers/feedback.py:333,406`; `backend/app/models/postgres.py:3119-3122`; `backend/app/services/feedback_service.py:21-27` |
| Who | `QA_ENGINEER` or higher **in the analysis's project** (Unreleased change: the project role is now checked, not only the instance role) | | `feedback.py:454-467`; CHANGELOG Unreleased |
| Correction re-applied | On the next analysis of the same logical test (matched by `test_fingerprint`, same project), the stored correction is used instead of running any engine. The result has confidence 95, `requires_human_review=False`, `classified_by: "human_correction"`, `mode_used: "human_corrected"` | Automatic | `backend/app/services/analysis_corrections.py:1-25,45,98-128`; `backend/app/agents/analysis_agent.py:903-925` |
| Cache eviction | A correction evicts the matching entry from both analysis caches (the exact-match Redis cache and the semantic cache) so the same or a similar failure is not served the old answer | Automatic | `feedback_service.py:271-305`; `backend/app/services/agent.py:1110-1122` |
| Training label | Corrections and confirmations are human labels for the ML classifier's next training run | Automatic | `config.py:1057-1066`; `backend/app/services/ml/label_provenance.py` |
| Classification hints | A QA lead writes "`<field>` contains `<text>` → `<category>`" for one project. A matching failing test is classified by the hint before any engine runs. Only a human correction of the same test outranks it. Case-insensitive substring match, not a regex. Fields: `error_message`, `test_name`, `suite_name`, `class_name`. Categories: the five non-`UNKNOWN` ones. At most 50 hints per project, text 3–200 characters | API `/api/v1/projects/{project_id}/classification-hints` (create/update/delete need `QA_LEAD`) | `backend/app/services/classification_hint_service.py:1-40`; `backend/app/routers/classification_hints.py:82-156`; `analysis_agent.py:926-947` |
| Triage evidence | Read stored classifications and corrections for a failed or broken test without starting an analysis or calling a model | Test result → **Triage evidence** tab; `GET /api/v1/analyze/{test_case_id}/triage-evidence` (`QA_ENGINEER`+) | `backend/app/routers/analyze.py:274-292` |
| On-demand analysis | Analyse one failed test now | **Analyse Root Cause**; `POST /api/v1/analyze` (`QA_ENGINEER`+); MCP `trigger_ai_analysis` | `analyze.py:308-322` |
| Fix-outcome signal | A coding agent records whether a merged fix held (`fixed` / `not_fixed` / `reverted`); stored as an `ai_feedback` row counted as indirect human signal | MCP `record_fix_outcome` | `feedback_service.py:354-403` |

### 1.8 Provenance labels

Every verdict can be traced to one of: rules, ML, language model (fast classifier or ReAct), a project hint, or a
human correction, through `routing_metadata.mode_used` and `execution_path`. The run-level **decision trail**
(`GET /api/v1/runs/{run_id}/decision-trail`, `backend/app/routers/decision_trail.py:28-33`; MCP
`get_decision_trail`) rolls these up. Rules and ML verdicts get the input they matched on attached as evidence
(`analysis_router.py:789-805`).

### 1.9 AI history (versions)

- Each analysis of a run or test is kept as a version; the UI lists them, shows an older one read-only and diffs two.
- Endpoints (`backend/app/routers/ai_history.py:106-253`): `GET /api/v1/runs/{run_id}/ai-history`,
  `…/ai-history/{version_id}`, `…/ai-history/export`, `…/tests/{test_id}/ai-history`, `…/previous`, `…/ai-compare`.
- Where: a run's **Analysis** tab; a test's **History** tab; **Runs → Compare**. Run ⋯ menu → **Export AI history**.
- Default retention 20 versions per run and kind, 10 per test result **(doc only: `user-guide/ai-features.md:182`)**.

---

## 2. LLM integration

### 2.1 Supported providers (exact list)

`LLM_PROVIDER` is a closed set of **eight** values (`backend/app/core/config.py:514-517`):

| Value | Kind | Default base URL setting | Works with offline mode on? |
|---|---|---|---|
| `ollama` (default) | local | `OLLAMA_BASE_URL = http://localhost:11434` | Yes |
| `lmstudio` | local, OpenAI-compatible | `LMSTUDIO_BASE_URL = http://localhost:1234/v1` | Yes |
| `localai` | local, OpenAI-compatible | `LOCALAI_BASE_URL = http://localhost:8080/v1` | Yes |
| `vllm` | local, OpenAI-compatible | `VLLM_BASE_URL = http://localhost:8000/v1` | Yes |
| `openai` | hosted | key `OPENAI_API_KEY` | No |
| `gemini` | hosted | key `GOOGLE_API_KEY` | No |
| `anthropic` | hosted | key `ANTHROPIC_API_KEY` | No |
| `openrouter` | hosted, OpenAI-compatible | `OPENROUTER_BASE_URL = https://openrouter.ai/api/v1`, key `OPENROUTER_API_KEY` | No |

- Local and remote sets in code: `LOCAL_PROVIDERS`, `REMOTE_PROVIDERS` —
  `backend/app/services/llm_policy_service.py:26-28`.
- Factory branches, one per provider, and the refusal messages for hosted providers under offline mode
  (for example `AI_OFFLINE_MODE=true but LLM_PROVIDER=openai — refusing to call external API`) —
  `backend/app/services/llm_factory.py:924-1064`.
- **There is no Azure OpenAI provider and no generic "openai-compatible" provider value.** OpenAI-compatible
  servers are reached through `lmstudio`, `localai`, `vllm` (local) or `openrouter` (hosted).

### 2.2 Defaults

| Setting | Default | Evidence |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | `config.py:514-517` |
| `LLM_MODEL` | `qwen2.5:7b-instruct` | `config.py:518` |
| `LLM_TEMPERATURE` | `0.1` | `config.py:519` |
| `LLM_MAX_TOKENS` | `4096` (output cap) | `config.py:520` |
| `OLLAMA_NUM_CTX` | `8192` (context window) | `config.py:528` |
| `AI_TIMEOUT_SECONDS` | `300` | `config.py:649` |
| `AI_MAX_RETRIES` | `3` | `config.py:648` |
| `LLM_MAX_CONCURRENT_ANALYSES` | `3` | `config.py:318` |
| `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL` | `ollama` / `nomic-embed-text:v1.5` (configured default) | `config.py:554-555` |
| Embedder actually in use on a new install | ChromaDB's bundled `all-MiniLM-L6-v2` (provider `default`, label "Bundled MiniLM") until an administrator applies another with **Re-embed now** | `backend/app/services/embedding_function.py:45-47,96`; behaviour described in `user-guide/ai-features.md:26` |
| Embedding providers | `default`, `ollama`, `openai` | `embedding_function.py:45` |

`make dev-llm` starts the Compose profile `local-llm` and pulls three models: `qwen2.5:7b-instruct` (SLM),
`qwen2.5:14b-instruct-q5_K_M` (LLM) and `nomic-embed-text:v1.5` (embedding) — `Makefile:64-76`,
`scripts/local_dev_setup_common.sh:7-9,186-188`. Plain `make dev` does not start Ollama or ChromaDB (`Makefile:59`).

### 2.3 Where it is configured

- UI: **Admin → AI → AI configuration**, route `/settings/ai` (`frontend/src/App.tsx:235`, page
  `frontend/src/pages/settings/AIConfigPage.tsx`). Cards, as named in the user guide: **Analysis Engine**,
  **Model Availability & Fallback Chain**, **LLM Provider**, **Embedding**, **Pipeline Settings**,
  **Knowledge-Grounded Generation**, **Cloud API Keys** (`user-guide/ai-features.md:16-24`).
- API: `GET /api/v1/settings/ai`, `PUT /api/v1/settings/ai`, `GET /api/v1/settings/ai/mode`,
  `GET /api/v1/settings/ai/model-status`, `GET /api/v1/settings/ai/embedding-index`,
  `POST /api/v1/settings/ai/embedding-index/rebuild` — `backend/app/routers/app_settings.py:592,711,733,795,1040,1063`.
- Who: QA leads can read the page; only administrators can save **(doc: `ai-features.md:14`)**.
- A value saved on the page wins over the environment value in both directions, except offline mode (below).
- Optional hardening env vars: `AI_LLM_PROVIDER_ALLOWLIST`, `AI_LLM_ALLOWED_BASE_URLS` — `config.py:601-603`.
- Chat-only model override: `CHAT_LLM_MODEL` (empty = use `LLM_MODEL`) — `config.py:691`.

### 2.4 `AI_OFFLINE_MODE`

- Default: `True` — `config.py:584`.
- What it blocks for models: any hosted provider (`openai`, `gemini`, `anthropic`, `openrouter`) is refused before a
  client is built — `llm_factory.py:986-1038`. The OpenAI embedding provider is refused too
  (`llm_factory.py:1068-1095`).
- Address policy for local providers: the model endpoint's hostname must resolve only to loopback or
  private-network addresses. Link-local addresses and cloud metadata endpoints are not accepted
  (`backend/app/services/llm_policy_service.py:121-270`). The check is repeated at connection time: the HTTP
  transport resolves the name itself and dials the validated address, so a DNS answer that changes between check and
  connect cannot send a prompt off-box (`backend/app/services/llm_egress.py:1-22`).
- One-way switch: the environment can pin offline mode **on**; the Settings page can then not turn it off. The page
  can turn offline mode on when the environment has it off. Effective value is
  `env_offline OR stored_override` — `backend/app/services/ai_config_resolver.py:12-35,184-225`.
- What else it blocks (same switch): Splunk lookups by the agent (`backend/app/tools/query_splunk.py:42,70`), Jira
  (`backend/app/services/jira_client.py:27`), knowledge-source sync from Jira, Confluence and URLs
  (`backend/app/services/knowledge_sync_service.py:48-61,216-235`), and the GitHub, GitLab, webhook and
  off-box notification paths (files listed by `grep AI_OFFLINE_MODE backend/app`; README states the same at
  `README.md:271`). Notification exceptions are operator allow-lists:
  `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`, `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` (`config.py:604-615`).
- Label in the UI: the switch is now labelled **Offline** (Unreleased CHANGELOG; it used to read "Offline Mode
  (air-gapped, Ollama only)").

### 2.5 Call protection around every model call

Every provider client is wrapped in `BudgetedLLM` (`backend/app/services/llm_factory.py:104-651`). Each call goes
through, in order: pipeline budget check, circuit breaker (`llm_circuit_breaker.py`), per-project cost reservation,
a cluster-wide concurrency slot (`LLM_CLUSTER_MAX_CONCURRENT = 4`, `config.py:710`), then the provider, with
Prometheus counters `llm_requests_total` and `llm_request_duration_seconds` (`llm_factory.py:289-308`).

### 2.6 Per-project LLM cost budget

- What it does: meters model spend per project per month and applies a cap.
- Where: **Admin → AI → LLM cost budget**, route `/settings/billing` (`frontend/src/App.tsx:249`).
  API `GET/PUT /api/v1/projects/{project_id}/llm-quota` (PUT is ADMIN), `GET /api/v1/projects/{project_id}/llm-usage`,
  `GET /api/v1/billing/overview` — `backend/app/routers/llm_cost_budget.py:53-140`.
- Feature flag `llm_cost_budget`: **on for a new install** (migration `0207_llm_cost_budget_on_for_new_installs.py`);
  an install upgraded from before keeps its stored value, off unless an administrator changed it (migration
  `0064_llm_cost_budget_tables.py` seeded it off). With the flag off nothing is metered and no cap applies.
- At-cap actions: soft warn, auto-downgrade to ML, auto-downgrade to rules, hard block
  (`backend/app/services/llm_cost_budget.py:340-374`). At 100% of the hard cap calls are blocked and a
  `quota.exceeded` webhook event is emitted (`llm_cost_budget.py:269-332`).
- Optional default cap for projects with no quota of their own: `LLM_DEFAULT_HARD_CAP_USD` (default `0.0` = none) —
  `config.py:665`.
- Prices: a built-in table (`backend/app/services/llm_pricing.py`) plus `LLM_PRICE_OVERRIDES` JSON
  (`config.py:547-551`). Local providers count as zero cost **(doc: `ai-features.md:119`)**.

### 2.7 Model routing

- Analysis-mode routing: section 1.1.
- Per-stage model tiers: each pipeline capability has a default tier `deterministic`, `slm` or `llm`
  (`agent_capability_registry.py:184-215`). `root_cause_analysis` and `summary` default to `slm`; `triage`,
  `defect_commander`, `cluster_investigation` and the investigator hypothesis and synthesis stages default to `llm`;
  the other 19 entries are `deterministic`. Escalation triggers per stage are in the same file (`:217-227`). The
  router is `backend/app/services/model_router.py`.
- Per-project, per-agent configuration (model tier, tool allow-list, budgets, timeouts):
  `GET/PUT /api/v1/projects/{project_id}/agent-configs/{agent_id}` — `backend/app/routers/agent_configs.py:59-88`.
  A project can only step a tier down, and an SLM/LLM endpoint must be a local provider while offline mode is on
  (`backend/app/services/agent_config_service.py:553-626`).
- Fine-tuning exists as an operator path and is off by default: `FINETUNE_ENABLED = False` (`config.py:990`),
  ADMIN-only endpoints `POST /api/v1/training/export|finetune|promote` (`backend/app/routers/feedback.py:515-543`).
  Do not present fine-tuning as a default feature.

---

## 3. Agentic workflow

### 3.1 Orchestration

- Built with LangGraph `StateGraph` — `backend/app/agents/workflow.py:25,1340-1561`.
- Run by Celery tasks `run_agent_pipeline` and `resume_agent_pipeline` — `backend/app/worker/tasks.py:2572,3102`.
- Four workflow types (`backend/app/services/agent_planner.py:25-53`):

| Type | Stages (in planner order) | Count |
|---|---|---|
| `offline` (standard) | `ingestion`, `anomaly_detection`, `root_cause_analysis`, `summary`, `triage` | 5 |
| `live` | `ingestion`, `summary` | 2 |
| `deep` | `ingestion`, `anomaly_detection`, `failure_clustering`, `cluster_investigation_dispatch`, `root_cause_analysis`, `cluster_investigation_join`, `summary`, `triage`, `contract_validation`, `log_intelligence`, `regression_watchman`, `change_ownership`, `defect_commander`, `gap_detection`, `report_refinement`, `flaky_sentinel`, `test_health`, `release_risk`, `decision_report`, `decision_report_critic` | 20 |
| `investigation` | `investigator_plan`, `hypothesis_infra`, `hypothesis_commit`, `hypothesis_environment`, `hypothesis_known_flaky`, `hypothesis_regression`, `investigator_synthesis` | 7 |

- Graph shape of the standard pipeline: `ingestion` → (`anomaly_detection` ∥ `root_cause_analysis`) → `summary` →
  conditional `triage` → end — `workflow.py:1340-1403`.
- Graph shape of the deep pipeline: same start, then `summary` → (`triage` or straight to) `failure_clustering` →
  `cluster_investigation_dispatch` → `cluster_investigation_join` → five specialists in parallel
  (`contract_validation`, `log_intelligence`, `regression_watchman`, `change_ownership`, `defect_commander`) →
  `gap_detection` → `report_refinement` → `flaky_sentinel` → `test_health` → `release_risk` → `decision_report` →
  `decision_report_critic` — `workflow.py:1406-1542`.
- The capability registry has **30 entries**: the 20 deep stages, `cluster_investigation` (spawned per cluster), the
  7 investigation stages, `reviewer` (on demand) and `workflow` (runtime bookkeeping) —
  `backend/app/services/agent_capability_registry.py:58-89`.
- All-green runs skip the failure-only stages (`anomaly_detection`, `failure_clustering`, `root_cause_analysis`) and
  `triage`, and the plan records why — `agent_planner.py:54,928-943`.

### 3.2 The agents, one line each

Permission and fallback are from `agent_capability_registry.py:58-89`; "uses a model" is from the default tier map
(`:184-215`) and each agent's module docstring.

| Stage / agent | What it does | Permission | Default tier | Fallback when it fails | Source |
|---|---|---|---|---|---|
| `ingestion` | Checks the run is fully stored, lists failed and broken tests | read_only | deterministic | `fail_closed` | `agents/ingestion_agent.py:1-6` |
| `anomaly_detection` | Compares the run with a branch-aware baseline; median pass-rate regression, new / reopened / persistent failures, duration spikes | read_only | deterministic (optional model narrative with a template fallback) | degraded output | `agents/anomaly_agent.py:1-18` |
| `root_cause_analysis` | Per-test category, explanation and confidence (section 1) | read_only | slm | degraded output | `agents/analysis_agent.py` |
| `summary` | Four-layer run report: 3-sentence executive summary, incident view, evidence pack, action plan | read_only | slm | degraded output | `agents/summary_agent.py:1-12` |
| `triage` | For failures that clear the confidence gate (or `PRODUCT_BUG`/`INFRASTRUCTURE` at ≥ 50) and are not flaky: deduplicates and creates an internal open defect record; a Jira ticket is held as `pending_review` | propose_action | llm | degraded output | `agents/triage_agent.py:1-12,40,186-193,345-357,409-436` |
| `failure_clustering` | Groups failed tests into clusters by error text | read_only | deterministic | one cluster per test **(doc)** | `agents/cluster_agent.py:1-11` |
| `cluster_investigation_dispatch` / `_join` | Plan and collect optional per-cluster child investigations | read_only | deterministic | skip children / continue without | registry `:62-63` |
| `cluster_investigation` | Child investigation of one cluster (only with flag `cluster_investigator_children`, off, not seeded) | read_only | llm | deterministic cluster summary | registry `:64`; `docs/operations/feature-flags.md:133` |
| `contract_validation` | Checks REST contract evidence scoped to the run | read_only | deterministic | `not_enough_evidence` | `agents/contract_agent.py:1` |
| `log_intelligence` | Trace reconstruction and log-rate anomaly per cluster; needs Splunk, so it has nothing to read while offline mode is on | read_only | deterministic | `not_enough_evidence` | `agents/log_intelligence_agent.py:1-5` |
| `regression_watchman` | Labels each cluster `new_regression`, `known_flaky_recurrence` or `environmental_anomaly` against recent healthy runs | read_only | deterministic (may add a model narrative) | degraded output | `agents/regression_watchman.py:1-22` |
| `change_ownership` | Baseline diff plus who owns the failing area; no model call | read_only | deterministic | `not_enough_evidence` | `agents/change_ownership_agent.py:1-8` |
| `defect_commander` | Promotes a high-confidence cluster to a defect with a 7-dimension criticality score and, when Jira is on, a ticket | **mutating** | llm | degraded output | `agents/defect_commander.py:1-16` |
| `gap_detection` | Audits which failed tests were analysed, skipped or errored and whether the analysis is usable; no model, no network | read_only | deterministic | degraded output | `agents/gap_detection_agent.py:1-13` |
| `report_refinement` | Reconciles root-cause, anomaly and clustering views of the same test and resolves contradictions; no model, no network | read_only | deterministic | degraded output | `agents/report_refinement_agent.py:1-14` |
| `flaky_sentinel` | Investigates tests classed as flaky: when it started, what changed, whether quarantine is warranted | read_only | deterministic | degraded output | `agents/flaky_sentinel_agent.py:1-8` |
| `test_health` | Looks for test-code anti-patterns (hard-coded waits, empty catch blocks, brittle selectors, missing assertions) in `AUTOMATION_DEFECT` failures; reports `insufficient_source_context` when it has no source | read_only | deterministic | degraded output | `agents/test_health_agent.py:1-10` |
| `release_risk` | Deterministic 7-dimension risk score and `GO` / `CONDITIONAL_GO` / `NO_GO`; the model only writes an optional narrative | read_only | deterministic | `deterministic_release_policy` | `agents/release_risk_agent.py:1-31` |
| `decision_report` | Assembles the final decision report after the specialists, without asking a model to recompute facts | read_only | deterministic | degraded output | `agents/decision_report_agent.py:1-7` |
| `decision_report_critic` | Independently verifies the report and can refuse publication | read_only | deterministic | `reject_publication` | `agents/decision_report_critic_agent.py:1`; registry `:76` |
| `reviewer` | Generic reviewer with deterministic checks and a bounded second-model check; bound to workflow steps | read_only | deterministic | `reject` | `agents/reviewer_agent.py:1`; registry `:87` |
| Investigator (7 stages) | A plan, five parallel hypotheses (infrastructure, commit, environment, known-flaky, regression) and a synthesis verdict. Each hypothesis is weighed with fixed rules first; a model makes at most one call per stage to refine it, only when offline mode is off, a model is configured and the budget allows | read_only | llm (plan is deterministic) | static plan; the rule-based verdict and a template narrative when the model call fails | registry `:80-86`; `agents/investigator/hypotheses.py:5-17`; `agents/investigator/synthesis.py:1-7` |
| Fixer | Picks flaky quarantined tests, generates a test-code-only patch, re-runs the test in a sandbox, opens a draft pull request only for a validated patch in Suggest mode | separate agent | — | — | `backend/app/agents/fixer/`; `user-guide/fixer.md:1-30` |
| Run compare | Writes a grounded comparison report for two runs | — | model with deterministic fallback | — | `agents/run_compare_agent.py:1-21` |

Release-risk score: weights `user_impact` 0.25, `regression_likely` 0.20, `reproducibility` 0.15, `blast_radius` 0.15,
`env_sensitivity` 0.10, `hist_recurrence` 0.10, `diagnosis_conf` 0.05; composite `< 20` → `GO`, `20–54` →
`CONDITIONAL_GO`, `≥ 55` → `NO_GO`; pass rate below `threshold × 0.7` → `NO_GO` regardless
(`agents/release_risk_agent.py:9-31`; `RELEASE_PASS_RATE_THRESHOLD = 90.0`, `config.py:1004`). The release-gate
inventory section owns the full gate; this is only the pipeline stage.

### 3.3 Feature flags for deep stages

Flag state is read once per pipeline run and frozen for that run. Seeded by migrations
`backend/migrations/versions/0208_seed_agent_stage_flags.py` and `0209_seed_aiq_gap_refinement_flag.py`;
defaults as documented in `docs/operations/feature-flags.md:100-133`.

| Flag | Default | Gates |
|---|---|---|
| `contract_validation` | on for a new install; off after an upgrade unless `AIQ_CONTRACT_VALIDATION_ENABLED` was on | stage of the same name |
| `log_intelligence` | on for a new install; off after an upgrade | stage of the same name |
| `regression_watchman` | on for a new install; off after an upgrade | stage of the same name |
| `change_ownership` | on for a new install; off after an upgrade unless `AIQ_CHANGE_OWNERSHIP_ENABLED` was on | stage of the same name |
| `defect_commander` | **off on every install** | the mutating stage; it also needs its agent enabled in Act mode |
| `aiq_gap_refinement` | on for every install unless `AIQ_GAP_REFINEMENT_ENABLED` was set at migration time | `gap_detection`, `report_refinement` |
| `async_decision_report_supersession` | off unless its legacy variable was on | asynchronous supersession of decision reports |
| `cluster_investigator_children` | off (no row seeded) | per-cluster child investigations |

Note: the `config.py` defaults `AIQ_GAP_REFINEMENT_ENABLED = False`, `AIQ_CONTRACT_VALIDATION_ENABLED = False`,
`AIQ_CHANGE_OWNERSHIP_ENABLED = False` (`config.py:636-638`) are only legacy fallbacks for a missing flag row
(`backend/app/services/feature_flags.py:45-53`). The seeded flag rows decide.

A skipped stage records the reason, for example `Contract Agent feature flag is off for this project` —
`agent_planner.py:856-926`.

### 3.4 Limits, timeouts and retries

| Limit | Value | Evidence |
|---|---|---|
| Pipeline wall-clock budget | `AI_PIPELINE_DEADLINE_SECONDS = 1500` | `config.py:473` |
| Pipeline attempts | `AGENT_PIPELINE_MAX_ATTEMPTS = 5` (ceiling `AGENT_MAX_ATTEMPTS_CEILING = 10`) | `config.py:697-698` |
| Retry back-off | base `AGENT_RETRY_BASE_SECONDS = 30`, cap `AGENT_RETRY_CAP_SECONDS = 600` | `config.py:701-702` |
| Per-agent timeout ceiling | `AGENT_MAX_TIMEOUT_CEILING = 600` | `config.py:700` |
| Model call timeout | `AI_TIMEOUT_SECONDS = 300` (**Admin → AI → AI configuration → Timeout**) | `config.py:649` |
| ReAct iterations | 6 | `services/agent.py:907` |
| Per-stage timeouts | 30–300 s, declared per capability (default 60) | `agent_capability_registry.py:33,58-89` |
| Stuck-pipeline reaper | pipelines stale for 30 minutes | `worker/tasks.py:6436` |
| Sync agent invocation | wait `AGENT_INVOKE_SYNC_WAIT_SECONDS = 25`, concurrency 4 | `config.py:322-324` |
| Per-user hourly limits | chat questions 120, AI generations 60, agent invocations 120 (0 = no limit) | `config.py:681-688`; `backend/app/core/ai_request_limit.py:56,70` |
| Investigator budget (per project) | 10 runs a day, 30 model calls, 60,000 tokens, 300 seconds per run | `backend/app/services/agent_config_service.py:264-268` |

Each pipeline also carries a budget of model calls, tokens, cost and seconds split across the stages that use a
model (`agent_planner.py:827-834`, `backend/app/services/pipeline_budget_service.py`).

### 3.5 What a user sees

| Feature | Where | Who | Evidence |
|---|---|---|---|
| **Pipeline runs** page: every pipeline, its status, **AI Report**, **Agent stages**, **Workflow Progress**, **Retry**, **Stop** | `/agents` | read: project members; trigger / retry / stop: `QA_ENGINEER`+ | `frontend/src/App.tsx:185`; `backend/app/routers/agents.py:314-881` |
| Run page **Evidence** tab (same report and stages for one run) | run detail | project members | `backend/app/routers/agents.py:1568-1645` |
| **Graph**, **Audit** and **Compare** tabs on a pipeline's stages | `/agents`, `?ptab=audit` | project members | `routers/agents.py:370,1330,1481` (compare, agentic-runtime, replay) |
| Trigger a standard pipeline | Run ⋯ → **Trigger pipeline**; `POST /api/v1/agents/pipelines/trigger`; bulk `POST /api/v1/agents/pipelines/bulk-trigger` | `QA_ENGINEER`+ | `routers/agents.py:416,881` |
| **Root cause** page (**Failures → Root cause**) | `/deep-investigate`; `POST /api/v1/deep-investigate/{run_id}` | `QA_ENGINEER`+; needs **Deep Investigation** ticked in **Admin → AI → AI configuration** (`DEEP_INVESTIGATION_ENABLED = True` by default) | `App.tsx:188`; `backend/app/routers/deep_investigation.py:124-130`; `config.py:1003` |
| **Workflow editor**: fork a built-in workflow (`offline`, `deep`, `live`), edit the definition JSON, validate, evaluate, publish, set as project default | `/agents/workflows`; `/api/v1/workflows…` | read and validate: project members; create, edit, evaluate, publish, fork, set default: `QA_LEAD` in the project | `App.tsx:187`; `backend/app/routers/workflows.py:93-424` (roles at `:97,107-108`) |
| Workflow evaluation sizes | 20 replayed runs by default, 100 on publish | | `backend/app/services/workflow_evaluation_service.py:32-33` |
| Agent catalog and single-agent invocation | `GET /api/v1/agents/catalog`, `POST /api/v1/agents/{agent_id}/invoke` (async `202`, or sync for cheap deterministic agents), `GET /api/v1/agents/invocations/{id}`; MCP `list_agents`, `get_agent`, `invoke_agent`, `get_invocation` | invoke: `QA_ENGINEER`+ | `routers/agents.py:284-297`; `backend/app/routers/agent_invoke.py:761-1127` |
| Agent IDs | `agent.<stage>.v1`, for example `agent.summary.v1` | | `agent_capability_registry.py:42` |
| Sync-eligible agents (6) | `ingestion`, `flaky_sentinel`, `test_health`, `release_risk`, `cluster_investigation_dispatch`, `cluster_investigation_join` | | `agent_capability_registry.py:140-147` |
| **AI agents** settings (Policies, Agent identities) | `/settings/ai-agents` | save policy: `QA_LEAD`; identities: `ADMIN` | `App.tsx:258` |
| **Agent activity** ledger | `/settings/agent-activity`; `GET /api/v1/projects/{project_id}/agent-runs` | | `App.tsx:259`; `backend/app/routers/agent_investigations.py:371` |

Automatic start: after a run is ingested and finalised, downstream work including the standard pipeline is staged
through an outbox and picked up by a relay task (`backend/app/services/ingestion_pipeline.py:739-779,1091-1119`;
`worker/tasks.py:3342`). An upload can opt out with `run_ai=false` (form field on `POST /api/v1/ingest/file`,
`backend/app/routers/ingest.py:533`; JSON field `run_ai`, `backend/app/models/schemas.py:8055-8063`; CLI flag
`--no-ai`, `cli/testlookup_cli/commands/upload.py:351,501`). `run_ai=false` skips the AI analysis, the suite comparison
and the automatic Investigator run.

### 3.6 Investigator and Fixer (built-in agents with an autonomy ladder)

- Defaults: the Investigator is **enabled in Shadow mode**; the Fixer is **disabled** (mode `shadow`) —
  `backend/app/services/agent_config_service.py:450-470`.
- Modes: `shadow`, `suggest`, `act` — `agent_config_service.py:54-67`. The Fixer cannot use `act`
  (`"fixer mode 'act' is reserved; use 'shadow' or 'suggest'"`, `agent_config_service.py:422-423`).
- Investigator triggers: manual (`POST /api/v1/runs/{run_id}/investigations`, MCP `start_investigation`) and automatic
  (`auto:newly_failing`, `auto:gate_no_go`) — `backend/app/services/agent_investigation_service.py:365-371`.
- Suggest / Act proposals wait in **Inbox › Approvals › Agent actions**
  (`/my-failures?tab=approvals&source=actions`); API `GET/PATCH /api/v1/projects/{id}/agent-actions` —
  `backend/app/routers/agent_actions.py:73,230`. The three Act action types are `quarantine.apply`,
  `failure.reassign` and `defect.promote` (`backend/app/services/agent_action_types.py:95`). What each does and
  the approval rules are described in `user-guide/administration.md:389` **(doc; the rest of
  `agent_action_types.py` not re-read line by line)**.
- Fixer details: default budgets 3 tests per run, 2 attempts per test, 5 validation reruns, 2 open PRs
  (`backend/app/agents/fixer/state.py:50-54`); runner types `none` / `docker` / `workflow_dispatch` per
  `user-guide/fixer.md:20-55` **(doc; belongs to the flaky-tests inventory section)**. Note the endpoints `GET/PUT /api/v1/projects/{project_id}/fixer/config` are marked
  `deprecated=True` in code (`backend/app/routers/fixer.py:167,178`); the current route is
  `/api/v1/projects/{project_id}/agent-configs/{agent_id}`.
- The Investigator does not need a model. Each hypothesis stage weighs the evidence with fixed rules first. Only when
  offline mode is off, a model is configured and the budget allows, one call per stage may refine the result.
  With `AI_OFFLINE_MODE` on (the default) no model is called
  (`backend/app/agents/investigator/hypotheses.py:154`); a failed call, a timeout or
  a budget stop keeps the rule-based verdict. The synthesis narrative falls back to a template
  (`backend/app/agents/investigator/hypotheses.py:5-17`; `backend/app/agents/investigator/synthesis.py:1-7`).

### 3.7 Decision report, review gate and audit trail

| Feature | What it does | Where | Evidence |
|---|---|---|---|
| Decision report | The deep pipeline's final report (verdict, claims, proposed actions, evidence hash), built deterministically and checked by the critic stage | Run **Evidence** tab; `GET /api/v1/runs/{run_id}/decision-reports` | `backend/app/routers/run_intelligence.py:282`; `agents/decision_report_agent.py`; design in `architecture/AGENT_DECISION_REPORT.md` |
| Report-producing stages | A pipeline that ran `summary`, `root_cause_analysis`, `decision_report` or `report_refinement` produced a report and needs a human review to become `passed` | | `agent_capability_registry.py:106-131` |
| Human review of AI reports | Each report is a review request: accept, or reject with a reason (`wrong_category`, `unsupported_claim`, `missing_evidence`, `contradiction`, `stale_data`, `other`) | **Inbox › Approvals** (`/my-failures?tab=approvals`); `POST /api/v1/reviews/{review_id}/accept` / `reject` | `backend/app/routers/reviews.py:260-339` (`QA_LEAD`); `backend/app/models/postgres.py:7813-7816` |
| Review gate enforcement | Off by default (`REVIEW_GATE_ENFORCED = False`): nothing is withheld and every would-be refusal is written to the access audit log. When enforced, an unreviewed AI report is refused on export, share links and notifications, and the release value reads `PENDING_REVIEW` | **Admin → AI → Review gate** (`/settings/review-gate`, ADMIN); `GET/PUT /api/v1/settings/review-gate` | `config.py:589-597`; `frontend/src/App.tsx:238`; `backend/app/routers/app_settings.py:1905-1917` |
| Decision trail | Why each verdict was reached, per engine | `GET /api/v1/runs/{run_id}/decision-trail`; MCP `get_decision_trail` | `backend/app/routers/decision_trail.py:28-40` |
| Stage audit | Each stage writes a stage row, timeline events, a decision log, input and output checksums and checkpoints; the pipeline is verified against its plan | `/agents` → **Agent stages** → **Audit**; `GET /api/v1/agents/pipelines/{id}/stages`, `/timeline`, `/agentic-runtime`, `/replay` | `routers/agents.py:1171-1481`; `workflow.py:142-251,1564` |
| Agent memory | Earlier analyses the agent can recall, kept `AGENT_MEMORY_RETENTION_DAYS = 365` | `GET /api/v1/memory/projects/{project_id}` | `config.py:634`; `backend/app/routers/agent_memory.py:29` |

---

## 4. Ask AI chat

- What it does: answers plain-language questions about one project's test results, with follow-ups in the same
  conversation. Answers are written by the language model from read-only lookups.
- Where: **Ask AI** in the sidebar, route `/chat` (`frontend/src/App.tsx:184`, `frontend/src/pages/ChatPage.tsx`).
  Run page ⋯ → **Ask AI about this run**. API under `/api/v1/chat/…`: `GET/POST /sessions`,
  `DELETE /sessions/{id}`, `GET/POST /sessions/{id}/messages`, `POST /sessions/{id}/messages/stream`
  (`backend/app/routers/chat.py:83-211`).
- The 10 lookups (tools) it can make, all read-only and bound to the selected project
  (`backend/app/tools/chat_read_tools.py:1064-1207`):

| Tool | Answers |
|---|---|
| `list_recent_runs` | The project's latest runs |
| `list_run_failures` | The failures of one build |
| `get_test_history` | One test's results across runs |
| `compare_builds` | What changed between two builds |
| `list_flaky_tests` | The flaky-test list |
| `check_quarantine_status` | Whether a test is quarantined |
| `get_failure_clusters` | Failure clusters of a build |
| `get_release_gate_verdict` | The release-gate verdict |
| `recall_failure_history` | What earlier analyses found for a test |
| `count_failure_kinds` | Counts of failure kinds |

- Evidence shown with an answer: the lookups made ("How I looked this up"), and links to the builds and tests the
  answer names, at most 8 (`backend/app/agents/conversation.py:484`). No confidence score is shown
  **(doc: `frontend/src/content/guide/ask-ai.md:34`)**.
- Suggested actions: at most 3 per answer, built from what the lookups found and not from the model's wording
  (`chat_read_tools.py:1210-1241`). Nothing changes until the user submits the form.
- Requirements:
  - Feature flag `ask_ai_chat`, **on by default** (migration `0100_seed_ask_ai_chat_flag.py`). The flag only hides
    the sidebar entry and the run-page link (`frontend/src/components/layout/Sidebar.tsx:130`,
    `frontend/src/pages/RunDetailPage.tsx:268`); the `/chat` route stays reachable.
  - Analysis mode **Auto** or **LLM**. In **Rules** or **Machine Learning** mode the server refuses with
    `409 llm_disabled` (`conversation.py:847`, `routers/chat.py:202`).
  - A reachable language model, and one project selected.
  - Permission `ai.chat` ("Ask AI (feature flags still apply)") — `backend/app/core/permissions.py:168,239`.
- Limits (`backend/app/core/config.py:654-691`): `CHAT_MAX_TOOL_ROUNDS = 4`,
  `CHAT_FIRST_TOKEN_TIMEOUT_SECONDS = 45`, `CHAT_TURN_TIMEOUT_SECONDS = 120`, `CHAT_HISTORY_MESSAGES = 12`,
  `CHAT_QUESTIONS_PER_USER_PER_HOUR = 120`, `CHAT_RETENTION_DAYS = 0` (kept until the owner or project is deleted),
  question length 4,000 characters (`backend/app/models/schemas.py:4499`).
- Every chat model call goes through the same budget, cost cap and circuit breaker as the pipeline (section 2.5).
- Conversations are private to their owner; ownership is enforced by `require_session_access`
  (`routers/chat.py:11,123-145`).
- Known gaps: needs a model, so it is unavailable on a rules-only or ML-only install. A provider that cannot take
  tool calls still answers from the latest-runs data **(doc: `ai-features.md:96`;
  `llm_factory.py:83` has the detection)**.

---

## 5. AI agent identities and MCP

### 5.1 AI agent identities (the `AGENT` role)

- What it does: gives an external AI agent (a CI bot, a scheduled job, an assistant) its own accountable identity
  instead of a person's account.
- Where: **Admin → AI → AI agents → Agent identities** (`/settings/ai-agents?tab=identities`). API
  `/api/v1/agent-principals` (`backend/app/routers/agent_principals.py:54,139-257`).
- How it works (`backend/app/core/agent_principals.py:1-21`):
  - An agent is a user row with `principal_type='agent'`, the role `AGENT` and a human **sponsor**.
  - It authenticates only with API keys minted by `POST /api/v1/agent-principals/{id}/keys`. Each key is bound to
    one project, scoped and expiring.
  - Its rank is always `VIEWER`. Its permissions in the key's project are
    `(AGENT base ∪ grants) ∩ sponsor's permissions ∖ forbidden`, recomputed on every request. Elsewhere it holds
    nothing.
  - Base permissions of the role: `project.read` and `requirement.read` (`backend/app/core/permissions.py:282`).
- Lifetimes (`agent_principals.py:50-55`): registration default 90 days, at most 365; key default 7 days, at most 30.
- Grants an administrator can add at registration (ceiling `yes`, `propose` or `draft` in
  `permissions.py:110-117` and the permission table): `run.ingest`, `analysis.trigger`, `quarantine.propose`,
  `risk.write`, `release.gate.evaluate`, `ai.chat` (ceiling **yes**); failure triage of assigned failures,
  `classification.correct`, requirement linking, release checklist management (ceiling **propose**); defect
  creation, requesting draft tests for tracked pull requests (`testcase.request_drafts`), test-case writing,
  test-plan writing, requirement writing, report publishing (ceiling **draft**). The table is at `permissions.py:198-246`.
- Never an agent's: deleting runs or releases, signing, the go/no-go decision, approving overrides, publishing gate
  policies, approving agent proposals, managing agents, creating API keys, member management, instance
  administration (ceiling `never`), plus everything with ceiling `no` — `permissions.py:249-251`.
- `stream:write` keys also need the `run.ingest` grant **(doc: `user-guide/roles-and-permissions.md:200-201`)**.
- Feature flag `agent_principals`: **on for every install** (migration `0267_agent_principals.py`). Off is the kill
  switch: every agent key answers 401 and the routes answer 404 (`agent_principals.py:46-48`).
- Revocation: by the sponsor or an administrator (`POST /{agent_id}/revoke`), and **Revoke all agents**
  (`POST /revoke-all`, ADMIN) — `routers/agent_principals.py:181,239`.
- **Agent keys and the MCP server.** An agent's key works on stdio (`TESTLOOKUP_API_KEY`) and, when the operator
  sets `TESTLOOKUP_MCP_API_KEY_AUTH=true`, as a network caller's bearer credential. The setting is off by default,
  and a dedicated user account is the alternative — `mcp/client.py`, `mcp/token_verifier.py`, `mcp/README.md`
  (Authentication).
- Caveat on "propose" and "draft" ceilings: in code `AgentCeiling.PROPOSE` and `DRAFT` are only referenced inside
  `permissions.py` (they decide what may be granted). I found no separate code path that turns an agent's write
  into a proposal or a draft because of the ceiling. Describe them as "may be granted", not as an enforced
  proposal mechanism.

### 5.2 MCP server for external assistants

- What it does: exposes TestLookup data and actions to MCP clients such as Claude Code, Claude Desktop, Cursor and
  VS Code. Every tool call becomes a REST call as the caller's TestLookup user or API key, so role and project checks apply.
- Size: **92 tools (69 read-only, 23 that write), 11 resources, 7 prompts; 24 read-only tools are loaded by
  default** (counted: 92 `@mcp.tool()` decorators across the 30 modules in
  `mcp/tools/*.py`; 11 `@mcp.resource` in `mcp/resources/registry.py`; 7 `@mcp.prompt()` in
  `mcp/prompts/templates.py`; the README states 11 resources and 7 prompts at `mcp/README.md:589,648` and the
  tools of each toolset under `## Toolsets`). `TESTLOOKUP_MCP_TOOLSETS` chooses the sets that are registered:
  `core` (24, the default), `triage` (37), `test-management` (10), `admin` (21), or `all` (`mcp/toolsets.py`,
  `mcp/config.py:71-73`). An operator can hide single tools with `TESTLOOKUP_MCP_DISABLED_TOOLS`, and `TESTLOOKUP_MCP_READ_ONLY=true`
  refuses every request that would change something (`mcp/config.py:62-66`).
- Transports: stdio (`python mcp/server.py`), Streamable HTTP at `/mcp` (`python mcp/server.py --transport http`, port 8002, which also serves SSE) and SSE alone (`--transport sse`)
  (`mcp/server.py:45-46,403-416`).
- Environment variables: `TESTLOOKUP_API_URL` (default `http://localhost:8000`), `TESTLOOKUP_USERNAME`,
  `TESTLOOKUP_PASSWORD` (stdio only), `TESTLOOKUP_REQUEST_TIMEOUT` (default `120.0`) —
  `user-guide/agent-cookbook.md` (the table under "Networked / CI agents"), `mcp/config.py:46-54`.
- Result size: no tool result or resource is longer than `TESTLOOKUP_MCP_MAX_RESULT_CHARS`, 50,000 characters by
  default; a longer one is cut and says so (`mcp/config.py:22,67-69`, `mcp/result_size.py`).
- Authentication: a JWT access token, an API key (`TESTLOOKUP_API_KEY` on stdio; over the network only when
  `TESTLOOKUP_MCP_API_KEY_AUTH=true`), or an OAuth token. OAuth sign-in is off by default; it needs
  `TESTLOOKUP_MCP_OAUTH=true` on the MCP server and `MCP_OAUTH_ENABLED=true` on the API
  (`mcp/config.py:76-88`; `backend/app/core/config.py:855`). A person approves each connection in the browser, and
  an administrator sees and ends connections under **Admin → Security & access → Connected assistants** (`/settings/assistants`,
  `frontend/src/App.tsx:257`; `backend/app/routers/oauth.py:389,462-477`). On the network every
  request must carry `Authorization: Bearer <credential>` and it is checked on each request — `mcp/README.md`
  (Authentication).
- Client configuration example (Claude Code and VS Code `.mcp.json`, Claude Desktop `claude_desktop_config.json`,
  Cursor `.cursor/mcp.json`): `user-guide/agent-cookbook.md`, "Connecting your agent".
- AI-related tools by file: `mcp/tools/analysis.py` (2), `agents.py` (4: catalog and invocation), `deep.py` (4),
  `intelligence.py` (6, includes `get_run_intelligence`, `get_run_summary`), `investigations.py` (3:
  `start_investigation`, `get_investigation`, `list_investigations`), `feedback.py` (2: `correct_classification`,
  `record_fix_outcome`), `decision_trail.py` (1), `reviews.py` (1), `agent_actions.py` (1), `billing.py` (3).
- Packaged prompt named in the docs: `fix_this_flaky_test` (`mcp/prompts/templates.py:404`;
  `user-guide/agent-cookbook.md`).

### 5.3 Write approval for MCP

- What it does: a sensitive write requested through MCP does not run until a person approves that exact action in
  the web app.
- Flow (`mcp/write_approval.py:1-80`; `backend/app/services/mcp_write_approval_service.py:1-55`):
  1. The first tool call creates a proposal (`POST /api/v1/mcp/write-approvals`) and returns a `review_url` and an
     `approval_id`. Nothing is changed.
  2. A person opens the review page (`/mcp-approvals/:approvalId`, `frontend/src/App.tsx:205`) in a **different
     signed-in browser session**, reviews the action and enters a **fresh MFA code** or a recovery code. Accounts without MFA must
     enrol first.
  3. The agent repeats the same call with `approval_id`. The backend consumes a single-use receipt bound to the
     caller, project, action, arguments and target state, then performs the write.
- Approval lifetime: 5 minutes (`APPROVAL_TTL`, `mcp_write_approval_service.py:52`). Header:
  `X-MCP-Write-Approval`.
- Actions that need it, 16 in the service table (`mcp_write_approval_service.py:76-168`): `pr_drafts.request`,
  `quarantine.approve`, `quarantine.reject`, `quarantine.release`, `quarantine.promote`, `classification.correct`,
  `classification.outcome`, `failure.assign`, `notifications.transition_policy`, `compliance.generate`,
  `agent.invoke`, `release.evaluate`, `report.share`, `case.create`, `case.update`, `plan_run.record_result`.
- MCP tools that use the browser approval, per `mcp/README.md:337-498`: `invoke_agent`, `get_release_gate` (with
  `evaluate=true`), `create_share_link`, `generate_compliance_pack`, `approve_quarantine`, `reject_quarantine`,
  `release_quarantine`, `promote_ready_quarantines` (with `dry_run=false`), `correct_classification`,
  `record_fix_outcome`, `assign_failure`, `set_transition_policy`, `create_draft_test_case`,
  `propose_test_case_edit`, `record_test_result`, `request_pr_drafts`.
- `propose_quarantine` does not need browser approval: it only files a proposal for a QA lead.
- `preview_defect` (named `create_defect` before, with a `dry_run` argument it no longer takes) never files a Jira issue or sends a defect webhook. It returns the preview, `pending_human_review` and
  `file_defect_url`, the address of the page where a person submits **Create Jira issue** in the app — `mcp/README.md:331,344-350`,
  `mcp/tools/defects.py:169-263`.
- API roles: creating, consuming and deciding an approval need `QA_ENGINEER` or higher. A caller below that rank,
  such as an agent identity, can create and consume one only when it holds the `testcase.request_drafts`
  permission; it can never decide one (`backend/app/routers/mcp_write_approvals.py:20-21,100-221`;
  `backend/app/core/deps.py:1644-1647`).

---

## 6. Knowledge base and grounded test-case generation (RAG)

- What it does: registers documents as knowledge sources, indexes them per project, and has the model draft test
  cases from retrieved excerpts, each draft listing the excerpts it cites.
- Source types, six (`backend/app/models/postgres.py:4754-4760`): `jira_issue`, `jira_epic`, `confluence_page`,
  `uploaded_document`, `internal_url`, `external_url`.
- Feature flag `knowledge_rag`: seeded from `KNOWLEDGE_RAG_ENABLED` at migration time, which is **`False` by
  default** (`config.py:1013`; migration `0062_feature_flags_and_analysis_routing.py`). Switch: **Enable Knowledge
  RAG** on `/settings/ai`. It can be limited to listed projects.
- Flag `rag_faithfulness_gate`: **off by default** (migration `0069_rag_faithfulness_perf_baseline_retro.py`). When
  on, each draft gets a faithfulness score from an LLM judge (`ollama` strategy) or Ragas (`ragas` strategy)
  (`backend/app/services/rag_faithfulness_service.py:95`).

| Feature | Where | Who | Evidence |
|---|---|---|---|
| Register a source | **API only**: `POST /api/v1/knowledge-sources?project_id=<id>`. The app lists, selects, syncs and deletes sources but has no screen to add one; the empty state reads "No knowledge sources registered for this project. A QA engineer adds them through the knowledge-sources API." | `QA_ENGINEER`+ | `backend/app/routers/knowledge_sources.py:67-71`; `frontend/src/components/rag/KnowledgeSourcePicker.tsx:43` |
| No upload route | An `uploaded_document` source names an object that is already in the `KNOWLEDGE_DOCS_BUCKET` bucket (`knowledge-docs`) | | `config.py:1019`; `user-guide/knowledge-base.md:9` |
| Sync a source | Sync button in the picker; `POST /api/v1/knowledge-sources/{source_id}/sync` | `QA_ENGINEER`+ | `knowledge_sources.py:146-150` |
| Sync status | `pending`, `syncing`, `synced`, `failed`, `skipped` (the picker text in the user guide names the first four) | | `postgres.py:4763-4768`; `knowledge-base.md:13` |
| Automatic retry | A sync that fails for a passing reason is retried by the worker; `KNOWLEDGE_SYNC_MAX_RETRIES = 5` (0–10), waits 30 s, 60 s, 120 s … at most 600 s each. The source stays `syncing` with the reason in `sync_error` until retries are exhausted. Unreleased: Confluence and URL sources are now retried on 429 / 5xx as Jira sources already were | automatic | `config.py:1015-1017`; CHANGELOG Unreleased |
| Stuck-sync reaper | A source left `syncing` for `KNOWLEDGE_SYNC_STUCK_MINUTES = 45` is failed | automatic | `config.py:1026-1033` |
| Re-index after lost vectors | A source whose chunks ChromaDB no longer holds (for example after a restore) is indexed again by the periodic re-sync, even when its content has not changed | automatic | `knowledge_sync_service.py:290-296,621-649`; `backend/app/worker/tasks.py:5287-5319` |
| Sync history and freshness | `GET …/{source_id}/sync-history`, `GET …/{source_id}/freshness`; stale after 24 h (Jira) or 168 h (URL) | project members | `knowledge_sources.py:167,185`; `config.py:1020-1021` |
| Preview evidence | **Preview Evidence**; `POST /api/v1/test-management/cases/rag-retrieve` — no model call, nothing saved | `QA_ENGINEER`+ | `backend/app/routers/rag_generation.py:58-62` |
| Generate | **Test cases → More → Knowledge** (or **AI Generate → From documents**) → **Generate Test Cases**; `POST /api/v1/test-management/cases/rag-generate` — saves every returned case as a Draft | `QA_ENGINEER`+ | `rag_generation.py:110-114` |
| Citations | At most 5 per case (`MAX_CITATIONS_PER_CASE = 5`), only excerpts retrieved for that request; `GET /api/v1/test-management/cases/{case_id}/citations` | | `backend/app/services/rag_generation_service.py:32,360`; `rag_generation.py:362` |
| Stale drafts | When a sync finds the source changed, or a source is archived or deleted (Unreleased), the citations saved from it are marked stale. List and dismiss are API only: `GET /api/v1/test-management/cases/stale`, `POST …/cases/{case_id}/dismiss-stale` | list: members; dismiss: `QA_ENGINEER`+ | `backend/app/services/rag_staleness_service.py`; `rag_generation.py:395-449`; CHANGELOG Unreleased |
| Domain allow-list for URL sources | `GET/PUT /api/v1/knowledge-sources/governance/domain-allowlist` (PUT is ADMIN). By default an empty list admits every public host; `KNOWLEDGE_URL_ALLOWLIST_REQUIRED = False` | | `knowledge_sources.py:247-261`; `config.py:1247-1249` |
| Chunking | target 400 tokens, max 800, overlap 50 | | `config.py:1022-1024` |
| Limits | 100 sources per project; retrieval timeout 30 s; sync timeout 60 s | | `config.py:573,1014,1018` |

**Limit that matters for getting-started content.** While `AI_OFFLINE_MODE` is on (the default), a sync of a
`jira_issue`, `jira_epic`, `confluence_page`, `internal_url` or `external_url` source is skipped with
`reason: "offline_mode"`. Only `uploaded_document` sources (read from the deployment's own object storage) sync
offline — `backend/app/services/knowledge_sync_service.py:48-61,216-235`. Generation itself needs a reachable
language model; without one the request is refused and nothing is saved **(message text from
`user-guide/knowledge-base.md:40`)**.

Ragas needs offline mode off and the `ragas` package, which the standard image does not include; it is installed
from `backend/requirements-ragas.txt` when the image is built with `INSTALL_RAGAS=1`
(`rag_faithfulness_service.py:22-28,109-136`).

---

## 7. AI evaluation and quality

- Where: **Admin → AI → AI evaluation**, route `/settings/ai-eval` (`frontend/src/App.tsx:245`). API prefix
  `/api/v1/ai-eval` (`backend/app/routers/ai_evaluation.py:53`).
- Six tabs per the user guide: `overview`, `datasets`, `gate`, `stack`, `tiers`, `reviewer`
  (`user-guide/ai-features.md:123`).
- Who: QA leads can read; running evaluations and gates, setting baselines and creating datasets need an
  administrator **(doc: `ai-features.md:123`)**.

| Feature | Endpoint | Evidence |
|---|---|---|
| Quality dashboard (human-AI agreement, label health, drift) | `GET /dashboard`, `GET /label-health`, `GET /drift` | `ai_evaluation.py:64,107,579` |
| Datasets: create, build from feedback, delete | `GET/POST /datasets`, `POST /datasets/from-feedback`, `DELETE /datasets/{id}` | `ai_evaluation.py:127-193` |
| Golden datasets (seed) | `POST /golden-datasets/seed` — four built-in sets: classification (12 labelled items), root cause (5), duplicate detection (6), release decision (6); 29 items in total | `ai_evaluation.py:1196`; `backend/app/services/golden_datasets.py:385-410` |
| Evaluation runs and per-item results | `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/items`, `GET /candidate-options` | `ai_evaluation.py:212-525` |
| Pre-release gate (one task type) | `POST /pre-release-gate` | `ai_evaluation.py:802` |
| Agent-stack gate (all four gates for one change) and its history | `POST /agent-stack-release-gate`, `GET /agent-stack-release-gate/runs`, `GET /gates/{checksum}` | `ai_evaluation.py:830,1009,1112` |
| Baselines | `POST/GET /baselines` | `ai_evaluation.py:1127,1161` |
| Tier comparison (small model vs large model) | `POST /tier-comparison`, `GET /tier-comparison/runs` | `ai_evaluation.py:869,1046` |
| Live shadow pairs and labelling | `GET /shadow-pairs`, `POST /shadow-pairs/{id}/label` | `ai_evaluation.py:1263,1312` |
| Reviewer quality history | `POST /reviewer-quality`, `GET /reviewer-quality/runs` | `ai_evaluation.py:940,1076` |
| Decision-report evaluation cycles | `GET/POST /report-cycles`, `GET /report-cycles/readiness` | `ai_evaluation.py:629-668` |

- Two kinds of evaluation run: "legacy label agreement" (scores labels already stored) and "replay" (sends each item
  through a real engine and scores the output). A replay item whose engine fell back, timed out or failed counts as
  an error, not a correct answer **(doc: `ai-features.md:132`; code in `backend/app/services/ai_eval_runner.py`)**.
- Semantic cache: reuses an earlier analysis for a similar failure in the same project when cosine similarity is at
  least `SEMANTIC_SIMILARITY_THRESHOLD = 0.85`; capped at `SEMANTIC_CACHE_MAX_DOCUMENTS = 10000`; exact-match Redis
  cache TTL `AI_ANALYSIS_CACHE_TTL = 3600` seconds — `config.py:712-715`;
  `backend/app/services/semantic_cache.py:189,304-315`. It is internal: there is no user control beyond these
  settings. A human correction evicts the matching entry from both caches. An answer the rules engine gave because
  the model failed is not cached (`backend/app/services/agent.py:767-773`).
- Prompt versions: prompts live in a registry with a manifest; the versions used are stamped on each routing record
  (`backend/app/services/prompt_registry.py`, `prompt_manifest.json`; `analysis_router.py:811-822`). Recorded gate
  manifests are stored as files under `backend/app/services/eval_manifests/` (29 files).
- Ragas: used only for the RAG faithfulness score (section 6). It is not part of the classification evaluation.
- No accuracy, precision or recall figure for any engine is stated in a tracked narrative file (checked
  `README.md`, `architecture/AI_QUALITY.md`, `architecture/AI_EVALUATION.md`, `user-guide/*.md`).

---

## 8. Run summaries by audience and AI text in reports and email

| Feature | What it does | Where | Evidence |
|---|---|---|---|
| Summary stage output | Four layers: 3-sentence executive summary, incident view, evidence pack, action plan; stored in MongoDB `run_summaries` | Run **Analysis** tab; `GET /api/v1/runs/{run_id}/intelligence` | `backend/app/agents/summary_agent.py:1-12`; `backend/app/routers/run_intelligence.py:152` |
| Summary by audience | Three modes: `executive` (default), `developer` (evidence, stack traces, fix recommendations), `manager` (business impact, criticality, mitigation). The developer and manager texts are written on demand by the model, with a deterministic fallback when the model is unavailable. The manager summary quotes the release gate's stored decision instead of stating its own | **API and MCP**: `GET /api/v1/runs/{run_id}/summary?mode=executive|developer|manager`; MCP `get_run_summary(run_id, mode)` | `run_intelligence.py:327-363`; `backend/app/services/summary_renderer.py:1-80`; `mcp/tools/intelligence.py:92-97` |
| Fallback labelling | A fallback summary is built from PostgreSQL data and is not marked AI-generated unless it quotes a model-written root cause | automatic | `run_intelligence.py:353-360` |
| Refresh | `POST /api/v1/runs/{run_id}/intelligence/refresh` | | `run_intelligence.py:400` |
| AI summary email / chat notification | After the pipeline's summary stage, an executive-summary notification is sent for the `AI_ANALYSIS_COMPLETE` event. The text passes the review gate first: when the gate is enforced and the report is unreviewed, the notification says a summary is awaiting review instead of including it | notification settings | `backend/app/services/notification/manager.py:220-290,1660-1755`; `backend/app/services/notification/email_service.py:310-331` |
| Run-report email sections | Per-test root causes and the run's AI summary are optional sections that go through the same gate | | `backend/app/services/notification/run_report.py:15,101` |
| Comparison report | A saved two-run comparison written by the model when reachable, else a deterministic summary | **Runs → Compare**; `POST /api/v1/runs/compare/report` | `backend/app/agents/run_compare_agent.py:1-21`; `user-guide/ai-features.md:178-182` |
| PR / MR comment labels | When a QA lead accepts a run's AI report, the existing TestLookup comment on the pull or merge request is edited to show the labels as reviewed | automatic | `user-guide/ai-features.md:161-168` **(doc only)** |

Caveat: the web app's run page does not call the `developer` or `manager` modes. The hook `useRunModeSummary` exists
(`frontend/src/hooks/useRunIntelligence.ts:55,100`) but no page imports it (only a test file references it). Treat
"summaries by audience" as an API and MCP feature unless a later session finds a UI entry point.

---

## 9. Step by step: one failed test, from upload to a stored, reviewable analysis

Real stage names, suitable as the basis for a diagram.

1. **Upload.** CI or a user sends a report (`POST /api/v1/ingest/file`, the CLI `testlookup upload file …`, or an
   SDK). `run_ai` defaults to `true` (`backend/app/routers/ingest.py:533`).
2. **Parse and store.** A worker parses the report and writes the run and each test result to PostgreSQL.
3. **Finalize and stage.** `finalize_run` stages downstream work in an outbox and activates it when finalization
   commits (`backend/app/services/ingestion_pipeline.py:739-779,1091-1119`). A relay task publishes the staged
   pipeline (`relay_pipeline_event_outbox`, `worker/tasks.py:3342`).
4. **Plan.** The planner builds a plan for workflow type `offline`, freezes the analysis mode, confidence threshold,
   timeout and feature flags for this run, and gives each stage a budget (`agent_planner.py:751-1010`;
   `workflow.py:251,339`).
5. **`ingestion` stage.** Confirms the run is stored and collects the IDs of failed and broken tests
   (`agents/ingestion_agent.py`). An all-green run skips steps 6–9.
6. **`anomaly_detection` and `root_cause_analysis` run in parallel** (`workflow.py:1380-1388`).
7. **Inside `root_cause_analysis`, for our failed test** (`agents/analysis_agent.py:903-1020`):
   a. If a human **correction** exists for this test's fingerprint in this project, apply it and stop
      (`mode_used: human_corrected`, confidence 95).
   b. Else if a project **classification hint** matches, apply it and stop (`mode_used: hint`).
   c. Else dispatch by the frozen mode:
      - `rules` → rules engine.
      - `ml` → ML classifier, falling back to rules if unavailable.
      - `llm` (or `auto` resolved to LLM) → exact cache → semantic cache → fast classifier → ReAct agent with up to
        6 tools and 6 iterations; on any model failure, the rules engine.
   d. Attach evidence, the routing record and prompt versions.
   e. **Confidence gate:** compare the final confidence with the frozen threshold; set `requires_human_review`.
8. **Store.** Write the `ai_analysis` row (category, confidence, summary, evidence, tools used, provider and model,
   `requires_human_review`, `routing_metadata`), a new `ai_analysis_versions` row, and the audit trail in MongoDB.
9. **`summary` stage.** Writes the run-level report from the anomaly and root-cause outputs.
10. **`triage` stage (conditional).** Runs only if at least one analysis clears the gate. For a qualifying,
    non-flaky failure it records an internal open defect (deduplicated per test); a Jira ticket, when Jira is
    configured and offline mode is off, is held as `pending_review`.
11. **Verify and finish.** The pipeline is checked against its plan. Because it produced a report, it waits as
    `pending_review` in **Inbox › Approvals**.
12. **Human review.** A QA engineer opens the failed test, reads the evidence, and **Confirms** or **Corrects** the
    category. A QA lead accepts or rejects the run's AI report.
13. **Reuse.** The correction becomes a training label for the ML classifier (nightly at 03:10 UTC or **Train now**),
    evicts the matching semantic-cache entry, and is applied directly the next time this test fails (step 7a).

Optional branch: **Deep investigation** (`POST /api/v1/deep-investigate/{run_id}`) runs the 20-stage `deep`
workflow, adding clustering, the specialists, flaky and test-health checks, the release-risk score and a verified
decision report.

---

## 10. Doc/code disagreements and things not to claim

### Disagreements found

At commit `ff9f251` this list had ten open items. At `efda6699e` only item 7 is still open. The others are kept
because the code facts in them still matter for launch content; each says what changed.

1. **Knowledge sources and offline mode (resolved in the guide).** Code skips the sync of **five** of the six
   source types while `AI_OFFLINE_MODE` is on: Jira issue, Jira epic, Confluence page, internal URL and external
   URL (`backend/app/services/knowledge_sync_service.py:56-61,221-234`). Under default settings only
   `uploaded_document` sources can sync. `user-guide/knowledge-base.md:17` now says the same; it used to name URL
   sources only. Launch content must say this plainly.
2. **"Exactly one stage changes state" (resolved in the guides).** The standard pipeline's `triage` stage
   (permission `propose_action`) inserts an internal open defect row for qualifying failures
   (`backend/app/agents/triage_agent.py:345-357`), and holds the Jira ticket for approval.
   `frontend/src/content/guide/ai-agents.md:5` and `README.md:191` now say that two stages write records; they used
   to name `defect_commander` alone. Safe wording: "no stage changes your tests or files a Jira ticket without
   approval; the triage stage records internal defects for high-confidence failures; automatic cluster-to-defect
   promotion (`defect_commander`) is off by default".
3. **Fixer "starts in shadow mode" (resolved in the README).** In code the Fixer starts **disabled** (mode
   `shadow`) and can never use `act` (`backend/app/services/agent_config_service.py:422-423,457-470`).
   `README.md:193` now says the Fixer is off until a QA lead turns it on and has no mode beyond suggest.
   `user-guide/administration.md:380` says the same.
4. **MCP cookbook and browser approval (resolved in the cookbook).** `approve_quarantine`,
   `correct_classification`, `assign_failure`, `release_quarantine`, `promote_ready_quarantines`,
   `set_transition_policy`, `record_fix_outcome` and the other tools in section 5.3 each need the browser approval
   with a fresh MFA code first (`backend/app/services/mcp_write_approval_service.py:76-168`).
   `user-guide/agent-cookbook.md:80` now lists them and its recipes include the approval step; they used to show
   direct calls. Any recipe in launch content must include the approval step.
5. **Fixer config endpoints (resolved in the guide).** `GET/PUT /api/v1/projects/{project_id}/fixer/config` are
   marked `deprecated=True` (`backend/app/routers/fixer.py:167,178`), as are the `/agent-policies` routes
   (`backend/app/routers/agent_investigations.py:337,352`). The current route is
   `/api/v1/projects/{project_id}/agent-configs/{agent_id}`. `user-guide/fixer.md:26` now says the old route is
   deprecated and read-only and names the current one.
6. **Role for "Analyse Root Cause" (resolved in the guide).** The endpoints `POST /api/v1/analyze` and
   `GET /api/v1/analyze/{test_case_id}` need `QA_ENGINEER` (`backend/app/routers/analyze.py:179,311`).
   `frontend/src/content/guide/workflows.md:18-22` ("Investigate a failed test") still names `TESTER` or higher for
   the recipe, and now adds that the root-cause analysis needs `QA_ENGINEER` or higher.
7. **Summaries by audience (still open).** The Unreleased CHANGELOG and the API describe "run summaries by
   audience". The web app does not use the `developer` or `manager` modes (section 8). Do not show them as a UI
   feature.
8. **`config.py` comments on AIQ flags (resolved in code).** The comment on `AIQ_GAP_REFINEMENT_ENABLED`
   (`config.py:636`) now says the value is read once by migration 0209 and that the seeded `aiq_gap_refinement`
   flag (on) decides. It used to say "default off". The docs (`feature-flags.md:114`) agree.
9. **Stale docstring in the ReAct agent (resolved in code).** The docstring of `run_triage_agent`
   (`backend/app/services/agent.py:272`) no longer gives a "~50ms" figure for the fast classifier.
   `docs/pipelines/ai.md:41` says no per-test latency promise is supported. Do not quote a latency.
10. **Module docstring of `llm_factory.py` (resolved in code).** The docstring (`:2-5`) now names the four local
    and the four hosted providers of section 2.1. It used to name only "Ollama (offline), OpenAI, Gemini".

### Things not to claim

- **No accuracy figures.** No tracked narrative file states a measured accuracy, precision or recall for the rules
  engine, the ML classifier or any model. `0.80` is a deployment threshold for a newly trained ML model on that
  install's own held-out samples, not a product accuracy claim. Rule confidences are engineering estimates.
- **No "Azure OpenAI" and no generic "any OpenAI-compatible endpoint" provider.** The list is exactly `ollama`,
  `lmstudio`, `localai`, `vllm`, `openai`, `gemini`, `anthropic`, `openrouter`.
- **Not "LLM by default".** A default `make dev` stack starts without Ollama and ChromaDB. The model tier needs
  `make dev-llm` (or `TL_PROFILE=local-llm`) or a configured provider. Rules always work; ML needs 200 labelled
  samples.
- **Not "the AI is confident, so it is right".** The confidence gate is a policy threshold.
- **Do not say rules-engine verdicts are auto-accepted.** With the default threshold of 80, keyword-pattern rule
  verdicts (55–75) are all marked as needing review.
- **Do not say agents fix or change tests.** The Fixer only opens a draft pull request for a validated patch in
  Suggest mode, is disabled by default, and never merges. Quarantine in TestLookup is a record, not a change to
  the suite.
- **Do not say a network MCP client can use an API key or an agent identity by default.** On stdio an API key
  (an agent's key included) works through `TESTLOOKUP_API_KEY`. Over the network a key is accepted only when the
  operator sets `TESTLOOKUP_MCP_API_KEY_AUTH=true`, which is off by default (`mcp/config.py:76-79`,
  `mcp/client.py:341-360`). OAuth sign-in for assistants is also off by default (section 5.2).
- **Do not say MCP can file Jira tickets.** `preview_defect` is a hand-off to a person.
- **Do not say knowledge sources can be added or uploaded in the UI.** Registration is API only and there is no
  upload route.
- **Do not present knowledge-grounded generation, the faithfulness gate, per-cluster child investigations,
  `defect_commander`, fine-tuning, Ragas, OAuth sign-in for assistants or API-key sign-in to the network MCP
  server as on by default.** All are off by default.
- **Do not present Ask AI as available in every mode.** It needs Auto or LLM mode and a reachable model.
- **Do not promise bit-for-bit reproducible AI output.** Plans, prompts and thresholds are frozen and checksummed
  per run; model output is not deterministic (`docs/pipelines/ai.md`, "Determinism and evaluation").
- **Flag defaults differ between a new install and an upgraded one** for `llm_cost_budget`, `contract_validation`,
  `log_intelligence`, `regression_watchman` and `change_ownership`. Getting-started content should describe the
  new-install state and say so.

### Items I did not verify line by line (mark as doc-sourced if used)

- UI button labels and card names on `/settings/ai`, `/settings/ai-eval`, `/agents`, `/chat` beyond the routes
  (taken from `user-guide/ai-features.md` and `frontend/src/content/guide/*.md`; only "Analysis Engine" and the
  knowledge-picker empty state were matched in component source).
- AI-history retention numbers (20 per run and kind, 10 per test result).
- The approval rules of the three Investigator Act action types (the type names are from code, section 3.6).
- The Fixer runner types and the Fixer's sandbox and pull-request behaviour (`user-guide/fixer.md`).
- Line numbers cited in `user-guide/*.md`, `README.md` and `docs/operations/feature-flags.md` were re-located on
  30 December 2026; the statements taken from those files are still doc-sourced.
- Embedding re-build behaviour (slices of up to 8 minutes, previous generation dropped after 10 minutes).
- LLM cost budget page columns and the overage projection.
- Role requirements stated only in the guides for the AI evaluation tabs.
