// Knowledge's data: your vaults, each one's notes, its latest changes, a search across those in scope, and which
// scope you were on (All, or one vault by its tag), kept in this browser. And what editing does to them: a note
// created, renamed, deleted or appended to, an image added; saving a note's text is lib/notesave. The changelog:
// the last day of the vaults in scope, a day of activity more with each Show older.

import { api, beacon } from './api';
import { drafts, draftKey } from './drafts';
import type { Change, Changelog, Entry, Note, NoteSource, Order, Vault } from './knowledge';
import { NEWEST, noteUrl, resolvedIn } from './knowledge';
import { needs, type Review } from './needs.svelte';
import { toast } from './toasts.svelte';

export type Found = Entry & { vault: number };
export { heldLink, type Held, type Review } from './needs.svelte';
const SCOPE = 'loam.knowledge.scope';
const SEEN = 'loam.knowledge.seen';
const ORDER = 'loam.knowledge.order';
const TREE = 'loam.knowledge.tree-reversed';
const OUTLINE = 'loam.knowledge.outline-shut';

// Deletes waiting out their Undo, here rather than on the page, so leaving Knowledge never drops one: each is
// sent at once, by a request that outlives the page, if the page closes first.
const waiting = new Map<string, () => void>();
if (typeof window !== 'undefined') window.addEventListener('pagehide', () => [...waiting.values()].forEach((send) => send()));

function stored<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
}
function store(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // a private window or blocked storage: the page works on without remembering
  }
}
function storedOrder(): Order {
  const o = stored<Partial<Order> | null>(ORDER, NEWEST);
  return { by: o?.by === 'title' ? 'title' : 'updated', reversed: o?.reversed === true };
}

class Knowledge {
  vaults = $state<Vault[] | null>(null);
  notes = $state<Record<number, Entry[]>>({});
  totals = $state<Record<number, number>>({}); // how many notes each has: more than `notes` holds past the first 1,000
  unloaded = $state<Record<number, boolean>>({}); // a vault whose notes couldn't be loaded
  changes = $state<Record<number, Change[]>>({});
  /** Needs you, as your Inbox has it (lib/needs): the questions, and the vaults a job's sources wait on for their
   *  levels. */
  get review() {
    return needs.review;
  }
  get held() {
    return needs.held;
  }
  log = $state<Changelog | null>(null); // the changelog: the last day, and each older one you asked for
  logScope = ''; // the scope `log` is of: another's is cleared rather than shown meanwhile
  private reloading: Promise<void> = Promise.resolve(); // the latest loadLog, till its log is shown
  private loads = 0; // loadLog's asked: an answer to one before the latest is dropped
  failed = $state(false);
  scope = $state<string>(stored(SCOPE, 'all')); // 'all', or a vault's id
  /** The newest change you'd seen in each vault the last time you opened Changes: what came after it is new. */
  seen = $state<Record<number, string>>(stored(SEEN, {}));

  get inScope(): Vault[] {
    return (this.vaults ?? []).filter((v) => this.scope === 'all' || String(v.id) === this.scope);
  }

  /** How the typed lists and a search's notes are sorted; whether the tree's notes run Z→A (by name always, its own);
   *  whether the outline beside a note is folded away. */
  order = $state<Order>(storedOrder());
  treeReversed = $state<boolean>(stored<unknown>(TREE, false) === true);
  outlineShut = $state<boolean>(stored<unknown>(OUTLINE, false) === true);

  pick(scope: string) {
    this.scope = scope;
    store(SCOPE, scope);
  }

  sortBy(order: Order) {
    this.order = order;
    store(ORDER, order);
  }

  reverseTree(reversed: boolean) {
    this.treeReversed = reversed;
    store(TREE, reversed);
  }

  shutOutline(shut: boolean) {
    this.outlineShut = shut;
    store(OUTLINE, shut);
  }

  async load() {
    try {
      const { vaults } = await api.get<{ vaults: Vault[] }>('/vaults');
      this.vaults = vaults;
      if (this.scope !== 'all' && !vaults.some((v) => String(v.id) === this.scope)) this.pick('all');
      await Promise.all(vaults.map((v) => this.loadNotes(v.id)));
      this.failed = false;
    } catch {
      this.failed = true;
    }
  }

  async loadNotes(vault: number) {
    try {
      const r = await api.get<{ notes: Entry[]; total: number }>(`/vaults/${vault}/notes?limit=1000`);
      this.notes[vault] = r.notes;
      this.totals[vault] = r.total;
      this.unloaded[vault] = false;
    } catch {
      this.unloaded[vault] = true;
    }
  }

  async loadChanges() {
    const pairs = await Promise.all(this.inScope.map((v) => api.get<{ changes: Change[] }>(`/vaults/${v.id}/changes?limit=50`)
      .then((r) => [v.id, r.changes] as const).catch(() => [v.id, [] as Change[]] as const)));
    this.changes = { ...this.changes, ...Object.fromEntries(pairs) };
  }

  /** The last 24 hours of the vaults in scope, from the start: older days asked for before go. The scope's log stays
   *  meanwhile (Changes pressed again, say), so Show older can be pressed on it while this is on its way. */
  loadLog(): Promise<void> {
    const scope = this.scope;
    if (this.logScope !== scope) this.log = null;
    this.logScope = scope;
    return (this.reloading = this.fetchLog(scope));
  }

  private async fetchLog(scope: string) {
    const n = ++this.loads;
    try {
      const log = await api.get<Changelog>(`/ingest/changelog${scope === 'all' ? '' : `?vault_id=${scope}`}`);
      if (this.scope === scope && this.loads === n) this.log = log;
    } catch {
      toast('Couldn’t load what changed; try again', { tone: 'error' });
    }
  }

  /** Show older: the day of activity before the oldest shown, under it. Pressed while the log is loaded again, the day
   *  before the one that brings: else that log, landing, would replace the older day, or the older day be dropped. */
  async loadOlder() {
    await this.reloading;
    const was = this.log, scope = this.scope;
    if (!was?.older) return;
    try {
      const day = await api.get<Changelog>(`/ingest/changelog?before=${encodeURIComponent(was.older)}${scope === 'all' ? '' : `&vault_id=${scope}`}`);
      if (this.log === was) this.log = { ...day, to: was.to, entries: [...was.entries, ...day.entries] };
    } catch {
      toast('Couldn’t load older changes; try again', { tone: 'error' });
    }
  }

  async loadReview() {
    try {
      await needs.load();
    } catch {
      toast('Couldn’t load what needs you; try again', { tone: 'error' });
    }
  }

  /** You filed what the curator asked you about yourself, or dismiss it: it leaves Needs you, and the changelog marks it
   *  (`marked`, wherever you did it). */
  async resolve(r: Review, outcome: 'filed' | 'dismissed') {
    try {
      await needs.resolve(r, outcome);
    } catch {
      toast('Couldn’t do that; try again', { tone: 'error' });
    }
  }

  /** A question settled, here or in your Inbox: the changelog's entry says what became of it. */
  marked(r: Review, outcome: 'filed' | 'dismissed') {
    if (this.log) this.log.entries = resolvedIn(this.log.entries, r.kind, r.id, outcome, new Date().toISOString());
  }

  /** You've looked at the vaults' changes: what's there now is no longer new. */
  markSeen() {
    for (const v of this.inScope) if (this.changes[v.id]?.[0]) this.seen[v.id] = this.changes[v.id][0].sha;
    store(SEEN, this.seen);
  }

  /** The changes in a vault newer than the one you last saw (all of them the first time is none: nothing to compare). */
  fresh(vault: number): Set<string> {
    const list = this.changes[vault] ?? [];
    const at = list.findIndex((c) => c.sha === this.seen[vault]);
    return new Set(this.seen[vault] ? list.slice(0, at < 0 ? list.length : at).map((c) => c.sha) : []);
  }

  async search(q: string, vaults: Vault[] = this.inScope): Promise<Found[]> {
    const lists = await Promise.all(vaults.map((v) => api.get<{ notes: Entry[] }>(`/vaults/${v.id}/notes?limit=100&q=${encodeURIComponent(q)}`)
      .then((r) => r.notes.map((n) => ({ ...n, vault: v.id }))).catch(() => [] as Found[])));
    return lists.flat();
  }

  note(vault: number, path: string) {
    return api.get<Note>(noteUrl(vault, path));
  }

  /** Where a note came from: the articles and notes the curator filed into it, latest first. */
  async sourcesOf(vault: number, path: string): Promise<NoteSource[]> {
    return (await api.get<{ sources: NoteSource[] }>(`/ingest/sources?vault_id=${vault}&path=${encodeURIComponent(path)}`)).sources;
  }

  diff(vault: number, sha: string, path: string) {
    return api.get<{ diff: string; truncated: boolean }>(`/vaults/${vault}/changes/${sha}/diff?path=${encodeURIComponent(path)}`);
  }

  // --- editing ---------------------------------------------------------------------------------------------------

  /** A note as it is now, in its vault's list: after a save, or one made here. */
  keep(n: Note) {
    const entry: Entry = { path: n.path, title: n.title, type: n.type, tags: n.tags, aliases: n.aliases, updated: n.updated, etag: n.etag,
      conflict: n.conflict, ...(n.hidden ? { hidden: true } : {}) };
    const list = this.notes[n.vault_id] ?? [];
    const at = list.findIndex((e) => e.path === n.path);
    this.notes[n.vault_id] = at < 0 ? [entry, ...list] : list.with(at, entry);
    if (at < 0) this.totals[n.vault_id] = (this.totals[n.vault_id] ?? 0) + 1;
  }

  /** A note off its vault's list (deleted, or renamed away); `back` puts it back (an undone delete). */
  forget(vault: number, path: string): () => void {
    const list = this.notes[vault] ?? [];
    const at = list.findIndex((e) => e.path === path);
    if (at < 0) return () => {};
    const entry = list[at];
    this.notes[vault] = list.toSpliced(at, 1);
    this.totals[vault] = Math.max(0, (this.totals[vault] ?? 1) - 1);
    return () => {
      if ((this.notes[vault] ?? []).some((e) => e.path === path)) return;
      this.notes[vault] = [entry, ...(this.notes[vault] ?? [])];
      this.totals[vault] = (this.totals[vault] ?? 0) + 1;
    };
  }

  async create(vault: number, path: string, body: string): Promise<Note> {
    const n = await api.put<Note>(noteUrl(vault, path), { body });
    this.keep(n);
    return n;
  }

  async rename(vault: number, path: string, to: string): Promise<Note> {
    const n = await api.patch<Note>(noteUrl(vault, path), { rename: to });
    this.forget(vault, path);
    this.keep(n);
    void this.loadNotes(vault); // the notes whose links it rewrote changed too
    return n;
  }

  /** A note deleted: off its list at once, from GitHub when `commit` is called (its Undo time up), or as the page
   *  closes. `undo` puts it back: in the list, or, when the delete went already, on GitHub again from its text. */
  deleteLater(n: Note): { commit: () => void; undo: () => Promise<void> } {
    const key = `${n.vault_id}:${n.path}`;
    const url = `${noteUrl(n.vault_id, n.path)}?etag=${n.etag}`;
    const back = this.forget(n.vault_id, n.path);
    let at: 'waiting' | 'sent' | 'undone' = 'waiting';
    const gone = () => void drafts.del(draftKey(n.vault_id, n.path)); // a draft the delete left for Undo: no longer wanted
    waiting.set(key, () => {
      waiting.delete(key);
      at = 'sent';
      beacon('DELETE', url);
      gone();
    });
    return {
      commit: () => {
        if (at !== 'waiting') return;
        waiting.delete(key);
        at = 'sent';
        api.del(url).then(gone, (err) => {
          back();
          toast(`Couldn’t delete “${n.title}”: ${err instanceof Error ? err.message : 'try again'}`, { tone: 'error' });
        });
      },
      undo: async () => {
        const was = at;
        if (was === 'undone') return;
        at = 'undone';
        waiting.delete(key);
        if (was === 'waiting') return back();
        await this.create(n.vault_id, n.path, n.body).catch(() => toast(`Couldn’t bring “${n.title}” back`, { tone: 'error' }));
      },
    };
  }

  async append(vault: number, path: string, text: string): Promise<Note> {
    const n = await api.patch<Note>(noteUrl(vault, path), { append: text });
    this.keep(n);
    return n;
  }

  /** The files a vault's notes may embed, for `![[` (loaded once a visit). */
  files = $state<Record<number, string[]>>({});
  async loadFiles(vault: number): Promise<string[]> {
    if (!this.files[vault]) this.files[vault] = (await api.get<{ files: string[] }>(`/vaults/${vault}/files`).catch(() => ({ files: [] }))).files;
    return this.files[vault];
  }

  /** An image pasted into a note: committed to the vault's Attachments/, its path. */
  async upload(vault: number, file: File): Promise<string> {
    const form = new FormData();
    form.append('file', file);
    const { path } = await api.upload<{ path: string }>(`/vaults/${vault}/files`, form);
    this.files[vault] = [...(this.files[vault] ?? []), path];
    return path;
  }
}

export const knowledge = new Knowledge();
needs.resolved = (r, outcome) => knowledge.marked(r, outcome); // settled in your Inbox too: the changelog says so
