# Build the SPA, then run one Python process that serves it, the API and /health, with Caddy in front of it when
# LOAM_HTTPS asks for it (loam/serve.py). The orchestrator runs this image too, with its own command (compose.yml).
# Caddy's version, here for both stages that name it (its own, and the notices').
ARG CADDY_VERSION=2.11.9

# The SPA is the same files on every architecture: built on the build machine's own platform, so a multi-arch release
# never builds it under emulation. The build also lists the packages it bundled (web/vite.config.ts).
FROM --platform=$BUILDPLATFORM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts
COPY web/ ./
RUN npm run build

# Caddy (ADR 0042): the release's binary, by version and by its sha512 for each architecture, as the release's
# caddy_<version>_checksums.txt gives them. A new version changes all three. This stage runs on the build machine's own
# platform (no emulation in a multi-arch build); TARGETARCH picks the binary for the image's.
FROM --platform=$BUILDPLATFORM python:3.13-slim AS caddy
ARG TARGETARCH
ARG CADDY_VERSION
ADD https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/caddy_${CADDY_VERSION}_linux_${TARGETARCH}.tar.gz /caddy.tar.gz
RUN case "$TARGETARCH" in \
      amd64) sum=0e85544340290a16ce4bfb76fe7d65e9de1bf3a6e67f5ccfff30b30d27ea4c73e078077b7bf3e58ae60b6b12e44327705287059c775bca5782e8ee85ea7edd75 ;; \
      arm64) sum=9e5e76d7888542924de2c25353ae87c5f77e2a22c5b1198633cae13688922282e05383d142599205c88d8d80eee5e967d291214d7abce4835329a191b20dd6e0 ;; \
      *) echo "no Caddy checksum for '$TARGETARCH'" >&2; exit 1 ;; \
    esac \
    && echo "$sum  /caddy.tar.gz" | sha512sum -c - \
    && tar -xzf /caddy.tar.gz -C /usr/local/bin --no-same-owner caddy \
    && mkdir /caddy && tar -xzf /caddy.tar.gz -C /caddy --no-same-owner LICENSE

FROM python:3.13-slim AS app
# git: loam clones, pulls and pushes the vaults (ADR 0019). Debian's, updated with the base image.
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /usr/local/bin/uv
COPY --from=caddy /usr/local/bin/caddy /usr/local/bin/caddy
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 LOAM_DB=/data/loam.db LOAM_STATIC=/app/static
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY loam ./loam
RUN uv sync --frozen --no-dev
# Caddy reads the configuration loam.serve writes, in each mode: a Caddy update that doesn't stops the build here
RUN for mode in internal auto; do \
      python -c 'import sys; from loam.serve import caddyfile; sys.stdout.write(caddyfile(sys.argv[1], "loam.example.com"))' \
        "$mode" >/tmp/Caddyfile && caddy adapt --config /tmp/Caddyfile --adapter caddyfile >/dev/null || exit 1; \
    done && rm /tmp/Caddyfile
COPY --from=web /web/dist ./static
# COPY keeps the checkout's file modes and makes root the owner: under a umask of 077, files git rewrote on a
# pull are 0600 and the loam user couldn't read its own code. Make everything the app serves world-readable.
RUN chmod -R a+rX /app/loam /app/static \
    && useradd --system --uid 10001 --no-create-home loam && mkdir /data && chown loam:loam /data

# The licence and notice texts of everything the image ships (scripts/notices.py): each Python package in the
# venv, each npm package the SPA bundles (the fonts' OFL included) and Caddy, with loam's LICENSE and a NOTICE that
# lists them. Files only, the same on every architecture, so it runs on the build machine's platform; a package
# without its text stops the build. The image gets them in one COPY, before LOAM_REVISION like every other layer.
FROM --platform=$BUILDPLATFORM python:3.13-slim AS notices
ARG CADDY_VERSION
WORKDIR /src
COPY --from=app /opt/venv /venv
COPY --from=web /web/node_modules ./web/node_modules
COPY --from=web /web/bundled-packages.json ./web/
COPY --from=caddy /caddy/LICENSE /caddy/LICENSE
COPY LICENSE pyproject.toml ./
COPY scripts/notices.py scripts/licence_check.py ./scripts/
COPY scripts/licence-texts ./scripts/licence-texts
RUN python scripts/notices.py collect /notices --venv /venv --web web --program caddy "$CADDY_VERSION" Apache-2.0 /caddy/LICENSE \
    && chmod -R a+rX /notices

FROM app
COPY --from=notices /notices /usr/share/licenses/loam
# The commit (or a release's tag) this image is built from, for Settings → About's link to its source (AGPL-3.0 §13,
# loam.config): the scripts pass the checkout's (compose.yml, scripts/lib.sh). Last, so a new commit rebuilds nothing
# above. Empty: the link goes to the repository alone; a malformed one stops loam's start (loam.config). Only ENV and
# LABEL use it, and they add no layer: two commits that change nothing else build images with the same layers, which is
# how scripts/deploy.sh tells them apart from new code. No RUN may follow the ARG.
ARG LOAM_REVISION=""
ENV LOAM_REVISION=$LOAM_REVISION
LABEL org.opencontainers.image.revision=$LOAM_REVISION org.opencontainers.image.licenses=AGPL-3.0-or-later
USER loam
EXPOSE 8484
# uvicorn alone with LOAM_HTTPS=off (the default), as before; Caddy on 80 and 443 in front of it otherwise. Ports
# under 1024 need no capability: Docker lets a container's processes bind them (net.ipv4.ip_unprivileged_port_start=0).
CMD ["python", "-m", "loam.serve"]
