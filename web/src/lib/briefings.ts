// The daily briefing: every briefing an agent sent through loam, as GET /ui/api/briefings lists them.
import { dateIn, dayLabel, loamToday, timeIn } from './format';
import { DAYS } from './recur';
import type { Day } from './store.svelte';
import { tagKey } from './tags';

export type Delivery = 'sending' | 'sent' | 'held' | 'discarded' | 'failed' | 'unknown';
export type Briefing = {
  id: number; date: string; created_at: string; agent_id: number; agent: string; run_id: number | null;
  status: Delivery; at: string; reason: string | null;
  config_version: number | null; template_id: number | null; template: string | null; // the template and version it was written with
};

const LONG = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });

/** "Wednesday, 21 October 2026": the day it's for. */
export const dayTitle = (b: Pick<Briefing, 'date'>) => LONG.format(Date.parse(b.date));

/** "Wed 21 Oct": a row in the list, in the one date format (format.ts dayLabel). */
export const dayShort = (b: Pick<Briefing, 'date'>, today = loamToday()) => dayLabel(b.date, today);

/** What became of it, for the title row's right (docs/UI.md, Daily briefing): a sent or discarded one's `delivery`, short
 *  already; else a word ("Held", "Not sent", "Sending", "Unknown"), as the notice above the mail says the rest (`unsent`).
 *  In words, as no colour alone says it. */
export function statusWord(b: Briefing, tz: string): string {
  switch (b.status) {
    case 'sent': case 'discarded': return delivery(b, tz);
    case 'held': return 'Held';
    case 'failed': return 'Not sent';
    case 'sending': return 'Sending';
    case 'unknown': return 'Unknown';
  }
}

/** Whether it didn't go out on its own (held, failed, or loam doesn't know): the page says so above the mail, with a link
 *  to where to look. One you discarded in your Inbox is your doing, and says so in its status. */
export const unsent = (b: Pick<Briefing, 'status'>) => b.status !== 'sent' && b.status !== 'discarded';

/** Where `id` is in the archive as loaded so far (newest first; `end` once a page came back short, so there are no older
 *  ones to load): its place (1 the newest), and the briefings either side of it, each null at its end or not loaded yet;
 *  `at` null when it isn't among them (one opened by its link that the list hasn't reached). */
export function archive(list: Briefing[], end: boolean, id: number): { at: number | null; older: Briefing | null; newer: Briefing | null; more: boolean } {
  const i = list.findIndex((b) => b.id === id);
  if (i < 0) return { at: null, older: null, newer: null, more: false };
  // `more`: older ones exist that the list hasn't loaded, for the page to load a step early, so ‹ is there before you
  // reach the oldest loaded (and never goes from under the focus on it).
  return { at: i + 1, older: list[i + 1] ?? null, newer: list[i - 1] ?? null, more: i >= list.length - 2 && !end };
}

/** The list with an older page added (GET /briefings at the offset of the rows received so far): by id, as a briefing
 *  kept meanwhile shifts the pages by one; `end` when the page came back short of `size`. */
export const addOlder = (list: Briefing[], rows: Briefing[], size: number): { list: Briefing[]; end: boolean } =>
  ({ list: [...new Map([...list, ...rows].map((b) => [b.id, b])).values()], end: rows.length < size });

/** The list with the newest page again (offset 0): that page in the server's order (one kept since in its place, a
 *  re-run for an earlier day among the others; a held one approved since as it is now), then the older ones loaded;
 *  `added` how many came in, by which the older pages' offsets moved. */
export function addNewest(list: Briefing[], rows: Briefing[]): { list: Briefing[]; added: number } {
  const known = new Set(list.map((b) => b.id));
  const now = new Map(rows.map((b) => [b.id, b]));
  return { list: [...rows, ...list.filter((b) => !now.has(b.id))], added: rows.filter((b) => !known.has(b.id)).length };
}

/** What became of it, in a few words: "Sent 07:02" (with the day when it went on another), "Waiting in your Inbox",
 *  "Not sent: <why>". `tz` is loam's timezone, which its date is in. */
export function delivery(b: Briefing, tz: string): string {
  const when = () => (dateIn(b.at, tz) === b.date ? timeIn(b.at, tz) : `${dayLabel(dateIn(b.at, tz), b.date)}, ${timeIn(b.at, tz)}`); // its year beside the briefing's own, which the row shows
  switch (b.status) {
    case 'sent': return `Sent ${when()}`;
    case 'held': return 'Waiting in your Inbox';
    case 'discarded': return `Discarded in your Inbox ${when()}`;
    case 'failed': return `Not sent: ${b.reason?.replace(/^[a-z_]+: /, '') ?? 'no reason was kept'}`; // a refusal's code, as the audit keeps it, isn't for you
    case 'sending': return 'Sending: loam kept no answer from the gateway';
    case 'unknown': return 'Held for approval; loam no longer knows what became of it';
  }
}

// --- the briefing's configuration: the Daily briefing’s settings -------------------------------------------------------

/** A section's kind: Listed is loam's own list, no prompt and no AI; the agent writes every other. */
export type SectionKind = 'listed' | 'prose' | 'bullets' | 'themes' | 'questions' | 'pick' | 'closing';
export type Lists = 'calendars' | 'tasks';
export type ConfigSection = { key: string; kind: SectionKind; heading: string; on: boolean; prompt: string; lists: Lists[]; max: number };
export type Horizon = 'day' | 'week' | 'month' | 'quarter' | 'year';
export const HORIZONS: Horizon[] = ['day', 'week', 'month', 'quarter', 'year'];
/** The sources (ADR 0043): each has its switch and the name a section's prompt reads it by (`@tasks`). */
export type Sources = {
  calendars: { on: boolean; off: number[] }; // the calendars unticked: one added later is read until you untick it
  tasks: { on: boolean; horizons: Horizon[]; tags: string[] }; // no tags: every task
  reader: { on: boolean; count: number };
  highlights: { on: boolean; favorites: 1 | 3 };
  notes: { on: boolean; vaults: number[] };
  desk: { on: boolean };
};
export type SourceKey = keyof Sources;
export type BriefingConfig = {
  schema_version: 3; subject: string; guidance: string; sources: Sources; sections: ConfigSection[];
  public_url: string | null; // where the mail's links go, in loam
};
/** What each source holds now (GET /briefing/config's `now`), for the Sources step's counts and warnings. */
export type SourcesNow = {
  since: string; tasks: Record<Horizon, string[][]>; reader: number; highlights: number; desk: number;
  vaults: { id: number; name: string; health: string; notes: number }[];
};
/** The recurring Daily briefing task: who writes it and when, on the task, never in a version. `days`: null for a
 *  rule not by the week (monthly, yearly), which `repeat` names; `agent` says "(deleted)" when its agent is gone. */
export type BriefingTask = { id: string; agent_id: number; agent: string; time: string | null; repeat: string; days: Day[] | null };
/** Something an agent lacks to write the briefing (loam.briefing.lacks_for): a source it can't read (`source`, and
 *  `vault` for one of @notes' vaults), or, with no source, what it can't do whatever the briefing reads. */
export type Lack = { source: SourceKey | null; vault: number | null; why: string };
/** The Delivery step's fields as you set them: '' for no time, no days for the days it has. */
export type DeliveryDraft = { agent_id: number | null; time: string; days: Day[] };

/** What a save sends as `task` (PUT /briefing/config): only what differs from the task as it was loaded, so a save
 *  from any step never writes back a time, days or agent the planner changed since; null when nothing does, or no agent
 *  is picked. Days compare as a set; no time or no days left out (the server keeps the task's). With no task yet, all
 *  of it: it's made. */
export function taskChange(d: DeliveryDraft, t: BriefingTask | null): { agent_id: number; time?: string; days?: Day[] } | null {
  if (d.agent_id === null) return null;
  const time = d.time && d.time !== t?.time ? { time: d.time } : {};
  const same = !!t?.days && d.days.length === t.days.length && d.days.every((x) => t.days!.includes(x));
  const days = d.days.length && !same ? { days: d.days } : {};
  return t && d.agent_id === t.agent_id && !('time' in time) && !('days' in days) ? null : { agent_id: d.agent_id, ...time, ...days };
}
export type Writer = { id: number; name: string; lacks: Lack[] };
/** A named template: its own versions and its own recurring task, so its own days, time and agent. */
export type Template = { id: number; name: string };
export type TemplateSummary = Template & { task: BriefingTask | null };
export type ConfigAnswer = {
  template: Template; templates: TemplateSummary[]; // this one, and every live one with its task, the first first
  version: number | null; config: BriefingConfig; default: BriefingConfig;
  task: BriefingTask | null;
  agents: Writer[]; // who could write it, each with what it lacks
  always: string[]; // the rules every briefing keeps to, fixed in loam
  calendars: { id: number; name: string; account: string; health: string; events: number }[];
  now: SourcesNow;
  public_url_default: string | null; // LOAM_PUBLIC_URL
};

// --- named templates: two never send on the same day ---------------------------------------------------------------

const WEEKDAY: Record<Day, string> = { mon: 'Monday', tue: 'Tuesday', wed: 'Wednesday', thu: 'Thursday', fri: 'Friday', sat: 'Saturday', sun: 'Sunday' };
const listed = (days: Day[]) => {
  const n = DAYS.filter((d) => days.includes(d)).map((d) => WEEKDAY[d]);
  return n.length === 1 ? n[0] : `${n.slice(0, -1).join(', ')} and ${n.at(-1)}`;
};

/** The days a save leaves the task with (loam.briefing_config.put_config): those it sends, else those the task has, else
 *  every day (a task it makes, or one the planner repeats by the month or year, which may fall on any); null when the save
 *  doesn't touch the task (`taskChange` is null). */
export const daysSaved = (change: ReturnType<typeof taskChange>, task: BriefingTask | null): Day[] | null =>
  change === null ? null : (change.days ?? task?.days ?? [...DAYS]);

/** Why template `self` can't send on these days, as loam says it (loam.briefing_config.clash): another template sends on
 *  one of them already, or repeats by the month or year in the planner and so may fall on any; '' when none does. */
export function clash(templates: TemplateSummary[], self: number, days: Day[]): string {
  for (const t of templates) {
    if (t.id === self || !t.task) continue;
    if (!t.task.days) return `${t.name} repeats ${t.task.repeat}, as set in the planner, which may fall on any day: give it days of the week first, as two templates never send on the same day`;
    const shared = days.filter((d) => t.task!.days!.includes(d));
    const it = shared.length === 1 ? 'it' : 'them';
    if (shared.length) return `${t.name} sends on ${listed(shared)} already, and two templates never send on the same day: untick ${it} here, or take ${it} off ${t.name} first`;
  }
  return '';
}

/** Whether template `self` is the first live one: with no day ticked, only it goes out every day. */
export const isFirst = (templates: TemplateSummary[], self: number): boolean => templates[0]?.id === self;

/** What's wrong with template `self`'s days, as loam says it, '' when nothing: with a save that sets the task
 *  (`change`), a template other than the first making its task with no day ticked (loam.briefing_config.NO_DAYS), else
 *  a clash of the days the save leaves (`daysSaved`); with none, a clash the task has standing (one the planner made), so
 *  the page shows it until it's fixed. Only the first refuses a save: a save without the task changes no days. */
export function daysProblem(templates: TemplateSummary[], self: number, change: ReturnType<typeof taskChange>, task: BriefingTask | null): string {
  if (change === null) return task ? clash(templates, self, task.days ?? [...DAYS]) : '';
  if (!task && !change.days && !isFirst(templates, self)) return 'Tick the days it sends on: a template other than the first sends on none until you do';
  return clash(templates, self, daysSaved(change, task)!);
}

/** The days no other template sends on: what a template without a task offers to start with. */
export const freeDays = (templates: TemplateSummary[], self: number): Day[] =>
  DAYS.filter((d) => !templates.some((t) => t.id !== self && t.task && (!t.task.days || t.task.days.includes(d))));

/** The Sources step's cards, in their groups, each with its name in a prompt and what it reads, in a few words. */
export const SOURCES: { key: SourceKey; group: string; name: string; via: string }[] = [
  { key: 'calendars', group: 'Your day', name: 'Calendars', via: 'The calendars you tick' },
  { key: 'tasks', group: 'Your day', name: 'Tasks', via: 'Open tasks in the current period of each horizon you tick' },
  { key: 'reader', group: 'Reading', name: 'Reader', via: 'Everything that came into the Reader since the last briefing: newsletters and feeds' },
  { key: 'highlights', group: 'Reading', name: 'Highlights', via: 'A shortlist of your highlights, best fit first' },
  { key: 'notes', group: 'Knowledge', name: 'Note updates', via: 'Notes added or changed since the last briefing, in the vaults you tick' },
  { key: 'desk', group: 'Knowledge', name: 'Desk updates', via: 'New Desk pages since the last briefing; loam links each one' },
];
const NAMES = SOURCES.map((s) => s.key);
const named = (key: string) => SOURCES.find((s) => s.key === key);

/** Every `@name` a prompt has, lower case, each once, in order: a source's or not (loam.briefing_config.mentions; a
 *  letter or digit of any script before the @ makes it none, as Python's \w does: "é@reader" isn't one). */
export const mentions = (prompt: string) =>
  [...new Set([...prompt.matchAll(/(?<![\p{L}\p{N}_@.])@([a-z][a-z0-9_]*)/giu)].map((m) => m[1].toLowerCase()))];

/** The prompt with every `@name` of this source taken out, with one space beside each (after it, else before it), so
 *  none is left doubled or trailing; and `caret` where it was in the text that stays. */
export function removeName(prompt: string, name: SourceKey, caret = prompt.length): { prompt: string; caret: number } {
  let out = '', last = 0, at = caret;
  for (const m of prompt.matchAll(new RegExp(`(?<![\\p{L}\\p{N}_@.])@${name}(?![a-z0-9_])`, 'giu'))) {
    let a = m.index, b = a + m[0].length;
    if (prompt[b] === ' ') b++;
    else if (prompt[a - 1] === ' ') a--;
    a = Math.max(a, last);
    out += prompt.slice(last, a);
    if (caret > a) at -= Math.min(caret, b) - a;
    last = b;
  }
  return { prompt: out + prompt.slice(last), caret: at };
}

/** The sources a section reads: a Listed one's lists; any other's those its prompt names (loam.briefing_config.reads). */
export const reads = (s: ConfigSection): SourceKey[] =>
  s.kind === 'listed' ? s.lists : (mentions(s.prompt).filter((n) => (NAMES as string[]).includes(n)) as SourceKey[]);

/** How many sections that are on read this source, by the names their prompts have (or, Listed, their lists). */
export const usedBy = (c: BriefingConfig, key: SourceKey) => c.sections.filter((s) => s.on && reads(s).includes(key)).length;

/** The sources the briefing reads (loam.briefing._reading): those switched on that a section that's on names or lists. */
export const reading = (c: BriefingConfig): SourceKey[] => NAMES.filter((k) => c.sources[k].on && usedBy(c, k) > 0);

/** What an agent lacks for this configuration, in loam's words (the server works each out, from the checks a run
 *  passes): what no source needs, and a source the briefing reads, or a vault it ticks for @notes. Nothing: it can. */
export function lacking(w: Writer, c: BriefingConfig): string[] {
  const read = reading(c);
  return w.lacks.filter((l) => !l.source || (read.includes(l.source) && (l.vault === null || c.sources.notes.vaults.includes(l.vault))))
    .map((l) => l.why);
}

/** What a section's prompt names that it won't read, in words: a name that's no source's, one switched off, and the
 *  source a kind needs (Themes cite @reader, Pick one item picks from @highlights). At run time the section reads the rest. */
export function problems(c: BriefingConfig, s: ConfigSection): string[] {
  if (s.kind === 'listed') return s.lists.filter((n) => !c.sources[n].on).map((n) => `${named(n)!.name} is off in Sources: this list won’t show it.`);
  const out = mentions(s.prompt).flatMap((n) => {
    const source = named(n);
    if (!source) return [`No source is called @${n}: this section won’t see it.`];
    return c.sources[source.key].on ? [] : [`${source.name} is off in Sources: this section won’t see it.`];
  });
  const need = NEEDS[s.kind];
  return need && !reads(s).includes(need) ? [...out, `A ${KINDS[s.kind]} section reads @${need}: name it in the prompt.`] : out;
}
const NEEDS: Partial<Record<SectionKind, SourceKey>> = { themes: 'reader', pick: 'highlights' };

/** The prompt with `@name ` put in at `at` (a space before it when the text there needs one), and where the caret goes
 *  after it; the same when it names the source already. */
export function insertName(prompt: string, at: number, name: SourceKey): { prompt: string; caret: number } {
  if (mentions(prompt).includes(name)) return { prompt, caret: at };
  const before = prompt.slice(0, at);
  const tag = `${before && !/\s$/.test(before) ? ' ' : ''}@${name} `;
  return { prompt: before + tag + prompt.slice(at), caret: at + tag.length };
}

/** Whether a task with these tags is read: no tags picked is every task; else one of them, keyed as the planner keys a
 *  tag (tagKey, loam.tags.key), as briefing_inputs reads them. */
const picked = (tags: string[], wanted: string[]) => !wanted.length || tags.some((t) => wanted.some((w) => tagKey(w) === tagKey(t)));

/** The open tasks of one horizon's current period the tags pick. */
export const horizonCount = (now: SourcesNow, h: Horizon, tags: string[]) => (now.tasks[h] ?? []).filter((t) => picked(t, tags)).length;

/** What a source holds now, as its card counts it: what the configuration's choices pick, in a few words. */
export function sourceCount(a: Pick<ConfigAnswer, 'calendars' | 'now'>, c: BriefingConfig, key: SourceKey): string {
  const s = c.sources;
  const n = (k: number, one: string, many = `${one}s`) => `${k} ${k === 1 ? one : many}`;
  switch (key) {
    case 'calendars': return n(a.calendars.filter((x) => !s.calendars.off.includes(x.id)).reduce((t, x) => t + x.events, 0), 'event') + ' today';
    case 'tasks': return n(s.tasks.horizons.reduce((t, h) => t + horizonCount(a.now, h, s.tasks.tags), 0), 'open task');
    case 'reader': return `${a.now.reader} new`;
    case 'highlights': return `${a.now.highlights} shortlisted`;
    case 'notes': return n(a.now.vaults.filter((v) => s.notes.vaults.includes(v.id)).reduce((t, v) => t + v.notes, 0), 'note') + ' changed';
    case 'desk': return n(a.now.desk, 'new page');
  }
}

/** Not syncing: a calendar's or a vault's health that its source can't vouch for. */
export const unsynced = (health: string) => health === 'failing' || health === 'needs_attention';

/** The tags with a typed `#tag` added: its name without the #, once by its key (tagKey); nothing when it's no tag. */
export function addTag(tags: string[], typed: string): string[] {
  const name = typed.trim().replace(/^#+/, '').trim();
  return !name || tags.some((t) => tagKey(t) === tagKey(name)) ? tags : [...tags, name];
}

/** The configuration as the form shows it: with no public address saved, loam's (LOAM_PUBLIC_URL), else the address
 * you opened loam at; saving keeps it. */
export const withAddress = (c: BriefingConfig, a: Pick<ConfigAnswer, 'public_url_default'>, origin: string): BriefingConfig =>
  ({ ...c, public_url: c.public_url || a.public_url_default || origin });

/** Each kind, in words, as its picker says it. */
export const KINDS: Record<SectionKind, string> = {
  listed: 'Listed by loam', prose: 'Prose', bullets: 'Bullets', themes: 'Themes', questions: 'Questions', pick: 'Pick one item', closing: 'Closing line',
};
/** Kinds a template has at most one of (loam.briefing_config.ONCE). */
export const ONCE: SectionKind[] = ['themes', 'pick', 'closing'];
/** Kinds the agent writes text in, within the section's limit: not a list of loam's, nor a pick (loam writes its passage). */
export const LIMITED: SectionKind[] = ['prose', 'bullets', 'themes', 'questions', 'closing'];

/** The sections with the one at `i` moved by `by` (−1 up, 1 down); the same sections when it can't move. */
export function move<T>(items: T[], i: number, by: number): T[] {
  const j = i + by;
  if (j < 0 || j >= items.length) return items;
  const out = [...items];
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** A key for a new section: `base`, or base_2, base_3, … the first not taken. */
export function newKey(sections: ConfigSection[], base = 'section'): string {
  for (let n = 1; ; n++) {
    const key = n === 1 ? base : `${base}_${n}`;
    if (!sections.some((s) => s.key === key)) return key;
  }
}

/** The starters under "Add a section": blank prose, the default's podcast takeaways and note updates (its own
 *  texts, from the answer's default), and a list of loam's. */
export const STARTERS = [
  { key: 'prose', label: 'Blank prose' }, { key: 'podcasts', label: 'Podcast takeaways' }, { key: 'in_your_notes', label: 'Note updates' },
  { key: 'listed', label: 'A loam list' },
] as const;

/** The sections with a starter added before the closing line (at the end without one), under a key not taken. */
export function addStarter(sections: ConfigSection[], starter: (typeof STARTERS)[number]['key'], defaults: ConfigSection[]): ConfigSection[] {
  const from = defaults.find((s) => s.key === starter);
  const made: ConfigSection = starter === 'listed' ? { key: '', kind: 'listed', heading: 'New list', on: true, prompt: '', lists: [], max: 1500 }
    : from ? structuredClone(from) : { key: '', kind: 'prose', heading: 'New section', on: true, prompt: '', lists: [], max: 1500 };
  made.key = newKey(sections, from ? from.key : 'section');
  const at = sections.findIndex((s) => s.kind === 'closing');
  return at < 0 ? [...sections, made] : [...sections.slice(0, at), made, ...sections.slice(at)];
}

// --- Try it: one section, tried by the agent that writes the briefing --------------------------------------------

/** A trial (GET /ui/api/briefing/trial): the section as it was tried (the page's, saved or not), by whom, for which day
 *  (yesterday when it started), and what became of it: `waiting` for the agent, `done` with `text` (the section as the
 *  mail's text part says it; '' when its sources held nothing and it was left out), or `expired`. `lacks`: what the agent
 *  can't read of what the section names; `template_id`, the template whose page it was tried on, under whose
 *  section alone it shows. */
export type TrialStatus = 'waiting' | 'done' | 'expired';
export type Trial = {
  id: number; template_id: number; key: string; section: ConfigSection; guidance: string; agent_id: number; agent: string; date: string; status: TrialStatus;
  text: string | null; run_id: number | null; created_at: string; expires_at: string; ended_at: string | null; lacks: string[];
};

/** Whether a section has changed since it was tried, in what the agent was told of it, the voice (`guidance`) included:
 *  the page then says the result is of the text before. */
export const changedSince = (t: Trial, s: ConfigSection, guidance: string) => s.kind !== t.section.kind || s.heading !== t.section.heading
  || s.prompt !== t.section.prompt || s.max !== t.section.max || guidance !== t.guidance;

/** A section as the page names it: its heading, else "the closing line" for one, else its key (loam.briefing_trial.name). */
export const sectionName = (s: Pick<ConfigSection, 'heading' | 'kind' | 'key'>) => s.heading || (s.kind === 'closing' ? 'the closing line' : s.key);

/** What a trial wrote, under its section's card: without its first line when that's the heading it was tried with, which
 *  the card shows already. */
export function trialBody(t: Pick<Trial, 'text' | 'section'>): string {
  const text = t.text ?? '';
  const heading = t.section.heading;
  return heading && text.startsWith(`${heading}\n`) ? text.slice(heading.length + 1) : heading && text === heading ? '' : text;
}

/** The agent's text in runs, `strong` where it wrote **bold** (as the mail sets it: loam.briefing.STRONG), so the page
 *  shows it with no markup of the agent's ever being HTML. */
export const strong = (text: string): { text: string; strong: boolean }[] =>
  text.split(/\*\*(.+?)\*\*/s).map((part, i) => ({ text: part, strong: i % 2 === 1 })).filter((p) => p.text);
