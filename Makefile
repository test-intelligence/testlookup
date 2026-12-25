# ============================================================
# TestLookup — Developer Makefile
# ============================================================
.PHONY: help lock-python dev dev-llm dev-setup dev-lite dev-lite-stop dev-logs dev-logs-seed stop restart clean clean-scratch backup restore preflight upgrade verify-ops-scripts migrate migrate-create migrate-down migrate-status pull-llm pull-llm-large list-llm test-backend test-backend-cov test-frontend test-e2e test-agent lint format type-check build build-push offline-bundle offline-bundle-plan images-check images-check-test logs shell-backend shell-db simulate-upload seed-data seed-data-reset quickstart demo smoke setup-minio build-java-sdk build-java-sdk-docker mcp-install mcp-start mcp-sse mcp-sse-docker k8s-deploy-dev k8s-deploy-staging k8s-deploy-prod k8s-deploy-openshift k8s-deploy-openshift-artifactory k8s-deploy-openshift-artifactory-update k8s-migrate k8s-mirror-images-openshift k8s-status k8s-rollout-async k8s-rollout-async-dev k8s-rollout-async-staging k8s-rollout-async-prod k8s-status-async k8s-status-openshift k8s-scale-worker

# Force bash for recipe shells. On Windows, GNU make defaults to cmd.exe which
# breaks bash builtins like `until`/`for f in glob`. Git Bash provides bash at
# /usr/bin/bash; on Linux/macOS it's at /bin/bash — both resolve via PATH.
SHELL := bash

# Overridable so a machine without the Docker CLI is not locked out of every
# target. Podman hosts export DOCKER_COMPOSE="podman compose" once instead of
# passing it per invocation; `?=` means the environment wins, a plain `=` would
# not. Failure mode this fixes: `make <target>` dies with
# "process_begin: CreateProcess(NULL, docker compose ...) failed" / e=2.
DOCKER_COMPOSE ?= docker compose
BACKEND_CONTAINER = testlookup_backend
OLLAMA_CONTAINER = ollama
OLLAMA_SLM_MODEL ?= qwen2.5:7b-instruct
OLLAMA_LLM_MODEL ?= qwen2.5:14b-instruct-q5_K_M
OLLAMA_EMBEDDING_MODEL ?= nomic-embed-text:v1.5
K8S_NAMESPACE ?= testlookup

# PostgreSQL defaults (overridable via environment — used by shell-db target)
POSTGRES_USER ?= testlookup_user
POSTGRES_DB   ?= testlookup

# Cross-platform copy command (.env bootstrap)
ifeq ($(OS),Windows_NT)
  CP_CMD = copy .env.example .env
else
  CP_CMD = cp .env.example .env
endif

help: ## Show this help message
	@echo "TestLookup — Development Commands"
	@echo "======================================"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# ── Development ─────────────────────────────────────────────

# File target: bootstrap .env only when it does not exist. Make skips this rule
# if the file already exists. gen-dev-env.sh copies .env.example AND fills every
# required secret with a random value (keeping DATABASE_URL / MONGO_URI in sync)
# so `make dev` / `make demo` start on the first try with zero manual editing.
# Falls back to a plain copy if bash is unavailable (then edit secrets by hand).
.env:
	@bash scripts/gen-dev-env.sh || ($(CP_CMD) && echo "bash not found — copied .env.example; edit the secrets by hand before starting.")

dev: .env ## Start core stack without local LLM (Ollama/ChromaDB excluded)
	$(DOCKER_COMPOSE) up -d --build
	@echo ""
	@echo "Stack started (no local LLM — AI falls back to rules/ML engine)."
	@echo "  Dashboard  -> http://localhost:3000"
	@echo "  API Docs   -> http://localhost:8000/api-docs"
	@echo "  S3 (API)   -> http://localhost:9000  (MINIO_ACCESS_KEY / MINIO_SECRET_KEY from .env)"
	@echo "  Flower     -> http://localhost:5555"
	@echo ""
	@echo "  To enable Ollama + ChromaDB: run 'make dev-llm' instead."
	@echo "  Seed data runs automatically via the seed-init container."
	@echo "  Use the Quick Login buttons at http://localhost:3000 (no password required in dev)."
	@echo "  Run 'make dev-logs-seed' to watch seed progress."

dev-llm: .env ## Start full stack and pull the pinned local SLM/LLM pair
	$(DOCKER_COMPOSE) --profile local-llm up -d --build
	$(MAKE) pull-llm
	@echo ""
	@echo "Stack started with local LLM enabled."
	@echo "  Dashboard  -> http://localhost:3000"
	@echo "  API Docs   -> http://localhost:8000/api-docs"
	@echo "  Ollama     -> http://localhost:11434"
	@echo "  ChromaDB   -> http://localhost:8001"
	@echo ""
	@echo "  SLM         -> $(OLLAMA_SLM_MODEL)"
	@echo "  LLM         -> $(OLLAMA_LLM_MODEL)"
	@echo "  Seed data runs automatically via the seed-init container."

dev-setup: .env ## First-time full setup with local LLM and pinned model pair
	$(MAKE) dev-llm
	@echo ""
	@echo "Setup complete. Open http://localhost:3000 and use the Quick Login buttons (no password required in dev)."

dev-lite: .env ## Start minimal stack (no Ollama/ChromaDB) — for low-resource machines
	docker compose -f docker-compose.dev-lite.yml up -d --build
	@echo "Lite stack started. Dashboard: http://localhost:3000 | API: http://localhost:8000/api-docs"

dev-lite-stop: ## Stop lite stack
	docker compose -f docker-compose.dev-lite.yml down

dev-logs: ## Tail logs for all services
	$(DOCKER_COMPOSE) logs -f

dev-logs-seed: ## Tail seed-init container output (useful on first run)
	$(DOCKER_COMPOSE) logs -f seed-init

stop: ## Stop all services (including local-llm profile if running)
	$(DOCKER_COMPOSE) --profile local-llm down

restart: ## Restart all services
	$(DOCKER_COMPOSE) --profile local-llm restart

clean: ## Stop services and remove volumes (WARNING: deletes all data)
	@echo "This will PERMANENTLY delete all PostgreSQL/MongoDB/Redis/MinIO/Chroma data."
	@echo "Set CONFIRM=yes to proceed (e.g. 'make clean CONFIRM=yes')."
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "Aborted — no changes made."; \
		exit 1; \
	fi
	$(DOCKER_COMPOSE) --profile local-llm down -v --remove-orphans
	@echo "All volumes removed."

# Unlike `clean` above, this deletes nothing that is not regenerated by the
# next test run, so it does not gate on CONFIRM. Run it before a reference K3s install
# deploy: require_clean_build_inputs in k3ssetup/deploy-k3s.sh refuses
# to build while ignored build inputs exist under backend/frontend/mcp/client.
clean-scratch: ## Remove pytest basetemp roots and tool caches (DRY_RUN=1 to list only)
	@DRY_RUN="$(DRY_RUN)" bash scripts/clean_scratch.sh

# ── Ops: backup / restore / upgrade ──────────────────────────
# One-command day-2 operations (see user-guide/administration.md).
# Scripts run everything through `docker compose exec/run` — the host needs
# only docker + bash (Git Bash on Windows; `make` already forces SHELL=bash).

backup: ## Backup postgres+mongo+minio → ./backups/testlookup-backup-<UTC>.tar.gz (QUIESCE=1 stops app first)
	@QUIESCE="$(QUIESCE)" BACKUP_DIR="$(BACKUP_DIR)" bash scripts/ops/backup.sh

restore: ## Restore a backup (make restore FILE=backups/<name>.tar.gz [FORCE=1] [CONFIRM=yes])
	@FORCE="$(FORCE)" CONFIRM="$(CONFIRM)" bash scripts/ops/restore.sh "$(FILE)"

preflight: ## Pre-upgrade checks: image tags, pending migrations, disk headroom (TAG=vX.Y.Z)
	@TAG="$(TAG)" bash scripts/ops/preflight.sh

upgrade: ## One-step upgrade: pull/build, migrate, restart in order, verify health (TAG=vX.Y.Z)
	@TAG="$(TAG)" bash scripts/ops/upgrade.sh

verify-ops-scripts: ## Lint + unit-test the backup/restore/upgrade scripts (no stack needed)
	@bash scripts/ops/verify_backup_scripts.sh

# ── Database ─────────────────────────────────────────────────

migrate: ## Run pending Alembic migrations
	$(DOCKER_COMPOSE) exec backend alembic upgrade head

migrate-create: ## Create a new migration (usage: make migrate-create MSG="add_test_runs")
	$(DOCKER_COMPOSE) exec backend alembic revision --autogenerate -m "$(MSG)"

migrate-down: ## Rollback last migration
	$(DOCKER_COMPOSE) exec backend alembic downgrade -1

migrate-status: ## Show migration status
	$(DOCKER_COMPOSE) exec backend alembic current

# ── AI / LLM ─────────────────────────────────────────────────
# These targets require Ollama to be running.
# Start it first with: make dev-llm

pull-llm: ## Pull pinned SLM, LLM, and embedding models (requires Ollama)
	@$(DOCKER_COMPOSE) --profile local-llm ps --services --filter status=running | grep -q "^ollama$$" || \
	  (echo "ERROR: Ollama is not running. Start it first with: make dev-llm" && exit 1)
	@attempt=0; until $(DOCKER_COMPOSE) --profile local-llm exec -T $(OLLAMA_CONTAINER) ollama list >/dev/null 2>&1; do \
	  attempt=$$((attempt + 1)); \
	  if [ "$$attempt" -ge 60 ]; then echo "ERROR: Ollama did not become ready within 120 seconds."; exit 1; fi; \
	  sleep 2; \
	done
	$(DOCKER_COMPOSE) --profile local-llm exec -T $(OLLAMA_CONTAINER) ollama pull $(OLLAMA_SLM_MODEL)
	$(DOCKER_COMPOSE) --profile local-llm exec -T $(OLLAMA_CONTAINER) ollama pull $(OLLAMA_LLM_MODEL)
	$(DOCKER_COMPOSE) --profile local-llm exec -T $(OLLAMA_CONTAINER) ollama pull $(OLLAMA_EMBEDDING_MODEL)
	@echo "Pinned SLM/LLM pair and embedding model downloaded."

pull-llm-large: ## Pull the 32B model (Apache-2.0, ~20 GB; needs 32GB+ RAM or a 24GB GPU) (requires: make dev-llm)
	@$(DOCKER_COMPOSE) --profile local-llm ps --services --filter status=running | grep -q "^ollama$$" || \
	  (echo "ERROR: Ollama is not running. Start it first with: make dev-llm" && exit 1)
	$(DOCKER_COMPOSE) --profile local-llm exec $(OLLAMA_CONTAINER) ollama pull qwen2.5:32b-instruct
	@echo "Pulled qwen2.5:32b-instruct. Use it with LLM_MODEL=qwen2.5:32b-instruct."
	@echo "Other model families have their own licences (e.g. Llama: Llama Community License; DeepSeek: DeepSeek License) — review before use."

list-llm: ## List downloaded LLM models (requires: make dev-llm)
	$(DOCKER_COMPOSE) --profile local-llm exec $(OLLAMA_CONTAINER) ollama list

# ── Testing ───────────────────────────────────────────────────

test-backend: ## Run backend test suite (pytest)
	$(DOCKER_COMPOSE) exec backend pytest tests/ -v --tb=short

test-backend-cov: ## Run backend tests with coverage report
	$(DOCKER_COMPOSE) exec backend pytest tests/ -v --cov=app --cov-report=html --cov-report=term

test-frontend: ## Run frontend test suite (Vitest)
	$(DOCKER_COMPOSE) exec frontend npm run test

test-e2e: ## Run end-to-end tests (Playwright)
	$(DOCKER_COMPOSE) exec frontend npm run test:e2e

test-agent: ## Run AI agent unit tests with mocked tools
	$(DOCKER_COMPOSE) exec backend pytest tests/test_agent.py -v

# ── Code Quality ─────────────────────────────────────────────

lint: ## Lint all code (ruff + eslint)
	$(DOCKER_COMPOSE) exec backend ruff check app/ tests/
	$(DOCKER_COMPOSE) exec frontend npm run lint

.PHONY: e2e-release
ENV ?= ephemeral
TIER ?= smoke
E2E_PYTHON ?= python
E2E_OUT ?= release-results
e2e-release: ## Run the candidate release suite (Podman by default)
	$(E2E_PYTHON) e2e-runner/launch.py --env "$(ENV)" --tier "$(TIER)" --manifest "$(TL_MANIFEST)" --out "$(E2E_OUT)"

format: ## Auto-format all code (ruff + prettier)
	$(DOCKER_COMPOSE) exec backend ruff format app/ tests/
	$(DOCKER_COMPOSE) exec frontend npm run format

type-check: ## Run type checking (mypy + tsc)
	$(DOCKER_COMPOSE) exec backend mypy app/
	$(DOCKER_COMPOSE) exec frontend npm run type-check

quality-gate: ## Run cross-cutting invariant guards (backend / frontend / database / agents)
	python scripts/quality_gate.py

quality-gate-list: ## List every quality-gate guard with a one-line description
	python scripts/quality_gate.py --list

push-check: ## Run everything CI runs, before pushing (see scripts/push_check.py)
	python scripts/push_check.py

push-check-quick: ## Same, minus the slow suites — weaker, does NOT predict CI
	python scripts/push_check.py --quick

push-check-list: ## List the checks push-check runs
	python scripts/push_check.py --list

install-hooks: ## Run push-check automatically on every git push
	git config core.hooksPath .githooks
	@echo "core.hooksPath -> .githooks (bypass once with: SKIP_PUSH_CHECK=1 git push)"

uninstall-hooks: ## Stop running push-check on git push
	git config --unset core.hooksPath || true
	@echo "core.hooksPath cleared"

quality-gate-update-baseline: ## Re-snapshot the ratchet baseline (review the diff before commit)
	python scripts/quality_gate.py --update-baseline

quality-gate-test: ## Run the unit tests for the quality-gate script itself
	cd scripts && python -m pytest test_quality_gate.py -v

# The backend and MCP images install requirements-lock.txt with
# --require-hashes: every package, transitive ones included, at one version
# with its sha256. requirements.txt stays the file you edit. After changing it,
# run this (needs uv) and commit both. An existing pin stays put unless the
# input changed; UPGRADE="--upgrade-package <name>" moves one on purpose.
LOCK_PYTHON = uv pip compile requirements.txt --universal --python-version 3.14 --generate-hashes --quiet --custom-compile-command "make lock-python" -o requirements-lock.txt $(UPGRADE)
# Every other `pip install` in CI and the Dockerfiles reads a hashed lock too
# (OpenSSF Scorecard Pinned-Dependencies; scripts/test_ci_security.py fails an
# unhashed one): the optional Ragas extra, the CLI's extra package for the
# backend tests (pinned to the backend lock's versions), the release runner
# image, and the test tools of the guard-test and SDK jobs.
UV_LOCK = uv pip compile --universal --generate-hashes --quiet --custom-compile-command "make lock-python" $(UPGRADE)

lock-python: ## Re-lock every hashed requirements lock (backend, mcp, e2e-runner, scripts) (needs uv)
	cd backend && $(LOCK_PYTHON)
	cd backend && $(UV_LOCK) --python-version 3.14 requirements-ragas.txt -o requirements-ragas-lock.txt
	cd backend && $(UV_LOCK) --python-version 3.14 ../cli/pyproject.toml -c requirements-lock.txt -o requirements-cli-test.txt
	cd mcp && $(LOCK_PYTHON)
	cd e2e-runner && $(UV_LOCK) --python-version 3.12 requirements.txt ../mcp/requirements.txt ../cli/pyproject.toml -o requirements-lock.txt
	cd scripts && $(UV_LOCK) --python-version 3.12 requirements-ci.in -o requirements-ci.txt
	cd scripts && $(UV_LOCK) --python-version 3.11 requirements-sdk-test.in ../client/pyproject.toml ../cli/pyproject.toml -o requirements-sdk-test.txt
	cd scripts && $(UV_LOCK) --python-version 3.11 requirements-build.in -c requirements-sdk-test.txt -c ../e2e-runner/requirements-lock.txt -o requirements-build.txt

# ── Build ─────────────────────────────────────────────────────

# Local builds carry the published image names with a tag CI never pushes, so
# `TESTLOOKUP_VERSION=local docker compose -f docker-compose.release.yml up`
# runs them. They used to be testlookup/<image>:latest, a Docker Hub short
# name: a `docker pull` or `compose pull` could replace them with someone
# else's image of that name.
LOCAL_IMAGE_PREFIX ?= ghcr.io/test-intelligence/testlookup
LOCAL_IMAGE_TAG ?= local

build: ## Build production Docker images (backend + frontend + mcp), tagged ghcr.io/...:local
	docker build -t $(LOCAL_IMAGE_PREFIX)/backend:$(LOCAL_IMAGE_TAG) --target production ./backend
	docker build -t $(LOCAL_IMAGE_PREFIX)/frontend:$(LOCAL_IMAGE_TAG) --target production ./frontend
	# The MCP server is a first-class deployed image (docker-compose.release.yml,
	# k8s/base/mcp-deployment.yaml, release.yml all ship it). Omitting it here
	# produced an incomplete image set — and an incomplete offline bundle.
	docker build -t $(LOCAL_IMAGE_PREFIX)/mcp:$(LOCAL_IMAGE_TAG) ./mcp
	@echo "Production images built: $(LOCAL_IMAGE_PREFIX)/{backend,frontend,mcp}:$(LOCAL_IMAGE_TAG)"

build-push: ## Build and push images to registry (set REGISTRY env var)
	docker build -t $(REGISTRY)/testlookup/backend:$(VERSION) --target production ./backend
	docker build -t $(REGISTRY)/testlookup/frontend:$(VERSION) --target production ./frontend
	docker build -t $(REGISTRY)/testlookup/mcp:$(VERSION) ./mcp
	docker push $(REGISTRY)/testlookup/backend:$(VERSION)
	docker push $(REGISTRY)/testlookup/frontend:$(VERSION)
	docker push $(REGISTRY)/testlookup/mcp:$(VERSION)

# ── Air-gapped packaging (US-13.1) ───────────────────────────────────────────
# deploy/images.manifest.txt is the single source of truth for every image;
# the bundle, the drift guard and the OpenShift mirror scripts all derive
# from it. Full procedure: user-guide/air-gapped-install.md

offline-bundle: ## Build the air-gapped install bundle -> dist/testlookup-offline-<version>.tar.gz (flags via ARGS)
	$(BASH_CMD) scripts/release/offline-bundle.sh $(ARGS)

offline-bundle-plan: ## Show what the offline bundle would contain (builds/pulls nothing)
	$(BASH_CMD) scripts/release/offline-bundle.sh --dry-run $(ARGS)

images-check: ## Assert compose + k8s + openshift overlay + mirror scripts match deploy/images.manifest.txt
	python scripts/release/check_image_drift.py

images-check-test: ## Run the regression tests for the image drift guard
	python -m pytest scripts/release/test_image_drift.py -v

# ── Kubernetes ────────────────────────────────────────────────

k8s-deploy-dev: ## Deploy to dev Kubernetes cluster
	@had_backend=0; image="$$(kubectl apply -k k8s/overlays/dev --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"; \
	if kubectl -n testlookup-dev get deployment testlookup-backend >/dev/null 2>&1; then had_backend=1; bash scripts/run-k8s-migrations.sh testlookup-dev "$$image"; fi; \
	bash scripts/prepare-live-fanout-cutover.sh testlookup-dev; kubectl apply -k k8s/overlays/dev; \
	if [ "$$had_backend" -eq 0 ]; then bash scripts/run-k8s-migrations.sh testlookup-dev "$$image"; fi

k8s-deploy-staging: ## Deploy to staging Kubernetes cluster
	@had_backend=0; image="$$(kubectl apply -k k8s/overlays/staging --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"; \
	if kubectl -n testlookup-staging get deployment testlookup-backend >/dev/null 2>&1; then had_backend=1; bash scripts/run-k8s-migrations.sh testlookup-staging "$$image"; fi; \
	bash scripts/prepare-live-fanout-cutover.sh testlookup-staging; kubectl apply -k k8s/overlays/staging; \
	if [ "$$had_backend" -eq 0 ]; then bash scripts/run-k8s-migrations.sh testlookup-staging "$$image"; fi

k8s-deploy-prod: ## Deploy to prod Kubernetes cluster
	@had_backend=0; image="$$(kubectl apply -k k8s/overlays/prod --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"; \
	if kubectl -n testlookup get deployment testlookup-backend >/dev/null 2>&1; then had_backend=1; bash scripts/run-k8s-migrations.sh testlookup "$$image"; fi; \
	bash scripts/prepare-live-fanout-cutover.sh testlookup; kubectl apply -k k8s/overlays/prod; \
	if [ "$$had_backend" -eq 0 ]; then bash scripts/run-k8s-migrations.sh testlookup "$$image"; fi

k8s-deploy-openshift: ## Deploy to openshift Kubernetes cluster
	@had_backend=0; image="$$(kubectl apply -k k8s/overlays/openshift --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"; \
	if kubectl -n testlookup get deployment testlookup-backend >/dev/null 2>&1; then had_backend=1; bash scripts/run-k8s-migrations.sh testlookup "$$image"; fi; \
	bash scripts/prepare-live-fanout-cutover.sh testlookup; kubectl apply -k k8s/overlays/openshift; \
	if [ "$$had_backend" -eq 0 ]; then bash scripts/run-k8s-migrations.sh testlookup "$$image"; fi

k8s-migrate: ## Run Alembic before rollout (set IMAGE or K8S_OVERLAY)
	@image="$(IMAGE)"; 	if [ -z "$$image" ] && [ -n "$(K8S_OVERLAY)" ]; then 	  image="$$(kubectl apply -k "$(K8S_OVERLAY)" --dry-run=client --validate=false -o json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(next(x["spec"]["template"]["spec"]["containers"][0]["image"] for x in d["items"] if x["kind"]=="Deployment" and x["metadata"]["name"]=="testlookup-backend"))')"; 	fi; 	test -n "$$image" || { echo "ERROR: set IMAGE or K8S_OVERLAY" >&2; exit 1; }; 	bash scripts/run-k8s-migrations.sh "$(K8S_NAMESPACE)" "$$image"



ifeq ($(OS),Windows_NT)
  BASH_CMD := "C:/Program Files/Git/bin/bash.exe"
else
  BASH_CMD := bash
endif

k8s-bootstrap-k3s: ## Bootstrap a K3s cluster over SSH (nodes from your site config, TESTLOOKUP_K3S_ENV; cluster only, no app)
	$(BASH_CMD) k3ssetup/bootstrap-k3s.sh $(ARGS)

k8s-oneclick-k3s: ## One-click: bootstrap K3s + deploy TestLookup (K3S_NODE<n>_PASS env or interactive)
	$(BASH_CMD) k3ssetup/bootstrap-k3s.sh --deploy $(ARGS)

k8s-teardown-k3s: ## Uninstall K3s from every node in your site config
	$(BASH_CMD) k3ssetup/bootstrap-k3s.sh --teardown $(ARGS)

k8s-deploy-k3s: ## Deploy to a K3s cluster, single node or more (docs/operations/deploy-k3s.md; flags via ARGS, e.g. ARGS="--skip-registry")
	$(BASH_CMD) k3ssetup/deploy-k3s.sh $(ARGS)

k8s-deploy-k3s-update: ## Rebuild images and redeploy to the K3s cluster (skip registry + models)
	$(BASH_CMD) k3ssetup/deploy-k3s.sh --skip-registry --skip-models $(ARGS)

k8s-deploy-openshift-artifactory: ## Air-gapped OpenShift deploy over HTTPS, all images from one Artifactory (config: openshiftsetup/artifactory.env; flags via ARGS)
	$(BASH_CMD) openshiftsetup/deploy-openshift-artifactory.sh $(ARGS)

k8s-deploy-openshift-artifactory-update: ## Redeploy with --skip-mirror; verified releases still authenticate and check every destination digest
	$(BASH_CMD) openshiftsetup/deploy-openshift-artifactory.sh --skip-mirror $(ARGS)

k8s-mirror-images-openshift: ## Pre-seed signed third-party digests (ARGS="--manifest ... --provenance ...")
	$(BASH_CMD) openshiftsetup/mirror-images.sh $(ARGS)

k8s-status: ## Show Kubernetes deployment status
	kubectl get pods,svc,ing -n testlookup

k8s-rollout-async: ## Wait for all queue-specific worker deployments to finish rolling out
	kubectl rollout status deployment/testlookup-worker-critical  -n $(K8S_NAMESPACE) --timeout=180s
	kubectl rollout status deployment/testlookup-worker-ingestion -n $(K8S_NAMESPACE) --timeout=180s
	kubectl rollout status deployment/testlookup-worker-ai        -n $(K8S_NAMESPACE) --timeout=180s
	kubectl rollout status deployment/testlookup-worker-default   -n $(K8S_NAMESPACE) --timeout=120s
	kubectl rollout status deployment/testlookup-beat             -n $(K8S_NAMESPACE) --timeout=120s

k8s-rollout-async-dev: ## Wait for async rollout in dev namespace
	$(MAKE) k8s-rollout-async K8S_NAMESPACE=testlookup-dev

k8s-rollout-async-staging: ## Wait for async rollout in staging namespace
	$(MAKE) k8s-rollout-async K8S_NAMESPACE=testlookup-staging

k8s-rollout-async-prod: ## Wait for async rollout in prod namespace
	$(MAKE) k8s-rollout-async K8S_NAMESPACE=testlookup

k8s-status-async: ## Show all queue-specific worker deployments and HPAs in a namespace
	kubectl get deployment \
	  testlookup-worker-critical testlookup-worker-ingestion \
	  testlookup-worker-ai testlookup-worker-default testlookup-beat \
	  -n $(K8S_NAMESPACE)
	kubectl get hpa -n $(K8S_NAMESPACE)

k8s-scale-worker: ## Manually scale a specific worker queue (QUEUE=ai REPLICAS=3)
	kubectl scale deployment/testlookup-worker-$(QUEUE) --replicas=$(REPLICAS) -n $(K8S_NAMESPACE)

k8s-status-openshift: ## Show OpenShift routes (if Route API is enabled)
	kubectl get route -n $(K8S_NAMESPACE)

# ── Utilities ─────────────────────────────────────────────────

logs: ## Tail backend logs
	$(DOCKER_COMPOSE) logs -f backend worker

shell-backend: ## Open a shell in the backend container
	$(DOCKER_COMPOSE) exec backend bash

shell-db: ## Open psql in the postgres container
	$(DOCKER_COMPOSE) exec postgres psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)

create-admin: ## Create initial admin user (Docker Compose)
	$(DOCKER_COMPOSE) exec backend python /app/scripts/create_admin.py

create-admin-k8s: ## Create initial admin user (Kubernetes)
	kubectl -n testlookup exec -it deployment/testlookup-backend -- sh -c 'python /app/scripts/create_admin.py'

simulate-upload: ## Simulate a single Jenkins test run upload to MinIO
	$(DOCKER_COMPOSE) exec backend python /app/scripts/simulate_upload.py

seed-data: ## Seed demo users, projects, test cases, plans, strategies and releases
	$(DOCKER_COMPOSE) exec backend python /app/scripts/seed_dev_data.py

seed-data-reset: ## Wipe seed data and regenerate from scratch
	$(DOCKER_COMPOSE) exec backend python /app/scripts/seed_dev_data.py --reset

smoke: ## Verify a running stack is healthy (run after make quickstart / make dev)
	@python3 scripts/smoke.py 2>/dev/null || python scripts/smoke.py

quickstart: demo ## Zero-config one-command launch: auto-generate .env + run the demo

demo: .env ## One-shot demo: start core stack, wait for health, seed data loads automatically
	@echo "==> Starting core stack (no LLM)..."
	$(DOCKER_COMPOSE) up -d --build
	@echo "==> Waiting for backend health check..."
	@until curl -sf http://localhost:8000/health/ready > /dev/null 2>&1; do sleep 2; done
	@echo "==> Backend healthy. Seed data loads automatically on first start."
	@echo "==> Uploading sample test results..."
	@for f in samples/junit/*.xml; do \
		$(DOCKER_COMPOSE) exec -T backend python -c "\
import asyncio, sys, httpx; \
asyncio.run((lambda: httpx.AsyncClient(base_url='http://localhost:8000', timeout=30).post('/api/v1/auth/dev-login?role=admin'))())" 2>/dev/null; \
		echo "  Uploading $$f"; \
		curl -sf -X POST http://localhost:8000/api/v1/ingest/file \
			-H "Authorization: Bearer $$(curl -sf -X POST http://localhost:8000/api/v1/auth/dev-login?role=admin | python3 -c 'import sys,json; print(json.load(sys.stdin).get("access_token",""))')" \
			-F "file=@$$f" \
			-F "project_id=$$(curl -sf http://localhost:8000/api/v1/projects -H "Authorization: Bearer $$(curl -sf -X POST http://localhost:8000/api/v1/auth/dev-login?role=admin | python3 -c 'import sys,json; print(json.load(sys.stdin).get("access_token",""))')" | python3 -c 'import sys,json; ps=json.load(sys.stdin); print(ps[0]["id"] if ps else "")')" \
			-F "build_number=demo-$$(date +%s)" \
			-F "format=auto" > /dev/null 2>&1 || true; \
	done
	@echo ""
	@echo "==> Demo ready!"
	@echo "    Dashboard:  http://localhost:3000"
	@echo "    API docs:   http://localhost:8000/api-docs"
	@echo "    MCP:        http://localhost:8002/mcp  (SSE: http://localhost:8002/sse)"
	@echo ""
	@echo "    Default login: choose Admin under quick login on the sign-in page."
	@echo "    To stop: make stop"

setup-minio: .env ## (Re)create the S3 buckets the backend uses — idempotent; backend/scripts/s3_setup.py in the backend image
	$(DOCKER_COMPOSE) run --rm minio-setup

# ── Client SDKs ──────────────────────────────────────────────

build-java-sdk: ## Build the Java SDK fat JAR (requires Maven + JDK 11+)
	cd client/java && mvn clean package -DskipTests -q
	@echo "Built: client/java/target/testlookup-reporter-1.0.0-all.jar"

build-java-sdk-docker: ## Build the Java SDK fat JAR using Docker (no local Maven needed)
	docker run --rm -v "$(CURDIR)/client/java:/app" -w /app maven:3.9-eclipse-temurin-11 mvn clean package -DskipTests -q
	@echo "Built: client/java/target/testlookup-reporter-1.0.0-all.jar"

# ── MCP Server ────────────────────────────────────────────────

mcp-install: ## Install MCP server Python dependencies
	$(MAKE) -C mcp install

mcp-start: ## Start MCP server (stdio mode — for MCP Clients)
	$(MAKE) -C mcp start

mcp-http: ## Start MCP server (Streamable HTTP at /mcp, plus SSE — for assistant connectors on port 8002)
	$(MAKE) -C mcp http

mcp-sse: ## Start MCP server (SSE mode — for web/CI clients on port 8002)
	$(MAKE) -C mcp sse

mcp-sse-docker: ## Start the MCP network server via Docker Compose
	$(DOCKER_COMPOSE) up -d mcp
	@echo "MCP server running at http://localhost:8002/mcp (Streamable HTTP) and http://localhost:8002/sse (SSE)"
