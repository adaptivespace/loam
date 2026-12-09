#!/usr/bin/env bash
# May this pull request merge, as far as CI goes? Only when its latest CI run (.github/workflows/gate.yml) is green in
# every job, the gate and each suite's (test-py-1…, test-web, e2e-1…), for the pull request's head as it is now,
# and on its base (main) as it is now. A pull request's run tests its branch merged, when it was pushed, into main as
# main was then; once something else has merged, that tree isn't what would land. Reads GitHub through gh, with the
# access gh already has; changes nothing. Prints one line, "OK: current …", or says which of the three fails, and what
# to do: not green (a run from before CI ran the suites in these jobs has none of them), an older head, or main moved
# (or the base changed since the run, as when the slice below in a stack merged: it names the base the run tested on).
# The personal check (.github/workflows/personal.yml, with its gitleaks job) must be green for the head too:
# nothing personal, and no secret, merges.
# So must runtime-check (.github/workflows/runtime-check.yml) when it ran for the head: it runs only on a pull request
# that changes a runtime's pin or the code it checks.
#
# Usage: scripts/ci-current.sh PR
#   PR  the pull request's number, e.g. 476
set -euo pipefail
. "$(dirname "$0")/lib.sh"

pr=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$pr" ] || fail "one pull request at a time"; pr=$arg ;; esac
done
case $pr in "" | *[!0-9]*) fail "which pull request? e.g. $0 476" ;; esac
need gh

read -r sha base < <(gh api "repos/{owner}/{repo}/pulls/$pr" --jq '"\(.head.sha) \(.base.ref)"') ||
  fail "can't read pull request #$pr (the error is above)"

# The newest pull_request run for this head; a run by hand (workflow_dispatch) tests the branch, not the merge.
run=$(gh api "repos/{owner}/{repo}/actions/workflows/gate.yml/runs?event=pull_request&head_sha=$sha&per_page=1" \
  --jq '.workflow_runs[0] // empty | "\(.id) \(.status) \(.conclusion) \(.created_at)"')
[ -n "$run" ] || fail "an older head: CI hasn't run for #$pr's head ${sha:0:7}, pushed after the last run; wait for its run"
read -r id status conclusion created <<<"$run"
[ "$status" = completed ] || fail "not green: run $id for ${sha:0:7} is $status; wait for it"
answer=$(gh api "repos/{owner}/{repo}/actions/runs/$id/jobs" \
  --jq '"\(all(.jobs[]; .conclusion == "success")) \([.jobs[] | "\(.name)=\(.conclusion)"] | sort | join(" "))"')
read -r green jobs <<<"$answer"
# Each suite's job, by gate.yml's names: pytest's and Playwright's shards (test-py-1, e2e-1, …) and test-web.
for suite in test-py- test-web= e2e-; do
  case " $jobs" in *" $suite"*) ;; *)
    fail "no full suites in this run: run $id for ${sha:0:7} has only ($jobs), from before CI ran them as test-py-…, test-web and e2e-…; merge origin/main into the branch (that runs CI again)" ;;
  esac
done
if [ "$conclusion" != success ] || [ "$green" != true ]; then
  fail "not green: run $id for ${sha:0:7} ended $conclusion ($jobs)"
fi
personal=$(gh api "repos/{owner}/{repo}/actions/workflows/personal.yml/runs?event=pull_request&head_sha=$sha&per_page=1" \
  --jq '.workflow_runs[0] // empty | "\(.id) \(.status) \(.conclusion)"')
[ -n "$personal" ] || fail "no personal check: personal.yml hasn't run for #$pr's head ${sha:0:7}; wait for it, or, for a branch from before it, merge origin/main into the branch"
read -r pid pstatus pconclusion <<<"$personal"
[ "$pstatus" = completed ] || fail "the personal check isn't done: run $pid for ${sha:0:7} is $pstatus; wait for it"
[ "$pconclusion" = success ] || fail "the personal check isn't green: run $pid for ${sha:0:7} ended $pconclusion; its log names each file and line"
# runtime-check.yml runs only on a pull request that changes a runtime's pin or the code it checks: none is fine, one
# must be green.
runtime=$(gh api "repos/{owner}/{repo}/actions/workflows/runtime-check.yml/runs?event=pull_request&head_sha=$sha&per_page=1" \
  --jq '.workflow_runs[0] // empty | "\(.id) \(.status) \(.conclusion // "")"')
if [ -n "$runtime" ]; then
  read -r rid rstatus rconclusion <<<"$runtime"
  if [ "$rstatus" != completed ] || [ "$rconclusion" != success ]; then
    fail "runtime-check isn't green: run $rid for ${sha:0:7} is $rstatus${rconclusion:+, $rconclusion}; wait for it, or rerun its failed job if it flaked"
  fi
fi

# Which commit of the base the run merged the branch into: its gate says so (the "Tested on" step), as no API does.
gate=$(gh api "repos/{owner}/{repo}/actions/runs/$id/jobs" --jq '.jobs[] | select(.name == "gate") | .id')
tested=$(gh api "repos/{owner}/{repo}/actions/jobs/$gate/logs" | sed -n 's/^[^ ]* ci-base \([0-9a-f]\{40\}\)$/\1/p')
tested=${tested%%$'\n'*}
[ -n "$tested" ] || fail "run $id's gate doesn't say which $base it tested (its 'Tested on' step); push to run CI again"
tip=$(gh api "repos/{owner}/{repo}/git/ref/heads/$base" --jq .object.sha)
if [ "$tested" != "$tip" ]; then
  # The base the run tested on, if the pull request's base was changed since: the first change after the run says what
  # it was before. No REST answer names it, so GraphQL; without an answer, the message below still refuses.
  # shellcheck disable=SC2016 # GraphQL's variables, not shell's
  changes='query($owner: String!, $repo: String!, $pr: Int!, $since: DateTime!) { repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) { timelineItems(since: $since, first: 1,
      itemTypes: [BASE_REF_CHANGED_EVENT, AUTOMATIC_BASE_CHANGE_SUCCEEDED_EVENT]) {
        nodes { ... on BaseRefChangedEvent { previousRefName } ... on AutomaticBaseChangeSucceededEvent { oldBase } } } } } }'
  old=$(gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr="$pr" -f since="$created" -f query="$changes" \
    --jq '.data.repository.pullRequest.timelineItems.nodes[0] // empty | .previousRefName // .oldBase') || old=""
  if [ -n "$old" ] && [ "$old" != "$base" ]; then
    fail "the base changed: run $id tested on $old at ${tested:0:7}, and #$pr now merges into $base, at ${tip:0:7}; merge origin/$base into the branch (that runs CI again)"
  fi
  fail "$base moved: run $id tested on $base at ${tested:0:7}, which is now at ${tip:0:7}; merge origin/$base into the branch (that runs CI again)"
fi

ok "current: run $id is green for #$pr's head ${sha:0:7} on $base at ${tip:0:7}"
