# VoiceOps — how the whole thing fits together

A map of the repo. Every file gets a line or two in plain English, and the
**[flows at the end](#part-3--how-it-all-connects)** show how they work together.

Read the flows first if you want the shape; come back to the file list when you
need to know where something lives.

---

## Part 1 — The big picture

**What this is:** you speak into a browser, an AI answers you about flights, and
it can actually change your booking. When something breaks, the system retries by
itself instead of losing your request.

### The seven pieces

| Piece | What it is | Where | Language |
|---|---|---|---|
| **Dashboard** | The web UI you log into | :3001 | Next.js + React |
| **Platform API** | The front door. Checks who you are, what you're allowed to do | :3000 | Node + Fastify |
| **AI service** | Speech → thinking → speech. Decides which tool to run | :8000 | Python + FastAPI |
| **MCP tool server** | The AI's 10 tools, served over MCP. The only thing the AI calls to act | :8003 (loopback only) | Python + MCP SDK |
| **Flight service** | A fake airline backend, with a "break it" switch | :8002 | Python + FastAPI |
| **Worker** | Does background work, retries what failed | no port | Python |
| **Datastores** | Postgres (memory) + Redis (the job queue) | :5432 / :6379 | — |

Plus three observability tools: **Jaeger** (:16686) shows a request's journey,
**Prometheus** (:9090) collects numbers, **Grafana** (:3002) draws them.

### Two rules that explain most decisions

**1. The AI service is never reachable from outside.** It can cancel bookings and
has no idea who is calling. Only the Platform API can reach it, and the API checks
your token first. This is why the dashboard talks to :3000 and never to :8000.

**Same idea one layer down: the tool server trusts nobody by default.** It binds
to loopback, needs a bearer secret, and will not cancel or reschedule anything
without a short-lived token signed by the AI service's confirmation gate. So even
something that gets past the secret cannot change a booking the gate did not
approve.

**2. Redis holds *work*, Postgres holds *history*.** Redis knows what still needs
doing right now. Postgres remembers everything that ever happened. Redis forgets a
finished job; Postgres keeps it so the dashboard can show you.

### Why the AI models run outside Docker

Docker on a Mac cannot use the GPU. Whisper (speech) and Ollama (the language
model) need it, so they run directly on your machine, and containers reach them
through `host.docker.internal`. That single limitation shapes a lot of the setup.

---

## Part 2 — Every file, explained

### Root

| File | What it does |
|---|---|
| `Makefile` | Every command you type. `make up`, `make test`, `make ai`. Run `make` alone to see the list. |
| `docker-compose.yml` | Defines the 8 containers: Postgres, Redis, flight service, and the admin/observability UIs. |
| `.env` / `.env.example` | All settings in one file — database URL, which AI provider to use, chaos knobs. Both Python and Node read it. |
| `ruff.toml` | Python linting rules, with a written reason for every rule that is switched off. |
| `PROGRESS.md` | The running diary. What was built each phase, what broke, and why each decision was made. |
| `overview.md` | The original vision document this project started from. |
| `README.md` | Quick start. |
| `ARCHITECTURE.md` | This file. |

### `db/migrations/` — the database shape

Plain SQL files, run in order. Never edited once applied (a checksum refuses).

| File | What it creates |
|---|---|
| `0001_init.sql` | The 12 enum types (call status, job status, priority…) and a helper that auto-updates `updated_at`. |
| `0002_customers_flights_bookings.sql` | Customers, flights, bookings — the airline data. |
| `0003_calls_conversations.sql` | Calls and every turn of conversation, including how long each stage took. |
| `0004_jobs_failures.sql` | Jobs, one row per *attempt*, and a failure log. This is what the retry history is built from. |
| `0005_users_tickets.sql` | Dashboard logins and support tickets. |
| `0006_reference_data.sql` | Real airports, airlines and routes downloaded from OpenFlights. |

### `packages/queue-py/` — the job queue (built by hand, not a library)

This is the heart of the project. It is written from raw Redis commands on purpose.

| File | What it does |
|---|---|
| `models.py` | The `Job` object. Also converts it to/from the flat strings Redis stores. |
| `keys.py` | The naming scheme for every Redis key, written down so a human can inspect the queue. |
| `client.py` | The **producer** side: add a job, check queue depth, requeue a dead one. |
| `consumer.py` | The **consumer** side: take a job, mark it done, retry it, or rescue one from a dead worker. The tricky parts are Lua scripts so Redis runs them atomically. |
| `backoff.py` | How long to wait before retrying. Doubles each time, with randomness so all jobs don't retry at once. |
| `errors.py` | Decides "is this worth retrying?" A 503 yes, a 404 never. |
| `propagation.py` | Carries the trace ID into a job so you can follow it later. Works fine if tracing isn't installed. |
| `tests/` | 37 tests. Pure logic tests need nothing; queue tests run against a real Redis. |

### `packages/telemetry-py/` — shared observability

| File | What it does |
|---|---|
| `tracing.py` | Sets up tracing once per service, and provides the `span()` helper used to time things. |
| `logs.py` | Makes every log line carry the trace ID, so a log and a trace can be joined. |
| `metrics.py` | Every metric in the system, declared in one place so names never drift. |
| `__init__.py` | `setup()` — one call that turns on tracing, logging and metrics together. |

### `services/ai/` — the voice brain

**Entry points**

| File | What it does |
|---|---|
| `app/main.py` | Starts the service. Turns on tracing, checks the flows are valid, opens the database. |
| `app/config.py` | Reads settings — which model to use, where the flight service is, how many tool loops to allow. |
| `app/api/routes.py` | The two endpoints: `/v1/turn` (text in, text out) and `/v1/turn/audio` (speech in, speech out). |

**Providers — swappable AI backends**

| File | What it does |
|---|---|
| `providers/base.py` | The contract. Any speech, language or voice provider must look like this. |
| `providers/registry.py` | The only file that knows which provider is actually selected. Swapping = changing an env var. |
| `providers/stt/local_whisper.py` | Speech → text using whisper.cpp on your Mac. |
| `providers/stt/groq.py` | The default speech → text: Groq `whisper-large-v3` with a vocabulary prompt (picked by measuring identifier accuracy). |
| `providers/llm/groq.py` | The default language model (Groq `openai/gpt-oss-120b`, ~1s a turn) that picks tools. Retries once when Groq rejects the model's own tool call. |
| `providers/llm/fallback.py` | Puts `gpt-oss-20b` behind `gpt-oss-120b`: a 429/5xx/timeout on the first goes to the second (separate free quota); after a 429 the first is skipped until its Retry-After. |
| `providers/llm/ollama.py` / `gemini.py` | Alternatives: the local `qwen2.5:7b-instruct` (offline, ~10s a turn) and Gemini. |
| `providers/tts/piper.py` | Text → speech. |

**The orchestrator — where a turn actually happens**

| File | What it does |
|---|---|
| `orchestrator/turn.py` | The most important file in the service. Loops: ask the model → run the tool it wants → feed the result back → repeat until it answers. **Also holds the confirmation gate.** |
| `orchestrator/prompt.py` | The system prompt. Deliberately only 591 characters — a longer one broke tool-calling. |

**Tools — what the AI is allowed to do**

| File | What it does |
|---|---|
| `tools/base.py` | What a tool is: a name, a schema the model sees, and a result. Tools return failures, never throw. Knows nothing about MCP. |
| `tools/mcp.py` | Fetches the 10 tools from the MCP tool server at startup and calls them over MCP. Decides *itself* which tools are dangerous (fails closed), uses a fresh MCP client per call (survives tool-server restarts), and turns every network failure into a normal tool result. |
| `tools/confirmation.py` | Signs the gate's approval: an HMAC token bound to one tool, one booking, one minute. A copy of the tool server's verifier, kept identical by tests. |

**Real-time calls — talk without a button (Pipecat)**

| File | What it does |
|---|---|
| `realtime/pipeline.py` | One call as a Pipecat pipeline: mic audio → STT → turn detection (Silero VAD) → brain → TTS → speaker. The same pipeline will serve phone calls; only the transport changes. |
| `realtime/brain.py` | Where a Pipecat app would put its LLM. Runs our normal `run_turn` (flows, MCP tools, the gate) for each thing the caller says. Also: undoes a booking readback the caller interrupted, drops an answer the caller talked over (unless it changed something), never lets an interruption cut a turn in half. |
| `realtime/services.py` | Our own Groq STT and Piper TTS, wrapped as Pipecat services, so one set of providers serves every channel. |
| `realtime/routes.py` | WebRTC signalling: the browser's offer in, our answer out. The audio then flows peer to peer. |
| `realtime/phone.py` | Phone calls: rings an allow-listed number through Twilio, then runs the same pipeline on Twilio's audio stream (8kHz). The stream is served by a separate tiny app on its own port (8004), the only thing the tunnel exposes. |
| `realtime/twilio.py` | The three Twilio REST calls we need (place, check, hang up) and request-signature checking. Plain httpx, no SDK. |
| `orchestrator/session.py` | Load a call's state, run a turn, save it. Shared by text, audio turns and real-time, so the gate's state can't drift between them. |

**Flows — narrowing what the AI can do**

| File | What it does |
|---|---|
| `flows/schema.py` | What a flow is: states, and which tools each state allows. |
| `flows/loader.py` | Reads the YAML and caches it. |
| `flows/servicing.yaml` | The actual flow: `identify` → `servicing` → `choosing_flight` → done or escalated. |

**Checks**

| File | What it does |
|---|---|
| `eval_tools.py` | Measures how often the model picks the right tool **with the right arguments**, each case replayed with the conversation that leads to it. How prompt changes were proven, not guessed. |
| `test_voice_loop.py` | Speaks real audio at the agent, end to end. Needs the real model. |
| `test_realtime_call.py` | `make test-realtime`: phones the agent over real WebRTC with a scripted caller. Checks a hands-free answer, and that interrupting a readback stops the gate from counting it. |
| `tests/test_realtime.py` | The real-time rules on their own: interrupted readback revoked, stale answers dropped, changes never dropped. |
| `tests/test_phone.py` | Phone calls without Twilio: only allowed numbers rung, unanswered and audio-less calls recorded, unsigned or unclaimed streams refused, nothing but the stream on the public port. |
| `tests/test_gate.py` | Proves the confirmation gate blocks unconfirmed booking changes. |
| `tests/test_mcp_client.py` | The MCP adapter against a real in-process MCP server: schemas, fail-closed "dangerous" decision, error mapping, unreachable server, wrong secret. |
| `tests/test_mcp_live.py` | Against the running tool server (`make up`): the real tool list, and that a cancel without the gate's token is refused. |
| `tests/test_confirmation.py` | The token format, and that this copy matches the tool server's byte for byte. |
| `tests/test_flows.py` | Every tool a flow names really exists; states really do narrow the tool list. |
| `tests/conftest.py` | The fake LLM and stub tools used by tests, so nothing depends on a real model or the network. |

### `services/flight-mock/` — the fake airline (and the chaos switch)

| File | What it does |
|---|---|
| `app/main.py` | Starts the service and installs the chaos middleware. |
| `app/chaos.py` | Breaks the service on demand — 7 scenarios: `healthy`, `flaky`, `hard_down`, `slow`, `rate_limited`, `timeouts`, `corrupt`. `/health` and `/admin` are never broken. |
| `app/errors.py` | Says clearly whether a failure is permanent or worth retrying. |
| `app/db.py` | Database access. |
| `app/config.py` | Settings. |
| `app/routers/flights.py` | Flight status lookup. |
| `app/routers/bookings.py` | Get, cancel and reschedule a booking, with the real business rules. |
| `app/routers/refunds.py` | Refund status. |
| `app/routers/live.py` | Real weather (NOAA) and real aircraft positions (OpenSky). |
| `app/routers/admin.py` | Turn chaos on and off at runtime. Immune to chaos itself. |
| `app/live.py` | Talks to NOAA and OpenSky, with caching so we don't hammer them. |
| `Dockerfile` | Builds the container. |

### `services/mcp-tools/` — the AI's tools, over MCP

Sits between the AI service and the flight service. The AI service no longer
calls the flight service itself; it asks this server, over the Model Context
Protocol, to run a tool.

| File | What it does |
|---|---|
| `app/main.py` | Starts the server: MCP at `/mcp` (stateless HTTP), plus `/health` and `/metrics`. Refuses to start without both secrets. Checks the bearer secret on every MCP request; refuses unexpected `Host` (421) and any browser `Origin` (403). |
| `app/server.py` | The 10 tools, with MCP annotations (read-only vs destructive). Cancel and reschedule check the gate's token first. Unknown arguments are refused before any tool runs. |
| `app/catalog.py` | The exact tool descriptions the model reads — copied by syntax tree from the old in-process tools, so the eval still measures the same text. |
| `app/flight.py` | The tool handlers: HTTP calls to the flight service, misheard-ID cleanup ("AI 858" → "AI858"), response-shape checks. |
| `app/confirmation.py` | Verifies the gate's token. |
| `app/results.py` | Turns a tool result into MCP structured content, keeping `retryable` so the AI's retry queue still works. |
| `Dockerfile` | Builds the container. Runs in Docker next to the flight service. |

### `services/worker/` — background jobs

| File | What it does |
|---|---|
| `app/main.py` | Two loops. **Workers** take jobs and run them. **The scheduler** releases jobs whose time has come and rescues jobs from dead workers. |
| `app/handlers.py` | The actual work for each job type. Raises a failure with enough detail for the retry engine to judge it. |
| `app/mirror.py` | Copies every job, attempt and failure into Postgres so the dashboard can show history. Best-effort — never loses a job over a database hiccup. |
| `app/config.py` | Settings: how many workers, how long a job may be held, retry limits. |

### `services/api/` — the front door

| File | What it does |
|---|---|
| `src/index.ts` | Starts the process and listens. |
| `src/app.ts` | Builds the app — routes, auth, error handling. Separate so tests can drive it without opening a port. |
| `src/config.ts` | Reads the shared `.env`. |
| `src/telemetry.ts` | Tracing and metrics. Must be imported first or instrumentation silently does nothing. |
| `src/auth/rbac.ts` | The permission table. Who can do what, in one readable list. |
| `src/auth/plugin.ts` | Checks the JWT, and the `requires('jobs:read')` guard used on routes. |
| `src/lib/db.ts` | Postgres access. Always parameterised, never string-glued. |
| `src/lib/queue.ts` | Only the producer half of the queue — add, inspect, requeue. The hard parts stay in Python. |
| `src/lib/ids.ts` | Rejects a malformed `:id` with a 400 instead of letting Postgres throw a 500. |
| `src/routes/auth.ts` | Login, and "who am I". |
| `src/routes/calls.ts` | List calls, one call with its transcript, escalate a call. |
| `src/routes/jobs.ts` | Queue state, attempt history, requeue a dead job. |
| `src/routes/analytics.ts` | The numbers for the charts — all computed in SQL, not in Node. |
| `src/routes/voice.ts` | Passes your turn to the AI service. The only way in. |
| `src/auth/rbac.test.ts` | 52 tests: every role against every permission. |
| `src/app.integration.test.ts` | 15 tests driving real HTTP requests through the whole app. |

### `services/web/` — the landing page and three portals

| File | What it does |
|---|---|
| `app/page.tsx` | The public landing page (animated flight arc, features, the three portals). |
| `app/layout.tsx` | The HTML shell: fonts, and the script that applies the theme before first paint. |
| `app/globals.css` | The design system: pink/coral tokens for light and dark, every animation. |
| `app/login/page.tsx` | Sign in, with one-click demo travellers and staff. Sends each role to its portal. |
| `app/my/*` | Traveller portal: home, trips, refunds, talk to us, past conversations, profile. |
| `app/desk/*` | Supervisor portal: escalation queue, tickets, customers, call log, console, profile. |
| `app/admin/*` | Admin portal: overview, refunds, escalations, customers (with cancel), calls, audit log, traces, job queue, failures, users. |
| `components/shell.tsx` | The frame: role gate, per-portal sidebar, top bar, user menu. |
| `components/ui.tsx` | Buttons, cards, badges, tabs, forms, modal, drawer, count-up, theme toggle. |
| `components/flight.tsx` | Boarding pass, animated route line, countdown, refund tracker. |
| `components/support.tsx` | The support panel (voice call, call my phone, chat) and the transcript. |
| `components/staff.tsx` | Screens supervisors and admins share: queue, ticket, customers, calls. |
| `components/admin.tsx` | Admin screens and the small charts. |
| `components/profile.tsx` | Profile and settings for every role. |
| `components/providers.tsx` | Theme and toasts. |
| `lib/api.ts` | Every call to the Platform API, in one file, with the response types. |
| `lib/realtime.ts` | The WebRTC call to the agent. |

### `scripts/` — one-off tools

| File | What it does |
|---|---|
| `doctor.sh` | 25 checks: is everything installed, running and reachable? Run this first when confused. |
| `migrate.py` | Applies the SQL migrations. Refuses to run an already-applied file that was edited. |
| `seed.py` | Fills the database with realistic fake calls, bookings and jobs. Same data every time. |
| `load_reference.py` | Downloads real airports, airlines and routes. Cached. |
| `enqueue.py` | Add a job by hand, for testing. |
| `queue_status.py` | Print queue depth and dead letters. `make queue W=1` to watch live. |
| `verify_trace.py` | Sends a real turn and proves it shows up as one trace across all services. |
| `metrics.sh` | Shows what each service is currently exposing to Prometheus. |
| `test.sh` | Runs all six test suites and prints one summary. |

### `infra/` and `.github/`

| File | What it does |
|---|---|
| `infra/observability/prometheus.yml` | Which services to collect numbers from. |
| `infra/observability/grafana/dashboards/overview.json` | The 10-panel dashboard, stored in git so it survives a reset. |
| `infra/observability/grafana/provisioning/` | Wires Grafana to Prometheus and Jaeger automatically. |
| `.github/workflows/ci.yml` | On every push: lint, unit tests, integration tests, Docker build. |
| `.github/workflows/nightly-eval.yml` | Nightly: measures real tool-selection accuracy. Never blocks a merge. |
| `tests/load/voice.js` | k6 load test. Not run in CI — a CI runner has no AI model. |

### `docs/`

| File | Covers |
|---|---|
| `schema.md` | The database tables. |
| `queue-protocol.md` | Exactly how the Redis queue works. |
| `voice.md` | The speech pipeline. |
| `flows.md` | How flows narrow the tool set. |
| `chaos.md` | The 7 ways to break the flight service. |
| `api.md` | Every API endpoint. |
| `dashboard.md` | The screens and the design system. |
| `real-data.md` | Where the real airport/weather/aircraft data comes from. |
| `observability.md` | Traces, metrics, logs. |
| `testing.md` | The test suites and CI. |
| `decisions/0001…0006` | **Six short notes explaining the six least obvious choices.** Worth reading — each says what was decided, why, and what it cost. |

---

## Part 3 — How it all connects

Six flows. Follow the arrows.

### Flow 1 — You ask a question

> *"Is flight 6E597 delayed?"*

```
  You (browser)
      │  an audio turn (typed Chat turns skip step 1)
      ▼
  Support panel  ────────────────────── services/web/components/support.tsx
      │  POSTs it
      ▼
  Platform API  :3000 ───────────────── src/routes/voice.ts
      │  1. is your token valid?          src/auth/plugin.ts
      │  2. do you have 'voice:use'?      src/auth/rbac.ts
      │  3. pass it on
      ▼
  AI service  :8000 ────────────────── app/api/routes.py
      │
      ├─ 1. SPEECH → TEXT              providers/stt/local_whisper.py
      │     whisper.cpp on your Mac        ~500ms
      │     "is flight 6E597 delayed"
      │
      ├─ 2. WHICH TOOLS ARE ALLOWED?   flows/servicing.yaml
      │     state = 'identify' → 5 tools, not 9
      │
      ├─ 3. ASK THE MODEL              orchestrator/turn.py
      │     Ollama qwen2.5 ─────────────► "call check_flight_status"
      │                                     ~5s  ← the slow part
      │
      ├─ 4. RUN THE TOOL               tools/mcp.py
      │     │  over MCP (+~7ms)
      │     └──► MCP tool server :8003    cleans "6E 597" → "6E597"
      │            └──► Flight service :8002 ──► Postgres
      │            ◄── {status: ON_TIME}    ~30ms
      │
      ├─ 5. ASK THE MODEL AGAIN        with the tool result added
      │     ─────────────────────────────► "Flight 6E597 is on time…"
      │
      ├─ 6. TEXT → SPEECH              providers/tts/piper.py
      │
      └─ 7. SAVE EVERYTHING            core/persistence.py → Postgres
                                          both turns, timings, tools used
      │
      ▼
  You hear the answer.
```

**The one number worth remembering:** of ~10 seconds, about 9.9 is the model
thinking. The flight lookup is 30ms. If you ever want this faster, the model is
the only place that matters.

---

### Flow 2 — You cancel a booking (the safety gate)

This is the most important logic in the project. It exists because an early
version cancelled a **real booking** without ever asking.

```
  TURN 1 — "What's my booking UYO57P?"

      model → get_booking(UYO57P)
      tool succeeds ✓
      ────────────────────────────────────
      remember: UYO57P has been READ BACK
      ────────────────────────────────────
      agent: "It's SG384, Delhi to Chennai, 23:16…"


  TURN 2 — "Yes, cancel it"

      model → cancel_booking(UYO57P)
             │
             ▼
      ┌──────────────────────────────────────────────┐
      │  THE GATE   orchestrator/turn.py             │
      │                                              │
      │  Was this booking read back on an            │
      │  EARLIER turn?                    ✓ yes      │
      │                                              │
      │  Has any other tool already run              │
      │  THIS turn?                       ✓ no       │
      │                                              │
      │  Both true → allowed                         │
      └──────────────────────────────────────────────┘
             │
             ▼
      gate signs a token: "cancel_booking, UYO57P, valid 60s"
             │
             ▼
      ┌──────────────────────────────────────────────┐
      │  MCP TOOL SERVER   services/mcp-tools        │
      │  token valid for THIS tool + THIS booking?   │
      │  no token / forged / expired → refused,      │
      │  flight service never called                 │
      └──────────────────────────────────────────────┘
             │
             ▼
      booking cancelled.
```

The token is the gate's decision made checkable somewhere else. Before MCP the
gate and the tools were one process, so nothing could skip the gate. Once the
tools sat behind a network port, anything that reached that port could call
`cancel_booking` — the token closes that.

**Why both checks?** Each alone has a hole:

| Missing check | What goes wrong |
|---|---|
| No "read back earlier" | It looks up *and* cancels in one breath (the original bug), or cancels a booking you were never told about |
| No "nothing else ran this turn" | It checks something unrelated, then acts on a "yes" you gave turns ago |

Re-reading the *same* booking on the "yes" turn is allowed: models do it to
double-check, and blocking it once trapped a customer in an endless
"shall I go ahead?" loop.

The gate is **code, not a prompt instruction**. A model can be talked out of an
instruction. It cannot be talked out of an `if` statement.

Try it yourself: say *"cancel booking UYO57P"* as your very first message. It
will refuse and describe the booking first.

---

### Flow 3 — The flight service is down

Say the cancellation was confirmed, but the airline API is unreachable. You
already said yes. Losing your request would be the worst possible outcome.

```
  cancel_booking → Flight service → 503 Service Unavailable
                                       │
                                       ▼
                    Is this worth retrying?    errors.py
                    503 → YES (transient)
                                       │
                                       ▼
                    ┌────────────────────────────────┐
                    │  PUT IT ON THE QUEUE           │
                    │  core/queue.py → Redis         │
                    └────────────────────────────────┘
                                       │
      agent tells you: "That's queued — you don't need to call back."
      ↑ the call ENDS here. The rest happens without you.

  ─────────────────────────────────────────────────────────────

  WORKER  services/worker/app/main.py

   attempt 1 ──► 503 ✗   wait 1.9s
   attempt 2 ──► 503 ✗   wait 3.2s      ← each wait roughly doubles,
   attempt 3 ──► 503 ✗   wait 5.4s        with randomness added
   attempt 4 ──► 503 ✗   wait 14.7s
   attempt 5 ──► 503 ✗
                  │
                  ▼
            DEAD LETTER — automation gives up, a human is needed
                  │
                  │   you fix the cause, then click "Requeue"
                  ▼      on the dashboard queue page
            attempt 1 ──► 200 OK ✓   booking cancelled
```

**Why the waits grow:** if every failed job retried instantly, they'd all hammer
the recovering service at once and knock it over again. The randomness stops them
retrying in lockstep.

**A permanent error skips all of this.** A 404 "no such booking" fails on attempt
1 and is never retried — asking again cannot change the answer. That single
distinction is what `errors.py` exists for.

---

### Flow 4 — A worker dies mid-job

```
  worker takes a job
      │
      │  Redis: move job OUT of the waiting list
      │         INTO the "in progress" set, stamped with a deadline
      ▼
  worker starts working…
      │
      💀 kill -9    (crash, deploy, laptop sleeps)
         no "done", no "failed" — just silence
      │
      ▼
  60 seconds pass, the deadline expires
      │
      ▼
  SCHEDULER notices     services/worker/app/main.py
      │  "this job's lease expired — its worker is gone"
      ▼
  job goes back to the waiting list, attempt count +1
      │
      ▼
  another worker picks it up. Nothing was lost.
```

The attempt count matters: without it, a job that reliably crashes its worker
would be retried forever.

---

### Flow 5 — Following one request across everything

Every request gets an ID. That ID travels with it everywhere.

```
  Platform API
     │  generates trace id: a1b2c3…
     │  puts it in the HTTP header ──────────┐
     ▼                                        │
  AI service reads the header ◄───────────────┘
     │  now logs the SAME id
     │
     ├── span: llm.complete        6.7s
     ├── span: tool check_flight   0.07s
     │      └── MCP tool server: the trace id rides inside the
     │          MCP request itself (`_meta`), not an HTTP header
     │             └── Flight service reads the header
     │
     └── queues a job?
            │  writes the trace id INTO the job   propagation.py
            ▼
         Redis  ──── 30 seconds later ────►  Worker
                                               │  reads it back out
                                               ▼
                                     attempt spans join the SAME trace
```

Open http://localhost:16686 and you see the whole story as one picture: the call,
the model, the tools, and every retry, nested under one another.

**Why this matters:** without it, a worker error at 02:35 and a slow call at 02:34
are two separate mysteries. With it, they're one clickable line.

`make test-trace` proves it in one command.

---

### Flow 7 — A real-time call (no button)

```
  Support panel: the call orb
      │  WebRTC offer ──► Platform API (checks login, remembers who owns the call)
      │                     └──► AI service /v1/realtime/offer ──► answer
      ▼
  Audio flows both ways, peer to peer, continuously
      │
      ├─ Silero VAD: "they stopped talking" (~0.8s of quiet)
      ├─ Groq STT on that one utterance
      ├─ brain → run_turn (same flows, MCP tools, gate as a typed turn)
      └─ Piper speaks the reply, sentence by sentence
             │
             └─ caller talks over it? → playback stops at once (barge-in)
                   and if that reply was a booking readback,
                   the gate forgets it: they never heard it.
```

**The gate under barge-in.** "Read back on an earlier turn" used to mean "the
text was generated". In a live call that's not the same as "heard". The reply's
end marker only comes out of the speaker side after its audio has played, so
the brain knows whether a readback finished. If it didn't, the booking is not
confirmable, and "yes, cancel it" is refused. Verified with `make test-realtime`.

### Flow 8 — The agent rings your phone

```
  Dashboard: "Call my phone" (+91…)
      │  Platform API (checks login, remembers who placed the call)
      ▼
  AI service /v1/phone/calls ── number allow-listed? ── no ──► 403
      │ yes
      ├─ create the call row (channel "phone")
      └─ Twilio REST: ring it; once answered, stream to
             wss://<tunnel>/v1/phone/stream  + a one-time token
      ▼
  Your phone rings ─► you answer ─► Twilio opens the WebSocket
      │   cloudflared tunnel ─► 127.0.0.1:8004 (the stream, nothing else)
      ├─ X-Twilio-Signature valid?          no ─► refused (403)
      ├─ "start": token ours, for this call SID, unused?   no ─► closed
      ▼
  The Flow 7 pipeline, on 8kHz μ-law audio (barge-in, gate and all)
      │
  Dashboard polls the call's saved turns: the transcript follows along
```

**Why a second port.** Twilio connects from the internet, but this service has
no authentication of its own: anything that reaches `/v1/turn` can cancel
bookings. So the stream gets its own app and port, and the tunnel only reaches
that. Checked through the live tunnel: every other path is 404, an unsigned
stream 403.

**Why "the agent calls you".** A personal SIM can't hand its calls to software,
an Indian Twilio number needs business KYC, and calls to India must come from
outside India. So a US trial number rings a verified Indian mobile: incoming
calls are free there, and the trial credit pays (~$0.05/min).

---

### Flow 6 — What `make up` actually does

```
  make up
    │
    ├─ make vendor        copy the telemetry package into the
    │                     flight service's and tool server's build
    │                     folders (they can't reach outside them)
    │
    └─ docker compose up
         │
         ├─ postgres        ──► waits until it answers
         ├─ redis           ──► waits until it answers
         ├─ flight-mock     ──► needs postgres + jaeger first
         ├─ mcp-tools       ──► needs flight-mock; 127.0.0.1 only
         ├─ jaeger          traces
         ├─ prometheus      numbers
         ├─ grafana         charts (already wired up)
         ├─ pgweb           browse the database
         └─ redisinsight    browse Redis

  Then, in separate terminals, on your Mac (not Docker — they need the GPU):

     make worker    the background job runner
     make ai        the voice brain
     make api       the front door
     make web       the dashboard  →  http://localhost:3001
```

---

## Where to start reading the code

If you want to actually understand it, read in this order:

| # | File | Why |
|---|---|---|
| 1 | `services/ai/app/orchestrator/turn.py` | The heart. One conversation turn, start to finish, including the safety gate. |
| 2 | `packages/queue-py/voiceops_queue/consumer.py` | The hardest code here. Atomic reservation, leases, crash recovery. |
| 3 | `services/ai/app/tools/mcp.py` then `services/mcp-tools/app/server.py` | How the AI reaches its tools, and what stops anything else from using them. |
| 4 | `services/api/src/auth/rbac.ts` | Tiny, and the whole permission model is visible at once. |
| 5 | `docs/decisions/` | Six short notes on the six least obvious choices. |

Then `PROGRESS.md` for the story of how it got built — including the bugs, which
is where most of the real learning is.