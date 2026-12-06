#!/usr/bin/env bash
# Give your chief of staff NAME the daily briefing (docs/OPERATIONS.md K1): a task "Daily briefing" every day at 07:00, assigned
# to it, from tomorrow. Each morning it reaches its inbox and starts its run; its notes say what to do: call
# briefing_inputs, write the six fields, call send_briefing, mark it done. Its soul isn't touched. It needs Read and
# Reading, which this turns on if they're off (a new version of it; it then sends only to you). Then this says what's still
# missing: exactly one email account it may send from, your own email address, Write to mark the task done.
# With --run (K2): give it today's briefing as a task now, wait up to 10 minutes for the briefing its run keeps (a task
# is an inbox item: the orchestrator starts its run within about 25 s), and say what became of it: sent, waiting in Approvals, or not sent and why.
#
# Usage: scripts/briefing-task.sh [--run] [--yes] NAME
#   NAME    your chief of staff in loam, e.g. assistant; the mail goes from its mailbox, signed with its name
#   --run   give it today's briefing now and wait for it
#   --yes   don't ask before changing it
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name="" run=0
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --run) run=1 ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one agent at a time"; name=$arg ;; esac
done
[ -n "$name" ] || fail "which agent? e.g. $0 assistant: your chief of staff, as loam names it"
need_running

list=$(docker exec "$CONTAINER" loam agents) || fail "loam agents failed (error above)"
row=$(printf '%s\n' "$list" | awk -F'\t' -v n="$name" 'tolower($2) == tolower(n)')
[ -n "$row" ] || fail "there's no agent named '$name' (there are: $(printf '%s\n' "$list" | cut -f2 | paste -sd, - | sed 's/,/, /g'))"
id=$(printf '%s\n' "$row" | cut -f1) name=$(printf '%s\n' "$row" | cut -f2)
[ "$run" = 0 ] || [ "$(printf '%s\n' "$row" | cut -f3)" = enabled ] || fail "$name is paused; resume it in Settings → Agents first"

step "Giving $name the daily briefing"
echo "$name gets the task \"Daily briefing\" every day at 07:00, from tomorrow. Its soul stays as it is. If it lacks Read or Reading, they're"
echo "turned on: it then reads all your goals and your reading library, and sends only to you."
confirm "Go ahead?"
set +e
docker exec "$CONTAINER" loam briefing-task "$name"
code=$?
set -e
[ "$code" = 0 ] || [ "$code" = 2 ] || fail "loam briefing-task failed (error above)"
[ "$code" = 0 ] || fail "$name can't send a briefing yet: do what's above, then run this again"
if [ "$run" = 0 ]; then
  ok "$name sends your daily briefing every morning at 07:00; scripts/briefing-task.sh --run $name sends one now"
  exit 0
fi

step "Today's briefing, now"
newest() { docker exec "$CONTAINER" loam briefings | awk -F'\t' -v a="$id" '$5 == a && !f { print; f = 1 }'; }
last=$(newest | cut -f1)
docker exec "$CONTAINER" loam briefing-now "$name" >/dev/null || fail "giving $name the task failed (error above)"
echo "It's in $name's inbox; waiting for the briefing (up to 10 minutes)…"
for _ in $(seq 120); do
  briefing=$(newest)
  if [ -n "$briefing" ] && [ "$(printf '%s' "$briefing" | cut -f1)" != "$last" ] && [ "$(printf '%s' "$briefing" | cut -f3)" != sending ]; then
    status=$(printf '%s' "$briefing" | cut -f3) date=$(printf '%s' "$briefing" | cut -f2)
    case $status in
      sent) ok "the briefing for $date went out; it's on Daily briefing in loam" ;;
      held) fail "the briefing for $date waits in your Inbox: send it there" ;;
      *) fail "the briefing for $date wasn't sent ($status): Daily briefing in loam says why" ;;
    esac
    exit 0
  fi
  sleep "${BRIEFING_POLL_SECONDS:-5}"
done
fail "no briefing after 10 minutes: see $name's Runs tab in loam (did the run start? if both newsletters and tasks were empty, it sends none)"
