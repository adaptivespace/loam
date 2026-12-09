#!/usr/bin/env bash
# The backup and restore drill as one command (docs/OPERATIONS.md B5): add a test attachment, back up, copy off the box,
# check integrity, lose the test attachment's file on purpose, restore that copy while loam runs, restart, check
# the restore put the file back with its sha256, clean up, then say what to check in the browser. The test
# attachment is on a goal that's deleted at once, so it shows nowhere and goes at the purge, 30 days later.
# Don't change anything in loam while it runs: whatever is written between the backup and the restore is lost.
#
# Usage: scripts/restore-drill.sh [--dir FOLDER] [--yes]
#   --dir FOLDER   where the backup goes (default: $LOAM_BACKUP_DIR, else ~/loam-backups)
#   --yes          don't ask before restoring
set -euo pipefail
. "$(dirname "$0")/lib.sh"

while [ $# -gt 0 ]; do
  case $1 in
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder (empty: an unset variable?)"; BACKUP_DIR=$(abspath "$2"); shift ;;
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
need_running
need_url

step "A test attachment"
drill=$(docker exec "$CONTAINER" loam drill-attachment) || fail "loam drill-attachment failed (error above)"
is_attachment_id "$drill" || fail "loam drill-attachment answered $(printable "$drill"), which isn't an attachment id"
echo "Added $drill."
wrote=$(mktemp) # where backup.sh says which file it wrote: past midnight, today's is another
cleanup() { # that note; and a drill that stops before the restore put the file back: put it back from the backup
  rm -f "$wrote"
  if [ "${lost:-0}" = 1 ] && backup_copy "$BACKUP_DIR/attachments" "$drill"; then docker exec -i "$CONTAINER" loam attachment-put "$drill" <"$BACKUP_DIR/attachments/$drill" >/dev/null 2>&1 || true; fi
}
scripts/backup.sh --dir "$BACKUP_DIR" --path-to "$wrote"
backup=$(cat "$wrote")
backup_copy "$BACKUP_DIR/attachments" "$drill" || fail "the backup has no copy of the test attachment $drill"

step "Lose the test attachment's file"
lost=1
docker exec "$CONTAINER" rm -f "/data/attachments/$drill"
echo "Deleted /data/attachments/$drill; the restore must bring it back."
if [ "$YES" = 1 ]; then scripts/restore.sh "$backup" --yes; else scripts/restore.sh "$backup"; fi
bad=$(bad_attachments)
[ -z "$bad" ] || fail "after the restore, attachments are still missing or damaged: $bad"
lost=0
echo "The test attachment $drill is back, matching its sha256."

cat <<EOF

Now check in the browser:
  1. Log in at $URL with your password and code.
  2. Your goals, tags, comments and attachments are all there.
  If anything is missing:  scripts/restore.sh --undo
  Once you're happy:       scripts/restore.sh --cleanup
EOF
ok "restore drill done"
