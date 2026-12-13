#!/usr/bin/env bash
#
# (Re)start the production stack. Runs ON the server, in /opt/voiceops:
#
#     deploy.sh build    # build the images here (make server-deploy, the manual path)
#     deploy.sh pull     # pull IMAGE_TAG from GHCR (pull-deploy.sh, the automatic path)
#
# Order matters: images are built or pulled while the old containers keep
# serving, then pending migrations run, and only if they succeed are the apps
# replaced. A failed build, pull or migration stops here with the previous
# version still up.
set -euo pipefail
cd "$(dirname "$0")/../.."
MODE=${1:-build}
case "$MODE" in
  build) ;;
  pull) [ -n "${IMAGE_TAG:-}" ] || { echo "pull mode needs IMAGE_TAG (e.g. sha-<commit>)"; exit 1; } ;;
  *) echo "usage: deploy.sh [build|pull]"; exit 1 ;;
esac

# One deploy at a time: the timer and a manual deploy must never interleave.
if command -v flock >/dev/null; then
  exec 9>/tmp/voiceops-deploy.lock
  flock -n 9 || { echo "another deploy is running"; exit 1; }
fi

# Overridable only to rehearse on a laptop next to the dev stack.
PROJECT=${PROJECT:-voiceops}
ENV_FILE=${ENV_FILE:-deploy/.env}
dc() { docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f deploy/compose.yml "$@"; }
[ -f "$ENV_FILE" ] || { echo "no $ENV_FILE (make server-env)"; exit 1; }
chmod 600 "$ENV_FILE"
say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

if [ "$MODE" = pull ]; then
  say "Pull images $IMAGE_TAG (the running stack keeps serving meanwhile)"
  dc --profile tools pull --quiet
else
  say "Build images (the running stack keeps serving meanwhile)"
  dc --profile tools build
fi

say "Migrate"
dc run --rm setup

say "Start / replace containers"
dc up -d --remove-orphans --wait --wait-timeout 300

say "Status"
dc ps --format 'table {{.Service}}\t{{.Status}}'

say "Clean up: unused images older than 3 days, build cache over 5 GB"
# Older releases stay on GHCR, so a rollback just pulls them again.
docker image prune -af --filter until=72h >/dev/null
docker builder prune -f --keep-storage 5GB >/dev/null
df -h / | tail -1
