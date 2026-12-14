# Shared by the scripts in this folder: `. "$(dirname "$0")/lib.sh"` after `set -euo pipefail`.
# Not a script of its own. Written for macOS's bash 3.2 too: no mapfile, no ${x,,}, no empty "${array[@]}".
# shellcheck shell=bash

CALLER_DIR=$PWD
abspath() { # a path as given on the command line: relative ones are from where you ran the script
  case $1 in /*) printf '%s' "$1" ;; *) printf '%s/%s' "$CALLER_DIR" "$1" ;; esac
}
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1 # the checkout: .infisical.yaml/.json and compose.yml live here

ME=$(basename "$0")
CONTAINER=loam
ORCHESTRATOR=loam-orchestrator # the orchestrator's container, once scripts/orchestrator-switch.sh made it
# What the scripts start (compose.yml, ADR 0038): loam; the runner side (the egress proxies, the socket proxy) on a host
# that runs agents (set_profiles); the orchestrator once switched on (compose_orchestrator). From the image they build
# from this checkout, never a release's: compose.yml's LOAM_IMAGE. deploy.sh and rollback.sh tag it by that name.
PROFILES=(--profile core)
RUNNERS=0 # runner-setup.sh sets it to 1: that run is how a host opts into agents (runners_on)
_runners_by="" # the container runners_on found
IMAGE=loam:local
URL=${LOAM_URL:-${LOAM_PUBLIC_URL:-}} # loam's public address; else need_url reads it from the container
# shellcheck disable=SC2034 # used by the scripts that source this file
BACKUP_DIR=$(abspath "${LOAM_BACKUP_DIR:-$HOME/loam-backups}")
YES=0 # set by --yes: skip the confirmation before a destructive step
_failed=""

if [ -t 1 ]; then _bold=$'\033[1m' _red=$'\033[31m' _green=$'\033[32m' _off=$'\033[0m'; else _bold="" _red="" _green="" _off=""; fi

outside_git() { # outside_git <folder> <file>...: stops unless the folder (an absolute path, there or not) can't be
  # committed: no git checkout holds it (a .git, folder or file, in it or any folder above, its links followed), or the
  # nearest one ignores it and each file named, the files the script writes in it (git check-ignore; a home kept in git
  # is one). Never this checkout, ignored or not. For what's yours alone (the memory eval's questions and answers,
  # L17), so it never lands in a repository.
  # staff-engineer: a bare repository whose work tree is a folder above (dotfiles kept with
  # `git --git-dir=~/.dotfiles --work-tree=~`) leaves no .git to find, so it isn't seen; the way up is asking each
  # such repository by name.
  local dir=$1 tail="" real top home name said=0
  while [ ! -d "$dir" ]; do
    tail="/$(basename "$dir")$tail"
    dir=$(dirname "$dir")
  done
  dir=$(cd -P "$dir" && pwd -P)
  real=${dir%/}$tail
  case $real/ in "$(pwd -P)"/*) fail "$1 is inside a git checkout ($(pwd -P)), loam's own: give a folder outside any repository, e.g. ~/memory-eval" ;; esac
  top=$dir
  while [ ! -e "$top/.git" ]; do
    [ "$top" != / ] || return 0
    top=$(dirname "$top")
  done
  need git
  # One path a call (-q with several is ignored when any one is), all of them ignored: the folder, its trailing slash
  # matching a folder not made yet as a folder (a `name/` line), and each file, which a `!` line could take back.
  # GIT_DIR and GIT_WORK_TREE would name another repository than the folder's.
  for name in / "${@:2}"; do
    env -u GIT_DIR -u GIT_WORK_TREE git -C "$top" check-ignore -q "$real/${name#/}" 2>/dev/null || said=$?
    [ "$said" = 0 ] || break
  done
  [ "$said" != 0 ] || return 0
  [ "$said" = 1 ] || fail "$1 is inside a git checkout ($top), and git can't say whether it ignores it: give a folder outside any repository"
  home=$(cd -P "$HOME" 2>/dev/null && pwd -P) || home=""
  [ "$top" != "$home" ] || fail "$1 is inside a git checkout ($top), your home's, which doesn't ignore it and all its files, so they could be committed. Either add this line to $top/.gitignore: ${real#"$top"}/ ; or give a folder outside your home, e.g. /Users/Shared/memory-eval on macOS, and chmod 700 it (everyone can read /Users/Shared)"
  fail "$1 is inside a git checkout ($top), which doesn't ignore it and all its files: give a folder outside any repository, or add ${real#"$top"}/ to $top/.gitignore"
}

step() { printf '\n%s==> %s%s\n' "$_bold" "$*" "$_off"; }
ok() { printf '%sOK: %s%s\n' "$_green" "$*" "$_off"; }
fail() { _failed=1; printf '%sFAILED: %s%s\n' "$_red" "$*" "$_off" >&2; exit 1; }

# Scripts override cleanup() to remove their temporary files; it runs on every exit. A command that fails
# under `set -e` without calling fail() still ends with a FAILED line, so the last line always says how it went.
cleanup() { :; }
_env_tmp="" # a new .env being written (_env_write); removed if the script stops before it replaces .env
_checked="" # check_db's folder, with the copy it checked; removed on exit
_on_exit() {
  local rc=$?
  cleanup || true
  if [ -n "$_env_tmp" ]; then rm -f "$_env_tmp"; fi
  if [ -n "$_checked" ]; then rm -rf "$_checked"; fi
  if [ "$rc" -ne 0 ] && [ -z "$_failed" ]; then
    printf '%sFAILED: %s stopped (exit %s); the error is above%s\n' "$_red" "$ME" "$rc" "$_off" >&2
  fi
}
trap _on_exit EXIT

usage() { # the comment block at the top of the script, without the '#'
  awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
  if declare -F usage_extra >/dev/null; then usage_extra; fi # what a script can only say when it runs
  exit 0
}

need() { # need <tool>...
  local tool
  for tool in "$@"; do command -v "$tool" >/dev/null || fail "$tool is not installed"; done
}

confirm() { # confirm <question>: --yes answers it; otherwise only an explicit y on the terminal goes on
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || fail "'$1' needs an answer: run it in a terminal, or pass --yes"
  local answer
  read -r -p "$1 [y/N] " answer
  case $answer in y | Y | yes | YES) ;; *) fail "cancelled; nothing was changed" ;; esac
}

ask() { # ask <variable> <prompt> [hidden]: reads one line into <variable>; refuses an empty answer
  local answer
  if [ "${3:-}" = hidden ]; then
    read -r -s -p "$2: " answer
    echo
  else
    read -r -p "$2: " answer
  fi
  [ -n "$answer" ] || fail "nothing entered for: $2"
  printf -v "$1" '%s' "$answer"
}

# --- the container ---------------------------------------------------------------------------------------

need_url() { # sets URL: $LOAM_URL or $LOAM_PUBLIC_URL, else the LOAM_PUBLIC_URL the loam container runs with
  [ -n "$URL" ] || URL=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" 2>/dev/null |
    sed -n 's/^LOAM_PUBLIC_URL=//p') || true
  URL=${URL%/}
  [ -n "$URL" ] || fail "where is loam reached? Set LOAM_PUBLIC_URL with scripts/https.sh off and loam's address (e.g. scripts/https.sh off http://localhost:8484 for this machine only, or your proxy's https address), then scripts/up.sh; or run this with LOAM_URL=… set"
}

state() { # running | stopped | missing ("stopped" includes a container stuck restarting)
  local s
  s=$(docker inspect -f '{{.State.Running}} {{.State.Restarting}}' "$CONTAINER" 2>/dev/null) || { echo missing; return; }
  if [ "$s" = "true false" ]; then echo running; else echo stopped; fi
}

loam_health() { # healthy | starting | unhealthy | none (no healthcheck) | missing: what its healthcheck says. A loam
  # that crash-loops reads as running for a few seconds each time, so running alone doesn't say it works
  docker inspect --type container -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CONTAINER" 2>/dev/null || echo missing
}

need_running() {
  need docker
  [ "$(state)" = running ] || fail "the $CONTAINER container isn't running; scripts/up.sh starts it"
}

wait_healthy() { # up to 2 min; compose's first healthcheck runs 30 s after a start. Prints the log if it fails.
  local waited=0 status
  while :; do
    status=$(loam_health)
    if [ "$status" = healthy ]; then
      echo "Healthy after ${waited}s."
      return 0
    fi
    if [ "$status" = none ] && [ "$(state)" = running ]; then # staff-engineer: running is all a container without a
      # healthcheck can say (one made by hand, or an override that disables compose.yml's); a crash loop caught running passes
      echo "Running after ${waited}s; it has no healthcheck to wait for."
      return 0
    fi
    if [ "$status" = unhealthy ] || [ "$status" = missing ] || [ "$waited" -ge 120 ]; then
      docker logs --tail 100 "$CONTAINER" 2>&1 || true
      printf '\n%s is %s after %ss; its log is above.\n' "$CONTAINER" "$status" "$waited" >&2
      return 1
    fi
    sleep 3
    waited=$((waited + 3))
  done
}

container_exists() { # container_exists <name>: a container of that name exists, running or not (not a network of it)
  docker inspect --type container -f '{{.Id}}' "$1" >/dev/null 2>&1
}

orchestrator_on() { # the orchestrator is switched on: its container exists (scripts/orchestrator-switch.sh)
  container_exists "$ORCHESTRATOR"
}

compose() { # compose <args>...: docker compose with /loam's secrets; once the orchestrator is switched on, with its
  # profile and token too, so a deploy rebuilds and restarts it along with loam
  if orchestrator_on; then
    compose_orchestrator "$@"
  else
    compose_loam "$@"
  fi
}

build_and_start() { # build_and_start <compose function> [<its args>]...: up -d on loam:local, built from this checkout
  # only while there's none (a first start). Once there is, it's that build, what deploy.sh checked on a copy of the
  # database and started, or what rollback.sh went back to; deploy.sh alone moves it on, at its restart, after its
  # checks. A build here would start code no deploy checked, and run its migrations on the live database: the
  # checkout a deploy left on new code when its checks refused it, or it was stopped; the version a rollback went
  # back from; changes not committed. No revision compared (ADR 0054): loam:local's label names the commit it
  # was built from, but a deploy of a docs-only change keeps the image (same_code), so it's often not the checkout's
  # while the code is the same, and an image from before the rename has none.
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "  Not built: loam starts on $IMAGE, the version it has. New code comes with scripts/deploy.sh, which checks it on a copy of the database first."
    "$@" up -d --no-build
  else
    "$@" up -d --build
  fi
}

runners_on() { # this host runs agents: runner-setup.sh is setting them up, or made a container of the runner side (or
  # orchestrator-switch.sh the orchestrator, which needs it). No other script makes one, so a host that never ran it has
  # none, and gets no socket proxy; one that did keeps them through every deploy without a setting to forget. To opt out:
  # scripts/orchestrator-switch.sh --stop, then docker rm -f loam-docker-proxy loam-egress loam-egress-openai
  # loam-egress-openrouter.
  # Exists, running or not: a proxy that stopped or crashed is started again by the next deploy, never left down.
  # Sets _runners_by to the container it found, for runner_side.
  local c
  [ "$RUNNERS" = 1 ] && return 0
  for c in loam-docker-proxy loam-egress loam-egress-openai loam-egress-openrouter "$ORCHESTRATOR"; do
    if container_exists "$c"; then
      _runners_by=$c
      return 0
    fi
  done
  return 1
}

runner_side() { # one line: whether this script starts the runner side, and why. Not in set_profiles, which also runs
  # inside $(networks_lost)
  if runners_on; then
    echo "  Runner side: started ($_runners_by is here)"
  else
    echo "  Runner side: not set up on this host (scripts/runner-setup.sh sets it up)"
  fi
}

set_profiles() { # PROFILES, as compose's arguments: core, and runners where they run (runners_on). Every docker compose
  # of the scripts on this checkout's project uses them, so what starts and what networks_lost compares are the same.
  PROFILES=(--profile core)
  if runners_on; then PROFILES+=(--profile runners); fi
}

compose_orchestrator() { # compose_orchestrator <args>...: docker compose with /loam's secrets, the orchestrator's profile
  # and its token, which only the orchestrator's environment names (compose.yml). The token is one variable in
  # compose's environment, never an argument.
  local token
  token=$(orchestrator_token) || fail "couldn't read $ORCHESTRATOR_VAR from $(where "$SECRET_ROOT/agents"); run scripts/orchestrator-token.sh"
  LOAM_ORCHESTRATOR_TOKEN=$token compose_loam --profile orchestrator "$@"
}

env_file() { # compose.yml names .env for loam whichever holds the secrets, and compose stops without it: made, empty and
  # private, if it's missing
  [ -e .env ] || (umask 077 && : >.env)
}

compose_loam() { # compose_loam <args>...: docker compose on the scripts' profiles, with /loam's secrets (without
  # Infisical, compose reads .env itself) and the commit this checkout is at, which a build bakes into the image for
  # Settings → About's link to its source (compose.yml). Outside a git checkout, none: the link is the repository's. And
  # the runtimes the runner image has (built_runtimes), by which loam refuses an agent of another runtime.
  local revision runtimes
  env_file
  set_profiles
  revision=$(git rev-parse HEAD 2>/dev/null) || revision=""
  runtimes=$(built_runtimes)
  if in_infisical; then
    LOAM_IMAGE=$IMAGE LOAM_REVISION=$revision LOAM_RUNNER_RUNTIMES=$runtimes infisical run --env=prod --path="$SECRET_ROOT" -- docker compose "${PROFILES[@]}" "$@"
  else
    LOAM_IMAGE=$IMAGE LOAM_REVISION=$revision LOAM_RUNNER_RUNTIMES=$runtimes docker compose "${PROFILES[@]}" "$@"
  fi
}

# staff-engineer: hosts from before the rename (docs/OPERATIONS.md B6). Delete MOVED and before_loam with
# scripts/rename-to-loam.sh, two weeks after the owner's move.
MOVED=.moved-to-loam # in the checkout: scripts/rename-to-loam.sh writes it as its last act, once the move finished

before_loam() { # before_loam <what>: stops <what>, a first start of loam, where this checkout's Compose project still
  # has titan's volume (titan_data, loam's before the rename) and scripts/rename-to-loam.sh never finished moving it: loam
  # would start beside it on an empty volume of its own. Asks compose for the project as the start would (with the
  # secrets: COMPOSE_PROJECT_NAME may be one).
  local project
  [ ! -e "$MOVED" ] || return 0
  project=$(compose_loam config --no-interpolate | sed -n 's/^name: //p' | head -n 1)
  [ -n "$project" ] || fail "couldn't read docker compose's project name (error above); nothing was started"
  if docker volume inspect "${project}_titan_data" >/dev/null 2>&1; then
    fail "$1 would start loam on a new, empty volume, while ${project}_titan_data holds your data from when loam was titan: run scripts/rename-to-loam.sh, which moves it (docs/OPERATIONS.md B6); nothing was started"
  fi
}

label_of() { # label_of <container> <name>: that label of the container, or nothing
  local value
  value=$(docker inspect -f "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null) || return 0
  [ "$value" = "<no value>" ] || printf '%s' "$value"
}

networks_lost() { # the networks loam's container is on that docker compose no longer gives it (compose.yml, and
  # compose.override.yml when it's there), one per line: the next `compose up` takes loam off them. loam's own, the
  # ones its Compose project made (loam-runners, its default network…), come and go with compose.yml and aren't listed.
  # Only as x=$(networks_lost). loam's Python reads compose's config: there's none on this host. Without interpolation,
  # so no secret from Infisical or this shell is resolved into it (the names of the networks are written out in the
  # files); .env's lines may still be in it, as loam's env_file, and go only to loam, which has them.
  local on given project
  # shellcheck disable=SC2016 # a Go template, not shell
  on=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$CONTAINER") || return 1
  # Docker labels each network compose makes with its project; one of another project's, or external, is the host's
  project=$(label_of "$CONTAINER" com.docker.compose.project)
  if [ -n "$project" ]; then
    on=$(grep -vxF -f <(docker network ls --filter "label=com.docker.compose.project=$project" --format '{{.Name}}'; echo) <<<"$on" || true)
  fi
  env_file
  set_profiles
  given=$(docker compose "${PROFILES[@]}" config --no-interpolate | docker exec -i "$CONTAINER" python -c 'import sys, yaml
config = yaml.safe_load(sys.stdin)
for key in config["services"]["loam"].get("networks") or {}: print(config["networks"][key].get("name", key))') || return 1
  [ -n "$given" ] || return 1
  grep -v '^$' <<<"$on" | grep -vxF -f <(printf '%s\n' "$given") || true
}

keep_networks() { # keep_networks <what>: stops before <what> (a deploy, a start) would take loam off a network it's on.
  # runner-setup.sh and rollback.sh start loam without this check: run scripts/keep-networks.sh first
  # after a change to compose.yml.
  local lost traefik
  step "loam keeps its networks"
  if [ "$(state)" != running ]; then
    echo "  Skipped: loam isn't up, so there are no networks of its to compare."
    return 0
  fi
  lost=$(networks_lost) || fail "couldn't compare loam's networks with docker compose's config (error above); loam wasn't touched"
  traefik=$(label_of "$CONTAINER" traefik.docker.network)
  if [ -n "$traefik" ] && grep -qxF "$traefik" <<<"$lost"; then
    fail "$1 would take loam off $traefik, Traefik's network (its label traefik.docker.network), and Traefik's labels with it: compose.yml has none of your host's wiring. scripts/traefik-override.sh puts it in compose.override.yml (docs/INSTALL.md, Behind your own reverse proxy), then run this again. loam wasn't touched: it runs as it was"
  fi
  if [ -n "$lost" ]; then
    fail "$1 would take loam off $(tr '\n' ' ' <<<"$lost" | sed 's/ $//; s/ /, /g'), which docker compose no longer gives it, and with it whatever loam reaches there. To keep it: scripts/keep-networks.sh, then run this again. If loam needs it no more: $(sed "s/^/docker network disconnect /; s/\$/ $CONTAINER/" <<<"$lost" | tr '\n' ';' | sed 's/;$//; s/;/; /g'), then run this again. loam wasn't touched: it runs as it was"
  fi
  echo "  loam stays on every network it's on."
}

DEFAULT_TIMEZONE=UTC # loam's clock where nothing sets LOAM_TIMEZONE and Settings → Appearance → Timezone stores no zone

running_timezone() { # the LOAM_TIMEZONE loam's container was started with, running or not; nothing without one
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" 2>/dev/null | sed -n 's/^LOAM_TIMEZONE=//p' || true
}

keep_timezone() { # keep_timezone <what>: stops before <what> (a deploy, a start, a rollback) would move loam's clock to
  # another zone that nobody asked for: UTC, when neither /loam (or .env) nor this shell sets LOAM_TIMEZONE. Before,
  # compose.yml's default was the owner's zone, so a loam may run on one nothing stores. A zone that is set goes
  # ahead. Whichever compose would use: with Infisical, /loam's (`infisical run` puts it over the shell's), else the
  # shell's; with .env, the shell's (compose reads .env only for what the shell doesn't set), else .env's. A loam whose
  # environment sets no zone runs on the one Settings → Appearance → Timezone stores, which a start keeps: nothing to check.
  # staff-engineer: this can't read the database, so a start that drops LOAM_TIMEZONE (to hand the zone to Settings)
  # is refused while that zone isn't UTC, whatever Settings stores. Upgrade path, once someone needs that: ask the
  # running loam for the zone Settings stores, and go ahead when it's the same.
  # staff-engineer: a LOAM_TIMEZONE that only compose.override.yml sets isn't seen here, so it's refused all the same;
  # scripts/timezone.sh then stores it where this looks.
  local running set_to from
  step "loam keeps its timezone"
  running=$(running_timezone)
  if [ -z "$running" ]; then
    echo "  Skipped: there's no running loam container whose environment sets its timezone."
    return 0
  fi
  set_to="" from=""
  if ! in_infisical && [ -n "${LOAM_TIMEZONE:-}" ]; then
    set_to=$LOAM_TIMEZONE from="this shell's LOAM_TIMEZONE"
  fi
  if [ -z "$set_to" ]; then
    set_to=$(secret_value "$SECRET_ROOT" LOAM_TIMEZONE 2>/dev/null) || set_to=""
    from="LOAM_TIMEZONE in $(where "$SECRET_ROOT")"
  fi
  if [ -z "$set_to" ] && [ -n "${LOAM_TIMEZONE:-}" ]; then
    set_to=$LOAM_TIMEZONE from="this shell's LOAM_TIMEZONE"
  fi
  if [ -z "$set_to" ]; then
    [ "$running" = "$DEFAULT_TIMEZONE" ] ||
      fail "$1 would move loam's clock from $running to $DEFAULT_TIMEZONE, its default, as nothing sets LOAM_TIMEZONE. To keep $running: scripts/timezone.sh, then run this again. loam wasn't touched: it runs as it was"
    set_to=$DEFAULT_TIMEZONE from="loam's default"
  fi
  if [ "$set_to" = "$running" ]; then
    echo "  loam stays on $running."
  else
    echo "  loam's clock moves from $running to $set_to ($from)."
  fi
}

orchestrator_stays_up() { # the orchestrator runs and wasn't restarted across 3 s; else its log, and false. A token loam
  # refuses keeps it up and backing off; a missing or malformed one makes it exit, and Docker restart it.
  local before after
  before=$(docker inspect --type container -f '{{.State.Running}} {{.State.Restarting}} {{.RestartCount}}' "$ORCHESTRATOR" 2>/dev/null || echo missing)
  sleep 3
  after=$(docker inspect --type container -f '{{.State.Running}} {{.State.Restarting}} {{.RestartCount}}' "$ORCHESTRATOR" 2>/dev/null || echo missing)
  if [ "$before" = "$after" ] && [ "${after% *}" = "true false" ]; then return 0; fi
  docker logs --tail 20 "$ORCHESTRATOR" 2>&1 || true
  printf '%s is "%s" (running, restarting, restarts); its log is above.\n' "$ORCHESTRATOR" "$after" >&2
  return 1
}

https_mode() { # the LOAM_HTTPS loam's container was started with: off, internal or auto (off without one)
  local mode
  mode=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" 2>/dev/null | sed -n 's/^LOAM_HTTPS=//p') || true
  printf '%s' "${mode:-off}"
}

internal_root() { # the root certificate of Caddy's own CA in loam's container (LOAM_HTTPS=internal), as PEM
  docker exec "$CONTAINER" cat /data/caddy/pki/authorities/local/root.crt
}

loam_curl() { # loam_curl <curl arguments>...: curl to loam; trusting Caddy's own CA (only) when loam serves with it
  if [ "$(https_mode)" = internal ]; then
    internal_root | curl --cacert /dev/stdin "$@"
  else
    curl "$@"
  fi
}

check_public() { # what the outside world must see: /health 200, both APIs 401 without credentials
  local check code path got
  need_url
  for check in "200 /health" "401 /ui/api/me" "401 /api/v1/me"; do
    code=${check% *} path=${check#* }
    got=$(loam_curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$URL$path" || true)
    if [ "$got" != "$code" ]; then
      echo "  $path → $got, expected $code" >&2
      return 1
    fi
    echo "  $path → $got"
  done
}

check_db() { # check_db <file>: an intact SQLite file holding loam's tables (what `loam restore` accepts), checked as
  # a copy, CHECKED, in a folder of this script's own: sqlite3 opens a file read-write, and on close would write into it a
  # -wal someone put beside it. Send CHECKED on, so the bytes checked are the bytes sent
  local result
  [ -f "$1" ] || fail "no file at $1"
  _checked=$(mktemp -d) && CHECKED=$_checked/copy.db && cp "$1" "$CHECKED"
  result=$(sqlite3 "$CHECKED" "PRAGMA integrity_check;" 2>&1 || true)
  [ "$result" = ok ] || fail "$1 failed its integrity check: $result"
  result=$(sqlite3 "$CHECKED" "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'goal';" 2>&1 || true)
  [ "$result" = 1 ] || fail "$1 is not a loam database"
}

start_on_copy() { # start_on_copy <image> <backup>: the image's code does to a copy of the backup what loam does to its
  # database when it starts (loam.app.start_database: the migrations, then what settles, purges and refreshes), so a
  # migration that fails on this data, one renamed after it shipped, or a later step that fails on what they made, fails
  # here, and not in a loam that restarts until wait_healthy gives up. The copy goes in on stdin and lives in the
  # throwaway container's /tmp, gone with it; the attachment files a purge deletes would be beside it, where there are
  # none. Nothing of the host is mounted, so the live database and its files are never touched, and the backup only
  # read. Its size goes in too: a stream that ends early (or never starts) would be a smaller or a new, empty database,
  # which starts fine. No public URL: only a first start uses it (instance.settle), and the backup is of a loam that has
  # started. False, with the error above, when it doesn't start.
  docker run --rm -i --network none -e LOAM_COPY_BYTES="$(wc -c <"$2")" --entrypoint python "$1" -c '
import os, shutil, sys, tempfile
from contextlib import closing
from loam import app, db
with tempfile.TemporaryDirectory() as folder:
    with open(f"{folder}/loam.db", "wb") as copy:
        shutil.copyfileobj(sys.stdin.buffer, copy)
        size, expected = copy.tell(), int(os.environ["LOAM_COPY_BYTES"])
    if size != expected:
        sys.exit(f"only {size} of {expected} bytes of the backup arrived")
    with closing(db.connect(f"{folder}/loam.db")) as conn:
        print(f"The copy ({size} bytes) starts: its latest migration is {app.start_database(conn, None)}.")' <"$2"
}

sha256_of() { # sha256_of <file>: its sha256 in hex (sha256sum on Linux, shasum on macOS)
  if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

printable() { # printable <text>: <text> with each character but a printable ASCII one, a space, a tab or a line break
  # as ?. For what loam says, before a script prints it: an escape sequence in it can't erase a line or write an OK.
  printf '%s' "$1" | LC_ALL=C tr -c '[:graph:][:blank:]\n' '?'
}

bad_attachments() { # the attachments whose file in loam is missing or damaged, one "<id><TAB>missing|damaged" per
  # line, printable (a loam id is, so none changes). Only as `x=$(bad_attachments)`, so that its failure stops the script.
  local out rc=0
  out=$(docker exec "$CONTAINER" loam attachments-check) || rc=$?
  [ "$rc" = 0 ] || [ -n "$out" ] || fail "loam attachments-check failed (error above)"
  printable "$out"
}

is_attachment_id() { # is_attachment_id <id>: true if <id> has the form of loam's attachment ids, a ULID (loam.goals):
  # a name, never a path (../../.ssh/id_ed25519). An id comes from loam, its database or its container, so a script
  # checks it before it names a file on this computer with it. The characters listed, not A-Z: in some locales a range
  # takes in a-z too.
  case $1 in *[!0123456789ABCDEFGHJKMNPQRSTVWXYZ]*) return 1 ;; esac
  [ ${#1} = 26 ]
}

backup_copy() { # backup_copy <folder> <id>: true if <folder>/<id> may be read as attachment <id>'s copy: <id> one of
  # loam's, and the file a regular one, not a symlink, in a folder that isn't one either, as loam writes the backup
  # folder (mounted at /backups) and could make its attachments/ a symlink to a folder of yours.
  # staff-engineer: a loam that swaps a symlink in between this check and the read could still win; no tool every host
  # has opens a file without following one (O_NOFOLLOW). The way out of that is a backup folder loam can't write.
  is_attachment_id "$2" && [ ! -L "$1" ] && [ -f "$1/$2" ] && [ ! -L "$1/$2" ]
}

# --- Secrets: Infisical (project from infisical_config's file, env prod), or .env ----------------------
# The helpers name Infisical's folders: SECRET_ROOT, with integrations and agents in it. Without Infisical all of them are
# one file, .env in the checkout: mode 600, one NAME='value' line each, read by docker compose too (compose.yml).
# A checkout linked to Infisical never falls back to .env: a script stops until infisical can read /loam (ADR 0026).

SECRETS="" # infisical | env: where the secrets are, picked once by need_secrets
# Infisical's folder of this checkout's secrets, named here alone: in it, integrations (what loam alone reads, with the
# identity of docs/OPERATIONS.md D1; loam.config's infisical_path) and agents (what an agent's runs may read)
SECRET_ROOT=/loam

infisical_config() { # the file that links this checkout to an Infisical project, as the infisical CLI picks it:
  # .infisical.yaml (what newer CLIs' `infisical init` writes), else the legacy .infisical.json. False when neither is.
  local f
  for f in .infisical.yaml .infisical.json; do
    if [ -f "$f" ]; then
      printf '%s' "$f"
      return 0
    fi
  done
  return 1
}

infisical_project() { # the project id infisical_config's file names; empty when there's no file, or no id in it
  local f
  f=$(infisical_config) || return 0
  # staff-engineer: sed, not a YAML or JSON parser: the files are the CLI's or infisical-init.sh's, a key per line.
  # A file with its id on another line than its key isn't read; that fails as "no project id", never as another one.
  case $f in
    *.yaml) sed -n "s/^[[:space:]]*project-id:[[:space:]]\{1,\}[\"']\{0,1\}\([^\"'[:space:]]*\).*/\1/p" "$f" ;;
    *) sed -n 's/.*"workspaceId": *"\([^"]*\)".*/\1/p' "$f" ;;
  esac
}

need_secrets() { # Infisical when this checkout is linked to it (scripts/infisical-init.sh), and then it must be readable;
  # .env otherwise
  local out
  [ -n "$SECRETS" ] && return 0
  if ! infisical_config >/dev/null; then
    SECRETS="env"
    return 0
  fi
  need infisical
  if ! out=$(infisical run --env=prod --path="$SECRET_ROOT" -- true 2>&1); then
    # staff-engineer: a host from before the rename keeps its secrets in /Titan. Delete with scripts/rename-to-loam.sh.
    if infisical run --env=prod --path=/Titan -- true >/dev/null 2>&1; then
      fail "this checkout's secrets are in Infisical's /Titan, loam's folder before the rename: run scripts/rename-to-loam.sh, which copies them into $SECRET_ROOT and moves the rest (docs/OPERATIONS.md B6); nothing was changed"
    fi
    fail "infisical can't read $SECRET_ROOT; run 'infisical login'. It said: $out"
  fi
  SECRETS=infisical
}

need_infisical() { # for what only Infisical has
  infisical_config >/dev/null || fail "this checkout isn't linked to Infisical; run scripts/infisical-init.sh (docs/INSTALL.md, Secrets: .env or Infisical)"
  need_secrets
}

in_infisical() {
  need_secrets
  [ "$SECRETS" = infisical ]
}

where() { # where <folder>: where that folder's secrets are, for messages
  if in_infisical; then printf '%s' "$1"; else printf .env; fi
}

secret_value() { # secret_value <folder> <NAME>: prints it, for $(…) only; false when it isn't stored
  if in_infisical; then
    env -u "$2" infisical run --env=prod --path="$1" -- printenv "$2"
  else
    _env_get "$2"
  fi
}

has_secret() { # has_secret <folder> <NAME>: it's stored. The value never reaches the terminal.
  secret_value "$1" "$2" >/dev/null 2>&1
}

stored_here() { # stored_here <folder> <NAME>: stored in that folder itself, so delete_secret can remove it there; with
  # Infisical, not one the folder only imports from elsewhere (which has_secret sees too). With .env, has_secret.
  if in_infisical; then
    env -u "$2" infisical run --env=prod --path="$1" --include-imports=false -- printenv "$2" >/dev/null 2>&1
  else
    has_secret "$1" "$2"
  fi
}

run_with_secrets() { # run_with_secrets <folder> <command>...: the command with that folder's secrets in its environment
  if in_infisical; then
    infisical run --env=prod --path="$1" -- "${@:2}"
  else
    (
      local _name _value
      if [ -f .env ]; then while _env_next; do export "$_name=$_value"; done <.env; fi
      exec "${@:2}"
    )
  fi
}

has_folder() { # has_folder <parent> <name>. Read whole first: grep -q leaving a pipe early fails it under pipefail.
  local listed
  in_infisical || return 1 # .env has no folders
  listed=$(infisical secrets folders get --env=prod --path="$1" 2>/dev/null || true)
  grep -Eq "(^|[^[:alnum:]_-])$2([^[:alnum:]_-]|$)" <<<"$listed"
}

ensure_folder() { # ensure_folder <parent> <name>
  if ! in_infisical || has_folder "$1" "$2"; then
    return 0
  fi
  infisical secrets folders create --env=prod --path="$1" --name="$2" >/dev/null || fail "couldn't create the Infisical folder ${1%/}/$2"
  echo "Created the Infisical folder ${1%/}/$2."
}

set_secret() { # set_secret <folder> <NAME> <value>, then read it back. The value goes through a private file,
  # never the command line, so it doesn't show in `ps` or the shell history.
  local file stored line
  if ! in_infisical; then
    line=$2=$(_env_quote "$3") || fail "$2 can't go into .env: it has a line break, or a ' with one of \" \\ \$ (or a \\ last); nothing stored"
    _env_stray "$2"
    if [ ! -s .env ]; then
      echo "Creating .env: it holds loam's secrets in plain text, readable only by you (mode 600). Keep it out of git and shared folders."
    fi
    _env_write "$2" "$line"
    stored=$(_env_get "$2" || true)
    [ "$stored" = "$3" ] || fail "$2 doesn't read back from .env as what you entered; check the file"
    echo "Stored $2 in .env."
    [ "$2" != LOAM_TOTP_KEY ] || echo "Back up .env somewhere safe: losing LOAM_TOTP_KEY locks you out of TOTP and the held logins."
    [ "$1" != "$SECRET_ROOT/integrations" ] || echo "loam reads it when it next starts (scripts/up.sh)."
    return 0
  fi
  file=$(mktemp)
  printf '%s' "$3" >"$file"
  if ! infisical secrets set "$2=@$file" --env=prod --path="$1" >/dev/null; then
    rm -f "$file"
    fail "Infisical didn't store $2 in $1"
  fi
  rm -f "$file"
  stored=$(env -u "$2" infisical run --env=prod --path="$1" -- printenv "$2" 2>/dev/null || true)
  [ "$stored" = "$3" ] || fail "$2 in $1 doesn't read back as what you entered; check it in the Infisical web UI"
  echo "Stored $2 in $1."
}

delete_secret() { # delete_secret <folder> <NAME>
  if in_infisical; then
    # --type=shared: delete removes a personal secret unless told otherwise, and set_secret stores shared ones
    infisical secrets delete "$2" --type=shared --env=prod --path="$1" >/dev/null || fail "Infisical didn't remove $2 from $1"
    ! stored_here "$1" "$2" || fail "$2 is still in $1; remove it in the Infisical web UI"
    ! has_secret "$1" "$2" || fail "$2 is removed from $1, but $1 still imports it from elsewhere; remove the import in the Infisical web UI"
  else
    _env_stray "$2"
    if [ -f .env ]; then _env_write "$2"; fi
    ! has_secret "$1" "$2" || fail "$2 is still in .env; remove its line there"
  fi
  echo "Removed $2 from $(where "$1")."
}

confirm_replace() { # confirm_replace <folder> <NAME>...: ask once if any of them exists already
  local name
  for name in "${@:2}"; do
    if has_secret "$1" "$name"; then
      confirm "$name already exists in $(where "$1"). Replace it?"
      return 0
    fi
  done
}

# .env holds only lines that docker compose reads exactly as these helpers do: NAME='value', or NAME="value" for a
# value with a ' (then without " \ $). The helpers own the lines that start with NAME= (or export NAME=) and nothing
# else: lines in any other form (a comment, ${…}) are left as they are, and to compose, and one that names a secret the
# helpers write in another form (NAME = …, NAME: …) stops them, since compose may still read it. An empty value counts
# as no secret, as it does for loam.

_env_stray() { # _env_stray <NAME>: stops when .env has a line for NAME that the helpers don't own
  local n=0 line
  [ -f .env ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    case $line in "$1="* | "export $1="*) continue ;; esac
    if [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*[=:] ]]; then
      fail "line $n of .env sets $1 in a form the scripts don't write (NAME='value'); fix or remove that line, then run this again"
    fi
  done <.env
}

_env_next() { # reads .env on stdin up to its next NAME=value line in that form; sets _name and _value
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line#export }
    _name=${line%%=*} _value=${line#*=}
    if [ "$_name" = "$line" ] || ! [[ $_name =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then continue; fi
    case $_value in
      \'*\') _value=${_value:1:${#_value}-2}; [[ $_value == *\'* || $_value == *\\ ]] || return 0 ;;
      \"*\") _value=${_value:1:${#_value}-2}; [[ $_value == *[\"\\\$]* ]] || return 0 ;;
      *) [[ $_value == *[[:space:]\'\"\#\$\\]* ]] || return 0 ;; # unquoted: what compose takes as it is
    esac
  done
  return 1
}

_env_get() { # _env_get <NAME>: prints its value (the last line wins, as in compose); false when it has none or it's empty
  local _name _value value=""
  [ -f .env ] || return 1
  while _env_next; do
    if [ "$_name" = "$1" ]; then value=$_value; fi
  done <.env
  [ -n "$value" ] || return 1
  printf '%s' "$value"
}

_env_quote() { # _env_quote <value>: the value in quotes compose reads it back from unchanged; false when there are none
  case $1 in *$'\n'* | *$'\r'*) return 1 ;; esac
  if [[ $1 != *\'* && $1 != *\\ ]]; then
    printf "'%s'" "$1"
  elif [[ $1 != *[\"\\\$]* ]]; then
    printf '"%s"' "$1"
  else
    return 1
  fi
}

_env_write() { # _env_write <NAME> [line]: .env with NAME's line replaced by this one where it was (or added), or
  # removed without one. Written to a new file of mode 600 that then replaces .env whole, so it's never half-written.
  local tmp line put=""
  tmp=$(mktemp .env.XXXXXX)
  _env_tmp=$tmp
  chmod 600 "$tmp"
  if [ -f .env ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case $line in
        "$1="* | "export $1="*)
          if [ $# -gt 1 ] && [ -z "$put" ]; then printf '%s\n' "$2"; put=1; fi
          ;;
        *) printf '%s\n' "$line" ;;
      esac
    done <.env >"$tmp" || fail "couldn't rewrite .env; it's unchanged"
  fi
  if [ $# -gt 1 ] && [ -z "$put" ]; then printf '%s\n' "$2" >>"$tmp" || fail "couldn't rewrite .env; it's unchanged"; fi
  mv -f "$tmp" .env
  _env_tmp=""
}

# --- Agent runs (docs/OPERATIONS.md H) ------------------------------------------------------------------------------

# shellcheck disable=SC2034 # these are used by the scripts that source this file
ORCHESTRATOR_VAR=LOAM_ORCHESTRATOR_TOKEN # in /loam/agents (scripts/orchestrator-token.sh)
# shellcheck disable=SC2034
CLAUDE_VAR=CLAUDE_CODE_OAUTH_TOKEN        # in /loam/integrations (scripts/claude-token.sh)
# shellcheck disable=SC2034
RUNNER_IMAGE=loam-agent-runner:local     # built by scripts/runner-setup.sh from runner/
CURL_IMAGE=curlimages/curl:8.23.0         # probes from inside the runner and socket-proxy networks

orchestrator_token() { # prints the stored orchestrator token, for $(…) only
  secret_value "$SECRET_ROOT/agents" "$ORCHESTRATOR_VAR"
}

api() { # api <token> <method> <path> [json]: loam's API at $URL. The body, then the HTTP status on a line of its
  # own. The header goes to curl on stdin (-H @-), so no token is in curl's arguments.
  need_url
  if [ -n "${4:-}" ]; then
    printf 'Authorization: Bearer %s\n' "$1" | curl -s -H @- -X "$2" -H 'Content-Type: application/json' --data "$4" \
      -w '\n%{http_code}' --max-time 20 "$URL/api/v1$3" || true
  else
    printf 'Authorization: Bearer %s\n' "$1" | curl -s -H @- -X "$2" -w '\n%{http_code}' --max-time 20 "$URL/api/v1$3" || true
  fi
}

probe() { # probe <network> <curl arguments>...: curl in a throwaway, locked-down container on that Docker network.
  # Its stdin is curl's, so a request body (--data-binary @-) never shows in a process list.
  docker run --rm -i --network "$1" --read-only --cap-drop ALL --security-opt no-new-privileges "$CURL_IMAGE" "${@:2}"
}

openai_models() { # the models your ChatGPT account offers (loam asks it), its default first, one per line, each with a
  # tab and "known" or "unknown": whether OpenCode in the runner image knows it (a run on one it doesn't know fails).
  # OpenCode lists them offline, from the list it ships with, for a login of this kind; the login itself is empty. A
  # runner without OpenCode has Codex, which runs every one (it's the client the account offers them to): all known.
  local offered known m
  offered=$(docker exec "$CONTAINER" loam openai-models) || return 1
  case " $(built_runtimes) " in
    *" opencode "*) ;;
    *) for m in $offered; do printf '%s\tknown\n' "$m"; done; return 0 ;;
  esac
  known=$(docker run --rm --network none --entrypoint opencode \
    -e 'OPENCODE_AUTH_CONTENT={"openai": {"type": "oauth", "refresh": "", "access": "", "expires": 0}}' "$RUNNER_IMAGE" models openai) || return 1
  for m in $offered; do # loam passes on only ids of letters, digits, dots, dashes and underscores
    if printf '%s\n' "$known" | grep -qxF "openai/$m"; then printf '%s\tknown\n' "$m"; else printf '%s\tunknown\n' "$m"; fi
  done
}

# The runtimes a runner can have (ADR 0045), by loam's names for them, in alphabetical order. runner/Dockerfile's
# install step, loam.bundle.TEMPLATES and loam.orchestrator.NETWORKS name the same ones, and runtime_parts knows each
# (tests/test_scripts.py): a new runtime goes into all of them. DEFAULT_RUNTIMES, the Dockerfile's default, are what a
# new host builds without --runtimes and what an image built earlier has: Codex only when picked (ADR 0051).
RUNTIMES="claude-code codex opencode"
DEFAULT_RUNTIMES="claude-code opencode"
RUNTIMES_LABEL=loam.runtimes # the runner image's label: the runtimes it was built with (runner/Dockerfile)

runtime_parts() { # runtime_parts <runtime>: sets network, egress (its proxy's container), provider (the one host that
  # proxy lets through) and binary (the runtime's executable in the runner image) for that runtime
  # shellcheck disable=SC2034 # set for the scripts that call it
  case $1 in
    claude-code) network=loam-runners egress=loam-egress provider=api.anthropic.com binary=claude ;;
    codex) network=loam-runners-openai egress=loam-egress-openai provider=chatgpt.com binary=codex ;; # OpenCode's (ADR 0051)
    opencode) network=loam-runners-openai egress=loam-egress-openai provider=chatgpt.com binary=opencode ;;
    *) fail "'$1' is no runtime; the runtimes are ${RUNTIMES// /, }" ;;
  esac
}

key_parts() { # key_parts <provider>: as runtime_parts, for an API key's provider (ADR 0071), and sets runtime to the
  # runtime it runs: Claude Code on an Anthropic key, on Claude's own network and proxy (the same host), or OpenCode on
  # OpenRouter, on a network and proxy of its own (loam.orchestrator.NETWORKS keys them all by the host)
  # shellcheck disable=SC2034 # set for the scripts that call it
  case $1 in
    anthropic) runtime=claude-code network=loam-runners egress=loam-egress provider=api.anthropic.com binary=claude ;;
    openrouter) runtime=opencode network=loam-runners-openrouter egress=loam-egress-openrouter provider=openrouter.ai binary=opencode ;;
    *) fail "'$1' is no API key's provider; there's anthropic and openrouter" ;;
  esac
}

built_runtimes() { # the runtimes $RUNNER_IMAGE has, space-separated, as its label says; nothing without the image. One
  # built earlier has no label, and has Claude Code and OpenCode (DEFAULT_RUNTIMES).
  local label
  docker image inspect "$RUNNER_IMAGE" >/dev/null 2>&1 || return 0
  label=$(label_of "$RUNNER_IMAGE" "$RUNTIMES_LABEL")
  printf '%s' "${label:-$DEFAULT_RUNTIMES}"
}

chosen_runtimes() { # chosen_runtimes <runtimes>: sets chosen to --runtimes' value (comma-separated) as RUNTIMES lists
  # them, space-separated: each once, in its order. Stops at a runtime it doesn't know, and at none.
  local r
  chosen=""
  case $1 in "" | *[!a-z,-]*) fail "--runtimes takes one or more of ${RUNTIMES// /, }, separated by commas (e.g. --runtimes ${RUNTIMES// /,}), not '$1'" ;; esac
  for r in ${1//,/ }; do # letters, dashes and commas only, so nothing in it expands
    case " $RUNTIMES " in *" $r "*) ;; *) fail "--runtimes: '$r' is no runtime; the runtimes are ${RUNTIMES// /, }" ;; esac
  done
  for r in $RUNTIMES; do
    case ",$1," in *",$r,"*) chosen=${chosen:+$chosen }$r ;; esac
  done
  [ -n "$chosen" ] || fail "--runtimes names no runtime; give at least one of ${RUNTIMES// /, }"
}

need_runtime() { # need_runtime <runtime>: $RUNNER_IMAGE has it; else stops, with the command that adds it
  local built r with=""
  built=$(built_runtimes)
  case " $built " in *" $1 "*) return 0 ;; esac
  for r in $RUNTIMES; do
    case " $built $1 " in *" $r "*) with=${with:+$with,}$r ;; esac
  done
  fail "$RUNNER_IMAGE has no $1: it was built with ${built// /, }. scripts/runner-setup.sh --runtimes $with adds it"
}

running() { # running <container>
  [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]
}

on_network() { # on_network <container> <network>: the container is attached to that network
  docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$1" 2>/dev/null | grep -qx "$2"
}
