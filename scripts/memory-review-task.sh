#!/usr/bin/env bash
# Give an agent NAME, cleared for your profile, the nightly review of USER.md (docs/OPERATIONS.md L12): a task
# "Review USER.md" every day, an hour after memory's nightly dream (Settings → Sources → Memory → Nightly dream),
# assigned to it, from tomorrow. Each night it reads memory's card of you (owner_card), compares it with USER.md, adds
# what's missing and fits, and suggests patches and removals, which wait for you on Settings → User & Memory. loam keeps
# the task's text. Neither its soul nor its access is touched. It says the task's time before it asks. Run again, it
# leaves a task the agent already has as it is, --at too, and says its time (move it in the planner), then what's still
# missing: memory on, its nightly dream, the agent's clearance reaching your profile's read level (restricted, unless
# you changed it), Write.
#
# Usage: scripts/memory-review-task.sh [--at HH:MM] [--yes] NAME
#   NAME    the agent that reviews USER.md, e.g. assistant; its clearance must reach your profile's read level
#   --at    its time, HH:MM in loam's timezone, instead of an hour after the nightly dream
#   --yes   don't ask before giving it the task
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name="" at=""
while [ $# -gt 0 ]; do
  case $1 in -h | --help) usage ;; --yes | -y) YES=1 ;;
    --at) [ $# -ge 2 ] || fail "--at needs a time, HH:MM"; at=$2; shift ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one agent at a time"; name=$1 ;; esac
  shift
done
[ -n "$name" ] || fail "which agent? e.g. $0 assistant: an agent cleared for your profile, as loam names it"
[ -z "$at" ] || [[ $at =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || fail "--at $at isn't a time: HH:MM, 24 hours, e.g. 04:00"
need_running

list=$(docker exec "$CONTAINER" loam agents) || fail "loam agents failed (error above)"
row=$(printf '%s\n' "$list" | awk -F'\t' -v n="$name" 'tolower($2) == tolower(n)')
[ -n "$row" ] || fail "there's no agent named '$name' (there are: $(printf '%s\n' "$list" | cut -f2 | paste -sd, - | sed 's/,/, /g'))"
name=$(printf '%s\n' "$row" | cut -f2)

step "Giving $name the nightly review of USER.md"
plan=$(docker exec "$CONTAINER" loam memory-review-task --plan "$name" ${at:+--at "$at"}) || fail "loam memory-review-task failed (error above)"
echo "$plan"
echo "Each night it compares what memory keeps about you with USER.md: it adds what's missing and fits, and suggests"
echo "patches and removals, which wait for you on Settings → User & Memory. Its soul and access stay as they are."
confirm "Go ahead?"
set +e
docker exec "$CONTAINER" loam memory-review-task "$name" ${at:+--at "$at"}
code=$?
set -e
[ "$code" = 0 ] || [ "$code" = 2 ] || fail "loam memory-review-task failed (error above)"
[ "$code" = 0 ] || fail "$name can't review USER.md yet: do what's above, then run this again"
ok "$name reviews USER.md every night; its suggestions wait for you on Settings → User & Memory"
