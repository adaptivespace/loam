// The Desk (ADR 0040): a front page per spark, as GET /ui/api/desk/* answers it. Routes go by id, as Daily's and
// Chat's do, so renaming a spark's code breaks no link.
import { type Message, onItsWay } from './chat';
import { dayLabel, loamToday } from './format';
import { noteHref } from './knowledge';

export type Cadence = 'daily' | 'weekly' | 'when-it-matters';
/** A weekly spark's day; none is Monday. */
export type Weekday = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';
/** The days, Monday first, as the day select names them. */
export const WEEKDAYS: Record<Weekday, string> = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' };
export type Provenance = 'said' | 'examples' | 'chief' | 'edited';
export type NoteRef = { vault_id: number; path: string };
export type Brief = { follows: string; starts_from: NoteRef | null; more_like: string[]; leave_out: string[]; cadence: Cadence; weekday?: Weekday | null };
export type Spark = {
  /** `where` it looks: "Your Reader", or "Your Reader and the web" for a spark that looks on the web too. */
  id: number; code: string; name: string; brief: Brief; provenance: Partial<Record<keyof Brief, Provenance>>; where: string;
  check_in_at: string | null; status: 'active' | 'paused'; created_at: string; latest_edition: { id: number; date: string } | null;
};
export type RailKind = 'tangential' | 'archive' | 'from-notes' | 'from-chat' | 'also-today';
export type Story = {
  /** `headline` is the editor's wording, or the title; `title` the document's (or note's), as the library had it. */
  id: number; document_id: string | null; note: NoteRef | null; headline: string; title: string; source: string | null; url: string | null;
  minutes: number | null; kind: RailKind | null; where: string | null; excerpt: string | null; why: string | null; reason: string | null;
  label: string | null; new_to_notes: string | null; quote: { text: string; vault_id: number; path: string; title: string } | null;
  /** A left-out row's: you said you'd have wanted it. */
  wanted?: boolean;
};
export type Edition = {
  id: number; spark_id: number; date: string; is_first: boolean; quiet: boolean; stats: { read: number; left_out: number };
  created_at: string; agent: string; lead: Story | null; second: Story | null; rail: Story[]; undercurrents: Story[]; left_out: Story[];
  previous_id: number | null; next_id: number | null;
  /** Its place in the spark's archive (1 the newest) and how many pages it has. */
  place: number; archive_total: number;
};

/** Where a Desk hash points: a spark (none: the first) and an edition (none: its latest); or a new spark's interview
 *  (`new` starts one, `draft` is one in the making). */
export type DeskRoute = { view: 'page' | 'new' | 'draft' | 'talk' | 'brief'; spark: number | null; edition: number | null; draft?: number };

/** #/desk, #/desk/<spark>, #/desk/<spark>/<edition>, #/desk/new, #/desk/draft/<id>. Anything else under #/desk is the
 *  Desk's first spark. */
export function deskRoute(hash: string): DeskRoute {
  if (/^#\/desk\/new\/?$/.test(hash)) return { view: 'new', spark: null, edition: null };
  const t = hash.match(/^#\/desk\/(\d+)\/talk\/?$/); // Talk it over
  if (t) return { view: 'talk', spark: Number(t[1]), edition: null };
  const b = hash.match(/^#\/desk\/(\d+)\/brief\/?$/); // See the brief: read, no conversation started
  if (b) return { view: 'brief', spark: Number(b[1]), edition: null };
  const d = hash.match(/^#\/desk\/draft\/(\d+)\/?$/);
  if (d) return { view: 'draft', spark: null, edition: null, draft: Number(d[1]) };
  const m = hash.match(/^#\/desk(?:\/(\d+)(?:\/(\d+))?)?\/?(?:\?.*)?$/);
  return { view: 'page', spark: m?.[1] ? Number(m[1]) : null, edition: m?.[2] ? Number(m[2]) : null };
}

export const draftHref = (draft: number) => `#/desk/draft/${draft}`;

export const sparkHref = (spark: number) => `#/desk/${spark}`;
export const talkHref = (spark: number) => `#/desk/${spark}/talk`;
export const briefHref = (spark: number) => `#/desk/${spark}/brief`;
export const editionHref = (spark: number, edition: number) => `#/desk/${spark}/${edition}`;
/** A document opens in loam's Reader; a note in Knowledge. */
export const storyHref = (s: Pick<Story, 'document_id' | 'note'>) =>
  s.document_id ? `#/reader/${s.document_id}` : s.note ? noteHref(s.note.vault_id, s.note.path) : null;

// --- the tabs' order: drag a tab, or Alt+← / Alt+→ on it -------------------------------------------------------------

/** The gap a pointer at `x` drops a tab into, by the tabs' middles left to right: 0 before the first, `mids.length`
 *  after the last. */
export const gapAt = (x: number, mids: number[]) => mids.filter((m) => m < x).length;

/** `list` with the item at `from` dropped into gap `gap` (as gapAt counts them, the item itself still in place). */
export function dropped<T>(list: T[], from: number, gap: number): T[] {
  const out = list.filter((_, i) => i !== from);
  out.splice(gap > from ? gap - 1 : gap, 0, list[from]);
  return out;
}

/** The sparks `loaded`, in the order `shown`, when they're the same sparks: a load that was out across a move keeps the
 *  move's order but still brings a rename or a pause made elsewhere. Null when they differ (one made or deleted
 *  since): the next save is refused, and the sparks load again. */
export function inOrder<T extends { id: number }>(loaded: T[], shown: T[] | null): T[] | null {
  if (!shown || loaded.length !== shown.length) return null;
  const byId = new Map(loaded.map((b) => [b.id, b]));
  const out = shown.map((b) => byId.get(b.id));
  return out.every((b) => b !== undefined) ? out : null;
}

/** The polite announcement of a move: "Moved Garden birds to position 2 of 4". */
export const movedLine = (name: string, at: number, of: number) => `Moved ${name} to position ${at + 1} of ${of}`;

const LONG = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });

/** "Thursday, 12 November 2026": an edition's date, said in full. */
export const dateLong = (d: string) => LONG.format(Date.parse(d));
/** "Thu 12 Nov": an edition's date in the header, in the one date format (format.ts dayLabel). */
export const dateShort = (d: string, today = loamToday()) => dayLabel(d, today);

/** A rail card's kicker: its kind and where it's from ("From the archive · 27 Oct"). */
export function kicker(s: Pick<Story, 'kind' | 'where'>, today = loamToday()): string {
  const kind = { tangential: 'Tangential', archive: 'From the archive', 'from-notes': 'From your notes', 'from-chat': 'From your chat', 'also-today': 'Also today' }[s.kind ?? 'also-today'];
  const where = s.kind === 'archive' && s.where && /^\d{4}-\d{2}-\d{2}$/.test(s.where) ? dayLabel(s.where, today) : s.where;
  return where ? `${kind} · ${where}` : kind;
}

/** A story's source line: its source and reading time ("Example Weekly · 4 min read"). */
export const sourceLine = (s: Pick<Story, 'source' | 'minutes'>) => [s.source, s.minutes ? `${s.minutes} min read` : null].filter(Boolean).join(' · ');

/** The line under the page: who read how much, and what was left out. */
export function readLine(e: Pick<Edition, 'agent' | 'stats'>): string {
  const items = (n: number) => `${n} ${n === 1 ? 'item' : 'items'}`;
  return `${e.agent} read ${items(e.stats.read)} for this page and left out ${e.stats.left_out}.`;
}

/** the Desk’s settings: the editor (none: no pages are built), "New pages at", what the editor lacks, the task. */
export type DeskSettings = {
  editor: { id: number; name: string } | null; at: string; missing: { scope: string; why: string }[];
  task: { id: string; agent: string; time: string } | null;
};

/** A scope the editor lacks, said with what it's for. */
export const missingLine = (editor: string, m: { scope: string; why: string }) =>
  `${editor} lacks ${SCOPE_WORDS[m.scope] ?? m.scope}: ${m.why}. Give it that on its page → Access.`;
/** A scope as its agent's Access tab names it. */
const SCOPE_WORDS: Record<string, string> = { assigned: 'Read its own goals', reading: 'Reading', notes: 'a vault’s notes', write: 'Write',
  websearch: 'Web search' }; // a built-in tool, asked for only while a spark looks on the web

/** The quiet page's sentence. */
export const quietLine = (spark: Pick<Spark, 'name'>) => `Nothing new worth your time on ${spark.name} today.`;

// --- a new spark by talking to your chief of staff -------------------------------------------------------------

export type Example = { document_id: string; label: 'likely_yes' | 'borderline' | 'likely_no'; verdict?: 'yes' | 'no'; title: string;
  source: string | null; minutes: number | null };
export type Draft = {
  id: number; conversation_id: string; spark_id: number | null; step: string; code: string | null; name: string | null;
  /** Its chat's agent is your chief of staff now: one that isn't can't go on (its agent deleted, or another picked). */
  with_chief: boolean;
  brief: Partial<Omit<Brief, 'starts_from'>> & { starts_from?: NoteRef & { title: string } };
  provenance: Partial<Record<keyof Brief, Provenance>>; where: string; examples: Example[]; check_in_at: string; at: string;
  /** The agent messages whose turns last set the examples and the step; null on a draft from before, or with none yet. */
  examples_message_id: string | null; step_message_id: string | null;
};

/** The agent message something loam shows in the interview goes under: the one whose turn wrote it (`id`), once
 *  it's finished, and nowhere while it's on its way; else (no id, a draft from an earlier version, or that turn failed or gone)
 *  the last finished agent message. So on a failed turn the examples, or Add to the Desk, go under the finished message
 *  before it, which may not be the one that asked: the panel beside the chat shows the draft as it is. */
export function under(id: string | null, messages: Pick<Message, 'id' | 'author_id' | 'state'>[]): string | null {
  // staff-engineer: finished is what the interview renders as a reply with its replies: neither on its way nor failed.
  const done = messages.filter((m) => m.author_id !== 0 && !onItsWay(m) && m.state !== 'failed');
  if (messages.some((m) => m.id === id && onItsWay(m))) return null;
  return (done.find((m) => m.id === id) ?? done.at(-1))?.id ?? null;
}

/** Where a line of the brief came from, in words. */
export const PROVENANCE: Record<Provenance, string> = {
  said: 'From what you said', examples: 'From the examples', chief: 'Your chief of staff’s pick', edited: 'Your edit',
};

/** When pages come, as the panel says it ("every morning at 07:00", "weekly, on Fridays at 07:00"). */
export function when(cadence: Cadence | undefined, at: string, weekday?: Weekday | null): string {
  if (cadence === 'weekly') return `weekly, on ${WEEKDAYS[weekday ?? 'mon']}s at ${at}`;
  if (cadence === 'when-it-matters') return `only when something big happens, checked at ${at}`;
  return `every morning at ${at}`;
}

export type BriefLine = { key: 'follows' | 'starts_from' | 'more_like' | 'leave_out' | 'cadence'; label: string; value: string; from: string | null };

/** The brief as the panel's lines: what it follows, where it starts, more like, leave out, and where it looks and when.
 *  Never a query, a feed or a sender: where it looks is "Your Reader", or "Your Reader and the web". A line not
 *  said yet is left out. */
export function briefLines(d: Pick<Draft, 'brief' | 'provenance' | 'where' | 'at'>): BriefLine[] {
  const from = (k: keyof Brief) => (d.provenance[k] ? PROVENANCE[d.provenance[k]!] : null);
  const lines: BriefLine[] = [];
  if (d.brief.follows) lines.push({ key: 'follows', label: 'Follows', value: d.brief.follows, from: from('follows') });
  if (d.brief.starts_from) lines.push({ key: 'starts_from', label: 'Starts from', value: d.brief.starts_from.title, from: from('starts_from') });
  if (d.brief.more_like?.length) lines.push({ key: 'more_like', label: 'More like', value: d.brief.more_like.join('; '), from: from('more_like') });
  if (d.brief.leave_out?.length) lines.push({ key: 'leave_out', label: 'Leave out', value: d.brief.leave_out.join('; '), from: from('leave_out') });
  lines.push({ key: 'cadence', label: 'Where it looks · when', value: `${d.where} · ${when(d.brief.cadence, d.at, d.brief.weekday)}`, from: from('cadence') });
  return lines;
}

/** The reply of `replies` that the message after them chose, if any: one choice per group. */
export const chosen = (replies: string[], next: string | undefined) => (next !== undefined ? replies.find((r) => r === next.trim()) ?? null : null);

/** The check-in's note under the brief. */
export const checkInLine = (d: Pick<Draft, 'check_in_at'>, today = loamToday()) =>
  `On ${dateShort(d.check_in_at, today)} your chief of staff checks in for a minute: what was worth it, and what to drop.`;

// --- the check-in on the spark's page ----------------------------------------------------------------------------

export type CheckIn = { at: string | null; due: boolean; items: { document_id: string; headline: string; date: string }[] };

/** Before its date, the quiet note the prototype shows. */
export const checkInNote = (at: string, today = loamToday()) =>
  `Check-in on ${dateShort(at, today)}. Your chief of staff asks two questions about this spark: what was worth it, and what to drop. Until then, “I’d have wanted this” and “Talk it over” are all you need.`;

/** A tapped item in one of the check-in's groups, or untapped: one list per question. */
export const toggled = (picked: string[], id: string) => (picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id]);

/** The source's own title, said under a headline the editor wrote; null when the headline is the title. */
export const titled = (s: Pick<Story, 'headline' | 'title'>) => (s.title && s.headline !== s.title ? `Titled: ${s.title}` : null);

/** The documents a message of yours names by id, when loam wrote it for you (a verdict, a check-in): their ids, in order,
 *  each once. Any other message names none: an id you typed is your text. */
export function namedIds(text: string): string[] {
  if (!/^(Yes, this|Not this): example \d+ \(|^My check-in on this spark/.test(text)) return [];
  return [...new Set(text.match(/\b[0-9a-z]{20,40}\b/g) ?? [])];
}
