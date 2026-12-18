#!/usr/bin/env bash
# Restore loam's data from a backup (docs/OPERATIONS.md B5, §F).
# Everything written since that backup is replaced.
# With loam running and healthy, it restores while loam runs and then restarts it. With loam stopped, crash-looping (a
# damaged database, or one a newer loam migrated) or not healthy, it stops loam and restores from a throwaway container
# of loam's own image on the same volume, as `loam restore --offline` does (loam/offline_restore.py). Either way
# the data it replaces is kept as /data/loam-before-restore-<time>.db, so --undo can put it back; only a file that
# doesn't open as a database or fails its quick_check, or a WAL without its database, is kept as
# /data/loam-damaged-<time>.db* instead, which --undo doesn't put back.
# The notes kept in loam go back too: loam puts them in place as it starts. The version they were at stays in loam, and
# --undo brings it back. A backup with no notes in it (scripts/deploy.sh's) leaves them as they are.
# Attachments: every file the restored data refers to that's missing or damaged in loam is put back from the
# attachments folder beside the backup, checked against its sha256. Files it doesn't refer to are left in place
# until --cleanup.
#
# Usage:
#   scripts/restore.sh [FILE] [--dir FOLDER] [--yes]   restore FILE; without FILE, pick from FOLDER's backups
#   scripts/restore.sh --undo [--yes]                  put back the data the last restore replaced
#   scripts/restore.sh --attachments [--dir FOLDER]    only put back missing or damaged attachments from FOLDER
#   scripts/restore.sh --cleanup [--yes]               delete the data earlier restores kept, the notes folders they set
#                                                      aside, and attachment files no data refers to any more
#   --dir FOLDER   where to look for backups (default: $LOAM_BACKUP_DIR, else ~/loam-backups)
#   --yes          don't ask before restoring or deleting
set -euo pipefail
. "$(dirname "$0")/lib.sh"

mode=file file=""
while [ $# -gt 0 ]; do
  case $1 in
    --undo) mode=undo ;;
    --cleanup) mode=cleanup ;;
    --attachments) mode=attachments ;;
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder (empty: an unset variable?)"; BACKUP_DIR=$(abspath "$2"); shift ;;
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$file" ] || fail "one backup file at a time"; file=$(abspath "$1") ;;
  esac
  shift
done
[ "$mode" = file ] || [ -z "$file" ] || fail "--$mode takes no file"
need docker

kept_copies() { # the data earlier restores kept, oldest first (the names sort by time)
  docker exec "$CONTAINER" sh -c 'ls -1 /data/loam-before-restore-*.db 2>/dev/null || true'
}

SINCE=$(date -u +%Y%m%dT%H%M%SZ) # this restore's start, as loam names a notes folder it moves aside
notes_aside() { # the notes folders loam's start moved aside since then: not a whole base, so the backup's took their place
  local f
  while IFS= read -r f; do
    if [ -z "$f" ] || [[ ${f##*-before-restore-} < $SINCE ]]; then continue; fi
    echo "  The notes' folder wasn't a whole notes base, so the backup's took its place; it's kept whole as $f (docs/OPERATIONS.md B5)."
  done <<<"$(docker exec "$CONTAINER" sh -c 'ls -1d /data/vaults/*-before-restore-* 2>/dev/null || true')"
}

restore_in_place() { # restore_in_place <file in the container>: loam restore while loam runs. Exit 3: it refused the
  # file (not loam's, damaged, or from a newer loam) and changed nothing; any other is a restore that failed (a full
  # disk, I/O, permissions), which may have put the file in place before it stopped
  local rc=0
  docker exec "$CONTAINER" loam restore "$1" || rc=$?
  [ "$rc" != 3 ] || fail "loam restore refused it (error above); your data is unchanged"
  [ "$rc" = 0 ] ||
    fail "the restore failed (error above): loam runs on the data it had, or on the one restored if it failed once that was in place. Once the cause above is fixed, run this again"
}

restart() {
  step "Restart loam"
  docker restart "$CONTAINER" >/dev/null
  wait_healthy || fail "loam didn't come back healthy (log above). Undo with: scripts/restore.sh --undo"
}

PUT_BACK=0
put_back() { # put_back <folder>: the attachments the data refers to that are missing or damaged in loam, from <folder>
  local bad id problem lost=""
  step "Attachments"
  bad=$(bad_attachments)
  while IFS=$'\t' read -r id problem; do
    [ -n "$id" ] || continue
    if backup_copy "$1" "$id" && docker exec -i "$CONTAINER" loam attachment-put "$id" <"$1/$id" >/dev/null; then
      echo "  $id was $problem: put back from $1"
      PUT_BACK=$((PUT_BACK + 1))
    else
      lost="$lost $id"
    fi
  done <<<"$bad"
  [ -z "$lost" ] || fail "these attachments are missing or damaged in loam, and $1 has no good copy of them:$lost"
  echo "Every attachment the data refers to is in place, matching its sha256 ($PUT_BACK put back)."
}

if [ "$mode" = cleanup ]; then
  need_running
  copies=$(kept_copies)
  # the notes folders loam's start set aside (ADR 0072), counted in the container: a name may hold a newline
  folders=$(docker exec "$CONTAINER" sh -c 'ls -1d /data/vaults/*-before-restore-* 2>/dev/null || true')
  set_aside=$(docker exec "$CONTAINER" sh -c 'n=0; for f in /data/vaults/*-before-restore-*; do [ ! -e "$f" ] || n=$((n + 1)); done; echo "$n"')
  unused=$(docker exec "$CONTAINER" loam attachments-cleanup --dry-run)
  [ -n "$copies$folders$unused" ] || { ok "no kept copies or unused attachment files to delete"; exit 0; }
  [ -z "$copies" ] || printf 'These copies of earlier data will be deleted:\n%s\n' "$copies"
  if [ -n "$folders" ]; then
    echo "These notes folders will be deleted. Each is the notes folder as it was when a restore replaced it, and may hold notes newer than the backup restored. To look inside one first, answer no and copy it out of loam with the command after it:"
    while IFS= read -r f; do printf '%s   (docker cp %q .)\n' "$f" "$CONTAINER:$f"; done <<<"$folders" # %q: pasted, a name runs nothing
  fi
  [ -z "$unused" ] || printf 'These attachment files, which no data refers to any more, will be deleted from /data/attachments:\n%s\n' "$unused"
  confirm "Delete them?"
  docker exec "$CONTAINER" sh -c 'rm -f /data/loam-before-restore-*.db && rm -rf /data/vaults/*-before-restore-*'
  docker exec "$CONTAINER" loam attachments-cleanup >/dev/null
  [ "$set_aside" = 0 ] || echo "Deleted $set_aside notes folders set aside by a restore."
  ok "deleted $(printf '%s' "$copies" | grep -c . || true) kept copies and $(printf '%s' "$unused" | grep -c . || true) unused attachment files"
  exit 0
fi

if [ "$mode" = attachments ]; then
  need_running
  put_back "$BACKUP_DIR/attachments"
  ok "attachments checked: $PUT_BACK put back from $BACKUP_DIR/attachments"
  exit 0
fi

if [ "$mode" = undo ]; then
  need_running
  latest=$(kept_copies | tail -n 1)
  [ -n "$latest" ] || fail "no data kept by an earlier restore (nothing like /data/loam-before-restore-*.db)"
  echo "This puts back $latest, the data the last restore replaced, and restarts loam."
  echo "What loam holds now is kept the same way, so running --undo again switches back."
  confirm "Undo the last restore?"
  restore_in_place "$latest"
  restart
  notes_aside
  put_back "$BACKUP_DIR/attachments"
  ok "put back $latest. Log in and check your goals"
  exit 0
fi

need sqlite3
if [ -z "$file" ]; then
  [ -t 0 ] || fail "name the backup file: scripts/restore.sh FILE"
  choices=()
  # titan-…: backups made before the rename, older than every loam-… one
  for f in "$BACKUP_DIR"/titan-*.db "$BACKUP_DIR"/loam-*.db; do if [ -f "$f" ]; then choices=("$f" "${choices[@]+"${choices[@]}"}"); fi; done
  [ ${#choices[@]} -gt 0 ] || fail "no backups in $BACKUP_DIR (pass --dir FOLDER, or a FILE)"
  echo "Backups in $BACKUP_DIR, newest first:"
  PS3="Restore which one? (number) "
  select file in "${choices[@]}"; do [ -n "$file" ] && break; done
  [ -n "$file" ] || fail "nothing chosen"
fi
[ -f "$file" ] || fail "no backup at $file"
check_db "$file"
echo "$file: integrity_check ok, a loam database"

loam=$(state)
# A crash-looping loam reads as running for a few seconds each time: exec into it and it dies half-way through.
# Only a healthy one (or one without a healthcheck) is restored in place; any other is stopped first, which also
# keeps its restart policy from starting it again (Docker doesn't restart a container stopped by hand). One removed
# meanwhile is missing.
if [ "$loam" = running ]; then case $(loam_health) in healthy | none) ;; missing) loam=missing ;; *) loam=stopped ;; esac; fi
case $loam in
  missing) fail "there's no $CONTAINER container; start loam with scripts/up.sh first, then restore" ;;
  running)
    cat <<EOF

loam is running. This will:
  1. copy $file into the container as /data/restore.db
  2. replace the live data with it (the current data is kept as /data/loam-before-restore-<time>.db)
  3. restart loam and wait until it's healthy
  4. remove /data/restore.db
Everything written since that backup is replaced.
EOF
    confirm "Restore $(basename "$file")?"
    cleanup() { docker exec "$CONTAINER" rm -f /data/restore.db >/dev/null 2>&1 || true; }
    step "Restore"
    docker exec -i "$CONTAINER" sh -c 'cat > /data/restore.db' <"$CHECKED" # the bytes check_db checked
    restore_in_place /data/restore.db
    restart
    notes_aside
    put_back "$(dirname "$file")/attachments"
    ;;
  stopped)
    volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$CONTAINER")
    image=$(docker inspect --type container -f '{{.Image}}' "$CONTAINER") # by its id: the image docker start starts
    [ -n "$volume" ] || fail "can't find the $CONTAINER container's /data volume"
    code=$(cat loam/offline_restore.py) # read now: a checkout without it stops here, before loam is stopped
    short=${image#sha256:}
    cat <<EOF

loam isn't running healthily (stopped, restarting because it can't start, or not healthy). This will:
  1. stop the $CONTAINER container
  2. in a throwaway container of its image (${short:0:12}) on the volume $volume, restore $file into a database of
     its own, migrated to that image's version
  3. put it in place of loam.db, which is kept as loam-before-restore-<time>.db (as loam-damaged-<time>.db* if it
     doesn't open as a database or fails its quick_check)
  4. start loam and wait until it's healthy
Everything written since that backup is replaced.
EOF
    confirm "Restore $(basename "$file") with loam stopped?"
    step "Restore with loam stopped"
    echo "  Ctrl-C is ignored until it's done."
    trap '' INT TERM # the whole foreground group gets Ctrl-C: the restore in its container too, and it must finish
    docker stop "$CONTAINER" >/dev/null
    # loam/offline_restore.py from this checkout, which is `loam restore --offline` (ADR 0056), with the python of
    # loam's own image: the version it starts again, which its `loam restore` migrates the backup to. An image without
    # that command (scripts/rollback.sh to one from before it) runs it too: it needs the standard library and `loam
    # restore` only; -I keeps the image's working directory off its sys.path. It prints where it kept loam.db (nothing:
    # there was none). Exit 3: loam restore refused the backup, and loam.db is as it was; any other is a restore that
    # failed (a full disk, I/O, permissions; an image from an earlier version exits 1 for a refusal too).
    rc=0
    kept=$(docker run --rm -i --network none -v "$volume:/data" --entrypoint python "$image" -I -c "$code" - <"$CHECKED") || rc=$?
    trap - INT TERM
    [ "$rc" != 3 ] || fail "loam restore refused $file (error above), so your data is as it was; loam is still stopped"
    [ "$rc" = 0 ] ||
      fail "the restore failed (error above); loam is stopped, with the data before this (or the one restored, if it stopped once that was in place). Once the cause above is fixed, run this again"
    step "Start loam"
    docker start "$CONTAINER" >/dev/null
    wait_healthy || fail "loam didn't come back healthy (log above)"
    notes_aside
    put_back "$(dirname "$file")/attachments"
    case $kept in
      */loam-before-restore-*) ;; # kept as a restore in place keeps it: the same end
      */loam-damaged-*) ok "restored $file; what it replaced isn't a whole database and is kept as $kept*. --undo doesn't put that back: it would put back an earlier restore's copy, not this one. Log in and check your goals"; exit 0 ;;
      *) ok "restored $file; there was no database to keep. Log in and check your goals"; exit 0 ;;
    esac
    ;;
esac

ok "restored $file and $PUT_BACK attachments. Log in and check your goals, tags and comments; if something is missing: scripts/restore.sh --undo"
