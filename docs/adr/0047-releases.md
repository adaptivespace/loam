# 0047 — Releases: loam's image only, by date, signed, with its licence notices

- **Context:** loam goes public with versioned releases: a tag publishes the image to GHCR, and a GitHub
  Release carries what an install needs. The owner decided (2026-11-18) that only loam's own image is published, never
  the agent runner (ADR 0045: it would redistribute Claude Code), that the version is date-based (`YYYY.MM.N`) and shown
  in Settings and at `/health`, and that the dependencies' notices travel with the image.
- **Facing:**
  - **Supply chain:** anyone can check that an image is the one this repository's workflow built from a tagged commit
    of `main`, and what it holds.
  - **Least privilege:** in a public repository a release's run gets only the permissions each step needs, no secret but
    its own token, and never a self-hosted runner (a fork's pull request would run code there).
  - **Licence obligations:** MIT, BSD, ISC and Apache-2.0 want their notices with every copy, OFL-1.1 its text with the
    fonts.
  - **deploy.sh's layer identity:** two commits that change nothing else still build the same layers (`same_code`):
    nothing after `ARG LOAM_REVISION` adds one.
- **We decided for:**
  - **`.github/workflows/release.yml` on a tag starting with a digit,** on `ubuntu-24.04`: `scripts/release.py` checks the
    tag is a version before anything is built (a version is always a valid `LOAM_REVISION`), the tagged commit must be
    on `main`, and no published Release may have the tag. One job builds both architectures with buildx (arm64 under
    QEMU; the SPA and the notices build on the runner's own platform), pushes `ghcr.io/<owner>/loam:<version>` with
    BuildKit's SBOM (its syft scanner pinned by digest) and provenance attestations, signs the index's digest with
    cosign, keyless, verifies it, and only then moves `:latest` to it. A second job, with `contents: write` and nothing
    else of note, makes the Release as a draft and publishes it once its assets are up: the `compose.yml`, the install
    scripts and `runner.tar.gz` ADR 0048's install downloads, and the notices. A private repository's tag
    releases nothing (the job's `if`), so the private repository can hold the workflow before the cut-over.
  - **The version is `LOAM_REVISION`,** no second mechanism: the release passes its tag, a checkout's build its commit.
    Settings → About shows it (as before) and `/health` answers `{"version": …}`, null when the build didn't say.
  - **The notices are collected while the image is built,** by `scripts/notices.py` in a stage of their own
    (`/usr/share/licenses/loam/`: loam's LICENSE, a NOTICE listing every component, a folder of texts each), copied into
    the image before `LOAM_REVISION`. The Python packages are read from the image's own venv, the npm packages are the
    ones the SPA's build bundled (`web/vite.config.ts` lists them), the fonts must have the OFL's text, and Caddy's
    LICENSE comes from its release tarball. A package without its own text gets one in `scripts/licence-texts/`;
    with neither, the build fails, and `make licences` (CI) fails first.
  - **CI on GitHub's runners too,** never a self-hosted one (`tests/test_release.py` checks every `runs-on`). Planned for
    the cut-over; the owner moved it ahead of it (2026-12-05), on the private repository's included minutes.
- **And neglected:**
  - **A native arm64 runner per architecture, merged into one index:** faster, but a matrix, digests passed between
    jobs and a merge step for a build that runs once a month.
  - **Semantic versions:** loam promises no API compatibility a major version could break.
  - **`docker/login-action` and `sigstore/cosign-installer`:** a shell line and a checksum-pinned binary (as `personal.yml`
    pins gitleaks) do the same with fewer third-party actions holding the token.
  - **The notices of every npm package in the lockfile:** simpler, but it would list build tools the SPA never ships as
    if it did. **Collecting in the final stage:** a RUN there needs the npm packages in the image, or re-runs on every
    code change under emulation; the stage of its own reads the venv the image has and adds one COPY.
  - **Fetching each licence's canonical SPDX text at build time:** the package's own text names its copyright holders;
    a network fetch in the build is one more thing to pin.
- **To achieve:** `cosign verify` ties an image to this workflow and tag; the SBOM says what it holds; every copy of the
  image carries every notice it owes; a release can't come from an unreviewed commit or a mistyped tag; deploy.sh still
  tells new code from a new commit.
- **Accepting that:**
  - **Nothing here ran on Docker or Actions when it was written** (no Docker in the development container): the
    Dockerfile's stages, the collector's arguments and the workflow's structure are checked by `tests/test_release.py`
    and actionlint, the collector against this checkout's venv and build by `make licences`. The owner's next
    `make deploy` is the Dockerfile's first real build; the first tag is release.yml's first run.
  - **Caddy is a Go program with its own dependencies:** the image carries Caddy's LICENSE, not each Go module's. Nor
    uv's (it is in the image, used only to build it), nor Debian's, whose packages keep theirs in `/usr/share/doc`.
  - **The browser gets the SPA's code without the notices:** they are in the image, not served by loam.
  - **`/health` tells anyone the version,** as decided: the source of every version is public anyway.
  - **`:latest` moves with each release,** after its signature; a re-run of a release's failed workflow pushes its
    version's tag again (a published Release stops it, and immutable releases, docs/RELEASING.md, keep its assets).

Status: accepted; implemented (part 2: the release workflow and the notices).
