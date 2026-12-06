SHELL := /bin/bash
export PATH := $(HOME)/.local/bin:$(HOME)/.local/node/bin:$(PATH)

.PHONY: install lint fmt test run replay revise api web dev share tunnel tunnel-ssh graph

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

tunnel:             ## Public HTTPS link to the console (needs `make share` running + ACCESS_PASSWORD set)
	@grep -q '^ACCESS_PASSWORD=.' web/.env.local || { echo 'Set ACCESS_PASSWORD in web/.env.local first'; exit 1; }
	cloudflared tunnel --no-autoupdate --edge-ip-version 4 --url http://localhost:3000

tunnel-ssh:         ## Fallback public link over plain SSH (localhost.run), same password rule
	@grep -q '^ACCESS_PASSWORD=.' web/.env.local || { echo 'Set ACCESS_PASSWORD in web/.env.local first'; exit 1; }
	ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -R 80:localhost:3000 nokey@localhost.run

dev:                ## API and web console together
	trap 'kill 0' EXIT; uv run horizon serve & (cd web && npm run dev)

graph:              ## Print the orchestration graph as Mermaid
	uv run horizon graph
