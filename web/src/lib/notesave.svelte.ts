// Saving a note you edit: saving is committing. Every change is kept at once as a local draft (lib/drafts), and
// committed when you pause (IDLE_MS after the last keystroke), when you leave the note, or on ⌘S: one commit per pause,
// never one per keystroke, each with the ETag of the version it replaces. A 412 (the note changed meanwhile: on GitHub,
// in Obsidian, by an agent) is a conflict you settle (components/NoteConflict.svelte); offline, the draft waits and is
// committed when the connection is back. Text with conflict markers in it waits for ⌘S: a pause never pushes them.
// The header says which of these it is. A note is anything served in a note's shape (`body`, `etag`) at a URL that takes
// `PUT {body, etag}`: a vault's note, or USER.md. The draft keeps the saves on their way too: one that landed
// while its answer was lost (a tab closed while saving, a reload's save landing after the new page read the note) is
// your own, not a change made elsewhere.

import { api, HttpError } from './api';
import { drafts, type Draft } from './drafts';
import type { Note } from './knowledge';
import { sides } from './noteedit';

export const IDLE_MS = 30_000;
const KEEP_MS = 400; // the draft is written this long after the last keystroke
const LEAVE_TRIES = 5; // commits leaving makes, at most, to catch up with what was typed while one was on its way
const PENDING = 5; // texts kept as sent without an answer, at most: the oldest dropped is a conflict, never a wrong "yours"
const MAYBE_LANDED = [0, 502, 504]; // no answer, or a proxy's timeout: the save may have been made all the same
export type SaveState = 'saved' | 'unsaved' | 'saving' | 'offline' | 'conflict' | 'failed';
type Saved = Pick<Note, 'body' | 'etag'>;
export type Clash<N extends Saved = Note> = { base: string; mine: string; theirs: N };

export class NoteSave<N extends Saved = Note> {
  state = $state<SaveState>('saved');
  error = $state('');
  clash = $state<Clash<N> | null>(null);
  held = $state(false); // the text has conflict markers: committed on ⌘S only
  private etag: string;
  private base: string; // the text of the version `etag` is
  private text: string; // the whole file, as you have it now
  // The texts sent against `etag` whose answer hasn't come (the page before's too, from its draft): the note reading as
  // one of them is your own save, not a change made elsewhere. Kept in the draft; cleared when the etag moves (a save
  // landed, a conflict settled, the note taken from elsewhere), so an older text of yours put back elsewhere is a
  // conflict; one refused for sure is dropped. staff-engineer: the last PENDING only, each a whole copy of the file.
  private pending: string[] = [];
  private idle: ReturnType<typeof setTimeout> | undefined;
  private keep: ReturnType<typeof setTimeout> | undefined;
  private sending: Promise<void> | null = null;
  private again = false;
  private left = false; // the note was left: no more waiting for a pause (what's pending was committed on leaving)
  private paused = false; // a change in place waits for its Undo or Done (#87): no commit on a pause meanwhile
  private gone = false; // the note was deleted: nothing more to commit or keep
  private readonly onOnline = () => this.state === 'offline' && !this.paused && void this.commit();

  /** `url`: where the note is saved (lib/knowledge `noteUrl` for a vault's); `key`: its draft's (lib/drafts `draftKey`). */
  constructor(private readonly url: string, private readonly key: string, note: N, private saved: (n: N) => void) {
    this.etag = note.etag;
    this.base = this.text = note.body;
    window.addEventListener('online', this.onOnline);
  }

  get dirty() {
    return this.text !== this.base;
  }

  /** A draft left from before (a reload, a crash, offline): the text to go on with when it's of the note as it is now,
   *  or your own save made it so; a conflict when it changed otherwise since; null when there's none, or nothing in it. */
  async restore(current: N): Promise<string | null> {
    const d = await drafts.get(this.key);
    if (!d || d.text === current.body) {
      if (d) void drafts.del(this.key);
      return null;
    }
    // Of the note as it is; or of your own save, landed with its answer lost (a tab closed while saving): an edit of it.
    if (d.etag === current.etag || d.pending?.includes(current.body)) {
      if (d.etag === current.etag) this.pending = d.pending ?? []; // the page before's save may land yet (a reload)
      this.change(d.text);
      return d.text;
    }
    this.conflict({ base: d.base, mine: d.text, theirs: current });
    return null;
  }

  /** You typed: the draft is kept, and a commit waits for a pause. */
  change(text: string) {
    this.text = text;
    this.held = !!sides(text);
    if (this.state === 'conflict' || this.gone) return;
    clearTimeout(this.keep);
    if (!this.dirty) {
      clearTimeout(this.idle);
      if (this.state !== 'saving') this.state = 'saved';
      void drafts.del(this.key);
      return;
    }
    if (this.state !== 'offline' && this.state !== 'saving') this.state = 'unsaved';
    this.keep = setTimeout(() => this.store(), KEEP_MS);
    this.schedule();
  }

  /** The draft, kept: not while a change in place waits for its Undo or Done (another tab would take up the agent's text
   *  and commit it on a pause), unless `now`, as a commit goes. */
  private store(now = false) {
    if (this.dirty && !this.gone && (now || !this.paused)) void drafts.put({ key: this.key, text: this.text, etag: this.etag, base: this.base, pending: this.pending, at: new Date().toISOString() } satisfies Draft);
  }

  private schedule() {
    clearTimeout(this.idle);
    if (!this.left && !this.held && !this.paused) this.idle = setTimeout(() => void this.commit(), IDLE_MS);
  }

  /** A change in place put into the text, its Undo · Done bar untouched (#87): no commit on a pause, or on the
   *  connection's return, while `on`, nor a draft of it (what you typed before is kept as one now), so nothing an agent
   *  wrote is saved while you aren't looking, here or in another tab. ⌘S, Done and leaving the note commit as ever. Off
   *  (typing, Done, Undo): the draft and the pause's commit as usual again. */
  pause(on: boolean) {
    if (on) {
      clearTimeout(this.idle);
      clearTimeout(this.keep);
      this.store();
    }
    this.paused = on;
    if (on || !this.dirty || this.state === 'conflict') return;
    this.store();
    if (this.state !== 'saving') this.schedule();
  }

  /** Commit now (a pause, ⌘S, leaving): one at a time; what's typed while one is on its way goes in the next. */
  async commit(): Promise<void> {
    clearTimeout(this.idle);
    if (this.state === 'conflict' || this.gone) return;
    clearTimeout(this.keep);
    if (!this.sending && this.dirty && !this.pending.includes(this.text)) this.pending = [...this.pending, this.text].slice(-PENDING);
    // Kept now, with the save about to go, whatever becomes of it: leaving the page (pagehide) gives the draft's timer
    // no time, and the save's answer may never come.
    this.store(true);
    if (this.sending) {
      this.again = true;
      return this.sending;
    }
    if (!this.dirty) {
      this.state = 'saved';
      return;
    }
    this.sending = this.send(this.text).finally(() => {
      this.sending = null;
      if (this.again) {
        this.again = false;
        void this.commit();
      }
    });
    return this.sending;
  }

  private landed(n: N, body: string) {
    this.etag = n.etag;
    this.base = n.body;
    this.pending = [];
    if (this.text === body) {
      this.state = 'saved';
      void drafts.del(this.key);
    } else {
      this.state = 'unsaved'; // typed while it went: the next commit takes it
      this.store();
      this.schedule();
    }
    this.saved(n);
  }

  private async send(body: string) {
    this.state = 'saving';
    this.error = '';
    try {
      this.landed(await api.put<N>(this.url, { body, etag: this.etag }), body);
    } catch (err) {
      const theirs = err instanceof HttpError && err.status === 412 ? (err.body?.note as N | undefined) : undefined;
      if (theirs && (theirs.body === body || this.pending.includes(theirs.body))) {
        // It reads so already: your own save, landed by another way (leaving, as you came back). When it's an earlier
        // one (the page before's), what you asked to commit goes again, on it; text with conflict markers waits for ⌘S.
        this.landed(theirs, theirs.body);
        if (theirs.body !== body && !this.held) this.again = true;
      } else if (theirs) {
        this.conflict({ base: this.base, mine: this.text, theirs });
      } else if (err instanceof HttpError && err.status === 0) {
        this.state = 'offline'; // the draft waits; the connection's return commits it, or the next try
        this.schedule();
      } else {
        if (err instanceof HttpError && !MAYBE_LANDED.includes(err.status)) this.pending = this.pending.filter((t) => t !== body); // refused: not made
        this.state = 'failed';
        this.error = err instanceof HttpError && err.status === 404 ? 'This note isn’t there any more: your text is kept here.' : err instanceof Error ? err.message : 'Couldn’t save.';
        if (err instanceof HttpError && err.status >= 500) this.schedule(); // GitHub or the vault busy: tried again after a while
      }
    }
  }

  /** The text met another version: shown side by side until you settle it. */
  conflict(clash: Clash<N>) {
    clearTimeout(this.idle);
    this.clash = clash;
    this.state = 'conflict';
  }

  /** Settle a conflict with this text, over the version `theirs` is: committed now when `now`, else edited first. */
  settle(theirs: N, text: string, now: boolean) {
    this.etag = theirs.etag;
    this.base = theirs.body;
    this.pending = [];
    this.clash = null;
    this.state = 'saved';
    this.change(text);
    if (now) void this.commit();
  }

  /** The note was replaced as a whole (taken from elsewhere): nothing of yours is pending. */
  reset(note: N) {
    clearTimeout(this.idle);
    clearTimeout(this.keep);
    this.etag = note.etag;
    this.base = this.text = note.body;
    this.pending = [];
    this.held = false;
    this.clash = null;
    this.state = 'saved';
    void drafts.del(this.key);
  }

  /** Leaving the note: what's pending is committed, what was typed while a commit was on its way too. Settles once
   *  nothing is pending, or a commit couldn't be made (offline, refused, a conflict): then the draft keeps it for next
   *  time. Markers left in the text are kept as a draft, never committed on the way out. */
  async leave(): Promise<void> {
    window.removeEventListener('online', this.onOnline);
    this.left = true;
    clearTimeout(this.idle);
    if (this.held) return this.store();
    for (let i = 0; i < LEAVE_TRIES && !this.gone && this.dirty && !['conflict', 'failed', 'offline'].includes(this.state); i++) await this.commit();
    if (this.sending) await this.sending;
  }

  /** The note is gone (deleted here): nothing to commit, nothing to keep. */
  drop() {
    clearTimeout(this.idle);
    clearTimeout(this.keep);
    this.gone = true;
    window.removeEventListener('online', this.onOnline);
    void drafts.del(this.key);
  }
}
