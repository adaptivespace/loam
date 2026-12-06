// Saving a form as you type (docs/UI.md, Contacts): each change waits for a pause (WAIT_MS after the last one), or a
// flush (leaving a field, the form or the page), then the latest values go in one save. One save at a time: a change
// made while one is on its way waits for it, then goes in the next, so a new contact is made once, never twice. A save
// that fails keeps its values for the next flush, and says so once, as it starts failing, not on every retry. `cancel`
// holds what's waiting (a blank name): nothing is saved, and the form stays edited, until the next change; a change
// `held` saves, but the form stays edited all the same (part of it left out). `close` stops it for good (a delete).
// The state words are AboutYou's and Knowledge's: Saved, Edited, Saving…, Not saved.

export const WAIT_MS = 800;
export type AutoState = 'saved' | 'unsaved' | 'saving' | 'failed';
export const STATE_WORD: Record<AutoState, string> = { saved: 'Saved', unsaved: 'Edited', saving: 'Saving…', failed: 'Not saved' };
/** How a save goes: `keepalive` when the page is closing, so it outlives it. */
export type SaveHow = { keepalive: boolean };

export class AutoSave<T> {
  state = $state<AutoState>('saved');
  private latest: T | null = null; // what's waiting to be saved
  private held = false; // what was typed isn't to be saved as it is (cancel): edited, not saved
  private closed = false;
  private failing = false; // the last save failed: told once, not again for each retry
  private keepalive = false; // the next save outlives the page
  private timer: ReturnType<typeof setTimeout> | undefined;
  private sending: Promise<void> | null = null;
  private again = false;

  /** `send` saves the values (and throws when it can't); `failed` hears why, as saving starts to fail. */
  constructor(private readonly send: (v: T, how: SaveHow) => Promise<void>, private readonly failed: (err: unknown) => void, private readonly wait = WAIT_MS) {}

  /** Whether what was typed is held back, unsaved (a blank name). */
  get holding() {
    return this.held;
  }

  /** Something changed: these values wait for a pause. `held`: they're not all you typed (a field left out), so once
   *  saved the form is still edited. */
  change(v: T, held = false) {
    if (this.closed) return;
    this.latest = v;
    this.held = held;
    if (this.state !== 'saving') this.state = 'unsaved';
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.flush(), this.wait);
  }

  /** Nothing to save after all, for now: what's waiting is dropped, and the form stays edited until the next change. */
  cancel() {
    clearTimeout(this.timer);
    this.latest = null;
    this.held = true;
    if (this.state !== 'saving') this.state = 'unsaved';
  }

  /** No more saves, ever: what's waiting is dropped (a save on its way still lands). */
  close() {
    clearTimeout(this.timer);
    this.latest = null;
    this.held = false;
    this.closed = true;
  }

  /** Save what's waiting now (`keepalive` as the page closes); resolves once it, and anything that joined it, is saved
   *  or has failed. */
  flush(how: Partial<SaveHow> = {}): Promise<void> {
    clearTimeout(this.timer);
    if (how.keepalive && this.latest !== null && !this.closed) this.keepalive = true; // for the save this starts, or the next
    if (this.sending) this.again = true;
    else if (this.latest !== null && !this.closed) this.sending = this.run().finally(() => (this.sending = null));
    return this.sending ?? Promise.resolve();
  }

  private async run() {
    do {
      this.again = false;
      const v = this.latest;
      if (v === null || this.closed) {
        this.keepalive = false;
        break;
      }
      this.latest = null;
      this.state = 'saving';
      const keepalive = this.keepalive;
      this.keepalive = false;
      try {
        await this.send(v, { keepalive });
      } catch (err) {
        this.latest ??= v; // kept for the next flush, unless something newer is already waiting
        this.state = 'failed';
        if (!this.failing) this.failed(err);
        this.failing = true;
        return;
      }
      this.failing = false;
      this.state = this.latest === null && !this.held ? 'saved' : 'unsaved';
    } while (this.again);
  }
}
