#!/usr/bin/env bash
# Ask your memory eval's questions and keep the answers for scoring by hand: each question through
# today's recall (User & Memory's search over every agent's memories, the closest 5) and through Honcho's workspace chat
# (Honcho v3.1 or later, with an LLM), side by side. QUESTIONS is a JSON list of {"category", "question", "expected"}
# (category one of updates, timing, across sessions, roles, abstain; expected optional), as in
# docs/memory-eval-example.json. Your questions and the answers come from your own memories: keep both out of the
# repository (it refuses a FOLDER in a git checkout that doesn't ignore it and its files, and any in loam's). FOLDER (new, or empty) gets answers.csv (a row per question, with empty score columns), summary.csv (a row
# per category, to total the scores in) and run.json (when, against which Honcho, how), readable by you only.
# Read-only: it asks, and changes nothing in loam or Honcho; each chat answer costs a call to Honcho's LLM.
# You should see "OK: N answers to score in" the folder.
#
# Usage: scripts/memory-eval.sh QUESTIONS FOLDER
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; esac
[ $# = 2 ] || fail "give the questions file and the folder for the answers (see $0 --help)"
questions=$(abspath "$1")
folder=$(abspath "$2")
[ -f "$questions" ] || fail "there's no file $questions"
outside_git "$folder" answers.csv summary.csv run.json
if [ -e "$folder" ]; then
  [ -d "$folder" ] || fail "$folder is there and isn't a folder"
  [ -z "$(ls -A "$folder")" ] || fail "$folder isn't empty; give a new folder, so no earlier answers are overwritten"
fi
need tar
need_running

mkdir -p "$folder"
chmod 700 "$folder"
unpacked="$folder/.partial"
cleanup() { rm -rf "$unpacked"; }
mkdir "$unpacked"
# The tar comes whole once every question is asked, so a failure midway leaves nothing behind. Its named files
# only, never a link.
docker exec -i "$CONTAINER" loam memory eval <"$questions" | tar -x -C "$unpacked" answers.csv summary.csv run.json ||
  fail "the eval stopped (why is above); nothing was written"
for f in answers.csv summary.csv run.json; do
  [ ! -L "$unpacked/$f" ] || fail "the eval's $f is a link; nothing was kept"
  [ -s "$unpacked/$f" ] || fail "the eval wrote no $f; nothing was kept"
done
chmod 600 "$unpacked"/*
mv "$unpacked"/answers.csv "$unpacked"/summary.csv "$unpacked"/run.json "$folder/"
asked=$(sed -n 's/^ *"questions": \([0-9]*\),$/\1/p' "$folder/run.json")
ok "$asked answers to score in $folder: answers.csv, then their totals in summary.csv"
