SHELL := /bin/bash
export PATH := $(HOME)/.local/bin:$(HOME)/.local/node/bin:$(PATH)

.PHONY: install lint fmt test run replay revise api web dev share tunnel tunnel-ssh graph \
        local local-down compose-up compose-down compose-logs k8s-render lint-infra tools eval-replay loadtest

install:            ## Python + web dependencies
	uv sync
	cd web && npm install

lint:               ## Ruff (Python) + type-check (web)
	uv run ruff check src tests
	uv run ruff format --check src tests
	cd web && npx tsc --noEmit

fmt:
	uv run ruff check src tests --fix
	uv run ruff format src tests

test:               ## Offline: business-case goldens + adversarial gate tests (no API keys)
	uv run pytest

run:                ## Full live pipeline on the shipped RFP
	uv run horizon run

replay:             ## Same run from recorded model responses: $0, deterministic
	uv run horizon replay

revise:             ## Revised-requirement demo: budget cut to $6M
	uv run horizon revise --file data/rfp/revisions/budget_6m.yaml --yes

api:                ## HTTP API + live event stream on :8000
	uv run horizon serve

web:                ## Web console on :3000 (needs `make api`)
	cd web && npm run dev

share:              ## Console on your network (phones etc.): http://<this-machine-ip>:3000
	cd web && npm run build
	trap 'kill 0' EXIT; uv run horizon serve & (cd web && npx next start -H 0.0.0.0 -p 3000)

tunnel:             ## Public HTTPS link to the console (needs `make share` running)
	cloudflared tunnel --no-autoupdate --edge-ip-version 4 --url http://localhost:3000

tunnel-ssh:         ## Fallback public link over plain SSH (localhost.run)
	ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -R 80:localhost:3000 nokey@localhost.run

dev:                ## API and web console together
	trap 'kill 0' EXIT; uv run horizon serve & (cd web && npm run dev)

graph:              ## Print the orchestration graph as Mermaid
	uv run horizon graph

# ------------------------------------------------------------------------------- deployment
# Pinned, checksum-verified tools (kustomize, kubeconform, hadolint, actionlint, caddy, k6, trivy).
TOOLS_DIR      := $(CURDIR)/.tools/bin
export PATH    := $(TOOLS_DIR):$(PATH)
COMPOSE        ?= docker compose
K8S_OVERLAYS   := base overlays/dev overlays/prod-gcc
K8S_VERSION    ?= 1.34.0
K8S_SCHEMAS    := -schema-location default \
                  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'
RENDER_DIR     := build/k8s

tools:              ## Install pinned infra tools into .tools/bin (sha256-verified)
	TOOLS_DIR="$(TOOLS_DIR)" scripts/ci/install-tools.sh

LOCAL_PORT     ?= $(or $(MANDATE_PORT),3000)

local:              ## One-command local run in Docker: console + API, no secrets, http://localhost:3000
	$(COMPOSE) -f compose.local.yaml up -d --build
	@for i in $$(seq 1 90); do curl -sf -o /dev/null http://localhost:$(LOCAL_PORT)/favicon.ico && break; sleep 2; done
	@curl -sf -o /dev/null http://localhost:$(LOCAL_PORT)/favicon.ico \
	  && echo 'Mandate is up: http://localhost:$(LOCAL_PORT)  (stop with: make local-down)' \
	  || { echo 'Console did not come up; see: docker compose -f compose.local.yaml logs'; exit 1; }

local-down:         ## Stop the local Docker run (add -v by hand to forget its runs)
	$(COMPOSE) -f compose.local.yaml down --remove-orphans

compose-up:         ## Full stack on this host (needs .env; see .env.example). Dev override applies.
	@test -f .env || { echo 'Create .env from .env.example first'; exit 1; }
	$(COMPOSE) up -d --build --wait

compose-down:       ## Stop the stack (volumes are kept; add -v by hand to wipe data)
	$(COMPOSE) --profile observability down --remove-orphans

compose-logs:
	$(COMPOSE) logs -f --tail=200

k8s-render:         ## kustomize build every overlay into build/k8s/<overlay>.yaml
	@mkdir -p $(RENDER_DIR)
	@for o in $(K8S_OVERLAYS); do \
	  out=$(RENDER_DIR)/$$(basename $$o).yaml; \
	  kustomize build deploy/k8s/$$o > $$out && echo "rendered $$out ($$(grep -c '^kind:' $$out) objects)"; \
	done

lint-infra: tools k8s-render  ## YAML, Dockerfiles, workflows, Caddyfile, compose, k8s schemas + policy
	uvx yamllint -s compose.yaml compose.override.yaml deploy .github eval .yamllint.yaml
	hadolint Dockerfile web/Dockerfile
	actionlint
	HORIZON_DOMAIN=example.com caddy validate --config deploy/caddy/Caddyfile --adapter caddyfile
	@if $(COMPOSE) version >/dev/null 2>&1; then \
	  $(COMPOSE) --env-file .env.example -f compose.yaml config -q && \
	  $(COMPOSE) --env-file .env.example --profile observability config -q && echo "compose config ok"; \
	else echo "SKIP compose config: docker compose not installed"; fi
	@for f in $(RENDER_DIR)/*.yaml; do \
	  kubeconform -strict -summary -kubernetes-version $(K8S_VERSION) $(K8S_SCHEMAS) $$f || exit 1; \
	done
	uv run --no-project --with pyyaml python scripts/ci/check_k8s_policy.py --allow-latest $(RENDER_DIR)/base.yaml
	uv run --no-project --with pyyaml python scripts/ci/check_k8s_policy.py $(RENDER_DIR)/dev.yaml $(RENDER_DIR)/prod-gcc.yaml
	k6 inspect loadtest/k6/runs.js > /dev/null && echo "k6 script ok"

eval-replay:        ## Replay the pipeline ($0) and fail if quality gates regress vs eval/quality-baseline.json
	HORIZON_LLM_MODE=replay uv run horizon replay
	uv run --no-project python scripts/ci/check_quality_gates.py

loadtest:           ## k6 load test against BASE_URL (default http://localhost:8000); replay mode, $0
	k6 run -e BASE_URL=$${BASE_URL:-http://localhost:8000} -e API_KEY=$${API_KEY:-} loadtest/k6/runs.js
