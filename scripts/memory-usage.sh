#!/usr/bin/env bash
# How often your agents use memory (docs/OPERATIONS.md L15): per agent and trigger, the runs that ended in the last DAYS
# (14 unless you say), and how many of them recalled at all (recall, ask_memory or search_episodes), each tool apart,
# remember, how many kept an episode, and how many had an ask_memory refused at its cap of 10 a run. recall also counts
# owner_card and briefing_inputs' people lookups, logged as recalls: for the agent that writes the briefing, read
# its chat row, ask_memory and search_episodes. Runs that never ended aren't counted. From loam's own records only:
# Honcho isn't asked, and no memory's text is shown. Read-only; safe to run again.
# You should see a table, a row per agent and trigger, then "OK: N runs of M agents in the last DAYS days, since" a time, or
# "OK: no runs ended in the last …".
#
# Usage: scripts/memory-usage.sh [DAYS]
#   DAYS   the runs started in the last DAYS days, 1 to 366 (default 14)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

days=14
case ${1:-} in -h | --help) usage ;; "") ;; *) days=$1 ;; esac
[ $# -le 1 ] || fail "one number of days at most (see $0 --help)"
if ! [[ $days =~ ^[1-9][0-9]{0,2}$ ]] || [ "$days" -gt 366 ]; then fail "DAYS is a number from 1 to 366, not $days"; fi
need_running
docker exec "$CONTAINER" loam memory usage --days "$days" || fail "loam memory usage failed (what it said is above)"
