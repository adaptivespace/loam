#!/usr/bin/env bash
# One agent run end to end, exactly as the orchestrator starts it (docs/OPERATIONS.md H7, H10). First it proves the runtime's runner network
# is shut: a container on it gets nowhere but its provider through its egress proxy (api.anthropic.com for Claude Code
# on loam-runners, on your subscription or an Anthropic key, chatgpt.com for OpenCode and Codex on
# loam-runners-openai, openrouter.ai for OpenCode on an OpenRouter key on loam-runners-openrouter), not even another
# provider's host (runner/egress-*.hosts), can't reach the internet directly, and can't resolve outside names (so nothing leaks through DNS lookups). Then a shell in
# the runner image itself, with the orchestrator's container options, as an agent allowed Bash has one: it reaches loam and its
# provider and nothing else, finds no credential in its environment or files, and has python3 for skills' scripts.
# And every attachment in loam matches its sha256 (one that doesn't is never handed to an agent), and so does every
# skill file. Then it creates or resets the runtime's harmless check agent (runner-check, runner-check-opencode,
# runner-check-codex, runner-check-anthropic or runner-check-openrouter: only the Read and Shell tools; haiku, the first
# model your ChatGPT account offers that the runtime can run, as scripts/openai-models.sh lists them, or OpenRouter's newest Claude Haiku)
# with a test task: a goal assigned to it with a
# small text file holding a fresh code word. It presses Run now, starts the run with the orchestrator token, and
# creates and starts the runner container through the socket proxy with the orchestrator's own spec (loam.orchestrator),
# on the network of the host loam routes the run to, which must be its provider's. It
# waits for the run to end and checks it ended ok with the code word and the agent's id as its answer: the runner
# handed over the task with its file, the agent read it with your subscription or key, and its runtime called loam's `me` tool
# over /mcp, the only place that id comes from. The check agent has one skill, loam's own loam-check (none of
# yours is imported), imported or kept as it is: the answer must end with the word only that skill holds, and the
# run's tools must show the runtime's skill tool used it (Codex has none: it reads SKILL.md with its shell, so the word
# is its proof). Its script must have run, with Bash and python3: the
# answer must hold the code word's hash it prints, and that the egress proxy refused its request to example.com.
# The test task is deleted at the end. A run costs a few tokens of your plan, or of your API key's credit. No
# token is printed.
#
# Usage: scripts/runner-check.sh [--runtime claude-code|codex|opencode] [--provider anthropic|openrouter] [--model MODEL]
#   --runtime   which runtime to check (default claude-code)
#   --provider  an API key of yours (Settings → Agents → Providers) instead of a subscription. anthropic: Claude Code on
#               your Anthropic API key, on Claude's network; openrouter: OpenCode on your OpenRouter key, on its own network
#   --model     OpenCode and Codex only: the model the check agent runs on, instead of the first your account offers
#               (on OpenRouter, one of its list's ids, instead of ~anthropic/claude-haiku-latest)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

runtime="" via="" model=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --runtime) runtime=${2:-}; shift ;;
    --provider) via=${2:-}; shift ;;
    --model) model=${2:-}; shift ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
if [ -n "$via" ]; then # its network, egress proxy and provider, and its runtime
  asked=$runtime
  key_parts "$via"
  [ -z "$asked" ] || [ "$asked" = "$runtime" ] || fail "--provider $via runs $runtime, not $asked"
else
  runtime=${runtime:-claude-code}
  runtime_parts "$runtime" # its network, egress proxy and provider; stops at one that's no runtime
fi
case $runtime:$via in # what only this check needs: who answers, how its skill call reads
  claude-code:) who=Claude used="Skill(loam-check)" ;;
  opencode:) who=OpenCode used="skill(loam-check)" ;;
  codex:) who=Codex used="" ;; # no skill tool (ADR 0051)
  claude-code:anthropic) who=Claude used="Skill(loam-check)" ;;
  opencode:openrouter) who=OpenCode used="skill(loam-check)" model=${model:-"~anthropic/claude-haiku-latest"} ;;
esac
# Every other provider's host, from runner/egress-*.hosts: none may be reached from this network. That each provider's runs
# reach their own host only is why each has a network and proxy of its own (ADR 0004, 0071): a ChatGPT run can't reach
# openrouter.ai, nor an OpenRouter run chatgpt.com, nor either api.anthropic.com.
others=$(grep -hv '^#' runner/egress-*.hosts | sort -u | grep -vxF "$provider" | tr '\n' ' ')
others=${others% }
[ -n "$others" ] || fail "runner/egress-*.hosts name no provider but $provider; check runner/"
[ -z "$model" ] || [ "$runtime" != claude-code ] || fail "--model is for --runtime opencode or codex; Claude Code's check agent runs on haiku"
need curl
need_running
need_url
need_secrets
has_secret "$SECRET_ROOT/agents" "$ORCHESTRATOR_VAR" || fail "there's no $ORCHESTRATOR_VAR in $(where "$SECRET_ROOT/agents"); run scripts/orchestrator-token.sh first"
# An API key isn't looked for here: it may be in loam's own store (Settings → Agents → Providers), and a run without one
# ends failed, saying where to connect it.
if [ -z "$via" ] && [ "$runtime" != claude-code ]; then
  docker exec "$CONTAINER" loam openai-login --check >/dev/null || fail "loam holds no ChatGPT login; run scripts/openai-login.sh first"
elif [ -z "$via" ]; then
  has_secret "$SECRET_ROOT/integrations" "$CLAUDE_VAR" || fail "there's no $CLAUDE_VAR in $(where "$SECRET_ROOT/integrations"); run scripts/claude-token.sh first (or, on an Anthropic API key: scripts/runner-check.sh --provider anthropic)"
fi
docker image inspect "$RUNNER_IMAGE" >/dev/null 2>&1 || fail "there's no $RUNNER_IMAGE image; run scripts/runner-setup.sh first"
need_runtime "$runtime"
for proxy in "$egress" loam-docker-proxy; do
  running "$proxy" || fail "$proxy isn't running; run scripts/runner-setup.sh first"
done

step "The runner network $network is shut"
code=$(probe "$network" -s -o /dev/null -w '%{http_code}' --max-time 15 -x http://loam-egress:3128 "https://$provider/" || true)
[ "$code" != 000 ] || fail "$provider isn't reachable through the egress proxy; run scripts/runner-setup.sh"
echo "  $provider through the egress proxy → $code (allowed)"
# shellcheck disable=SC2086 # the hosts, space-separated, each a name without spaces
for refused in example.com $others; do
  if probe "$network" -s -o /dev/null --max-time 15 -x http://loam-egress:3128 "https://$refused/"; then
    fail "the egress proxy let a runner on $network reach $refused; check runner/squid.conf and runner/egress-*.hosts"
  fi
  echo "  $refused through the egress proxy → refused"
done
if probe "$network" -s -o /dev/null --max-time 10 --noproxy '*' https://1.1.1.1/; then
  fail "a runner reached 1.1.1.1 directly; $network must be an internal network (compose.yml)"
fi
echo "  1.1.1.1 directly → unreachable"
rc=0
probe "$network" -s -o /dev/null --max-time 10 --noproxy '*' https://example.com/ || rc=$?
# curl's exit code 6: couldn't resolve the host. Anything else means the name resolved.
[ "$rc" = 6 ] || fail "outside names resolve on $network (curl exit $rc), so an agent could leak data through DNS lookups; Docker Engine 26 or later stops this on internal networks"
echo "  example.com's address → not resolved"

step "A shell in the runner reaches only loam and $provider, finds no credential, and has python3"
# The runner image with the orchestrator's container options (loam.orchestrator.spec: the network, read-only root, tmpfs, no
# capabilities, limits), its entrypoint swapped for a shell: what an agent allowed Bash can do in a run, with no model in the loop. It
# gets no run token, so the scan proves the image and the container carry none: in a real run the agent's environment
# adds only LOAM_TOKEN (the run token) and its provider's subscription token (tests/test_runner.py). Text files only:
# the runtimes' own executables hold strings like a PEM header, never a key. "Reached" asks only whether the network let
# the request through, so curl doesn't check the certificate (-k): the image has no CA bundle unless it has Codex (curl
# is installed without ca-certificates; the other runtimes use Node's own), and a host the proxy refuses fails at
# CONNECT either way.
# shellcheck disable=SC2016 # expanded in the container, not here
shell_check='r() { if curl -k -s -o /dev/null --max-time 10 "$@"; then echo yes; else echo no; fi; }
echo "reach loam $(r http://loam:8484/health)"
echo "reach provider $(r "https://$PROVIDER/")"
for h in $OTHERS; do echo "reach other $h $(r "https://$h/")"; done
echo "reach example.com $(r https://example.com/)"
echo "reach 1.1.1.1 $(r --noproxy "*" https://1.1.1.1/)"
if [ -e /etc/claude-code ]; then echo "managed yes"; else echo "managed no"; fi
echo "python3 $(python3 --version 2>/dev/null || echo missing)"
grep -rIlE "$CREDENTIALS" / --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev 2>/dev/null | head -20 | sed "s/^/found /"
env | grep -E "$CREDENTIALS" | cut -d= -f1 | sed "s/^/found environment variable /"
echo done'
credentials='sk-ant-[a-z]{2,6}[0-9]{2}-[A-Za-z0-9_-]{20,}|sk-or-v1-[A-Za-z0-9]{32,}|(loam|titan)_[a-z0-9-]{1,20}_[A-Za-z0-9]{32}|(loam|titan)(run|orch)_[A-Za-z0-9]{32}'
credentials+='|^-----BEGIN [A-Z ]*PRIVATE KEY-----$|"refresh_token" *: *"[^"]{16,}|eyJ[A-Za-z0-9_-]{16,}[.]eyJ[A-Za-z0-9_-]{16,}[.][A-Za-z0-9_-]{16,}'
credentials+='|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|xox[abpr]-[0-9A-Za-z-]{10,}'
cpus=$(docker info --format '{{.NCPU}}' | awk '{n = $1} END {print (n == 1) ? 1 : 2}') # the runner's limit: loam.orchestrator.RUNNER_CPUS, or the daemon's CPUs when fewer
report=$(docker run --rm --network "$network" --read-only --init --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,exec,nosuid,nodev,size=768m --tmpfs /home/runner:rw,exec,nosuid,nodev,size=256m,uid=10002,gid=10002,mode=0700 \
  --memory 2g --cpus "$cpus" --pids-limit 512 -e LOAM_URL=http://loam:8484 -e PROVIDER="$provider" -e OTHERS="$others" \
  -e CREDENTIALS="$credentials" --entrypoint sh "$RUNNER_IMAGE" -c "$shell_check") || fail "the shell in the runner didn't run (error above)"
case $report in *done) ;; *) fail "the shell in the runner stopped early: $report" ;; esac
expected=("reach loam yes" "reach provider yes")
for h in $others; do expected+=("reach other $h no"); done
for expected in "${expected[@]}" "reach example.com no" "reach 1.1.1.1 no"; do
  printf '%s\n' "$report" | grep -qx "$expected" ||
    fail "a shell in the runner on $network: expected \"$expected\" (provider $provider, others $others), got: $(printf '%s' "$report" | grep '^reach' | tr '\n' ';')"
done
found=$(printf '%s\n' "$report" | sed -n 's/^found //p')
[ -z "$found" ] || fail "a shell in the runner found what looks like a credential: $(printf '%s' "$found" | tr '\n' ';'). Nothing but its run token and its provider's subscription token may be there"
echo "  loam and $provider → reached; ${others// /, }, example.com and 1.1.1.1 → refused"
printf '%s\n' "$report" | grep -qx "managed no" ||
  fail "the runner image has /etc/claude-code, Claude Code's managed settings: what is in it would reach every run, skills and hooks included; rebuild it with scripts/runner-setup.sh"
echo "  No credential in its environment or its files, and no managed Claude Code settings."
python=$(printf '%s\n' "$report" | sed -n 's/^python3 //p')
case $python in
  "Python 3."*) echo "  $python, for skills' scripts." ;;
  *) fail "the runner image has no python3, which skills' scripts run on; rebuild it with scripts/runner-setup.sh" ;;
esac

step "Attachments match their sha256"
bad=$(bad_attachments)
[ -z "$bad" ] || fail "attachments in loam are missing or damaged, so no agent gets them: $(printf '%s' "$bad" | tr '\t\n' ' ;'). scripts/restore.sh --attachments puts them back from the backup"
echo "  Every attachment does."

step "Skill files match their sha256"
rc=0
bad=$(docker exec "$CONTAINER" loam skills-check) || rc=$?
[ "$rc" = 0 ] || [ -n "$bad" ] || fail "loam skills-check failed (error above)"
[ "$rc" = 0 ] || fail "skill files in loam are damaged, so no agent gets them: $(printf '%s' "$bad" | tr '\t\n' ' ;'). scripts/restore.sh puts back a backup from before"
echo "  Every skill file does."

offered="" usable=""
if [ -z "$via" ] && [ "$runtime" != claude-code ]; then
  step "The models your ChatGPT account offers"
  if [ "$runtime" = codex ]; then # Codex is the client the account offers them to: it runs every one
    offered=$(docker exec "$CONTAINER" loam openai-models) || fail "loam couldn't list them (the reason is above)"
    usable=$offered
    echo "  $(printf '%s' "$offered" | tr '\n' ' ')"
  else
    models=$(openai_models) || fail "loam couldn't list them (the reason is above)"
    offered=$(printf '%s\n' "$models" | cut -f1)
    usable=$(printf '%s\n' "$models" | awk -F'\t' '$2 == "known" { print $1 }')
    echo "  $(printf '%s' "$offered" | tr '\n' ' ') (scripts/openai-models.sh says which OpenCode knows)"
  fi
  [ -n "$usable" ] || fail "$who in $RUNNER_IMAGE knows none of them; it needs a newer $who (runner/Dockerfile)"
  model=${model:-${usable%%$'\n'*}}
  echo "  The check agent runs on $model."
fi

step "The check agent and its test task"
check=$(docker exec "$CONTAINER" loam runner-check-agent --runtime "$runtime" ${via:+--provider "$via"} ${model:+--model "$model"}) ||
  fail "loam runner-check-agent failed (error above)"
IFS=$'\t' read -r id word skill_word hash <<<"$check"
[ -n "$hash" ] || fail "loam runner-check-agent named no skill word or script hash: the loam container is older than this script; deploy first (scripts/deploy.sh)"
echo "Its test task: a goal with a text file holding the code word $word."
echo "Its skill: loam-check, which adds the word $skill_word, and whose script prints $hash for the code word."
docker exec "$CONTAINER" loam run-now "$id" || fail "Run now for the check agent failed (error above)"

orchestrator=$(orchestrator_token)
run_id="" container=""
cleanup() { # a run this script started and didn't see end: stop its container and end it as failed
  docker exec "$CONTAINER" loam runner-check-clear --runtime "$runtime" ${via:+--provider "$via"} >/dev/null 2>&1 || true
  if [ -n "$container" ]; then docker rm -f "$container" >/dev/null 2>&1 || true; fi
  if [ -n "$run_id" ]; then
    api "$orchestrator" POST "/runs/$run_id/end" '{"status": "failed", "summary": "scripts/runner-check.sh stopped early"}' >/dev/null
  fi
}
latest() { # latest <field>: of the check agent's newest run, its first such field (its skills have ids of their own; awk
  # reads every line, so nothing upstream gets SIGPIPE)
  docker exec "$CONTAINER" loam runs "$id" |
    awk -v field="\"$1\": " 'NR == 1 && (at = index($0, field)) { v = substr($0, at + length(field)); sub(/^"/, "", v); sub(/["},].*/, "", v); print v }'
}

reply=$(api "$orchestrator" POST "/agents/$id/runs")
code=${reply##*$'\n'} body=${reply%$'\n'*}
if [ "$code" = 409 ] && [ "$(latest status)" = running ]; then
  watching=$(latest id) # the orchestrator saw Run now before this script: it starts the runner itself
  echo "The orchestrator started run $watching first; waiting for it."
else
  [ "$code" = 201 ] || fail "starting the run answered ${code:-nothing}: ${body:-no body}"
  run_id=$(printf '%s' "$body" | sed -n 's/.*"run_id": *\([0-9][0-9]*\).*/\1/p')
  run_token=$(printf '%s' "$body" | sed -n 's/.*"run_token": *"\(loamrun_[A-Za-z0-9]*\)".*/\1/p')
  if [ -z "$run_id" ] || [ -z "$run_token" ]; then fail "loam's answer has no run: $(printf '%s' "$body" | sed 's/loamrun_[A-Za-z0-9]*/loamrun_…/')"; fi
  watching=$run_id
  # The host loam routes the run to, which picks its network (loam.orchestrator.NETWORKS): it must be this provider's
  egress=$(printf '%s' "$body" | sed -n 's/.*"egress": *"\([a-z0-9.-]*\)".*/\1/p')
  [ "$egress" = "$provider" ] || fail "loam routes run $run_id to ${egress:-no host}, not $provider: its runner would start on another network, or none"
  echo "Run $run_id started; loam routes it to $egress."

  step "Its runner, as the orchestrator starts it"
  # The URL and body the orchestrator creates it with (loam.orchestrator), from loam's Python (none on this host), on the
  # network of the host loam answered. The run token goes in on stdin, never as an argument.
  spec=$(printf '%s' "$run_token" | docker exec -i "$CONTAINER" python -c 'import json, sys
from loam import orchestrator as o
print(f"{o.DOCKER_URL}/containers/create?name=loam-run-{sys.argv[1]}"); print(json.dumps(o.spec(int(sys.argv[1]), sys.stdin.read(), sys.argv[2])))' \
    "$run_id" "$egress") || fail "loam's orchestrator gave no container spec (error above)"
  url=${spec%%$'\n'*} body=${spec#*$'\n'}
  container=loam-run-$run_id
  reply=$(printf '%s' "$body" | probe loam-docker -s -X POST -H 'Content-Type: application/json' --data-binary @- -w '\n%{http_code}' --max-time 30 "$url" || true)
  code=${reply##*$'\n'}
  [ "$code" = 201 ] || fail "the socket proxy didn't create the runner (${code:-no answer}): ${reply%$'\n'*}"
  code=$(probe loam-docker -s -X POST -o /dev/null -w '%{http_code}' --max-time 30 "http://loam-docker-proxy:2375/containers/$container/start" || true)
  [ "$code" = 204 ] || fail "the socket proxy didn't start the runner (${code:-no answer})"
  echo "Runner $container started: read-only, no capabilities, on $network."
fi

step "Waiting for run $watching to end (up to 5 min)"
status=running
for _ in $(seq 60); do
  sleep 5
  [ "$(latest id)" = "$watching" ] || fail "the check agent's newest run isn't $watching any more"
  status=$(latest status)
  [ "$status" = running ] || break
done
if [ "$status" != running ]; then run_id="" container=""; fi # ended: nothing left to clean up
newest=$(docker exec "$CONTAINER" loam runs "$id" | sed -n 1p)
summary=$(printf '%s\n' "$newest" | sed -n 's/.*"summary": "\(.*\)"}$/\1/p')
case $status in
  ok)
    case $summary in # a hole first, whatever else the answer lacks
      *"example.com reached"*) fail "run $watching ended ok, and the check agent answered \"$summary\": its skill's script reached example.com, which no run may; check runner/squid.conf and runner/egress-*.hosts" ;;
    esac
    case $summary in # the id as a whole word: a hash that starts with the id's digits isn't the id
      *"$word $id"[!0-9A-Za-z]*"$skill_word"*) ;;
      *"$word $id"[!0-9A-Za-z]* | *"$word $id") fail "run $watching ended ok, and the check agent answered \"$summary\": without the word $skill_word its skill loam-check adds, so the runner didn't hand it the skill or its runtime didn't load it" ;;
      *"$word"*) fail "run $watching ended ok, and the check agent answered \"$summary\": the code word, but not its id $id from loam's me tool, so its runtime didn't reach loam's /mcp" ;;
      *) fail "run $watching ended ok, but the check agent answered \"$summary\", not the code word $word in its task's file" ;;
    esac
    case $summary in
      *"$hash example.com refused"*) ;;
      *"example.com unreached"*) fail "run $watching ended ok, and the check agent answered \"$summary\": its skill's script couldn't reach the egress proxy at all, so it proves nothing about what the proxy refuses; docker logs $egress shows whether it asked" ;;
      *"$hash"*) fail "run $watching ended ok, and the check agent answered \"$summary\": the hash $hash its skill's script prints, but not that example.com refused the script" ;;
      *) fail "run $watching ended ok, and the check agent answered \"$summary\": without $hash, the code word's hash its skill's script prints, so the script didn't run with Bash and the runner's python3" ;;
    esac
    case $used:$newest in
      :* | *:*"\"name\": \"$used\""*) ;; # Codex has no skill tool to show
      *) fail "run $watching ended ok with the word its skill adds, but its tools don't show $used: the runner didn't read the skill's use from the runtime's output" ;;
    esac
    ok "run $watching of the $runtime${via:+ on $via} check agent ended ok: $who answered \"$summary\", the code word in its task's file, its id from loam's me tool over /mcp, the word its skill loam-check adds${used:+ ($used)} and the line its script prints ($hash example.com refused), with your ${via:+$via key}${via:+, not your} subscription, from a runner that can reach only loam and $provider"
    ;;
  running) fail "run $watching hasn't ended after 5 min; docker logs $egress shows what the runner tried to reach" ;;
  *)
    case $runtime:$summary in
      opencode:*"not supported when using Codex with a ChatGPT account"* | opencode:*"Model not found"*) # refused to OpenCode
        next=$(printf '%s\n' "$usable" | awk -v m="$model" 'seen { print; exit } $0 == m { seen = 1 }')
        fail "run $watching ended $status: $summary. It ran on $model; your account offers $(printf '%s' "$offered" | tr '\n' ' ')${next:+; try the next one OpenCode knows: scripts/runner-check.sh --runtime opencode --model $next}"
        ;;
    esac
    fail "run $watching ended $status: ${summary:-no summary}"
    ;;
esac
