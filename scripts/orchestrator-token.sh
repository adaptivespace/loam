#!/usr/bin/env bash
# Issue the orchestrator token (docs/OPERATIONS.md H1). loam issues it, it's stored as LOAM_ORCHESTRATOR_TOKEN in
# /loam/agents (folder created if missing), and it's tested on /api/v1/runs/due. It never reaches the terminal.
# Safe to run again: a stored token that works is kept. One that doesn't (revoked in Settings → Agents) is
# replaced after asking. Once the orchestrator is switched on (docs/OPERATIONS.md H14), it's started with the stored token either way:
# compose recreates it only when that changed, so a token replaced by hand reaches it too.
#
# Usage: scripts/orchestrator-token.sh [--yes]
#   --yes   replace a stored token that no longer works without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

VAR=LOAM_ORCHESTRATOR_TOKEN
case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need curl
need_running
need_url
need_secrets

works() { # the stored token lists due runs. The header goes to curl on stdin, so the token isn't in its arguments.
  local code
  # shellcheck disable=SC2016
  code=$(unset "$VAR"; run_with_secrets "$SECRET_ROOT/agents" sh -c \
    'printf "Authorization: Bearer %s\n" "$(printenv "$1")" | curl -s -o /dev/null -H @- -w "%{http_code}" --max-time 10 "$2/api/v1/runs/due"' \
    sh "$VAR" "$URL" 2>/dev/null || true)
  [ "$code" = 200 ]
}

restart() { # the orchestrator, switched on, with the stored token; compose leaves it alone if that didn't change
  step "The orchestrator runs with it"
  compose_orchestrator up -d orchestrator
  orchestrator_stays_up || fail "$ORCHESTRATOR doesn't stay up with $VAR"
}

ensure_folder "$SECRET_ROOT" agents
if has_secret "$SECRET_ROOT/agents" "$VAR"; then
  if works; then
    if orchestrator_on; then
      restart
      ok "$VAR in $(where "$SECRET_ROOT/agents") works, and the orchestrator runs with it; nothing else changed"
      exit 0
    fi
    ok "$VAR in $(where "$SECRET_ROOT/agents") works; nothing changed"
    exit 0
  fi
  confirm "$VAR in $(where "$SECRET_ROOT/agents") doesn't work at $URL (revoked?). Issue a new one and replace it?"
fi

step "Issuing an orchestrator token"
token=$(docker exec "$CONTAINER" loam orchestrator-token) || fail "loam orchestrator-token failed (error above)"
[[ $token =~ ^loamorch_[A-Za-z0-9]{32}$ ]] || fail "loam didn't answer with an orchestrator token; nothing stored"
set_secret "$SECRET_ROOT/agents" "$VAR" "$token"

step "Testing it"
works || fail "$URL/api/v1/runs/due refused $VAR; check Settings → Agents → Orchestrator, then run this again"
if orchestrator_on; then
  restart
  ok "$VAR is stored in $(where "$SECRET_ROOT/agents") and lists due runs; the orchestrator runs with it"
  exit 0
fi
ok "$VAR is stored in $(where "$SECRET_ROOT/agents") and lists due runs; scripts/orchestrator-switch.sh starts the orchestrator with it (docs/OPERATIONS.md H14)"
