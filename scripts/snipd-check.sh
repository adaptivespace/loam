#!/usr/bin/env bash
# Answer what ADR 0036 left to check live about Snipd's API (docs/OPERATIONS.md J12), once loam is signed in to Snipd
# (scripts/snipd-login.sh). It prints Snipd's answers, counts and forms only, never what your snips say: how long the
# token has lasted, the listing's batches, whether Snipd takes snip_created_time and in what form, whether an episode's
# id is the one in its link, and what exporting an episode with no snips left answers. Then it asks you to delete a
# snip in Snipd and says whether that moved the high-water mark. With --pairing it then signs in once more (which
# replaces loam's token) to say how long Snipd holds the sign-in's wait, what the address answers once used, and
# whether the token it replaced still works. Copy what it prints into the issue.
#
# Usage: scripts/snipd-check.sh [--pairing]
#   --pairing   sign in again too, for the pairing's questions
set -euo pipefail
. "$(dirname "$0")/lib.sh"

pairing=0
case ${1:-} in -h | --help) usage ;; --pairing) pairing=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
[ -t 0 ] || fail "it asks you to delete a snip in Snipd half-way: run it in a terminal"
docker exec "$CONTAINER" loam snipd-login --check >/dev/null 2>&1 || fail "loam holds no Snipd sign-in yet: run scripts/snipd-login.sh first"

step "1/3 What Snipd answers"
out=$(docker exec "$CONTAINER" loam snipd-check) || { printf '%s\n' "$out"; fail "Snipd didn't answer all of it (above)"; }
printf '%s\n' "$out"
mark=$(printf '%s\n' "$out" | sed -n 's/^high-water mark: //p')

step "2/3 Does deleting a snip move the high-water mark?"
echo "In Snipd, delete a snip you don't need, one you made before now (making one moves the mark too). If you have none to"
echo "spare, type skip, make one in Snipd and run this again: then delete that one here."
read -r -p "Press Enter once you've deleted it, or type skip: " answer
if [ "$answer" = skip ]; then
  echo "skipped"
else
  moved=$(docker exec "$CONTAINER" loam snipd-check --mark "$mark") || { printf '%s\n' "$moved"; fail "Snipd didn't answer (above)"; }
  printf '%s\n' "$moved" | grep '^a deletion moves the mark' || fail "loam didn't say (above)"
fi

step "3/3 The pairing"
if [ "$pairing" = 1 ]; then
  docker exec -it "$CONTAINER" loam snipd-login --probe || fail "the sign-in didn't complete (the reason is above); loam keeps the token it had"
else
  echo "skipped: scripts/snipd-check.sh --pairing signs in once more to answer them"
fi
ok "Snipd's answers are above: copy them into the issue"
