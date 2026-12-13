#!/usr/bin/env bash
#
# Fill an EMPTY production database, once, after the first deploy. Runs ON the
# server:
#
#     make server-first-run
#
#   1. Reference data: airports, airlines and routes (downloaded, public data).
#   2. Sample data + customers (seed.py). DESTRUCTIVE, hence the guard below.
#   3. One real-flight sync from AirLabs, now. The worker already synced when
#      it started, but seed.py truncates `flights`, which wipes that sync, and
#      the next scheduled one is up to 8 hours away. Costs 10 of the month's
#      950 queries.
#   4. The demo reset: bookings on those real flights, demo logins, refunds,
#      tickets. The same job that runs every night.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Overridable only to rehearse on a laptop next to the dev stack.
PROJECT=${PROJECT:-voiceops}
ENV_FILE=${ENV_FILE:-deploy/.env}
dc() { docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f deploy/compose.yml "$@"; }
say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
py() { dc run --rm -T setup -c "$1"; }

customers=$(py "
import os, psycopg
with psycopg.connect(os.environ['DATABASE_URL']) as c:
    print(c.execute('SELECT count(*) FROM customers').fetchone()[0])" | tail -1)
if [ "$customers" != 0 ] && [ "${FORCE:-}" != 1 ]; then
  echo "The database already has $customers customers. This script is for an empty one."
  echo "To start the demo over use the admin 'Reset demo data' button (or scripts/demo_reset.py)."
  exit 1
fi

say "Reference data"
dc run --rm setup scripts/load_reference.py

say "Sample data and customers"
dc run --rm setup scripts/seed.py

say "Real flights from AirLabs"
py "
import httpx
print(httpx.post('http://flight-mock:8002/admin/flights/sync', timeout=120).text)
s = httpx.get('http://flight-mock:8002/admin/flights/sync', timeout=10).json()
print('upcoming real flights:', s['upcoming_real_flights'], '· AirLabs usage:', s.get('usage'))
if not s['upcoming_real_flights']:
    raise SystemExit('no real flights: check AIRLABS_API_KEY and: docker compose logs flight-mock')"

say "Demo data"
dc run --rm setup scripts/demo_reset.py
