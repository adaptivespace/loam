import { describe, expect, it } from 'vitest';
import { HttpError } from './api';
import { LogPage } from './logpage.svelte';

/** A log of `n` rows on a server, newest first, answering `limit` and `before` as loam's lists do: the rows after
 *  that one in the list's order (by id; a contact's history by day, which an edit changes), 404 for one it hasn't. */
function server(n: number) {
  const ids = Array.from({ length: n }, (_, i) => n - i);
  const asked: string[] = [];
  const fetch = async (query: string) => {
    asked.push(query);
    if (asked.length > 50) throw new Error('asked 50 times: paging went round in circles');
    const q = new URLSearchParams(query);
    const before = q.get('before');
    const at = before === null ? 0 : ids.indexOf(Number(before)) + 1;
    if (at === 0 && before !== null) throw new HttpError(404, 'not_found', `History entry ${before} not found`);
    return ids.slice(at, at + Number(q.get('limit'))).map((id) => ({ id }));
  };
  const move = (id: number, to: number) => ids.splice(to, 0, ...ids.splice(ids.indexOf(id), 1));
  return { ids, asked, fetch, move, arrive: () => ids.unshift(Math.max(...ids) + 1), drop: (id: number) => ids.splice(ids.indexOf(id), 1) };
}
const shown = (list: LogPage<{ id: number }>) => list.rows.map((r) => r.id);

describe('a log list', () => {
  it('shows the latest 20, and Show older the next 20 until there are none, by the oldest id shown', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    expect([shown(list), list.more, list.loaded]).toEqual([s.ids.slice(0, 20), true, true]);
    await list.older();
    expect([shown(list), list.more]).toEqual([s.ids.slice(0, 40), true]);
    await list.older();
    expect([shown(list), list.more]).toEqual([s.ids, false]);
    expect(s.asked).toEqual(['limit=21', 'limit=21&before=26', 'limit=21&before=6']);
  });

  it('offers Show older only when there is more', async () => {
    const exactly = new LogPage(server(20).fetch);
    await exactly.load();
    expect([exactly.rows.length, exactly.more]).toEqual([20, false]);
    const one = new LogPage(server(21).fetch);
    await one.load();
    await one.older();
    expect([one.rows.length, one.more]).toEqual([21, false]);
  });

  it('neither shows a row twice nor skips one while rows arrive', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    const before = s.ids.slice();
    s.arrive();
    s.arrive();
    await list.older();
    expect(shown(list)).toEqual(before.slice(0, 40));
  });

  it('shows a row once when an edit moved it below the cursor (a history entry backdated)', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    s.move(44, 25); // the newest, shown, now after the cursor
    await list.older();
    expect(new Set(shown(list)).size).toBe(shown(list).length);
    const after = s.ids.indexOf(26) + 1; // the cursor: the last row shown
    expect(shown(list).slice(20)).toEqual(s.ids.slice(after, after + 20).filter((id) => id !== 44));
    await list.older();
    expect([shown(list).length, list.more]).toEqual([45, false]);
  });

  it('moves on past a page of rows all shown already, to the rest, in one Show older', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    await list.older(); // 45…6 shown, the cursor 6
    const down = s.ids.slice(20, 40).filter((id) => id !== 6); // 25…7 and 27: 20 shown rows edited to below the cursor
    down.push(27);
    for (const id of down) s.ids.splice(s.ids.indexOf(id), 1);
    s.ids.splice(s.ids.indexOf(6) + 1, 0, ...down);
    expect(s.ids.slice(s.ids.indexOf(6) + 1, s.ids.indexOf(6) + 21).every((id) => shown(list).includes(id))).toBe(true);
    await list.older();
    expect([shown(list).length, new Set(shown(list)).size, list.more]).toEqual([45, 45, false]);
    expect(shown(list).slice(40)).toEqual([5, 4, 3, 2, 1]);
  });

  it('loads again when the cursor is gone (an entry deleted), with the next page', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    s.drop(26); // the last row shown
    await list.older();
    expect([shown(list), list.more]).toEqual([s.ids.slice(0, 40), true]);
  });

  it('loads again as many as are shown, with what arrived on top', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    await list.older();
    s.arrive();
    await list.load();
    expect([shown(list), list.more]).toEqual([s.ids.slice(0, 40), true]);
  });

  it('runs a poll’s load after a Show older already asked for, not across it', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await list.load();
    await Promise.all([list.older(), list.load()]);
    expect(shown(list)).toEqual(s.ids.slice(0, 40));
  });

  it('lets polls join a load that hasn’t started yet, not pile up', async () => {
    const s = server(45);
    const list = new LogPage(s.fetch);
    await Promise.all([list.load(), list.load(), list.load()]);
    await Promise.all([list.load(), list.load()]);
    expect(s.asked).toEqual(['limit=21', 'limit=21']);
  });
});
