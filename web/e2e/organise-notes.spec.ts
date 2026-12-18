// Organise my notes (#94): after Make it intelligent, the curator proposes a place in the wiki for each note you had;
// the Notes page says so, and the proposal is there after the page is closed and opened again. The places list your
// notes by folder, with counts and a box each; one unticked stays where it is, the rest move in one go with only
// properties added and links that name a folder updated. Put them back returns them, with your edit since. Nothing runs
// an agent: the curator's answer is its two calls, with its own token. On a desktop by keyboard, and on a 360px phone by
// touch, each on a fresh server (fresh.ts).
import type { Page } from '@playwright/test';
import { audit, expect, fits, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';

test.describe.configure({ timeout: 120_000 });

const ENV = { LOAM_RUNNER_RUNTIMES: 'claude-code', CLAUDE_CODE_OAUTH_TOKEN: 'sk-ant-oat01-e2e-only-not-a-real-token-K2' };
const NOTES: Record<string, string> = {
  'Ideas/Compost.md': 'Scraps become soil.\n',
  'Ideas/Shed.md': '---\ntitle: My shed\n---\nNext to [[Ideas/Compost]] and [[Compost]].\n',
  'Daily/2026-12-01.md': 'Met a friend about the garden plan.\n',
  'Diary/Secret.md': 'Mine alone. #private\n',
};
const FOLDERS: Record<string, string> = { 'Ideas/Compost.md': 'Concepts', 'Daily/2026-12-01.md': 'Journal' };
const dialog = (page: Page) => page.getByRole('dialog', { name: /Organise my notes|Organised|Put them back|Put back/ });

/** A base with NOTES, made intelligent through its one button; its id. */
async function intelligent(page: Page): Promise<number> {
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Start writing' }).click();
  await expect(page.getByRole('region', { name: 'Note' }).getByRole('textbox', { name: 'The note' })).toBeFocused();
  const issued = await page.request.post('/ui/api/orchestrator/tokens', { headers: await writeHeaders(page) });
  await page.request.get('/api/v1/runs/due', { headers: { Authorization: `Bearer ${(await issued.json()).token}` } });
  const base = ((await (await page.request.get('/ui/api/vaults')).json()).vaults as { id: number; local: boolean }[]).find((v) => v.local)!.id;
  for (const [path, body] of Object.entries(NOTES)) {
    const r = await page.request.put(`/ui/api/vaults/${base}/notes/${path}`, { headers: await writeHeaders(page), data: { body } });
    expect(r.status()).toBe(201);
  }
  await page.goto('/#/knowledge');
  await page.getByRole('button', { name: 'Make it intelligent' }).click();
  const list = page.getByRole('dialog', { name: 'Make it intelligent' });
  await expect(list).toContainText('nothing moves until you say so on the Notes page');
  await list.getByRole('button', { name: 'Make it intelligent' }).click();
  await list.getByRole('radio', { name: /Only new and changed notes/ }).check({ timeout: 15_000 }); // the notes you have (#95): left as they are
  await list.getByRole('button', { name: 'Choose' }).click();
  await expect(list.getByRole('status').filter({ hasText: 'Your notes are intelligent' })).toBeVisible({ timeout: 15_000 });
  await list.getByRole('button', { name: 'Done' }).click();
  return base;
}

/** The curator's answer, as its run would give it: the notes offered, each in its folder. */
async function propose(page: Page, base: number) {
  const agents = (await (await page.request.get('/ui/api/agents')).json()).agents as { id: number; name: string }[];
  const curator = agents.find((a) => a.name === 'Curator')!;
  const token = (await (await page.request.post(`/ui/api/agents/${curator.id}/tokens`, { headers: await writeHeaders(page), data: {} })).json()).token;
  const auth = { Authorization: `Bearer ${token}` };
  const given = await (await page.request.get(`/api/v1/vaults/${base}/organise/inputs`, { headers: auth })).json();
  const places = (given.notes as { path: string; sha: string; title: string }[])
    .map((n) => ({ path: n.path, sha: n.sha, folder: FOLDERS[n.path] ?? 'Notes', summary: `About ${n.title}.` }));
  const r = await page.request.post(`/api/v1/vaults/${base}/organise/places`, { headers: auth, data: { places } });
  expect(r.status()).toBe(200);
  expect((await r.json()).pending).toBe(0);
}

async function paths(page: Page, base: number): Promise<string[]> {
  return ((await (await page.request.get(`/ui/api/vaults/${base}/notes`)).json()).notes as { path: string }[]).map((n) => n.path).sort();
}

test.describe('desktop', () => {
  test.use({ freshEnv: ENV });

  test('the places by folder, one unticked, organised in one go and put back, by keyboard', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    const base = await intelligent(page);
    // Criterion 1, first half: the curator is reading them; nothing has moved
    await expect(page.getByRole('status').filter({ hasText: 'The curator is reading your notes' })).toContainText('Nothing moves until you say so.');
    const before = await paths(page, base);
    await propose(page, base);
    // Criterion 7: the page closed during the proposal, it's there on return
    await page.goto('about:blank');
    await page.goto('/#/knowledge');
    const look = page.getByRole('button', { name: 'Look at the places' });
    await look.focus();
    await page.keyboard.press('Enter');
    const d = dialog(page);
    await expect(d.getByRole('heading', { name: 'Organise my notes' })).toBeFocused();
    await expect(d.getByRole('group', { name: /Concepts\s*1/ })).toContainText('Compost');
    await expect(d.getByRole('group', { name: /Journal\s*1/ })).toBeVisible();
    await expect(d.getByRole('group', { name: /Notes\s*1/ })).toBeVisible();
    await expect(d).toContainText('1 #private note is left out');
    await expect(d).toContainText('Links that name a note’s folder are updated');
    expect(await paths(page, base)).toEqual(before);
    await audit(page);
    // Criterion 2: untick one, organise; it stays, the rest move
    await d.getByRole('checkbox', { name: /^2026-12-01/ }).focus();
    await page.keyboard.press('Space');
    await expect(d.getByRole('button', { name: 'Organise my notes (2)' })).toBeEnabled();
    await d.getByRole('button', { name: 'Organise my notes (2)' }).focus();
    await page.keyboard.press('Enter');
    await expect(d.getByRole('status')).toContainText('2 notes moved into the wiki, in one go.');
    await d.getByRole('button', { name: 'Done' }).press('Enter');
    const now = await paths(page, base);
    expect(now).toEqual(expect.arrayContaining(['Daily/2026-12-01.md', 'Diary/Secret.md', 'knowledge/Concepts/Compost.md', 'knowledge/Notes/Shed.md']));
    expect(now).not.toContain('Ideas/Compost.md');
    // Criteria 3 and 4: only properties added; a link that names a folder points at the new one
    const shed = await (await page.request.get(`/ui/api/vaults/${base}/notes/knowledge/Notes/Shed.md`)).json();
    expect(shed.body).toMatch(/^---\ntitle: My shed\ntype: "note"\ncreated: \d{4}-\d\d-\d\d\nupdated: \d{4}-\d\d-\d\d\nsummary: "About My shed\."\n---\nNext to \[\[knowledge\/Concepts\/Compost\]\] and \[\[Compost\]\]\.\n$/);
    expect(shed.links.map((l: { path: string | null }) => l.path)).toEqual(['knowledge/Concepts/Compost.md', 'knowledge/Concepts/Compost.md']);
    // Criterion 6: an edit, then Put them back
    const compost = await (await page.request.get(`/ui/api/vaults/${base}/notes/knowledge/Concepts/Compost.md`)).json();
    const edited = `${compost.body}And worms.\n`;
    expect((await page.request.put(`/ui/api/vaults/${base}/notes/knowledge/Concepts/Compost.md`, { headers: await writeHeaders(page), data: { body: edited, etag: compost.etag } })).status()).toBe(200);
    await page.getByRole('button', { name: 'Put them back…' }).press('Enter');
    await expect(dialog(page).getByRole('heading', { name: 'Put them back' })).toBeFocused();
    await dialog(page).getByRole('button', { name: 'Put them back' }).press('Enter');
    await expect(dialog(page).getByRole('status')).toContainText('2 notes are back where they were');
    await dialog(page).getByRole('button', { name: 'Done' }).press('Enter');
    expect((await (await page.request.get(`/ui/api/vaults/${base}/notes/Ideas/Compost.md`)).json()).body).toBe(edited);
    expect(await paths(page, base)).toEqual(expect.arrayContaining(before));
    await expect(page.getByText('Your notes are back where they were.')).toBeVisible();
  });
});

test.describe('phone', () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, freshEnv: ENV });

  test('the places fit at 360 px, and one tap organises them', async ({ page, fresh }) => {
    await firstRun(page, fresh.token);
    const base = await intelligent(page);
    await propose(page, base);
    await page.reload();
    await page.getByRole('button', { name: 'Look at the places' }).tap();
    const d = dialog(page);
    await expect(d.getByRole('group', { name: /Concepts/ })).toBeVisible();
    // an unticked note changed since leaves the places: it no longer counts against the rest
    await d.getByRole('checkbox', { name: /^Compost/ }).tap();
    await expect(d.getByRole('button', { name: 'Organise my notes (2)' })).toBeVisible();
    await d.getByRole('button', { name: 'Not now' }).tap();
    const compost = await (await page.request.get(`/ui/api/vaults/${base}/notes/Ideas/Compost.md`)).json();
    const changed = await page.request.put(`/ui/api/vaults/${base}/notes/Ideas/Compost.md`, { headers: await writeHeaders(page), data: { body: `${compost.body}And worms.\n`, etag: compost.etag } });
    expect(changed.status()).toBe(200);
    await page.reload();
    await page.getByRole('button', { name: 'Look at the places' }).tap();
    await expect(d).toContainText('You changed it after the curator proposed a place for it.');
    await expect(d.getByRole('button', { name: 'Organise my notes (2)' })).toBeEnabled();
    const box = await d.locator('label.note').first().boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44); // a touch target
    await fits(page);
    await audit(page);
    await d.getByRole('button', { name: /^Organise my notes/ }).tap();
    await expect(d.getByRole('status')).toContainText('notes moved into the wiki');
    await fits(page);
    await d.getByRole('button', { name: 'Done' }).tap();
    expect(await paths(page, base)).toContain('knowledge/Journal/2026-12-01.md');
  });
});
