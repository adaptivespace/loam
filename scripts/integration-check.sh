#!/usr/bin/env bash
# Fetch an integration's live calendar once and print counts only, never titles or times (docs/OPERATIONS.md D5).
# Without ID it lists the integrations; with only one, it checks that one.
#
# Usage: scripts/integration-check.sh [ID]
#   ID   the number at the end of the integration's page address, e.g. 1 for #/settings/integrations/1
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; -*) fail "unknown option: $1 (see $0 --help)" ;; esac
[ $# -le 1 ] || fail "one integration at a time"
id=${1:-}
need_running

list=$(docker exec "$CONTAINER" loam integration list) || fail "loam integration list failed (error above)"
ids=$(printf '%s\n' "$list" | sed -n 's/^{"id": \([0-9]*\),.*/\1/p')
[ -n "$ids" ] || fail "loam has no integrations yet; add one in Settings → Sources (D4)"
if [ -z "$id" ]; then
  printf '%s\n' "$list"
  if [ "$(printf '%s\n' "$ids" | wc -l | tr -d ' ')" = 1 ]; then id=$ids; else ask id "Which id?"; fi
fi
if ! [[ $id =~ ^[0-9]+$ ]] || ! printf '%s\n' "$ids" | grep -qx "$id"; then fail "there's no integration $id (they are: $(echo "$ids" | tr '\n' ' '))"; fi

docker exec "$CONTAINER" loam integration check "$id" || fail "the check of integration $id failed (error above)"
ok "integration $id checked; compare the counts with docs/OPERATIONS.md D5"
