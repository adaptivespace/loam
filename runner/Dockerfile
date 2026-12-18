# loam-agent-runner (ADR 0004, ADR 0006, ADR 0045, ADR 0051): runs one agent once in Claude Code, OpenCode or Codex, from its loam bundle
# (entrypoint.mjs). Built by scripts/runner-setup.sh on loam's host, with the runtimes you pick, and never published.
# loam's orchestrator starts it with LOAM_URL, LOAM_RUN_ID and LOAM_RUN_TOKEN, on its runtime's internal
# network, with a read-only root filesystem and tmpfs on /tmp (scratch) and /home/runner.
# The base is pinned by digest: the multi-arch index of the tag on the FROM line (Debian 12 bookworm), checked on Docker
# Hub 2026-12-12, so a rebuild starts from the same image whatever the tag points at later.
FROM node:24.24.0-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8
# curl: how an agent allowed `bash` reaches loam's API during a run (the primer in loam/bundle.py). python3: what a
# skill's Python scripts run on (ADR 0022; +37 MB), the standard library only: a skill carries any other package.
# ripgrep: OpenCode's skill, grep and glob tools run `rg` and fail without it ("ripgrep execution failed"), as
# its own download of rg is refused by the egress proxy (ADR 0022; make runtime-check found it). MIT/Unlicense.
# staff-engineer: not version-pinned on purpose. Debian keeps only the current bookworm version in its pool, so an
# exact pin breaks the build at the next security update; this takes bookworm's current curl, python3 and ripgrep, on
# the pinned base.
RUN apt-get update && apt-get install -y --no-install-recommends curl python3 ripgrep && rm -rf /var/lib/apt/lists/* && curl --version && python3 --version && rg --version
# The runtimes it has (ADR 0045): one or more of loam's names for them, space-separated; Claude Code and OpenCode
# unless the build says otherwise, as the runner always had (Codex only when picked, ADR 0051). scripts/runner-setup.sh
# --runtimes passes your choice. Each comes from npm, under its own licence.
ARG RUNTIMES="claude-code opencode"
# Each pinned: bundle.py's command line and the env below are checked against that version's --help and its docs.
# OpenCode's is npm's latest on 2026-10-22; its package fetches the binary for this platform as an optional dependency,
# so `opencode --version` proves the install works. Codex's is npm's latest on 2026-11-19 (Apache-2.0); its package
# fetches the binary for this platform the same way. Codex is a Rust binary that trusts the system's CA certificates,
# which this image has only with it (curl's and Node's needs don't), so it brings Debian's ca-certificates along,
# unpinned as curl is. No runtime, or one it doesn't know, fails the build: a runner that
# can run nothing, or not what was asked, never gets tagged. A new runtime is one more line here (tests/test_scripts.py
# runs this step's shell with a stand-in npm). `make runtime-check` installs the npm packages these lines name.
RUN set -euf; set -- $RUNTIMES; \
    [ $# -gt 0 ] || { echo "RUNTIMES names no runtime; give at least one of: claude-code codex opencode" >&2; exit 1; }; \
    case " $* " in *" codex "*) apt-get update; apt-get install -y --no-install-recommends ca-certificates; rm -rf /var/lib/apt/lists/* ;; esac; \
    for runtime in "$@"; do \
      case $runtime in \
        claude-code) npm install -g @anthropic-ai/claude-code@2.1.306; claude --version ;; \
        codex) npm install -g @openai/codex@0.170.0; codex --version ;; \
        opencode) npm install -g opencode-ai@1.19.3; opencode --version ;; \
        *) echo "RUNTIMES: '$runtime' is no runtime; the runtimes are claude-code, codex and opencode" >&2; exit 1 ;; \
      esac; \
    done; \
    npm cache clean --force
# What it has, for the scripts to read (scripts/lib.sh built_runtimes) and hand to loam (LOAM_RUNNER_RUNTIMES).
LABEL loam.runtimes="$RUNTIMES"
# loam is reached directly; everything else only through the egress proxy, which lets through the run's model
# provider and nothing else (api.anthropic.com for Claude Code, chatgpt.com for OpenCode and Codex on ChatGPT,
# openrouter.ai for OpenCode on OpenRouter: each provider has its own network and proxy). Codex's switches are in the config.toml each run's bundle gives it (loam.bundle: no update
# check, analytics, telemetry or feedback). CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC turns off auto-updates, telemetry and error reports;
# DISABLE_UPDATES blocks updates of any kind; claude.ai's MCP connectors are never fetched. The OPENCODE_ switches
# stop OpenCode's update check, its models.dev fetch (it uses the list it ships with), LSP downloads, and reading
# Claude Code's and other tools' prompts and skills from the home folder. Its one remaining try, installing its plugin
# package from npm into ~/.config/opencode, is refused by the proxy and changes nothing.
ENV HOME=/home/runner \
    HTTPS_PROXY=http://loam-egress:3128 \
    NO_PROXY=loam \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    DISABLE_UPDATES=1 \
    ENABLE_CLAUDEAI_MCP_SERVERS=false \
    OPENCODE_DISABLE_AUTOUPDATE=1 \
    OPENCODE_DISABLE_MODELS_FETCH=1 \
    OPENCODE_DISABLE_LSP_DOWNLOAD=1 \
    OPENCODE_DISABLE_CLAUDE_CODE=1 \
    OPENCODE_DISABLE_EXTERNAL_SKILLS=1
COPY entrypoint.mjs /opt/loam-runner/entrypoint.mjs
RUN chmod a+r /opt/loam-runner/entrypoint.mjs && useradd --system --uid 10002 --home-dir /home/runner --create-home runner
USER runner
WORKDIR /home/runner
ENTRYPOINT ["node", "/opt/loam-runner/entrypoint.mjs"]
