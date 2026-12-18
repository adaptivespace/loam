import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, HttpError } from './api';
import { drafts, draftKey } from './drafts';
import { noteUrl, type Note } from './knowledge';
import { IDLE_MS, NoteSave } from './notesave.svelte';

// what NoteSave does with what you type, with a fake server: `put` answers when the test says so.
vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), api: { put: vi.fn() } }));

const listeners = new Map<string, () => void>();
vi.stubGlobal('window', {
  addEventListener: (name: string, fn: () => void) => listeners.set(name, fn),
  removeEventListener: (name: string) => listeners.delete(name),
});

const URL = noteUrl(1, 'a.md');
const KEY = draftKey(1, 'a.md');
const note = (body: string, etag: string): Note => ({ body, etag, path: 'a.md', vault_id: 1 }) as Note;
type Put = { body: string; etag: string; answer: (n: Note | Error) => void };
let puts: Put[] = [];
const put = vi.mocked(api.put);
const flush = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  puts = [];
  put.mockImplementation((_path, data) => new Promise((resolve, reject) => {
    const { body, etag } = data as { body: string; etag: string };
    puts.push({ body, etag, answer: (n) => (n instanceof Error ? reject(n) : resolve(n)) });
  }) as never);
});
afterEach(async () => {
  vi.useRealTimers();
  await drafts.del(KEY);
});

describe('saving a note', () => {
  it('holds a pause’s commit while a change in place waits for its Undo or Done, and commits on leaving (#87)', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.pause(true); // before the change goes in: its own edit doesn't start the timer
    s.change('abc, changed');
    await vi.advanceTimersByTimeAsync(IDLE_MS * 4);
    expect(puts).toHaveLength(0); // nothing saved while you aren't looking
    expect(s.state).toBe('unsaved');
    s.pause(false); // you typed, or pressed Done: the usual pause again
    await vi.advanceTimersByTimeAsync(IDLE_MS - 1);
    expect(puts).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(puts.map((p) => p.body)).toEqual(['abc, changed']);
    puts[0].answer(note('abc, changed', 'e2'));
    await flush();
    s.pause(true);
    s.change('abc, changed again');
    const left = s.leave(); // leaving saves it, held or not
    await flush();
    expect(puts.map((p) => p.body)).toEqual(['abc, changed', 'abc, changed again']);
    puts[1].answer(note('abc, changed again', 'e3'));
    await left;
    expect(s.state).toBe('saved');
  });

  it('while a change in place waits, the connection’s return commits nothing and no draft is kept of it (#87)', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('abc typed');
    void s.commit();
    puts[0].answer(new HttpError(0, 'offline', 'Server unreachable'));
    await flush();
    expect(s.state).toBe('offline');
    s.pause(true);
    s.change('abc typed, changed'); // the agent's text put in
    await vi.advanceTimersByTimeAsync(1000);
    expect((await drafts.get(KEY))?.text).toBe('abc typed'); // another tab takes up only what you typed
    listeners.get('online')!();
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    expect(puts).toHaveLength(1); // nothing saved while you aren't looking
    s.pause(false); // seen now: kept and committed as ever
    await flush();
    expect((await drafts.get(KEY))?.text).toBe('abc typed, changed');
    await vi.advanceTimersByTimeAsync(IDLE_MS);
    expect(puts.map((p) => p.body)).toEqual(['abc typed', 'abc typed, changed']);
  });

  it('commits nothing when Undo put the text back as it was saved', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.pause(true);
    s.change('xyz');
    s.change('abc'); // Undo
    s.pause(false);
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    expect(puts).toHaveLength(0);
    expect(s.state).toBe('saved');
  });

  it('commits once after a pause, whatever was typed before it', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('abcd');
    await vi.advanceTimersByTimeAsync(IDLE_MS / 2);
    s.change('abcde');
    await vi.advanceTimersByTimeAsync(IDLE_MS - 1);
    expect(puts).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(puts.map((p) => [p.body, p.etag])).toEqual([['abcde', 'e1']]);
    puts[0].answer(note('abcde', 'e2'));
    await flush();
    expect(s.state).toBe('saved');
  });

  it('commits what was typed while a commit was on its way, with the new etag, even when you leave meanwhile', async () => {
    const saved: string[] = [];
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), (n) => saved.push(n.etag));
    s.change('abcd');
    void s.commit();
    s.change('abcde'); // typed during the PUT
    const left = s.leave();
    puts[0].answer(note('abcd', 'e2'));
    await flush();
    expect(puts.map((p) => [p.body, p.etag])).toEqual([['abcd', 'e1'], ['abcde', 'e2']]);
    let done = false;
    void left.then(() => (done = true));
    await flush();
    expect(done).toBe(false); // leaving waits for the second commit
    puts[1].answer(note('abcde', 'e3'));
    await flush();
    expect(done).toBe(true);
    expect(saved).toEqual(['e2', 'e3']);
    expect(await drafts.get(KEY)).toBeUndefined();
  });

  it('a 412 is a conflict with both versions, and its own save coming back as one is no conflict', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('mine');
    void s.commit();
    puts[0].answer(new HttpError(412, 'stale', 'changed', { note: note('theirs', 'e9') }));
    await flush();
    expect(s.state).toBe('conflict');
    expect(s.clash).toMatchObject({ base: 'abc', mine: 'mine', theirs: { body: 'theirs' } });
    s.change('mine, more'); // nothing goes out until it's settled
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    expect(puts).toHaveLength(1);

    const t = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    t.change('same');
    void t.commit();
    puts[1].answer(new HttpError(412, 'stale', 'changed', { note: note('same', 'e5') }));
    await flush();
    expect(t.state).toBe('saved');
    t.change('same!');
    void t.commit();
    expect(puts[2].etag).toBe('e5');
  });

  it('offline keeps the draft and commits when the connection is back', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('abc offline');
    void s.commit();
    puts[0].answer(new HttpError(0, 'offline', 'Server unreachable'));
    await flush();
    expect(s.state).toBe('offline');
    expect((await drafts.get(KEY))?.text).toBe('abc offline');
    listeners.get('online')!();
    await flush();
    expect(puts).toHaveLength(2);
    puts[1].answer(note('abc offline', 'e2'));
    await flush();
    expect(s.state).toBe('saved');
  });

  it('takes up a draft of the note as it is, and makes one of an older version a conflict', async () => {
    await drafts.put({ key: KEY, text: 'draft', etag: 'e1', base: 'abc', at: '' });
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    expect(await s.restore(note('abc', 'e1'))).toBe('draft');
    expect(s.state).toBe('unsaved');
    const t = new NoteSave(URL, KEY, note('newer', 'e2'), () => {});
    expect(await t.restore(note('newer', 'e2'))).toBeNull();
    expect(t.clash).toMatchObject({ base: 'abc', mine: 'draft', theirs: { body: 'newer' } });
  });

  it('keeps the newest text in the draft at once when a commit is asked for while one is on its way', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('abcd');
    void s.commit();
    s.change('abcde');
    void s.commit(); // leaving the page: the draft's own timer won't run
    expect(await drafts.get(KEY)).toMatchObject({ text: 'abcde', etag: 'e1', pending: ['abcd'] });
    puts[0].answer(note('abcd', 'e2'));
    await flush();
    expect(await drafts.get(KEY)).toMatchObject({ text: 'abcde', etag: 'e2', pending: ['abcde'] }); // `abcd` landed: no longer pending
  });

  it('a restored draft whose save landed with its answer lost is an edit of it, not a conflict', async () => {
    // A tab closed while saving `abcd`, with `abcde` typed meanwhile: loam has `abcd` now.
    await drafts.put({ key: KEY, text: 'abcde', etag: 'e1', base: 'abc', pending: ['abcd'], at: '' });
    const s = new NoteSave(URL, KEY, note('abcd', 'e2'), () => {});
    expect(await s.restore(note('abcd', 'e2'))).toBe('abcde');
    expect([s.state, s.clash]).toEqual(['unsaved', null]);
    void s.commit();
    expect(puts.map((p) => [p.body, p.etag])).toEqual([['abcde', 'e2']]);
  });

  it('a 412 with the page before’s save in it is your own save: what you typed since goes again, on it', async () => {
    // A reload: the old page's save of `abcd` lands after this page read the note, and while it was offline.
    await drafts.put({ key: KEY, text: 'abcd', etag: 'e1', base: 'abc', pending: ['abcd'], at: '' });
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    expect(await s.restore(note('abc', 'e1'))).toBe('abcd');
    s.change('abcde');
    void s.commit();
    puts[0].answer(new HttpError(0, 'offline', 'Server unreachable'));
    await flush();
    expect((await drafts.get(KEY))?.pending).toEqual(['abcd', 'abcde']);
    listeners.get('online')!();
    await flush();
    puts[1].answer(new HttpError(412, 'stale', 'changed', { note: note('abcd', 'e2') }));
    await flush();
    expect(s.clash).toBeNull();
    expect(puts.map((p) => [p.body, p.etag])).toEqual([['abcde', 'e1'], ['abcde', 'e1'], ['abcde', 'e2']]);
    puts[2].answer(note('abcde', 'e3'));
    await flush();
    expect(s.state).toBe('saved');
    expect(await drafts.get(KEY)).toBeUndefined();
  });

  it('an older text of yours put back elsewhere after your saves landed is a conflict, not your own save', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('abcd');
    void s.commit();
    puts[0].answer(note('abcd', 'e2'));
    await flush();
    s.change('abcde');
    void s.commit();
    puts[1].answer(note('abcde', 'e3'));
    await flush();
    s.change('abcdef'); // meanwhile Obsidian put `abcd` back (e4)
    void s.commit();
    puts[2].answer(new HttpError(412, 'stale', 'changed', { note: note('abcd', 'e4') }));
    await flush();
    expect(s.state).toBe('conflict');
    expect(s.clash).toMatchObject({ base: 'abcde', mine: 'abcdef', theirs: { body: 'abcd' } });
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    expect(puts).toHaveLength(3); // the revert isn't overwritten
  });

  it('settling a conflict, or taking the note from elsewhere, leaves no save of yours pending', async () => {
    const ways: [string, (s: NoteSave, n: Note) => void][] = [
      ['settle', (s, n) => s.settle(n, 'abcdef', false)],
      ['reset', (s, n) => (s.reset(n), s.change('abcdef'))],
    ];
    for (const [way, after] of ways) {
      const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
      s.change('abcd');
      void s.commit();
      puts.at(-1)!.answer(new HttpError(412, 'stale', 'changed', { note: note('xyz', 'e2') }));
      await flush();
      after(s, note('xyz', 'e2'));
      void s.commit();
      puts.at(-1)!.answer(new HttpError(412, 'stale', 'changed', { note: note('abcd', 'e3') })); // `abcd` put back elsewhere
      await flush();
      expect([way, s.state]).toEqual([way, 'conflict']);
    }
    expect(puts).toHaveLength(4);
  });

  it('the page before’s save landing is no reason to commit conflict markers without ⌘S', async () => {
    await drafts.put({ key: KEY, text: 'abcd', etag: 'e1', base: 'abc', pending: ['abcd'], at: '' });
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    await s.restore(note('abc', 'e1'));
    s.change('abcde');
    void s.commit();
    const marked = 'abcde\n<<<<<<< mine\na\n=======\nb\n>>>>>>> theirs\n';
    s.change(marked); // pasted while the save is on its way
    puts[0].answer(new HttpError(412, 'stale', 'changed', { note: note('abcd', 'e2') }));
    await flush();
    expect([s.state, s.held, s.clash]).toEqual(['unsaved', true, null]);
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    expect(puts).toHaveLength(1);
    void s.commit(); // ⌘S
    expect(puts.map((p) => [p.body, p.etag])).toEqual([['abcde', 'e1'], [marked, 'e2']]);
  });

  it('a save refused for sure is no longer pending, one that may have been made is, and only the last five are kept', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    const tried = async (text: string, answer: Error) => {
      s.change(text);
      void s.commit();
      puts.at(-1)!.answer(answer);
      await flush();
      s.change(`${text}, more`);
      await vi.advanceTimersByTimeAsync(400); // the draft is kept a moment after a keystroke
      return (await drafts.get(KEY))?.pending;
    };
    expect(await tried('a1', new HttpError(422, 'too_long', 'Too long'))).toEqual([]);
    expect(await tried('a2', new HttpError(502, 'bad_gateway', 'Bad gateway'))).toEqual(['a2']); // a proxy's timeout: maybe made
    expect(await tried('a3', new HttpError(504, 'timeout', 'Gateway timeout'))).toEqual(['a2', 'a3']);
    expect(await tried('a4', new HttpError(500, 'error', 'Server error'))).toEqual(['a2', 'a3']);
    for (const t of ['a5', 'a6', 'a7']) await tried(t, new HttpError(0, 'offline', 'Server unreachable'));
    expect(await tried('a8', new HttpError(0, 'offline', 'Server unreachable'))).toEqual(['a3', 'a5', 'a6', 'a7', 'a8']);
  });

  it('a note that reads otherwise than any save of yours is still a conflict', async () => {
    await drafts.put({ key: KEY, text: 'abcde', etag: 'e1', base: 'abc', pending: ['abcd'], at: '' });
    const s = new NoteSave(URL, KEY, note('abcX', 'e2'), () => {});
    expect(await s.restore(note('abcX', 'e2'))).toBeNull();
    expect(s.clash).toMatchObject({ base: 'abc', mine: 'abcde', theirs: { body: 'abcX' } });

    await drafts.put({ key: KEY, text: 'abcd', etag: 'e1', base: 'abc', pending: ['abcd'], at: '' });
    const t = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    await t.restore(note('abc', 'e1'));
    void t.commit();
    puts[0].answer(new HttpError(412, 'stale', 'changed', { note: note('abcX', 'e2') }));
    await flush();
    expect(t.clash).toMatchObject({ base: 'abc', mine: 'abcd', theirs: { body: 'abcX' } });
    expect(puts).toHaveLength(1);
  });

  it('never commits conflict markers on a pause or on leaving, only on ⌘S', async () => {
    const s = new NoteSave(URL, KEY, note('abc', 'e1'), () => {});
    s.change('<<<<<<< mine\na\n=======\nb\n>>>>>>> theirs\n');
    expect(s.held).toBe(true);
    await vi.advanceTimersByTimeAsync(IDLE_MS * 2);
    await s.leave();
    expect(puts).toHaveLength(0);
    expect((await drafts.get(KEY))?.text).toContain('<<<<<<< mine');
    void s.commit();
    expect(puts).toHaveLength(1);
  });

  it('saves any note-shaped file at the URL and draft key it is given (USER.md)', async () => {
    const s = new NoteSave('/user-md', 'user-md', { body: 'Likes tea.', etag: 'u1' }, () => {});
    s.change('Likes coffee.');
    await vi.advanceTimersByTimeAsync(IDLE_MS);
    expect(put).toHaveBeenLastCalledWith('/user-md', { body: 'Likes coffee.', etag: 'u1' });
    expect((await drafts.get('user-md'))?.text).toBe('Likes coffee.');
    puts[0].answer(new HttpError(422, 'too_long', 'USER.md would be 1,400 of 1,375 characters'));
    await flush();
    expect([s.state, s.error]).toEqual(['failed', 'USER.md would be 1,400 of 1,375 characters']); // the limit: its failed state
    await drafts.del('user-md');
  });
});
