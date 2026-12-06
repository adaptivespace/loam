#!/usr/bin/env bash
# Add a skill to loam's skill library, or a new version of one (docs/OPERATIONS.md P2), from the skill folders (each with a
# SKILL.md) in ~/.claude/skills. It lists each with what importing it would do (new, unchanged v2, v2→v3, or refused
# and why), asks which to import (only those you pick are), then for each shows what loam leaves out (.venv/,
# __pycache__/, …), its warnings and its changes as a diff, asks again, and imports exactly what that diff showed as its
# next version. Nothing in a skill runs while it's imported, and no agent sees a skill until you assign it to one.
# A skill whose files haven't changed stays as it is, so it's safe to run again.
#
# Usage: scripts/skill-import.sh [--dir FOLDER] [--yes] [NAME...]
#   NAME     the skill folders to import, e.g. asd-ste100 (default: it lists them and asks)
#   --dir    the folder your skills are in (default ~/.claude/skills; a symlink is followed)
#   --yes    don't ask: import the NAMEs given, or with none every skill that's new or changed
set -euo pipefail
. "$(dirname "$0")/lib.sh"

dir=$HOME/.claude/skills names=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --yes | -y) YES=1 ;;
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder"; dir=$(abspath "$2"); shift ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) names="$names $1" ;;
  esac
  shift
done
[ -d "$dir" ] || fail "there's no folder $dir"
dir=$(cd -P "$dir" && pwd)
need tar
need_running

tarball=$(mktemp)
cleanup() { rm -f "$tarball"; }
pack() { # pack <folder>: the folder as a tar (no macOS ._ files), once: what loam checks is what it then imports
  (cd -P "$dir/$1" && COPYFILE_DISABLE=1 tar -cf - .) >"$tarball"
}
loam_import() { # loam_import <skill-import options>...: the folder last packed, to loam
  docker exec -i "$CONTAINER" loam skill-import "$@" <"$tarball"
}

step "Your skills in $dir"
folders="" summaries="" n=0
for path in "$dir"/*/; do
  [ -f "$path/SKILL.md" ] || continue
  folder=$(basename "$path")
  case $folder in *[[:space:]]*) echo "  $folder: skipped, its name has a space" >&2; continue ;; esac
  pack "$folder"
  line=$(loam_import --dry-run --summary) || fail "loam couldn't look at $folder (error above)"
  name=$(cut -f1 <<<"$line")
  other=$(awk -F'\t' -v n="$name" '$2 == n && n != "-" { print $1; exit }' <<<"$summaries")
  if [ -n "$other" ]; then # importing both would make each a version of the other
    line=$(printf '%s\t%s\trefused: its SKILL.md names it %s, as the folder %s does; rename one' "$name" "$(cut -f2 <<<"$line")" "$name" "$other")
  fi
  folders="$folders $folder" n=$((n + 1))
  summaries="$summaries$folder	$line
"
  printf '%3d) %-24s %s\n' "$n" "$folder" "$(cut -f3 <<<"$line")"
done
[ -n "$folders" ] || fail "no folder in $dir has a SKILL.md"
summary() { # summary <folder>: its "name<TAB>latest version<TAB>what" line from the list above
  awk -F'\t' -v f="$1" '$1 == f { print $2 "\t" $3 "\t" $4 }' <<<"$summaries"
}
importable() { # the folders that are new or changed
  awk -F'\t' '$4 == "new" || $4 ~ /^v[0-9]+→/ { printf "%s ", $1 }' <<<"$summaries"
}

if [ -z "$names" ] && [ "$YES" = 1 ]; then
  names=$(importable)
elif [ -z "$names" ]; then
  [ -t 0 ] || fail "which skills? Name them, or run it in a terminal, or pass --yes for every new or changed one"
  picked=""
  ask picked "Which to import? Their numbers or names, separated by spaces, or all"
  [ "$picked" != all ] || picked=$(importable)
  for word in $picked; do
    case $word in
      *[!0-9]*) names="$names $word" ;;
      *) if [ "$word" -lt 1 ] || [ "$word" -gt "$n" ]; then fail "there's no number $word in the list"; fi
        names="$names $(cut -d ' ' -f $((word + 1)) <<<"$folders")" ;;
    esac
  done
fi

imported="" unchanged="" refused="" skipped=""
for folder in $names; do
  case " $folders " in *" $folder "*) ;; *) fail "there's no skill folder $folder in $dir (the list above has them)" ;; esac
  line=$(summary "$folder")
  name=$(cut -f1 <<<"$line") base=$(cut -f2 <<<"$line") what=$(cut -f3 <<<"$line")
  case $what in
    refused:*) refused="$refused $folder"; continue ;;
    unchanged*) unchanged="$unchanged $name"; continue ;;
  esac
  step "$name: $what"
  pack "$folder"
  loam_import --dry-run || fail "loam couldn't look at $folder (error above)"
  if [ "$YES" != 1 ]; then
    [ -t 0 ] || fail "'Import $name?' needs an answer: run it in a terminal, or pass --yes"
    reply=""
    read -r -p "Import $name ($what)? [y/N] " reply
    case $reply in y | Y | yes | YES) ;; *) skipped="$skipped $name"; continue ;; esac
  fi
  out=$(loam_import --base "$base") || fail "loam didn't import $name (error above); if it changed meanwhile, run this again"
  echo "$out"
  imported="$imported $(cut -d ' ' -f 1,2 <<<"$out")"
done

[ -z "$refused" ] || fail "loam refuses$refused: the list above says why. Change them in $dir and run this again"
said="imported:${imported:- none}"
[ -z "$unchanged" ] || said="$said; unchanged:$unchanged"
[ -z "$skipped" ] || said="$said; skipped:$skipped"
ok "$said"
