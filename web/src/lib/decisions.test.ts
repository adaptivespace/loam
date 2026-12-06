import { describe, expect, it } from 'vitest';
import { HttpError } from './api';
import type { Contact, MatchReview } from './contacts';
import { Decisions, kept, step, type Settle, type Transport } from './decisions.svelte';

const review = (id: number, at: string, over: Partial<MatchReview> = {}): MatchReview => ({
  id, kind: 'match', name: 'Ana', email: null, company: null, text: 'Asked about the budget', day: '2026-11-20', tag: 'work',
  source: { kind: 'meeting', id: 'm1' }, link: null, author: 'curator', author_id: 4, created_at: at,
  candidates: [{ id: 'C1', name: 'Ana Novak' } as Contact], outcome: null, contact_id: null, note: null, settled_at: null, ...over,
});

describe('the selection in your Inbox', () => {
  it('keeps the selection on its row, goes on to the next one when its row goes, else the one above, else the first', () => {
    expect(kept([], null, ['c2', 'u2'])).toBe('c2');
    expect(kept(['c2', 'u2', 'c1'], 'u2', ['c3', 'c2', 'u2', 'c1'])).toBe('u2'); // a new row above: still on its own
    expect(kept(['c2', 'u2', 'c1'], 'u2', ['c2', 'c1'])).toBe('c1'); // settled: the next one
    expect(kept(['c2', 'u2', 'c1'], 'c1', ['c2', 'u2'])).toBe('u2'); // the last: the one above
    expect(kept(['c2'], 'c2', [])).toBeNull();
    expect(kept([], 'c7', ['c2', 'c7'])).toBe('c7'); // #/inbox/review/7: selected before the list loads
  });

  it('moves the selection a row at a time and stops at the ends', () => {
    expect([step(['a', 'b', 'c'], 'a', -1), step(['a', 'b', 'c'], 'a', 1), step(['a', 'b', 'c'], 'c', 1), step([], null, 1)]).toEqual(['a', 'b', 'c', null]);
  });
});

class FakeServer implements Transport {
  rows = [review(1, 'a'), review(2, 'b'), review(3, 'c')];
  sent: string[] = [];
  refuse: Error | null = null;
  writing: Promise<void> | null = null; // holds back the answers to settling
  list = async () => [...this.rows];
  settle = async (id: number, body: Settle) => {
    this.sent.push(`${id} ${JSON.stringify(body)}`);
    await this.writing;
    if (this.refuse) throw this.refuse;
    this.rows = this.rows.filter((r) => r.id !== id);
  };
}

describe('contact decisions', () => {
  it('settles one: it leaves the list at once, loam has your answer, and the toast says what landed', async () => {
    const server = new FakeServer(), told: string[] = [];
    const list = new Decisions(server, (m, tone) => told.push(`${tone ?? 'info'}: ${m}`));
    await list.load();
    await list.settle(2, { action: 'add', contact_id: 'C1' }, 'Added to Ana Novak');
    await list.settle(3, { action: 'ignore', note: 'A neighbour' }, 'Ignored');
    expect(list.reviews.map((r) => r.id)).toEqual([1]);
    expect(server.sent).toEqual(['2 {"action":"add","contact_id":"C1"}', '3 {"action":"ignore","note":"A neighbour"}']);
    expect(told).toEqual(['info: Added to Ana Novak', 'info: Ignored']);
  });

  it('puts a refused one back where it was and says why; one settled elsewhere stays gone and the list is read again', async () => {
    const server = new FakeServer(), told: string[] = [];
    const list = new Decisions(server, (m, tone) => told.push(`${tone ?? 'info'}: ${m}`));
    const back: number[] = [];
    list.restored = (id) => back.push(id); // the Inbox selects it again
    await list.load();
    server.refuse = new HttpError(0, 'offline', 'Server unreachable');
    await list.settle(2, { action: 'create' }, 'Made a contact of Ana');
    expect(list.reviews.map((r) => r.id)).toEqual([1, 2, 3]);
    expect(back).toEqual([2]);
    expect(told).toEqual(['error: Couldn’t settle it: Server unreachable']);
    server.rows = server.rows.filter((r) => r.id !== 1); // settled in another tab
    server.refuse = new HttpError(409, 'settled', 'This one is settled already: ignored');
    await list.settle(1, { action: 'ignore' }, 'Ignored');
    await Promise.resolve();
    expect(list.reviews.map((r) => r.id)).toEqual([2, 3]);
    expect(told).toHaveLength(1);
    expect(back).toEqual([2]); // one settled elsewhere isn't put back
  });

  it('says so when a change you apply changed since: it leaves the list and nothing was applied', async () => {
    const server = new FakeServer(), told: string[] = [];
    const list = new Decisions(server, (m, tone) => told.push(`${tone ?? 'info'}: ${m}`));
    await list.load();
    server.rows = server.rows.filter((r) => r.id !== 2); // loam settled it stale
    server.refuse = new HttpError(409, 'stale', 'This change no longer applies');
    await list.settle(2, { action: 'apply' }, 'Applied');
    await Promise.resolve();
    expect(list.reviews.map((r) => r.id)).toEqual([1, 3]);
    expect(told).toEqual(['error: Changed since: nothing was applied']);
  });

  it('never brings back one being settled when the list is read meanwhile', async () => {
    const server = new FakeServer();
    const list = new Decisions(server, () => {});
    await list.load();
    let answer!: () => void;
    server.writing = new Promise((ok) => (answer = ok));
    const settling = list.settle(2, { action: 'create' }, 'Made a contact of Ana');
    await list.load(); // loam hasn't settled it yet
    expect(list.reviews.map((r) => r.id)).toEqual([1, 3]);
    answer();
    await settling;
    expect(list.reviews.map((r) => r.id)).toEqual([1, 3]);
  });
});
