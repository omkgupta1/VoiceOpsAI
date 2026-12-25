# Deployment

VoiceOps runs in production on **one Azure VM** (Standard_B2als_v2: 2 vCPU,
4 GB, India South Central / Hyderabad) at **https://voice-ops.live**, as a
docker compose stack behind Caddy. Everything for it lives in [`deploy/`](../deploy).

```
browser ──HTTPS──▶ Caddy :443 ──┬─ /api/*  → api   (Fastify)
                                 └─ /*      → web   (Next.js standalone)
          ──UDP (call audio)──▶ ai, on the host network
                                 api → ai → mcp-tools → flight-mock → Postgres
                                 worker ↔ Redis, flight-mock
                                 everything → Jaeger (traces, in memory)
```

## Files

| File | What it is |
|---|---|
| `deploy/compose.yml` | The whole production stack. Images by registry name (`ghcr.io/omkgupta1/voiceops-*`), each with a `build:` so the same file builds them locally. |
| `deploy/Caddyfile` | HTTPS (Let's Encrypt, automatic), routing, security headers, `www` → apex redirect. |
| `deploy/.env.example` | Every setting the stack reads. The real `deploy/.env` is filled in from 1Password, copied to the server with `make server-env`, and never committed. |
| `deploy/setup.Dockerfile` | One-off database jobs: migrations, reference data, seed, demo logins. |
| `services/*/Dockerfile` | One image per service. `ai`, `worker` and `setup` build from the repo root (they need `packages/`); the rest from their own folder. |
| `.dockerignore` | Keeps every `.env` (at any depth, so the server's `deploy/.env` too), keys, models, `node_modules` and `.git` out of every root-context image. |
| `deploy/azure/create-vm.sh` | Creates the resource group, firewall, static IP and VM. Re-runnable. |
| `deploy/server/bootstrap.sh` | One-time server prep: Docker, swap, SSH keys-only, automatic security updates. |
| `deploy/server/deploy.sh` | On the server: build, migrate, replace containers, prune. |
| `deploy/server/first-run.sh` | On the server, once: reference data, real flights, demo data. |
| `deploy/rsync-exclude.txt` | What the code copy to the server leaves out. |

## Design decisions

**One origin.** The browser calls `/api/...` on the same host that serves the
pages; Caddy splits the traffic. No CORS, one certificate, and the web image
has no API hostname baked into it (`NEXT_PUBLIC_API_URL` is built empty).

**HTTPS is a hard requirement, not polish.** Browsers only grant the
microphone to secure pages, so without it there are no voice calls.

**`ai` runs on the host network.** Browser calls are WebRTC, and their audio is
UDP straight between the browser and the AI service, on ports chosen per call.
Docker can't publish a range like that cheaply, so the container shares the
host's network stack. What that changes:

- It reaches Postgres, Redis, the tool server and Jaeger on `127.0.0.1`. Those
  publish **loopback-only** ports for it (`127.0.0.1:5432`, etc.), never public ones.
- It listens on `172.30.0.1`, the gateway of the compose network (a fixed
  subnet, set in the file), so the API container can reach it but the
  internet can't, even if the cloud firewall were misconfigured.
- It needs STUN (`WEBRTC_ICE_SERVERS`). An Azure VM only knows its private
  address; the public IP is NAT'd onto it. Without STUN it would offer the
  browser an unreachable address and calls would connect with no audio. The
  browser side uses STUN too.

**Migrations are a separate step, before the apps.** `docker compose run --rm
setup` applies pending migrations; if one fails, the deploy stops and the old
version keeps serving. The apps never migrate on startup, so there is no race
between services and no crash loop from a bad migration.

**Jaeger stays.** The admin console's Traces page reads Jaeger's query API, so
production keeps it: in memory, capped at 20,000 traces, not published.

**Bounded everything.** Each container has a memory limit (they sum to about
the VM's 4 GB, but they're caps, not reservations: measured idle use is about
720 MB in total, and a voice call adds a few hundred MB inside `ai`),
logs rotate at 3 × 10 MB per container, and `restart: unless-stopped` brings
the stack back after a reboot.

**Non-root, pinned.** Every app image runs as an unprivileged user. Piper's
voice is downloaded from a tagged release and checked against a SHA-256, so a
changed file fails the build rather than changing how the agent sounds.

**Phone calls are "coming soon".** Production has no Twilio credentials (the
trial blocks real calls); the phone stream isn't routed. The phone status
endpoint returns `coming_soon: true` and the support page shows a "Phone · Soon"
tab that points to the browser call and chat instead.

## Public demo mode

The site is a public demo where everyone shares the same logins. `DEMO_MODE=true`
(the production default in compose) switches on the following:

- **Locked accounts.** Changing a password, a name, a phone number, or a
  user's role or active flag returns `403 DEMO_ACCOUNT_LOCKED`, so one visitor
  can't lock everyone else out. Saving preferences still works. The profile page
  greys those fields out and says why.
- **Nightly reset.** Every night at `DEMO_RESET_HOUR_IST` (default 3:00 IST),
  the worker's scheduler enqueues `reset_demo`. The idempotency key
  `reset_demo:YYYY-MM-DD` makes it run once a day.
  - The job runs `scripts/demo_reset.py`, which deletes tickets, calls and
    bookings (refunds cascade).
  - It then asks flight-mock to **restock**: new bookings on the flights
    already stored, including the past 14 days, with no AirLabs calls.
  - It re-runs the demo-account steps, which reset passwords, active flags,
    preferences, trips, refunds and tickets.
  - It writes a `demo.reset` audit row.
  - It runs as a subprocess, so the fixed random seed gives the same demo every
    night.
- **Reset button.** Admins also get a "Reset demo data" button on the overview
  page (`POST /api/admin/demo/reset`). It has a 10-minute global cooldown in
  Redis, and both the request and the run are audited.
- **Header pill.** "Public demo · resets nightly at 3:00 IST" is driven by the
  public `GET /api/meta`.

**Usage limits** (Redis fixed windows, per user unless noted). They protect the
Groq quota and the 2-vCPU server:

| Limit | Production default | Variable |
|---|---|---|
| Agent messages (chat and spoken turns) | 100 per hour | `LIMIT_TURNS_PER_HOUR` |
| Voice calls started | 15 per hour | `LIMIT_CALLS_PER_HOUR` |
| Logins, per IP address | 10 per minute | `LIMIT_LOGINS_PER_MINUTE` |
| Length of one voice call | 10 minutes, then the agent hangs up | `REALTIME_MAX_CALL_SEC` |

A limit of `0` turns it off, which is the local default so tests and dev aren't
throttled. Going over a limit returns `429 RATE_LIMITED` with `Retry-After`
and a readable message. If Redis is down the limits **fail open**: the demo
keeps working without limits instead of refusing everyone. The API also
refuses to start with `ENV=production` and the dev JWT secret.

## Policy search in production

The server needs the four `AZURE_*` values in `deploy/.env`. Without them it runs
as before and the agent says it can't check the policies.

```bash
ENV_FILE=deploy/.env deploy/azure/create-rag.sh   # fills them in; creates nothing twice
make server-env                                   # copies deploy/.env to the server
```

The next deploy picks them up. The index is shared with local development, so
after editing `policies/`, run `make policy-index` from your machine. The search
admin key it uses is deliberately not sent to the server.

## Trying the production stack locally

Runs next to the dev stack, on other ports, with throwaway secrets:

```bash
cp deploy/.env.example /tmp/prodtest.env   # then edit it:
#   DOMAIN=localhost, HTTP_PORT=8080, HTTPS_PORT=8443,
#   PG_HOST_PORT=15432, REDIS_HOST_PORT=16379, MCP_HOST_PORT=18003,
#   OTLP_HOST_PORT=14318, four `openssl rand -hex 32` secrets, GROQ_API_KEY
make prod-build PROD_ENV=/tmp/prodtest.env
make prod-up    PROD_ENV=/tmp/prodtest.env
docker compose -p voiceops-prodtest --env-file /tmp/prodtest.env -f deploy/compose.yml \
  run --rm setup scripts/load_reference.py      # then seed.py, demo_accounts.py
open https://localhost:8443                     # Caddy's local CA: accept the warning
make prod-down  PROD_ENV=/tmp/prodtest.env
```

On Docker Desktop, browser voice calls won't connect in this setup (the
containers live in Docker's VM, whose UDP ports the Mac browser can't reach).
Chat, audio turns and every portal work. Voice calls are verified on the server.

## The production server

One Azure VM: `Standard_B2als_v2` (2 vCPU AMD, 4 GB) running Ubuntu 24.04 in
`indiasouthcentral` (Hyderabad), with a 64 GB Standard SSD and a static IP.
Rough cost: about $36 a month (VM ~$27, disk ~$5, IP ~$4) out of the $100
student credit.

**Firewall (Azure NSG).** Everything inbound is denied except:

| Port | From | Why |
|---|---|---|
| 22/tcp | the admin's IP only | SSH. Deploys are pull-based (phase 4), so GitHub never needs it |
| 80/tcp | anywhere | Let's Encrypt challenge, redirect to HTTPS |
| 443/tcp+udp | anywhere | HTTPS, HTTP/3 |
| 32768–60999/udp | anywhere | Voice-call audio (WebRTC) |

The UDP range is wide because aiortc binds a random port per call from Linux's
ephemeral range and has no setting to narrow it. Nothing else listens on UDP
there.

If the admin's IP changes (a new network, or the ISP rotating it), SSH times
out. Run `make server-allow-me`: it points the `ssh-from-admin` rule at the
current IP. The portal's serial console is the fallback.

**First deploy, step by step** (from the Mac, in the repo):

```bash
az login                                    # Azure for Students
deploy/azure/create-vm.sh                   # prints the IP and the DNS records
# Name.com: A @ → IP, A www → IP
make server-bootstrap VM_HOST=<ip>          # Docker, swap, SSH keys-only, auto updates
cp deploy/.env.example deploy/.env          # fill in from 1Password; never committed
make server-env VM_HOST=<ip>                # copies it, mode 600
make server-deploy VM_HOST=<ip>             # copy code → build on the VM → migrate → up
make server-first-run VM_HOST=<ip>          # reference data, real flights, demo data
```

Once DNS resolves, `VM_HOST` can be left out (it defaults to the domain).

Measured on the first deploy: the images build in about 3.5 minutes on the VM,
and a redeploy where only the web app changed took 1.5 minutes. The whole stack
uses about 830 MB of RAM at idle.

**Testing from a network with a TLS-intercepting firewall** (some college and
office networks) gives certificate errors and 403s that come from the firewall,
not the server. Check the certificate's issuer first, or test from a phone on
mobile data.
Later deploys are just `make server-deploy` until phase 4 automates them.

- **Images are built on the server** (native amd64) from a copy of the working
  tree. `deploy/rsync-exclude.txt` keeps secrets, `.git`, models and caches
  out; about 4 MB goes over.
- `deploy/server/deploy.sh` builds while the old containers keep serving, then
  migrates, then replaces the containers. A failed build or migration leaves the
  old version running.
- `first-run.sh` refuses to run on a database that already has customers.

## Automatic deploys (continuous deployment)

A push to `main` goes live by itself, about 5 minutes after CI passes:

1. **CI** (`.github/workflows/ci.yml`) runs lint, unit, integration and build.
   Only if all of them pass does the `publish` job push 7 amd64 images to GHCR
   as `ghcr.io/omkgupta1/voiceops-<svc>:sha-<commit>` (and `:main`).
2. **The server** runs `voiceops-deploy.timer` every 5 minutes, which starts
   `deploy/server/pull-deploy.sh`. It:
   - asks GitHub which commit `main` is at (public repo, so no credentials);
   - skips if that commit is already live, or failed before;
   - waits until **all 7** images for that commit exist;
   - checks out that commit's files, so the compose file and images always
     match;
   - runs `deploy.sh pull`: pull, migrate, replace.

   The live commit is in `/var/lib/voiceops/deployed`.

**Why pull, not push:** GitHub never gets SSH access to the server, so port 22
stays limited to the admin's IP. The images are public, so the server needs no
token either.

**Watching it:** `make server-releases` shows the live commit and the last
runs. On the server: `journalctl -u voiceops-deploy -f`.

**Rolling back:** on the server, run
`deploy/server/pull-deploy.sh <full commit sha>`. Old images stay on GHCR. A
newer push to `main` will roll forward again; to hold a rollback, stop the
timer with `sudo systemctl stop voiceops-deploy.timer`.

**A failed deploy** (bad migration, unhealthy container) leaves the previous
version serving. The commit goes into `/var/lib/voiceops/failed` and isn't
retried every 5 minutes; the next push is tried normally.

**Manual deploys still work** (`make server-deploy`: rsync and build on the
VM) for emergencies. The next push to `main` replaces them. A lock file keeps
a manual deploy and the timer from running at the same time.

**One-time setup after the first publish:** GHCR creates new packages as
*private*. On GitHub, open Packages, then each `voiceops-*` package → Package
settings → Change visibility → Public (7 packages). Until then the server logs
"waiting for CI to publish its images".

## Status

| Phase | What | State |
|---|---|---|
| 0 | Accounts, secrets, region and VM choice | done |
| 1 | Images, production compose, Caddy, local verification | done |
| 2 | Hardening: rate limits, demo-data reset, "coming soon" phone button | done |
| 3 | Create the VM, firewall, DNS, first deploy | done: live at https://voice-ops.live (2026-12-14) |
| 4 | GitHub Actions: test → build → push to GHCR → pull-based deploy | built and tested on the server; goes live with the first push |
| 5 | New Relic + Sentry, backups, uptime check | skipped for now (optional) |
| 6 | Verify from outside: phone on mobile data, voice call, load test | |
