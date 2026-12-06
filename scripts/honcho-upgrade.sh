#!/usr/bin/env bash
# Upgrade your Honcho to another v3 release, or roll the last upgrade back. Run it on the host where
# Honcho runs, with Honcho's API container: it finds the rest from it, as docker compose started it. Honcho built by
# compose from a checkout of its repository moves that checkout to the release's tag and builds it; Honcho on a pulled
# image (ghcr.io/plastic-labs/honcho:<tag>) gets the new tag in the compose file that names it. The deriver, built or
# pulled the same way, moves with it.
# Before it stops anything it checks: that docker compose here gives Honcho every setting it runs with (not one a
# wrapper such as infisical run added), that there's room for the backup and for the new indexes, that the release
# exists, builds (or pulls), and loads Honcho's settings (src.config, in the new image). It says what it'll do and asks.
# Then it stops Honcho (every workspace on it, not only loam's, for a few minutes), backs the whole database up with
# pg_dump into FOLDER, starts the release, which migrates the database as it starts, and waits up to 10 minutes for it
# to answer as the new version and for the deriver to stay up. Anything failing before Honcho is stopped changes
# nothing; after, until the new version starts, it starts the old one again.
# --rollback undoes the last upgrade from FOLDER/honcho-upgrade.last, only while Honcho is still at that release:
# Honcho stopped, the version before it, the database as the backup has it (what was written since is gone, every
# workspace's), Honcho's cache emptied, started again; the state file is then renamed, so it can't run twice.
# Releases that change the database can't run on an older version's, so only a rollback with the backup goes back.
# A rollback that stops partway (the restore, the cache, the start) is finished by running the same command again.
# The restore drops and recreates the database (pg_restore --clean --create --exit-on-error), so it assumes Honcho's
# database user is a superuser, as in Honcho's own compose file.
# HONCHO_UPGRADE_STEADY: seconds the deriver must stay up after the start (default 15); it exists for the tests.
# You should see "OK: Honcho is at v3.x.y", or after --rollback "OK: Honcho is back at" the version before.
#
# Usage: scripts/honcho-upgrade.sh [--yes] [--dir FOLDER] CONTAINER VERSION
#        scripts/honcho-upgrade.sh [--yes] [--dir FOLDER] --rollback CONTAINER
#   CONTAINER      Honcho's API container, e.g. honcho-api
#   VERSION        the release to move to, e.g. v3.5.0 (https://github.com/plastic-labs/honcho/releases)
#   --dir FOLDER   where the backup and FOLDER/honcho-upgrade.last go (default: $LOAM_BACKUP_DIR, else ~/loam-backups)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

rollback=0
positional=()
while [ $# -gt 0 ]; do
  case $1 in
    --dir) [ -n "${2:-}" ] || fail "--dir needs a folder (empty: an unset variable?)"; BACKUP_DIR=$(abspath "$2"); shift ;;
    --rollback) rollback=1 ;;
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) positional+=("$1") ;;
  esac
  shift
done
if [ "$rollback" = 1 ]; then
  [ "${#positional[@]}" = 1 ] || fail "--rollback takes Honcho's API container only (see $0 --help)"
else
  [ "${#positional[@]}" = 2 ] || fail "give Honcho's API container and the release, e.g. honcho-api v3.5.0 (see $0 --help)"
  target=${positional[1]}
  [[ $target =~ ^v3\.[0-9]+\.[0-9]+$ ]] || fail "$target isn't a v3 release tag like v3.5.0"
fi
api=${positional[0]}
STATE="$BACKUP_DIR/honcho-upgrade.last"
STEADY=${HONCHO_UPGRADE_STEADY:-15} # seconds the deriver must stay up after the start (tests/test_scripts.py sets 0)
[[ $STEADY =~ ^[0-9]+$ ]] || fail "HONCHO_UPGRADE_STEADY must be whole seconds, not $STEADY"
override="" # a compose file that names the release's image, for the settings check before anything moves
need docker

health() { # health <container>: the version Honcho's API reports from inside its container, once it answers
  docker exec "$1" python -c 'import json, urllib.request
print(json.load(urllib.request.urlopen("http://127.0.0.1:8000/openapi.json", timeout=5))["info"]["version"])' 2>/dev/null
}

wait_for_honcho() { # wait_for_honcho <container> <version or "">: up to 10 min (migrations run as it starts)
  local waited=0 got
  while :; do
    got=$(health "$1" || true)
    if [ -n "$got" ] && { [ -z "$2" ] || [ "$got" = "$2" ]; }; then
      echo "Honcho answers as $got after ${waited}s."
      return 0
    fi
    if [ "$waited" -ge 600 ]; then
      docker logs --tail 60 "$1" 2>&1 || true
      printf '\nHoncho answers "%s" after %ss, not %s; its log is above. If the log ends at "Running database migrations",\n' "$got" "$waited" "${2:-anything}" >&2
      printf 'they are still running (a big database takes up to 60 minutes): wait for them, and roll back only if they fail.\n' >&2
      return 1
    fi
    sleep 5
    waited=$((waited + 5))
  done
}

compose_honcho() { # compose_honcho <args>...: docker compose on Honcho's project, as it was started (and $override)
  local files=() f
  IFS=, read -r -a f <<<"$config_files"
  for file in "${f[@]}"; do files+=(-f "$file"); done
  if [ -n "$override" ]; then files+=(-f "$override"); fi
  docker compose -p "$project" --project-directory "$working_dir" "${files[@]}" "$@"
}

in_project() { # in_project <service>: the container of that compose service of Honcho's project, running or not
  docker ps -aq --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=$1" | head -n 1
}

state_get() { # state_get <key>: its value in the state file of the last upgrade
  local k v
  while IFS='=' read -r k v; do
    if [ "$k" = "$1" ]; then printf '%s' "$v"; return 0; fi
  done <"$STATE"
  return 1
}

at_tag() { # at_tag <tag>: Honcho's checkout is at that tag, or the compose file names the image with it
  if [ "$mode" = build ]; then
    [ "$(git -C "$source" describe --tags --exact-match HEAD 2>/dev/null)" = "$1" ]
  else
    grep -qF "$image_repo:$1" "$image_file"
  fi
}

checkout() { # checkout <tag>: Honcho's checkout at that tag
  git -C "$source" -c advice.detachedHead=false checkout --quiet "refs/tags/$1"
}

retag() { # retag <tag> <tag it's at>: the compose file naming Honcho's image with that tag instead, in place
  local tmp
  tmp=$(mktemp)
  sed "s|${image_repo//./\\.}:${2//./\\.}\\([^.0-9A-Za-z_-]\\)|$image_repo:$1\\1|g; s|${image_repo//./\\.}:${2//./\\.}\$|$image_repo:$1|" "$image_file" >"$tmp" &&
    cat "$tmp" >"$image_file" # in place, so the file keeps its owner and mode
  rm -f "$tmp"
  grep -qF "$image_repo:$1" "$image_file"
}

start_honcho() { # start_honcho <version or ""> <build: 1 or 0>: start Honcho's services and wait for it; false if it doesn't come up
  if [ "$mode" = build ] && [ "$2" = 1 ]; then
    # shellcheck disable=SC2086 # a space-separated list of compose services
    compose_honcho build $services || return 1
  fi
  # shellcheck disable=SC2086
  compose_honcho up -d $services || return 1
  wait_for_honcho "$api" "$1" || return 1
  steady
}

steady() { # every service but the API (the deriver) runs and hasn't restarted for $STEADY seconds
  local s c before after
  for s in $services; do
    [ "$s" != "$service" ] || continue
    c=$(in_project "$s")
    [ -n "$c" ] || { echo "$s has no container after the start." >&2; return 1; }
    before=$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$c" 2>/dev/null || echo missing)
    sleep "$STEADY"
    after=$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$c" 2>/dev/null || echo missing)
    if [ "$before" != "$after" ] || [ "${after% *}" != true ]; then
      docker logs --tail 40 "$c" 2>&1 || true
      printf '\n%s (%s) is "%s" (running, restarts) after %ss, not up and steady; its log is above.\n' "$s" "$c" "$after" "$STEADY" >&2
      return 1
    fi
  done
}

cache_of() { # sets cache, cache_db and cache_auth from the API's CACHE_URL (the container needn't run)
  local url
  url=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$api" | sed -n 's/^CACHE_URL=//p' | tail -n 1)
  cache="" cache_db=0 cache_auth=""
  if [[ $url =~ ^rediss?://(([^:@/]*)(:([^@/]*))?@)?([^:/?]+)(:[0-9]+)?(/([0-9]+))? ]]; then
    cache=$(in_project "${BASH_REMATCH[5]}") cache_db=${BASH_REMATCH[8]:-0} cache_auth=${BASH_REMATCH[4]}
  fi
}

# --- Rollback -------------------------------------------------------------------------------------------------------

if [ "$rollback" = 1 ]; then
  [ -f "$STATE" ] || fail "there's no upgrade to roll back in $BACKUP_DIR (no honcho-upgrade.last; one rolled back already is renamed .rolled-back-…); give the --dir the upgrade used"
  [ "$(state_get container)" = "$api" ] || fail "the last upgrade in $STATE was of $(state_get container), not $api"
  for key in from to mode source project working_dir config_files service services db_service db_user db_name dump dumped_at; do
    state_get "$key" >/dev/null || fail "$STATE has no $key; it isn't one this script wrote"
  done
  from=$(state_get from) to=$(state_get to) mode=$(state_get mode) source=$(state_get source) project=$(state_get project)
  working_dir=$(state_get working_dir) config_files=$(state_get config_files) services=$(state_get services) service=$(state_get service)
  db_service=$(state_get db_service) db_user=$(state_get db_user) db_name=$(state_get db_name) dump=$(state_get dump)
  dumped_at=$(state_get dumped_at) image_repo=$(state_get image_repo || true) image_file=$(state_get image_file || true)
  [[ $db_name =~ ^[A-Za-z0-9_]+$ ]] || fail "$STATE names the database $db_name; this script handles names of letters, digits and _ only"
  [ "$mode" != build ] || need git
  [ -s "$dump" ] || fail "the backup $dump is gone; without it there's no going back"
  # At `to`; or at `from` because this rollback got past the move before it stopped (`moved`), so it's resumed
  if ! at_tag "$to" && ! { state_get moved >/dev/null && at_tag "$from"; }; then
    fail "Honcho isn't at $to any more ($([ "$mode" = build ] && echo "$source" || echo "$image_file") says otherwise): rolled back already, or moved since. Nothing was changed"
  fi
  database=$(in_project "$db_service")
  [ -n "$database" ] || fail "can't find Honcho's database, $db_service, in project $project; nothing was changed"
  docker exec -i "$database" pg_restore -l <"$dump" >/dev/null || fail "the backup $dump can't be read (pg_restore -l, above); nothing was changed"
  cache_of
  age=$(($(date +%s) - dumped_at))
  again="once that's fixed, run the same command again: scripts/honcho-upgrade.sh --rollback --dir $BACKUP_DIR $api"
  # `moved` is written only once the restore and the cache are done: a rerun then only moves and starts, and never
  # restores again, which would lose what every workspace wrote since
  if moved=$(state_get moved); then
    echo "This finishes rolling Honcho ($api, services: $services) back from $to to $from: the database was restored"
    echo "already (moved=$moved); this only puts back $from ($([ "$mode" = build ] && echo "the tag in $source" || echo "the image in $image_file")) and starts it."
    confirm "Put back $from and start it?"
  else
    echo "This rolls Honcho ($api, services: $services) back from $to to $from:"
    echo "  1. stops Honcho: every workspace on it, loam's and any other's"
    echo "  2. restores database $db_name from $dump, made $(state_get dumped || echo "") ($((age / 3600)) h $((age % 3600 / 60)) min ago):"
    echo "     everything written since is gone, every workspace's"
    echo "  3. empties Honcho's cache$([ -n "$cache" ] && echo " (database $cache_db)" || echo ": none found, nothing to do")"
    echo "  4. puts back $from ($([ "$mode" = build ] && echo "the tag in $source" || echo "the image in $image_file")) and starts it"
    echo "If it stops partway, run the same command again: it carries on from the restore."
    confirm "Roll Honcho back to $from?"
    step "Stop Honcho"
    # shellcheck disable=SC2086
    compose_honcho stop $services || fail "docker compose couldn't stop Honcho (above); nothing was changed"
    step "Restore the database from $dump"
    # Honcho is stopped, but any other client of this database would keep it from being dropped
    docker exec "$database" psql -U "$db_user" -d template1 -Atc \
      "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = '$db_name' AND pid <> pg_backend_pid()" >/dev/null ||
      fail "couldn't close the other connections to $db_name (above); Honcho is stopped. $again"
    docker exec -i "$database" pg_restore -U "$db_user" --clean --if-exists --create --exit-on-error -d template1 <"$dump" ||
      fail "pg_restore failed (above); Honcho is stopped, its database maybe half restored. $again"
    if [ -n "$cache" ]; then
      step "Empty Honcho's cache"
      REDISCLI_AUTH=$cache_auth docker exec -e REDISCLI_AUTH "$cache" redis-cli -n "$cache_db" FLUSHDB >/dev/null ||
        fail "couldn't empty Honcho's cache (above); Honcho is stopped, its database restored. $again"
    fi
    printf 'moved=%s\n' "$(date +%s)" >>"$STATE" || fail "couldn't note the move in $STATE; Honcho is stopped, its database restored. $again"
  fi
  step "Put back $from"
  if [ "$mode" = build ]; then
    checkout "$from" || fail "couldn't check out $from in $source (above); Honcho is stopped, its database restored. $again"
  elif ! at_tag "$from"; then
    retag "$from" "$to" || fail "couldn't set $image_repo:$from in $image_file (above); Honcho is stopped, its database restored. $again"
  fi
  step "Start Honcho"
  start_honcho "" 1 || fail "Honcho didn't come back at $from (above); its database is restored from $dump. $again"
  mv -f "$STATE" "$STATE.rolled-back-$(date +%Y%m%d-%H%M%S)"
  ok "Honcho is back at $from, with the database as it was in $dump"
  exit 0
fi

# --- Upgrade: what runs, and whether the release would --------------------------------------------------------------

docker inspect --type container "$api" >/dev/null 2>&1 || fail "there's no container $api here; run this on the host where Honcho runs"
running "$api" || fail "$api isn't running; start Honcho first, so this can read what it runs"
label() { docker inspect -f "{{index .Config.Labels \"$1\"}}" "$api"; }
project=$(label com.docker.compose.project) working_dir=$(label com.docker.compose.project.working_dir)
config_files=$(label com.docker.compose.project.config_files) service=$(label com.docker.compose.service)
if [ -z "$project" ] || [ -z "$service" ] || [ "$project" = "<no value>" ]; then
  fail "$api wasn't started by docker compose; this script upgrades a Honcho that compose runs"
fi

step "Read how Honcho runs"
config=$(compose_honcho config --format json) || fail "docker compose couldn't read Honcho's project $project (above). If a deploy pipeline owns Honcho's compose file, upgrade Honcho there instead, as that pipeline does it. Nothing was changed"
# Honcho's own Python reads compose's JSON, so this host needs none: how the API's service is made (built from a
# folder, or pulled), from what, every service made the same way (its deriver), and the settings Honcho runs with
# (its own environment, there) that compose here wouldn't give it, its image's own aside.
read_config='import json, os, sys
services = json.load(sys.stdin)["services"]
def made(s):
    build = s.get("build")
    if build:
        return "build", build.get("context", "") if isinstance(build, dict) else build
    return "image", s.get("image", "")
mode, source = made(services[sys.argv[1]])
env = services[sys.argv[1]].get("environment") or {}
if isinstance(env, list):
    env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
own = set(sys.argv[2:]) | {"HOSTNAME", "HOME", "TERM", "PATH"}
print(mode)
print(source)
print(" ".join(sorted(n for n, s in services.items() if made(s) == (mode, source))))
print(" ".join(sorted(k for k, v in os.environ.items() if v and k not in own and not env.get(k))))'
image_env=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$(docker inspect -f '{{.Image}}' "$api")" | sed 's/=.*//')
# shellcheck disable=SC2086 # the image's variable names, one argument each
parsed=$(printf '%s' "$config" | docker exec -i "$api" python -c "$read_config" "$service" $image_env) ||
  fail "couldn't read compose's configuration of $service"
mode=$(sed -n 1p <<<"$parsed") source=$(sed -n 2p <<<"$parsed") services=$(sed -n 3p <<<"$parsed") unset_here=$(sed -n 4p <<<"$parsed")
[ -z "$unset_here" ] || fail "Honcho runs with settings that docker compose here wouldn't give it: $unset_here. Was it started through a wrapper (infisical run, a script)? Run this inside it, so compose sees them. If a deploy pipeline owns Honcho's compose file, upgrade Honcho there instead, as that pipeline does it. Nothing was changed"
image_repo="" image_file=""
if [ "$mode" = build ]; then
  need git
  git -C "$source" rev-parse --git-dir >/dev/null 2>&1 || fail "Honcho is built from $source, which isn't a git checkout; move it to $target yourself"
  current=$(git -C "$source" describe --tags --exact-match HEAD 2>/dev/null) || fail "$source isn't at a release tag; this moves a checkout from one release to another"
  [ -z "$(git -C "$source" status --porcelain --untracked-files=no)" ] || fail "$source has changes of its own (git status); commit or drop them first"
  echo "Honcho ($services) is built from $source, at $current."
else
  image_repo=${source%:*} current=${source##*:}
  [[ $source == */honcho:v3.* ]] || fail "Honcho runs the image $source; this script moves a Honcho image's tag (…/honcho:v3.x.y)"
  IFS=, read -r -a files <<<"$config_files"
  named=()
  for f in "${files[@]}"; do if grep -qF "$source" "$f"; then named+=("$f"); fi; done
  [ "${#named[@]}" = 1 ] || fail "$source isn't named in exactly one of Honcho's compose files ($config_files); set $target there yourself"
  image_file=${named[0]}
  echo "Honcho ($services) runs the image $source, named in $image_file."
fi
if [ "$current" = "$target" ]; then
  ok "Honcho is at $target already; nothing to do"
  exit 0
fi
[ "$(printf '%s\n%s\n' "$current" "$target" | sort -V | tail -n 1)" = "$target" ] ||
  fail "$target is older than $current: only --rollback goes back, with the backup the upgrade made"

env=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$api")
setting() { sed -n "s/^$1=//p" <<<"$env" | tail -n 1; }
# Honcho's settings that a release since v3.0.11 renamed, dropped or bounds anew (its CHANGELOG). The release's own
# src.config judges them all below; this says why ahead, for the one most likely to fail (v3.3's summary caps).
summary_cap=$(setting SUMMARY_MODEL_CONFIG__MAX_OUTPUT_TOKENS)
short=$(setting SUMMARY_MAX_TOKENS_SHORT) long=$(setting SUMMARY_MAX_TOKENS_LONG)
if [[ $summary_cap =~ ^[0-9]+$ ]] && { [ "${short:-1500}" -gt "$summary_cap" ] || [ "${long:-6000}" -gt "$summary_cap" ]; } 2>/dev/null; then
  fail "SUMMARY_MODEL_CONFIG__MAX_OUTPUT_TOKENS is $summary_cap in Honcho's settings, below its summary caps (short ${short:-1500}, long ${long:-6000}; v3.3 raised the defaults), so Honcho wouldn't start. Raise it, or set SUMMARY_MAX_TOKENS_SHORT and _LONG at or below it, then run this again"
fi
for old in DERIVER_REPRESENTATION_BATCH_MAX_TOKENS LANGFUSE_EXPORTER_MODE DIALECTIC_HISTORY_TOKEN_LIMIT DREAM_HISTORY_TOKEN_LIMIT; do
  if [ -n "$(setting "$old")" ]; then
    case $old in
      DERIVER_REPRESENTATION_BATCH_MAX_TOKENS) echo "Note: $old is ignored from v3.0.12; it's DERIVER_REPRESENTATION_BATCH_TARGET_INPUT_TOKENS and _WORK_UNIT_TARGET_TOKENS now." ;;
      *) echo "Note: $old is ignored by $target (Honcho dropped it); you can take it out of Honcho's settings." ;;
    esac
  fi
done

uri=$(setting DB_CONNECTION_URI)
[[ $uri =~ ^[a-z0-9+]+://([^:@/]+)(:[^@]*)?@([^:/?]+)(:[0-9]+)?/([^?]+) ]] ||
  fail "can't read Honcho's database from its DB_CONNECTION_URI (user@host/database); back it up yourself first"
db_user=${BASH_REMATCH[1]} db_service=${BASH_REMATCH[3]} db_name=${BASH_REMATCH[5]}
[[ $db_name =~ ^[A-Za-z0-9_]+$ ]] || fail "Honcho's database is called $db_name; this script handles names of letters, digits and _ only"
database=$(in_project "$db_service")
if [ -z "$database" ] || ! running "$database"; then fail "can't find Honcho's database, $db_service, running in project $project"; fi

# Room: the backup is about the database's size, and v3.3's pg_trgm index on messages about 1.5 times that table, which
# Postgres builds beside it (so twice, to be safe).
sizes=$(docker exec "$database" psql -U "$db_user" -d "$db_name" -Atc \
  "SELECT coalesce(pg_total_relation_size(to_regclass('messages')), 0), pg_database_size(current_database()), current_setting('data_directory')") ||
  fail "couldn't ask Honcho's database how big it is (above); nothing was changed"
IFS='|' read -r messages_bytes db_bytes data_dir <<<"$sizes"
db_free=$(($(docker exec "$database" df -Pk "$data_dir" | awk 'NR == 2 { print $4 }') * 1024))
mkdir -p "$BACKUP_DIR"
backup_free=$(($(df -Pk "$BACKUP_DIR" | awk 'NR == 2 { print $4 }') * 1024))
mb() { echo "$(($1 / 1048576)) MB"; }
[ "$db_free" -ge $((2 * messages_bytes)) ] ||
  fail "the database's disk has $(mb "$db_free") free; the new message index needs about $(mb $((2 * messages_bytes))) (twice its messages, $(mb "$messages_bytes")). Free some, then run this again"
[ "$backup_free" -ge "$db_bytes" ] || fail "$BACKUP_DIR has $(mb "$backup_free") free; the backup needs about $(mb "$db_bytes"). Free some, or give --dir elsewhere"

echo
echo "This upgrades Honcho ($api, services: $services) from $current to $target:"
echo "  1. fetches $target ($([ "$mode" = build ] && echo "the tag, into $source, and builds it" || echo "the image $image_repo:$target")) and loads"
echo "     Honcho's settings with it; Honcho keeps running meanwhile"
echo "  2. stops Honcho: every workspace on it, loam's and any other's, for a few minutes"
echo "  3. backs the whole database $db_name ($(mb "$db_bytes")) up into $BACKUP_DIR, with pg_dump"
echo "  4. starts $target$([ "$mode" = image ] && echo " (the tag set in $image_file, a copy of it kept beside the backup)"), which migrates the database"
echo "  5. waits up to 10 minutes for Honcho to answer as ${target#v}, and for the deriver to stay up"
echo "If it goes wrong after step 2: scripts/honcho-upgrade.sh --rollback --dir $BACKUP_DIR $api"
confirm "Upgrade Honcho to $target?"

# --- Upgrade: the release, ready beside the running Honcho ------------------------------------------------------------

step "Fetch $target"
if [ "$mode" = build ]; then
  git -C "$source" fetch --quiet --tags origin || fail "couldn't fetch Honcho's tags into $source (above); nothing was changed"
  fetched=$(git -C "$source" rev-parse --quiet --verify "refs/tags/$target^{commit}") || fail "there's no release $target in Honcho's repository; nothing was changed"
  echo "$target is commit $fetched."
else
  docker pull "$image_repo:$target" || fail "couldn't pull $image_repo:$target (above); nothing was changed"
  fetched=$(docker image inspect -f '{{index .RepoDigests 0}}' "$image_repo:$target" 2>/dev/null || echo "$image_repo:$target")
  echo "$target is $fetched."
fi

undo_build() { # back to the running version's checkout and images, after a build of the release
  checkout "$current" || return 1
  # shellcheck disable=SC2086
  compose_honcho build $services
}

if [ "$mode" = build ]; then
  step "Build $target"
  checkout "$target" || fail "couldn't check out $target in $source; nothing was changed"
  # shellcheck disable=SC2086
  if ! compose_honcho build $services; then
    checkout "$current" || fail "building $target failed, and $source couldn't go back to $current: check it out before Honcho's next restart"
    fail "building $target failed (above); $source is back at $current, nothing was changed"
  fi
else
  override=$(mktemp)
  printf 'services:\n' >"$override"
  for s in $services; do printf '  %s:\n    image: %s\n' "$s" "$image_repo:$target" >>"$override"; done
fi
cleanup() { rm -f "${partial:-}" "$override"; }

step "Load Honcho's settings with $target"
# The release's own settings model judges them (missing, renamed, out of bounds), in a container of its own
if ! compose_honcho run --rm --no-deps --entrypoint /app/.venv/bin/python "$service" -c 'import src.config'; then
  if [ "$mode" = build ]; then undo_build || fail "$target can't load Honcho's settings (above), and going back to $current's checkout and build failed: fix that before Honcho's next restart"; fi
  fail "$target can't load Honcho's settings (above); fix them in Honcho's settings and run this again. Nothing was changed"
fi
rm -f "$override"
override=""

# --- Upgrade: stop, back up, start the release ------------------------------------------------------------------------

back_to_current() { # after the stop, before the release ran: the version that ran, started again; then fail with why
  local f files compose
  IFS=, read -r -a files <<<"$config_files"
  compose="docker compose -p $(printf %q "$project") --project-directory $(printf %q "$working_dir")" # quoted, to paste as is
  for f in "${files[@]}"; do compose+=" -f $(printf %q "$f")"; done
  if [ "$mode" = build ] && ! undo_build; then # its images are the release's now: starting them would migrate an unbacked-up database
    fail "$1; then going back to $current's checkout and build failed (above). Honcho is STOPPED, and its images are $target's: don't start it until $current is rebuilt. Run: git -C $(printf %q "$source") checkout refs/tags/$current && $compose build $services && $compose up -d $services"
  fi
  # shellcheck disable=SC2086
  if compose_honcho up -d $services || compose_honcho start $services; then
    fail "$1; Honcho is started again at $current"
  fi
  fail "$1; then starting $current again failed (above): Honcho is stopped. Start it with: $compose up -d $services"
}

step "Stop Honcho and back up its database"
dumped_at=$(date +%s)
dump="$BACKUP_DIR/honcho-$current-$(date +%Y%m%d-%H%M%S).dump"
partial="$dump.partial"
# shellcheck disable=SC2086
compose_honcho stop $services || back_to_current "docker compose couldn't stop Honcho (above)"
rm -f "$partial"
if ! { (umask 077 && docker exec "$database" pg_dump -U "$db_user" -d "$db_name" -Fc >"$partial") && [ -s "$partial" ] &&
  docker exec -i "$database" pg_restore -l <"$partial" >/dev/null; }; then
  back_to_current "the backup failed (above)"
fi
mv -f "$partial" "$dump" || back_to_current "couldn't keep the backup as $dump"
echo "Backed up to $dump ($(mb "$(wc -c <"$dump" | tr -d ' ')"))."
image_copy=""
if [ "$mode" = image ]; then
  image_copy="$BACKUP_DIR/$(basename "$image_file").before-$target-$(date +%Y%m%d-%H%M%S)"
  cp -p "$image_file" "$image_copy" || back_to_current "couldn't keep a copy of $image_file in $BACKUP_DIR"
fi
(umask 077 && cat >"$STATE" <<EOF
container=$api
from=$current
to=$target
fetched=$fetched
mode=$mode
source=$source
image_repo=$image_repo
image_file=$image_file
image_copy=$image_copy
project=$project
working_dir=$working_dir
config_files=$config_files
service=$service
services=$services
db_service=$db_service
db_user=$db_user
db_name=$db_name
dump=$dump
dumped=$(date '+%Y-%m-%d %H:%M')
dumped_at=$dumped_at
EOF
) || back_to_current "couldn't write $STATE, which a rollback needs"

step "Start $target"
if [ "$mode" = image ] && ! retag "$target" "$current"; then
  cat "$image_copy" >"$image_file" || true
  back_to_current "couldn't set $image_repo:$target in $image_file (put back from $image_copy)"
fi
start_honcho "${target#v}" 0 || fail "Honcho didn't come up as ${target#v} (above). Roll back with: scripts/honcho-upgrade.sh --rollback --dir $BACKUP_DIR $api"
ok "Honcho is at $target ($fetched); the whole database as it was before is in $dump. Next: scripts/memory-check.sh (docs/OPERATIONS.md L2)"
