# 0039 — Your chief of staff as a placeholder that Settings fills

- **Context:** the worker souls (dispatch; the curator) report what needs the owner to the owner's chief of staff, the agent that talks to them: they file one goal for it per run, assigned by its name, and say "you report to …". That name was the owner's own agent's, written into the souls, the README and the docs. Titan becomes a public product, and nothing personal ships in it: the chief of staff has to be configuration.
- **Facing:**
  - **Nothing personal in the repository,** and the souls still usable as they are by anyone who pastes them in.
  - **No wrong assignee, ever:** a report must reach the agent the owner means or no agent at all, never a guess.
  - **Visible when it's missing,** without failing the run: dispatch's and the curator's main work doesn't need the chief of staff, only their reports do.
  - **The owner's instance unchanged,** with no manual step: its souls keep working, and the new ones report where the old ones did.
- **We decided for:**
  - **One placeholder, `{{chief_of_staff}}`,** in the soul's text. Titan replaces it with the agent's name (`agents.fill`), which is also what a goal is assigned by (`assignee` takes a name, any case). One placeholder is enough: an agent's handle and its name are the same thing in Titan.
  - **Filled when a run fetches its bundle** (`runs.render`) and in an export (`GET /agents/{id}/export`), not when the soul is saved: the stored soul and its versions keep the placeholder, so a rename of the chief of staff or another pick needs no soul edited and no new version.
  - **The pick on the owner's row** (`owner.chief_of_staff_id`, migration 83), as `review_daily` is: it's the owner's setting, not part of any agent's definition. `GET /ui/api/agents` answers it, `PUT /ui/api/agents/chief-of-staff` sets it (a live agent or `null`), and **Settings → Agents** has the picker under the list. A deleted agent counts as none.
  - **None picked: the placeholder stays as written.** A goal assigned to `{{chief_of_staff}}` is refused (`422`, no such agent), the soul's own rule makes the run say so in its last line, and Settings → Agents warns, naming each agent whose soul uses it, until one is picked. No agent's name may hold `{{` or `}}` (`422`), so none can be named like the placeholder and take the reports.
  - **The owner's instance, by data:** migration 83 picks the one live agent that some other live agent's soul assigns its reports to by name, as the souls did before the placeholder (`` `assignee` `<name>` ``). None, or more than one: none is picked, and the warning shows. The migration names no agent. The souls already in the owner's database still carry the literal name, so they behave exactly as before until the new ones are pasted in; by then the pick is made. `scripts/deploy.sh` ends with `titan chief-of-staff`'s line, "Chief of staff: <name>" or "none picked" with whose reports wait, so a miss shows at the deploy, not first as a refused report.
- **And neglected:**
  - **A Jinja-style template language for souls:** one fixed placeholder is all the souls need (YAGNI).
  - **A flag on the agent** (`is_chief`): agent fields are versioned and restored, and a restore must not move the owner's pick.
  - **Refusing to start a run while a soul's placeholder is unresolved:** the worker's main job would stop for want of a reporting line.
  - **Falling back to the owner (an unassigned goal) when none is picked:** silent, and the souls say they don't talk to the owner.
  - **Filling the placeholder when the soul is saved:** the pick would be frozen into every version, and a rename would leave old names in souls.
  - **A manual step for the owner to pick it by hand:** the migration finds it from what the souls already say.
- **To achieve:** souls that name no one; the owner picks their chief of staff once, in Settings; a run reports to the agent picked, or visibly to no one; the owner's instance picks itself at deploy.
- **Accepting that:**
  - **The pick isn't checked against private data:** a chief of staff that doesn't read private data makes Titan refuse a restricted worker's goal for it (`403 delegation`), as with any assignee; the run says so.
  - **The migration's match is textual:** a soul that names its chief of staff any other way picks none, and the owner picks it in Settings. It folds only ASCII case (SQLite's `lower()`), so a name with other letters matches only as written.
  - **Other placeholders in souls** (`{{…}}`) are left as written; only this one is filled.

Status: accepted; implemented in the persona PR.

**Amendment (2026-11-18):** the souls left the product. They are the owner's configuration, pasted into Settings and kept outside the repository; the placeholder works the same for any soul.
