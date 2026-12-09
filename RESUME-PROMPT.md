# Resume prompt — VoiceOps AI

Paste everything in the block below into an LLM, then add the job description
you're applying to. Every number in it was measured from the repo, not estimated.

---

```
You are helping me write resume bullets for a software project. Below are the
full facts. Do not invent metrics, users, scale, or business impact that is not
listed here.

IMPORTANT CONTEXT: this is a personal engineering project built for learning. It
has no real users and was never deployed to production. Do NOT write bullets
implying production traffic, customers, revenue, or team leadership. Every
number below is a real measurement from the codebase or a benchmark I ran
locally — use those, and nothing else.

=== WHAT IT IS ===

VoiceOps AI — a self-healing voice support platform for airline customer
service. A caller speaks into a browser; a local LLM transcribes, decides which
backend tool to call, executes it against a flight API, and speaks the answer
back. When a downstream service fails, confirmed work is handed to a
hand-built Redis job queue that retries with exponential backoff and recovers
from worker crashes, so the caller never has to phone back.

Built solo, from an empty repo, across 10 of 13 planned phases.

=== ARCHITECTURE: 6 SERVICES ===

1. Next.js 15 + React 19 + Tailwind v4 dashboard (operator UI, 5 screens)
2. Node 22 + Fastify + TypeScript platform API (auth, RBAC, the only public entry point)
3. Python 3.12 + FastAPI AI service (STT -> LLM tool-calling -> TTS orchestration)
4. Python FastAPI mock flight service with a runtime-controllable chaos engine
5. Python queue worker + scheduler (retry engine, crash recovery)
6. PostgreSQL 16 + Redis 7, plus Jaeger, Prometheus and Grafana

Two shared Python packages: a hand-built queue library and a telemetry library.

=== SCALE (measured) ===

- ~12,500 lines of application code + ~4,200 lines of documentation
- Python 8,278 lines / TypeScript 1,778 / React TSX 1,705 / SQL 444
- 14 PostgreSQL tables, 11 enum types, 35 indexes, 6 raw-SQL migrations
- 17 REST endpoints on the platform API; 15 on the flight service
- 131 automated tests across 6 suites
- 42 Makefile targets; 10 documentation files; 6 architecture decision records

=== AI / VOICE PIPELINE ===

- 9 LLM tools (flight status, booking lookup, cancel, reschedule, refunds,
  live weather, live aircraft position, escalation)
- Provider-abstraction layer: 3 protocols (STT/LLM/TTS) with 6 implementations,
  swappable by environment variable — whisper.cpp, Groq Whisper, Ollama
  (qwen2.5:7b-instruct), Groq Llama, Gemini, Piper TTS
- Runs entirely on free/local models: $0 API cost
- Configurable conversation flows as a soft state machine in YAML; each state
  narrows which tools the model may call

MEASURED RESULTS (eval harness I built, 16-case suite, multiple runs):
- Tool-selection accuracy 73% -> 81% by scoping tools per conversation state
- 69% -> 92% after diagnosing that the cost was tool DISTINGUISHABILITY,
  not tool count
- Cut the system prompt to 591 characters after measuring that a 1,400-char
  prompt caused the 7B model to narrate instead of calling tools
- Ablation showed injecting one line of state context cost 12-28% accuracy
- Latency breakdown: LLM 6.7s of a 10.3s turn (~65%); speech-to-text ~500ms;
  the actual flight lookup 30ms

=== RELIABILITY ENGINEERING (the core of the project) ===

Redis priority queue built by hand from raw primitives (no BullMQ/Celery):
- 3 priority levels with atomic fan-in
- 3 Lua scripts for atomic reserve / promote / reap
- Visibility-timeout leases (60s) + reaper thread = crash recovery; verified by
  kill -9'ing a worker mid-job and watching another finish it
- Equal-jitter exponential backoff, capped, max 5 attempts — measured curve
  1.9s -> 3.2s -> 5.4s -> 14.7s
- Dead-letter queue with operator requeue from the dashboard
- Idempotency keys (SET NX) preventing duplicate booking cancellations
- Error taxonomy with strict precedence (known code > HTTP status > upstream
  hint) so permanent failures fail on attempt 1 instead of burning 5

Chaos engineering: 7 injectable failure scenarios (flaky, hard down, slow,
rate-limited, timeouts, corrupt payloads, healthy) toggled at runtime, used to
prove the retry path end-to-end.

=== SAFETY ===

Built a structural confirmation gate after the agent cancelled a real booking
unprompted on the first turn. A mutating tool now runs only if BOTH: (1) the
booking's details were read back on an earlier turn, and (2) no other tool has
run in the current turn. Enforced in code, not in the prompt, because a model
can be argued out of an instruction but not out of an if-statement. Covered by
8 regression tests using a scripted LLM.

=== OBSERVABILITY ===

- OpenTelemetry distributed tracing across all 5 services
- Solved trace propagation across Redis: trace context is serialised into the
  job so a retry running 30s later in another process joins the originating
  call's trace. One verified retry storm = 88 spans under a single root,
  spanning ~40 seconds and 3 processes
- 13 Prometheus metrics, 10-panel Grafana dashboard provisioned from git
- trace_id stamped on every log line in all 4 services + returned as an
  x-trace-id response header
- Auto-instrumentation for HTTP/SQL/Redis; hand-written spans for the voice
  stages, tool calls and job attempts

=== SECURITY / ACCESS CONTROL ===

- JWT auth with a 4-role x 10-permission RBAC matrix (USER, CX_AGENT,
  SUPERVISOR, ADMIN), verified exhaustively by 52 tests
- The AI service binds loopback-only and is unreachable from the internet — it
  holds the confirmation gate and has no notion of caller identity

=== TESTING + CI/CD ===

- 131 tests: 37 queue (incl. 10 against real Redis), 27 AI service, 52 RBAC
  matrix, 15 API HTTP-lifecycle tests
- GitHub Actions: 4 parallel jobs (lint, unit, integration, Docker build) using
  service containers for Postgres and Redis
- Separate nightly workflow measuring real tool-selection accuracy against a
  hosted model — informational so a bad run never blocks a merge
- k6 load test: p95 read latency 7ms at 30 concurrent virtual users, 0% errors
- Ruff + TypeScript strict typechecking across 5 packages

=== REAL DATA ===

Integrated 3 live public data sources: OpenFlights (7,000+ airports, airlines,
routes), NOAA METAR (live airport weather), OpenSky Network (live ADS-B aircraft
positions), including IATA<->ICAO code bridging.

=== NOTABLE BUGS I FOUND AND FIXED ===

- An HTTP 500 from an unhandled UUID parse error was being classified as
  RETRYABLE, meaning a permanently malformed request would be retried with
  backoff until the attempt cap. Found twice, in two services; fixed both with
  edge validation returning 400.
- Full-jitter backoff burned all 5 attempts in ~5 seconds, giving the failing
  service no recovery window. Switched to equal jitter.
- Tailwind v4 removed the v3 `text-[--var]` shorthand; 91 usages were compiling
  to invalid CSS that the browser silently discarded. Found by reading the
  compiled stylesheet, not the source.
- A blocking time.sleep() inside an async function was stalling the event loop.
- Telemetry setup bound a metrics port at import time, making the module
  un-importable while another instance ran.

=== SKILLS DEMONSTRATED ===

Distributed systems, queue design, reliability/retry engineering, chaos
engineering, LLM tool-calling and prompt evaluation, OpenTelemetry, Prometheus,
Docker Compose, PostgreSQL schema design, raw SQL, RBAC/JWT, React, CI/CD,
Python, TypeScript, technical writing.

=== WHAT I WANT ===

Write 4-6 resume bullets. Rules:
- Lead each with a strong action verb and include a concrete number
- Prioritise the reliability/queue work and the measured AI evaluation results —
  those are the most technically differentiating
- One line max per bullet where possible, two at most
- No buzzword padding, no "leveraged", no invented business impact
- Match the vocabulary of the job description I paste next

Then give me:
(a) a 2-sentence project description for the top of the project section
(b) a one-line version for a LinkedIn headline or portfolio card
```

---

## Numbers you can defend in an interview

These are the ones worth knowing cold, because an interviewer will ask "how do
you know?":

| Claim | How it was measured |
|---|---|
| Tool selection 73% → 81% → 92% | `make eval RUNS=3 MODE=compare`, 16-case suite |
| LLM is 65% of turn latency | Jaeger trace: 6.7s of a 10.3s turn |
| Backoff 1.9s → 3.2s → 5.4s → 14.7s | Worker logs during a real `hard_down` chaos run |
| 88 spans in one trace | Jaeger API, one confirmed cancellation + 5 retries |
| p95 7ms at 30 VUs | `make test-load` |
| 131 tests | `make test` — 6 suites |

## One honest caution

Do not let the generated bullets imply production traffic or users. The strongest
version of this project on a resume is the truthful one: you built a distributed
system with real failure handling, measured it, and can explain every number.
That beats an inflated claim you get caught on in the first five minutes.

If asked "what was hardest?", the best answer in this repo is the trace
propagation across Redis or the confirmation gate — both have a real story:
something broke, you diagnosed it, and the fix was structural.
