import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AutoSave, WAIT_MS } from './autosave.svelte';

// docs/UI.md, Contacts: a form saved as you type, with a fake server: each save answers when the test says so.
type Sent = { v: string; answer: (err?: Error) => void };
let sent: Sent[] = [];
let errors: unknown[] = [];
const send = (v: string) => new Promise<void>((ok, fail) => sent.push({ v, answer: (err) => (err ? fail(err) : ok()) }));
const tick = () => vi.advanceTimersByTimeAsync(0);
const make = () => new AutoSave<string>(send, (err) => errors.push(err));

beforeEach(() => {
  vi.useFakeTimers();
  sent = [];
  errors = [];
});
afterEach(() => vi.useRealTimers());

describe('AutoSave', () => {
  it('saves once you pause, the latest values only', async () => {
    const s = make();
    s.change('a');
    s.change('ab');
    expect(s.state).toBe('unsaved');
    await vi.advanceTimersByTimeAsync(WAIT_MS - 1);
    expect(sent).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(sent.map((x) => x.v)).toEqual(['ab']);
    expect(s.state).toBe('saving');
    sent[0].answer();
    await tick();
    expect(s.state).toBe('saved');
  });

  it('a flush saves at once; with nothing waiting it saves nothing', async () => {
    const s = make();
    await s.flush();
    expect(sent).toEqual([]);
    s.change('x');
    void s.flush();
    expect(sent.map((x) => x.v)).toEqual(['x']);
  });

  it('one save at a time: what changes meanwhile goes next, and a flush waits for both', async () => {
    const s = make();
    s.change('a');
    const first = s.flush();
    s.change('ab');
    const both = s.flush();
    expect(sent.map((x) => x.v)).toEqual(['a']); // never a second save while the first is on its way (a new contact made twice)
    let done = false;
    void both.then(() => (done = true));
    sent[0].answer();
    await tick();
    expect(sent.map((x) => x.v)).toEqual(['a', 'ab']);
    expect(done).toBe(false);
    sent[1].answer();
    await first;
    await tick();
    expect(done).toBe(true);
    expect(s.state).toBe('saved');
  });

  it('a change during a save that nobody flushes waits for its pause, and the state says it’s edited', async () => {
    const s = make();
    s.change('a');
    void s.flush();
    s.change('ab');
    expect(s.state).toBe('saving');
    sent[0].answer();
    await tick();
    expect(s.state).toBe('unsaved');
    expect(sent).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(WAIT_MS);
    expect(sent.map((x) => x.v)).toEqual(['a', 'ab']);
  });

  it('a failed save says so once, keeps its values, and the next flush sends them again', async () => {
    const s = make();
    s.change('a');
    void s.flush();
    sent[0].answer(new Error('down'));
    await tick();
    expect(s.state).toBe('failed');
    expect(errors).toHaveLength(1);
    void s.flush();
    expect(sent.map((x) => x.v)).toEqual(['a', 'a']);
    sent[1].answer();
    await tick();
    expect(s.state).toBe('saved');
  });

  it('a failed save keeps a newer change rather than its own', async () => {
    const s = make();
    s.change('a');
    void s.flush();
    s.change('ab');
    sent[0].answer(new Error('down'));
    await tick();
    void s.flush();
    expect(sent.map((x) => x.v)).toEqual(['a', 'ab']);
  });

  it('cancel during a save: the save lands, and the form still reads as edited, until the next change saves', async () => {
    const s = make();
    s.change('a');
    void s.flush();
    s.cancel(); // the name emptied while "a" was on its way
    sent[0].answer();
    await tick();
    expect(s.state).toBe('unsaved');
    expect(s.holding).toBe(true);
    s.change('b');
    expect(s.holding).toBe(false);
    void s.flush();
    sent[1].answer();
    await tick();
    expect(s.state).toBe('saved');
  });

  it('tells a failure once, as saving starts to fail, not on each retry; a success starts over', async () => {
    const s = make();
    s.change('a');
    void s.flush();
    sent[0].answer(new Error('down'));
    await tick();
    void s.flush();
    sent[1].answer(new Error('still down'));
    await tick();
    expect(errors).toHaveLength(1);
    void s.flush();
    sent[2].answer();
    await tick();
    s.change('b');
    void s.flush();
    sent[3].answer(new Error('down again'));
    await tick();
    expect(errors).toHaveLength(2);
  });

  it('close stops every save after it: none waits, none starts', async () => {
    const s = make();
    s.change('a');
    s.close();
    await vi.advanceTimersByTimeAsync(WAIT_MS * 2);
    s.change('b');
    await s.flush();
    expect(sent).toEqual([]);
  });

  it('a flush as the page closes sends its save with keepalive, and only that one', async () => {
    const got: boolean[] = [];
    const s = new AutoSave<string>(async (_v, how) => void got.push(how.keepalive), () => {});
    s.change('a');
    await s.flush({ keepalive: true });
    s.change('b');
    await s.flush();
    expect(got).toEqual([true, false]);
  });

  it('a change held (part of it left out) saves, and still reads as edited', async () => {
    const s = make();
    s.change('a', true);
    void s.flush();
    sent[0].answer();
    await tick();
    expect(s.state).toBe('unsaved');
    expect(s.holding).toBe(true);
    s.change('ab');
    void s.flush();
    sent[1].answer();
    await tick();
    expect(s.state).toBe('saved');
  });

  it('close after cancel holds nothing: a delete isn’t a form left unsaved', async () => {
    const s = make();
    s.change('a');
    s.cancel();
    s.close();
    expect(s.holding).toBe(false);
  });

  it('keepalive is for a save that starts: a flush as the page hides with nothing waiting leaves the next save plain', async () => {
    const got: boolean[] = [];
    const s = new AutoSave<string>(async (_v, how) => void got.push(how.keepalive), () => {});
    await s.flush({ keepalive: true });
    s.change('a');
    await s.flush();
    expect(got).toEqual([false]);
  });

  it('cancel drops what waits: nothing is saved, and it still reads as edited', async () => {
    const s = make();
    s.change('');
    s.cancel();
    await vi.advanceTimersByTimeAsync(WAIT_MS * 2);
    await s.flush();
    expect(sent).toEqual([]);
    expect(s.state).toBe('unsaved');
  });
});
