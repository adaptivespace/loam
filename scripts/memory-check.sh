#!/usr/bin/env bash
# Check agent memory end to end against your Honcho (docs/OPERATIONS.md L2), through loam as an agent's run uses it: one run
# of a temporary test agent remembers and recalls with its run token (/api/v1/memory and MCP), User & Memory's memory routes
# list its memories and delete one, and deleting the agent has loam's memory job empty its peer in Honcho. No model
# runs in loam. Then it reports what else your Honcho offers: messages and sessions, the deriver,
# custom_instructions, peer cards, representation with search_query, chat with evidence, dreams and the conclusions'
# level, times_derived and source_message_ids, each works, missing or not configured (Honcho's LLM does the deriver,
# chat and dreams), with a test peer and session of its own and fictional messages, deleted again at the end.
# Run it after L1 and adding the Memory integration in Settings → Sources.
# It prints its own test memories only, never another's, and never the key; it touches only loam's workspace, its
# own two test agents and its test peer, never your peer or another agent's, and deletes what it made, also when a step
# fails (Honcho can't delete a peer: the test peer stays, empty). Safe to run again: each run makes new ones.
# You should see an OK line for each of the 9 steps, "OK: agent memory works end to end against" your Honcho, a line
# per feature, then "OK: Honcho's features: …".
#
# Usage: scripts/memory-check.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running

cat <<'EOF'
This checks agent memory against your Honcho, through loam, with two temporary test agents. It:
  1. creates the agents "memory-check <now>" and "memory-check <now> other", with no private scopes
  2. starts a run of the first, as the orchestrator would, but no model runs: this script makes its calls
  3. remembers two test memories, one through /api/v1/memory and one through MCP
  4. recalls them, the same two ways
  5. lists them on User & Memory, filtered to the agent and among every agent's, newest first, and counts them, this week's too
  6. tries to delete one through the other agent: refused
  7. deletes it on User & Memory: gone from the list, from recall and from Honcho
  8. ends the run without a summary and deletes both agents
  9. waits, up to 5 minutes, for loam's memory job to empty their peers in Honcho
Then, with a test peer and session of its own and ten fictional messages (never yours), it checks what else your
Honcho offers: messages and sessions, custom_instructions, peer cards, representation with search_query, chat with
evidence, the deriver (up to 3 minutes), the conclusions' level, times_derived and source_message_ids, and dreams (up
to 3 minutes more). Each is works, missing or not configured; the deriver, chat and dreams need an LLM in Honcho.
If a step fails, it says which and why, still deletes what it made, and says what's left behind.
You should see an OK line for each step, "OK: agent memory works end to end against http://honcho-api:8000", a line
per feature, then "OK: Honcho's features: …".

EOF
checked=0
if [ -t 0 ]; then # with a terminal, Ctrl+C reaches the check, which then deletes its test agents before it stops
  docker exec -it "$CONTAINER" loam memory check || checked=$?
else
  docker exec "$CONTAINER" loam memory check || checked=$?
fi
[ "$checked" = 0 ] || fail "the memory check stopped (why is above); docs/OPERATIONS.md L2 says what each step needs"
