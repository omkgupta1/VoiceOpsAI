# VoiceOps AI — single entrypoint for every common task.
# Run `make` or `make help` to see what's available.

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE := docker compose
MODELS_DIR := models
WHISPER_BASE := $(MODELS_DIR)/whisper/ggml-base.en.bin
WHISPER_SMALL := $(MODELS_DIR)/whisper/ggml-small.en.bin
PIPER_VOICE := $(MODELS_DIR)/piper/en_US-lessac-medium.onnx
HF := https://huggingface.co
FLIGHT_MOCK_PORT ?= 8002
AI_PORT ?= 8000
S ?= flaky
RUNS ?= 1
MODE ?= scoped
AI_DIR := services/ai
WORKER_DIR := services/worker
QUEUE_DIR := packages/queue-py
API_DIR := services/api
WEB_DIR := services/web
# node is installed via fnm, which is a shell function; call its binary directly.
NODE_ENV_SETUP := export PATH="$$HOME/.local/share/fnm/aliases/default/bin:$$PATH"

.PHONY: demo tunnel help doctor setup models up down restart ps logs psql redis clean nuke \
        vendor traces grafana metrics test-trace \
        test test-unit test-integration test-load test-realtime lint lint-fix \
        migrate migrate-status seed reference db-reset chaos chaos-status chaos-off \
        sync-flights flights-status \
        ai eval policy-index eval-policy test-gate test-voice worker queue test-queue api test-rbac web \
        prod-build prod-up prod-ps prod-logs prod-down \
        server-ssh server-bootstrap server-env server-sync server-deploy server-first-run \
        server-ps server-logs server-timer server-releases server-allow-me

help: ## Show this help
	@echo ""
	@echo "  VoiceOps AI — available commands"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'
	@echo ""

doctor: ## Check that every required tool is installed and running
	@bash scripts/doctor.sh

setup: ## First-time setup: create .env from the template
	@if [ ! -f .env ]; then cp .env.example .env; echo "Created .env from .env.example"; \
	  else echo ".env already exists — leaving it alone"; fi

models: ## Download Whisper + Piper speech models (~1.1GB, skips existing)
	@mkdir -p $(MODELS_DIR)/whisper $(MODELS_DIR)/piper
	@test -f $(WHISPER_BASE)  || curl -#L -o $(WHISPER_BASE)  $(HF)/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
	@test -f $(WHISPER_SMALL) || curl -#L -o $(WHISPER_SMALL) $(HF)/ggerganov/whisper.cpp/resolve/main/ggml-small.en.bin
	@test -f $(PIPER_VOICE)   || curl -#L -o $(PIPER_VOICE)   $(HF)/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
	@test -f $(PIPER_VOICE).json || curl -#L -o $(PIPER_VOICE).json $(HF)/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json
	@echo "Models ready:"; du -sh $(MODELS_DIR)/*

up: vendor ## Start the local stack (datastores, admin UIs, observability)
	@$(COMPOSE) up -d --wait
	@echo ""
	@$(COMPOSE) ps
	@echo ""
	@echo "  pgweb        http://localhost:8081"
	@echo "  RedisInsight http://localhost:5540"
	@echo "  Jaeger       http://localhost:16686"
	@echo "  Prometheus   http://localhost:9090"
	@echo "  Grafana      http://localhost:3002"

down: ## Stop the stack (data volumes are preserved)
	@$(COMPOSE) down

restart: ## Restart the stack
	@$(MAKE) down && $(MAKE) up

ps: ## Show container status
	@$(COMPOSE) ps

logs: ## Tail logs from all services
	@$(COMPOSE) logs -f --tail=100

demo: ## Demo logins for all three portals: 12 customers with trips, refunds, escalations
	@uv run scripts/demo_accounts.py

migrate: ## Apply pending database migrations
	@uv run scripts/migrate.py

migrate-status: ## Show which migrations are applied vs pending
	@uv run scripts/migrate.py status

reference: ## Load real airports, airlines and routes from OpenFlights (cached)
	@uv run scripts/load_reference.py $(if $(REFRESH),--refresh,)

seed: ## Load sample calls, bookings and jobs, plus the demo logins (needs `make reference` first)
	@uv run scripts/seed.py
	@uv run scripts/demo_accounts.py

db-reset: ## Drop everything and rebuild: migrate + seed from scratch
	@echo "  Dropping schema public..."
	@$(COMPOSE) exec -T postgres psql -q -U $${POSTGRES_USER:-voiceops} -d $${POSTGRES_DB:-voiceops} \
	  -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
	@$(MAKE) migrate
	@$(MAKE) reference
	@$(MAKE) seed


sync-flights: ## Pull real departures from AirLabs now (1 query per route; the worker does this every 8h)
	@curl -sf -X POST http://localhost:$(FLIGHT_MOCK_PORT)/admin/flights/sync | python3 -m json.tool \
	  || echo "  sync failed — is the flight service up (make up), and is AIRLABS_API_KEY set?"

flights-status: ## Real-flight sync state: last sync, upcoming flights, AirLabs budget used
	@curl -sf http://localhost:$(FLIGHT_MOCK_PORT)/admin/flights/sync | python3 -m json.tool \
	  || echo "  flight service is not reachable on :$(FLIGHT_MOCK_PORT)"

chaos: ## Break the flight service: make chaos S=flaky|hard_down|slow|rate_limited|timeouts|corrupt
	@curl -sf -X POST http://localhost:$(FLIGHT_MOCK_PORT)/admin/chaos/scenario/$(S) > /dev/null \
	  && echo "  chaos scenario applied: $(S)" \
	  || echo "  failed — is the flight service up? (make up)"

chaos-status: ## Show the current chaos configuration and hit counters
	@curl -sf http://localhost:$(FLIGHT_MOCK_PORT)/admin/chaos | python3 -m json.tool \
	  || echo "  flight service is not reachable on :$(FLIGHT_MOCK_PORT)"

chaos-off: ## Turn chaos off and restore healthy behaviour
	@curl -sf -X POST http://localhost:$(FLIGHT_MOCK_PORT)/admin/chaos/reset > /dev/null \
	  && echo "  chaos disabled" \
	  || echo "  failed — is the flight service up? (make up)"


ai: ## Run the AI service (internal, loopback only — the API is the way in)
	@cd $(AI_DIR) && uv run uvicorn app.main:app --host 127.0.0.1 --port $(AI_PORT) --reload

test: ## Run every test that does not need a real model
	@bash scripts/test.sh

test-unit: ## The fast pass — no database, no Redis, no services at all
	@bash scripts/test.sh unit

test-integration: ## Tests that need Postgres and Redis (make up first)
	@bash scripts/test.sh integration

test-load: ## k6 load profile (SCENARIO=turns to include real voice turns)
	@k6 run $(if $(SCENARIO),-e SCENARIO=$(SCENARIO),) tests/load/voice.js

lint: ## Ruff across every Python package, tsc across both TypeScript ones
	@uvx ruff check packages services/ai services/worker services/flight-mock services/mcp-tools scripts
	@cd $(API_DIR) && $(NODE_ENV_SETUP) && npm run typecheck
	@cd $(WEB_DIR) && $(NODE_ENV_SETUP) && npm run typecheck
	@echo "  lint and typecheck clean"

lint-fix: ## Apply every fix ruff can make safely
	@uvx ruff check --fix packages services/ai services/worker services/flight-mock services/mcp-tools scripts

eval: ## Measure tool selection (RUNS=3 to stabilise, MODE=compare vs unscoped)
	@cd $(AI_DIR) && uv run python eval_tools.py --runs $(RUNS) --mode $(MODE)

policy-index: ## Build the policy search index from policies/*.md (needs deploy/azure/create-rag.sh once)
	@uv run --quiet scripts/policy_index.py

eval-policy: ## Score policy answers and refusals on real Azure (MODE=compare for search methods)
	@cd services/mcp-tools && uv run python eval_policy.py $(if $(filter compare,$(MODE)),--mode compare,) --runs $(RUNS)

test-gate: ## Verify the confirmation gate still blocks unconfirmed booking changes
	@cd $(AI_DIR) && uv run pytest tests/test_gate.py -v

test-voice: ## Speak questions at the agent and check it hears and acts on them
	@cd $(AI_DIR) && uv run python test_voice_loop.py

test-realtime: ## Phone the agent over WebRTC: hands-free turn + barge-in during a readback (needs make ai)
	@cd $(AI_DIR) && uv run python test_realtime_call.py

tunnel: ## Public URL for phone-call audio (cloudflared quick tunnel to the AI's phone port only)
	@command -v cloudflared >/dev/null || { echo "  install it: brew install cloudflared"; exit 1; }
	@cloudflared tunnel --no-autoupdate --protocol http2 --metrics 127.0.0.1:20241 --url http://127.0.0.1:8004

web: ## Run the servicing dashboard
	@cd $(WEB_DIR) && $(NODE_ENV_SETUP) && npm run dev

api: ## Run the Node platform API (auth, calls, jobs, analytics)
	@cd $(API_DIR) && $(NODE_ENV_SETUP) && npm run dev

test-rbac: ## Verify the role/permission matrix exhaustively
	@cd $(API_DIR) && $(NODE_ENV_SETUP) && npx vitest run src/auth

worker: ## Run the queue workers and scheduler
	@cd $(WORKER_DIR) && uv run python -m app.main

queue: ## Show queue depth, counters and dead letters (make queue W=1 to watch)
	@cd $(QUEUE_DIR) && uv run --quiet python ../../scripts/queue_status.py $(if $(W),--watch,)

test-queue: ## Verify priority, crash recovery, backoff, DLQ and idempotency
	@cd $(QUEUE_DIR) && uv run pytest -v


vendor: ## Copy the shared telemetry package into the flight and MCP tool build contexts
	@# vendor/ is gitignored, so a fresh checkout (CI) has no parent for rsync to copy into.
	@for svc in flight-mock mcp-tools; do \
	  mkdir -p services/$$svc/vendor && \
	  rsync -a --delete --exclude '__pycache__' --exclude '*.egg-info' \
	    packages/telemetry-py/ services/$$svc/vendor/telemetry-py/ || exit 1; \
	done

traces: ## Open Jaeger
	@open http://localhost:16686

grafana: ## Open the Grafana dashboard
	@open http://localhost:3002/d/voiceops-overview

metrics: ## Show what each service is currently exposing to Prometheus
	@bash scripts/metrics.sh

test-trace: ## Prove one voice call spans every service in a single trace
	@uv run scripts/verify_trace.py

psql: ## Open a psql shell against the local database
	@$(COMPOSE) exec postgres psql -U $${POSTGRES_USER:-voiceops} -d $${POSTGRES_DB:-voiceops}

redis: ## Open a redis-cli shell
	@$(COMPOSE) exec redis redis-cli

clean: ## Stop the stack and delete its data volumes (keeps models)
	@$(COMPOSE) down -v

nuke: ## clean + delete downloaded models
	@$(MAKE) clean
	@rm -rf $(MODELS_DIR)

# ---------- Production stack, on this machine ----------
#
# The same images and compose file the server runs (deploy/), for trying a
# release locally before it ships. Its own project name and, via PROD_ENV, its
# own ports and throwaway secrets, so it runs next to the dev stack.
# See docs/deploy.md.

PROD_ENV ?= deploy/.env
PROD = docker compose -p voiceops-prodtest --env-file $(PROD_ENV) -f deploy/compose.yml

prod-build: vendor ## Build every production image (PROD_ENV=path/to/.env)
	@test -f $(PROD_ENV) || { echo "  no $(PROD_ENV): copy deploy/.env.example and fill it in"; exit 1; }
	@$(PROD) --profile tools build

prod-up: ## Migrate, then start the production stack locally (PROD_ENV=...)
	@$(PROD) run --rm setup
	@$(PROD) up -d --remove-orphans
	@$(PROD) ps --format 'table {{.Service}}\t{{.Status}}'

prod-ps: ## Status of the local production stack
	@$(PROD) ps --format 'table {{.Service}}\t{{.Status}}'

prod-logs: ## Tail the local production stack's logs (S=service for one)
	@$(PROD) logs -f --tail 100 $(S)

prod-down: ## Stop the local production stack and delete its data
	@$(PROD) down -v

# ---------- The production server (see docs/deploy.md) ----------
# VM_HOST defaults to the domain; before DNS points at the server, pass the IP:
#   make server-bootstrap VM_HOST=20.x.x.x

VM_HOST ?= voice-ops.live
VM_USER ?= voiceops
VM_KEY  ?= $(HOME)/.ssh/voiceops_azure
VM_DIR  := /opt/voiceops
VM_SSH   = ssh -i $(VM_KEY) -o StrictHostKeyChecking=accept-new $(VM_USER)@$(VM_HOST)
VM_DC    = cd $(VM_DIR) && docker compose -p voiceops --env-file deploy/.env -f deploy/compose.yml

server-allow-me: ## Point the server's SSH firewall rule at this machine's current public IP
	@ip=$$(curl -fsS --max-time 10 https://api.ipify.org) && \
	  az network nsg rule update -g voiceops-rg --nsg-name voiceops-vm-nsg -n ssh-from-admin \
	    --source-address-prefixes "$$ip/32" -o none && echo "  SSH now allowed from this machine's IP only"

server-ssh: ## Open a shell on the production server
	@$(VM_SSH)

server-bootstrap: ## One-time server prep: Docker, swap, SSH keys-only, auto security updates
	@$(VM_SSH) 'sudo bash -s' < deploy/server/bootstrap.sh

server-env: ## Copy deploy/.env (production secrets) to the server, readable only by its owner
	@test -f deploy/.env || { echo "  no deploy/.env: copy deploy/.env.example and fill it in from 1Password"; exit 1; }
	@# Streamed, not rsync'd: umask 077 makes it 600 from the moment it exists
	@# (macOS's rsync has no --chmod=F600).
	@$(VM_SSH) 'mkdir -p $(VM_DIR)/deploy && umask 077 && cat > $(VM_DIR)/deploy/.env' < deploy/.env
	@echo "  deploy/.env copied (mode 600)"

server-sync: vendor ## Copy the code to the server (secrets and local state excluded)
	@rsync -az --delete --exclude-from=deploy/rsync-exclude.txt -e "ssh -i $(VM_KEY)" \
	  ./ $(VM_USER)@$(VM_HOST):$(VM_DIR)/
	@echo "  code synced to $(VM_HOST):$(VM_DIR)"

server-deploy: server-sync ## Sync the code, then build, migrate and restart on the server
	@$(VM_SSH) '$(VM_DIR)/deploy/server/deploy.sh'

server-first-run: ## Fill an empty production database (reference data, real flights, demo)
	@$(VM_SSH) '$(VM_DIR)/deploy/server/first-run.sh'

server-timer: server-sync ## Install/refresh the 5-minute auto-deploy timer on the server
	@$(VM_SSH) 'sudo install -m 644 $(VM_DIR)/deploy/server/systemd/voiceops-deploy.* /etc/systemd/system/ \
	  && sudo systemctl daemon-reload && sudo systemctl enable --now voiceops-deploy.timer \
	  && systemctl list-timers voiceops-deploy.timer --no-pager'

server-releases: ## What the auto-deploy did recently, and which commit is live
	@$(VM_SSH) 'echo "live: $$(cat /var/lib/voiceops/deployed 2>/dev/null || echo none yet)"; \
	  journalctl -u voiceops-deploy -n 30 --no-pager -o cat'

server-ps: ## Container status on the server
	@$(VM_SSH) '$(VM_DC) ps --format "table {{.Service}}\t{{.Status}}"'

server-logs: ## Tail logs on the server (S=service for one)
	@$(VM_SSH) -t '$(VM_DC) logs -f --tail 100 $(S)'
