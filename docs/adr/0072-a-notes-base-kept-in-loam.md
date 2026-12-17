# 0072 — A notes base kept in loam, with no git host

- **Context:** notes needed a git repository on another server and an access token (ADR 0019), which is a lot to ask of someone who only wants to write something down (#97). loam now keeps a notes base of its own (#88): the same editor, wikilinks, search, history, images, sharing and agent access, with nothing to connect. Git vaults stay, as an option.
- **Facing:**
  - **It's the only copy.** A git vault's clone can be thrown away and cloned again, and loam does that whenever it's in doubt. Here the same step would delete someone's notes.
  - **Everything that works on a vault works on it,** without a second kind of notes to build and keep right.
  - **A saved note is saved:** it survives a crash and a power cut, and the index follows it.
  - **Simple:** no address, no token, no code.
  - **Git vaults behave as they did.**
- **We decided for:**
  - **A `local` mode of the `vault` kind,** not a kind of its own: `config.local`, with no `url` and no `branch`, and no secret (`secrets_for`). Its repository is at `/data/vaults/<integration id>`, as a vault's clone is. A write is a commit, as before, and there it ends: no fetch, no push, no request. Discover answers one source, "kept in loam"; Test says whether the repository is there and reads.
  - **Ready when it's made:** there's no login to test and nothing to find, so `POST /integrations` makes its source and switches it on in the same write, and its first sync starts. It starts `restricted`, like any vault, so nothing in it needs the 6-digit code. One per loam, checked inside the write that makes it (`check_new`).
  - **The repository is made once:** by the first sync, when the source has no cursor and there's no folder; aside, with a first commit (git has no HEAD, history or bundle without one), then moved in whole. Any later sync finds a cursor, so a folder that isn't there is an error, never a reason to make an empty one. A write before the first sync is refused for the moment.
  - **What's wrong with it is said, and nothing is touched.** Before anything that changes the folder, loam checks it's there, is its own, and has a branch whose commit reads (`Repo.whole`). Otherwise the source needs attention, names the folder, and the files stay. The check comes before the settling of a dead run's leftovers (ADR 0019), because `git reset --hard` in a repository whose branch file was emptied (a power cut) succeeds and empties the working tree. Settling also removes the branch's own stale lock, which a git vault gets rid of by cloning again. git looks for a repository no further up than the folder, so a damaged one is never taken for part of the checkout loam's data may sit in.
  - **No vault clones over it.** The repository carries a mark of its own, the file `.git/loam-only-copy`, and `clone()` refuses a folder that has it, whatever the configuration says. It matters after a restore of a database from before the base was made: that database gives the base's id, and so its folder, to the next source made. That source needs attention and says why; deleting it leaves the folder. A notes base made then finds its notes again.
  - **It can't be switched** to a git vault, or a git vault to it, by editing its settings (`reconfigured`): the next sync would clone over it.
  - **Deleting it** takes its name, typed, which the server checks too; the page says how many notes go. Deleting a git vault stays as it is.
  - **On disk when it's answered:** `core.fsync=added` on its git commands only. git's default (the same in 2.39 and in 2.47, Debian 13's) syncs packs and what's derived from them, not the loose objects and branches a commit writes. `added` is those and the index.
  - **A write moves the source's cursor** to its commit, in the database write that stores what it changed (`core.Written.cursor`), so the database says which commit it's of. Only a pull moved it before. It moves **only from the commit's parent**: after a crash between a commit and its database write the cursor is behind, and a later write that moved it would carry it past a change the index never got. Then it stays, and the next pull lists everything since. The same while a full listing is due (other hidden paths).
  - **The 5-minute sync stays.** It asks no one, and repairs the index after a crash or a restore. So the kind isn't marked `local` as the Reader's library is (`core.is_local`): those are never scheduled.
- **Amends ADR 0019:** a vault may have no remote.
- **And neglected:**
  - **A kind of its own, or notes in the database:** a second write path, index, history and search for the same notes; history would have to be built.
  - **A bare repository on loam's own disk as the remote:** the code would stay as it is, with two copies on one disk to keep in step, and the clone-again paths still running beside the only copy.
  - **Repairing a damaged repository** (`git fsck`, the reflog): loam would be guessing with the only copy. The backup is the repair (#89).
  - **The database's unique index for "one per loam":** a migration for what one check inside the write already says.
  - **Linking it to a git host later:** nobody needs it yet; adding a git vault beside it works.
- **To achieve:** notes from the first minute; every path that can delete or replace a vault's folder stops before this one; tests/test_vault_local.py, which also runs the vaults' own tests of writes, renames, conflicts, history and search on it, with a git that fails on any command that reaches for a network.
- **Accepting that:**
  - **Until its backup comes (#89), these notes are in no backup,** so the two are released together.
  - **A damaged repository waits for you:** loam says where it is, and does nothing more.
  - **One pathological start:** a source made after such a restore may find a git vault's old clone in its folder. It needs attention rather than clearing it; deleted and added again, it gets a new folder.
  - **A write costs a few more git commands and disk syncs** than a git vault's, and no network.

Status: accepted; implemented in #88. The easy way in from the Notes page is #90.
