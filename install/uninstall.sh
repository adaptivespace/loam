#!/usr/bin/env bash
# Remove loam from this computer (docs/INSTALL.md, Quick install), in the folder install.sh made: run it from anywhere.
# It stops one-click updates (the line in your crontab, or the LaunchAgent, install.sh set up) and removes loam's
# containers and its networks. Your data (loam's Docker volume), this folder (with .env and
# its LOAM_TOTP_KEY) and your backups stay, so install.sh brings loam back as it was.
# With --delete-data, after asking, it also deletes the volume with all of loam's data, the agent runner's images and
# loam's files here, .env with them, and then this folder if nothing else is in it. The backups are never deleted:
# they're yours, wherever they are.
#
# Usage: uninstall.sh [--delete-data] [--yes]
#   --delete-data   delete loam's data and its files here as well
#   --yes           don't ask before deleting them (without a terminal, it's needed)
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
# One-click updates' watcher (ADR 0070), which install.sh sets up and uninstall.sh removes (the same lines in both)
WATCH_MARK="# loam: one-click updates, from install.sh" # ends its line in your crontab, on Linux
WATCH_LABEL=loam.update # its LaunchAgent's, on macOS
WATCH_AGENT=$HOME/Library/LaunchAgents/$WATCH_LABEL.plist

unwatch() { # removes the watcher install.sh set up, if there is one: nothing runs update.sh --request any more
  local tab kept
  if command -v launchctl >/dev/null; then # loaded even when its file is gone
    launchctl bootout "gui/$(id -u)/$WATCH_LABEL" >/dev/null 2>&1 || true # fails when it isn't loaded
  fi
  if [ -e "$WATCH_AGENT" ]; then
    rm -f "$WATCH_AGENT"
    echo "  One-click updates are off: $WATCH_AGENT is removed."
  fi
  command -v crontab >/dev/null || return 0
  if ! tab=$(crontab -l 2>/dev/null); then
    case $(crontab -l 2>&1) in
      *[Nn]o\ crontab* | *[Nn]o\ such\ file*) ;; # none at all
      *) echo "  Your crontab couldn't be read (crontab -l failed), so the line of one-click updates may still be in it: crontab -e, and delete the line that ends in $WATCH_MARK." ;;
    esac
    return 0
  fi
  [[ $tab == *"$WATCH_MARK"* ]] || return 0
  # Your other lines, byte for byte (LC_ALL=C: a line that isn't UTF-8 is no binary file to grep); grep's 1 is none
  # left, and an empty crontab is fine; anything else an error, which leaves the crontab as it is
  if kept=$(printf '%s\n' "$tab" | { LC_ALL=C grep -vF -- "$WATCH_MARK" || [ $? = 1 ]; }) &&
    { if [ -n "$kept" ]; then printf '%s\n' "$kept"; fi; } | crontab -; then
    echo "  One-click updates are off: their line in your crontab is removed."
  else
    echo "  Its line in your crontab, for one-click updates, is still there (error above): crontab -e, and delete the line that ends in $WATCH_MARK."
  fi
}

delete="" yes=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --delete-data) delete=1 ;;
    --yes | -y) yes=1 ;;
    *) fail "unknown argument: $1 (see $ME --help)" ;;
  esac
  shift
done
in_install
dir=$PWD
case $dir in / | "${HOME%/}") fail "$ME is in $dir, which is no folder of loam's own: nothing was removed" ;; esac
need docker
backups=$(env_get LOAM_BACKUP_DIR) || backups=""

if [ -n "$delete" ]; then
  cat <<EOF
This deletes, for good:
  - loam's Docker volume: every goal, note, attachment and login loam holds
  - the agent runner's images, if there are any
  - loam's files in $dir: .env with its LOAM_TOTP_KEY, compose.yml, runner/, these scripts and update.log
EOF
  if [ -n "$backups" ]; then
    echo "The backups in $backups stay. Restoring one needs that LOAM_TOTP_KEY for your authenticator codes: copy .env first."
  fi
  if [ -z "$yes" ]; then
    [ -t 0 ] || fail "deleting loam's data needs an answer: run it in a terminal, or pass --yes. Nothing was removed"
    read -r -p "Delete loam's data? [y/N] " answer
    case $answer in y | Y | yes | YES) ;; *) fail "cancelled; nothing was removed" ;; esac
  fi
fi

step "Stop one-click updates, and remove loam's containers"
unwatch
# Every profile: the orchestrator and the runner side too, whatever this host started
docker compose --profile core --profile runners --profile orchestrator down --remove-orphans ${delete:+--volumes}
if [ -z "$delete" ]; then
  ok "loam is stopped and removed; its data, $dir${backups:+ and the backups in $backups} stay. install.sh brings it back"
  exit 0
fi

step "Delete the agent runner's images and loam's files in $dir"
for image in "$RUNNER_IMAGE" loam-agent-runner:previous; do
  if docker image inspect "$image" >/dev/null 2>&1; then docker image rm "$image" >/dev/null; fi
done
# Only what install.sh and update.sh write, by name: anything else here (a copy of .env, backups) stays, and the folder too.
# compose.override.yml only when its first line is install.sh's: one of yours stays
if [ "$(sed -n 1p compose.override.yml 2>/dev/null)" = "# loam's wiring on this host, written by install.sh. docker compose reads it by itself." ]; then
  rm -f compose.override.yml
fi
rm -rf -- compose.yml update.sh reset-totp.sh reset-password.sh unlock.sh runner loam-root.crt update.log .loam-lock .loam-failed .loam-env.* .loam-update.* .loam-new.* .env uninstall.sh
cd ..
if rmdir "$dir" 2>/dev/null; then kept=""; else kept="; $dir stays, with what isn't loam's in it"; fi
ok "loam and its data are deleted${backups:+; the backups in $backups stay}$kept"
