# 0052 — Ten recovery codes, hashed with argon2id, each one login in place of the 6-digit code

- **Context:** loam's first run (section 2; the owner's decision 3 of 2026-11-14): there's no email reset, so an owner who loses the phone with their authenticator could only get back in with `scripts/reset-totp.sh`, a command on the computer loam runs on. Someone who isn't technical needs a way back in from the browser. Setup (ADR 0050) ends with the account and the authenticator; logins are password and 6-digit code, with lockouts per address and per account (`loam.auth._lockout`).
- **Facing:**
  - **A way back in that is no weaker than the authenticator:** a code must be as hard to guess, and stay a second factor beside the password.
  - **Nothing usable kept:** a database backup, or someone reading the database, must not learn a code.
  - **Seen, not silent:** a login with a code must stand out in the audit and to the owner.
  - **The owner's instance unchanged:** it was set up before codes existed.
- **We decided for:**
  - **10 codes, 12 characters each,** from `23456789abcdefghjkmnpqrstuvwxyz` (no 0, 1, i, l or o), shown as `xxxx-xxxx-xxxx`: about 59 bits each, from `secrets`. Typed codes are read without spaces or dashes and in any case.
  - **Stored as argon2id hashes, at a light cost of their own** (`loam.auth.code_hasher`: t=1, m=8 MiB, p=1, about 2 ms a hash), in `recovery_code` (migration 0105), one row each with when its set was made and when it was used. The codes are shown once: in setup's finish answer, and in the answer that makes a new set. `/ui/api/` answers are `no-store`; nothing else ever returns a code or a hash.
  - **A code replaces the 6-digit code, never the password:** the login takes `recovery_code` in place of `code`. Every unused code is checked, and dummy hashes make up a full set, whichever matched and however many are left, so the time taken says neither. argon2's verify compares in constant time. A match is used up by one conditional `UPDATE … WHERE used_at IS NULL`: two logins racing with one code let one in, and a used code never works again.
  - **Rate-limited and audited as the login is:** the same lockouts count wrong codes; each attempt with a code is marked in `login_attempt.recovery` (migration 0105), whatever its outcome; a login with a code logs a WARNING with how many are left, never the code; its answer says how many are left, which the login page tells the owner.
  - **A new set from Settings → Sessions** needs a session and a fresh 6-digit code (its step claimed, so it can't be replayed). Wrong codes count against the lockouts. The set before is deleted in the same transaction as the new one is stored. Settings shows how many are left, when the set was made and when one was last used.
  - **The owner's instance gets an empty set:** the migration adds the table and nothing else. Its login is unchanged; Settings says there are no codes yet and makes them on request.
- **And neglected:**
  - **Codes encrypted with `LOAM_TOTP_KEY`,** as the TOTP secret is: then whoever holds the database and `.env` holds the codes. A hash holds nothing usable.
  - **A fast hash (sha256) of a long code:** 59 bits is plenty against guesses through the login, but a stolen database would be checked offline at GPU speed. A memory-hard hash, even a light one, keeps 2^59 guesses per code far out of reach.
  - **The password's argon2 parameters for the codes:** a login with a code checks a whole set, eleven verifications in all with the password's. The lockouts key on the address and the typed username, so a caller who varies both is bounded by neither, and about forty requests in parallel from one address each pay the full cost before the first failure is recorded: a cheap way to make loam's one process work for seconds. The codes are random, not chosen by a person, and need no password's cost.
  - **A code that names its row (an id prefix), so one hash is checked:** a code's shape would say more than it needs to, for a saving that matters only to an attacker the lockouts stop anyway.
  - **Codes kept after a new set, marked replaced:** nothing reads them; the login audit keeps what happened.
  - **Ending the authenticator when a code is used, or forcing a new one:** the owner may still have the phone (a code used on a borrowed computer). The login page says how many are left and where a new set is made; `scripts/reset-totp.sh` stays the way to a new authenticator.
- **To achieve:** an owner who lost their phone logs in from the browser with the password and one code, once; someone who reads the database learns no code; every use shows in the log, in the audit and in Settings; the owner's instance logs in as before.
- **Accepting that:**
  - **A login with a code costs what one with the password does, plus about 20 ms:** the password's verification at its own cost, and ten light ones for the set, dummies included. That is the bound, not the lockouts: they key on the address and the typed username, so a caller who varies both, or sends many requests at once, is held back by neither, here as at any login. Making a set costs ten light hashes.
  - **The codes are as safe as where the owner keeps them:** loam can only say so, and ask them to confirm they saved them.
  - **A login with a code is marked in the audit, not on the session:** Settings → Sessions shows when a code was last used, not which session it opened.
  - **No new set is forced when few are left:** the login page and Settings say how many there are.

Status: accepted; implemented in the second slice.
