# 0042 — HTTPS built in: Caddy in Titan's container, in front of uvicorn, by LOAM_HTTPS

- **Context:** Titan's login cookie is `__Host-`, so `Secure` (`loam/auth.py`): Safari, and any browser reaching Titan by a LAN address, can't log in over plain http. The owner's instance has a reverse proxy and a tunnel for https; a new install has neither.
- **Facing:**
  - **One package, Docker inside**: no reverse proxy to install first.
  - **The owner's instance unchanged:** it runs behind its own Traefik (`compose.override.yml`, ADR 0038).
  - **One container,** restarted by Docker's restart policy whichever process fails.
  - **A small, pinned supply chain** for both amd64 and arm64.
  - **Titan's own headers:** the proxy must add none of its own, and must not let a client spoof the address Titan's lockouts count.
- **We decided for:**
  - **Caddy's release binary in the image,** by version and by the release's sha512 for each architecture, checked in a build stage of its own (`Dockerfile`) that runs on the build machine's platform. About 47 MB on arm64 and 51 MB on amd64, uncompressed. The build then has that Caddy read the configuration `loam.serve` generates in each mode, so an update that breaks it stops the build.
  - **`python -m loam.serve` as the image's command,** with `LOAM_HTTPS`:
    - `off` (the default): it `exec`s uvicorn with the command the image had before, so that process is what ran before.
    - `internal`: Caddy serves `LOAM_PUBLIC_URL`'s name or address with a certificate from its own CA (`tls internal`). `scripts/https-trust.sh` exports the root and says how to trust it on a phone and a Mac.
    - `auto`: Caddy gets a certificate from Let's Encrypt for `LOAM_PUBLIC_URL`'s domain, and sends HSTS. An address, a single label, or a `.local`, `.localhost`, `.lan`, `.internal` or `.home.arpa` name stops the start (and `scripts/https.sh`), pointing to `internal`.
  - **With Caddy, `loam.serve` stays PID 1:** it starts both, passes SIGTERM and SIGINT to both, and when either exits it stops the other (SIGKILL after 8 s) and exits, non-zero unless it was asked to stop. It reaps orphans as PID 1 must.
  - **uvicorn listens on 8484 as before** (the healthcheck, the runners and the orchestrator reach it there) and trusts only `127.0.0.1`, Caddy, as proxy: `LOAM_TRUSTED_PROXY` is set to it, and a start with another proxy configured stops, saying so.
  - **Caddy's configuration is generated** from the mode and the host: no admin API, no persisted config, storage in `/data/caddy` on Titan's volume (the CA's root survives a recreate, so devices trust it once), and Caddy's `XDG_DATA_HOME` and `XDG_CONFIG_HOME` at `/data`, so its instance id is there too; written to one path, `/tmp/Caddyfile`, at each start; HTTP/1.1 and HTTP/2 only (no UDP, no Alt-Svc), its Server and Via headers deleted, `default_sni` set to the host (a browser sends no SNI for an IP address, and Caddy would otherwise look for a certificate for the container's own address).
  - **Ports 80 and 443 in `compose.override.yml`,** a host's wiring (ADR 0038). `scripts/https.sh` writes a file that publishes them when there's none, stores `LOAM_HTTPS` and `LOAM_PUBLIC_URL`, and with `off` takes the file away again and `LOAM_PUBLIC_URL` back to `http://localhost:8484` (or an address you give), so links and the scripts' checks don't point at a Caddy that no longer answers. Caddy's data needs no volume of its own.
- **And neglected:**
  - **A Caddy sidecar container:** a second service, network and restart to keep in step, for what one process tree does.
  - **The Caddy image by digest** (`COPY --from=caddy@sha256:…`): it sets `cap_net_bind_service` on its binary as a file capability, which a copy may keep and `cap_drop: [ALL]` then refuses at exec; the release's binary has none. Binding 80 and 443 needs no capability in a container (`net.ipv4.ip_unprivileged_port_start=0` is Docker's default).
  - **A shell entrypoint with `wait -n`:** signal forwarding and the stop-the-other logic would be untested; Python's are tested (`tests/test_serve.py`).
  - **Ports 80 and 443 in `compose.yml`,** or a `COMPOSE_FILE` with a tracked HTTPS file: the first changes what `off` publishes, and would clash with a reverse proxy on the same host; the second turns off compose's own reading of `compose.override.yml`.
  - **Caddy on high ports inside, mapped to 80 and 443:** its http-to-https redirect would name the inner port.
  - **Caddy for every mode,** a proxy in front of uvicorn even with `off`: the owner's instance would change.
  - **Building anything for Tailscale:** Tailscale Serve already terminates https for a tailnet name, in front of `off` (docs/INSTALL.md).
- **To achieve:** `LOAM_HTTPS=internal` or `auto` on a host with only Docker, a Safari login from a phone, and the owner's `off` exactly as before.
- **Accepting that:**
  - **The image grows by Caddy's size** whether or not a host uses it.
  - **No port other than 443:** `LOAM_PUBLIC_URL` with a port stops the start. Another one would need Caddy's `https_port` to match the published port.
  - **Caddy's own http-to-https redirect sends `Server: Caddy`:** that response is Caddy's, not Titan's.
  - **Trusting the root trusts an unconstrained CA:** Caddy's root may sign for any name, and its key is in `/data/caddy`, readable by Caddy and uvicorn, which share a uid. Whoever runs code in either process, or gets a copy of the volume, can pass for any site to every device that trusts the root. INSTALL and `scripts/https-trust.sh` say so, say how to remove the trust, and point to Tailscale Serve for devices on a tailnet. A name-constrained root would need a CA of Titan's own instead of Caddy's.
  - **Backups leave `/data/caddy` out** (`scripts/backup.sh` keeps the database and attachments), so the CA's key isn't copied to wherever backups go. A restore into the same volume keeps the root; a new volume means trusting a new root and a new certificate.
  - **A Caddy update is a Dockerfile change** with its new checksums, checked by the build.

- **Amended 2026-12-08 (#36), which client address a proxy's headers give:** loam believes `CF-Connecting-IP` only when `LOAM_TRUSTED_PROXY` says Cloudflare sits in front of that proxy, as `traefik.edge,cloudflare` (`loam/config.py`, `loam.auth.client_ip`); else it reads `X-Forwarded-For`'s last entry alone. Before, it believed the header from any trusted proxy, and Traefik, Caddy and nginx pass on one a client sent itself: a client behind your own proxy could pick the address the login lockout, the share-link limit and the audit log count. Caddy's own `header_up -CF-Connecting-IP` went with it: uvicorn's proxy with Caddy is `127.0.0.1` alone, so the header is never read. A value form of the one setting, not a second one: it rides along where `LOAM_TRUSTED_PROXY` already goes (`install.sh --proxy`, `scripts/traefik-override.sh`, the start's refusal of a proxy with Caddy). Accepting that with `,cloudflare` every request must come through Cloudflare (a tunnel, or the proxy open to Cloudflare's addresses only): one that reaches the proxy another way can still name its own address.

Status: accepted; implemented.
