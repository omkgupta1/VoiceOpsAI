#!/usr/bin/env bash
#
# Continuous deployment, the server's half. Run every 5 minutes by
# voiceops-deploy.timer (deploy/server/systemd/), as the app user:
#
#   1. Ask GitHub which commit `main` is at (the repo is public: no credentials).
#   2. Nothing to do if that commit is already live, or failed before.
#   3. Wait until CI has published ALL its images, `sha-<commit>` on GHCR.
#      CI only publishes after every check passed, so this is also the "tests
#      are green" signal.
#   4. Check out that commit's files (compose file, Caddyfile, scripts), so
#      config and images always come from the same commit.
#   5. deploy.sh pull: pull, migrate, replace. Record the result.
#
# By hand (as the app user, on the server):
#     deploy/server/pull-deploy.sh             # what the timer does
#     deploy/server/pull-deploy.sh <commit>    # deploy or roll back to a specific commit
#     journalctl -u voiceops-deploy -n 50      # what it did
#
# The body is one function, called on the last line: bash has then read the
# whole script before step 4 can replace this file on disk.
set -euo pipefail

main() {
  local repo_url=${REPO_URL:-https://github.com/omkgupta1/VoiceOpsAI.git}
  local registry=${IMAGE_REGISTRY_OVERRIDE:-ghcr.io/omkgupta1}
  local images="web api ai worker flight-mock mcp-tools setup"
  local state=${STATE_DIR:-/var/lib/voiceops}
  local manual=${1:-}

  cd "$(dirname "$0")/../.."
  mkdir -p "$state"
  [ -d .git ] || { git init -q; git remote add origin "$repo_url"; }

  local target
  if [ -n "$manual" ]; then
    target=$(git ls-remote origin | awk -v p="$manual" 'index($1, p) == 1 {print $1; exit}')
    [ -n "$target" ] || target=$manual          # an older commit no branch points at
  else
    target=$(git ls-remote origin refs/heads/main | cut -f1)
  fi
  [[ "$target" =~ ^[0-9a-f]{40}$ ]] || { echo "need a full 40-character commit, got '$target'"; return 1; }
  local short=${target:0:7}

  if [ -z "$manual" ]; then
    [ "$target" = "$(cat "$state/deployed" 2>/dev/null)" ] && return 0
    if [ "$target" = "$(cat "$state/failed" 2>/dev/null)" ]; then
      echo "main is at $short, which failed to deploy before; waiting for a new commit"
      return 0
    fi
  fi

  local img
  for img in $images; do
    if ! docker manifest inspect "$registry/voiceops-$img:sha-$target" >/dev/null 2>&1; then
      echo "main is at $short; waiting for CI to publish its images ($img not there yet)"
      return 0
    fi
  done

  echo "deploying $short"
  git fetch -q --depth 1 origin "$target"
  git -c advice.detachedHead=false checkout -q -f FETCH_HEAD

  if IMAGE_REGISTRY=$registry IMAGE_TAG="sha-$target" deploy/server/deploy.sh pull; then
    echo "$target" > "$state/deployed"
    rm -f "$state/failed"
    echo "deployed $short"
  else
    echo "$target" > "$state/failed"
    echo "deploy of $short FAILED; the previous version is still serving"
    return 1
  fi
}

main "$@"; exit
