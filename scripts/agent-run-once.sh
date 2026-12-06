#!/usr/bin/env bash
# Do the orchestrator's job once, by hand (docs/OPERATIONS.md H3): press Run now for agent NAME (the orchestrator may start only due
# agents), start the run with the orchestrator token, fetch and print its bundle with the run token (its secrets
# not shown), end the run, and check the run token stopped working. Claude isn't started. The run shows in the
# agent's run log as a Run now, ok, "By hand: scripts/agent-run-once.sh". No token is printed.
#
# Usage: scripts/agent-run-once.sh [NAME]
#   NAME   the agent's name in loam (Settings → Agents), e.g. assistant
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
case ${1:-} in -h | --help) usage ;; -*) fail "unknown option: $1 (see $0 --help)" ;; *) name=${1:-} ;; esac
[ $# -le 1 ] || fail "one agent at a time"
need curl
need_running
need_url
need_secrets
has_secret "$SECRET_ROOT/agents" "$ORCHESTRATOR_VAR" || fail "there's no $ORCHESTRATOR_VAR in $(where "$SECRET_ROOT/agents"); run scripts/orchestrator-token.sh first"

list=$(docker exec "$CONTAINER" loam agents) || fail "loam agents failed (error above)"
[ -n "$list" ] || fail "loam has no agents yet; create one in Settings → Agents"
if [ -z "$name" ]; then
  printf '%s\n' "$list" | cut -f2,3
  ask name "Which agent?"
fi
row=$(printf '%s\n' "$list" | awk -F'\t' -v n="$name" 'tolower($2) == tolower(n)')
[ -n "$row" ] || fail "there's no agent named '$name' (there are: $(printf '%s\n' "$list" | cut -f2 | paste -sd, - | sed 's/,/, /g'))"
id=$(printf '%s\n' "$row" | cut -f1)
[ "$(printf '%s\n' "$row" | cut -f3)" = enabled ] || fail "$name is paused; resume it in Settings → Agents first"

orchestrator=$(orchestrator_token)
run_id=""
cleanup() { # a run this script started and couldn't end: end it as failed, so the agent isn't blocked for 30 min
  if [ -n "$run_id" ]; then
    api "$orchestrator" POST "/runs/$run_id/end" '{"status": "failed", "summary": "scripts/agent-run-once.sh stopped early"}' >/dev/null
  fi
}

step "Starting a run of $name"
docker exec "$CONTAINER" loam run-now "$id" || fail "Run now for $name failed (error above)"
reply=$(api "$orchestrator" POST "/agents/$id/runs")
code=${reply##*$'\n'} body=${reply%$'\n'*}
[ "$code" = 201 ] || fail "starting the run answered ${code:-nothing}: ${body:-no body}"
run_id=$(printf '%s' "$body" | sed -n 's/.*"run_id": *\([0-9][0-9]*\).*/\1/p')
run_token=$(printf '%s' "$body" | sed -n 's/.*"run_token": *"\(loamrun_[A-Za-z0-9]*\)".*/\1/p')
if [ -z "$run_id" ] || [ -z "$run_token" ]; then
  fail "loam's answer has no run: $(printf '%s' "$body" | sed 's/loamrun_[A-Za-z0-9]*/loamrun_…/')"
fi
echo "Run $run_id started."

step "Its bundle"
reply=$(api "$run_token" GET "/runs/$run_id/bundle")
code=${reply##*$'\n'} body=${reply%$'\n'*}
[ "$code" = 200 ] || fail "the bundle answered ${code:-nothing}: ${body:-no body}"
# The subscription token is the bundle's one secret: its name is shown, its value isn't.
printf '%s' "$body" | docker exec -i "$CONTAINER" python -c 'import json, sys
b = json.load(sys.stdin)
print(json.dumps(b | {"secrets": {name: "(not shown)" for name in b["secrets"]}}))'

step "Ending the run"
reply=$(api "$run_token" POST "/runs/$run_id/end" '{"status": "ok", "summary": "By hand: scripts/agent-run-once.sh"}')
code=${reply##*$'\n'}
[ "$code" = 200 ] || fail "ending the run answered ${code:-nothing}: ${reply%$'\n'*}"
ended=$run_id
run_id=""
code=$(api "$run_token" GET /me)
code=${code##*$'\n'}
[ "$code" = 401 ] || fail "the run token still answers $code after the run ended"
ok "run $ended of $name: started, bundle fetched, ended, and its run token no longer works"
