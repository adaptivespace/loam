import { describe, expect, it } from 'vitest';
import { HttpError } from './api';
import type { Goal } from './store.svelte';
import { PLACES, Unplanned, type Entry, type Place, type Transport } from './unplanned.svelte';

const entry = (id: number, over: Partial<Entry> = {}): Entry => ({
  id, source: 'github', key: String(id), title: `Entry ${id}`, link: null, tags: [], horizon: null, created_at: '2026-10-21T09:00:00.000Z',
  state: 'open', goal_id: null, ...over,
});

/** A gate an answer waits at until `open()`. */
function gate() {
  let open!: () => void;
  return { shut: new Promise<void>((ok) => (open = ok)), open: () => open() };
}

/** A server whose answers the test decides: `refuse` fails the next write with that error; `listing` and `writing`
 *  hold back the answers to lists and writes, each saying what loam had when it was asked. */
class FakeServer implements Transport {
  rows = [entry(3), entry(2), entry(1)];
  sent: string[] = [];
  refuse: Error | null = null;
  listing: Promise<void> | null = null;
  writing: Promise<void> | null = null;
  list = async () => {
    const open = this.rows.filter((e) => e.state === 'open');
    await this.listing;
    return open;
  };
  plan = async (id: number, horizon: Place, date: string | null) => this.write(`plan ${id} ${horizon} ${date}`, id, 'planned');
  dismiss = async (id: number) => this.write(`dismiss ${id}`, id, 'dismissed');
  private async write(what: string, id: number, state: Entry['state']) {
    this.sent.push(what);
    await this.writing;
    if (this.refuse) throw this.refuse;
    const row = this.rows.find((e) => e.id === id)!;
    row.state = state;
    return { entry: row, goal: { id: `goal-of-${id}`, title: row.title } as Goal };
  }
}

function inbox(server = new FakeServer()) {
  const placed: string[] = [], told: string[] = [];
  const list = new Unplanned(server, (g) => placed.push(g.id), (m, tone) => told.push(`${tone ?? 'info'}: ${m}`));
  return { list, server, placed, told, ids: () => list.entries.map((e) => e.id) };
}

describe('your Inbox', () => {
  it('offers Today, This week, This month and Pick a date, each on its own key (docs/UI.md: Later is gone)', () => {
    expect(PLACES.map((p) => `${p.key} ${p.label} ${p.horizon}`)).toEqual(['t Today day', 'w This week week', 'm This month month', 'd Pick a date day']);
  });

  it('loads newest first', async () => {
    const { list, ids } = inbox();
    await list.load();
    expect(ids()).toEqual([3, 2, 1]);
  });

  it('places an entry: it leaves the list and the goal is handed to the board', async () => {
    const { list, server, placed, told, ids } = inbox();
    await list.load();
    await list.place(2, 'week', null, 'This week');
    expect(server.sent).toEqual(['plan 2 week null']);
    expect(ids()).toEqual([3, 1]);
    expect(placed).toEqual(['goal-of-2']);
    expect(told).toEqual(['info: Placed: This week']);
    await list.place(1, 'day', '2026-10-24');
    expect(server.sent.at(-1)).toBe('plan 1 day 2026-10-24');
  });

  it('dismisses an entry, which creates nothing', async () => {
    const { list, placed, ids } = inbox();
    await list.load();
    await list.dismiss(3);
    expect(ids()).toEqual([2, 1]);
    expect(placed).toEqual([]);
  });

  it('puts a refused entry back where it was, selected, and says why', async () => {
    const { list, server, placed, told, ids } = inbox();
    const back: number[] = [];
    list.restored = (id) => back.push(id); // the Inbox selects it again
    await list.load();
    server.refuse = new HttpError(0, 'offline', 'Server unreachable');
    await list.place(2, 'month');
    expect(ids()).toEqual([3, 2, 1]);
    expect(back).toEqual([2]);
    expect(placed).toEqual([]);
    expect(told).toEqual(['error: Couldn’t place it: Server unreachable']);
    await list.dismiss(1);
    expect(ids()).toEqual([3, 2, 1]);
  });

  it('leaves out an entry placed or dismissed elsewhere meanwhile, and reads the list again', async () => {
    const { list, server, told, ids } = inbox();
    await list.load();
    server.rows[1].state = 'dismissed'; // in another tab
    server.refuse = new HttpError(409, 'not_open', 'This entry was placed or dismissed already');
    await list.place(2, 'day');
    await Promise.resolve();
    expect(ids()).toEqual([3, 1]);
    expect(told).toEqual([]);
  });

  // the Inbox reads the list as it opens, beside loam's own read as it starts; under load its answer came after
  // a key had placed an entry, and brought the entry back.
  it('never brings back an entry being placed: an answer read before the placing landed is read again', async () => {
    const { list, server, ids } = inbox();
    await list.load();
    const held = gate();
    server.listing = held.shut;
    const loading = list.load(); // asked while entry 2 is still open
    server.listing = null;
    await list.place(2, 'week'); // landed: that answer is out of date
    held.open();
    await loading;
    expect(ids()).toEqual([3, 1]);
  });

  it('never brings back an entry whose placing is still on its way, and puts back one refused', async () => {
    const { list, server, ids } = inbox();
    await list.load();
    const held = gate();
    server.writing = held.shut;
    const placing = list.place(2, 'week');
    await list.load(); // loam still has entry 2 open
    expect(ids()).toEqual([3, 1]);
    held.open();
    await placing;
    expect(ids()).toEqual([3, 1]);

    const refused = gate();
    server.writing = refused.shut;
    server.refuse = new HttpError(0, 'offline', 'Server unreachable');
    const dismissing = list.dismiss(3);
    await list.load();
    expect(ids()).toEqual([1]);
    refused.open();
    await dismissing;
    expect(ids()).toEqual([3, 1]); // back where it was
  });

  it('puts a refused entry back once, never twice, when a read went out before the write and came back after it', async () => {
    const { list, server, ids } = inbox();
    await list.load();
    const [reading, writing] = [gate(), gate()];
    server.listing = reading.shut;
    const loading = list.load(); // asked while entry 2 is open, as it stays
    server.listing = null;
    server.writing = writing.shut;
    server.refuse = new HttpError(0, 'offline', 'Server unreachable');
    const dismissing = list.dismiss(2);
    expect(ids()).toEqual([3, 1]);
    writing.open();
    await dismissing; // refused: back where it was
    reading.open();
    await loading;
    expect(ids()).toEqual([3, 2, 1]);
  });
});
