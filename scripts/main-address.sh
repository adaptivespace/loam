#!/usr/bin/env bash
# Make one of your own email addresses your main one (docs/OPERATIONS.md K4): what loam sends you itself, the daily briefing, goes
# there only, instead of to every address you set in Settings → Channels → Your addresses. The others stay yours: an
# agent that reads restricted or private data may still send to any of them, and mail from them is still from you. The same as
# its Main button there; safe to run again.
#
# Usage: scripts/main-address.sh [--yes] ADDRESS
#   ADDRESS  one of your own email addresses in loam, e.g. you@example.com
#   --yes    don't ask first
set -euo pipefail
. "$(dirname "$0")/lib.sh"

address=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$address" ] || fail "one address at a time"; address=$arg ;; esac
done
[ -n "$address" ] || fail "which address? e.g. $0 you@example.com"
address=$(printf '%s' "$address" | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//') # as loam compares it
need_running

step "Making $address your main email address"
echo "The daily briefing then goes to $address only. Your other addresses stay yours."
confirm "Go ahead?"
docker exec "$CONTAINER" loam main-address "$address" || fail "it isn't your main address (why is above)"
ok "$address is your main email address: the next briefing goes there only"
