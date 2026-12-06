#!/usr/bin/env bash
# Check by hand what GitHub does with loam's writes, on a real token, right after deploying loam's first write to GitHub
# (docs/OPERATIONS.md R5, ADR 0063 part 4): what no fake can say. It works only on the account's own public
# repository loam-act-check, with one open pull request of two commits, which you make once on github.com (it says how
# when there's none), and makes a fixed list of requests of its own there, never anywhere else: a comment by repository
# id; a read it may not do (the webhooks), for GitHub's X-Accepted-GitHub-Permissions header; a comment on a locked
# conversation; a reference to the pull request from its one issue; a label that doesn't exist and one with a space, a /
# and an accent; a review with line comments, and one of the first commit; whether the token sees a private fork. Each
# check prints what GitHub did and PASS, FAIL or NOT SEEN, under the pull request it's for (4c, 4d, 4e, 4a). Then it
# cleans up: its comments, labels and line comments go; its issue stays, closed, for the next run, and its reviews stay
# (GitHub keeps a submitted review), their text saying so. It runs in loam's container with the account's stored token,
# which it never shows.
#
# Usage: scripts/github-act-check.sh [NAME]
#   NAME    the GitHub account, e.g. octo-owner; asked for when left out
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one account at a time"; name=$arg ;; esac
done
[ -n "$name" ] || ask name "Which GitHub account? Its name, as in github.com/NAME"
name=${name#@}
[[ ${#name} -le 39 && $name =~ ^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$ ]] ||
  fail "'$name' isn't a GitHub account's name: letters, digits and single hyphens, at most 39"
need_running

step "What GitHub does with loam's writes, on $name/loam-act-check"
docker exec "$CONTAINER" loam github act-check "$name" || fail "a check failed, or the repository isn't ready (above)"
ok "GitHub's answers are above"
