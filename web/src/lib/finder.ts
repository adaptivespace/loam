// The @ finder (ADR 0046): @ typed at the start of a word in the chat's composer opens it over the chat, a list on
// the left and the highlighted option's preview on the right, with All / Notes / Reader / Tasks / Contacts / Agents tabs.
// Notes and the other items are what your Ctrl/Cmd+K search finds (GET /search's groups, loam/search.py), so @
// and ⌘K find the same things. Agents only where a name addresses the message, its first word: picking one does what
// completing @name always did. The page is components/NoteFinder.svelte; this is what it lists, what its keys do and
// what it writes into your message.

import type { Agent } from './agents';
import { addressable, suggestions } from './chat';
import type { Goal } from './store.svelte';

export type Tab = 'all' | 'notes' | 'reader' | 'tasks' | 'contacts' | 'agents';
export const TABS: [Tab, string][] = [['all', 'All'], ['notes', 'Notes'], ['reader', 'Reader'], ['tasks', 'Tasks'], ['contacts', 'Contacts'], ['agents', 'Agents']];
/** A passage's panel adds notes only (its agent is picked in its header): the tabs it had. */
export const NOTE_TABS: [Tab, string][] = [['all', 'All'], ['notes', 'Notes'], ['agents', 'Agents']];

/** The other kinds @ adds, as loam/chat_items.py and the search name them, in the tabs' order. */
export type ItemKind = 'article' | 'highlight' | 'goal' | 'contact';
export const ITEM_KINDS: ItemKind[] = ['article', 'highlight', 'goal', 'contact'];
const TAB_OF: Record<ItemKind, Tab> = { article: 'reader', highlight: 'reader', goal: 'tasks', contact: 'contacts' };
/** An item your search found (a hit of GET /search of one of ITEM_KINDS): a highlight's title is its document's. */
export type ItemHit = { kind: ItemKind; id: string; title: string; snippet: string[]; book?: boolean; document_id?: string; goal?: Goal; link?: string };
/** An item added to a message: the chip it shows (loam/chat.py: `items` of a message); `gone` once it's deleted, when no
 *  agent gets its copy; `link` where it opens (none for a task, which opens on the board). */
export type AddedItem = { id?: string; kind: ItemKind; ref: string; title: string; gone?: boolean; link?: string | null };

/** A note your search found (a `note` hit of GET /search). */
export type NoteHit = { vault_id: number; vault: string; path: string; title: string; snippet: string[] };
/** A note added to a message: the chip it shows (loam/chat.py: `notes` of a message); `moved` once it's no longer at
 *  that path, `hidden` once its folder is hidden from agents: either way no agent gets its copy. */
export type AddedNote = { id?: string; vault_id: number; path: string; title: string; moved?: boolean; hidden?: boolean };
/** What the finder lists: an agent, or a note or another item with whether the agent the message is for may read it. */
export type Option = { kind: 'agent'; agent: Agent } | { kind: 'note'; note: NoteHit; readable: boolean } | { kind: 'item'; item: ItemHit; readable: boolean };

export const noteKey = (n: Pick<NoteHit, 'vault_id' | 'path'>) => `${n.vault_id}:${n.path}`;
export const itemKey = (i: Pick<AddedItem, 'kind' | 'ref'>) => `${i.kind}:${i.ref}`;
export const hitKey = (h: ItemHit) => itemKey({ kind: h.kind, ref: h.id });

/** The hits of GET /search's groups the finder lists: the notes, and the other items in the tabs' order. */
export function hits(groups: { kind: string; hits: unknown[] }[]): { notes: NoteHit[]; items: ItemHit[] } {
  const of = (kind: string) => groups.find((g) => g.kind === kind)?.hits ?? [];
  return { notes: of('note') as NoteHit[], items: ITEM_KINDS.flatMap((kind) => (of(kind) as Omit<ItemHit, 'kind'>[]).map((h) => ({ ...h, kind }))) };
}

/** Whether `agent` reads items of `kind` by its scopes: loam/search.py's kinds_for, the rule its read routes apply.
 *  Goals read by `assigned` count, though one outside its reach is the server's to refuse (it can't be known here).
 *  With no agent chosen yet, the server judges when you send. */
export function readsKind(agent: Agent | null, kind: ItemKind): boolean {
  if (!agent) return true;
  const s = agent.scopes ?? [];
  if (kind === 'goal') return s.includes('read') || s.includes('assigned');
  if (kind === 'contact') return s.includes('read') && s.includes('contacts');
  return s.includes('reading');
}

/** Why the chosen agent can't be given an item of this kind, as the finder says it. */
export const unreadable = (name: string, kind: ItemKind) =>
  kind === 'goal' ? `@${name} reads no tasks` : kind === 'contact' ? `@${name} doesn’t read your contacts` : `@${name} doesn’t read your library`;

/** A short word for what an option is: each row in All says it. */
export function label(o: Option): string {
  if (o.kind !== 'item') return o.kind === 'agent' ? 'Agent' : 'Note';
  const k = o.item.kind;
  return k === 'article' ? (o.item.book ? 'Book' : 'Article') : k === 'highlight' ? 'Highlight' : k === 'goal' ? 'Task' : 'Contact';
}

/** What a picked item puts in your message and on its chip: its title; a highlight's, under its document's. */
export const itemTitle = (h: ItemHit) => (h.kind === 'highlight' ? `Highlight in ${h.title}` : h.title);

/** Where the @ that opens the finder is, when what was just put in (`inserted`: typed, composed or pasted, not deleted)
 *  leaves an @ before the caret, at the start of the message or of a word: an address in an email doesn't open it. By
 *  the text, not the input's `data`, which a phone's keyboard composing a word doesn't give as "@". */
export function opens(text: string, caret: number, inserted: boolean): number | null {
  if (!inserted || text[caret - 1] !== '@') return null;
  return caret === 1 || /\s/.test(text[caret - 2]) ? caret - 1 : null;
}

/** The agent you've named in full, where the @ addresses the message, once you type a space after its name (any case):
 *  the finder picks it and you go on writing, as `@assistant What's on?` typed in one go always did. Not while a longer
 *  enabled name goes on from there (`rv` and `rv two words`): the space may be that name's, so the finder stays open
 *  with both. */
export function spoken(query: string, agents: Agent[], addresses: boolean): Agent | null {
  const name = query.trim().toLocaleLowerCase();
  if (!addresses || !name || !/\s$/.test(query)) return null;
  const names = addressable(agents).map((a) => a.name.toLocaleLowerCase());
  if (names.some((n) => n.startsWith(`${name} `))) return null;
  return addressable(agents).find((a) => a.name.toLocaleLowerCase() === name) ?? null;
}

/** Whether an @ at `at` is the message's first word, where a name says who it's for (a new chat's agent, a hand-off). */
export const addressing = (text: string, at: number) => text.slice(0, at).trim() === '';

/** Whether `agent` may read a note of `vault`: a grant on it. With no agent chosen yet, the server judges when you send. */
export const readableBy = (agent: Agent | null, vault: number) => !agent || (agent.vault_grants ?? []).some((g) => g.vault_id === vault);

/** The finder's list for a tab: the agents your text starts (as completing @name, lib/chat's `suggestions`) where an
 *  @ addresses the message, then the notes your search found, then its other items in the tabs' order, each
 *  marked readable or not by `chosen`. */
export function options(tab: Tab, query: string, agents: Agent[], notes: NoteHit[], addresses: boolean, chosen: Agent | null,
  items: ItemHit[] = []): Option[] {
  const people: Option[] = addresses && (tab === 'all' || tab === 'agents') ? suggestions(query.trim(), agents).map((agent) => ({ kind: 'agent', agent })) : [];
  const found: Option[] = tab === 'all' || tab === 'notes' ? notes.map((note) => ({ kind: 'note', note, readable: readableBy(chosen, note.vault_id) })) : [];
  const others: Option[] = items.filter((i) => tab === 'all' || TAB_OF[i.kind] === tab).map((item) => ({ kind: 'item', item, readable: readsKind(chosen, item.kind) }));
  return [...people, ...found, ...others];
}

/** A title split into plain and matched parts, alternately (plain first), as the palette's snippets are: each word that
 *  starts with one of the query's words has that start matched, any case, as the search matches a note. */
export function marked(title: string, query: string): string[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const parts: string[] = [''];
  for (const piece of title.split(/(\s+)/)) {
    const hit = words.filter((w) => piece.toLocaleLowerCase().startsWith(w)).sort((a, b) => b.length - a.length)[0];
    if (hit) parts.push(piece.slice(0, hit.length), piece.slice(hit.length));
    else parts[parts.length - 1] += piece;
  }
  return parts;
}

/** What a key in the finder's field does: move the highlight, switch tab (Tab, Shift+Tab back), pick the highlighted
 *  option (Enter; with Shift, and keep the finder open), or close it (Escape; Enter with nothing to pick closes it and
 *  sends the message, as Enter in the message does). */
export type Act = { do: 'move'; to: number } | { do: 'tab'; to: Tab } | { do: 'pick'; keep: boolean } | { do: 'close'; send: boolean };
export function act(e: Pick<KeyboardEvent, 'key' | 'shiftKey'>, at: number, count: number, tab: Tab, tabs = TABS): Act | null {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') return count ? { do: 'move', to: (at + (e.key === 'ArrowDown' ? 1 : count - 1)) % count } : null;
  if (e.key === 'Tab') {
    const i = tabs.findIndex(([t]) => t === tab);
    return { do: 'tab', to: tabs[(i + (e.shiftKey ? tabs.length - 1 : 1)) % tabs.length][0] };
  }
  if (e.key === 'Enter') return count ? { do: 'pick', keep: e.shiftKey } : { do: 'close', send: !e.shiftKey };
  if (e.key === 'Escape') return { do: 'close', send: false };
  return null;
}

/** The part of your message the finder writes: from `at`, `length` characters, the @ that opened it at first;
 *  `added`, how many notes it has put there. */
export type Spot = { at: number; length: number; added: number };
export const spotAt = (at: number): Spot => ({ at, length: 1, added: 0 });

const splice = (text: string, s: Spot, put: string) => text.slice(0, s.at) + put + text.slice(s.at + s.length);

/** A note or another item picked: its title where the @ was, after the ones picked before it in this finder (", " between). */
export function putNote(text: string, s: Spot, title: string): { text: string; spot: Spot } {
  const put = s.added ? `${text.slice(s.at, s.at + s.length)}, ${title}` : title;
  return { text: splice(text, s, put), spot: { at: s.at, length: put.length, added: s.added + 1 } };
}

/** An agent picked, its @ the message's first word: `@name ` and the rest of the message, as completing a name always
 *  did; the caret after the name. */
export function putAgent(text: string, s: Spot, name: string): { text: string; caret: number } {
  return { text: `@${name} ${text.slice(s.at + s.length).trimStart()}`, caret: name.length + 2 };
}

/** The finder closed: with nothing picked, what you typed in it goes back into the message after the @, so nothing you
 *  typed is lost; after a note, a space follows its title. The caret after either. */
export function closed(text: string, s: Spot, query: string): { text: string; caret: number } {
  if (!s.added) return { text: splice(text, s, `@${query}`), caret: s.at + 1 + query.length };
  const end = s.at + s.length;
  const spaced = /^\s/.test(text.slice(end)) ? text : `${text.slice(0, end)} ${text.slice(end)}`;
  return { text: spaced, caret: end + 1 };
}

/** The preview of a note's text (its body, after the frontmatter): how many words, and its first paragraph that isn't a
 *  heading, cut at `max` characters. */
export function preview(text: string, max = 280): { words: number; lead: string } {
  const words = text.split(/\s+/).filter((w) => /\w/.test(w)).length;
  const para = text.split(/\n\s*\n/).map((p) => p.trim()).find((p) => p && !p.startsWith('#') && !p.startsWith('```') && !p.startsWith('![[')) ?? '';
  const flat = para.replace(/\s+/g, ' ');
  return { words, lead: flat.length > max ? `${flat.slice(0, max - 1).trimEnd()}…` : flat };
}
