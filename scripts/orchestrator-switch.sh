#!/usr/bin/env bash
# Switch on loam's orchestrator, which starts the agent runs (docs/OPERATIONS.md H14), or stop all runs at once with --stop
# (docs/OPERATIONS.md §F). First it checks loam still has no Docker access (no socket, not on loam-docker) and the runner side is
# set up. Then it starts the orchestrator (loam-orchestrator: loam's image, the orchestrator token from /loam/agents,
# on loam-orchestrator and loam-docker only), checks it stays up, and from inside it that loam takes its token and the
# socket proxy answers but refuses images. Last, the orchestrator's log must show it waiting for due runs, and hold no
# token. Safe to run again; it restarts the orchestrator with the stored token if that changed.
# --stop: removes the orchestrator; a deploy doesn't bring it back, this script does.
#
# Usage: scripts/orchestrator-switch.sh [--stop]
#   --stop   no agent run starts any more (an emergency)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --stop) ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
[ $# -le 1 ] || fail "one argument at most (see $0 --help)"
need docker

if [ "${1:-}" = --stop ]; then
  echo "This stops the agent runs the orchestrator starts: it removes $ORCHESTRATOR. A run in progress goes on; pause its agent to end it."
  step "Remove the orchestrator"
  # The container goes, not only stops: a stopped one would start again at the next deploy.
  if orchestrator_on; then
    docker rm -f "$ORCHESTRATOR" >/dev/null
    echo "  Removed $ORCHESTRATOR; a deploy doesn't start it again."
  else
    echo "  There's no $ORCHESTRATOR."
  fi
  ok "no agent run starts any more; scripts/orchestrator-switch.sh starts the orchestrator again"
  exit 0
fi

need_running
need_secrets
has_secret "$SECRET_ROOT/agents" "$ORCHESTRATOR_VAR" || fail "there's no $ORCHESTRATOR_VAR in $(where "$SECRET_ROOT/agents"); run scripts/orchestrator-token.sh first"

cat <<EOF
This lets $ORCHESTRATOR start the agent runs:
  1. checks loam has no Docker access, and the runner image and socket proxy are there
  2. starts $ORCHESTRATOR, and checks it reaches loam and the socket proxy
  3. checks the orchestrator waits for due runs and logs no token
EOF

step "loam has no Docker access"
if on_network "$CONTAINER" loam-docker; then
  fail "loam is on loam-docker, the socket proxy's network: it must never be (ADR 0004); check compose.yml"
fi
mounts=$(docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' "$CONTAINER")
if grep -q 'docker\.sock' <<<"$mounts"; then fail "loam has the Docker socket mounted: it must never have (ADR 0004); check compose.yml"; fi
on_network "$CONTAINER" loam-orchestrator || fail "loam isn't on loam-orchestrator yet: deploy this checkout first (scripts/deploy.sh)"
echo "  No Docker socket, not on loam-docker; on loam-orchestrator."
docker image inspect "$RUNNER_IMAGE" >/dev/null 2>&1 || fail "there's no $RUNNER_IMAGE image; run scripts/runner-setup.sh first"
running loam-docker-proxy || fail "loam-docker-proxy isn't running; run scripts/runner-setup.sh first"
echo "  $RUNNER_IMAGE and loam-docker-proxy are there."

step "Start the orchestrator"
compose_orchestrator up -d orchestrator # recreates it when its image or the stored token changed
orchestrator_stays_up || fail "$ORCHESTRATOR doesn't stay up"
status=0
seen=$(docker exec "$ORCHESTRATOR" python -m loam.orchestrator --check) || status=$?
[ "$status" != 3 ] || fail "loam refuses the orchestrator's token: it was revoked in Settings → Agents → Orchestrator ($seen). scripts/orchestrator-token.sh replaces it; then run this again"
[ "$status" = 0 ] || fail "the orchestrator doesn't reach both: $seen. loam must answer 200, the socket proxy 200 and 403"
echo "  $seen"

step "The orchestrator's log"
token=$(orchestrator_token)
log=$(docker logs "$ORCHESTRATOR" 2>&1 || true)
if grep -qF -f <(printf '%s\n' "$token") <<<"$log"; then fail "the orchestrator's log holds its token; rotate it (scripts/orchestrator-token.sh) and report this"; fi
grep -q "Waiting for due runs" <<<"$log" || fail "the orchestrator doesn't say it's waiting for due runs; its log: $(tail -n 5 <<<"$log")"
echo "  It waits for due runs, and holds no token."
ok "the orchestrator starts the agent runs. A chat message's reply should say Working… within 15 s; scripts/runner-check.sh checks a run end to end"
