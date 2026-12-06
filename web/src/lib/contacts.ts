// Contacts: a person, their details, the context of the relationship and a history, with the planner's tags.

export type Contact = {
  id: string; name: string; email: string | null; phone: string | null; company: string | null; role: string | null;
  context_md: string; tags: string[]; last_contact: string | null; entry_count: number; sourced_count: number;
  created_at: string; modified_at: string; created_by: string; created_by_id: number; modified_by: string;
};
// Where an agent read a contact moment. `link` (your session only) opens it; a goal opens on the board by its id.
export type Source =
  | { kind: 'note'; vault_id: number; path: string; sha: string }
  | { kind: 'meeting'; id: string }
  | { kind: 'message'; id: number }
  | { kind: 'goal'; id: string };
export type Entry = {
  id: string; contact_id: string; day: string; text: string; author: string; author_id: number; created_at: string; edited_at: string | null;
  source: Source | null; link?: string | null;
  /** Why it opens nowhere, your session only: a note, a meeting's note or a message loam doesn't have. */
  unlinked?: string | null;
};
/** A contact decision waiting in your Inbox (ADR 0065). Every word an agent wrote in one is shown as text. */
type Decision = { id: number; author: string; author_id: number; created_at: string; note: string | null; settled_at: string | null };
/** A moment an agent left to you: its name could be more than one contact. */
export type MatchReview = Decision & {
  kind: 'match'; name: string; email: string | null; company: string | null; text: string; day: string; tag: 'work' | 'personal';
  source: Source; link: string | null; candidates: Contact[]; outcome: 'added' | 'created' | 'ignored' | null; contact_id: string | null;
};
export type Field = 'name' | 'email' | 'phone' | 'company' | 'role' | 'context_md' | 'tags';
type Value = string | string[] | null;
/** An agent's change that overwrites or removes, held for you: each field before → after, and what it holds `now`. */
export type ChangeReview = Decision & {
  kind: 'change'; subject_id: string; contact: { id: string; name: string } | null; stale: boolean;
  /** The fields that no longer hold what they held when the agent asked: loam's, which makes it `stale`. */
  changed_since: Field[];
  changes: { field: Field; before: Value; after: Value; now: Value }[]; outcome: 'applied' | 'dismissed' | 'stale' | null;
};
/** Two contacts that may be one person (ADR 0065 §4): loam's check (`rule`, `author` "loam") or an agent's
 *  `reason`, as text. Merge… opens the merge view with it; Not the same refuses the pair for good. */
export type MergeReview = Decision & {
  kind: 'merge'; subject_id: string; other_id: string; rule: 'email' | 'name' | null; reason: string | null;
  contacts: (Pick<Contact, 'id' | 'name' | 'email' | 'company' | 'role' | 'last_contact' | 'created_by' | 'created_by_id'> | null)[];
  outcome: 'merged' | 'dismissed' | 'stale' | null; contact_id: string | null;
};
export type Review = MatchReview | ChangeReview | MergeReview;

/** What a suggested merge asks: "Same person? Sam Lee · Samantha Lee". */
export const mergeTitle = (r: Pick<MergeReview, 'contacts'>) =>
  `Same person? ${r.contacts.map((c) => c?.name ?? 'a deleted contact').join(' · ')}`;

/** Why it was suggested: loam's rule in words ("Same email", "Close names at Example AG"), or the agent's reason. */
export function mergeWhy(r: Pick<MergeReview, 'rule' | 'reason' | 'contacts'>): string {
  if (r.rule === 'email') return 'Same email';
  if (r.rule === 'name') return `Close names at ${r.contacts.find((c) => c?.company)?.company ?? 'the same company'}`;
  return r.reason ?? '';
}

/** The merge view for a suggestion in your Inbox: its pair, with its decision, so merging settles it. */
export const mergeAddress = (r: Pick<MergeReview, 'id' | 'subject_id' | 'other_id'>) => `#/contacts/${r.subject_id}/merge/${r.other_id}/review/${r.id}`;
export type Draft = Pick<Contact, 'name' | 'email' | 'phone' | 'company' | 'role' | 'context_md' | 'tags'>;

export const EMPTY: Draft = { name: '', email: '', phone: '', company: '', role: '', context_md: '', tags: [] };

/** A contact's form values: empty strings where loam has none. */
export const draftOf = (c: Contact): Draft => ({
  name: c.name, email: c.email ?? '', phone: c.phone ?? '', company: c.company ?? '', role: c.role ?? '', context_md: c.context_md, tags: [...c.tags],
});

/** Who made the contact, when an agent did: "created by curator"; '' for yours. */
export const createdBy = (c: Pick<Contact, 'created_by' | 'created_by_id'>) => (c.created_by_id === 0 ? '' : `created by ${c.created_by}`);

/** A source, as its link reads: the note's name without .md, "a meeting", "a message", "a goal". */
export function sourceLabel(s: Source): string {
  if (s.kind === 'note') return (s.path.split('/').pop() ?? s.path).replace(/\.md$/, '');
  return `a ${s.kind}`;
}

/** The question a review asks: Is “Ana N.” Ana Novak? Is “Ana” Ana Novak or Ana Petrović? Who is “Ana”? (none left). */
export function question(r: Pick<MatchReview, 'name' | 'candidates'>): string {
  const names = r.candidates.map((c) => c.name);
  if (!names.length) return `Who is “${r.name}”?`;
  return `Is “${r.name}” ${names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}` : names[0]}?`;
}

/** What tells a candidate from a namesake: its email, its company and role, then how long since you were in
 *  touch: "ana@example.org, Example AG · CFO, last contact 3 days ago", "no contact yet". */
export function candidateLine(c: Pick<Contact, 'company' | 'role' | 'email' | 'last_contact'>, today: string): string {
  const ago = since(c.last_contact, today);
  return [c.email, workLine(c), ago === 'no contact yet' ? ago : `last contact ${ago}`].filter(Boolean).join(', ');
}

/** What the agent gave beside the name: "ana@example.org · Example AG", either alone, or ''. */
export const givenLine = (r: Pick<MatchReview, 'email' | 'company'>) => [r.email, r.company].filter(Boolean).join(' · ');

/** A field as a held change names it. */
export const FIELD: Record<Field, string> = { name: 'name', email: 'email', phone: 'phone', company: 'company', role: 'role', context_md: 'context', tags: 'tags' };

const list = (words: string[]) => (words.length > 1 ? `${words.slice(0, -1).join(', ')} and ${words.at(-1)}` : words[0] ?? '');

/** What a held change asks: "Change Ana Novak's email and company"; its contact deleted: "Change a deleted contact's …". */
export const changeTitle = (r: Pick<ChangeReview, 'contact' | 'changes'>) =>
  `Change ${r.contact ? `${r.contact.name}’s` : 'a deleted contact’s'} ${list(r.changes.map((c) => FIELD[c.field]))}`;

/** A field's value as a change shows it: tags as #tags, nothing as "none". */
export const valueText = (v: Value) =>
  (Array.isArray(v) ? (v.length ? v.map((t) => `#${t}`).join(' ') : 'none') : v || 'none');

/** What a field that changed since holds now, in a few words: a context is only "different" (it may be long). */
export const nowText = (c: Pick<ChangeReview['changes'][number], 'field' | 'now'>) =>
  (c.field === 'context_md' ? 'the context is different' : `${FIELD[c.field]} ${valueText(c.now)}`);

/** A moment's old address on the Contacts page (#/contacts/review/<id>, before an earlier change) is its row in your Inbox now. */
export function contactsRedirect(hash: string): string | null {
  const id = hash.match(/^#\/contacts\/review\/(\d+)$/)?.[1];
  return id ? `#/inbox/review/${id}` : null;
}

/** The details a sheet saves (docs/UI.md, Contacts): a field the browser finds invalid (`invalid`: its message, by
 *  field) is left out, so the rest saves meanwhile, but only once you've changed it: a stored value the server took
 *  (an agent's) goes as it is. `why`: each one left out, by its label, in the browser's words: "Phone: …". */
export function saveable(d: Draft, loaded: Draft, invalid: Partial<Record<'email' | 'phone', string>>): { data: Partial<Draft>; why: string[] } {
  const data: Partial<Draft> = { ...d };
  const why: string[] = [];
  for (const [name, label] of [['email', 'Email'], ['phone', 'Phone']] as const) {
    const said = invalid[name];
    if (said === undefined || d[name] === loaded[name]) continue;
    delete data[name];
    why.push(`${label}: ${said}`);
  }
  return { data, why };
}

/** A row's initials (docs/UI.md, Contacts): the first character of the name's first two words, as written, upper case:
 *  "Ana Novak" → "AN", "Zoë" → "Z", "3M contact" → "3C"; '' for a blank name. By grapheme, so an accent written apart
 *  (NFD), a flag or a family emoji stays whole. */
const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
export function initials(name: string): string {
  return name.normalize('NFC').trim().split(/\s+/).filter(Boolean).slice(0, 2)
    .map((w) => graphemes.segment(w)[Symbol.iterator]().next().value?.segment ?? '').join('').toLocaleUpperCase();
}

/** "Company · Role", either alone, or '' with neither. */
export const workLine = (c: Pick<Contact, 'company' | 'role'>) => [c.company, c.role].filter(Boolean).join(' · ');

const DAY = 86_400_000;

/** How long since the last contact, for the list: "today", "yesterday", "3 days ago", "5 weeks ago", "4 months ago",
 *  "2 years ago", or "no contact yet". Both days are YYYY-MM-DD in loam's timezone. */
export function since(day: string | null, today: string): string {
  if (!day) return 'no contact yet';
  const days = Math.round((Date.parse(today) - Date.parse(day)) / DAY);
  if (days <= 0) return days === 0 ? 'today' : day; // a day still to come is shown as it is
  if (days === 1) return 'yesterday';
  const [n, unit] = days < 14 ? [days, 'day'] : days < 60 ? [Math.round(days / 7), 'week'] : days < 730 ? [Math.round(days / 30.44), 'month'] : [Math.round(days / 365.25), 'year'];
  return `${n} ${unit}s ago`;
}

/** The index letters, A to Z, then '#' for names that start with anything else. */
export const LETTERS = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ', '#'];

// Letters that keep their stroke without accents: filed under the letter they're read as.
const BASE: Record<string, string> = { Đ: 'D', Ð: 'D', Ł: 'L', Ø: 'O', Æ: 'A', Œ: 'O', Þ: 'T' };
const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

/** The letter a name is filed under: its first letter without accents (Č → C, Ö → O, Đ → D), else '#'. */
export function letterOf(name: string): string {
  const first = name.trim().normalize('NFD').replace(/\p{M}/gu, '').charAt(0).toLocaleUpperCase('en');
  const letter = BASE[first] ?? first;
  return LETTERS.includes(letter) ? letter : '#';
}

/** Contacts A–Z by name (accents and case aside, as a person reads it), grouped by letter, '#' last. */
export function byLetter<T extends Pick<Contact, 'name'>>(contacts: T[]): { letter: string; contacts: T[] }[] {
  const sorted = [...contacts].sort((a, b) => collator.compare(a.name, b.name));
  const groups = new Map<string, T[]>(LETTERS.map((l) => [l, []]));
  for (const c of sorted) groups.get(letterOf(c.name))!.push(c);
  return LETTERS.filter((l) => groups.get(l)!.length).map((letter) => ({ letter, contacts: groups.get(letter)! }));
}

/** Where the index jumps for `letter`: that letter's group, else the next one that has contacts, else the last before. */
export function jumpTarget(letter: string, present: string[]): string | null {
  const at = LETTERS.indexOf(letter);
  return present.find((l) => LETTERS.indexOf(l) >= at) ?? present.at(-1) ?? null;
}

/** Where the list picks up when you come back from a contact, given the list's ids then and now: that contact if
 *  it's still where it was (beside one of its neighbours then), else the nearest of those neighbours still there, the
 *  one below first. So a contact deleted, renamed to another letter, or moved to the top of Recent by a new entry leaves
 *  you where you were, not where it went. A contact that wasn't in the list then has no neighbours: only itself. */
export function anchorOf(before: string[], opened: string, after: string[]): string | null {
  const pos = new Map(after.map((id, i) => [id, i]));
  const at = before.indexOf(opened);
  const p = pos.get(opened);
  if (at < 0) return p === undefined ? null : opened;
  const beside = (n?: string) => p !== undefined && n !== undefined && pos.has(n) && Math.abs(pos.get(n)! - p) === 1;
  if (p !== undefined && (before.length === 1 || beside(before[at - 1]) || beside(before[at + 1]))) return opened;
  for (let d = 1; d < before.length; d++) {
    for (const n of [before[at + d], before[at - d]]) {
      if (n !== undefined && pos.has(n)) return n;
    }
  }
  return p === undefined ? null : opened; // its neighbours all gone: it's the place
}


// --- merging two contacts (ADR 0065) ---------------------------------------------------------------------------

/** The details a merge takes from one side or the other (the context is joined, the tags are both sides'). */
export const DETAILS = ['name', 'email', 'phone', 'company', 'role'] as const;
export type Detail = (typeof DETAILS)[number];
type DecisionKind = 'match' | 'change' | 'merge';
/** The merge view's start (GET /contacts/{id}/merge?other=): both contacts, which stays, each detail's side, by contact
 *  id, the joined context, and the decisions waiting in your Inbox that name either. */
export type MergePreview = {
  contacts: [Contact, Contact]; keep: string; fields: Record<Detail, string>; context_md: string; too_long: boolean;
  decisions: { id: number; kind: DecisionKind }[];
};
/** A merge into a contact that may still be undone (GET /contacts/{id}/merges): `refused`, why Undo can't be now. */
export type MergeRecord = { id: number; merged_at: string; removed_id: string; name: string; refused: string | null };
/** What an undo left as it was, and `message`, in words (POST /contact-merges/{id}/undo). */
export type UndoAnswer = {
  merge_id: number; undone_at: string; kept_id: string; restored_id: string; fields_kept: string[];
  entries_added_since: number; entries_deleted_since: number; message: string;
};

/** A contact's context at most (loam/contacts.py CONTEXT_BYTES and CONTEXT_CHARS): bytes as UTF-8, characters as code
 *  points, as the server counts them. */
export const CONTEXT_BYTES = 30_000;
export const CONTEXT_CHARS = 20_000;
const utf8 = new TextEncoder();
const n = (x: number) => x.toLocaleString('en');

/** How a joined context measures against those limits: "1,234 of 30,000 bytes", or what's over. */
export function contextSize(text: string): { over: boolean; said: string } {
  const bytes = utf8.encode(text).length;
  const chars = [...text].length;
  if (chars > CONTEXT_CHARS) return { over: true, said: `${n(chars)} characters: at most ${n(CONTEXT_CHARS)}. Shorten it to merge.` };
  if (bytes > CONTEXT_BYTES) return { over: true, said: `${n(bytes)} bytes: at most ${n(CONTEXT_BYTES)}. Shorten it to merge.` };
  return { over: false, said: `${n(bytes)} of ${n(CONTEXT_BYTES)} bytes` };
}

const MERGE_FIELDS: Field[] = ['name', 'email', 'phone', 'company', 'role', 'context_md', 'tags'];

/** What changed in the two contacts since the merge view showed them (a 412), each in words: "Sam Lee’s role and
 *  context changed"; "Sam Lee changed" when nothing shown did (its history, say). */
export function changesSince(shown: Contact[], now: Contact[]): string[] {
  return now.flatMap((c) => {
    const was = shown.find((s) => s.id === c.id);
    if (!was || was.modified_at === c.modified_at) return [];
    const fields = MERGE_FIELDS.filter((f) => JSON.stringify(was[f]) !== JSON.stringify(c[f])).map((f) => FIELD[f]);
    return [fields.length ? `${was.name}’s ${list(fields)} changed` : `${was.name} changed`];
  });
}

/** The decisions waiting in your Inbox that a merge touches, counted in words: "1 held change and 2 matches". */
export function decisionsLine(ds: { kind: DecisionKind }[]): string {
  const names: Record<DecisionKind, [string, string]> = { change: ['held change', 'held changes'], match: ['match', 'matches'], merge: ['suggested merge', 'suggested merges'] };
  return list((['change', 'match', 'merge'] as const).flatMap((k) => {
    const count = ds.filter((d) => d.kind === k).length;
    return count ? [`${count} ${names[k][count === 1 ? 0 : 1]}`] : [];
  }));
}

/** A value as the merge view offers it: "none" for nothing. */
export const sideText = (v: string | null) => v || 'none';

/** The contact whose heading takes the focus once its page has loaded: the one a merge kept, so the next step starts
 *  there (its toast's Undo is a Tab away). Read and cleared by the sheet. */
export const focusAfter: { heading: string | null } = { heading: null };

/** Looking again after a merge was refused (a 412): your choices kept wherever they still mean the same. A detail's
 *  side stays while neither contact's value of it changed; your context stays while neither contact's context changed;
 *  anything else goes back to loam's default for the contacts as they are now, and `said` names it. */
export function lookAgain(was: MergePreview, chose: { fields: Record<Detail, string>; context: string }, now: MergePreview):
  { fields: Record<Detail, string>; context: string; said: string } {
  const same = (f: Detail | 'context_md') => now.contacts.every((c) => was.contacts.find((o) => o.id === c.id)?.[f] === c[f]);
  const fields = { ...now.fields };
  const reset: string[] = [];
  for (const d of DETAILS) {
    if (same(d)) fields[d] = chose.fields[d];
    else reset.push(FIELD[d]);
  }
  const context = same('context_md') ? chose.context : now.context_md;
  if (!same('context_md')) reset.push(FIELD.context_md);
  const said = reset.length
    ? `Looked again: the ${list(reset)} changed, so ${reset.length === 1 ? 'it’s' : 'they’re'} back to loam’s default. The rest is as you left it.`
    : 'Looked again: your choices are as you left them.';
  return { fields, context, said };
}
