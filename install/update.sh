#!/usr/bin/env bash
# Update loam to another release (docs/INSTALL.md, Quick install), in the folder install.sh made: run it from anywhere.
#   1. finds the release: the one you name, else the newest; at the version installed already, it changes nothing.
#      Then the steps an update to it needs from you, of every release since the one installed (its actions.txt): it
#      shows them and asks whether they're done, before it changes anything
#      Before it reads anything of the release, cosign checks that its SHA256SUMS is signed by the release workflow of
#      this repository at that version's tag; every download must then match it. If the signature can't be checked
#      (no Sigstore, no cosign image), it stops as if it were wrong
#   2. downloads its compose.yml, update.sh, uninstall.sh, reset-totp.sh, reset-password.sh, unlock.sh and runner/, and
#      pulls its image by the digest its compose.yml pins; if any of that fails, nothing has changed
#   3. starts loam if it's down, and backs up its database to LOAM_BACKUP_DIR (.env) as
#      loam-<date>-<time>-before-<version>.db, checked against the copy in the container: migrations run when the new
#      version starts
#   4. rebuilds the agent runner from the new runner/, with the runtimes it has, if agents are set up here; the one
#      before is kept as loam-agent-runner:previous
#   5. moves LOAM_VERSION in .env to it, restarts loam on it and waits until it's healthy; with agents, the orchestrator
#      too, with its token in .env (loam issues one if there's none), checked to reach loam and the socket proxy
#   6. if it doesn't become healthy, or this is stopped (Ctrl-C) while it waits, rolls back: the version before (its
#      compose.yml, runner/ and runner image), and the database from the backup, keeping what the new version left as
#      loam-before-restore-<time>.db in loam's volume (loam-damaged-<time>.db* if it isn't a whole database). Anything
#      written to loam since the backup is lost then
# One update.sh at a time: another one waits until the first is done (.loam-lock here).
#
# Usage: update.sh [--version VERSION] [--repo OWNER/NAME] [--steps-done]
#        update.sh --restore FILE [--yes]
#        update.sh --request
#   --version   the release to move to, e.g. 2026.12.0 (default: the newest); never an older one than installed
#   --repo      the GitHub repository it comes from, OWNER/NAME (default: this script's own)
#   --steps-done  the steps the update needs from you are done: it doesn't ask (without a terminal, it's needed
#                 when there are any)
#   --restore   only put back the database from FILE, a backup this or loam made, on the version installed, and start
#               loam: what a rollback does, for when its own try failed. Then the attachments it refers to that loam
#               lacks or has damaged, from the attachments folder beside FILE, each checked against its sha256. It asks first
#   --yes       --restore doesn't ask (without a terminal, it's needed)
#   --request   what the host's watcher runs every 5 minutes for the update button in Settings → About (ADR 0070),
#               alone: it takes the version a click asked for from loam, if any, and updates to exactly that one,
#               from this script's own repository, saying how it goes in About and all of it in update.log here. It
#               refuses a version whose update failed here before (--version still tries it), one with steps by
#               hand (they need a terminal), and any while a killed update's .loam-update.* is here; and takes
#               nothing while another update.sh runs
set -euo pipefail

REPO="" # the release workflow writes its repository here (OWNER/NAME): where these scripts download a release from
# --- The same lines in every script of install/ (tests/test_install.py): each runs alone, from a release, with no
# checkout and no scripts/lib.sh beside it. Written for macOS's bash 3.2 too.
ME=$(basename "$0")
CONTAINER=loam
ORCHESTRATOR=loam-orchestrator # starts the agents' runs, once agents are set up here and .env holds its token
RUNNER_IMAGE=loam-agent-runner:local # the agent runner, built on this computer from runner/ and never published
VERSION_RE='^20[0-9][0-9]\.(0[1-9]|1[0-2])\.(0|[1-9][0-9]{0,3})$' # a release: YYYY.MM.N, as the release workflow tags it
# .env alone configures loam: a LOAM_ variable of this shell would win over it in compose (LOAM_VERSION, say), and a
# COMPOSE_ one would point compose at another project, other files or other profiles
for _name in $(compgen -v LOAM_); do unset "$_name"; done
unset COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES COMPOSE_PATH_SEPARATOR
_failed="" # what fail said, once it did: the reason, for a script's own cleanup too
_env_tmp="" # .env as env_set writes it, beside it
_cosign="" # cosign's container while signed checks a release with it
if [ -t 1 ]; then _bold=$'\033[1m' _red=$'\033[31m' _green=$'\033[32m' _off=$'\033[0m'; else _bold="" _red="" _green="" _off=""; fi
step() { printf '\n%s==> %s%s\n' "$_bold" "$*" "$_off"; }
ok() { printf '%sOK: %s%s\n' "$_green" "$*" "$_off"; }
fail() { _failed="$*"; printf '%sFAILED: %s%s\n' "$_red" "$*" "$_off" >&2; exit 1; }
# shellcheck disable=SC2317 # the EXIT trap calls these two
cleanup() { :; } # a script's own, for its temporary files: it runs on every exit
# shellcheck disable=SC2317
_on_exit() {
  local rc=$?
  cleanup || true
  if [ -n "$_env_tmp" ]; then rm -f "$_env_tmp"; fi
  if [ -n "$_cosign" ]; then docker rm -f "$_cosign" >/dev/null 2>&1 || true; fi
  if [ "$rc" -ne 0 ] && [ -z "$_failed" ]; then
    printf '%sFAILED: %s stopped (exit %s); the error is above%s\n' "$_red" "$ME" "$rc" "$_off" >&2
  fi
}
trap _on_exit EXIT
usage() { awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"; exit 0; }
need() { local tool; for tool in "$@"; do command -v "$tool" >/dev/null || fail "$tool is not installed"; done; }
state() { # running | stopped | missing ("stopped" includes a container stuck restarting)
  local s
  s=$(docker inspect -f '{{.State.Running}} {{.State.Restarting}}' "$CONTAINER" 2>/dev/null) || { echo missing; return; }
  if [ "$s" = "true false" ]; then echo running; else echo stopped; fi
}
health() { # what loam's healthcheck says: healthy, starting, unhealthy, none (no healthcheck) or missing
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CONTAINER" 2>/dev/null || echo missing
}
wait_healthy() { # up to 2 min; compose's first healthcheck runs 30 s after a start. Prints the log if it fails. Gives
  # up at once when stopped is set (update.sh's Ctrl-C).
  local waited=0 status
  while :; do
    if [ -n "${stopped:-}" ]; then
      echo "  Stopped while waiting for loam to be healthy." >&2
      return 1
    fi
    status=$(health)
    if [ "$status" = healthy ]; then
      echo "  Healthy after ${waited}s."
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
env_get() { # env_get <NAME>: its value in ./.env (NAME='value', as install.sh writes it); false without one
  local line value=""
  [ -f .env ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    case $line in "$1="*) value=${line#"$1="} ;; *) continue ;; esac
    case $value in \'*\' | \"*\") value=${value:1:${#value}-2} ;; esac
  done <.env
  [ -n "$value" ] && printf '%s' "$value"
}
env_set() { # env_set <NAME> <value>: .env with NAME's line replaced, or added last. The whole file is built first, then
  # written by one checked write beside it (mode 600) and moved into place: a write that fails (a full disk) leaves .env
  # as it was, LOAM_TOTP_KEY in it, never a part of it
  local line text="" put=""
  case $2 in *\'* | *$'\n'*) fail "$1 can't hold a ' or a line break; .env is unchanged" ;; esac
  while IFS= read -r line || [ -n "$line" ]; do
    case $line in
      "$1="*) if [ -z "$put" ]; then text+="$1='$2'"$'\n'; fi; put=1 ;;
      *) text+=$line$'\n' ;;
    esac
  done <.env || fail "couldn't read .env; it's unchanged"
  if [ -z "$put" ]; then text+="$1='$2'"$'\n'; fi
  _env_tmp=$(mktemp .loam-env.XXXXXX)
  chmod 600 "$_env_tmp"
  printf '%s' "$text" >"$_env_tmp" || fail "couldn't write .env anew; it's unchanged"
  mv -f "$_env_tmp" .env
  _env_tmp=""
}
in_install() { # goes to the folder this script is in, and stops unless install.sh made it: this script a file there (not
  # piped into bash, which would leave it in whatever folder it runs in), loam's compose.yml and a .env with loam's key
  if [ -z "${BASH_SOURCE[0]:-}" ] || [ ! -f "$0" ]; then
    fail "run it as the file in the folder install.sh made (e.g. bash ~/loam/<script>), not piped into bash. Nothing was changed"
  fi
  cd "$(dirname "$0")"
  if [ ! -f compose.yml ] || [ -z "$(image_of compose.yml)" ] || ! env_get LOAM_TOTP_KEY >/dev/null; then
    fail "$PWD isn't a folder install.sh made (loam's compose.yml, and a .env with LOAM_TOTP_KEY): run the $ME in that one. Nothing was changed"
  fi
}
runner_runtimes() { # the runtimes the agent runner here was built with (its label), space-separated; nothing without one
  docker image inspect -f '{{index .Config.Labels "loam.runtimes"}}' "$RUNNER_IMAGE" 2>/dev/null | grep -vx '<no value>' || true
}
compose() { # compose <args>...: docker compose in loam's folder, on the profile core; once the agent runner is built
  # here, runners too (the egress proxies and the socket proxy), which loam is told the runtimes of (compose.yml), and
  # orchestrator once .env holds its token, which compose gives it from there
  local runtimes
  runtimes=$(runner_runtimes)
  if [ -z "$runtimes" ]; then
    docker compose --profile core "$@"
  elif env_get LOAM_ORCHESTRATOR_TOKEN >/dev/null; then
    LOAM_RUNNER_RUNTIMES=$runtimes docker compose --profile core --profile runners --profile orchestrator "$@"
  else
    LOAM_RUNNER_RUNTIMES=$runtimes docker compose --profile core --profile runners "$@"
  fi
}
orchestrator_token() { # loam issues the orchestrator a token, into .env in place of any there; never on the terminal
  local token
  token=$(bounded 60 docker exec "$CONTAINER" loam orchestrator-token | head -c 100) || fail "loam issued no orchestrator token (error above)"
  [[ $token =~ ^loamorch_[A-Za-z0-9]{32}$ ]] || fail "loam didn't answer with an orchestrator token; nothing was stored"
  env_set LOAM_ORCHESTRATOR_TOKEN "$token"
  echo "  loam issued the orchestrator's token, into .env."
}
orchestrator_sees() { # what the orchestrator, 3 s after its start (time to exit, with a token it can't read), sees of
  # loam and the socket proxy. Its status is --check's: 0 when loam takes the token and the proxy answers but refuses
  # images, 3 when loam refuses the token (401), another code otherwise. At most 4 kB of what it says
  sleep 3
  bounded 60 docker exec "$ORCHESTRATOR" python -m loam.orchestrator --check 2>&1 | head -c 4096
}
# shellcheck disable=SC2120 # update.sh never renews: only install.sh --agents does
orchestrator_up() { # orchestrator_up [renew]: with agents, while loam runs: the orchestrator runs with the token loam
  # issued it, in .env, and reaches loam and the socket proxy. A token there is kept while loam takes it, so a run again
  # issues none. One loam refuses was revoked in Settings → Agents, which stops every run: only renew (install.sh
  # --agents) replaces it. compose recreates the orchestrator only when its token or image changed.
  local seen status=0 token
  token=$(env_get LOAM_ORCHESTRATOR_TOKEN) || token=""
  # none yet; or, with renew, one that isn't an orchestrator token at all (the orchestrator would exit on it)
  if [ -z "$token" ] || { [ "${1:-}" = renew ] && ! [[ $token =~ ^loamorch_[A-Za-z0-9]{32}$ ]]; }; then orchestrator_token; fi
  compose up -d orchestrator
  seen=$(orchestrator_sees) || status=$?
  if [ "$status" = 3 ]; then
    if [ "${1:-}" != renew ]; then
      echo "  loam refuses the orchestrator's token in .env: it was revoked in Settings → Agents → Orchestrator, so no agent run starts. install.sh --agents $(runner_runtimes | tr ' ' ,) issues a new one."
      return 0
    fi
    echo "  loam refuses the orchestrator's token in .env (revoked in Settings → Agents → Orchestrator): a new one replaces it."
    orchestrator_token
    compose up -d orchestrator
    status=0
    seen=$(orchestrator_sees) || status=$?
  fi
  if [ "$status" != 0 ]; then
    docker logs --tail 20 "$ORCHESTRATOR" 2>&1 || true
    fail "the orchestrator doesn't reach loam and the socket proxy as it must: ${seen:-no answer} (its log is above). loam runs, but no agent run starts until this works"
  fi
  echo "  $seen"
}
image_of() { # image_of <compose.yml>: the image its loam service runs, without its tag, e.g. ghcr.io/example/loam
  # shellcheck disable=SC2016 # compose's ${…}, as it is in the file
  sed -n 's/^ *image: \${LOAM_IMAGE:-\([^:}]*\):\${LOAM_VERSION.*/\1/p' "$1" | sed -n 1p
}
need_repo() { # stops unless REPO is a GitHub repository, OWNER/NAME
  [[ $REPO =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$ ]] ||
    fail "which GitHub repository does loam come from? Name it with --repo OWNER/NAME (a release's $ME knows)"
}
CURL=(curl -fsSL --retry 3 --proto '=https' --connect-timeout 15 --max-time 300) # https only, and never hanging for good
fetch() { # fetch <version> <asset> <file>: that release's asset, from github.com/$REPO
  "${CURL[@]}" -o "$3" "https://github.com/$REPO/releases/download/$1/$2" ||
    fail "couldn't download $2 of loam $1 from https://github.com/$REPO/releases (error above)"
}
latest() { # sets LATEST: the newest release's version, where github.com/$REPO/releases/latest leads
  local url
  url=$("${CURL[@]}" -I -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest") ||
    fail "couldn't ask https://github.com/$REPO/releases for its newest release (error above)"
  LATEST=${url##*/}
  [[ $LATEST =~ $VERSION_RE ]] || fail "github.com/$REPO's newest release is '$LATEST', not a version like 2026.11.0"
}
digest_of() { # digest_of <compose.yml>: the digest its loam service's image is pinned to (sha256:…); nothing for a
  # compose.yml from before releases pinned it (2026.12.0's)
  # shellcheck disable=SC2016 # compose's ${…}, as it is in the file
  sed -n 's/^ *image: \${LOAM_IMAGE:-[^:}]*:\${LOAM_VERSION:-[^}]*}@\(sha256:[0-9a-f]\{64\}\)}.*/\1/p' "$1" | sed -n 1p
}
# Verified releases (ADR 0048): the release workflow signs SHA256SUMS, the sums of every asset, keyless; cosign, run as
# its image pinned by digest, checks that the signature is that workflow's at that tag of $REPO, then the sums each
# download. Never skipped: a signature that can't be checked (Sigstore out of reach, no cosign image) stops it as a wrong
# one does
COSIGN=ghcr.io/sigstore/cosign/cosign:v3.1.4@sha256:0f06154836d2de34f887a5c273506d52ca43edaa1d9e53e6510fa78a48f69c2d
SUMS=(shasum -a 256) # macOS has no sha256sum; a Linux without perl's shasum has coreutils' sha256sum, which reads the same
command -v shasum >/dev/null || SUMS=(sha256sum)
bounded() { # bounded <seconds> <command>...: the command, ended once it has run that long (TERM, then KILL 5 s later:
  # docker waiting on a stuck daemon may not end on a TERM); its status. In the background and watched, as macOS has no
  # timeout: no download, check of a release or docker exec into loam waits for ever. By the clock (SECONDS)
  local pid end=$((SECONDS + $1)) ended=""
  "${@:2}" &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$SECONDS" -ge $((end + 5)) ]; then
      kill -KILL "$pid" 2>/dev/null || true
    elif [ "$SECONDS" -ge "$end" ] && [ -z "$ended" ]; then
      kill "$pid" 2>/dev/null || true
      echo "  $2 $3 took more than $1 s; stopped." >&2
      ended=1
    fi
    sleep 0.2
  done
  wait "$pid"
}
signed() { # signed <version> <folder>: that release's SHA256SUMS into <folder>, once cosign found it signed by
  # github.com/$REPO's .github/workflows/release.yml at the tag <version> (a contract tests/test_install.py pins)
  local rc=0
  { "${CURL[@]}" --max-filesize 1048576 -o "$2/SHA256SUMS" "https://github.com/$REPO/releases/download/$1/SHA256SUMS" &&
    "${CURL[@]}" --max-filesize 1048576 -o "$2/SHA256SUMS.sigstore.json" "https://github.com/$REPO/releases/download/$1/SHA256SUMS.sigstore.json"; } ||
    fail "couldn't download loam $1's signed sums (SHA256SUMS and SHA256SUMS.sigstore.json) from https://github.com/$REPO/releases (error above): a release from before they were signed has none. Nothing was changed"
  chmod 644 "$2/SHA256SUMS" "$2/SHA256SUMS.sigstore.json" # readable by cosign's own user in its container
  if ! docker image inspect "$COSIGN" >/dev/null 2>&1; then
    bounded 600 docker pull -q "$COSIGN" >/dev/null ||
      fail "couldn't pull cosign ($COSIGN) to check loam $1's signature with (error above). Nothing was changed"
  fi
  # Copied in, not mounted: a bind mount fails where Docker doesn't share the folder, or SELinux labels it; a copy
  # doesn't. --rm, and _cosign for the EXIT trap: no container left behind by Ctrl-C, nor once it ran
  _cosign=$(docker create --rm --pull never "$COSIGN" verify-blob --bundle /home/nonroot/SHA256SUMS.sigstore.json \
    --certificate-identity "https://github.com/$REPO/.github/workflows/release.yml@refs/tags/$1" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com /home/nonroot/SHA256SUMS) ||
    fail "couldn't make cosign's container ($COSIGN) to check loam $1's signature with (error above). Nothing was changed"
  { docker cp "$2/SHA256SUMS" "$_cosign:/home/nonroot/SHA256SUMS" >/dev/null &&
    docker cp "$2/SHA256SUMS.sigstore.json" "$_cosign:/home/nonroot/SHA256SUMS.sigstore.json" >/dev/null &&
    bounded 120 docker start -a "$_cosign"; } || rc=$?
  docker rm -f "$_cosign" >/dev/null 2>&1 || true
  _cosign=""
  [ "$rc" = 0 ] ||
    fail "loam $1's SHA256SUMS isn't signed by github.com/$REPO's release workflow at $1, or the signature couldn't be checked (error above; Sigstore out of reach?), so nothing of it is used. Nothing was changed"
  echo "  loam $1 is signed by github.com/$REPO's release workflow at its tag; each download must match its SHA256SUMS."
}
summed() { # summed <folder> <asset>...: each of those downloads in <folder> has the sum the signed SHA256SUMS there gives it
  local asset line
  for asset in "${@:2}"; do
    line=$(awk -v a="$asset" '$2 == a' "$1/SHA256SUMS")
    { [ -n "$line" ] && (cd "$1" && printf '%s\n' "$line" | "${SUMS[@]}" -c >/dev/null); } ||
      fail "$asset isn't the one loam's signed SHA256SUMS lists: a download cut short, or a file changed since the release. Nothing was changed"
  done
}
# --- The end of the lines they share ---

target="" restore="" yes="" steps_done="" request="" given=$#
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --yes | -y) yes=1 ;;
    --steps-done) steps_done=1 ;;
    --request) request=1 ;;
    --version | --repo | --restore)
      [ -n "${2:-}" ] || fail "$1 needs a value (see $ME --help)"
      case $1 in
        --version) target=$2 ;;
        --repo) REPO=$2 ;;
        --restore) case $2 in /*) restore=$2 ;; *) restore=$PWD/$2 ;; esac ;;
      esac
      shift
      ;;
    *) fail "unknown argument: $1 (see $ME --help)" ;;
  esac
  shift
done
# A click chooses the version and nothing else: never the repository, the steps' answer or a restore
[ -z "$request" ] || [ "$given" = 1 ] || fail "--request goes alone. Nothing was changed"
in_install
need docker curl tar "${SUMS[0]}"

stage=""
held="" # set while the stage holds the only copy of $current's compose.yml and runner/: never deleted then
locked="" # set while this one holds .loam-lock
asked="" # request mode: the version a click asked for, once it's taken
backup="" # where step 3 puts the database's backup, once it's that far: something may have changed from there
finished="" # set once $target runs (or ran already): a request for it didn't fail
# shellcheck disable=SC2317 # the EXIT trap calls it
cleanup() {
  if [ -n "$stage" ] && [ -z "$held" ]; then rm -rf "$stage"; fi
  if [ -n "$stage" ] && [ -n "$held" ]; then echo "loam $current's compose.yml and runner/ are kept in $PWD/$stage" >&2; fi
  # A click's version that failed once it got to the backup (a rollback, say) is kept here, on the host, never in loam
  # (which a rollback restores, and which could erase it): a click never asks for it again here, so loam can't loop an
  # update and its rollback. One that stopped before it changed nothing (Sigstore out of reach, steps by hand): a click
  # tries it again
  if [ -n "$asked" ] && [ -z "$finished" ] && [ -n "$backup" ] && ! grep -qxF "$asked" .loam-failed 2>/dev/null; then
    echo "$asked" >>.loam-failed
  fi
  # Last, so after a rollback's restore, which put back a database without the status lines before
  if [ -n "$asked" ] && { [ -z "$finished" ] || [ -n "$_failed" ]; }; then say "it stopped: ${_failed:-the error is in the log}"; fi
  if [ -n "$locked" ]; then rm -rf .loam-lock; fi
}

say() { # say <text>: in request mode, the update's status line in Settings → About, after the log's path (loam keeps
  # 300 characters). Best-effort: a push that fails or takes more than 20 s never stops or holds up the update
  [ -n "$request" ] || return 0
  bounded 20 docker exec "$CONTAINER" loam update-status -- "Update to loam $target (log: $PWD/update.log): $1" >/dev/null 2>&1 ||
    echo "  loam didn't take that as the update's status line."
}

next_step() { # next_step <title>: the step's heading, and in request mode the status line
  step "$1"
  say "$1"
}

to_log() { # request mode: what it says from here on goes to update.log here, as the watcher keeps none of it. Only from
  # here: a look that finds no click, every 5 minutes, writes nothing
  (umask 077 && touch update.log)
  exec >>update.log 2>&1
  printf '\n%s: %s --request\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$PWD/$ME"
}

lock() { # one update.sh at a time here: .loam-lock, a folder holding the process id of the one that made it, taken over
  # once that process is gone (a run that was killed). Request mode doesn't wait for it: the next look is 5 minutes on
  local pid said=""
  until mkdir .loam-lock 2>/dev/null; do
    pid=$(cat .loam-lock/pid 2>/dev/null) || pid=""
    # staff-engineer: a process id reused since its run was killed (after a restart, say) keeps the lock until it's
    # removed by hand, as this says; two runs taking over the same lock at once could both go on. Each needs a run that
    # was killed, which leaves its stage (.loam-update.*) once it's past its start, and request mode stops at that.
    if [[ $pid =~ ^[0-9]+$ ]] && ! kill -0 "$pid" 2>/dev/null && ! ps -p "$pid" >/dev/null 2>&1; then
      rm -rf .loam-lock
      continue
    fi
    if [ -n "$request" ]; then exit 0; fi
    if [ -z "$said" ]; then
      echo "Another $ME runs here (process ${pid:-unknown}; the log of one a click started is $PWD/update.log): this one waits until it's done. Ctrl-C stops waiting; if none runs, remove $PWD/.loam-lock."
      said=1
    fi
    sleep 2
  done
  locked=1
  echo "$$" >.loam-lock/pid
}

# The lock before anything is read: a run that waited reads what the one before it left (its LOAM_VERSION), and no
# docker call before it can hold up the watcher's runs, which then pile up behind one another
lock
current=$(env_get LOAM_VERSION) || fail ".env has no LOAM_VERSION: it isn't install.sh's"
backups=$(env_get LOAM_BACKUP_DIR) || backups=$HOME/loam-backups
runtimes=$(runner_runtimes) # the agent runner's, if agents are set up here
killed="" # a stage an update that was killed left: it may hold the only copy of the version before, for a person to sort out
for f in .loam-update.*; do if [ -e "$f" ]; then killed=$PWD/$f; fi; done

if [ -n "$request" ]; then
  # Before the take, what stops it while no click waits: the click waits for a run that can go on
  need_repo # this script's own: a click never names one
  [ "$(state)" = running ] || exit 0 # a loam that doesn't run has nothing to ask
  # loam's answer, limited to 20 s (the exec ended then) and to 64 bytes: one line, YYYY.MM.N, or nothing at all
  rc=0
  took=$(bounded 20 docker exec "$CONTAINER" loam update-take | head -c 64) || rc=$?
  if [ "$rc" = 0 ] && [ -z "$took" ]; then exit 0; fi # no click waits
  to_log
  [ "$rc" = 0 ] || fail "loam update-take failed, or took more than 20 s (exit $rc). Nothing was done"
  [[ $took =~ $VERSION_RE ]] || fail "loam answered update-take with something that isn't a version like 2026.11.0. Nothing was done"
  asked=$took target=$took
  echo "  A click in loam asked for loam $target."
  [ -z "$killed" ] ||
    fail "$killed is left by an update that was killed: it may hold the only copy of loam $current's compose.yml and runner/. Until a person sorts it out and removes it, no click updates loam. Nothing was changed"
elif [ -n "$killed" ]; then
  echo "Note: $killed is left by an update that was killed, maybe with the only copy of a version's compose.yml and runner/: one-click updates stay off until you've looked at it and removed it."
fi

numbered() { # numbered <version>: YYYY.MM.N as one number, for comparing
  local year month n
  IFS=. read -r year month n <<<"$1"
  echo $((year * 100000000 + 10#$month * 1000000 + n))
}

restore_db() { # restore_db <file>: the database from that backup, by `loam restore --offline` (ADR 0056) in a
  # throwaway container on loam's volume (loam stopped). Of the version .env names: the one this update.sh came with, so
  # it has the command, and the one that starts next, which `loam restore` migrates the backup to and no further; in a
  # rollback never the newer one it goes back from, whose migrations the older would refuse. It keeps the
  # database it replaces, and prints where (kept_as). Stopped anywhere, loam.db is the whole database before or the one
  # restored (tests/test_offline_restore.py). Exit 3: loam restore refused the backup (not loam's, damaged, or from a
  # newer loam). Any other is a restore that failed (a full disk, I/O, permissions), which says nothing of the backup.
  compose run --rm -T --no-deps --entrypoint loam loam restore --offline - <"$1"
}

kept_as() { # kept_as <what restore_db printed>: what became of the database it replaced, after "what it replaced"
  case $1 in
    "") echo "was no database at all, so nothing is kept" ;;
    */loam-damaged-*) echo "isn't a whole database, and is kept in loam's volume as ${1##*/}*" ;;
    *) echo "is kept in loam's volume as ${1##*/}" ;;
  esac
}

stopped="" # set by Ctrl-C (or a TERM) while loam starts: wait_healthy gives up, and the update rolls back
start() { # compose up, the egress proxies restarted on runner/'s lists if agents are set up, then wait until healthy
  compose up -d || return 1
  if [ -n "$runtimes" ]; then docker restart loam-egress loam-egress-openai loam-egress-openrouter >/dev/null || return 1; fi
  wait_healthy
}

backup_copy() { # backup_copy <folder> <id>: true if <folder>/<id> may be read as attachment <id>'s copy. The id comes
  # from inside loam, and loam writes the backup folder (mounted at /backups): so only an id of the form of loam's (a
  # ULID, loam.goals), a name and never a path (../../.ssh/id_ed25519), and a regular file, not a symlink, in a folder
  # that isn't one either (loam could make attachments/ one to a folder of yours). The characters listed, not A-Z: in
  # some locales a range takes in a-z too.
  # staff-engineer: a loam that swaps a symlink in between this check and the read could still win; no tool every host
  # has opens a file without following one (O_NOFOLLOW). The way out of that is a backup folder loam can't write.
  case $2 in *[!0123456789ABCDEFGHJKMNPQRSTVWXYZ]*) return 1 ;; esac
  [ ${#2} = 26 ] && [ ! -L "$1" ] && [ -f "$1/$2" ] && [ ! -L "$1/$2" ]
}

put_back() { # put_back <folder>: the attachments the database loam runs on refers to that are missing or damaged in loam,
  # from <folder> (a backup's attachments/, beside it, as loam and scripts/backup.sh keep them), each checked against its
  # sha256 by `loam attachment-put`; fails naming those it has no good copy of
  local bad rc=0 id lost="" n=0
  bad=$(docker exec "$CONTAINER" loam attachments-check 2>/dev/null) || rc=$? # exit 1: some are missing or damaged, listed
  # printable before it's printed: each character but a printable ASCII one, a space, a tab or a line break as ?, so an
  # escape sequence in what loam says can't erase a line or write an OK (a loam id is printable, so none changes)
  bad=$(printf '%s' "$bad" | LC_ALL=C tr -c '[:graph:][:blank:]\n' '?')
  if [ "$rc" -gt 1 ] || { [ "$rc" = 1 ] && [ -z "$bad" ]; }; then # 1 with nothing listed: docker exec's own failure
    fail "loam runs on the database from $restore, but its attachments couldn't be checked (loam attachments-check in loam, exit $rc)"
  fi
  while IFS=$'\t' read -r id _; do
    [ -n "$id" ] || continue
    if backup_copy "$1" "$id" && docker exec -i "$CONTAINER" loam attachment-put "$id" <"$1/$id" >/dev/null; then
      n=$((n + 1))
    else
      lost="$lost $id"
    fi
  done <<<"$bad"
  [ -z "$lost" ] || fail "loam runs on the database from $restore, but these attachments of it are missing or damaged in loam, and $1 has no good copy of them:$lost"
  echo "  Every attachment it refers to is in place, matching its sha256 ($n put back from $1)."
}

if [ -n "$restore" ]; then
  [ -f "$restore" ] || fail "there's no backup at $restore"
  made=$(date -r "$restore" '+%Y-%m-%d %H:%M' 2>/dev/null) || made="an unknown time"
  echo "This puts back the database from $restore, made $made, in place of loam's: everything written since is replaced."
  echo "What it replaces is kept in loam's volume as loam-before-restore-<time>.db (loam-damaged-<time>.db* if it isn't a whole database)."
  if [ -z "$yes" ]; then
    [ -t 0 ] || fail "putting back a backup needs an answer: run it in a terminal, or pass --yes. Nothing was changed"
    read -r -p "Put back the database from $made? [y/N] " answer
    case $answer in y | Y | yes | YES) ;; *) fail "cancelled; nothing was changed" ;; esac
  fi
  step "Put back the database from $restore, on loam $current"
  echo "  Ctrl-C is ignored until it's done."
  trap '' INT TERM # the whole foreground group gets Ctrl-C: the restore in its container too, and it must finish
  docker stop "$CONTAINER" >/dev/null 2>&1 || true
  rc=0
  kept=$(restore_db "$restore") || rc=$?
  if [ "$rc" = 3 ]; then
    fail "loam restore refused $restore (error above), so your database is as it was; start loam with install.sh, or put back another backup with $PWD/$ME --restore FILE"
  elif [ "$rc" != 0 ]; then
    fail "the database couldn't be put back from $restore (error above); loam is stopped, with the database before this (or the one restored, if it stopped once that was in place). Don't start it (install.sh and the emergency scripts would) before the database is put back; once the cause above is fixed, run this again"
  fi
  start || fail "loam $current isn't healthy on the database from $restore (log above)"
  step "Put back its attachments"
  put_back "$(dirname "$restore")/attachments"
  ok "loam $current runs on the database from $restore; what it replaced $(kept_as "$kept")"
  exit 0
fi

need_repo
next_step "1. The release"
if [ -z "$target" ]; then
  latest
  target=$LATEST
fi
[[ $target =~ $VERSION_RE ]] || fail "'$target' isn't a release of loam, which are named like 2026.11.0"
if [ -n "$request" ] && grep -qxF "$target" .loam-failed 2>/dev/null; then
  fail "an update to loam $target failed here before, so a click doesn't try it again; $PWD/$ME --version $target in a terminal does. Nothing was changed"
fi
if [ "$target" = "$current" ]; then
  finished=1
  say "loam $current is installed already"
  ok "loam $current is installed already; nothing changed"
  exit 0
fi
[ "$(numbered "$target")" -gt "$(numbered "$current")" ] ||
  fail "loam $current is installed, and $target is older: its code may not read the data $current migrated. Nothing was changed"
echo "  From loam $current to $target, from github.com/$REPO."
# Beside .env, so that moving runner/ in and out is a rename, never a copy that could stop half-way
stage=$(mktemp -d .loam-update.XXXXXX)
signed "$target" "$stage" # before anything of the release is read

# The steps an update needs from you (docs/RELEASING.md): $target's actions.txt holds those of every release up to it,
# newest first, a block each: its version, then a step a line. Every release from 2026.12.1 on has one; at most 1 MB.
"${CURL[@]}" --max-filesize 1048576 -o "$stage/actions.txt" "https://github.com/$REPO/releases/download/$target/actions.txt" ||
  fail "couldn't download actions.txt of loam $target from https://github.com/$REPO/releases (error above). Nothing was changed"
summed "$stage" actions.txt
steps="" block="" version=""
while IFS= read -r line || [ -n "$line" ]; do
  [[ $line != *[[:cntrl:]]* ]] || fail "loam $target's actions.txt isn't plain text. Nothing was changed"
  if [ -z "$line" ]; then # a block ends: the oldest release's steps come first, as they were made in that order
    steps=$block$steps block="" version=""
  elif [ -z "$version" ]; then
    [[ $line =~ $VERSION_RE ]] || fail "loam $target's actions.txt has '$line' where a version should be. Nothing was changed"
    version=$line
    if [ "$(numbered "$version")" -gt "$(numbered "$current")" ] && [ "$(numbered "$version")" -le "$(numbered "$target")" ]; then
      block="  From loam $version:"$'\n'
    fi
  elif [[ $line =~ $VERSION_RE ]]; then
    fail "loam $target's actions.txt has a version where a step should be (a blank line missing?). Nothing was changed"
  elif [ -n "$block" ]; then
    block+="  - $line"$'\n'
  fi
done <"$stage/actions.txt"
steps=$block$steps
if [ -n "$steps" ]; then
  echo
  echo "  The update needs these steps from you first, which no script can take for you:"
  printf '%s' "$steps"
  if [ -n "$request" ]; then # steps_done never comes from a click
    fail "loam $target needs a terminal, for steps by hand no click can say are done:${steps//$'\n'/ } Do them, then run $PWD/$ME --version $target --steps-done there. Nothing was changed"
  fi
  if [ -z "$steps_done" ]; then
    [ -t 0 ] || fail "the update to loam $target needs the steps above from you: do them, then run $ME again with --steps-done. Nothing was changed"
    read -r -p "Done, or not needed for you? [y/N] " answer
    case $answer in y | Y | yes | YES) ;; *) fail "not updated: do the steps above, then run $ME again. Nothing was changed" ;; esac
  fi
fi

next_step "2. Download loam $target"
for asset in compose.yml update.sh uninstall.sh reset-totp.sh reset-password.sh unlock.sh runner.tar.gz; do
  fetch "$target" "$asset" "$stage/$asset"
  summed "$stage" "$asset"
done
tar -xzf "$stage/runner.tar.gz" -C "$stage"
[ -f "$stage/runner/Dockerfile" ] || fail "runner.tar.gz of loam $target holds no runner/Dockerfile. Nothing was changed"
image=$(image_of "$stage/compose.yml")
digest=$(digest_of "$stage/compose.yml")
{ [ -n "$image" ] && [ -n "$digest" ]; } || fail "loam $target's compose.yml names no image of loam's by its digest. Nothing was changed"
# As compose.yml names it once .env says $target: by the digest, which Docker pulls whatever the tag points at now
docker pull "$image:$target@$digest" || fail "couldn't pull $image:$target@$digest (error above). Nothing was changed"

next_step "3. Back up the database"
if [ "$(state)" != running ] || [ "$(health)" != healthy ]; then
  echo "  loam $current isn't up and healthy; starting it, to back it up."
  compose up -d
  wait_healthy || fail "loam $current isn't healthy (log above), so it can't be backed up before the update. Nothing was updated"
fi
if [ ! -e "$backups" ]; then # as install.sh makes it: loam backs itself up into it too
  mkdir -p "$backups"
  chmod 1777 "$backups"
fi
backup="$backups/loam-$(date +%Y-%m-%d-%H%M%S)-before-$target.db"
copy="$stage/${backup##*/}"
# loam backup checks the copy (integrity_check) before it puts it in place, in the container; the one here must match it.
# Limited in time, generously: a large database takes a while
bounded 3600 docker exec "$CONTAINER" loam backup /data/backup/loam.db >/dev/null || fail "loam backup failed (error above). Nothing was updated"
# Into the stage, which loam can't write, never straight into the backup folder, which loam writes (mounted at /backups):
# docker cp writes through a symlink at its destination, which loam could have made there, at the name this backup gets,
# to a file of this computer's (update.sh). It copies one loam made in its volume as a symlink: never read through that
bounded 3600 docker cp "$CONTAINER:/data/backup/loam.db" "$copy" >/dev/null || fail "couldn't copy the backup out of loam (error above). Nothing was updated"
{ [ -f "$copy" ] && [ ! -L "$copy" ]; } || fail "the backup copied out of loam isn't a file of its own. Nothing was updated"
made=$(bounded 60 docker exec "$CONTAINER" sh -c 'wc -c < /data/backup/loam.db' | head -c 32 | tr -dc 0-9) || made=""
copied=$(wc -c <"$copy" | tr -dc 0-9)
if [ -z "$made" ] || [ "$made" = 0 ] || [ "$made" != "$copied" ]; then
  fail "the backup copied here, $backup, has ${copied:-no} bytes, and the one in loam ${made:-none}: a full disk? Nothing was updated"
fi
# staff-engineer: a loam that makes a symlink there between this check and the mv could still have the mv follow it,
# if it leads to a folder (the backup then lands in that folder, under its own name); no tool every host has renames
# without that (mv -T is GNU's). The way out of that is a backup folder loam can't write.
{ [ ! -e "$backup" ] && [ ! -L "$backup" ]; } || fail "$backup is there already: not this update's backup, so it isn't replaced. Nothing was updated"
mv "$copy" "$backup"
echo "  Saved $backup ($copied bytes)."

next_step "4. The agent runner"
if [ -z "$runtimes" ]; then
  echo "  Not set up here; skipped."
else
  docker tag "$RUNNER_IMAGE" loam-agent-runner:previous
  if ! docker build --build-arg "RUNTIMES=$runtimes" -t "$RUNNER_IMAGE" "$stage/runner"; then
    docker tag loam-agent-runner:previous "$RUNNER_IMAGE"
    fail "the agent runner of loam $target didn't build (error above). Nothing was updated"
  fi
fi

switch() { # switch <version> <folder>: loam's compose.yml, runner/ and LOAM_VERSION on that version, from <folder>,
  # which then holds the ones they replaced
  cp compose.yml "$2/compose.yml.was"
  cp "$2/compose.yml" .loam-new.compose.yml
  mv -f .loam-new.compose.yml compose.yml
  mv -f "$2/compose.yml.was" "$2/compose.yml"
  if [ -d runner ]; then mv runner "$2/runner.was"; fi
  mv "$2/runner" runner
  if [ -d "$2/runner.was" ]; then mv "$2/runner.was" "$2/runner"; fi
  env_set LOAM_VERSION "$1"
}

trap 'stopped=1' INT TERM # from here, Ctrl-C rolls back
next_step "5. Start loam $target"
echo "  Until it's healthy, anything written to loam is lost if the update rolls back to the backup."
held=1
switch "$target" "$stage"
if [ -z "$stopped" ] && start; then
  trap - INT TERM
  held=""
  finished=1
  for script in reset-totp.sh reset-password.sh unlock.sh uninstall.sh update.sh; do # by a rename, which the bash running this one doesn't notice
    chmod 755 "$stage/$script"
    mv -f "$stage/$script" "$script"
  done
  if [ -n "$runtimes" ]; then orchestrator_up; fi
  say "done, updated from loam $current"
  ok "loam runs $target, updated from $current; the database from before is $backup"
  exit 0
fi

# Unhealthy, or stopped while it waited: back to $current, its files, its runner and the database from before
echo "  Rolling back to loam $current: Ctrl-C is ignored until it's done."
trap '' INT TERM # the whole foreground group gets Ctrl-C: the restore in its container too, and it must finish
why="loam $target didn't become healthy (its log is above)"
if [ -n "$stopped" ]; then why="the update to loam $target was stopped before loam was healthy"; fi
stopped="" # the rollback waits for $current
next_step "6. Roll back to loam $current"
docker stop "$CONTAINER" >/dev/null 2>&1 || true
switch "$current" "$stage"
held=""
if [ -n "$runtimes" ]; then docker tag loam-agent-runner:previous "$RUNNER_IMAGE"; fi
rc=0
kept=$(restore_db "$backup") || rc=$?
if [ "$rc" = 3 ]; then
  left="the database $target left (loam restore refused the backup)"
else
  left="the database $target left (or the backup, if the restore stopped once that was in place)"
fi
[ "$rc" = 0 ] ||
  fail "$why, and putting back the database from before failed (error above). loam is stopped, on $current's files, with $left. Don't start loam (install.sh and the emergency scripts would): $current may misread a database $target migrated. Once the cause above is fixed: $PWD/$ME --restore $backup"
start || fail "$why, and $current isn't healthy either after the rollback (log above). Its database is the backup from before the update, $backup"
fail "$why: loam runs $current again, on the database from before the update ($backup); anything written since is lost. What $target left $(kept_as "$kept")"
