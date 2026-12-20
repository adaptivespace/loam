// Chat with agents (ADR 0020): your conversations, each message a turn a run of the agent answers. The page is
// components/Chat.svelte; this is its data and the rules it follows, kept apart so they can be tested. A turn on its way
// shows what its agent has written so far (`partial`), and can be stopped.

import type { Agent, SourceLevel } from './agents';
import type { CalEvent } from './events.svelte';
import type { AddedItem, AddedNote } from './finder';
import type { Anchor, Proposal } from './passage';
import type { Goal } from './store.svelte';

export type TurnState = 'waiting' | 'starting' | 'working' | 'done' | 'failed';
/** A file of one of your messages, or one a reply's run attached: downloaded from /ui/api/chat/files/<id>, always as a file to save. */
export type ChatFile = { id: string; name: string; size: number; media_type: string };
export type Waiting = 'queued' | 'busy' | 'paused' | 'deleted' | 'capped' | 'not_built';
export type Message = {
  id: string; author_id: number; author: string; text: string; state: TurnState | null; error: string | null;
  waiting: Waiting | null; run_id: number | null; cost_usd: number | null; created_at: string;
  /** The model the turn's run was pinned to: '' for its runtime's default, null with no run or once its agent is deleted. */
  model?: string | null;
  /** How many things its run created or changed, once it has finished. */
  changes?: number;
  /** What the agent has written so far, while its turn is on its way; a failed turn keeps it. */
  partial?: string | null;
  /** The files you sent with it, or its run attached to a reply (#127). */
  files?: ChatFile[];
  /** The notes you added to it with @, each a copy its run is handed. */
  notes?: AddedNote[];
  /** The tasks, contacts, Reader documents and highlights you added with @, each a copy its run is handed. */
  items?: AddedItem[];
  /** A Desk interview's: replies the agent suggests for its question, which you can tap. */
  replies?: string[];
  /** In a chat about a passage: the change its run proposed for the passage. */
  proposal?: Proposal;
};
export type Conversation = {
  id: string; agent_id: number; agent: string; title: string; restricted: boolean; turn: Exclude<TurnState, 'done'> | null;
  /** Whom it may be addressed to (loam/chat.py level_of, `in_flight`): a turn on its way counts at its agent's clearance. */
  level?: SourceLevel;
  /** What it holds now (`so_far`): a turn on its way counts at what its run has read so far. */
  level_settled?: SourceLevel;
  /** What put it at `level_settled`, in plain words ("a reply read your contacts"); null at standard or unknown. */
  level_why?: string | null;
  /** The passage of a note it's about, or null. */
  anchor?: Anchor | null;
  /** When you archived it, or null: in the list. */
  archived_at: string | null;
  /** The group it's in, or null: Ungrouped. */
  group_id: number | null;
  created_at: string; updated_at: string;
};
/** A group of your chats, as the list answers it: `archived`, how many of its chats are archived. */
export type Group = { id: number; name: string; created_at: string; archived: number };
/** GET /chat/conversations: the groups in the list's order (the server's: by their newest chat), how many of
 *  Ungrouped's chats are archived, and the chats in the list, newest activity first. */
export type Listed = { groups: Group[]; archived_ungrouped: number; conversations: Conversation[] };
export type Thread = Conversation & { messages: Message[] };
/** Something a turn's run created or changed, as search resolves it: a goal or an event to open, or a link. */
export type Change = { kind: 'goal' | 'comment' | 'event' | 'contact'; action: 'created' | 'changed'; id: string | number; title: string;
  goal?: Goal; event?: CalEvent; link?: string };

const CHANGED: Record<Change['kind'], Record<Change['action'], string>> = {
  goal: { created: 'Created goal', changed: 'Changed goal' },
  comment: { created: 'Commented on', changed: 'Edited a comment on' },
  event: { created: 'Created event', changed: 'Changed event' },
  contact: { created: 'Added contact', changed: 'Updated contact' },
};
export const changeLabel = (c: Pick<Change, 'kind' | 'action'>) => CHANGED[c.kind][c.action];

/** Under a reply: its model (the runtime's default when the agent names none) and what it cost, when each is known. */
export function replyDetails(m: Pick<Message, 'model' | 'cost_usd'>): string[] {
  return [...(m.model === null || m.model === undefined ? [] : [m.model || 'default model']), ...(m.cost_usd === null ? [] : [`$${m.cost_usd.toFixed(2)}`])];
}

/** What changes when a turn in this chat finishes with links to show: when to ask for them again. */
export const changesKey = (t: Thread | null) => (t ? `${t.id} ${t.messages.reduce((n, m) => n + (m.changes ?? 0), 0)}` : null);

/** Where the page is: the list (on a phone; on a wide screen, with nothing open), a new chat, in a group with
 *  `?group=<id>` (a group's New chat in this group), or one conversation, `at` one of its messages (`?m=<id>`, a
 *  search hit's). */
export function chatRoute(hash: string): { view: 'list' } | { view: 'new'; group?: number } | { view: 'open'; id: string; at?: string } {
  const m = hash.match(/^#\/chat\/(?:(new)(?:\?group=([1-9]\d{0,15}))?|([0-9A-HJKMNP-TV-Z]{26})(?:\?m=([0-9A-HJKMNP-TV-Z]{26}))?)$/);
  if (!m) return { view: 'list' };
  if (m[1]) return m[2] ? { view: 'new', group: Number(m[2]) } : { view: 'new' };
  return { view: 'open', id: m[3], at: m[4] };
}

/** The agents you can talk to: enabled ones, by name. */
export const addressable = (agents: Agent[]) => agents.filter((a) => a.state === 'enabled');

/** A message in an open chat that starts with @ hands that turn to the agent it names, as a new chat's names its
 *  agent: `addressee` says which, or why not. It's never sent to the chat's own agent by mistake. */
export const handsOff = (text: string) => text.trimStart().startsWith('@');

/** The enabled agent a message's leading @name names, as `addressee` reads it, or null. */
export function named(text: string, agents: Agent[]): Agent | null {
  const t = text.trimStart();
  const fits = (a: Agent) => {
    const head = t.slice(1, a.name.length + 1), next = t.charAt(a.name.length + 1);
    return t.startsWith('@') && head.toLocaleLowerCase() === a.name.toLocaleLowerCase() && (next === '' || /[\s,.:;!?]/.test(next));
  };
  return addressable(agents).filter(fits).sort((a, b) => b.name.length - a.name.length)[0] ?? null;
}

/** A new chat's first message starts with @name, as a hand-off does: the agent it names (any case; the longest name that fits, followed by
 *  a space, punctuation or the end, so "@assistant, hi" and a name with a space work) and the text after it, or why not. */
export function addressee(text: string, agents: Agent[]): { agent: Agent; text: string } | { error: string } {
  const t = text.trimStart();
  if (!t.startsWith('@')) return { error: 'Start with @ and the agent’s name, e.g. @assistant' };
  const agent = named(t, agents);
  if (!agent) return { error: `No enabled agent is called @${t.slice(1).match(/^[^\s,.:;!?]*/)![0]}` };
  const rest = t.slice(agent.name.length + 1).replace(/^[\s,.:;!?]+/, '').trim();
  if (!rest) return { error: `What do you want to ask @${agent.name}?` };
  return { agent, text: rest };
}

/** The agents whose name starts with what you typed, then those that contain it, at most 6. */
export function suggestions(query: string, agents: Agent[]): Agent[] {
  const q = query.toLocaleLowerCase();
  const names = addressable(agents).sort((a, b) => a.name.localeCompare(b.name));
  return [...names.filter((a) => a.name.toLocaleLowerCase().startsWith(q)),
    ...names.filter((a) => !a.name.toLocaleLowerCase().startsWith(q) && a.name.toLocaleLowerCase().includes(q))].slice(0, 6);
}

/** What a turn that isn't done shows. */
export function turnLabel(m: Pick<Message, 'state' | 'waiting' | 'author'>): string {
  if (m.state === 'starting') return 'Starting…';
  if (m.state === 'working') return 'Working…';
  if (m.state === 'failed') return 'Failed';
  return { queued: 'Waiting to start…', busy: `Waiting: ${m.author} is busy with another run`, paused: `Waiting: ${m.author} is paused`,
    deleted: 'Its agent was deleted', capped: `Waiting: ${m.author} has answered all its chat turns for today`,
    not_built: `Waiting: loam's agent runner doesn't have ${m.author}'s runtime (Settings → Agents says how to add it)` }[m.waiting ?? 'queued'];
}

/** A turn still on its way, which Stop stops. */
export const onItsWay = (m: Pick<Message, 'state'>) => m.state === 'waiting' || m.state === 'starting' || m.state === 'working';

/** The chat's level in plain words: what it holds now, and, when a reply on its way may raise it, that level as
 *  pending: "restricted", "private while Assistant answers", "restricted · private while an agent answers"; '' for a
 *  chat at standard with nothing pending. `who`: the agent whose reply is on its way, when it's one. */
export function levelWords(c: Pick<Conversation, 'restricted' | 'level' | 'level_settled'>, who?: string): string {
  const level = c.level ?? (c.restricted ? 'restricted' : 'standard');
  const held = c.level_settled ?? level;
  const pending = level !== held ? `${level} while ${who ?? 'an agent'} answers` : '';
  return [held === 'standard' ? '' : held, pending].filter(Boolean).join(' · ');
}

/** Who answers on a turn on its way, when one agent does: for "private while Assistant answers". */
export function answering(messages: Pick<Message, 'state' | 'author'>[]): string | undefined {
  const who = [...new Set(messages.filter(onItsWay).map((m) => m.author))];
  return who.length === 1 ? who[0] : undefined;
}

/** A conversation with a turn still on its way: the page follows it until none is. */
export const open = (messages: Pick<Message, 'state'>[]) => messages.some(onItsWay);

/** How long the page waits to hear from the events stream before it asks itself: the stream says something at
 *  least every 15 s (loam/chat.py EVENTS_IDLE), so silence past this means it's stuck, say behind a buffering proxy. */
export const STALE_MS = 20_000;

/** Whether the page should ask for the conversation itself rather than wait for the events stream: there's no
 *  stream (`readyState` null: no EventSource), it has closed for good (2, EventSource.CLOSED: an HTTP error), or it
 *  hasn't said anything for STALE_MS. A stream that's connecting again counts as alive until then. */
export const needsPoll = (readyState: number | null, heard: number, now: number) => readyState === null || readyState === 2 || now - heard >= STALE_MS;

export const FILES_MAX = 10; // files in one message (loam/chat.py FILES_MAX)
export const FILE_MAX = 25 * 1024 * 1024; // bytes of one file (loam/attachments.py MAX_FILE); loam answers 413 past it anyway

/** The files to send with your message: those already picked, then the new ones, at most FILES_MAX, none over
 *  FILE_MAX, none twice (by name, size and time); and what was left out, said plainly. */
export function addFiles(picked: File[], added: File[]): { files: File[]; refused: string[] } {
  const files = [...picked], refused: string[] = [];
  const same = (a: File, b: File) => a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;
  for (const f of added) {
    if (files.some((p) => same(p, f))) continue;
    if (f.size > FILE_MAX) refused.push(`${f.name} is over 25 MB; a file can be up to 25 MB`);
    else if (files.length >= FILES_MAX) refused.push(`${f.name} wasn’t added: a message takes up to ${FILES_MAX} files`);
    else files.push(f);
  }
  return { files, refused };
}

/** Your message as loam takes it: JSON, or with files multipart/form-data, the same fields and each file as `file`.
 *  The notes you added by vault and path, the other items by kind and id: in a form, each list as JSON. */
export function messageBody(fields: Record<string, string | number>, files: File[], notes: AddedNote[] = [],
  items: AddedItem[] = []): Record<string, unknown> | FormData {
  const refs = notes.map(({ vault_id, path }) => ({ vault_id, path }));
  const others = items.map(({ kind, ref }) => ({ kind, id: ref }));
  const lists = { ...(refs.length ? { notes: refs } : {}), ...(others.length ? { items: others } : {}) };
  if (!files.length) return { ...fields, ...lists };
  const form = new FormData();
  for (const [k, v] of Object.entries(fields)) form.append(k, String(v));
  for (const [k, v] of Object.entries(lists)) form.append(k, JSON.stringify(v));
  for (const f of files) form.append('file', f);
  return form;
}

/** The newest message, when it's a failed reply: the one Retry tries again. */
export const retryable = (messages: Message[]): Message | null => {
  const last = messages.at(-1);
  return last && last.state === 'failed' ? last : null;
};

/** Chats one delete deletes at most: loam/chat.py's DELETE_MAX, the write lock's limit. */
export const DELETE_MAX = 100;

/** Shift+click on a checkbox: the rows from the last one ticked to this one, in the order the rows show, both ends
 *  included. `shown` is only the rows on screen (a hidden Archived's aren't in it); an anchor not among them, or none,
 *  makes it this row alone. */
export function range(shown: string[], anchor: string | null, id: string): string[] {
  const from = anchor === null ? -1 : shown.indexOf(anchor), to = shown.indexOf(id);
  if (to < 0) return [];
  if (from < 0) return [id];
  return shown.slice(Math.min(from, to), Math.max(from, to) + 1);
}

/** The selection after a checkbox is ticked or unticked: with Shift, the range to the last one ticked goes the
 *  same way, else this row alone; in the order the rows show, and only rows that show. */
export function pick(picked: string[], shown: string[], anchor: string | null, id: string, on: boolean, shift: boolean): string[] {
  const these = shift ? range(shown, anchor, id) : [id];
  const next = new Set(picked);
  for (const x of these) {
    if (on) next.add(x);
    else next.delete(x);
  }
  return shown.filter((x) => next.has(x));
}

/** What archiving or unarchiving says, with Undo beside it: a reply still on its way lands in Archived, so it
 *  says so. */
export function archiveSaid(chats: Pick<Conversation, 'title' | 'turn'>[], archived: boolean): string {
  const coming = chats.some((c) => c.turn !== null && c.turn !== 'failed');
  if (!archived) return chats.length === 1 ? `Unarchived “${chats[0].title}”` : `Unarchived ${chats.length} chats`;
  if (chats.length === 1) return `Archived “${chats[0].title}”${coming ? ': its reply will land in Archived' : ''}`;
  return `Archived ${chats.length} chats${coming ? ': replies on their way will land in Archived' : ''}`;
}

/** What moving chats to a group says, with Undo beside it. */
export function moveSaid(chats: Pick<Conversation, 'title'>[], to: string | null): string {
  const where = to === null ? 'Ungrouped' : `“${to}”`;
  return chats.length === 1 ? `Moved “${chats[0].title}” to ${where}` : `Moved ${chats.length} chats to ${where}`;
}

/** The confirmation of a group's delete: its chats, archived ones too (`chats`), move to Ungrouped. */
export function groupDeleteAsked(name: string, chats: number): { question: string; detail: string; action: string } {
  const detail = chats === 0 ? 'It has no chats.' : chats === 1 ? 'Its chat moves to Ungrouped; it isn’t deleted.'
    : `Its ${chats} chats move to Ungrouped; none is deleted.`;
  return { question: `Delete the group “${name}”?`, detail, action: 'Delete group' };
}

// --- the grouped list ------------------------------------------------------------------------------------------

/** Chats a section shows before its More: a constant, no setting (you chose 5). */
export const SECTION_SHOWS = 5;
/** A section as the device remembers it: collapsed to its header, open (its 5), or all (More opened). */
export type SectionState = 'closed' | 'open' | 'all';
export type Remembered = Record<string, SectionState>;
/** The device's memory of the sections, `loam.` as every key of the page's: section keys are `ungrouped` or a
 *  group's id, never a name, so nothing personal sits in the browser's storage. */
export const SECTIONS_KEY = 'loam.chat.sections';
const STATES: SectionState[] = ['closed', 'open', 'all'];

/** A section of the list: Ungrouped (`group` null) or a group, its chats in the list and those showing. */
export type Section = {
  key: string; // 'ungrouped' or the group's id
  group: Group | null;
  /** Under a header, which collapses it: only while any group exists; with none, the list looks as before groups. */
  headed: boolean;
  state: SectionState;
  chats: Conversation[]; // its chats in the list (not archived), newest first
  rows: Conversation[]; // those showing
  rest: number; // the chats past the 5 while it's open: More (N); 0: no More. The open chat's row among them still counts,
  // so the button doesn't go away under the focus when Less pins that row past the 5.
  less: boolean; // More is open: Less closes it
  archived: number; // its archived chats: Archived (N)
};

/** The list's sections: Ungrouped first, then the groups in the server's order. With no group, Ungrouped alone,
 *  headless and whole, as the list was before groups. With groups, Ungrouped is left out while it has no chats, live or
 *  archived; a group shows even empty. Each shows its SECTION_SHOWS newest, or all with More opened, or none collapsed,
 *  as `remembered` says; else a phone's groups start collapsed, and the rest open. The open chat (`current`) shows in
 *  its section whatever the section's state, and what's remembered doesn't change for it. A chat in a group the list
 *  doesn't name (none should be) shows in Ungrouped rather than nowhere. */
export function sections(list: Conversation[], groups: Group[], archivedUngrouped: number, remembered: Remembered, phone: boolean,
  current: string | null): Section[] {
  if (!groups.length) {
    return [{ key: 'ungrouped', group: null, headed: false, state: 'all', chats: list, rows: list, rest: 0, less: false, archived: archivedUngrouped }];
  }
  const known = new Set(groups.map((g) => g.id));
  const of = (key: string) => list.filter((c) => (c.group_id !== null && known.has(c.group_id) ? String(c.group_id) : 'ungrouped') === key);
  const make = (key: string, group: Group | null, archived: number): Section => {
    const chats = of(key);
    const state = remembered[key] ?? (phone && group ? 'closed' : 'open');
    const rows = state === 'all' ? chats : chats.filter((c, i) => (state === 'open' && i < SECTION_SHOWS) || c.id === current);
    return { key, group, headed: true, state, chats, rows, rest: state === 'open' ? Math.max(0, chats.length - SECTION_SHOWS) : 0,
      less: state === 'all' && chats.length > SECTION_SHOWS, archived };
  };
  const ungrouped = make('ungrouped', null, archivedUngrouped);
  return [...(ungrouped.chats.length || archivedUngrouped ? [ungrouped] : []), ...groups.map((g) => make(String(g.id), g, g.archived))];
}

/** What's remembered, without the keys of groups no longer there, nor a value it doesn't know. */
export function prune(remembered: Remembered, groups: Group[]): Remembered {
  const keys = new Set(['ungrouped', ...groups.map((g) => String(g.id))]);
  return Object.fromEntries(Object.entries(remembered).filter(([k, v]) => keys.has(k) && STATES.includes(v)));
}

/** The device's memory of the sections; nothing (a private window, a value it can't read) is the defaults. */
export function readSections(storage: Pick<Storage, 'getItem'>): Remembered {
  try {
    const v: unknown = JSON.parse(storage.getItem(SECTIONS_KEY) ?? '{}');
    return v && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).filter((e): e is [string, SectionState] => STATES.includes(e[1] as SectionState))) : {};
  } catch {
    return {};
  }
}

/** The confirmation of a delete: its question, what it means and its button, for one chat or several. */
export function deleteAsked(chats: Pick<Conversation, 'title'>[]): { question: string; detail: string; action: string } {
  return chats.length === 1
    ? { question: `Delete “${chats[0].title}” for good, with all its messages and files?`, detail: 'Its runs stay in the agent’s run log.', action: 'Delete chat' }
    : { question: `Delete ${chats.length} chats for good, with all their messages and files?`, detail: 'Their runs stay in the agents’ run logs.',
      action: `Delete ${chats.length} chats` };
}
