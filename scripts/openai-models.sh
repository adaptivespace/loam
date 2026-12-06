#!/usr/bin/env bash
# The models your ChatGPT account offers for OpenCode and Codex agents (docs/OPERATIONS.md H10): loam asks your account, with the
# login it holds, as Codex CLI asks for its model picker; which ones you get depends on your plan and on OpenAI's
# rollouts and retirements, so loam names none of its own. Codex's default for your account comes first. With OpenCode
# in the runner image, each is checked against the models it knows: a run on one it doesn't know fails. Codex runs any
# of them. Put one in an agent's **Model**; scripts/runner-check.sh --runtime opencode (or codex) runs the check agent
# on the first. Nothing secret is shown.
#
# Usage: scripts/openai-models.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
docker exec "$CONTAINER" loam openai-login --check >/dev/null || fail "loam holds no ChatGPT login; run scripts/openai-login.sh first"
docker image inspect "$RUNNER_IMAGE" >/dev/null 2>&1 || fail "there's no $RUNNER_IMAGE image; run scripts/runner-setup.sh first"
case " $(built_runtimes) " in
  *" opencode "* | *" codex "*) ;;
  *) need_runtime opencode ;; # stops, with the command that adds it
esac

step "The models your ChatGPT account offers, its default first"
models=$(openai_models) || fail "loam couldn't list them (the reason is above)"
while IFS=$'\t' read -r model known; do
  if [ "$known" = known ]; then echo "  $model"; else echo "  $model (OpenCode in the runner doesn't know it: an agent on it fails)"; fi
done <<<"$models"
case $models in *$'\t'known*) ;; *) fail "OpenCode in $RUNNER_IMAGE knows none of them; it needs a newer OpenCode (runner/Dockerfile)" ;; esac
ok "an OpenCode agent's Model can be any of these that OpenCode knows, a Codex agent's any of them"
