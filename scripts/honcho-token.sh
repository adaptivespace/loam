#!/usr/bin/env bash
# Store a Honcho key for agents' memory (docs/OPERATIONS.md L1). loam reaches Honcho with it when an agent calls remember
# or recall; no agent and no runner ever sees it. Run it on the host where Honcho runs.
# This script makes the key inside the Honcho container, from that container's own AUTH_JWT_SECRET: a JWT for loam's
# workspace only ({"w": "loam"}, or LOAM_HONCHO_WORKSPACE's), so it can't reach Honcho's other workspaces, and it's no admin key. The
# secret never leaves the container and the key is never shown: it goes straight into /loam/integrations as
# HONCHO_API_KEY (folder created if missing) and is read back. Safe to run again: it asks before replacing a stored key.
# You should see "OK: HONCHO_API_KEY is stored in /loam/integrations".
#
# Usage: scripts/honcho-token.sh [--yes]
#   --yes   replace a stored key without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

HONCHO=honcho-api # Honcho's API container on this host
VAR=HONCHO_API_KEY
case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker
need_secrets
# loam.integrations.honcho.workspace(): LOAM_HONCHO_WORKSPACE where loam reads it, else loam; the key works for it only
WORKSPACE=$(secret_value "$SECRET_ROOT" LOAM_HONCHO_WORKSPACE 2>/dev/null) || WORKSPACE=loam
[[ $WORKSPACE =~ ^[A-Za-z0-9_-]{1,100}$ ]] || fail "LOAM_HONCHO_WORKSPACE in $(where "$SECRET_ROOT") must be letters, digits, - or _"
running "$HONCHO" || fail "the container $HONCHO isn't running here; run this on the host where Honcho runs"

echo "This makes a Honcho key for the workspace $WORKSPACE inside $HONCHO and stores it as $VAR in $(where "$SECRET_ROOT/integrations")."
ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
errors=$(mktemp)
cleanup() { rm -f "$errors"; }
key=$(docker exec "$HONCHO" python -c "from src.security import create_jwt, JWTParams; print(create_jwt(JWTParams(w='$WORKSPACE')))" 2>"$errors") ||
  fail "$HONCHO couldn't make a key (is AUTH_JWT_SECRET set there?); it said: $(tail -n 3 "$errors")"
[[ $key =~ ^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$ ]] || fail "$HONCHO answered something that isn't a JWT; nothing stored"
set_secret "$SECRET_ROOT/integrations" "$VAR" "$key"
ok "$VAR is stored in $(where "$SECRET_ROOT/integrations"). Next: Settings → Sources → Add, kind Honcho (agent memory), secret reference $VAR"
