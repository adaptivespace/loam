#!/usr/bin/env bash
# Save a readable copy of your goals, occurrences, tags and comments as JSON (docs/OPERATIONS.md B4).
# No credentials are in it, so it's safe to keep anywhere; scripts/backup.sh has everything else.
# Writes FOLDER/loam-YYYY-MM-DD.json; running it again the same day replaces that day's file.
#
# Usage: scripts/export.sh [--dir FOLDER]
#   --dir FOLDER   where the file goes (default: $LOAM_BACKUP_DIR, else ~/loam-backups)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

while [ $# -gt 0 ]; do
  case $1 in
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder (empty: an unset variable?)"; BACKUP_DIR=$(abspath "$2"); shift ;;
    -h | --help) usage ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
[ ! -e "$BACKUP_DIR" ] || [ -d "$BACKUP_DIR" ] || fail "$BACKUP_DIR exists and isn't a folder"
need_running

mkdir -p "$BACKUP_DIR"
target="$BACKUP_DIR/loam-$(date +%F).json"
partial="$target.partial"
cleanup() { rm -f "$partial"; }

docker exec "$CONTAINER" loam export >"$partial" || fail "loam export failed (error above); nothing was written"
[ "$(head -c 1 "$partial")" = "{" ] || fail "loam export didn't print JSON"
mv -f "$partial" "$target"
ok "exported to $target ($(wc -c <"$target" | tr -d ' ') bytes)"
