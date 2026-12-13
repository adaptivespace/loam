#!/usr/bin/env bash
# Set up the agent runners (docs/OPERATIONS.md H4): build the runner image (loam-agent-runner:local, from runner/, with
# the runtimes you pick, curl and python3), and create or update from compose.yml the runner networks with their egress
# proxies (loam-runners and loam-egress for Claude Code, loam-runners-openai and loam-egress-openai for OpenCode and
# Codex on ChatGPT, loam-runners-openrouter and loam-egress-openrouter for OpenCode on OpenRouter)
# and the Docker socket proxy (loam-docker-proxy). loam joins every runner network, which restarts it once, and learns
# which runtimes the runner has: it refuses to run an agent of any other. Then it checks them: loam is on each
# picked runtime's networks, their egress proxies let their provider through (api.anthropic.com, chatgpt.com,
# openrouter.ai), and the socket proxy answers on loam-docker and refuses anything but containers.
# Running it opts this host into agents: from then on the scripts start the egress proxies and the socket proxy with
# loam (scripts/lib.sh's runners_on); a host that never ran it runs loam alone.
# Safe to run again; run it again after a deploy that changed runner/.
#
# Usage: scripts/runner-setup.sh [--runtimes claude-code,opencode]
#   --runtimes   the runtimes the runner has, one or more, separated by commas: claude-code (Claude Code, on your
#                Claude subscription), codex (Codex CLI) and opencode (OpenCode), both on your ChatGPT subscription.
#                Each is downloaded from npm under its own licence. Without it: the ones the runner image has now, or
#                claude-code and opencode on a new host.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
RUNNERS=1 # compose starts the runner side from here on; once its containers exist, every script does (runners_on)

chosen=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --runtimes) chosen_runtimes "${2:-}"; shift ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
need docker
need_running
need_secrets
keep_timezone "this setup" # its compose up recreates loam the first time
runtimes=${chosen:-$(built_runtimes)}
runtimes=${runtimes:-$DEFAULT_RUNTIMES} # no runner image yet: Claude Code and OpenCode, as the runner always had

step "Build $RUNNER_IMAGE with ${runtimes// /, }"
docker build --build-arg "RUNTIMES=$runtimes" -t "$RUNNER_IMAGE" runner || fail "the runner image didn't build (error above)"
[ "$(built_runtimes)" = "$runtimes" ] || fail "$RUNNER_IMAGE says it has $(built_runtimes), not $runtimes (its label $RUNTIMES_LABEL, runner/Dockerfile)"
for runtime in $runtimes; do
  runtime_parts "$runtime"
  docker run --rm --network none --entrypoint "$binary" "$RUNNER_IMAGE" --version
done
docker run --rm --network none --entrypoint curl "$RUNNER_IMAGE" --version # agents reach loam's API with it
docker run --rm --network none --entrypoint python3 "$RUNNER_IMAGE" --version # skills' scripts run on it

step "Networks, the egress proxies and the socket proxy"
# Creates what's missing and recreates what changed: loam, the first time, to join the runner networks, and whenever
# the runtimes change, which it reads at its start (LOAM_RUNNER_RUNTIMES, compose.yml). Every runtime's network and
# proxy, picked or not: loam is on every runner network whatever the runner has, and compose's profiles start services,
# not a service's networks (ADR 0045).
compose up -d
docker restart loam-egress loam-egress-openai loam-egress-openrouter >/dev/null # they read runner/squid.conf and their hosts when they start
wait_healthy || fail "loam isn't healthy; its log is above"

step "Check them"
told=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" | sed -n 's/^LOAM_RUNNER_RUNTIMES=//p')
[ "$told" = "$runtimes" ] || fail "loam was started with LOAM_RUNNER_RUNTIMES '$told', not '$runtimes': compose.yml must give loam that variable (its environment); run this again once it does"
echo "  loam knows the runner has ${runtimes// /, }."
reaches() { # loam is on $network, and its egress proxy lets $provider through
  on_network "$CONTAINER" "$network" || fail "loam isn't on $network; check compose.yml, then run this again"
  echo "  loam is on $network."
  code=000
  for _ in 1 2 3 4 5 6 7 8 9 10; do # an egress proxy takes a few seconds to start
    code=$(probe "$network" -s -o /dev/null -w '%{http_code}' --max-time 15 -x http://loam-egress:3128 "https://$provider/" || true)
    [ "$code" = 000 ] || break
    sleep 3
  done
  [ "$code" != 000 ] || fail "the egress proxy on $network doesn't let $provider through (docker logs $egress says why)"
  echo "  $provider through the egress proxy on $network → $code"
}
for runtime in $runtimes; do
  runtime_parts "$runtime"
  reaches
done
case " $runtimes " in *" opencode "*) key_parts openrouter; reaches ;; esac # OpenCode on an OpenRouter key: its own network
ping=$(probe loam-docker -s --max-time 10 http://loam-docker-proxy:2375/_ping || true)
[ "$ping" = OK ] || fail "the socket proxy doesn't answer on loam-docker (docker logs loam-docker-proxy says why)"
code=$(probe loam-docker -s -o /dev/null -w '%{http_code}' --max-time 10 http://loam-docker-proxy:2375/images/json || true)
[ "$code" = 403 ] || fail "the socket proxy answered $code to /images/json; it must refuse everything but containers"
echo "  socket proxy: /_ping → OK, /images/json → 403"
ok "the runners are set up: $RUNNER_IMAGE with ${runtimes// /, }, loam-runners with loam-egress, loam-runners-openai with loam-egress-openai, loam-runners-openrouter with loam-egress-openrouter, and loam-docker-proxy. Next: docs/OPERATIONS.md H14"
