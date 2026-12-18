#!/usr/bin/env bash
# Back up loam's database and attachments to this machine (docs/OPERATIONS.md B4).
# An online backup inside the container (safe while loam runs), copied off the box, checked with
# PRAGMA integrity_check, then put in place as FOLDER/loam-YYYY-MM-DD.db. Daily copies older than 14 days
# are deleted afterwards; other files in FOLDER (such as scripts/deploy.sh's) are never touched.
# Running it again the same day replaces that day's copy.
# The notes kept in loam are in that copy, with their history and images; git vaults aren't (they're on their git host).
# If the notes can't be read, no copy is made.
# Attachments go to FOLDER/attachments/<id>: files never change, so only the ones it doesn't have yet are copied,
# each checked against the sha256 in the database. It fails if a file in loam is missing or damaged.
#
# Usage: scripts/backup.sh [--dir FOLDER] [--path-to FILE]
#   --dir FOLDER      where the copies go (default: $LOAM_BACKUP_DIR, else ~/loam-backups)
#   --path-to FILE    also write the copy's path to FILE, for a script that uses the backup next: the day may have
#                     changed since this run named it
set -euo pipefail
. "$(dirname "$0")/lib.sh"

usage_extra() { # the exact line for a nightly job, with this checkout's real path
  printf '\nFor a nightly backup, run this line from a scheduled job (cron, launchd, your own backup script), with\n'
  printf 'the folder you want after --dir:\n'
  printf '  "%s/scripts/backup.sh" --dir "%s"\n' "$(pwd)" "$BACKUP_DIR"
}

path_to=""
while [ $# -gt 0 ]; do
  case $1 in
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder (empty: an unset variable?)"; BACKUP_DIR=$(abspath "$2"); shift ;;
    --path-to) [ -n "${2:-}" ] || fail "--path-to needs a file"; path_to=$(abspath "$2"); shift ;;
    -h | --help) usage ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
[ ! -e "$BACKUP_DIR" ] || [ -d "$BACKUP_DIR" ] || fail "$BACKUP_DIR exists and isn't a folder"
need sqlite3
need_running

mkdir -p "$BACKUP_DIR"
KEEP_DAYS=14 # daily copies kept, the same as the nightly rotation
target="$BACKUP_DIR/loam-$(date +%F).db" # the day read once: a caller gets this name (--path-to), never reads the date again
partial="$target.partial"
cleanup() { rm -f "$partial" "$BACKUP_DIR"/attachments/*.partial; }

step "Back up inside the container"
docker exec "$CONTAINER" loam backup /data/backup/loam.db || fail "loam backup failed (error above); no copy was made"

step "Copy to $BACKUP_DIR and check it"
docker cp "$CONTAINER:/data/backup/loam.db" "$partial" >/dev/null
check_db "$partial"
mv -f "$partial" "$target"
echo "$target: integrity_check ok"
[ -z "$path_to" ] || printf '%s\n' "$target" >"$path_to"

# staff-engineer: deleting without asking is the point of a nightly rotation. It only touches files named
# exactly like the ones this script writes, and only after today's copy is safely in place.
cutoff=$(date -v-$((KEEP_DAYS - 1))d +%F 2>/dev/null || date -d "$((KEEP_DAYS - 1)) days ago" +%F)
deleted=0
for old in "$BACKUP_DIR"/{titan,loam}-[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].db; do # titan-…: made before the rename
  [ -f "$old" ] || continue
  day=${old##*/}
  day=${day#*-}
  day=${day%.db}
  if [[ $day < $cutoff ]]; then
    rm -f "$old"
    echo "Deleted $old (older than $KEEP_DAYS days)"
    deleted=$((deleted + 1))
  fi
done

step "Copy new attachments to $BACKUP_DIR/attachments"
mkdir -p "$BACKUP_DIR/attachments"
[ ! -L "$BACKUP_DIR/attachments" ] ||
  fail "$BACKUP_DIR/attachments is a symlink, and loam writes the backup folder: make it a folder, as backup.sh writes no attachment through one"
rows=$(sqlite3 "$target" "SELECT id, sha256 FROM attachment;") || fail "can't list the attachments in $target"
copied=0 uncopied="" refused=""
while IFS='|' read -r id sha; do
  [ -n "$id" ] || continue
  is_attachment_id "$id" || { refused="$refused $id"; continue; } # the database is loam's: an id is never a path here
  copy="$BACKUP_DIR/attachments/$id"
  [ ! -f "$copy" ] || continue # files never change: the copy it has is the file
  if docker cp "$CONTAINER:/data/attachments/$id" "$copy.partial" >/dev/null 2>&1 && [ "$(sha256_of "$copy.partial")" = "$sha" ]; then
    mv -f "$copy.partial" "$copy"
    copied=$((copied + 1))
  else
    rm -f "$copy.partial"
    uncopied="$uncopied $id"
  fi
done <<<"$rows"
echo "$copied new attachments copied, each matching its sha256."
# staff-engineer: copies of deleted attachments are never deleted here, like deploy.sh's before-<rev> backups.
# The folder grows with everything ever attached; prune it by hand if that ever matters.

bad=$(bad_attachments)
if [ -n "$bad$uncopied$refused" ]; then
  [ -z "$bad" ] || printf '%s\n' "$bad" | sed 's/^/  /'
  [ -z "$uncopied" ] || echo "  not copied, as loam's file doesn't match its sha256:$uncopied"
  [ -z "$refused" ] || echo "  not copied, as these aren't attachment ids (a ULID each):$(printable "$refused")"
  [ -z "$refused" ] ||
    fail "backed up to $target, but loam's data names the attachments above by ids that aren't loam's: nothing copies or restores those, and loam never makes such an id, so something else changed its data"
  fail "backed up to $target, but attachments are missing or damaged in loam (above). scripts/restore.sh --attachments puts back those $BACKUP_DIR/attachments has a good copy of"
fi
ok "backed up to $target ($deleted older copies deleted, $copied new attachments)"
