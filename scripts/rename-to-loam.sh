#!/usr/bin/env bash
# Move this host's instance from its names before the rename (titan) to loam's (docs/OPERATIONS.md B6), once. It pulls main,
# checks everything, and changes nothing if a check fails. Then, while titan keeps running:
#   1. backs up the database to $LOAM_BACKUP_DIR (else ~/loam-backups), checked;
#   2. copies the secrets of Infisical's /Titan, /Titan/integrations and /Titan/agents into /loam, /loam/integrations
#      and /loam/agents, TITAN_ names as LOAM_, the others as they are (the /Titan folders stay as they are), and checks
#      that loam's identity (D1) reads /loam/integrations; renames .env's TITAN_ lines to LOAM_ (the file before kept
#      as .env.before-loam); and sets LOAM_HONCHO_WORKSPACE to titan where agents keep memories in Honcho;
#   3. rewrites in compose.override.yml the names compose.yml and the scripts gave (the file before kept as
#      compose.override.yml.before-loam), once you said yes to the lines it names;
#   4. builds loam's image, starts its code on a copy of the backup, and checks loam keeps titan's networks and timezone.
# Only then:
#   5. stops the old containers (titan, titan-orchestrator, the runner side) and keeps them, stopped, with their
#      networks; copies the old volume into loam's, checked file by file, titan.db becoming loam.db (the old volume is
#      only read);
#   6. deploys loam (scripts/deploy.sh), sets up the runner side and switches the orchestrator on again where the old
#      ones ran, and checks loam runs on the new volume;
#   7. last, writes .moved-to-loam: the move finished.
# Its last lines name the one command back to titan, and the one that removes what's left of titan once you're sure.
# A failure once titan is stopped prints the way back. Stopped before that, run it again. Run after a move that
# finished, it changes nothing.
#
# Usage: scripts/rename-to-loam.sh [--yes]
#   --yes   rewrite compose.override.yml's lines without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need git docker sqlite3 perl

OLD=titan
OLD_ROOT=/Titan # Infisical's folder before the rename (loam's: SECRET_ROOT)
OLD_CONTAINERS=(titan-docker-proxy titan-egress titan-egress-openai titan titan-orchestrator) # in the order they start
OLD_NETWORKS=(titan-runners titan-runners-openai titan-outbound titan-docker titan-orchestrator)
OLD_RUNNER_IMAGE=titan-agent-runner:local
NEW_CONTAINERS=(loam-orchestrator loam loam-docker-proxy loam-egress loam-egress-openai)
OVERRIDES=(compose.override.yml compose.override.yaml docker-compose.override.yml docker-compose.override.yaml)
CANDIDATE=loam:candidate # as scripts/deploy.sh names the image it checks; its next build replaces it

# The volume's part, in a throwaway container of the old image (python, as root, no network): `has PATH` whether it's
# there, `check SRC` that the disk has room for a copy, `backup DB [stopped]` a consistent copy of the database to
# stdout (SQLite's backup API; see backup_db for where it runs), `move SRC DST` the copy. A move empties DST
# (what a move that stopped partway left), copies every file with its mode and owner, compares the two trees (each
# file's sha256, mode and owner), and renames titan.db (and its -wal, -shm) to loam.db last.
VOLUME_CODE='
import hashlib, os, shutil, sqlite3, sys, tempfile
from contextlib import closing
mode, args = sys.argv[1], sys.argv[2:]
def entries(root):  # every path under root, relative, folders before what they hold
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        for name in dirs + sorted(files):
            yield os.path.relpath(os.path.join(folder, name), root)
def manifest(root):
    out = {}
    for rel in entries(root):
        path = os.path.join(root, rel)
        st = os.lstat(path)
        if os.path.islink(path):
            what = "link " + os.readlink(path)
        elif os.path.isdir(path):
            what = "folder"
        else:
            with open(path, "rb") as f:
                what = hashlib.file_digest(f, "sha256").hexdigest()
        out[rel] = (st.st_mode, st.st_uid, st.st_gid, what)
    return out
if mode == "has":
    sys.exit(0 if os.path.exists(args[0]) else 1)
if mode == "check":
    used = sum(os.lstat(os.path.join(args[0], rel)).st_size for rel in entries(args[0]))
    free = shutil.disk_usage(args[0]).free
    print(f"{used // 2**20} MB to copy, {free // 2**20} MB free")
    sys.exit(0 if free > used + 200 * 2**20 else 3)
if mode == "backup":
    # In the container that owns it, running: SQLite opens it read-only, with its locks (the container may write it
    # meanwhile). Its owner stopped (nothing writes it), on a read-only mount: a -wal (the owner was killed) is read
    # with it; without one, the file as it is, as a read-only open would make a -shm, which the mount refuses
    stopped = args[1:] == ["stopped"]
    how = "immutable=1" if stopped and not os.path.exists(args[0] + "-wal") else "mode=ro"
    with tempfile.TemporaryDirectory() as folder:
        with closing(sqlite3.connect(f"file:{args[0]}?{how}", uri=True)) as live, closing(sqlite3.connect(f"{folder}/copy.db")) as copy:
            live.backup(copy)
        with open(f"{folder}/copy.db", "rb") as copy:
            shutil.copyfileobj(copy, sys.stdout.buffer)
    sys.exit(0)
src, dst = args
for name in os.listdir(dst):  # a move that stopped partway
    path = os.path.join(dst, name)
    shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)
folders = [""]
for rel in entries(src):
    a, b = os.path.join(src, rel), os.path.join(dst, rel)
    if os.path.islink(a):
        os.symlink(os.readlink(a), b)
    elif os.path.isdir(a):
        os.mkdir(b)
        folders.append(rel)
    else:
        shutil.copy2(a, b)
    st = os.lstat(a)
    os.chown(b, st.st_uid, st.st_gid, follow_symlinks=False)
for rel in reversed(folders):  # last: a folder without write access is filled first
    st = os.lstat(os.path.join(src, rel))
    os.chown(os.path.join(dst, rel), st.st_uid, st.st_gid)
    os.chmod(os.path.join(dst, rel), st.st_mode & 0o7777)
before, after = manifest(src), manifest(dst)
if before != after:
    sys.exit(f"the copy differs from the old volume in {len(set(before.items()) ^ set(after.items()))} entries")
for suffix in ("-wal", "-shm", "-journal", ""):  # the database last
    if os.path.exists(os.path.join(dst, "titan.db" + suffix)):
        os.rename(os.path.join(dst, "titan.db" + suffix), os.path.join(dst, "loam.db" + suffix))
print(f"Copied {len(after)} files and folders, each checked; titan.db is loam.db now.")'
on_volumes() { # on_volumes <image> <volume:path>... -- <mode> <args>...: VOLUME_CODE in a throwaway container
  local image=$1 mounts=()
  shift
  while [ "$1" != -- ]; do mounts+=(-v "$1") && shift; done
  shift
  docker run --rm -i --network none --user 0 "${mounts[@]}" --entrypoint python "$image" -I -c "$VOLUME_CODE" "$@"
}
backup_db() { # backup_db <container> <volume> <database>: a consistent copy of the database in the volume, to stdout.
  # While the container runs on that volume, from inside it, as scripts/backup.sh backs loam up: SQLite's locks, and
  # the container's own write access for its -shm. Else nothing writes the volume (only that container mounts it):
  # from the volume, mounted read-only
  if running "$1" && [ "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$1")" = "$2" ]; then
    docker exec "$1" python -I -c "$VOLUME_CODE" backup "/data/$3"
  else
    on_volumes "$image" "$2:/from:ro" -- backup "/from/$3" stopped
  fi
}

# Whether loam's Infisical identity (docs/OPERATIONS.md D1) reads a folder, asked from a container that has it in its
# environment, as loam.secrets does: exit 3 when Infisical refuses it there (its role names another path).
IDENTITY_CODE='
import json, os, sys, urllib.error, urllib.parse, urllib.request
e = os.environ
def call(path, body=None, token=None):
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    req = urllib.request.Request(e["INFISICAL_URL"].rstrip("/") + path, json.dumps(body).encode() if body else None, headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as exc:
        return exc.code, None
status, login = call("/api/v1/auth/universal-auth/login", {"clientId": e["INFISICAL_CLIENT_ID"], "clientSecret": e["INFISICAL_CLIENT_SECRET"]})
if status != 200:
    sys.exit(f"Infisical refused loam'"'"'s identity (HTTP {status})")
query = urllib.parse.urlencode({"workspaceId": e["INFISICAL_PROJECT_ID"], "environment": "prod", "secretPath": sys.argv[1]})
status, _ = call(f"/api/v3/secrets/raw/LOAM_IDENTITY_CHECK?{query}", token=login["accessToken"])
sys.exit(0 if status in (200, 404) else 3 if status in (401, 403) else f"Infisical answered HTTP {status}")'
identity_reads() { # identity_reads <container>: checks loam's identity in that container's environment reads
  # SECRET_ROOT/integrations; says so and goes on when the container has no identity (D1 not done) or isn't running
  local said rc=0 environment
  environment=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null || true) # whole: grep -q ends a pipe early
  if [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" != true ] || ! grep -q '^INFISICAL_CLIENT_ID=.' <<<"$environment"; then
    echo "  Skipped: $1 has no Infisical identity (docs/OPERATIONS.md D1), or doesn't run."
    return 0
  fi
  said=$(docker exec "$1" python -I -c "$IDENTITY_CODE" "$SECRET_ROOT/integrations" 2>&1) || rc=$?
  case $rc in
    0) echo "  loam's identity reads $SECRET_ROOT/integrations." ;;
    3) fail "loam's Infisical identity can't read $SECRET_ROOT/integrations: Infisical refused it, as its role allows $OLD_ROOT/integrations only (docs/OPERATIONS.md D1, step 4). In Infisical's web UI: Access Control → Roles → loam-integrations-read: give it Secrets Read on environment prod, secret path $SECRET_ROOT/integrations too (keep $OLD_ROOT/integrations until you remove what's left of titan). Then run this again" ;;
    *) fail "couldn't check that loam's Infisical identity reads $SECRET_ROOT/integrations: $said" ;;
  esac
}

own_names() { # own_names <folder>: the names stored in that Infisical folder itself (not what it imports), one per
  # line, or with imports when the second argument is "all". Fails when infisical does: a listing that failed must never
  # read as an empty folder
  local json
  json=$(infisical export --env=prod --path="$1" --include-imports="$([ "${2:-}" = all ] && echo true || echo false)" --format=json) || return 1
  # staff-engineer: the CLI's JSON is a list of {key, value, ...}; a line it prints before it (an update notice) is skipped
  perl -MJSON::PP -e 'my ($j) = join("", <STDIN>) =~ /^(\[.*\]|null)\s*\z/ms or die "infisical export said no JSON\n";
    print "$_->{key}\n" for @{JSON::PP->new->allow_nonref->decode($j) // []}' <<<"$json"
}
own_value() { # own_value <folder> <NAME>: its value stored in that folder itself, for $(…) only
  env -u "$2" infisical run --env=prod --path="$1" --include-imports=false -- printenv "$2"
}

rewrite_override() { # rewrite_override <file>: its text with the names compose.yml and the scripts gave renamed, on
  # stdout, line for line: the service (titan: under services:, and where a service names it: depends_on, links,
  # network_mode), its container and image (container_name:, image:), the volume (titan_data), Traefik's router, service
  # and middleware (scripts/traefik-override.sh's), loam's address on compose's network (//titan:), TITAN_ variables,
  # and Titan in comments. Nothing else: no path (/…/titan), host name (titan.example.com), network name (an external
  # one, traefik.docker.network=…) or other value.
  perl -ne '
    sub split_comment { # the line as its code and its comment: a # at the start or after a space, outside quotes
      my ($l, $q) = (shift, "");
      for my $i (0 .. length($l) - 1) {
        my ($c, $before) = (substr($l, $i, 1), $i ? substr($l, $i - 1, 1) : " ");
        if ($q) { $q = "" if $c eq $q; next }
        if (($c eq "\"" || $c eq "\x27") && $before =~ /[\s\[{,:]/) { $q = $c; next }
        return (substr($l, 0, $i), substr($l, $i)) if $c eq "#" && $before =~ /\s/;
      }
      return ($l, "");
    }
    BEGIN { our @keys = () } # [indent, key] of the mapping keys above this line
    my ($end) = /(\r?\n)\z/ ? $1 : "";
    chomp(my $line = $_);
    $line =~ s/\r\z//;
    my ($code, $comment) = split_comment($line);
    s/TITAN_/LOAM_/g for $code, $comment;
    $comment =~ s/(?<![\w\/.-])Titan\b/loam/g;
    if ($code =~ /\S/) {
      my $indent = length(($code =~ /^(\s*)/)[0]);
      my $item = $code =~ /^\s*-(\s|$)/;
      my $depth = $item ? $indent + 1 : $indent; # a list item sits under the key above it, even at its indent
      pop @keys while @keys && $keys[-1][0] >= $depth;
      my $path = join ".", map { $_->[1] } @keys;
      my $key = $code =~ /^\s*(?:-\s+)?["\x27]?([\w.-]+)["\x27]?\s*:(\s|$)/ ? $1 : undef;
      $code =~ s/^(\s*)titan(\s*:)/$1loam$2/ if $path eq "services";
      $code =~ s/^(\s*(?:-\s+)?["\x27]?)titan(?=["\x27]?\s*(:|$))/$1loam/ if $path =~ /^services\.[\w.-]+\.(depends_on|links)$/;
      $code =~ s{((?:depends_on|links)\s*:\s*\[)([^\]]*)}{ my ($a, $b) = ($1, $2); $b =~ s/(?<![\w.-])titan(?![\w.-])/loam/g; "$a$b" }ge;
      $code =~ s/(network_mode\s*:\s*["\x27]?service:)titan\b/$1loam/;
      $code =~ s/(container_name\s*:\s*["\x27]?)titan(?=["\x27]?\s*$|-(?:orchestrator|docker-proxy|egress-openai|egress)\b)/$1loam/;
      $code =~ s/(image\s*:\s*["\x27]?)titan(?=:|-agent-runner\b)/$1loam/;
      $code =~ s/(?<![\w\/.-])titan(?=_data\b)/loam/g;
      $code =~ s/\b(routers|services|middlewares)\.titan(?=[.-])/$1.loam/g;
      $code =~ s{(middlewares=)([^\s"\x27]+)}{ my ($a, $b) = ($1, $2); $b =~ s/(?<![\w.-])titan(?=-)/loam/g; "$a$b" }ge;
      $code =~ s/(?<=\/\/)titan(?=[:\/])/loam/g;
      push @keys, [$depth, $key] if defined $key;
    }
    print $code, $comment, $end;
  ' "$1"
}

way_back() { # the one command back to titan, as things are now: loam's containers removed, and with them the mark of
  # a finished move; titan's started again, every one there is (a run that found titan stopped knows no other: one
  # before it stopped it; and orchestrator-switch.sh --stop removes the orchestrator, so one that's there ran)
  local gone=() c
  for c in "${NEW_CONTAINERS[@]}"; do if container_exists "$c"; then gone+=("$c"); fi; done
  printf '%s' "${gone[*]:+docker rm -f ${gone[*]} && }rm -f $(printf '%q' "$PWD/$MOVED")${old_found[*]:+ && docker start ${old_found[*]}}"
}

started="" finished="" stopped_titan="" candidate=""
cleanup() { # on the way out: a failure says what to do next
  [ -z "$candidate" ] || rm -f "$candidate" "$candidate.new"
  [ -n "$started" ] && [ -z "$finished" ] || return 0
  if [ -n "$stopped_titan" ]; then
    printf 'titan is stopped. Back to titan as it was (what loam saved since is lost): %s\n' "$(way_back)" >&2
    printf 'Or fix what failed (above) and run this again; it says what to do first.\n' >&2
  else
    printf 'Nothing was stopped: titan runs as it was. Fix what failed (above), then run this again.\n' >&2
  fi
}
trap 'exit 130' INT TERM HUP # then the EXIT trap's cleanup says what to do

# --- Pull and check: nothing changes until every check passes ----------------------------------------------------------

if [ -e "$MOVED" ]; then
  cat "$MOVED"
  finished=1
  ok "this checkout moved to loam's names already; nothing to do"
  exit 0
fi

started=1
old_found=() # the old containers here, running or not, in the order they start
for c in "${OLD_CONTAINERS[@]}"; do if container_exists "$c"; then old_found+=("$c"); fi; done
# titan there but stopped (a run before this one stopped it, then failed): a failure says the way back, as after the stop
if container_exists "$OLD" && [ "$(docker inspect -f '{{.State.Running}}' "$OLD" 2>/dev/null)" != true ]; then stopped_titan=1; fi
step "Pull main"
[ "$(git branch --show-current)" = main ] || fail "check out main first (on $(git branch --show-current)), as scripts/deploy.sh needs it; nothing was changed"
if ! git diff --quiet || ! git diff --cached --quiet; then fail "uncommitted changes; commit or stash them first, as scripts/deploy.sh needs it; nothing was changed"; fi
before=$(git rev-parse HEAD)
git pull --ff-only
if [ "$(git rev-parse HEAD)" != "$before" ]; then # bash goes on with the script it read: the pulled one runs instead
  echo "Pulled; going on with the rename-to-loam.sh it brought."
  exec "$(abspath "$0")" "$@"
fi

step "Check"
# The secrets as titan has them: Infisical's /Titan (loam's SECRET_ROOT comes with the copy below), else .env
if infisical_config >/dev/null; then
  need infisical
  said=$(infisical run --env=prod --path="$OLD_ROOT" -- true 2>&1) || fail "infisical can't read $OLD_ROOT; run 'infisical login'. It said: $said; nothing was changed"
  SECRETS=infisical
else
  SECRETS="env"
fi
env_file
exported=$(compgen -e | grep '^TITAN_' | tr '\n' ' ' || true)
[ -z "$exported" ] || echo "  Warning: this shell exports ${exported% }, which loam doesn't read: name them LOAM_ where you set them (your shell's profile, say)."

old_runner_side="" old_orchestrator=""
for c in titan-docker-proxy titan-egress titan-egress-openai; do if container_exists "$c"; then old_runner_side=1; fi; done
if container_exists titan-orchestrator; then old_orchestrator=1 old_runner_side=1; fi
runs=$(docker ps --format '{{.Names}}' | grep '^titan-run-' || true)
[ -z "$runs" ] || fail "agent runs are in progress ($(echo "$runs" | tr '\n' ' ')): wait for them to end, or pause their agents, then run this again; nothing was changed"

# The TOTP key, without which loam doesn't start (compose.yml): where titan read it, under either name
totp=""
if _env_get TITAN_TOTP_KEY >/dev/null || _env_get LOAM_TOTP_KEY >/dev/null; then totp=1; fi
if in_infisical && { has_secret "$OLD_ROOT" TITAN_TOTP_KEY || has_secret "$OLD_ROOT" LOAM_TOTP_KEY; }; then totp=1; fi
places=$(where "$OLD_ROOT")
if in_infisical; then places="$places nor .env"; fi
[ -n "$totp" ] || fail "neither $places holds TITAN_TOTP_KEY (or LOAM_TOTP_KEY), and loam doesn't start without it: put titan's key back there, then run this again; nothing was changed"

# .env: every TITAN_ line in the form the scripts write, and no LOAM_ one it would clash with
envs=""
if [ -f .env ]; then
  n=0
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?TITAN_ ]] || continue
    [[ $line =~ ^(export )?(TITAN_[A-Za-z0-9_]*)= ]] || fail "line $n of .env names TITAN_ in a form this doesn't rewrite (NAME='value'); rename it to LOAM_ yourself, then run this again; nothing was changed"
    name=${BASH_REMATCH[2]} new=LOAM_${BASH_REMATCH[2]#TITAN_}
    if new_value=$(_env_get "$new") && [ "$new_value" != "$(_env_get "$name" || true)" ]; then
      fail ".env has both $name and $new, with different values: keep the one loam should use as $new, remove $name's line, then run this again; nothing was changed"
    fi
    envs="$envs $name"
  done <.env
fi

# Infisical: every secret stored in /Titan and its two folders, to copy into loam's (TITAN_ ones as LOAM_), unless the
# copy is there already; none that would land on another value. Listed by name; the values stay in Infisical and in
# this script's variables.
copies=() # FROM<TAB>NAME<TAB>TO<TAB>NEW_NAME
folders=()
imports=""
if in_infisical; then
  listed=$(infisical secrets folders get --env=prod --path="$OLD_ROOT" 2>&1) || fail "couldn't list the folders in $OLD_ROOT (infisical said: $listed); nothing was changed"
  folders=("$OLD_ROOT")
  for sub in integrations agents; do
    if grep -Eq "(^|[^[:alnum:]_-])$sub([^[:alnum:]_-]|$)" <<<"$listed"; then folders+=("$OLD_ROOT/$sub"); fi
  done
  for from in "${folders[@]}"; do
    to=$SECRET_ROOT${from#"$OLD_ROOT"}
    names=$(own_names "$from") || fail "couldn't list the secrets in $from (error above); nothing was changed"
    all=$(own_names "$from" all) || fail "couldn't list the secrets in $from (error above); nothing was changed"
    if [ "$(grep -c . <<<"$all" || true)" != "$(grep -c . <<<"$names" || true)" ]; then imports="$imports $from"; fi
    for name in $names; do
      new=$name
      case $name in TITAN_*) new=LOAM_${name#TITAN_} ;; esac
      value=$(own_value "$from" "$name") || fail "couldn't read $name in $from; nothing was changed"
      if [ "$new" != "$name" ] && grep -qx "$new" <<<"$names"; then
        [ "$(own_value "$from" "$new")" = "$value" ] ||
          fail "$from has both $name and $new, with different values: keep the one loam should use as $new, delete $name, then run this again; nothing was changed"
        continue # $new is copied as itself
      fi
      if stored_here "$to" "$new"; then
        [ "$(own_value "$to" "$new")" = "$value" ] ||
          fail "$to has $new already, with another value than $name in $from: delete the one that's wrong (if it's $to's, this copies $from's), then run this again; nothing was changed"
        continue # copied already
      fi
      copies+=("$from	$name	$to	$new")
    done
  done
fi

# The override compose reads, rewritten, and what compose makes of it with the environment scripts/deploy.sh gives it
# (the secrets: COMPOSE_PROJECT_NAME may be one; .env compose reads itself): loam's volume, where this moves the data
override="" changed=""
for f in "${OVERRIDES[@]}"; do if [ -e "$f" ]; then override=$f && break; fi; done
compose_files=(-f compose.yml)
if [ -n "$override" ]; then
  candidate=$(mktemp compose.override.yml.loam-XXXXXX)
  rewrite_override "$override" >"$candidate" || fail "couldn't read $override; nothing was changed"
  compose_files+=(-f "$candidate")
  changed=$(awk 'NR == FNR { line[FNR] = $0; next } line[FNR] != $0 { printf "%s ", FNR }' "$override" "$candidate")
fi
if in_infisical; then
  config=$(infisical run --env=prod --path="$OLD_ROOT" -- docker compose --profile core "${compose_files[@]}" config --no-interpolate 2>&1) || config_failed=1
else
  config=$(docker compose --profile core "${compose_files[@]}" config --no-interpolate 2>&1) || config_failed=1
fi
[ -z "${config_failed:-}" ] ||
  fail "docker compose doesn't read ${override:-compose.yml}${override:+ with its names renamed} (it said: $config); fix $override, then run this again; nothing was changed"
project=$(printf '%s\n' "$config" | sed -n 's/^name: //p' | head -n 1)
new_volume=$(printf '%s\n' "$config" | awk '/^[^ ]/ { top = $0 } top == "volumes:" && /^  loam_data:/ { v = 1; next } v && /^    name: / { print $2; exit } /^  [^ ]/ { v = 0 }')
{ [ -n "$project" ] && [ "$new_volume" = "${project}_loam_data" ]; } ||
  fail "${override:-compose.yml} gives loam's volume (loam_data) the name ${new_volume:-none}, not ${project}_loam_data, where this moves the data: remove name: or external: from the volume in $override, then run this again; nothing was changed"

# The data: the old volume (the old container's /data, else compose's name for it), and what each volume holds
if container_exists "$OLD"; then
  old_volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$OLD")
  image=$(docker inspect -f '{{.Config.Image}}' "$OLD")
else
  old_volume=${project}_titan_data image=titan:local
fi
[ "$old_volume" != "$new_volume" ] || fail "titan runs on $new_volume, the volume loam's data moves to: there's nothing to move, and nothing this script can do; nothing was changed"
docker image inspect "$image" >/dev/null 2>&1 || image=$IMAGE # the copy runs on python: the old image's, else loam's
docker image inspect "$image" >/dev/null 2>&1 || fail "neither the old image nor $IMAGE is here, and the copy runs on one; nothing was changed"
new_db="" old_db=""
if docker volume inspect "$new_volume" >/dev/null 2>&1 && on_volumes "$image" "$new_volume:/to:ro" -- has /to/loam.db; then new_db=1; fi
if [ -n "$old_volume" ] && docker volume inspect "$old_volume" >/dev/null 2>&1 && on_volumes "$image" "$old_volume:/from:ro" -- has /from/titan.db; then old_db=1; fi
if [ -n "$new_db" ] && [ -n "$old_db" ]; then
  # loam.db, and no .moved-to-loam: a move that stopped once titan was stopped, or one that went back to titan. titan's
  # volume is what titan last ran on; loam's copy is kept as a backup before anything is said
  mkdir -p "$BACKUP_DIR"
  saved="$BACKUP_DIR/loam-$(date +%Y-%m-%d-%H%M%S)-unfinished-move.db"
  unfinished="$new_volume holds loam.db, but the move into it never finished (no $MOVED: it stopped once titan was stopped, or went back to titan), while $old_volume holds titan.db, what titan last ran on."
  backup_db loam "$new_volume" loam.db >"$saved.partial" ||
    { rm -f "$saved.partial"; fail "$unfinished Keeping a copy of loam.db failed (error above): keep $new_volume, which may hold what loam saved since the move; nothing was changed"; }
  mv -f "$saved.partial" "$saved"
  check_db "$saved"
  gone=()
  for c in "${NEW_CONTAINERS[@]}"; do if container_exists "$c"; then gone+=("$c"); fi; done
  fail "$unfinished loam.db as it is there: $saved. To move again from titan's data: ${gone[*]:+docker rm -f ${gone[*]} && }docker volume rm $new_volume && scripts/rename-to-loam.sh"
fi
if [ -z "$new_db" ]; then
  [ -n "$old_db" ] ||
    fail "there's no titan.db in the old volume (${old_volume:-none: the titan container has no volume at /data}) and no loam.db in $new_volume: nothing to move from; nothing was changed"
  room=$(on_volumes "$image" "$old_volume:/from:ro" -- check /from 2>&1) ||
    fail "Docker's disk lacks room to copy the old volume ($room); free some, then run this again; nothing was changed"
fi

echo "  Old containers: ${old_found[*]:-none} (stopped and kept, not removed)"
echo "  Data: $(if [ -n "$new_db" ]; then echo "in $new_volume already"; else echo "$old_volume to $new_volume ($room)"; fi)"
echo "  .env: $(if [ -n "$envs" ]; then echo "renames$envs"; else echo "nothing to rename"; fi)"
if in_infisical; then
  echo "  Infisical: ${#copies[@]} secrets to copy from ${folders[*]} into $SECRET_ROOT (TITAN_ ones as LOAM_); $OLD_ROOT stays as it is"
  [ -z "$imports" ] || echo "  Warning:$imports also import secrets from other folders: this copies their own only. Give $SECRET_ROOT's the same imports in Infisical's web UI, if loam needs them."
fi
if [ -z "$override" ]; then
  echo "  Override: none"
elif [ -z "$changed" ]; then
  echo "  Override: $override names nothing old"
else
  echo "  Override: in $override, lines ${changed% } change (titan's names compose.yml and the scripts gave become loam's)"
  confirm "Rewrite those lines of $override (the file before stays as $override.before-loam) and go on with the move?"
fi

# --- Change, while titan runs -----------------------------------------------------------------------------------------

step "Back up the database"
mkdir -p "$BACKUP_DIR"
taken="$BACKUP_DIR/loam-$(date +%Y-%m-%d-%H%M%S)-before-rename.db"
if [ -n "$new_db" ]; then owner=loam from=$new_volume db=loam.db; else owner=$OLD from=$old_volume db=titan.db; fi
backup_db "$owner" "$from" "$db" >"$taken.partial" || {
  rm -f "$taken.partial"
  fail "couldn't back up the database (error above); nothing was changed. If it says 'unable to open database file' while $owner is stopped, $db has a -wal without its -shm ($owner was killed): start $owner once (docker start $owner), which recovers it, then run this again"
}
mv -f "$taken.partial" "$taken"
check_db "$taken"
echo "Saved $taken"

step "Secrets"
if in_infisical; then
  ensure_folder / "${SECRET_ROOT#/}"
  for from in "${folders[@]}"; do if [ "$from" != "$OLD_ROOT" ]; then ensure_folder "$SECRET_ROOT" "${from##*/}"; fi; done
fi
for copy in ${copies[@]+"${copies[@]}"}; do
  IFS='	' read -r from name to new <<<"$copy"
  set_secret "$to" "$new" "$(own_value "$from" "$name")" | sed 's/^/  /'
done
if [ -n "$envs" ]; then
  [ -e .env.before-loam ] || (umask 077 && cp -p .env .env.before-loam)
  tmp=$(mktemp .env.XXXXXX)
  _env_tmp=$tmp
  chmod 600 "$tmp"
  sed -E 's/^(export )?TITAN_/\1LOAM_/' .env >"$tmp"
  mv -f "$tmp" .env
  _env_tmp=""
  echo "  Renamed in .env:$envs (as LOAM_; the file before: .env.before-loam)"
fi
# Honcho renames no workspace: loam keeps its agents' memories in titan's (loam.integrations.honcho.workspace)
if [ "$(sqlite3 "$taken" "SELECT count(*) FROM integration WHERE kind = 'honcho';")" != 0 ]; then
  if has_secret "$SECRET_ROOT" LOAM_HONCHO_WORKSPACE; then
    echo "  LOAM_HONCHO_WORKSPACE is in $(where "$SECRET_ROOT") already; kept as it is."
  else
    set_secret "$SECRET_ROOT" LOAM_HONCHO_WORKSPACE titan | sed 's/^/  /'
  fi
fi
has_secret "$SECRET_ROOT" LOAM_TOTP_KEY || _env_get LOAM_TOTP_KEY >/dev/null ||
  fail "loam's TOTP key isn't in $(where "$SECRET_ROOT")$(if in_infisical; then echo " or .env"; fi) as LOAM_TOTP_KEY after the copy, and loam doesn't start without it"

step "loam's Infisical identity"
if in_infisical; then identity_reads "$OLD"; else echo "  Skipped: the secrets are in .env."; fi

step "Override"
if [ -n "$changed" ]; then
  [ -e "$override.before-loam" ] || cp -p "$override" "$override.before-loam"
  cp -p "$override" "$candidate.new" && cat "$candidate" >"$candidate.new" # its mode, the new text
  mv -f "$candidate.new" "$override"
  echo "  Rewrote lines ${changed% } of $override (the file before: $override.before-loam)."
  left=$(grep -in titan "$override" | cut -d: -f1 | tr '\n' ' ' || true)
  [ -z "$left" ] || echo "  Lines that still say titan, as yours (a path, a host name, a network): $left"
else
  echo "  Nothing to rewrite."
fi

step "Build loam and start it on a copy of the database"
IMAGE=$CANDIDATE compose build
start_on_copy "$CANDIDATE" "$taken" || fail "loam's code can't start on a copy of the database (error above: a migration, a later step of loam's start, or the copy itself)"

# What scripts/deploy.sh checks of a running loam, of titan: compose's config keeps it on its networks, and its clock
CONTAINER=$OLD
running_timezone() { # titan's, as its container was started with it
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$OLD" 2>/dev/null | sed -n 's/^TITAN_TIMEZONE=//p' || true
}
keep_networks "the move"
keep_timezone "the move"
CONTAINER=loam

# --- Stop titan and move ----------------------------------------------------------------------------------------------

step "Stop titan and move the data"
stopped_titan=1
for c in titan-orchestrator "$OLD" titan-docker-proxy titan-egress titan-egress-openai; do # the orchestrator first: no run starts meanwhile
  if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ]; then docker stop -t 30 "$c" >/dev/null && echo "  Stopped $c."; fi
done
runs=$(docker ps --format '{{.Names}}' | grep '^titan-run-' || true)
[ -z "$runs" ] || fail "an agent run started before the orchestrator stopped ($(echo "$runs" | tr '\n' ' ')): wait for it to end"
if [ -z "$new_db" ]; then
  docker volume inspect "$new_volume" >/dev/null 2>&1 ||
    docker volume create --label "com.docker.compose.project=$project" --label com.docker.compose.volume=loam_data "$new_volume" >/dev/null
  on_volumes "$image" "$old_volume:/from:ro" "$new_volume:/to" -- move /from /to | sed 's/^/  /'
  [ "${PIPESTATUS[0]}" = 0 ] || fail "the data didn't move (error above); the old volume $old_volume is as it was"
else
  echo "  In $new_volume already."
fi

step "Deploy loam"
LOAM_DEPLOY_PULLED=$(git rev-parse HEAD) scripts/deploy.sh # pulled above: titan is down, and a pull needs GitHub
if [ -n "$old_runner_side" ]; then
  runtimes=$(label_of "$OLD_RUNNER_IMAGE" titan.runtimes)
  scripts/runner-setup.sh ${runtimes:+--runtimes "${runtimes// /,}"}
fi
if [ -n "$old_orchestrator" ]; then scripts/orchestrator-switch.sh; fi
mounted=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' loam)
[ "$mounted" = "$new_volume" ] || fail "loam runs on the volume ${mounted:-none}, not $new_volume, where the data moved: docker compose gave it another (COMPOSE_PROJECT_NAME?)"
if in_infisical; then identity_reads loam; fi

# --- Done -------------------------------------------------------------------------------------------------------------

gone=()
for n in "${OLD_NETWORKS[@]}"; do if docker network inspect "$n" >/dev/null 2>&1; then gone+=("$n"); fi; done
images=$(docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^titan(-agent-runner)?:' | tr '\n' ' ' || true)
remove="${old_found[*]:+docker rm -f ${old_found[*]}; }${gone[*]:+docker network rm ${gone[*]}; }docker volume rm $old_volume; ${images:+docker image rm ${images% }; }rm -f $(printf '%q %q' "$PWD/.env.before-loam" "$PWD/${override:-compose.override.yml}.before-loam")"
back=$(way_back)
{
  echo "Moved $old_volume to $new_volume on $(date +%Y-%m-%d), with the backup $taken."
  echo "Back to titan (what loam saved since is lost; Infisical's $OLD_ROOT is as it was): $back"
  echo "Remove what's left of titan, once you're sure: $remove"
} >"$MOVED"
finished=1
cat "$MOVED"
ok "loam runs as loam, on $new_volume; titan's containers, networks and volume are kept, stopped: the line above it starting Back goes back to titan, the one starting Remove removes them (both in $MOVED too)"
