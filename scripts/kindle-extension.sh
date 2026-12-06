#!/usr/bin/env bash
# Connect a browser's Kindle extension (docs/OPERATIONS.md J11). Run it where loam runs (over SSH from the Mac with the
# browser is fine: what it prints lands there). It adds the Kindle integration to loam if there's none (and switches it
# on), mints a push token for one browser and prints it once, with loam's push address, as the one line to paste into
# the extension's Options. Then where the extension's folder is (in a checkout of loam on the browser's machine), and
# the one command that runs the check from there. Each run mints another token, for another browser; Settings →
# Sources → Kindle lists them, and revokes one.
#
# --check, once, before you press Start syncing in the extension: reads what its Options → Check saved, as a push would
# and changing nothing, and says how the extension read Amazon (a background fetch, or only the notebook's tab), whether
# loam reads your notebook as its fixtures (tests/fixtures/kindle/) have it, and whether Kindle's locations are those of
# the highlights loam has (an import's), so a sync takes them over instead of doubling them. A file it read here it offers to
# delete afterwards: it holds your highlights.
#
# Usage: scripts/kindle-extension.sh [--yes] [--check [FILE | -]]
#   --check [FILE]   the check; FILE defaults to the newest loam-kindle-check*.json in ~/Downloads; - reads it on stdin
#                    (the command step 1 prints pipes it so from the browser's machine)
#   --yes            delete FILE after a check that found nothing, without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

check=0 file=""
while [ $# -gt 0 ]; do
  case $1 in
    --check)
      check=1
      if [ -n "${2:-}" ] && { [ "$2" = - ] || [ "${2#-}" = "$2" ]; }; then
        if [ "$2" = - ]; then file=-; else file=$(abspath "$2"); fi
        shift
      fi
      ;;
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
nowhere="loam isn't running here: run this where loam runs (docs/OPERATIONS.md J11), not on the machine with your browser"
command -v docker >/dev/null || fail "$nowhere"
docker info >/dev/null 2>&1 || fail "Docker isn't running here: start it, then run this again (if loam runs elsewhere, run it there: docs/OPERATIONS.md J11)"
[ "$(state)" != missing ] || fail "$nowhere"
need_running

delete_saved() { # delete_saved <file>: asks first, unless --yes; a no keeps it
  local answer=y
  if [ "$YES" != 1 ]; then
    if [ ! -t 0 ]; then
      echo "Delete $1 when you're done: it holds your highlights."
      return 0
    fi
    read -r -p "Delete $1 now? It holds your highlights. [y/N] " answer
  fi
  case $answer in
    y | Y | yes | YES) rm -f "$1" && echo "Deleted $1." ;;
    *) echo "Kept $1: delete it when you're done, it holds your highlights." ;;
  esac
}

if [ "$check" = 1 ]; then
  if [ -z "$file" ]; then
    for saved in "$HOME"/Downloads/loam-kindle-check*.json; do # a second one is "loam-kindle-check (1).json"
      if [ -f "$saved" ] && { [ -z "$file" ] || [ "$saved" -nt "$file" ]; }; then file=$saved; fi
    done
    [ -n "$file" ] || fail "there's no loam-kindle-check.json in ~/Downloads here: run the check command step 1 printed, on the Mac with the browser (docs/OPERATIONS.md J11)"
  fi
  [ "$file" = - ] || [ -f "$file" ] || fail "there's no file at $file"
  rc=0
  if [ "$file" = - ]; then
    where="the file on the browser's machine"
    step "What loam reads in $where"
    docker exec -i "$CONTAINER" loam kindle-check || rc=$?
  else
    where=$file
    step "What loam reads in $where"
    docker exec -i "$CONTAINER" loam kindle-check <"$file" || rc=$?
  fi
  keep="Keep $where, out of the repository (it holds your highlights), and tell me: the fix makes neutral fixtures from it"
  case $rc in
    0) if [ "$file" != - ]; then delete_saved "$file"; fi
       ok "press Start syncing in the extension's Options" ;;
    5) ok "loam reads your notebook, with a note above: press Start syncing. $keep" ;;
    3) fail "a sync would bring those highlights twice (above): don't press Start syncing. $keep" ;;
    4) fail "loam can't read your notebook (above): don't press Start syncing. $keep" ;;
    *) fail "loam kindle-check failed (why is above); nothing was changed" ;;
  esac
  exit 0
fi

need_url
case $URL in https://*) ;; *) fail "loam is reached at $URL, and the extension pushes over https only: set LOAM_PUBLIC_URL to loam's https address" ;; esac
step "Kindle in loam, and a push token for this browser"
out=$(docker exec "$CONTAINER" loam integration add-kindle) || fail "loam couldn't add Kindle or mint its token (error above); nothing was changed"
id=$(printf '%s' "$out" | cut -f1) what=$(printf '%s' "$out" | cut -f2) token=$(printf '%s' "$out" | cut -f3)
case $what in
  added) echo "Added Kindle to loam: Settings → Sources → Kindle." ;;
  "switched on") echo "Switched Kindle on in loam." ;;
  *) echo "Kindle is in loam already: this is another token, for another browser." ;;
esac

step "Load the extension, on the machine with the browser"
origin=$(git remote get-url origin 2>/dev/null || true)
echo "It's the folder extension/kindle of a checkout of loam there${origin:+ (git clone $origin, if it has none)}."
echo "Chrome or Arc: chrome://extensions → Developer mode on → Load unpacked → that folder."
echo "Firefox, until a signed build: about:debugging → This Firefox → Load Temporary Add-on → its manifest.json (gone when Firefox restarts)."

step "Paste this line into the extension's Options → Connect, then Save. It's shown this once"
printf '%s/api/v1/integrations/%s/push %s\n' "$URL" "$id" "$token"

# The check, from the browser's machine: its file piped over SSH to this one, by the address that machine reached this
# one at (this session's, when it's over SSH), into this checkout with the PATH this run found docker on.
session=${SSH_CONNECTION:-}
here=$(printf '%s' "$session" | cut -d ' ' -f 3) port=$(printf '%s' "$session" | cut -d ' ' -f 4)
here=$(id -un)@${here:-$(hostname)}
if [ -n "$port" ] && [ "$port" != 22 ]; then here="-p $port $here"; fi
remote="cd $(printf '%q' "$PWD") && PATH=$(printf '%q' "$PATH") scripts/kindle-extension.sh --check -"
step "The check, later, in a terminal on the machine with the browser (docs/OPERATIONS.md J11 step 2)"
printf 'ssh %s %q < ~/Downloads/loam-kindle-check.json && rm -i ~/Downloads/loam-kindle-check.json\n' "$here" "$remote"
ok "next, in Options: Check, then the command above (docs/OPERATIONS.md J11)"
