// The walkthrough after the account: About you, then Done with a first goal. The server keeps how far
// the owner got (GET /ui/api/walkthrough, loam.instance), so App opens it at the first step still to do, after any
// login on any device. About you keeps no data of its own: the name and what to call you are two entries of USER.md
// (loam/user_md.py), where loam keeps who you are for your agents, and the zone is the timezone setting (ADR 0059).
// Settings → Setup lists the same steps as "Finish setting up loam" (CHECKLIST): one not done is left, and opens its
// screen again. A later step is a name in StepName and in loam.instance.STEPS, a screen in Walkthrough.svelte, and its
// words in CHECKLIST: nothing else changes shape. The integrations (your calendar, then your mail, the Reader's mailbox,
// notes) are the checklist's only (`walkthrough: false`, ADR 0060): the walkthrough after a login never opens them, and
// the server answers each done while one of its kind works. Each has a screen of its own (CalendarStep.svelte,
// MailStep.svelte, ReaderInboxStep.svelte, NotesStep.svelte), sharing its form (ConnectForm.svelte). Agents, the last
// (AgentsStep.svelte, loam.agent_setup), are done once a subscription is there and a chief of staff is picked, and
// `unavailable` while the agent runner isn't set up on this computer: shown, with where it's done, and never left.
// Backups (Backups.svelte, loam.backups) are done while the last backup loam took worked, and `unavailable` while
// no backup folder is mounted; their screen is Settings → Backups' own, which stays there once they're done.

export type StepName = 'about_you' | 'first_goal' | 'calendar' | 'mail' | 'reader_inbox' | 'notes' | 'agents' | 'backups';
/** `walkthrough`: false for an item of Settings' checklist only, which the walkthrough after a login never opens.
 *  `waiting`: connected, and waiting for you elsewhere (CHECKLIST's `waiting` says where), so Do it now has nothing to do.
 *  `unavailable`: it can't be done from here (CHECKLIST's `unavailable` says why and where), so it isn't left. */
export type Step = { step: StepName; state: 'done' | 'skipped' | 'waiting' | 'unavailable' | null; walkthrough?: boolean };
export type AboutYou = { name: string; address: string };

/** Each step on Settings' checklist ("Finish setting up loam"): its name there, and one line on what it sets. An item
 *  that can be `waiting` says what for, and where it's done (`waiting`, `where`, `href`); one that can be `unavailable`,
 *  why, and the install guide's section that sets it up (`unavailable`, `where`, `section`). */
type Item = {
  label: string; what: string; waiting?: { said: string; where: string; href: string };
  unavailable?: { said: string; where: string; section: string };
};
export const CHECKLIST: Record<StepName, Item> = {
  about_you: { label: 'About you', what: 'Your name, what loam should call you, and your timezone.' },
  first_goal: { label: 'A first goal', what: 'Something you want to get done today, on your board.' },
  calendar: { label: 'Your calendar', what: 'Your events beside your goals, from a link to your calendar or your calendar account.' },
  mail: { label: 'Your mail', what: 'Your mailbox, for agents you allow to read. loam never sends from it.' },
  reader_inbox: {
    label: 'The Reader’s mailbox', what: 'An address you subscribe newsletters with; loam reads them into the Reader.',
    // the guard (the owner, 2026-11-27): done only once you confirm its mails may be imported and deleted
    waiting: { said: 'Connected. loam reads nothing from it until you confirm there that its mails may be imported and deleted.',
               where: 'Confirm in the Reader’s settings', href: '#/reader/settings' },
  },
  notes: { label: 'Your notes', what: 'A git repository of your Markdown notes, such as an Obsidian vault, that loam reads and writes.' },
  agents: {
    label: 'Agents', what: 'Your Claude or ChatGPT subscription, and the agent your other agents report to.',
    // loam.agent_setup.here: the runner built on this computer and its orchestrator answering, set up there
    unavailable: { said: 'Agents take on tasks for you, on your own Claude or ChatGPT subscription. They’re set up on the computer loam runs on, and aren’t yet: the install guide shows how.',
                   where: 'Agents, in the install guide', section: 'agents-optional' },
  },
  backups: {
    label: 'Backups', what: 'A copy of your data every night, into a folder on the computer loam runs on.',
    // loam.backups.folder: LOAM_BACKUP_DIR, mounted at /backups (install.sh asks for it)
    unavailable: { said: 'No backup folder is set, so loam can’t back itself up. On the computer loam runs on, install.sh asks for one, and loam then copies your data there every night.',
                   where: 'Backups, in the install guide', section: 'backups-and-restore' },
  },
};

const NAMES: readonly string[] = Object.keys(CHECKLIST); // every StepName: Record makes CHECKLIST name them all

/** The steps this page knows: one a newer loam added (a page left open across an update) waits for the next load. */
export const known = (steps: Step[]) => steps.filter((s) => NAMES.includes(s.step));

/** The walkthrough's own steps, in order: not the checklist's only items. */
export const inWalkthrough = (steps: Step[]) => steps.filter((s) => s.walkthrough !== false);

/** The first of the walkthrough's steps neither done nor skipped: where it opens. null once it's over. */
export const nextStep = (steps: Step[]): StepName | null => inWalkthrough(steps).find((s) => !s.state)?.step ?? null;

/** What's left to set up, in order: every step not done, skipped or still to do. One that can't be done from here isn't. */
export const left = (steps: Step[]) => steps.filter((s) => s.state !== 'done' && s.state !== 'unavailable');

// The two entries' starts. staff-engineer: About you finds its entries by these words, so one the owner rewords in
// User & Memory is no longer About you's: saving About you again adds a new one beside it. Rare, and visible there.
const STARTS: Record<keyof AboutYou, string> = { name: 'Name: ', address: 'Likes to be called: ' };
const BLANK = /\n[ \t]*\n/; // what separates two entries, as loam.user_md's _BLANK
const KEYS = ['name', 'address'] as const;

const entries = (body: string) => body.split(BLANK).map((e) => e.trim()).filter(Boolean);
const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim(); // as an entry an agent reads

/** What USER.md says of your name and what to call you: the first line of the entry that starts with its words ('' for
 *  none). Lines the owner added under it in User & Memory aren't part of it. */
export function aboutYouOf(body: string): AboutYou {
  const all = entries(body);
  const of = (start: string) => all.find((e) => e.startsWith(start))?.split('\n')[0].slice(start.length).trim() ?? '';
  return { name: of(STARTS.name), address: of(STARTS.address) };
}

/** What the owner changed on the screen, against what it showed: only those are written, so a field left as it was
 *  never overwrites what USER.md says now (another device, or an agent, may have changed it meanwhile). */
export function edits(about: AboutYou, shown: AboutYou): Partial<AboutYou> {
  return Object.fromEntries(KEYS.filter((k) => oneLine(about[k]) !== oneLine(shown[k])).map((k) => [k, oneLine(about[k])]));
}

/** USER.md with these edits: each entry's first line replaced where it is (the lines under it kept), added at the end,
 *  or removed when it's empty now. Every other entry stays as it is. */
export function withAboutYou(body: string, change: Partial<AboutYou>): string {
  const all = entries(body);
  for (const key of KEYS) {
    const value = change[key];
    if (value === undefined) continue;
    const at = all.findIndex((e) => e.startsWith(STARTS[key]));
    const rest = at < 0 ? [] : all[at].split('\n').slice(1);
    // trimmed: the lines left when the first goes mustn't start indented (Markdown would read a code block)
    const entry = [...(value ? [STARTS[key] + value] : []), ...rest].join('\n').trim();
    if (at < 0) {
      if (entry) all.push(entry);
    } else if (entry) all[at] = entry;
    else all.splice(at, 1);
  }
  return all.join('\n\n');
}

/** The zone About you suggests: the one loam has, once it's other than the default; else this browser's. */
export function suggestedZone(saved: string, browser = Intl.DateTimeFormat().resolvedOptions().timeZone): string {
  // staff-engineer: GET /timezone can't tell UTC saved on purpose from none saved, so a UTC owner is offered the
  // browser's zone again on a second visit. The upgrade, if it matters, is the API saying whether a zone is stored.
  return saved !== 'UTC' ? saved : browser || 'UTC';
}
