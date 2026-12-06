#!/usr/bin/env bash
# The email connector's IMAP contract against a real Dovecot (docs/OPERATIONS.md I1): a throwaway Dovecot 2.4.5, pinned by digest,
# on a private Docker network, seeded with the test fixtures, and checked by tests/imap_contract.py in loam's own image
# (loam:local, from your last deploy), over TLS and over STARTTLS. It proves loam sends no write command and marks
# nothing read, a delta brings new and expunged mail, and a new UIDVALIDITY makes a full resync. Everything it starts
# is removed at the end. None of your mailboxes is touched, and nothing leaves this machine.
#
# Usage: scripts/imap-contract-check.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker

DOVECOT_IMAGE=dovecot/dovecot:2.4.5@sha256:43c14def08a57f25107593cbcf64a0a6fbae84a7b9de7aa038513c9b21e91914 # 2026-10-05
NAME=loam-imap-check-dovecot # its certificate is made for this name (tests/imap_contract.py cert)
NETWORK=loam-imap-check
tmp=""
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  if [ -n "$tmp" ]; then rm -rf "$tmp"; fi
}
in_loam() { # in_loam <docker run arguments>...: in loam's image, as you (the checkout may be readable by you only), with the tests
  docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/tests:/checks:ro" "$@"
}

docker image inspect loam:local >/dev/null 2>&1 || fail "there's no loam:local image yet; deploy first (make deploy)"
in_loam --network none loam:local python -c "import loam.integrations.imap_smtp" >/dev/null 2>&1 ||
  fail "loam:local predates the email connector; deploy it first (make deploy)"
cleanup # what an interrupted earlier run left

step "A throwaway certificate and password"
tmp=$(mktemp -d)
chmod 755 "$tmp" # Dovecot runs as its own user and reads the certificate from here
in_loam --network none -v "$tmp:/out" loam:local python /checks/imap_contract.py cert /out
IMAP_CONTRACT_PASSWORD=$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true)
export IMAP_CONTRACT_PASSWORD # to the check's container by name (-e), never on a command line
(umask 077 && printf 'USER_PASSWORD={PLAIN}%s\n' "$IMAP_CONTRACT_PASSWORD" >"$tmp/dovecot.env")
echo "In $tmp, removed at the end."

step "Starting Dovecot 2.4.5 on a private network"
docker network create --internal "$NETWORK" >/dev/null
docker run -d --name "$NAME" --network "$NETWORK" --env-file "$tmp/dovecot.env" -v "$tmp:/etc/dovecot/ssl:ro" "$DOVECOT_IMAGE" >/dev/null
waited=0
until in_loam --network "$NETWORK" loam:local python -c "import socket; socket.create_connection(('$NAME', 31993), 2)" >/dev/null 2>&1; do
  if [ "$waited" -ge 30 ]; then
    docker logs --tail 50 "$NAME" 2>&1 || true
    fail "Dovecot didn't answer within 30 s; its log is above"
  fi
  sleep 1
  waited=$((waited + 1))
done
echo "Answering after ${waited}s."

for mode in "tls 31993" "starttls 31143"; do
  step "The contract over ${mode% *} (port ${mode#* })"
  in_loam --network "$NETWORK" -e IMAP_CONTRACT_PASSWORD -v "$tmp:/ssl:ro" loam:local python /checks/imap_contract.py run \
    --host "$NAME" --port "${mode#* }" --tls "${mode% *}" --user loam --cafile /ssl/ca.pem ||
    fail "the IMAP contract broke over ${mode% *} against Dovecot (above: which step)"
done
ok "the IMAP contract holds against Dovecot 2.4.5, over TLS and STARTTLS"
