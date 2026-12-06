#!/usr/bin/env bash
# Send your past words to memory (docs/OPERATIONS.md L14): every comment and channel message of yours that loam still holds,
# that reached an agent (it mentioned one, or one follows the thread, or it was written to one) and that memory doesn't
# have yet, goes to Honcho as if you wrote it today: its own date, its session and its restricted mark. Oldest first,
# so Honcho's deriver sees things in the order they happened. The memory job sends today's words first, then 50 of
# these at each tick (every 30 s); Settings → Sources → Memory shows "Backfill: N of M sent". It says how many there
# are, by source and month, how many are restricted and what Honcho's deriver will make of them (about 8 conclusions a
# message, each batch a call to your Honcho's LLM), and asks. Safe to run again: nothing is sent twice.
# You should see "OK: kept N of your words for memory, oldest first: …".
#
# Usage: scripts/memory-backfill.sh [--dry-run] [--since YYYY-MM] [--yes]
#   --dry-run         only say how many, and what Honcho's deriver will make of them; write nothing
#   --since YYYY-MM   only your words from that month on (loam's timezone); without it, everything loam holds
#   --yes             don't ask
set -euo pipefail
. "$(dirname "$0")/lib.sh"

dry=0 since=
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --dry-run) dry=1 ;;
    --yes | -y) YES=1 ;;
    --since)
      [ $# -gt 1 ] || fail "--since wants a month, YYYY-MM (see $0 --help)"
      since=$2
      shift
      ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
case $since in "" | [0-9][0-9][0-9][0-9]-0[1-9] | [0-9][0-9][0-9][0-9]-1[0-2]) ;; *) fail "--since wants a month, YYYY-MM, e.g. 2026-09, not '$since'" ;; esac
need_running

args=(loam memory backfill)
[ -z "$since" ] || args+=(--since "$since")
report=$(docker exec "$CONTAINER" "${args[@]}" --dry-run) || fail "loam couldn't count them (why is above); nothing was written"
n=$(printf '%s\n' "$report" | sed -n '1s/^\([0-9][0-9]*\) of your words .*/\1/p')
[ -n "$n" ] || fail "loam answered something unexpected: $report; nothing was written"
if [ "$n" = 0 ]; then
  ok "nothing to send: every word of yours that reached an agent${since:+, from $since on,} is in memory already"
  exit 0
fi
printf '%s\n' "$report"
if [ "$dry" = 1 ]; then
  ok "dry run: $n of your words would go to memory; nothing was written"
  exit 0
fi
confirm "Send these $n words to memory? The memory job sends 50 every 30 s, and Honcho's deriver works through them after"
said=$(docker exec "$CONTAINER" "${args[@]}") || fail "loam stopped (why is above); nothing was written"
ok "${said##*$'\n'}"
