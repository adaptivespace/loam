# Releasing loam

For maintainers ([ADR 0047](adr/0047-releases.md)). Running your own instance is [INSTALL.md](INSTALL.md) and
[OPERATIONS.md](OPERATIONS.md); nothing here is needed for that.

## Versions

A release's version is its tag, by date: `YYYY.MM.N`, N counting that month's releases from 0 (`2026.11.0`,
`2026.11.1`, then `2026.12.0`). loam ships features, not an API with compatibility promises, so the version says when,
not what. It is the image's `LOAM_REVISION`: Settings → About shows it and links to the source at that tag, and
`/health` answers it (`{"version": "2026.11.0"}`; a checkout's image answers its commit). A release install's About also says when a newer release is out, once a day from GitHub's latest release, with the steps of its `actions.txt` for every version after its own ([ADR 0069](adr/0069-a-daily-check-for-a-newer-release.md)).

## Cutting a release

From a checkout of the public repository, on a commit of `main` whose CI is green. One command tags the newest `main`
with the next version for this month and pushes the tag:

```bash
git fetch --tags origin && tag=$(python3 scripts/release.py next) && git tag -a "$tag" -m "loam $tag" origin/main && git push origin "$tag"
```

The push starts [release.yml](../.github/workflows/release.yml), on GitHub's runners only:

1. **The tag is checked before anything is built:** it must be a version (`scripts/release.py check`, which also gives
   the image's name, `ghcr.io/<owner>/loam` in lower case), its commit must be on `main`, and no published Release may
   have it already. A tag that starts with a digit and isn't a version fails the run out loud.
2. **The image,** loam's only (the agent runner is never published: each host builds its own from `runner/Dockerfile`,
   with only the runtimes it chose), for `linux/amd64` and `linux/arm64`, with `LOAM_REVISION` set to the version. It
   is pushed as `ghcr.io/<owner>/loam:<version>`, with an SBOM and the build's provenance as attestations in its index,
   then **signed keyless with cosign** (the run's own identity, no key to keep), and the signature verified. Only then
   does `:latest` move to it, so `:latest` is never an image without its signature.
3. **The GitHub Release,** published only once every asset is up: `compose.yml` with its image pinned to this version;
   `install.sh`, `update.sh`, `uninstall.sh`, `reset-totp.sh`, `reset-password.sh` and `unlock.sh` from `install/`,
   stamped with the repository (and `install.sh` with this version), and `runner/` as `runner.tar.gz`, which those
   scripts download
   ([ADR 0048](adr/0048-standalone-install-scripts.md));
   the image's licence notices (`loam-<version>-licences.tar.gz`); and notes generated from the pull requests merged
   since the last release, under the command that installs it, the image's digest and how to verify it.

The workflow asks for nothing it doesn't use: no permission by default; the image job may read the code, write
packages and get an OIDC token for cosign; the release job may write the Release and read packages. No secret but the
run's own `GITHUB_TOKEN`; every action is pinned by its commit, and cosign, the SBOM's scanner, QEMU's and BuildKit's
images by digest.

A failed run is safe to run again (Actions → the run → Re-run failed jobs): the image is pushed again under its
version, and a draft Release it left is replaced. A published Release with that tag stops the run before it builds: a
version is never released twice. To redo one, release the next version.

## Checking a release

Each release's notes give the exact commands for its version's digest. For the newest release, `:latest`:

```bash
cosign verify ghcr.io/adaptivespace/loam:latest --certificate-identity-regexp '^https://github.com/adaptivespace/loam/[.]github/workflows/release[.]yml@refs/tags/' --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

```bash
docker buildx imagetools inspect ghcr.io/adaptivespace/loam:latest --format '{{ json .SBOM }}'
```

## Licence notices

A compatible licence (`make licences`, `scripts/licence_check.py`) isn't enough: MIT, BSD, ISC and Apache-2.0 want
their notices to travel with every copy, and OFL-1.1 its text with the fonts. Every image, released or built by
`make deploy`, carries them in `/usr/share/licenses/loam/`: loam's `LICENSE`, a `NOTICE` listing each component with
its version and licence, and a folder of texts per component. `scripts/notices.py` collects them while the image is
built (the Dockerfile's `notices` stage): each Python package in the image's venv, each npm package the SPA's build
bundled (it lists them, `web/vite.config.ts`), the two fonts' OFL, and Caddy's licence.

A package that carries no licence text of its own gets one in `scripts/licence-texts/<ecosystem>-<name>.txt`, copied by
hand from its source with a line saying where from. Without either, the build stops, and so does `make licences`
(in `make test-gate`, so in CI), which also refuses such a text once nothing needs it.

## Once, before the first release

In the public repository, as an admin of it. Each is one command, but the first:

1. **Immutable releases:** once published, a Release's assets and its tag can't change, so a version's `compose.yml`,
   scripts and notices are the ones it shipped with (release.yml uploads to a draft and publishes last, which this allows):
   ```bash
   gh api -X PUT repos/adaptivespace/loam/immutable-releases
   ```
2. **Only admins create, move or delete a tag,** so nobody else can start a release, and no version's tag moves:
   ```bash
   gh api -X POST repos/adaptivespace/loam/rulesets --input - <<'JSON'
   {"name": "Tags: admins only", "target": "tag", "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
    "rules": [{"type": "creation"}, {"type": "update"}, {"type": "deletion"}],
    "bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]}
   JSON
   ```
3. **Workflows read by default;** release.yml asks for more per job:
   ```bash
   gh api -X PUT repos/adaptivespace/loam/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
   ```
4. **By hand, after the first release's run:** Packages → loam → Package settings → visibility **Public** (a new
   package is private; GitHub has no API for this), and Manage Actions access lists this repository with **Write**
   (GitHub links the package to the repository that pushed it with `GITHUB_TOKEN`). Until then nobody but the
   repository's members can pull it.
