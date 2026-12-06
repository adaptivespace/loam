#!/usr/bin/env bash
# Trust loam's own certificate authority (LOAM_HTTPS=internal): Caddy, in loam's container, signs loam's
# certificate with it, so a phone or a Mac shows loam without a warning, and lets you log in, only once it trusts the
# CA's root. This exports the root to loam-root.crt in your home folder, and prints its SHA-256 fingerprint and how to
# trust it on an iPhone or iPad, on Android and on macOS. The root stays as long as loam's volume does (it's in
# /data/caddy), so each device trusts it once. Safe to run again: it writes the same file.
#
# Usage: scripts/https-trust.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
mode=$(https_mode)
[ "$mode" = internal ] || fail "loam runs with LOAM_HTTPS=$mode, so it has no CA of its own to trust (scripts/https.sh internal sets one up)"
need_url

FILE=$HOME/loam-root.crt
step "Export the root to $FILE"
root=$(internal_root) || fail "loam's container has no root yet: Caddy makes it when it starts (docker logs loam says why it didn't)"
printf '%s\n' "$root" >"$FILE"
details=$(printf '%s\n' "$root" | docker exec -i "$CONTAINER" python -c 'import sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import NameOID
cert = x509.load_pem_x509_certificate(sys.stdin.buffer.read())
print(cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value)
print(cert.fingerprint(hashes.SHA256()).hex(":").upper())') || fail "$FILE isn't a certificate loam's Python can read (error above)"
name=$(sed -n 1p <<<"$details") fingerprint=$(sed -n 2p <<<"$details")
echo "  $name"
echo "  SHA-256 $fingerprint"
cat <<EOF

On an iPhone or iPad: send $FILE to it (AirDrop, or mail it to yourself) and open it there. Then Settings → Profile
Downloaded (or General → VPN & Device Management) → Install. Then Settings → General → About → Certificate Trust
Settings: switch on "$name".

On Android: Settings → Security (on a Pixel, Security & privacy → More security settings) → Encryption & credentials →
Install a certificate → CA certificate, and pick the file.

On a Mac: open the file, which adds it to Keychain Access; there, open "$name", and under Trust set "When using this
certificate" to Always Trust. Or, for every user of the Mac, in a terminal:
  sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain $FILE

Where a device shows the root's SHA-256 fingerprint, it must be the one above. Then open $URL.

What you trust: this root may sign a certificate for any site, not only loam's. Its key is on loam's volume
(/data/caddy), readable by loam's processes, so whoever runs code in loam, or gets a copy of that volume, could
pass for any site on every device that trusts it. If your devices are on a tailnet, Tailscale Serve needs no root of
your own (docs/INSTALL.md). To remove the trust: on an iPhone or iPad, Settings → General → VPN & Device Management →
the profile → Remove; on Android, Encryption & credentials → User credentials; on a Mac, delete "$name" in Keychain
Access.
EOF
ok "the root is in $FILE"
