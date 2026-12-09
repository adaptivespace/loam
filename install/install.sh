#!/usr/bin/env bash
# Install loam on this computer from a release (docs/INSTALL.md, Quick install): no checkout, only Docker with Compose
# 2.24 or later, curl and openssl. Safe to run again: an install that's there is kept as it is (but
# for what --address and --https move), and started if it's down.
#   1. checks Docker, Compose, curl and openssl
#   2. finds the release (this script's own, else the newest) and downloads its compose.yml, update.sh, uninstall.sh,
#      reset-totp.sh, reset-password.sh, unlock.sh and runner/, once cosign found its SHA256SUMS signed by the release
#      workflow of this repository at that version's tag; each must match it. If the signature can't be checked (no
#      Sigstore, no cosign image), it stops as if it were wrong
#   3. asks for the address, the backup folder and the agents' runtimes: the flags below answer them, and without a
#      terminal their defaults do. The timezone is a setting in loam, which its first run in the browser suggests.
#      On an install that's there it asks nothing: --address and --https move it to another address or https mode
#   4. checks that the folder is new or an earlier run's, that no container or data volume of an earlier install is in
#      the way, that loam's ports are free, and Docker Engine 26 or later with agents (an older one lets an agent's
#      container resolve outside names, so it could leak data through DNS lookups)
#   5. pulls loam's image, by the digest its compose.yml pins
#   6. writes the folder (default ~/loam): those files, and .env (mode 600) with a new LOAM_TOTP_KEY, LOAM_VERSION
#      pinned, LOAM_PUBLIC_URL, LOAM_HTTPS, LOAM_TRUSTED_PROXY with --proxy, LOAM_BACKUP_DIR and COMPOSE_PROJECT_NAME,
#      all before loam's first start, which fixes the domain of the UIDs of the events loam makes (loam/instance.py).
#      An existing .env keeps your answers, a LOAM_TIMEZONE in it included, but for LOAM_PUBLIC_URL, LOAM_HTTPS and
#      LOAM_TRUSTED_PROXY when --address or --https moves loam: then compose.override.yml publishes ports 80 and 443
#      for https, and goes again for http if it's just what this wrote. A run that finds .env keeps every file there
#   7. builds the agent runner on this computer, with the runtimes you chose (none: no agents)
#   8. starts loam, waits until it's healthy, and prints a setup link for your browser and its QR code for a phone: it
#      works once, for 60 minutes. Run this again for a fresh one, while loam has no account. On an install that's
#      there, it says so when the events' UID domain isn't the host loam is reached at (moved after its first start)
#   9. on Linux and macOS, sets up one-click updates from Settings → About (ADR 0070): a line in your crontab, or a
#      LaunchAgent, runs update.sh --request every 5 minutes, with docker's folder first on its PATH and the Docker host
#      or context this runs with. Where it can't (no cron, no login at the Mac's screen), it says why and goes on: About
#      shows the command to update with instead, as on WSL
#  10. with https internal: exports the root of loam's own certificate authority to loam-root.crt in the folder, and
#      prints its SHA-256 fingerprint and where docs/INSTALL.md says how your devices trust it. With --proxy: prints
#      what your reverse proxy must send loam
#  11. with agents: loam issues the orchestrator's token into .env (LOAM_ORCHESTRATOR_TOKEN), which a run again keeps
#      while loam takes it (one revoked in Settings → Agents only --agents replaces), and the orchestrator starts with
#      it, checked to reach loam and the socket proxy; loam never gets the Docker socket (ADR 0004)
#  12. with agents asked for (--agents, or the question), in a terminal: asks whether they run on your Claude or your
#      ChatGPT subscription, and connects it. Claude: you paste the token `claude setup-token` prints, unseen, and
#      it goes into .env as CLAUDE_CODE_OAUTH_TOKEN, and loam restarts with it. ChatGPT: loam signs in itself (loam
#      openai-login: an address and a code for any browser). Again: it reconnects. Without a terminal it says how to later
#
# Usage: bash install.sh [--dir FOLDER] [--address ADDRESS] [--https internal|auto | --proxy PROXY]
#                        [--backups FOLDER] [--agents RUNTIMES] [--version VERSION] [--repo OWNER/NAME]
#   --dir       where loam's files go (default ~/loam): a new folder, or one of an earlier run; never / or your home.
#               Its name names loam's Docker project and data volume
#   --address   where you reach loam, which picks how it serves https: localhost (the default: this computer only, over
#               http); a name or address on your network or tailnet, e.g. loam.local, 192.168.1.20 or
#               loam.tail1234.ts.net (https with loam's own certificate authority); or a domain of yours whose DNS
#               points here, e.g. loam.example.org (https with Let's Encrypt). The last two publish ports 80 and 443.
#               With --proxy, the name your reverse proxy serves loam at. On an install that's there, it moves loam to
#               that address, and restarts it there; without --proxy, loam trusts no proxy of yours there
#   --https     internal or auto, in place of what the address picks: internal for a public name that Let's Encrypt
#               can't reach from the internet; auto for a public one the rules take for a tailnet's (*.ts.net).
#               Alone, on an install that serves https, it changes the mode for the address loam has
#   --proxy     with --address, behind a reverse proxy of yours that serves https for loam (Traefik, Caddy, nginx): where
#               it connects to loam from, as loam sees it, e.g. traefik.edge (its container's name, a dot, and the name
#               of the Docker network the two share). loam serves plain http on its port then, believes the forwarded
#               headers of that proxy only (LOAM_TRUSTED_PROXY), and publishes no ports 80 and 443. With Cloudflare
#               in front of that proxy (a Cloudflare Tunnel, or its proxied DNS), add ,cloudflare, as in
#               traefik.edge,cloudflare: loam then counts the visitor's address Cloudflare sends (CF-Connecting-IP),
#               and every request must come through Cloudflare. Without it loam never reads that header, which a
#               client could send with any address
#   --backups   where loam backs itself up every night, and update.sh before each update (default ~/loam-backups)
#   --agents    the runtimes to build the agent runner with, separated by commas: claude-code (on a Claude
#               subscription), codex and opencode (on a ChatGPT subscription), each downloaded from npm under its own
#               licence; or none (the default). Run this again with it to add agents later, to connect their
#               subscription again, or to switch their runs on again after you revoked the orchestrator's token in
#               Settings → Agents
#   --version   the release to install, e.g. 2026.11.0 (default: this script's own, else the newest)
#   --repo      the GitHub repository it comes from, OWNER/NAME (default: this script's own)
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

RELEASE="" # the release workflow writes its version here: the one this script installs, unless --version names another
RUNTIMES="claude-code codex opencode" # the agent runtimes, as scripts/lib.sh and runner/Dockerfile name them (tests/test_scripts.py)
# compose.override.yml as this writes it, for https: Caddy, in loam's container, serves it on these ports (LOAM_HTTPS)
PORTS='    ports: ["80:80", "443:443"] # Caddy, in loam'"'"'s container, serves https (LOAM_HTTPS)'
OURS="# loam's wiring on this host, written by install.sh. docker compose reads it by itself.
services:
  loam:
$PORTS"
# One-click updates' watcher (ADR 0070), which install.sh sets up and uninstall.sh removes (the same lines in both)
WATCH_MARK="# loam: one-click updates, from install.sh" # ends its line in your crontab, on Linux
WATCH_LABEL=loam.update # its LaunchAgent's, on macOS
WATCH_AGENT=$HOME/Library/LaunchAgents/$WATCH_LABEL.plist

dir=$HOME/loam address="" https="" proxy="" backups="" agents="" version=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --dir | --address | --https | --proxy | --backups | --agents | --version | --repo)
      [ -n "${2:-}" ] || fail "$1 needs a value (see $ME --help)"
      case $1 in
        --dir) dir=$2 ;;
        --address) address=$2 ;;
        --https) https=$2 ;;
        --proxy) proxy=$2 ;;
        --backups) backups=$2 ;;
        --agents) agents=$2 ;;
        --version) version=$2 ;;
        --repo) REPO=$2 ;;
      esac
      shift
      ;;
    *) fail "unknown argument: $1 (see $ME --help)" ;;
  esac
  shift
done
if [ -n "$proxy" ]; then
  [ -n "$address" ] || fail "--proxy goes with --address, the name your proxy serves loam at: e.g. --address loam.example.org --proxy traefik.edge"
  [ -z "$https" ] || fail "--proxy: your proxy serves https, and loam's own stays off, so --https doesn't go with it"
  [[ $proxy =~ ^[A-Za-z0-9]([A-Za-z0-9.:_-]*[A-Za-z0-9])?(,cloudflare)?$ && ${proxy%,cloudflare} != cloudflare ]] ||
    fail "--proxy takes where your proxy connects to loam from: a name like traefik.edge or an address like 172.18.0.5, and ,cloudflare after it with Cloudflare in front (traefik.edge,cloudflare); not '$proxy'"
fi

absolute() { # absolute <path>: from where you ran this, or from your home with ~/ (typed at a question, no shell expands
  # it); without the slashes it may end with
  local path
  case $1 in
    /*) path=$1 ;;
    \~) path=$HOME ;;
    \~/*) path=$HOME/${1#\~/} ;;
    *) path=$PWD/$1 ;;
  esac
  while [ "${path%/}" != "$path" ]; do path=${path%/}; done
  printf '%s' "$path"
}

at_least() { # at_least <version> <major> <minor>: e.g. 27.3.1 or v2.29.7-desktop.1 is that one or later
  local major minor
  IFS=.- read -r major minor _ <<<"${1#v}"
  [[ $major =~ ^[0-9]+$ && ${minor:-0} =~ ^[0-9]+$ ]] || return 1
  [ "$major" -gt "$2" ] || { [ "$major" -eq "$2" ] && [ "${minor:-0}" -ge "$3" ]; }
}

ask() { # ask <variable> <question> <default>: the flag's answer; else, in a terminal, yours (Enter: the default); else the default
  local answer=""
  [ -z "${!1}" ] || return 0
  if [ -t 0 ]; then read -r -p "$2 [$3]: " answer; fi
  printf -v "$1" '%s' "${answer:-$3}"
}

where_reached() { # where_reached <address> <port>: sets mode (LOAM_HTTPS) and url (LOAM_PUBLIC_URL), by ADR 0042's rules,
  # unless --https names the mode; behind --proxy, https is the proxy's and loam's own is off
  local host own
  host=${1#https://}
  host=$(printf '%s' "${host%/}" | tr '[:upper:]' '[:lower:]')
  case $host in
    localhost | 127.0.0.1)
      [ -z "$https" ] || fail "--https is for a name or an address: loam on localhost is plain http"
      [ -z "$proxy" ] || fail "--proxy is for the name your proxy serves loam at, not localhost"
      mode=off url=http://localhost:$2
      return 0
      ;;
  esac
  [[ $host =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] ||
    fail "'$1' isn't localhost, a name or an address like loam.example.org or 192.168.1.20 (no http://, no port, no path)"
  if [ -n "$proxy" ]; then
    mode=off url=https://$host
    return 0
  fi
  # An address, or a name on your own network, which Let's Encrypt can't check (as scripts/https.sh); a tailnet's
  # names are public, but reach only the tailnet: loam's own CA for both
  own=""
  if [[ $host =~ ^[0-9.]+$ || $host != *.* || $host =~ \.(local|localhost|lan|internal|home\.arpa)$ ]]; then own=1; fi
  case $https in
    "") if [ -n "$own" ] || [[ $host == *.ts.net ]]; then mode=internal; else mode=auto; fi ;;
    internal) mode=internal ;;
    auto) [ -z "$own" ] || fail "$host is an address, or a name on your own network, which Let's Encrypt can't check: --https auto needs a public domain"; mode=auto ;;
    *) fail "--https takes internal or auto, not '$https'" ;;
  esac
  url=https://$host
}

chosen_runtimes() { # chosen_runtimes <list>: sets chosen to the runtimes a comma-separated list names, in RUNTIMES' order,
  # space-separated; none names none
  local r
  chosen=""
  [ "$1" != none ] || return 0
  case $1 in *[!a-z,-]*) fail "--agents takes none, or one or more of ${RUNTIMES// /, } separated by commas (e.g. ${RUNTIMES// /,}), not '$1'" ;; esac
  for r in ${1//,/ }; do # letters, dashes and commas only, so nothing in it expands
    case " $RUNTIMES " in *" $r "*) ;; *) fail "--agents: '$r' is no runtime; the runtimes are ${RUNTIMES// /, }" ;; esac
  done
  for r in $RUNTIMES; do case ",$1," in *",$r,"*) chosen=${chosen:+$chosen }$r ;; esac; done
  [ -n "$chosen" ] || fail "--agents names no runtime; give none, or one or more of ${RUNTIMES// /, }"
}

port_of() { # port_of <compose.yml>: the port on 127.0.0.1 it publishes loam's 8484 on
  sed -n 's/.*"127\.0\.0\.1:\([0-9][0-9]*\):8484".*/\1/p' "$1" | sed -n 1p
}

in_use() { # in_use <port>: something on this computer answers on it
  # staff-engineer: a connect, not a bind, needs no tool beyond bash; it sees a program listening on 127.0.0.1 or on
  # every address, which is what would take the port from Docker, and misses one bound to another address only.
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}

subscribe() { # with agents asked for: connects the subscription they run on, Claude's or ChatGPT's, as scripts/claude-token.sh
  # and scripts/openai-login.sh do in a checkout. Asked in a terminal only; without one it says how, never waits
  local answer="" token="" again
  again="bash install.sh --agents $(runner_runtimes | tr ' ' ,)"
  if [ "$dir" != "$home/loam" ]; then again="$again --dir $(printf '%q' "$dir")"; fi
  if [ ! -t 0 ]; then
    echo "  No terminal to ask in, so no subscription is connected now. In a terminal, $again asks for it."
    return 0
  fi
  read -r -p "Which subscription do your agents run on: claude, chatgpt, or none for now? [none]: " answer || true
  case $(printf '%s' "$answer" | tr '[:upper:]' '[:lower:]') in
    "" | none)
      echo "  None connected now: $again asks again."
      ;;
    claude)
      echo "  On a computer with Claude Code, run: claude setup-token"
      echo "  It signs in to your Claude account in a browser, then prints a token that starts sk-ant-oat01-."
      read -r -s -p "Paste the token (it isn't shown): " token || true
      echo
      [[ $token =~ ^sk-ant-oat01-[A-Za-z0-9_-]{20,}$ ]] ||
        fail "that isn't a token from claude setup-token (sk-ant-oat01-…); nothing was stored. loam runs: $again asks again"
      env_set CLAUDE_CODE_OAUTH_TOKEN "$token"
      token=""
      unchanged=""
      echo "  .env holds it as CLAUDE_CODE_OAUTH_TOKEN; loam restarts to read it, and hands it to each Claude Code run."
      compose up -d || fail "loam didn't start again (error above). Run this again once that's fixed: the token is kept"
      wait_healthy || fail "loam isn't healthy; its log is above. Run this again once that's fixed: the token is kept"
      ;;
    chatgpt)
      docker exec -it "$CONTAINER" loam openai-login ||
        fail "the ChatGPT sign-in didn't complete (the reason is above); nothing was replaced. loam runs: $again asks again"
      docker exec "$CONTAINER" loam openai-login --check >/dev/null ||
        fail "loam says it signed in, but holds no ChatGPT login; docker logs loam says why"
      unchanged=""
      echo "  loam holds your ChatGPT login, renews it itself, and hands each OpenCode or Codex run an access token."
      ;;
    *) fail "answer claude, chatgpt or none. loam runs: $again asks again" ;; # never the answer: a token pasted here
  esac
}

trust_root() { # with https internal, in loam's folder: the root of loam's own certificate authority, Caddy's, to
  # loam-root.crt there, with its name and SHA-256 fingerprint, as scripts/https-trust.sh exports it in a checkout.
  # Caddy makes the root as it starts, beside loam: up to 30 s for one that's whole (missing, empty or cut short while
  # Caddy writes it, loam's Python can't read it), then this says so, and loam and the steps after this run on without it.
  local root="" waited=0 details="" name fingerprint read_root='import sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import NameOID
cert = x509.load_pem_x509_certificate(sys.stdin.buffer.read())
print(cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value)
print(cert.fingerprint(hashes.SHA256()).hex(":").upper())'
  until root=$(docker exec "$CONTAINER" cat /data/caddy/pki/authorities/local/root.crt 2>/dev/null) && [ -n "$root" ] &&
    details=$(printf '%s\n' "$root" | docker exec -i "$CONTAINER" python -c "$read_root" 2>/dev/null); do
    if [ "$waited" -ge 30 ]; then
      echo "  loam's certificate authority has no root it can read yet, after ${waited}s: Caddy makes it as it starts (docker logs loam says why it didn't). Run this again in a minute to export it."
      return 0
    fi
    sleep 2
    waited=$((waited + 2))
  done
  name=$(sed -n 1p <<<"$details") fingerprint=$(sed -n 2p <<<"$details")
  printf '%s\n' "$root" >.loam-new.loam-root.crt # beside it, then renamed, as put() writes: never half a root to trust
  chmod 644 .loam-new.loam-root.crt
  mv -f .loam-new.loam-root.crt loam-root.crt
  cat <<EOF
  $PWD/loam-root.crt: "$name"
  SHA-256 $fingerprint
  Before a phone or another computer opens loam (the setup link's QR code too), it trusts this root, once: copy
  loam-root.crt to it, and follow docs/INSTALL.md, "Trust loam's certificate authority", for an iPhone or iPad, Android
  or a Mac: https://github.com/$REPO/blob/${RELEASE:-$version}/docs/INSTALL.md#trust-loams-certificate-authority
  Where a device shows the root's SHA-256 fingerprint, it must be the one above.
  What you trust: this root may sign a certificate for any site, not only loam's. Its key is on loam's volume
  (/data/caddy), readable by loam's processes, so whoever runs code in loam, or gets a copy of that volume, could pass
  for any site on every device that trusts it. If your devices are on a tailnet, Tailscale Serve needs no root of your
  own (docs/INSTALL.md, HTTPS).
EOF
}

watch() { # one-click updates (ADR 0070): $dir/update.sh --request every 5 minutes, which holds all the logic. The
  # watcher only runs it, with an environment of its own: docker's folder first on PATH (Docker Desktop's credential
  # helper sits beside docker), the Docker host this runs with, or else its context, and HOME. Its output goes nowhere,
  # as update.sh writes update.log. It never stops the install: where it can't be set up, it says why, and About shows
  # the command to update with instead
  local off="  One-click updates stay off, and Settings → About shows the command to update with instead:" os docker_dir
  local path target value tab kept new line script home entry plist old uid loaded pid fresh
  os=$(uname -s)
  case $os in
    Linux) case $(uname -r) in *[Mm]icrosoft*) os=WSL ;; esac ;;
    Darwin) ;;
  esac
  case $os in
    Linux | Darwin) ;;
    *) echo "  One-click updates: not on $os; Settings → About shows the command to update with." && return 0 ;;
  esac
  if [ ! -x /bin/bash ]; then
    echo "$off this computer has no /bin/bash, which would run update.sh every 5 minutes."
    return 0
  fi
  docker_dir=$(absolute "$(command -v docker)")
  path=${docker_dir%/*}:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
  if [ -n "${DOCKER_HOST:-}" ]; then
    target=DOCKER_HOST value=$DOCKER_HOST
  else
    target=DOCKER_CONTEXT value=$(docker context show 2>/dev/null) || value=""
  fi
  if [[ $dir$path$HOME$value == *[[:cntrl:]]* ]]; then
    echo "$off the folder, docker's, your home or $target has a line break or another control character in it."
    return 0
  fi
  if [ "$os" = Linux ]; then
    if ! command -v crontab >/dev/null; then
      echo "$off this computer has no cron, which would run update.sh every 5 minutes. Install it (on Debian or Ubuntu: sudo apt install cron), then run this again."
      return 0
    fi
    if ! tab=$(crontab -l 2>"$stage/crontab.err"); then # with no crontab yet it fails, and that's no error
      LC_ALL=C grep -qiE 'no crontab|no such file' "$stage/crontab.err" || {
        echo "$off crontab -l failed, so your crontab is left as it is: $(head -c 300 "$stage/crontab.err")"
        return 0
      }
      tab=""
    fi
    # Quoted for the sh cron runs it with; cron reads a % as a line break, but \%
    line="*/5 * * * * PATH=$(printf %q "$path")${value:+ $target=$(printf %q "$value")} HOME=$(printf %q "$HOME") /bin/bash $(printf %q "$dir/update.sh") --request >/dev/null 2>&1 $WATCH_MARK"
    # printf %q quotes a byte it can't print in this locale (any but ASCII with LC_ALL=C) as $'…', which is bash's:
    # cron's sh (dash) reads it as it is, a path that isn't there
    if [[ $line == *"\$'"* ]]; then
      echo "$off the folder, docker's, your home or $target has characters cron's sh can't take."
      return 0
    fi
    line=$(printf '%s' "$line" | sed 's/%/\\%/g')
    # Your other lines, byte for byte (LC_ALL=C: a line that isn't UTF-8 is no binary file to grep); grep's 1 is none
    # left, anything else an error, which leaves the crontab as it is
    kept=""
    if [ -n "$tab" ]; then
      kept=$(printf '%s\n' "$tab" | { LC_ALL=C grep -vF -- "$WATCH_MARK" || [ $? = 1 ]; }) ||
        { echo "$off couldn't read your crontab's lines, so it's left as it is." && return 0; }
    fi
    new=$(printf '%s\n' ${kept:+"$kept"} "$line")
    if [ "$new" != "$tab" ]; then
      printf '%s\n' "$new" | crontab - || { echo "$off crontab didn't take its line (error above)." && return 0; }
      unchanged=""
    fi
    echo "  One-click updates: on. A line in your crontab runs $dir/update.sh --request every 5 minutes, which updates"
    echo "  loam only after a click on Update in Settings → About, and writes $dir/update.log."
    return 0
  fi
  # The values as XML's text: & < and > escaped
  escaped() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
  script=$(escaped "$dir/update.sh") path=$(escaped "$path") home=$(escaped "$HOME") entry=""
  if [ -n "$value" ]; then entry=$'\n'"    <key>$target</key><string>$(escaped "$value")</string>"; fi
  plist=$(
    cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$WATCH_LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$script</string><string>--request</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$path</string>$entry
    <key>HOME</key><string>$home</string>
  </dict>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>/dev/null</string>
</dict>
</plist>
EOF
  )
  old=$(cat "$WATCH_AGENT" 2>/dev/null) || old=""
  uid=$(id -u)
  loaded=""
  if launchctl print "gui/$uid/$WATCH_LABEL" >/dev/null 2>&1; then loaded=1; fi
  if [ "$plist" != "$old" ] || [ -z "$loaded" ]; then # the same one, loaded, stays as it is
    # A bootout ends the agent's run: one that's updating loam would stop half-way, its rollback too. While update.sh's
    # lock is held by a process that's there, the agent loaded stays as it is
    pid=$(cat "$dir/.loam-lock/pid" 2>/dev/null) || pid=""
    if [ -n "$loaded" ] && [[ $pid =~ ^[0-9]+$ ]] && { kill -0 "$pid" 2>/dev/null || ps -p "$pid" >/dev/null 2>&1; }; then
      echo "  One-click updates: an update runs now (process $pid; its log is $dir/update.log), so its LaunchAgent stays"
      echo "  as it is. Run this again once it's done."
      return 0
    fi
    if [ "$plist" != "$old" ]; then # beside it (mode 644: launchd refuses one others can write), then moved in its place
      fresh=""
      if ! { mkdir -p "${WATCH_AGENT%/*}" && fresh=$(mktemp "${WATCH_AGENT%/*}/.$WATCH_LABEL.XXXXXX") && chmod 644 "$fresh" &&
        printf '%s\n' "$plist" >"$fresh" && mv -f "$fresh" "$WATCH_AGENT"; }; then
        if [ -n "$fresh" ]; then rm -f "$fresh"; fi
        echo "$off $WATCH_AGENT couldn't be written (error above)."
        return 0
      fi
      unchanged=""
    fi
    launchctl bootout "gui/$uid/$WATCH_LABEL" >/dev/null 2>&1 || true # fails when none is loaded
    if ! launchctl bootstrap "gui/$uid" "$WATCH_AGENT"; then
      echo "$off launchctl couldn't load $WATCH_AGENT (error above). Over ssh, with nobody logged in at the Mac's screen, it can't: it loads at your next login there, or run this again in a terminal on the Mac. Or bash is switched off under System Settings → General → Login Items, Allow in the Background: switch it on, then run this again."
      return 0
    fi
    unchanged=""
  fi
  echo "  One-click updates: on. A LaunchAgent ($WATCH_AGENT) runs $dir/update.sh --request every 5 minutes, which"
  echo "  updates loam only after a click on Update in Settings → About, and writes $dir/update.log."
}

need_repo
dir=$(absolute "$dir")
home=$(absolute "$HOME")
case $dir in "" | "$home") fail "--dir: loam's files go into a folder of their own, not ${dir:-/}. Nothing was changed" ;; esac
existing="" # an install is there: its .env, which this never changes
if [ -f "$dir/.env" ]; then
  existing=1
  cd "$dir"
  project=$(env_get COMPOSE_PROJECT_NAME) || project=$(basename "$dir" | tr '[:upper:]' '[:lower:]')
else
  # Compose's project, written to .env, so that loam keeps its data volume (<project>_loam_data) if the folder moves
  project=$(basename "$dir" | tr '[:upper:]' '[:lower:]')
  [[ $project =~ ^[a-z0-9][a-z0-9_-]*$ ]] ||
    fail "--dir: the folder's name, $(basename "$dir"), names loam's Docker project, so it takes letters, digits, - and _ only. Nothing was changed"
fi

step "1. Docker, Compose, curl and openssl"
need docker curl openssl tar "${SUMS[0]}"
engine=$(docker version -f '{{.Server.Version}}' 2>/dev/null) ||
  fail "Docker doesn't answer: start it (Docker Desktop, or the docker service), then run this again"
compose_version=$(docker compose version --short 2>/dev/null) ||
  fail "Docker Compose isn't there: loam needs Docker's compose plugin, 2.24 or later"
at_least "$compose_version" 2 24 || fail "Docker Compose is $compose_version; loam needs 2.24 or later"
echo "  Docker Engine $engine, Compose ${compose_version#v}."

step "2. The release"
if [ -n "$existing" ]; then
  installed=$(env_get LOAM_VERSION) || fail "$dir/.env has no LOAM_VERSION: it isn't install.sh's. Nothing was changed"
  [ -z "$version" ] || [ "$version" = "$installed" ] ||
    fail "loam $installed is installed in $dir; $dir/update.sh --version $version moves it to $version. Nothing was changed"
  if [ -n "$RELEASE" ] && [ "$RELEASE" != "$installed" ] && [ -z "$version" ]; then
    echo "  This is install.sh of loam $RELEASE; $dir/update.sh --version $RELEASE moves the install to it."
  fi
  version=$installed
  echo "  loam $version is installed in $dir; this keeps it as it is."
else
  version=${version:-$RELEASE}
  if [ -z "$version" ]; then
    latest
    version=$LATEST
  fi
  [[ $version =~ $VERSION_RE ]] || fail "'$version' isn't a release of loam, which are named like 2026.11.0"
  echo "  loam $version, from github.com/$REPO."
fi
stage=$(mktemp -d)
tmp="" # .env as it's written, beside it
# shellcheck disable=SC2317 # the EXIT trap calls it
cleanup() { rm -rf "$stage" ${tmp:+"$tmp"}; }
fetched=""
for asset in compose.yml update.sh uninstall.sh reset-totp.sh reset-password.sh unlock.sh runner.tar.gz; do
  # A new install gets them all, in place of anything an earlier run left; an install that's there only what it lacks
  case $asset in runner.tar.gz) have=$dir/runner/Dockerfile ;; *) have=$dir/$asset ;; esac
  if [ -n "$existing" ] && [ -e "$have" ]; then continue; fi
  if [ -z "$fetched" ]; then signed "$version" "$stage"; fi # before the first download is used
  fetch "$version" "$asset" "$stage/$asset"
  summed "$stage" "$asset"
  fetched="$fetched $asset"
done
if [ -e "$stage/runner.tar.gz" ]; then
  tar -xzf "$stage/runner.tar.gz" -C "$stage"
  [ -f "$stage/runner/Dockerfile" ] || fail "runner.tar.gz of loam $version holds no runner/Dockerfile"
fi
if [ -n "$fetched" ]; then echo "  Downloaded:$fetched."; fi
compose_file=$stage/compose.yml
if [ -n "$existing" ] && [ -e compose.yml ]; then compose_file=$dir/compose.yml; fi
image=$(image_of "$compose_file")
port=$(port_of "$compose_file")
if [ -z "$image" ] || [ -z "$port" ]; then fail "$compose_file names no image of loam's, or no port for it; is it loam's?"; fi

step "3. Your answers"
build="" # the runtimes to build the runner with now
chosen="" # the runtimes --agents, or the question, names: agents asked for, whose subscription this connects
back="" # with moved, the command that moves loam back
moved="" was_mode=off was_proxy="" # set when --address or --https moves an install that's there; the mode and proxy it had
if [ -n "$existing" ]; then
  kept_backups=$(env_get LOAM_BACKUP_DIR) || kept_backups=""
  if [ -n "$backups" ] && [ "$(absolute "$backups")" != "$kept_backups" ]; then
    fail "$dir/.env has LOAM_BACKUP_DIR '$kept_backups', not '$(absolute "$backups")', and install.sh doesn't move an install's backups. Nothing was changed"
  fi
  was_url=$(env_get LOAM_PUBLIC_URL) || was_url=http://localhost:$port
  was_mode=$(env_get LOAM_HTTPS) || was_mode=off
  was_proxy=$(env_get LOAM_TRUSTED_PROXY) || was_proxy=""
  url=$was_url mode=$was_mode
  if [ -n "$https" ] && [ -z "$address" ]; then # the mode alone: for the name loam serves now
    [ "$was_mode" != off ] ||
      fail "--https takes --address with it here: loam is reached at $was_url, without https of its own. Nothing was changed"
    address=$was_url
  fi
  if [ -n "$address" ]; then where_reached "$address" "$port"; else proxy=$was_proxy; fi # an address comes with its proxy, or none
  if [ "$url" != "$was_url" ] || [ "$mode" != "$was_mode" ] || [ "$proxy" != "$was_proxy" ]; then
    if [ "$mode" != off ] && [ -n "$was_proxy" ]; then # as scripts/https.sh
      fail "loam is behind a reverse proxy of yours (LOAM_TRUSTED_PROXY in $dir/.env): that proxy serves https, and loam's own stays off. Give its address with --proxy; or, for loam's own https: delete $dir/compose.override.yml (your proxy's wiring), run this with --address localhost, then with the address you want. Nothing was changed"
    fi
    moved=1
    # The command that moves it back, should loam not start at the new address: the address, mode and proxy it has now.
    # staff-engineer: a LOAM_PUBLIC_URL with off that isn't localhost's and has no LOAM_TRUSTED_PROXY (Tailscale
    # Serve's, set by hand) is beyond install.sh, which goes back to localhost then; that .env line, put back by hand,
    # is the rest of the way.
    back="bash install.sh"
    if [ "$dir" != "$home/loam" ]; then back="$back --dir $(printf '%q' "$dir")"; fi
    if [ -n "$was_proxy" ]; then
      back="$back --address $(printf '%q' "${was_url#https://}") --proxy $(printf '%q' "$was_proxy")"
    elif [ "$was_mode" = off ]; then
      back="$back --address localhost"
    else
      back="$back --address ${was_url#https://} --https $was_mode"
    fi
  fi
  built=$(runner_runtimes)
  if [ -n "$agents" ]; then
    chosen_runtimes "$agents"
    if [ -z "$chosen" ] && [ -n "$built" ]; then
      fail "agents are set up here (the runner has ${built// /, }); install.sh doesn't remove them. Nothing was changed"
    fi
    [ "$chosen" = "$built" ] || build=$chosen
  fi
  if [ -n "$moved" ]; then
    echo "  loam moves from $was_url (https: $was_mode${was_proxy:+, through your proxy $was_proxy}) to $url (https: $mode${proxy:+, through your proxy $proxy}); backups go to ${kept_backups:-nowhere}."
  else
    echo "  Kept from $dir/.env: loam is reached at $url${proxy:+, through your proxy $proxy}; backups go to ${kept_backups:-nowhere}."
  fi
  echo "  Agents: ${built:-none}${build:+; the runner is built anew with ${build// /, }}."
else
  if [ -t 0 ] && [ -z "$address" ]; then
    echo "  Behind a reverse proxy of yours, which serves https for loam? Then stop here (Ctrl-C; nothing is written yet), and run this with --address and --proxy: bash install.sh --help says how."
  fi
  ask address "Where will you reach loam: localhost (this computer only), a name on your network (e.g. loam.local) or a domain of yours (e.g. loam.example.org)?" localhost
  ask backups "The folder for backups" "$HOME/loam-backups"
  ask agents "Agents: which runtimes, separated by commas (${RUNTIMES// /, }), or none" none
  where_reached "$address" "$port"
  backups=$(absolute "$backups")
  case $backups in *\'* | *$'\n'* | *:*) fail "the backup folder's name can't hold a ', a : (compose mounts it into loam by it) or a line break" ;; esac
  chosen_runtimes "$agents"
  build=$chosen
  echo "  loam is reached at $url (https: $mode${proxy:+, through your proxy $proxy}); backups go to $backups; agents: ${chosen:-none}."
fi

step "4. The folder, Docker and the ports"
if [ -z "$existing" ]; then
  if [ -d "$dir" ]; then # a new install writes its files anew: only into a folder of loam's own
    for f in "$dir"/* "$dir"/.[!.]*; do
      if [ ! -e "$f" ] || [ "$f" = "$backups" ]; then continue; fi # the backups an earlier install kept there may stay
      case ${f##*/} in
        compose.yml | compose.override.yml | update.sh | uninstall.sh | reset-totp.sh | reset-password.sh | unlock.sh | runner | loam-root.crt | update.log | .loam-lock | .loam-failed | .loam-env.* | .loam-update.* | .loam-new.*) ;; # an earlier run's
        *) fail "$dir holds ${f##*/}, which isn't loam's: install into a folder of its own (--dir). Nothing was changed" ;;
      esac
    done
    if [ -f "$dir/compose.yml" ] && [ -z "$(image_of "$dir/compose.yml")" ]; then
      fail "$dir/compose.yml isn't loam's: install into a folder of its own (--dir). Nothing was changed"
    fi
  fi
  if [ "$(state)" != missing ]; then # its name is taken: compose would stop at it, half-way
    fail "there's a container called $CONTAINER already: another loam on this computer, or one left by an install whose folder is gone. The uninstall.sh beside that loam removes it. Nothing was changed"
  fi
  if docker volume inspect "${project}_loam_data" >/dev/null 2>&1; then # its data, without the key it was made with
    fail "the Docker volume ${project}_loam_data holds loam's data from an earlier install here, which needs that install's .env (its LOAM_TOTP_KEY): put that .env back in $dir and run this again. To start anew without that data, delete the volume first (docker volume rm ${project}_loam_data). Nothing was changed"
  fi
  echo "  $dir is loam's own, and no other loam is in the way."
fi
ports=$port
if [ "$mode" != off ]; then ports="$ports 80 443"; fi
if [ "$(state)" = running ]; then # its ports are its own; but 80 and 443 when it moves to https
  if [ "$mode" != off ] && [ "$was_mode" = off ]; then ports="80 443"; else ports=""; fi
fi
publishes() { # publishes <port>: compose.override.yml publishes it as itself, quoted or not, not commented out
  grep -Eqs "^[^#]*[^0-9#]$1:$1([^0-9]|\$)" compose.override.yml
}
if [ -n "$moved" ] && [ "$mode" != off ] && [ -e compose.override.yml ] && { ! publishes 80 || ! publishes 443; }; then
  fail "$dir/compose.override.yml is yours: add Caddy's ports to it, under services: loam:, the line
$PORTS
Then run this again. Nothing was changed"
fi
if [ -z "$ports" ]; then
  echo "  loam runs: its ports are its own."
else
  for p in $ports; do
    ! in_use "$p" || fail "port $p on this computer is in use by another program, and loam needs it. Stop that program, then run this again. Nothing was changed"
  done
  echo "  Ports ${ports// /, } are free."
fi
if [ -n "$build" ]; then
  at_least "$engine" 26 0 ||
    fail "agents need Docker Engine 26 or later, and this is $engine: an older one lets an agent's container resolve outside names on its internal network, so it could leak data through DNS lookups. Update Docker, or install without agents (--agents none). Nothing was changed"
  echo "  Docker Engine $engine: agents' networks stay shut."
fi

step "5. loam's image"
# As compose.yml names it, with .env's LOAM_VERSION: by the digest, which Docker pulls whatever the tag points at now. A
# downloaded compose.yml (checked above) must pin one; an install's own from 2026.12.0 names it by tag, as compose would
# pull it anyway, and update.sh moves that install to a release that pins it
digest=$(digest_of "$compose_file")
if [ -z "$digest" ] && [ "$compose_file" = "$stage/compose.yml" ]; then
  fail "loam $version's compose.yml doesn't pin loam's image by its digest. Nothing was changed"
fi
pull=$image:$version${digest:+@$digest}
if [ -n "$existing" ] && docker image inspect "$pull" >/dev/null 2>&1; then
  echo "  $image:$version is here."
else
  docker pull "$pull" || fail "couldn't pull $pull (error above). Nothing was changed"
fi

step "6. The files in $dir"
mkdir -p "$dir"
cd "$dir"
wrote=""
put() { # put <file> <mode>: the download, in place of what an earlier run left, unless an install is here and has it
  if [ -n "$existing" ] && [ -e "$1" ]; then
    echo "  $1: kept"
    return 0
  fi
  cp "$stage/$1" ".loam-new.$1"
  chmod "$2" ".loam-new.$1"
  mv -f ".loam-new.$1" "$1"
  wrote=1
  echo "  $1: written"
}
put compose.yml 644
put update.sh 755
put uninstall.sh 755
put reset-totp.sh 755
put reset-password.sh 755
put unlock.sh 755
if [ -n "$existing" ] && [ -e runner/Dockerfile ]; then
  echo "  runner/: kept"
else
  rm -rf runner
  mv "$stage/runner" runner
  wrote=1
  echo "  runner/: written"
fi
if [ "$mode" != off ] && [ ! -e compose.override.yml ]; then
  printf '%s\n' "$OURS" >compose.override.yml
  wrote=1
  echo "  compose.override.yml: written, publishing ports 80 and 443"
elif [ "$mode" = off ] && [ "$was_mode" != off ] && [ -e compose.override.yml ]; then # moved off https
  if [ "$(cat compose.override.yml)" = "$OURS" ]; then
    rm compose.override.yml
    wrote=1
    echo "  compose.override.yml: removed, as it only published ports 80 and 443"
  else
    echo "  compose.override.yml: yours, kept as it is; if it publishes ports 80 and 443, nothing answers there now"
  fi
fi
if [ -n "$moved" ]; then
  env_set LOAM_HTTPS "$mode" # stopped between the two, the same command again finishes the move
  env_set LOAM_PUBLIC_URL "$url"
  said="LOAM_PUBLIC_URL is $url and LOAM_HTTPS $mode"
  if [ "$proxy" != "$was_proxy" ]; then
    env_set LOAM_TRUSTED_PROXY "$proxy" # empty: loam believes no proxy's headers
    said="LOAM_PUBLIC_URL is $url, LOAM_HTTPS $mode and LOAM_TRUSTED_PROXY ${proxy:-empty}"
  fi
  wrote=1
  echo "  .env: $said now; the rest is kept as it is"
elif [ -n "$existing" ]; then
  echo "  .env: kept as it is"
else
  key=$(openssl rand -base64 32 | tr '+/' '-_') # a Fernet key: 32 random bytes, urlsafe base64
  [ ${#key} = 44 ] || fail "openssl made no key (error above). Nothing was written to .env"
  tmp=$(mktemp .loam-env.XXXXXX)
  chmod 600 "$tmp"
  {
    echo "# loam's settings and its key, written once by install.sh; update.sh moves LOAM_VERSION. It holds LOAM_TOTP_KEY"
    echo "# in plain text: readable only by you (mode 600). Back it up somewhere safe, as no backup of loam's data holds it,"
    echo "# and without it your authenticator codes and the logins loam holds stop working."
    echo "LOAM_VERSION='$version'"
    echo "LOAM_TOTP_KEY='$key'"
    echo "LOAM_PUBLIC_URL='$url'"
    echo "LOAM_HTTPS='$mode'"
    if [ -n "$proxy" ]; then echo "LOAM_TRUSTED_PROXY='$proxy'"; fi
    echo "LOAM_BACKUP_DIR='$backups'"
    echo "# Compose's project, and so the name of loam's data volume (${project}_loam_data), whatever this folder is called"
    echo "COMPOSE_PROJECT_NAME='$project'"
  } >"$tmp"
  # A link fails where .env is there: one that appeared while this ran is never replaced
  if ! ln "$tmp" .env 2>/dev/null; then
    [ ! -e .env ] || fail "$dir/.env appeared while this ran; it's kept as it is, and loam wasn't started"
    fail "$dir's file system has no hard links, which install.sh writes .env with (so that it never replaces one): install into a folder on another disk (--dir)"
  fi
  rm -f "$tmp"
  tmp=""
  wrote=1
  echo "  .env: written (mode 600), with a new LOAM_TOTP_KEY. Back it up somewhere safe."
fi

# loam backs itself up into that folder every night: it's there before loam starts, or Docker makes it, as root on
# Linux. Made here, loam's container can write to it too, whose user (10001) isn't yours on Linux; one there stays as it is
backups=${backups:-${kept_backups:-}}
if [ -n "$backups" ] && [ ! -e "$backups" ]; then
  mkdir -p "$backups"
  chmod 1777 "$backups"
  echo "  $backups: made, for loam's backups"
fi

if [ -n "$build" ]; then
  step "7. The agent runner, with ${build// /, }"
  docker build --build-arg "RUNTIMES=$build" -t "$RUNNER_IMAGE" runner ||
    fail "the agent runner didn't build (error above); loam wasn't started. Run this again with --agents to retry"
  [ "$(runner_runtimes)" = "$build" ] || fail "$RUNNER_IMAGE says it has '$(runner_runtimes)', not '$build' (its label loam.runtimes)"
fi

step "8. Start loam"
if [ -z "$wrote$build" ] && [ "$(state)" = running ] && [ "$(health)" = healthy ]; then
  unchanged=1
  echo "  loam runs and is healthy."
else
  unchanged=""
  again="Run this again once that's fixed: what's written is kept"
  if [ -n "$moved" ]; then again="$again; or go back to $was_url with: $back"; fi
  compose up -d || fail "loam didn't start (error above). $again"
  wait_healthy || fail "loam isn't healthy; its log is above. $again"
fi
if [ -n "$existing" ]; then # loam's first start fixed the domain of its events' UIDs (loam/instance.py): one a move left behind
  domain=$(docker exec "$CONTAINER" python -c 'import sys
import sqlite3
from urllib.parse import urlsplit
from loam import instance
domain = instance.uid_domain(sqlite3.connect("file:/data/loam.db?mode=ro", uri=True))
if domain != urlsplit(sys.argv[1]).hostname:
    print(domain)' "$url" 2>/dev/null) || domain=""
  if [ -n "$domain" ]; then
    echo "  Note: the events loam makes in your calendars have UIDs that end in @$domain, fixed at loam's first start: its"
    echo "  address now doesn't change that, ever. It matters only if another loam that first started at $domain too writes to"
    echo "  your calendars: agents couldn't tell its events from this one's."
  fi
fi

step "9. One-click updates" # before the steps that may stop this, which mustn't keep it off
watch

echo
# A fresh link each run (ADR 0050), in place of any before it; with an account, it says to log in instead. A
# release from before it (--version) has no such command: its one-time setup token is in its log
if docker exec "$CONTAINER" loam setup-link --help >/dev/null 2>&1; then
  docker exec "$CONTAINER" loam setup-link || fail "loam runs, but made no setup link (error above). Run this again for one"
else
  echo "loam $version prints its one-time setup token to its log: in $dir, run \`docker compose logs loam\`, and paste the"
  echo "token after \"Setup token:\" at $url (no token there: the account exists, so log in)."
fi
if [ "$mode" = internal ]; then # after the link, which it's for: a device that opens it meets loam's certificate first
  step "10. loam's certificate authority, for your devices"
  trust_root
elif [ -n "$proxy" ]; then # after the link, which works once your proxy passes it on
  step "10. Your reverse proxy"
  if [ "$proxy" != "${proxy%,cloudflare}" ]; then
    cloudflare="- Cloudflare sits in front of your proxy (,cloudflare): loam counts the visitor's address Cloudflare sends
    (CF-Connecting-IP). Every request must come through Cloudflare: one that reaches your proxy another way can send
    any address in that header"
  else
    rerun="bash install.sh"
    if [ "$dir" != "$home/loam" ]; then rerun="$rerun --dir $(printf '%q' "$dir")"; fi
    cloudflare="- Cloudflare in front of your proxy (a Cloudflare Tunnel, or its proxied DNS)? Then loam would count
    Cloudflare's address for every visitor. Have it read the visitor's address Cloudflare sends with:
      $rerun --address ${url#https://} --proxy $proxy,cloudflare"
  fi
  cat <<EOF
  loam serves plain http on its port 8484, and the link above works once your proxy passes ${url#https://} on to it:
  - your proxy ends https for ${url#https://}, and reaches loam at http://loam:8484 on a Docker network the two share
    (in $dir/compose.override.yml), or wherever it reaches loam's port 8484
  - loam sees it connect from ${proxy%,cloudflare} (LOAM_TRUSTED_PROXY in .env), and believes forwarded headers from there only
  - it sends loam the Host the browser asked for (${url#https://}), X-Forwarded-Proto: https, and the browser's address
    added to X-Forwarded-For. Traefik and Caddy do so by themselves; nginx needs proxy_set_header for each
  $cloudflare
  docs/INSTALL.md, "Behind your own reverse proxy", has the wiring for Traefik:
  https://github.com/$REPO/blob/${RELEASE:-$version}/docs/INSTALL.md#behind-your-own-reverse-proxy
EOF
fi
if [ -n "$(runner_runtimes)" ]; then # after the link, which a failure here mustn't hide: loam runs without it
  step "11. The orchestrator, which starts the agents' runs"
  had=$(env_get LOAM_ORCHESTRATOR_TOKEN) || had=""
  if [ "$(docker inspect -f '{{.State.Running}}' "$ORCHESTRATOR" 2>/dev/null)" != true ]; then unchanged=""; fi
  if [ -n "$agents" ]; then orchestrator_up renew; else orchestrator_up; fi # --agents: switched on, even if revoked
  if [ "$(env_get LOAM_ORCHESTRATOR_TOKEN)" != "$had" ]; then unchanged=""; fi # issued, or replaced
fi
if [ -n "$chosen" ]; then # agents asked for: their subscription, once the orchestrator runs
  step "12. Your agents' subscription"
  subscribe
fi
echo "Back up $dir/.env somewhere safe: it holds LOAM_TOTP_KEY, which no backup of loam's data has."
echo "Update: $dir/update.sh (it backs up first). Remove: $dir/uninstall.sh (your data stays)."
built=$(runner_runtimes)
if [ -n "$built" ]; then
  echo "Agents: the runner has ${built// /, }, and the orchestrator starts their runs. Settings → General → Setup → Agents goes on from there."
fi
if [ -n "$unchanged" ]; then
  ok "nothing changed: loam $version runs at $url, installed in $dir"
else
  ok "loam $version runs at $url, installed in $dir"
fi
