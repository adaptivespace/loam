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
3. **The GitHub Release,** published only once every asset is up: `compose.yml` with its image pinned to this version
   and its digest (a tag moved later can't change what an install runs);
   `install.sh`, `update.sh`, `uninstall.sh`, `reset-totp.sh`, `reset-password.sh` and `unlock.sh` from `install/`,
   stamped with the repository (and `install.sh` with this version), and `runner/` as `runner.tar.gz`, which those
   scripts download
   ([ADR 0048](adr/0048-standalone-install-scripts.md));
   the image's licence notices (`loam-<version>-licences.tar.gz`); `actions.txt`, the steps an update needs from whoever
   updates ([below](#steps-an-update-needs-from-you)); and notes generated from the pull requests merged since the last
   release, under this release's steps (**Action needed**), the command that installs it, the image's digest and how to
   verify it.
4. **`SHA256SUMS` of every asset, signed keyless** as the image is (`SHA256SUMS.sigstore.json`), and verified before the
   Release is published exactly as `install.sh` and `update.sh` verify it: signed by
   `https://github.com/<owner>/loam/.github/workflows/release.yml@refs/tags/<version>`, issued by GitHub Actions. They
   run cosign as its image pinned by digest, then check each download against the sums, and refuse a release they
   can't check (Sigstore out of reach included). That identity is a contract with every installed `update.sh`
   (`tests/test_install.py`): renaming the workflow, releasing from another ref or moving the repository makes every
   install refuse the releases after it. So is cosign's version: an install that hasn't updated verifies with the
   cosign its scripts pin (`COSIGN` in `install/`), so the bundles release.yml's cosign (`COSIGN_VERSION`) writes must
   stay verifiable by the oldest of those still in use. Bump either with care, the scripts' first, and the signer only
   once their cosign reads its bundles.

The workflow asks for nothing it doesn't use: no permission by default; the image job may read the code, write
packages and get an OIDC token for cosign; the release job may write the Release, read packages and get an OIDC
token for cosign, to sign `SHA256SUMS`. No secret but the run's own `GITHUB_TOKEN`; every action is pinned by its
commit, and cosign, the SBOM's scanner, QEMU's and BuildKit's images by digest.

A failed run is safe to run again (Actions → the run → Re-run failed jobs): the image is pushed again under its
version, and a draft Release it left is replaced. A published Release with that tag stops the run before it builds: a
version is never released twice. To redo one, release the next version.

## Steps an update needs from you

Some updates need a step from whoever updates that no script can take for them: a setting in `.env` to change first,
say. The pull request that makes such a step needed adds it, in the same pull request, as a file of its own in
`install/actions/`: a short name for it, `.txt`, and the step in one line of plain words, written for someone who
installed from a release (`~/loam/.env`), saying what to do and why. `tests/test_release.py` checks each is one line.
A step's file keeps its name once it's merged: renamed, it would be a new step of the next release. Its text is the one
its release shipped; a later change to it ships with no release.

Nothing is needed at release time. The release job checks out every tag, and `scripts/release.py actions` gives each
step to the first release whose tag has its file: in that tag's tree, and in no earlier version's. It
writes the Release's `actions.txt`, which holds the steps of every release up to this one, so one download says what
an update across skipped releases needs:

```text
2026.12.3
…

2026.12.1
If Cloudflare sits in front of a reverse proxy of yours …
```

A block per release with steps, newest first, separated by one empty line: the version, then a step a line. A release
without steps has no block, so a release with none at all ships an empty `actions.txt`; only `2026.12.0`, from before
it, has no such asset. A step is never a line that is a version, which would read as the next block's. This release's
own steps are also the top of its notes, under **Action needed**.

`update.sh` reads the `actions.txt` of the release it moves to, shows the steps of every release after the one installed
up to it, the oldest first, and asks whether they're done before it changes anything. Without a terminal it stops,
unless `--steps-done` says they are. An install of `2026.12.0` runs the `update.sh` it had at its first update, which
doesn't show them: INSTALL.md says what it reads instead.

## Checking a release

Each release's notes give the exact commands for its version's digest. For the newest release, `:latest`:

```bash
cosign verify ghcr.io/adaptivespace/loam:latest --certificate-identity-regexp '^https://github.com/adaptivespace/loam/[.]github/workflows/release[.]yml@refs/tags/' --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

```bash
docker buildx imagetools inspect ghcr.io/adaptivespace/loam:latest --format '{{ json .SBOM }}'
```

A release's assets, every one downloaded beside its `SHA256SUMS` and `SHA256SUMS.sigstore.json`, with `v` set to that
release's version: the identity names its tag exactly, as `install.sh` and `update.sh` check it, so another release's
signed sums don't pass (its notes give the command with its version in place):

```bash
cosign verify-blob SHA256SUMS --bundle SHA256SUMS.sigstore.json --certificate-identity "https://github.com/adaptivespace/loam/.github/workflows/release.yml@refs/tags/$v" --certificate-oidc-issuer https://token.actions.githubusercontent.com && shasum -a 256 -c SHA256SUMS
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
