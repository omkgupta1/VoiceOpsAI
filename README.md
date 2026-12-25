# VoiceOps AI

A self-healing voice support platform for flight servicing: speech in, speech out, with
an LLM choosing and calling real backend tools — backed by a Redis priority queue, an
exponential-backoff retry engine, PostgreSQL analytics, an operations dashboard, and
automated failure remediation.

Built from scratch as a learning project. See [overview.md](overview.md) for the full
vision and [PROGRESS.md](PROGRESS.md) for what actually works today.

## Quickstart

```bash
make setup     # create .env from the template, then fill in the two MCP secrets (see .env.example)
make models    # download Whisper + Piper models (~670MB)
make up        # start Postgres, Redis, the flight service, the MCP tool server and the admin UIs
make migrate   # apply the SQL schema
make seed      # load sample data
make doctor    # verify the whole toolchain
```

Run the services with `make ai`, `make worker`, `make api` and `make web`, then
open http://localhost:3001 and sign in with one click as a demo traveller,
supervisor or admin (password `voiceops123`; `make demo` creates them). Each role
gets its own portal: **My Trips** for travellers, **Support Desk** for
supervisors, **Control Tower** for admins ([docs/dashboard.md](docs/dashboard.md)).
Under **Talk to us** / **Support console**: **Voice call** to talk hands-free
(interrupt the agent any time), **Call my phone** to have the agent ring you
(needs Twilio keys and `PHONE_ALLOWED_NUMBERS` in `.env`, plus `make tunnel`),
or **Chat**.

Then open [the flight API docs](http://localhost:8002/docs),
[pgweb](http://localhost:8081) and [RedisInsight](http://localhost:5540).
`make help` lists every command.

Break things on purpose with `make chaos S=flaky` — see [docs/chaos.md](docs/chaos.md).

## Prerequisites

Docker Desktop, plus `brew install fnm uv ollama whisper-cpp` and
`uv tool install piper-tts`. `make doctor` tells you what is missing.

## Design in one diagram

```
Browser mic ──WebRTC (Pipecat: VAD, barge-in)──► AI service ──► STT ──► LLM (tool calling) ──► TTS ──► audio back
                      │                                  │
                      │                                  └──► MCP tool server ──► Flight service (mock, chaos-injectable)
                      ▼
              Redis priority queue ──► Worker + Scheduler ──► retry / backoff / DLQ
                      │                        │
                      ▼                        ▼
              Node platform API ──────────► PostgreSQL ──────► Dashboard (Next.js)
```

Everything runs locally first, then on a local `kind` cluster, then on AWS.

## Repository layout

| Path | Contents |
|---|---|
| `services/ai/` | FastAPI — providers, tools, flows, turn orchestrator |
| `services/api/` | Fastify + TypeScript — REST, auth, RBAC |
| `services/worker/` | Python — queue consumer, scheduler, retry engine |
| `services/mcp-tools/` | The agent's 10 tools as an MCP server — bearer secret, Host/Origin checks, gate-signed tokens for cancel/reschedule |
| `policies/` | The fictional airline's rules, the only source for policy answers ([ADR 0007](docs/decisions/0007-policy-answers-are-checked-by-code.md)) |
| `services/flight-mock/` | Fake airline backend with an injectable chaos engine |
| `services/web/` | Next.js: landing page and the three role portals |
| `db/migrations/` | Raw SQL — the single source of truth for the schema |
| `docs/` | Architecture, queue protocol, runbook, decision records |
| `infra/` | Docker, Kubernetes, Terraform, Lambda |

## AI providers

Each layer is swappable via `.env`, with a free local option and a free hosted option:

| Layer | `local` | Hosted |
|---|---|---|
| STT | whisper.cpp (Metal) | **Groq `whisper-large-v3` + vocabulary prompt (default)** |
| LLM | Ollama `qwen2.5:7b-instruct` | **Groq `openai/gpt-oss-120b` (default), falling back to `gpt-oss-20b` when rate-limited**, or Gemini Flash |
| TTS | Piper | Gemini TTS |

> Ollama and whisper.cpp run **natively on the host**, not in Docker — Docker Desktop on
> macOS has no Metal passthrough. Containers reach them via `host.docker.internal`.
