#!/usr/bin/env bash
# Save a copy of every memory your agents keep about you (docs/OPERATIONS.md L3), before anything changes in Honcho: each
# conclusion in loam's workspace, and each memory still waiting in loam, with its agent, source (agent, message,
# comment, run), run, level and text. Restricted ones are in it too, marked "restricted": true (one without loam's
# record counts as restricted), so the file is private: it's written readable by you only (mode 600). Read-only: it
# lists, in Honcho and in loam, and changes nothing in either. JSON or CSV, by the file's extension.
# It refuses to replace a file that's there already.
# You should see "OK: exported N memories (R restricted, W waiting) to" the file.
#
# Usage: scripts/memory-export.sh FILE.json | FILE.csv
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") fail "say where the export goes: a file ending .json or .csv (see $0 --help)" ;; esac
[ $# = 1 ] || fail "one file only (see $0 --help)"
target=$(abspath "$1")
case $target in *.json) format=json ;; *.csv) format=csv ;; *) fail "$1 must end .json or .csv" ;; esac
[ ! -e "$target" ] || fail "$target is there already; nothing was written (pick a new name, or move it away)"
need_running
mkdir -p "$(dirname "$target")"

partial="$target.partial"
cleanup() { rm -f "$partial"; }
rm -f "$partial" # one an earlier run left would keep its mode
(umask 077 && : >"$partial")
said=$(docker exec "$CONTAINER" loam memory export --format "$format" 2>&1 >"$partial") ||
  fail "loam memory export failed; nothing was written. It said: $said"
[ -s "$partial" ] || fail "loam memory export printed nothing; nothing was written"
mv -f "$partial" "$target"
ok "${said##*$'\n'} to $target"
