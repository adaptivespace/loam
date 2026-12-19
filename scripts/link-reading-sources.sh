#!/usr/bin/env bash
# Link your old notes to the Reader documents they cite (docs/OPERATIONS.md J13), once. A note filed from a Reader
# article leads back to it when loam has a record of it; notes filed before loam recorded every one have none. This lists
# each note whose citation (its frontmatter's sources, or an item of its ### Source section) is a document's title in
# your library, or starts with it, and asks once: y records them all, n none, or the numbers to leave out. Titles that
# more than one document has are listed apart and never recorded. It changes no note and never records a link twice, so
# it's safe to run again. You should see "OK: recorded N links to your reading".
#
# Usage: scripts/link-reading-sources.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

[ $# -eq 0 ] || case $1 in -h | --help) usage ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running

report=$(docker exec "$CONTAINER" loam link-reading </dev/null) || fail "loam couldn't list them (why is above); nothing was recorded"
n=$(printf '%s\n' "$report" | sed -n 's/^\([0-9][0-9]*\) to record, .*/\1/p')
fingerprint=$(printf '%s\n' "$report" | sed -n 's/^fingerprint \([0-9a-f]\{64\}\)$/\1/p')
if [ -z "$n" ] || [ -z "$fingerprint" ]; then fail "loam answered something unexpected: $report; nothing was recorded"; fi
printf '%s\n' "$report" | sed '/^fingerprint /d'
if [ "$n" = 0 ]; then
  ok "nothing to record: every note that cites one document of your library by its title is linked to it already"
  exit 0
fi

printf 'Record these %s links? y records all, n none, or type the numbers to leave out (e.g. 3 7): ' "$n"
answer=
read -r answer || true # no newline at the end, or none at all: what was typed, or nothing
[ -t 0 ] || echo       # the line break a terminal shows, for an answer from a pipe
leave=
case $answer in
  y | Y | yes | YES) ;;
  "" | n | N | no | NO) fail "cancelled; nothing was recorded" ;;
  *)
    read -r -a numbers <<<"${answer//,/ }"
    for number in "${numbers[@]}"; do
      case $number in *[!0-9]* | 0*) fail "'$number' isn't a number on the list; nothing was recorded" ;; esac
      [ "$number" -le "$n" ] || fail "there's no number $number in the list; nothing was recorded"
      leave=${leave:+$leave,}$number
    done
    [ -n "$leave" ] || fail "'$answer' isn't y, n or numbers from the list; nothing was recorded"
    ;;
esac

args=(loam link-reading --record "$fingerprint")
[ -z "$leave" ] || args+=(--leave-out "$leave")
said=$(docker exec "$CONTAINER" "${args[@]}" </dev/null) || fail "nothing was recorded (why is above)"
ok "${said##*$'\n'}"
