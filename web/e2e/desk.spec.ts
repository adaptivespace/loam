// The Desk: each spark's front page, read-only. A neutral spark ("Garden birds", BRD) and its pages are seeded
// through the owner's and an agent's APIs, as briefings.spec.ts seeds briefings: documents in the library, the spark by
// the owner, the pages by an agent with the reading scope through publish_edition's route.
import { type Page, type Route } from '@playwright/test';
import { expect, test } from './fixtures';
import { openPage, todayInLoam, writeHeaders } from './helpers';

// The library itself goes too, not only its documents: one left with none still isn't empty to a later spec on this
// server ("Your library is empty", pages.spec.ts).
test.afterEach(async ({ page }) => {
  const res = await page.request.delete('/e2e/library');
  expect.soft(res.ok(), `cleanup: DELETE /e2e/library: ${res.status()}`).toBe(true);
});

const ROBIN = '<p>The robin sings through the winter. Robins hold territories in gardens all year.</p>';
const BRIEF = { follows: 'Birds that visit gardens, and what helps them through the winter', cadence: 'daily' };

type Seeded = {
  spark: number; other: number; otherCode: string; first: number; latest: number; docs: string[];
  publish: (data: object) => Promise<number>; cleanup: () => Promise<void>;
};

async function seed(page: Page): Promise<Seeded> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const doc = async (title: string, html: string, n: number) =>
    (await (await page.request.post('/e2e/library', { data: { title, html, author: 'Example Weekly', site_name: 'Example Weekly', url: `https://weekly.example/${n}` } })).json()).id as string;
  const docs = [await doc('Robins in winter', ROBIN, 1), await doc('Feeder etiquette', '<p>Clean feeders weekly to stop disease.</p>', 2),
    await doc('A new feeder shop opens', '<p>Funding for a shop.</p>', 3), await doc('Wrens nest early', '<p>Wrens nest early this year.</p>', 4)];
  // The sparks are made two days ago, as the clock says (the PUT /e2e/clock): a page may not be dated before its spark.
  expect((await page.request.put(`/e2e/clock?at=${encodeURIComponent(new Date(Date.now() - 2 * 86_400_000).toISOString())}`)).status()).toBe(204);
  let spark: number, made: { id: number; code: string };
  try {
    spark = (await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Garden birds', brief: BRIEF } })).json()).id as number;
    // A long name, its code proposed: codes are used once, ever, and another test of this worker's loam made some already.
    made = await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Allotments, sheds and the slow work of a vegetable plot', brief: { follows: 'Growing food in a small plot' } } })).json();
  } finally {
    expect((await page.request.put('/e2e/clock')).status()).toBe(204);
  }
  const [other, otherCode] = [made.id as number, made.code as string];
  const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-desk', scopes: ['reading', 'write'] } })).json();
  const { token } = await (await page.request.post(`/ui/api/agents/${agent.id}/tokens`, { headers })).json();
  expect((await page.request.put('/ui/api/desk/settings', { headers, data: { editor_id: agent.id } })).ok()).toBe(true); // the Desk editor
  const publish = async (data: object) => {
    const r = await page.request.post('/api/v1/desk/editions', { headers: { Authorization: `Bearer ${token}` }, data });
    expect(r.status(), await r.text()).toBe(201);
    return (await r.json()).id as number;
  };
  const yesterday = new Date(Date.parse(todayInLoam()) - 86_400_000).toISOString().slice(0, 10);
  const first = await publish({ spark_id: spark, date: yesterday, read: 3, left_out: [{ document_id: docs[2], reason: 'Shop news' }] }); // quiet
  const latest = await publish({
    spark_id: spark, read: 6,
    lead: { document_id: docs[0], excerpt: 'The robin sings through the winter.', why: 'The brief asks what helps them through the winter.',
            new_to_notes: 'Your notes have nothing yet on winter territories.' },
    second: { document_id: docs[1], excerpt: 'Clean feeders weekly to stop disease.', why: 'A practical step, as you asked.' },
    rail: [{ kind: 'also-today', document_id: docs[3], headline: 'Wrens are nesting early' }], // the editor's wording
    left_out: [{ document_id: docs[2], reason: 'Shop news' }],
  });
  const cleanup = async () => {
    for (const id of [spark, other]) expect.soft((await page.request.delete(`/ui/api/desk/sparks/${id}`, { headers })).status()).toBe(204);
    for (const id of docs) expect.soft((await page.request.delete(`/ui/api/reading/documents/${id}`, { headers })).status()).toBe(204);
    expect.soft((await page.request.put('/ui/api/desk/settings', { headers, data: { editor_id: null } })).ok()).toBe(true);
    expect.soft((await page.request.delete(`/ui/api/agents/${agent.id}`, { headers })).ok()).toBe(true);
  };
  return { spark, other, otherCode, first, latest, docs, publish, cleanup };
}

const noSidewaysScroll = (page: Page) => page.evaluate(() => {
  const desk = document.querySelector('main.desk') as HTMLElement;
  return document.documentElement.scrollWidth <= window.innerWidth && desk.scrollWidth <= desk.clientWidth;
});

test('the Desk shows each spark’s latest page: the source leads, what was left out is there, and nothing tracks a story', async ({ page }) => {
  const s = await seed(page);
  try {
    await openPage(page, 'Explore', 'Desk'); // the Desk is in Explore
    await expect(page).toHaveURL(/#\/desk$/);
    const tabs = page.getByRole('navigation', { name: 'Sparks' });
    await expect(tabs.getByRole('link')).toHaveText([/Garden birds$/, /Allotments, sheds/]); // in the order they were made; New spark is the overlay's
    await expect(page.getByRole('heading', { level: 1, name: 'Desk' })).toBeVisible(); // the title row (docs/UI.md, Desk)
    await expect(page.getByText('Edited by e2e-desk')).toBeVisible();
    await expect(page.getByText(/^· 1 of 2 in the archive$/)).toBeVisible();
    await expect(page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'New spark' })).toBeVisible();
    await expect(tabs.getByRole('link', { name: /Garden birds/ })).toHaveAttribute('aria-current', 'page');

    const lead = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Robins in winter' }) });
    await expect(lead.getByRole('link', { name: 'Robins in winter' })).toHaveAttribute('href', `#/reader/${s.docs[0]}`);
    const source = lead.getByRole('link', { name: /Example Weekly.*opens the original/ });
    await expect(source).toHaveAttribute('href', 'https://weekly.example/1');
    await expect(source).toHaveAttribute('target', '_blank');
    await expect(lead.getByText('The robin sings through the winter.')).toBeVisible();
    await expect(lead.getByText('New to your notes')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Feeder etiquette' })).toBeVisible();
    // A headline in the editor's words, the source's own title under it.
    await expect(page.getByRole('list', { name: 'More on this spark' }).getByRole('link')).toHaveText(['Also today · Example Weekly →Wrens are nesting earlyTitled: Wrens nest early']);
    await expect(page.getByText(/track this story/i)).toHaveCount(0);

    // Every page lists what was left out, with reasons.
    const show = page.getByRole('button', { name: 'Show what was left out' });
    await expect(show).toHaveAttribute('aria-expanded', 'false');
    await expect(page.locator(`#${await show.getAttribute('aria-controls')}`)).toBeHidden(); // there, and hidden
    await expect(page.getByText('e2e-desk read 6 items for this page and left out 1.')).toBeVisible();
    await show.click();
    await expect(page.getByRole('button', { name: 'Hide what was left out' })).toHaveAttribute('aria-expanded', 'true');
    await expect(page.locator('#desk-left').getByRole('listitem')).toHaveCount(1);
    await expect(page.locator('#desk-left').getByRole('listitem')).toContainText(['Shop news']);
    await expect(page.locator('#desk-left').getByRole('link')).toHaveText('A new feeder shop opens');
    // "I'd have wanted this": kept beside the page, undone by a second tap.
    const want = page.locator('#desk-left').getByRole('button', { name: 'I’d have wanted this' });
    await expect(want).toHaveAttribute('aria-pressed', 'false');
    await want.click();
    await expect(want).toHaveAttribute('aria-pressed', 'true');
    await page.reload();
    await page.getByRole('button', { name: 'Show what was left out' }).click();
    await expect(want).toHaveAttribute('aria-pressed', 'true');
    await want.click();
    await expect(want).toHaveAttribute('aria-pressed', 'false');

    // No › on the latest (rule 11); `,` goes to the quiet day before, which says so, then lists what it left out.
    await expect(page.getByRole('link', { name: 'Next page' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Previous page' })).toHaveAttribute('href', `#/desk/${s.spark}/${s.first}`);
    await page.keyboard.press(',');
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}/${s.first}$`));
    await expect(page.getByText(/^· 2 of 2 in the archive$/)).toBeVisible();
    await expect(page.getByRole('link', { name: 'Previous page' })).toHaveCount(0); // the oldest: no ‹
    await expect(page.getByText('Nothing new worth your time on Garden birds today.')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Left out, and why' })).toBeVisible();
    await expect(page.getByText('First edition')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Next page' })).toHaveAttribute('href', `#/desk/${s.spark}/${s.latest}`);

    // A spark with no page yet, by its id: a code rename breaks no link.
    const code = (await (await page.request.get('/ui/api/desk/code?name=Plots')).json()).code;
    await page.request.patch(`/ui/api/desk/sparks/${s.other}`, { headers: await writeHeaders(page), data: { code } });
    await page.goto(`/#/desk/${s.other}`);
    await expect(page.getByText('No page yet.')).toBeVisible();
    await expect(page.getByText(/^Check-in on /)).toBeVisible(); // a spark with no page yet says when its check-in is too
    await expect(page.locator('.chip')).toHaveText(code);
    await page.goto(`/#/desk/${s.other}/${s.latest}`); // another spark's page, by its link
    await expect(page.getByText('No such page.')).toBeVisible();
    await page.goto(`/#/desk/${s.spark}/${s.latest}`); // the same page under its own spark: the link checked again
    await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible();
    await expect(page.getByText('No such page.')).toHaveCount(0);
  } finally {
    await s.cleanup();
  }
});

test('a lead in the editor’s words shows the source’s own title under it', async ({ page }) => {
  const s = await seed(page);
  try {
    await s.publish({ spark_id: s.other, read: 1, lead: { document_id: s.docs[3], headline: 'Early nests this spring', excerpt: 'Wrens nest early this year.',
                                                          why: 'The brief asks what is early in the plot.' } });
    await page.goto(`/#/desk/${s.other}`);
    const lead = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Early nests this spring' }) });
    await expect(lead.getByRole('heading')).toHaveText('Early nests this spring');
    await expect(lead.getByText('Titled: Wrens nest early', { exact: true })).toBeVisible();
  } finally {
    await s.cleanup();
  }
});

test('a spark that looks on the web says so in its brief, and a page it published from the web shows with its source', async ({ page }) => {
  const s = await seed(page);
  const headers = await writeHeaders(page);
  const path = `/p/wrens-${Date.now()}`; // a page of its own: an address saved before would be that document
  const words = 'Wrens sing loudly from the hedge in early spring.';
  expect((await page.request.post('/e2e/web', { data: { host: 'news.example', path, body: '<html><head><title>Wrens in the hedge | Hedge News</title>'
    + `<meta property="og:title" content="Wrens in the hedge"><meta property="og:site_name" content="Hedge News"></head><body><article><h1>Wrens in the hedge</h1><p>${`${words} `.repeat(10)}</p></article></body></html>` } })).status()).toBe(204);
  const web = await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Hedgerows', brief: { follows: 'Hedges and what lives in them' },
                                                                                      sources: { web: { queries: ['hedgerow wildlife'] } } } })).json();
  let saved: string | null = null;
  try {
    const edition = await s.publish({ spark_id: web.id, read: 1, lead: { url: `https://news.example${path}`, excerpt: words, why: 'The brief asks what lives in hedges.' } });
    saved = (await (await page.request.get(`/ui/api/desk/editions/${edition}`)).json()).lead.document_id as string;
    await page.goto(`/#/desk/${web.id}`);
    const lead = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Wrens in the hedge' }) });
    await expect(lead.getByRole('link', { name: 'Wrens in the hedge' })).toHaveAttribute('href', `#/reader/${saved}`); // a library document now
    const source = lead.getByRole('link', { name: /^news\.example.*opens the original/ }); // its registrable domain, never what it calls itself (Hedge News)
    await expect(source).toHaveAttribute('href', `https://news.example${path}`);
    await expect(lead.getByText(words, { exact: true })).toBeVisible();

    await page.goto(`/#/desk/${web.id}/brief`);
    await expect(page.locator('.whole-brief')).toContainText('Your Reader and the web · every morning');
    await expect(page.getByText('hedgerow wildlife')).toHaveCount(0); // its web queries are the editor's, never shown
    await page.goto(`/#/desk/${s.spark}/brief`);
    await expect(page.locator('.whole-brief')).toContainText('Your Reader · every morning');
    await expect(page.locator('.whole-brief')).not.toContainText('the web');
  } finally {
    expect.soft((await page.request.delete(`/ui/api/desk/sparks/${web.id}`, { headers })).status()).toBe(204);
    if (saved) expect.soft((await page.request.delete(`/ui/api/reading/documents/${saved}`, { headers })).status()).toBe(204);
    expect.soft((await page.request.delete('/e2e/web')).status()).toBe(204);
    await s.cleanup();
  }
});

const tabNames = (page: Page) => page.getByRole('navigation', { name: 'Sparks' }).getByRole('link');
/** The sparks' ids in loam's order: polled before a reload, so the reload reads the last move saved. */
const saved = (page: Page) => async () => ((await (await page.request.get('/ui/api/desk/sparks')).json()).sparks as { id: number }[]).map((b) => b.id);
const BIRDS_FIRST = [/Garden birds$/, /Allotments, sheds/]; // the touch test's two sparks
const PLOTS_FIRST = [/Allotments, sheds/, /Garden birds$/];

test('drag a spark’s tab to reorder the Desk, or Alt+← / Alt+→ on it; a click still opens the spark', async ({ page }) => {
  const s = await seed(page);
  const headers = await writeHeaders(page);
  const comets = (await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Comets', brief: { follows: 'Comets in the night sky' } } })).json()).id as number;
  const [B, P, C] = [/Garden birds$/, /Allotments, sheds/, /Comets$/];
  const order = (...tabs: RegExp[]) => expect(tabNames(page)).toHaveText(tabs);
  const said = (text: string) => expect(page.locator('[aria-live="polite"]').filter({ hasText: text })).toHaveCount(1);
  let ponds: number | null = null;
  try {
    await page.goto(`/#/desk/${s.other}`);
    const tabs = page.getByRole('navigation', { name: 'Sparks' });
    const birds = tabs.getByRole('link', { name: /Garden birds/ });
    await order(B, P, C);

    // Dragged right past the last: an accent bar in the gap it drops into, the order changed only on release, nothing opened.
    const [from, to] = [(await birds.boundingBox())!, (await tabs.getByRole('link', { name: C }).boundingBox())!];
    await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x + to.width - 10, to.y + to.height / 2, { steps: 10 });
    await expect(tabs.locator('li.after')).toHaveText(C);
    await order(B, P, C);
    await page.mouse.up();
    await order(P, C, B);
    await expect(tabs.locator('li.after, li.before')).toHaveCount(0);
    await said('Moved Garden birds to position 3 of 3');
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.other}$`));

    // A drag released over its own tab moves nothing, and opens nothing either.
    const own = (await birds.boundingBox())!;
    await page.mouse.move(own.x + own.width / 2, own.y + own.height / 2);
    await page.mouse.down();
    await page.mouse.move(own.x + own.width / 2 + 30, own.y + own.height / 2, { steps: 5 });
    await page.mouse.up();
    await order(P, C, B);
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.other}$`));
    await expect.poll(saved(page)).toEqual([s.other, comets, s.spark]);
    await page.reload();
    await order(P, C, B);

    // The keyboard's way: Alt+← / Alt+→ on the focused tab, which keeps the focus; at either end nothing moves. Neither
    // is the browser's Back or Forward.
    await page.evaluate(() => {
      const w = window as unknown as { prevented: boolean[] };
      w.prevented = [];
      window.addEventListener('keydown', (e) => { if (e.key.startsWith('Arrow')) w.prevented.push(e.defaultPrevented); });
    });
    await birds.focus();
    await page.keyboard.press('Alt+ArrowRight');
    await order(P, C, B);
    for (const [key, tabs_, at] of [['Alt+ArrowLeft', [P, B, C], 2], ['Alt+ArrowLeft', [B, P, C], 1], ['Alt+ArrowRight', [P, B, C], 2],
      ['Alt+ArrowLeft', [B, P, C], 1]] as const) {
      await page.keyboard.press(key);
      await order(...tabs_);
      await expect(birds).toBeFocused();
      await said(`Moved Garden birds to position ${at} of 3`);
    }
    await page.keyboard.press('Alt+ArrowLeft');
    await order(B, P, C);
    await tabs.getByRole('link', { name: C }).focus();
    await page.keyboard.press('Alt+ArrowLeft'); // an order none of the moves before made: the poll below waits for the last
    await order(B, C, P);
    expect(await page.evaluate(() => (window as unknown as { prevented: boolean[] }).prevented)).toEqual(Array(7).fill(true));
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.other}$`));
    await expect.poll(saved(page)).toEqual([s.spark, comets, s.other]); // quick moves are saved in the order made
    await page.reload();
    await order(B, C, P);

    // A press that moves less than the threshold is a click: it opens the spark.
    const b = (await birds.boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2 + 4, b.y + b.height / 2);
    await page.mouse.up();
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}$`));
    await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible(); // its page, and the sparks, loaded
    await order(B, C, P);

    // Saves go one at a time, in the order of the moves: the first held back 300 ms, the second still lands last.
    const ORDER = /\/ui\/api\/desk\/sparks\/order$/;
    const later = (ms: number) => new Promise((r) => setTimeout(r, ms));
    let [puts, finished] = [0, 0];
    const through = async (route: Route) => { await route.fulfill({ response: await route.fetch() }); finished++; }; // loam has answered it
    await page.route(ORDER, async (route) => { if (++puts === 1) await later(300); await through(route); });
    await birds.focus();
    await page.keyboard.press('Alt+ArrowRight');
    await page.keyboard.press('Alt+ArrowRight');
    await order(C, P, B);
    await expect.poll(() => finished).toBe(2);
    expect(await saved(page)()).toEqual([comets, s.other, s.spark]);
    await page.unroute(ORDER);

    // A save that fails puts back loam's order and says so, and the move queued behind it is never sent.
    [puts, finished] = [0, 0];
    await page.route(ORDER, async (route) => {
      if (++puts > 1) return through(route);
      await later(300);
      await route.fulfill({ status: 500, json: { error: { code: 'error', message: 'e2e: loam is down' } } });
    });
    const cometsTab = tabs.getByRole('link', { name: C });
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowRight');
    await page.keyboard.press('Alt+ArrowRight');
    await order(P, B, C);
    await expect(page.getByText('e2e: loam is down')).toBeVisible();
    await order(C, P, B);
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowRight'); // a move after the failure is sent
    await expect.poll(() => finished).toBe(1); // loam answered it
    expect(await saved(page)()).toEqual([s.other, comets, s.spark]);
    expect(puts).toBe(2); // the failed one and this one: never the one queued behind the failure
    await page.unroute(ORDER);

    // Tabs gone stale (a spark made elsewhere since they loaded): loam refuses the order, and the tabs show the sparks as
    // loam has them.
    ponds = (await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Ponds', brief: { follows: 'Garden ponds' } } })).json()).id as number;
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowLeft');
    await expect(page.getByText('The sparks changed elsewhere; showing the current order')).toBeVisible();
    await order(P, C, B, /Ponds$/);
    expect(await saved(page)()).toEqual([s.other, comets, s.spark, ponds]);

    // Offline, the order before the move stands, and so does the Desk: a load would only fail and hide it.
    const DESK = /\/ui\/api\/desk\//;
    await page.route(DESK, (route) => route.abort());
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowLeft');
    await expect(page.getByText('Server unreachable')).toBeVisible();
    await order(P, C, B, /Ponds$/);
    await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible();
    await page.unroute(DESK);
  } finally {
    if (ponds) expect.soft((await page.request.delete(`/ui/api/desk/sparks/${ponds}`, { headers })).status()).toBe(204);
    expect.soft((await page.request.delete(`/ui/api/desk/sparks/${comets}`, { headers })).status()).toBe(204);
    await s.cleanup();
  }
});

test('a load of the sparks that was out across a move keeps the order the move made, with a rename made meanwhile', async ({ page }) => {
  const s = await seed(page);
  const headers = await writeHeaders(page);
  const comets = (await (await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Comets', brief: { follows: 'Comets in the night sky' } } })).json()).id as number;
  const [B, P, C] = [/Garden birds$/, /Allotments, sheds/, /Comets$/];
  const order = (...tabs: RegExp[]) => expect(tabNames(page)).toHaveText(tabs);
  try {
    await page.goto(`/#/desk/${s.other}`);
    await order(B, P, C);
    const cometsTab = page.getByRole('navigation', { name: 'Sparks' }).getByRole('link', { name: C });

    // A save fails, so the Desk loads the sparks again. loam answers that load at once, but it reaches the page only
    // once the next move's save is answered: an order from before that move. While it's out, a spark is renamed
    // elsewhere, which no save refuses.
    const SEEDS = /Allotments, sheds and seeds$/;
    let renamed = false;
    let fails = true;
    let release!: () => void;
    const answered = new Promise<void>((ok) => (release = ok));
    await page.route(/\/ui\/api\/desk\/sparks\/order$/, async (route) => {
      if (fails) {
        fails = false;
        return route.fulfill({ status: 500, json: { error: { code: 'error', message: 'e2e: loam is down' } } });
      }
      await route.fulfill({ response: await route.fetch() });
      release();
    });
    await page.route(/\/ui\/api\/desk\/sparks$/, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      if (!renamed) {
        renamed = true;
        const r = await page.request.patch(`/ui/api/desk/sparks/${s.other}`, { headers, data: { name: 'Allotments, sheds and seeds' } });
        if (!r.ok()) throw new Error(`the rename failed: ${r.status()}`);
      }
      const res = await route.fetch();
      await answered;
      await route.fulfill({ response: res });
    });
    const reload = page.waitForResponse((r) => r.request().method() === 'GET' && /\/ui\/api\/desk\/sparks$/.test(r.url()));
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowLeft'); // refused: the order goes back, and the sparks load again
    await expect(page.getByText('e2e: loam is down')).toBeVisible();
    await order(B, P, C);
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowLeft'); // saved while that load is out
    await order(B, C, P);
    await (await reload).finished();
    await page.evaluate(() => new Promise(requestAnimationFrame)); // the page has had the load
    await order(B, C, SEEDS); // the move's order, the load's names
    await cometsTab.focus();
    await page.keyboard.press('Alt+ArrowLeft'); // a move from the order shown, not the load's older one
    await order(C, B, P);
    await expect.poll(saved(page)).toEqual([comets, s.spark, s.other]);
  } finally {
    // unrouteAll removes every route this test made, and waits for a held one first.
    await page.unrouteAll({ behavior: 'wait' });
    expect.soft((await page.request.delete(`/ui/api/desk/sparks/${comets}`, { headers })).status()).toBe(204);
    await s.cleanup();
  }
});

test.describe('dragging a tab by touch, at 390 px', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a finger holds a tab, then drags it; a quick swipe scrolls the strip and moves nothing', async ({ page }) => {
    const s = await seed(page);
    try {
      await page.goto(`/#/desk/${s.spark}`);
      const tabs = page.getByRole('navigation', { name: 'Sparks' });
      await expect(tabNames(page)).toHaveText(BIRDS_FIRST);
      const cdp = await page.context().newCDPSession(page);
      const touch = (type: string, x = 0, y = 0) =>
        cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] } as never);
      const strip = (await tabs.boundingBox())!;
      const y = strip.y + strip.height / 2;
      const b = (await tabs.getByRole('link', { name: /Garden birds/ }).boundingBox())!;

      // A quick swipe left: the strip scrolls, the order stays.
      await touch('touchStart', b.x + b.width / 2, y);
      for (let i = 1; i <= 10; i++) await touch('touchMove', b.x + b.width / 2 - i * 15, y);
      await touch('touchEnd');
      await expect.poll(() => tabs.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
      await expect(tabNames(page)).toHaveText(BIRDS_FIRST);
      await page.waitForTimeout(500); // the click that would follow a tap, if any, has come and gone
      await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}$`));

      // Held, then dragged to the strip's left edge, before Garden birds.
      await tabs.evaluate((el) => (el.scrollLeft = 0));
      const p = (await tabs.getByRole('link', { name: /Allotments, sheds/ }).boundingBox())!;
      const start = Math.min(p.x + 40, strip.x + strip.width - 50);
      await touch('touchStart', start, y);
      await expect(tabs.locator('li.lifted')).toHaveCount(1);
      for (let i = 1; i <= 12; i++) await touch('touchMove', start - (i * (start - strip.x - 5)) / 12, y);
      await expect(tabs.locator('li.before')).toHaveCount(1);
      await touch('touchEnd');
      await expect(tabNames(page)).toHaveText(PLOTS_FIRST);
      expect(await noSidewaysScroll(page)).toBe(true);
      expect(await tabs.evaluate((nav) => nav.scrollHeight <= nav.clientHeight)).toBe(true); // nothing in the strip scrolls it up and down
      await expect.poll(saved(page)).toEqual([s.other, s.spark]);
      await page.reload();
      await expect(tabNames(page)).toHaveText(PLOTS_FIRST);
      await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}$`)); // the hold opened nothing
    } finally {
      await s.cleanup();
    }
  });
});

test.describe('at 390 px', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('nothing scrolls sideways: the tabs scroll in their strip and the stories stack, in light and dark', async ({ page }) => {
    const s = await seed(page);
    try {
      for (const theme of ['light', 'dark'] as const) {
        await page.evaluate((t) => window.loamTheme?.set(t), theme);
        await page.goto(`/#/desk/${s.other}`); // the long name: its tab is the last
        await expect(page.locator('.chip')).toHaveText(s.otherCode);
        await expect(page.getByRole('navigation', { name: 'Sparks' }).getByRole('link', { name: /Allotments, sheds/ })).toBeInViewport();
        expect(await noSidewaysScroll(page)).toBe(true);
        expect(await page.getByRole('navigation', { name: 'Sparks' }).evaluate((nav) => nav.scrollHeight <= nav.clientHeight)).toBe(true); // nor up and down
        await page.goto(`/#/desk/${s.spark}`);
        await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible();
        expect(await noSidewaysScroll(page)).toBe(true);
        const [lead, second] = await Promise.all(['Robins in winter', 'Feeder etiquette'].map((n) => page.getByRole('heading', { name: n }).boundingBox()));
        expect(second!.y).toBeGreaterThan(lead!.y + lead!.height); // stacked
        for (const control of await page.locator('main.desk').locator('a.btn, a.step, button, .sparks a').all()) {
          if (await control.isVisible()) expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        }
      }
    } finally {
      await page.evaluate(() => window.loamTheme?.set('system'));
      await s.cleanup();
    }
  });
});

test('with no editor the Desk says no pages are built and leads to its settings, where one is picked', async ({ page }) => {
  await page.goto('/#/desk');
  const notice = page.getByRole('status').filter({ hasText: 'No Desk editor is picked' });
  await expect(notice).toBeVisible();
  await notice.getByRole('link', { name: 'Pick one in the Desk’s settings' }).click();
  await expect(page).toHaveURL(/#\/desk\/settings$/);
  await expect(page.getByText('No editor picked: no pages are built until you pick one.')).toBeVisible();
  const headers = await writeHeaders(page);
  const agent = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-desk-editor', scopes: ['read'] } })).json();
  try {
    await page.reload();
    await page.getByLabel('Desk editor').selectOption({ label: 'e2e-desk-editor' });
    await expect(page.getByText("e2e-desk-editor lacks Reading: the Desk's tools read your library.", { exact: false })).toBeVisible();
    await expect(page.getByText('The task “Desk” is e2e-desk-editor’s, every day at 07:00: it’s on the board.')).toBeVisible();
    await page.getByLabel('New pages at').fill('06:30');
    await page.getByLabel('New pages at').blur();
    await expect(page.getByText('every day at 06:30')).toBeVisible();
    await page.goto('/#/desk');
    await expect(page.getByText('No Desk editor is picked')).toHaveCount(0);
  } finally {
    await page.request.put('/ui/api/desk/settings', { headers, data: { editor_id: null, at: '07:00' } });
    await page.request.delete(`/ui/api/agents/${agent.id}`, { headers });
  }
});

test.describe('a new spark by talking to your chief of staff, at 390 px', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('typed and tapped answers fill the brief beside the chat, and Add to the Desk makes the spark', async ({ page, playwright, baseURL }) => {
    test.setTimeout(60_000);
    await page.goto('/#/desk/new');
    await expect(page.getByText('A spark is made by talking to your chief of staff, and none is picked: pick one in Settings → Agents.')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Open Settings → Agents' })).toHaveAttribute('href', '#/settings/agents');

    const headers = await writeHeaders(page);
    const chief = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-chief', scopes: ['read', 'write', 'reading'] } })).json();
    expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: chief.id } })).ok()).toBe(true);
    const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
    const auth = { Authorization: `Bearer ${issued.token}` };
    const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const docs = [] as string[];
    for (const [title, html] of [['Robins in winter', ROBIN], ['A new feeder shop opens', '<p>Funding for a shop.</p>']]) {
      docs.push((await (await page.request.post('/e2e/library', { data: { title, html, site_name: 'Example Weekly' } })).json()).id);
    }
    let sparkId: number | undefined;
    /** The orchestrator's and the agent's part of a turn: the run starts, writes the draft, and ends with its reply. */
    const turn = async (draft: object | null, reply: string) => { // null: a turn that writes no draft
      const run = await (await starter.post(`/api/v1/agents/${chief.id}/runs`, { headers: auth })).json();
      if (draft) {
        const put = await starter.put('/api/v1/desk/draft', { headers: { Authorization: `Bearer ${run.run_token}` }, data: draft });
        expect(put.status(), await put.text()).toBe(200);
      }
      expect((await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply } })).status()).toBe(200);
    };
    try {
      await page.reload();
      await expect(page).toHaveURL(/#\/desk\/draft\/\d+$/);
      await expect(page.getByRole('navigation', { name: 'Sparks' }).getByRole('link', { name: /New spark \(being set up\)/ })).toHaveAttribute('aria-current', 'page');
      await expect(page.getByText('What should this spark follow?')).toBeVisible();

      const say = page.getByLabel('Your answer');
      await say.fill('Birds in the garden and what helps them through the winter. No adverts.');
      await say.press('Enter');
      await expect(page.locator('.bubble')).toHaveText(['Birds in the garden and what helps them through the winter. No adverts.']);
      await expect(page.getByText('Waiting to start…')).toBeVisible(); // a reply is coming
      await turn({ step: 'cadence', follows: 'Garden birds and what helps them through the winter', leave_out: ['Adverts'],
                   provenance: { follows: 'said', leave_out: 'said' }, sources: { feeds: [], senders: [], queries: ['robin OR wren'] },
                   replies: ['Every morning', 'Weekly, Monday'], examples: [{ document_id: docs[0], label: 'likely_yes' }, { document_id: docs[1], label: 'likely_no' }] },
                 'How often should it come?');
      await expect(page.getByText('How often should it come?')).toBeVisible();
      await expect(page.locator('main.desk p.sr-only[aria-live="polite"]')).toHaveText('Your chief of staff replied'); // announced, not only "…is replying"
      const panel = page.getByRole('complementary', { name: 'Your new spark' });
      await expect(panel.getByRole('button', { name: /Follows.*Garden birds and what helps them through the winter.*From what you said/ })).toBeVisible();
      await expect(panel.getByRole('button', { name: /Where it looks · when.*Your Reader · every morning at 07:00/ })).toBeVisible();
      await expect(page.getByText('robin OR wren')).toHaveCount(0); // no query, ever

      // Tapping a reply sends it as yours; the group keeps the one chosen.
      const replies = page.getByRole('group', { name: 'Suggested replies' });
      await replies.getByRole('button', { name: 'Every morning' }).click();
      await expect(page.locator('.bubble').last()).toHaveText('Every morning');
      await expect(replies.getByRole('button', { name: 'Every morning' })).toHaveAttribute('aria-pressed', 'true');
      await expect(replies.getByRole('button', { name: 'Weekly, Monday' })).toHaveAttribute('aria-pressed', 'false');
      await turn({ step: 'confirm', cadence: 'daily', name: 'Garden birds', provenance: { cadence: 'said' }, replies: ['Change something'] },
                 'Garden birds it is. Press Add to the Desk, or say what to change.');
      await expect(page.getByText('Garden birds it is.')).toBeVisible();
      // The examples stay under the message whose turn showed them, not at the end; loam's own Add to the Desk
      // goes under the confirm message, first among its choices.
      const reply = (text: string) => page.locator('li.reply').filter({ hasText: text });
      const shown = { name: 'Examples from the last two weeks' };
      await expect(reply('How often should it come?').getByRole('list', shown)).toBeVisible();
      await expect(page.getByRole('list', shown)).toHaveCount(1);
      await expect(reply('Garden birds it is.').getByRole('list', shown)).toHaveCount(0);
      await expect(reply('Garden birds it is.').getByRole('button').first()).toHaveText('Add to the Desk');
      await expect(page.getByRole('region', { name: 'Conversation with your chief of staff' }).getByRole('button', { name: 'Add to the Desk' })).toHaveCount(1);
      await expect(reply('Garden birds it is.').getByRole('group', { name: 'Suggested replies' }).getByRole('button')).toHaveText(['Change something']); // loam's, not the agent's
      // Every primary button's label is --accent-ink, never the Desk's --ink on --accent (about 2:1).
      for (const b of await page.locator('main.desk .btn.primary:visible').all()) {
        const [is, want] = await b.evaluate((el) => {
          const probe = el.appendChild(document.createElement('span'));
          probe.style.color = 'var(--accent-ink)';
          const ink = getComputedStyle(probe).color;
          probe.remove();
          return [getComputedStyle(el).color, ink];
        });
        expect(is, await b.textContent() ?? '').toBe(want);
      }
      // A turn that writes no draft leaves Add to the Desk under the confirm message; while it's on its way, it's disabled.
      const add = reply('Garden birds it is.').getByRole('button', { name: 'Add to the Desk' });
      await expect(add).toBeEnabled();
      await say.fill('When does the first one come?');
      await say.press('Enter');
      await expect(page.getByText('Waiting to start…')).toBeVisible();
      await expect(add).toBeDisabled();
      await turn(null, 'Tomorrow at 07:00.');
      await expect(page.getByText('Tomorrow at 07:00.')).toBeVisible();
      await expect(add).toBeEnabled();
      await expect(reply('Tomorrow at 07:00.').getByRole('button', { name: 'Add to the Desk' })).toHaveCount(0);
      const example = page.getByRole('group', { name: 'Robins in winter' });
      await example.getByRole('button', { name: 'Yes, this' }).click();
      await expect(example.getByRole('button', { name: 'Yes, this' })).toHaveAttribute('aria-pressed', 'true');
      await expect(page.locator('.bubble').last()).toHaveText(`Yes, this: example 1 (${docs[0]})`); // by number and id: a title never speaks as you
      await expect(page.getByRole('list', { name: 'The documents it names' }).last()).toHaveText('Robins in winter'); // the title beside it, as text

      // A line changed by editing it is yours.
      await panel.getByRole('button', { name: /^Follows/ }).click();
      await panel.getByLabel('Follows').fill('Garden birds through the winter');
      await panel.getByRole('button', { name: 'Save' }).click();
      await expect(panel.getByRole('button', { name: /Follows.*Garden birds through the winter.*Your edit/ })).toBeVisible();
      await expect(panel.getByLabel('Name')).toHaveValue('Garden birds');
      await expect(panel.getByLabel('Code')).toHaveValue(/^[A-Z]{3}$/);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      for (const control of await page.locator('main.desk').locator('button:visible, .sparks a').all()) {
        expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      }

      // The verdict's turn proposes it again: Add to the Desk moves under it, and adds the spark as the panel's button does.
      await turn({ step: 'confirm' }, 'Noted. Press Add to the Desk, or say what to change.');
      await expect(reply('Garden birds it is.').getByRole('button', { name: 'Add to the Desk' })).toHaveCount(0);
      await expect(reply('How often should it come?').getByRole('list', shown)).toBeVisible(); // a verdict moves nothing
      await reply('Noted.').getByRole('button', { name: 'Add to the Desk' }).click();
      await expect(page).toHaveURL(/#\/desk\/\d+$/);
      sparkId = Number(page.url().match(/#\/desk\/(\d+)$/)![1]);
      await expect(page.getByRole('heading', { name: 'Garden birds', level: 2 })).toBeVisible();
      await expect(page.getByRole('navigation', { name: 'Sparks' }).getByRole('link', { name: /Garden birds/ })).toHaveAttribute('aria-current', 'page');
      await expect(page.getByText(/being set up/)).toHaveCount(0);
    } finally {
      if (sparkId) await page.request.delete(`/ui/api/desk/sparks/${sparkId}`, { headers });
      for (const d of (await (await page.request.get('/ui/api/desk/drafts')).json()).drafts) await page.request.delete(`/ui/api/desk/drafts/${d.id}`, { headers });
      for (const id of docs) await page.request.delete(`/ui/api/reading/documents/${id}`, { headers });
      await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: null } });
      await page.request.delete(`/ui/api/orchestrator/tokens/${issued.id}`, { headers });
      await page.request.delete(`/ui/api/agents/${chief.id}`, { headers });
      await starter.dispose();
    }
  });
});

test('Talk it over reopens the interview with the brief loaded, and saving changes the spark', async ({ page, playwright, baseURL }) => {
  test.setTimeout(60_000);
  const s = await seed(page);
  const headers = await writeHeaders(page);
  const chief = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-talk-chief', scopes: ['read', 'write', 'reading'] } })).json();
  expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: chief.id } })).ok()).toBe(true);
  const issued = await (await page.request.post('/ui/api/orchestrator/tokens', { headers })).json();
  const auth = { Authorization: `Bearer ${issued.token}` };
  const starter = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  try {
    await page.goto(`/#/desk/${s.spark}/${s.first}`); // the first page: its banner leads to the brief too
    // See the brief reads it, and starts no conversation: Talk it over does.
    await page.getByRole('link', { name: 'See the brief' }).click();
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}/brief$`));
    await expect(page.getByRole('heading', { name: 'The brief' })).toBeVisible();
    await expect(page.getByText('Birds that visit gardens, and what helps them through the winter').last()).toBeVisible();
    expect((await (await page.request.get('/ui/api/desk/drafts')).json()).drafts).toEqual([]);
    await page.getByRole('region', { name: 'The brief' }).getByRole('link', { name: 'Talk it over' }).click();
    await expect(page).toHaveURL(/#\/desk\/draft\/\d+$/);
    await expect(page.getByText('What’s off?')).toBeVisible();
    const panel = page.getByRole('complementary', { name: 'Your spark' });
    await expect(panel.getByRole('button', { name: /Follows.*Birds that visit gardens/ })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Sparks' }).getByRole('link', { name: /Garden birds/ })).toHaveAttribute('aria-current', 'page');
    await page.getByLabel('Your answer').fill('Leave out shop openings.');
    await page.getByLabel('Your answer').press('Enter');
    await expect(page.locator('.bubble')).toHaveText(['Leave out shop openings.']);
    const run = await (await starter.post(`/api/v1/agents/${chief.id}/runs`, { headers: auth })).json();
    expect((await starter.put('/api/v1/desk/draft', { headers: { Authorization: `Bearer ${run.run_token}` },
      data: { step: 'confirm', leave_out: ['Shop openings'], provenance: { leave_out: 'said' } } })).status()).toBe(200);
    expect((await starter.post(`/api/v1/runs/${run.run_id}/end`, { headers: auth, data: { status: 'ok', reply: 'From the next page on, shop openings are left out.' } })).status()).toBe(200);
    await expect(panel.getByRole('button', { name: /Leave out.*Shop openings.*From what you said/ })).toBeVisible();
    await expect(page.locator('li.reply').filter({ hasText: 'From the next page on' }).getByRole('button', { name: 'Save changes' })).toBeVisible(); // loam's, at confirm
    // Weekly, on the day you pick: the day select shows only for weekly.
    await panel.getByRole('button', { name: /^Where it looks · when/ }).click();
    await expect(panel.getByLabel('Day')).toHaveCount(0);
    await panel.getByLabel('Where it looks · when').selectOption('weekly');
    await panel.getByLabel('Day').selectOption('fri');
    await panel.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(panel.getByRole('button', { name: /Where it looks · when.*Your Reader · weekly, on Fridays at 07:00.*Your edit/ })).toBeVisible();
    await expect(panel.getByText('Nothing changes until you press Save changes.')).toBeVisible();
    await panel.getByRole('button', { name: 'Save changes' }).click();
    await expect(page).toHaveURL(new RegExp(`#/desk/${s.spark}$`));
    await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible(); // the page as it was published
    const saved = (await (await page.request.get(`/ui/api/desk/sparks/${s.spark}`)).json()).brief;
    expect([saved.leave_out, saved.cadence, saved.weekday]).toEqual([['Shop openings'], 'weekly', 'fri']);
    await page.goto(`/#/desk/${s.spark}/brief`);
    await expect(page.locator('.whole-brief')).toContainText('Your Reader · weekly, on Fridays at 07:00');
  } finally {
    await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: null } });
    await page.request.delete(`/ui/api/orchestrator/tokens/${issued.id}`, { headers });
    await page.request.delete(`/ui/api/agents/${chief.id}`, { headers });
    await starter.dispose();
    await s.cleanup();
  }
});

test.describe('the check-in on the spark’s page, at 390 px', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('before its date a quiet note; from it the card above the lead, until answered or skipped', async ({ page }) => {
    const s = await seed(page);
    const headers = await writeHeaders(page);
    const chief = await (await page.request.post('/ui/api/agents', { headers, data: { name: 'e2e-checkin-chief', scopes: ['read', 'write', 'reading'] } })).json();
    expect((await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: chief.id } })).ok()).toBe(true);
    const yesterday = new Date(Date.parse(todayInLoam()) - 86_400_000).toISOString().slice(0, 10);
    try {
      await page.goto(`/#/desk/${s.spark}`);
      await expect(page.getByText(/^Check-in on .*what was worth it, and what to drop\./)).toBeVisible();
      await expect(page.getByRole('heading', { name: 'Check-in' })).toHaveCount(0);

      expect((await page.request.put(`/e2e/desk/sparks/${s.spark}/check-in`, { data: { at: yesterday } })).status()).toBe(204);
      await page.reload();
      const card = page.getByRole('region', { name: 'Check-in' });
      await expect(card).toBeVisible();
      const [cardBox, leadBox] = await Promise.all([card.boundingBox(), page.getByRole('heading', { name: 'Robins in winter' }).boundingBox()]);
      expect(cardBox!.y + cardBox!.height).toBeLessThanOrEqual(leadBox!.y); // above the lead
      const worth = card.getByRole('group', { name: 'What was worth it?' });
      await expect(worth.getByRole('button')).toHaveText(['Robins in winter', 'Feeder etiquette', 'Wrens are nesting early']); // as the page showed them
      await worth.getByRole('button', { name: 'Robins in winter' }).click();
      await expect(worth.getByRole('button', { name: 'Robins in winter' })).toHaveAttribute('aria-pressed', 'true');
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      for (const b of await card.getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);

      await card.getByRole('button', { name: 'Skip' }).click();
      await expect(card).toHaveCount(0);
      await expect(page.getByText(/^Check-in on /)).toBeVisible(); // four weeks on

      expect((await page.request.put(`/e2e/desk/sparks/${s.spark}/check-in`, { data: { at: yesterday } })).status()).toBe(204);
      await page.reload();
      await card.getByRole('group', { name: 'What should I drop?' }).getByRole('button', { name: 'Feeder etiquette' }).click();
      await card.getByLabel('Anything else').fill('More on wrens.');
      await card.getByRole('button', { name: 'Send to your chief of staff' }).click();
      await expect(page).toHaveURL(/#\/desk\/draft\/\d+$/);
      await expect(page.locator('.bubble').last()).toContainText(`Drop: ${s.docs[1]}.`); // by id: a headline never speaks as you
      await expect(page.getByRole('list', { name: 'The documents it names' }).last()).toHaveText('Feeder etiquette'); // its title beside it, as text
      await page.goto(`/#/desk/${s.spark}`);
      await expect(page.getByRole('heading', { name: 'Check-in' })).toHaveCount(0);
    } finally {
      for (const d of (await (await page.request.get('/ui/api/desk/drafts')).json()).drafts) await page.request.delete(`/ui/api/desk/drafts/${d.id}`, { headers });
      await page.request.put('/ui/api/agents/chief-of-staff', { headers, data: { agent_id: null } });
      await page.request.delete(`/ui/api/agents/${chief.id}`, { headers });
      await s.cleanup();
    }
  });
});

test('a link to a page holds whichever of the sparks and the page loads first', async ({ page }) => {
  const s = await seed(page);
  try {
    // The page's answer before the sparks': its spark isn't known yet, and that's no reason to call the link wrong.
    await page.route('**/ui/api/desk/sparks', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 800));
      await route.continue();
    });
    await page.goto(`/#/desk/${s.spark}/${s.latest}`);
    await expect(page.getByRole('heading', { name: 'Robins in winter' })).toBeVisible();
    await expect(page.getByText('No such page.')).toHaveCount(0);
    await page.goto(`/#/desk/${s.other}/${s.latest}`); // and another spark's page still isn't this one's
    await expect(page.getByText('No such page.')).toBeVisible();
  } finally {
    // The Desk loads the sparks again at the second link, and that load may still be held here. Unrouted under it,
    // Playwright lets it through at once and the held handler's continue fails, Route is already handled: wait for it.
    // unrouteAll removes every route of this page, so one added to this test later goes here too.
    await page.unrouteAll({ behavior: 'wait' });
    await s.cleanup();
  }
});

// Delete spark: in the Desk’s settings, asked first in plain words. The Desk then shows the sparks left, a link to the
// deleted one says there's no such spark, and its code is refused for good; one deleted in another tab leaves the list.
for (const [where, viewport] of [['on a desktop', { width: 1280, height: 800 }], ['at 360 px', { width: 360, height: 740 }]] as const) {
  test.describe(`deleting a spark, ${where}`, () => {
    test.use({ viewport });

    test('the Desk’s settings ask first; the spark leaves the Desk, its view closes, and its code is refused', async ({ page }) => {
      await page.goto('/');
      const headers = await writeHeaders(page);
      const make = async (name: string) => {
        const r = await page.request.post('/ui/api/desk/sparks', { headers, data: { name, brief: { follows: `${name}, week by week` } } });
        expect(r.status(), await r.text()).toBe(201);
        return (await r.json()) as { id: number; code: string };
      };
      const gone = await make('Tide pools');
      const kept = await make('Night sky');
      try {
        await page.goto(`/#/desk/${gone.id}`);
        const tabs = page.getByRole('navigation', { name: 'Sparks' });
        await expect(tabs.getByRole('link', { name: /Tide pools/ })).toHaveAttribute('aria-current', 'page');

        await page.goto('/#/desk/settings');
        const list = page.getByRole('region', { name: 'Sparks' });
        const row = list.getByRole('listitem').filter({ hasText: 'Tide pools' });
        await row.getByRole('button', { name: 'Delete spark Tide pools' }).click();
        await expect(row.getByText(`Delete Tide pools? It stops, and no new pages come. Its past pages are kept but no longer shown. Its code, ${gone.code}, can’t be used again.`)).toBeVisible();
        await expect(row.getByRole('button', { name: 'Cancel' })).toBeFocused();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        await row.getByRole('button', { name: 'Cancel' }).click(); // nothing deleted
        await row.getByRole('button', { name: 'Delete spark Tide pools' }).click();
        await row.getByRole('button', { name: 'Delete Tide pools' }).click();
        await expect(page.getByRole('status').getByText('Deleted Tide pools')).toBeVisible();
        await expect(list.getByRole('listitem').filter({ hasText: 'Tide pools' })).toHaveCount(0);
        await expect(list.getByRole('listitem').filter({ hasText: 'Night sky' })).toBeVisible();

        await page.goto(`/#/desk/${gone.id}`); // its view: no such spark, the others' tabs as they are
        await expect(page.getByText(/^No such spark\./)).toBeVisible();
        await expect(tabs.getByRole('link', { name: /Tide pools/ })).toHaveCount(0);
        await expect(tabs.getByRole('link', { name: /Night sky/ })).toBeVisible();
        expect(await noSidewaysScroll(page)).toBe(true);

        const again = await page.request.post('/ui/api/desk/sparks', { headers, data: { name: 'Tide pools again', code: gone.code, brief: { follows: 'Rock pools' } } });
        expect(again.status(), await again.text()).toBe(409);

        // Deleted elsewhere (another tab) while its delete is asked here: the list loads the sparks again, without it.
        await page.goto('/#/desk/settings');
        const other = list.getByRole('listitem').filter({ hasText: 'Night sky' });
        await other.getByRole('button', { name: 'Delete spark Night sky' }).click();
        expect((await page.request.delete(`/ui/api/desk/sparks/${kept.id}`, { headers })).status()).toBe(204);
        await other.getByRole('button', { name: 'Delete Night sky' }).click();
        await expect(page.getByRole('status').getByText('Night sky was already deleted elsewhere')).toBeVisible();
        await expect(other).toHaveCount(0);
      } finally { // both already gone when the test passed
        await page.request.delete(`/ui/api/desk/sparks/${gone.id}`, { headers });
        await page.request.delete(`/ui/api/desk/sparks/${kept.id}`, { headers });
      }
    });
  });
}
