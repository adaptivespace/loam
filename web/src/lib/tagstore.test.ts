import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Tag } from './tagstore.svelte';

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), api: { get: vi.fn() } }));

const tag = (key: string, sort: number, pinned = true): Tag => ({ id: sort, key, display: key, pinned, badge: null, sort, count: 1 });
const TAGS = { tags: [tag('personal', 2), tag('work', 1), tag('finance', 3, false)] };

/** A fresh page: the tag store and the filter as they are before the first tag list has come. */
async function boot() {
  vi.resetModules();
  const { api } = await import('./api');
  const { tagStore } = await import('./tagstore.svelte');
  const { filter, UNTAGGED } = await import('./filter.svelte');
  let answer = (_: typeof TAGS) => {};
  let fail = (_: Error) => {};
  vi.mocked(api.get).mockReturnValueOnce(new Promise((ok, no) => [answer, fail] = [ok, no]));
  const loading = tagStore.load().catch(() => {});
  return { api, filter, UNTAGGED, answer: (t = TAGS) => (answer(t), loading), fail: () => (fail(new Error('offline')), loading) };
}

const settled = () => new Promise((ok) => setTimeout(ok));

describe('the filter keys wait for the tags (filter.spec.ts)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('1 pressed before they come is #work, not Untagged; 2 #personal, 3 Untagged, 4 nothing', async () => {
    const { api, filter, UNTAGGED, answer } = await boot();
    filter.key(1); // pressed as the board shows, the tags still on their way
    await settled();
    expect(filter.chips).toEqual([]);
    await answer();
    await settled();
    expect(filter.chips).toEqual(['work']);
    for (const n of [1, 2, 3, 4]) filter.key(n);
    await settled();
    expect(filter.chips).toEqual(['personal', UNTAGGED]);
    expect(api.get).toHaveBeenCalledWith('/tags', { timeout: 10_000 }); // a stalled answer can't hold the keys for ever
  });

  it('keep the order pressed: 1 then 0 before the tags come is all', async () => {
    const { filter, answer } = await boot();
    filter.key(1);
    filter.key(0);
    await answer();
    await settled();
    expect(filter.chips).toEqual([]);
  });

  it('a failed load (offline) settles them too: Untagged is the only chip', async () => {
    const { filter, UNTAGGED, fail } = await boot();
    filter.key(2);
    filter.key(1);
    await fail();
    await settled();
    expect(filter.chips).toEqual([UNTAGGED]);
  });
});
