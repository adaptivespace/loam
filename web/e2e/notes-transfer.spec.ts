// Export and import notes (#96): on the notes kept in loam, Export notes downloads a zip of every note, saying your
// #private ones are in it; imported again, everything in it is skipped as identical. A folder with a name you use comes in
// beside yours, with a number, yours unchanged, and a PDF and a .txt are listed as skipped. Undo import, from the dialog
// opened again, takes the import out, and your notes are as they were.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import { expect, test } from './fresh';
import { writeHeaders } from './helpers';
import { firstRun } from './loam';

test.describe.configure({ timeout: 120_000 }); // a server's start and the first run

const pane = (page: Page) => page.getByRole('region', { name: 'Note' });

for (const phone of [false, true]) test(`export, import it back, a folder with a taken name, and undo${phone ? ' at 360 px' : ''}`, async ({ page, fresh }) => {
  const dir = mkdtempSync(join(tmpdir(), 'loam-transfer-'));
  try {
    await firstRun(page, fresh.token);
    if (phone) await page.setViewportSize({ width: 360, height: 780 });
    await page.goto('/#/knowledge');
    await page.getByRole('button', { name: 'Start writing' }).click();
    await expect(pane(page).getByRole('textbox', { name: 'The note' })).toBeFocused();
    await page.keyboard.type('My plans.');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane(page).getByRole('status')).toHaveText('Saved');
    const [{ id: vault }] = (await (await page.request.get('/ui/api/vaults')).json()).vaults;
    const put = await page.request.put(`/ui/api/vaults/${vault}/notes/Ideas/Garden.md`, { headers: await writeHeaders(page), data: { body: 'Beds by the wall. #private\n' } });
    expect(put.status(), await put.text()).toBe(201);
    const mine = await (await page.request.get(`/ui/api/vaults/${vault}/notes/Untitled.md`)).json();

    // Export: a zip, named for the base and the day, and the page says your #private notes are in it.
    await page.goto('/#/knowledge');
    const exportLink = page.getByRole('link', { name: 'Export notes' });
    await expect(exportLink).toHaveAccessibleDescription('A zip of every note and image, your #private ones too.');
    const [download] = await Promise.all([page.waitForEvent('download'), exportLink.click()]);
    expect(download.suggestedFilename()).toMatch(/^Notes \d{4}-\d\d-\d\d\.zip$/);
    const zip = join(dir, 'notes.zip');
    await download.saveAs(zip);

    // Imported again: everything in it is skipped as identical.
    await page.getByRole('button', { name: 'Import notes' }).click();
    let dialog = page.getByRole('dialog', { name: 'Import notes' });
    await dialog.getByLabel('Choose a zip').setInputFiles(zip);
    await expect(dialog.getByText('2 files you have already, identical: skipped.')).toBeVisible();
    await expect(dialog.getByText('Nothing new to import.')).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Import', exact: true })).toHaveCount(0);
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
    await dialog.getByRole('button', { name: 'Cancel' }).click();

    // A folder: a note named as yours comes in beside it; a PDF and a .txt are skipped, each with why.
    const folder = join(dir, 'From elsewhere');
    mkdirSync(join(folder, 'Trips'), { recursive: true });
    writeFileSync(join(folder, 'Untitled.md'), 'Their plans.\n');
    writeFileSync(join(folder, 'Trips', 'Alps.md'), 'Two weeks.\n');
    writeFileSync(join(folder, 'report.pdf'), '%PDF-1.7\n');
    writeFileSync(join(folder, 'todo.txt'), 'Milk.\n');
    await page.getByRole('button', { name: 'Import notes' }).click();
    dialog = page.getByRole('dialog', { name: 'Import notes' });
    await dialog.getByLabel('Choose a folder').setInputFiles(folder);
    await expect(dialog.getByText('2 notes', { exact: true })).toBeVisible();
    await expect(dialog.getByText('Untitled.md → Untitled 1.md')).toBeVisible();
    await expect(dialog.getByText('report.pdf: not a note or an image')).toBeVisible();
    await expect(dialog.getByText('todo.txt: not a note or an image')).toBeVisible();
    await dialog.getByRole('button', { name: 'Import', exact: true }).click();
    await expect(dialog.getByRole('status')).toHaveText('2 notes are in Notes now.');
    await dialog.getByRole('button', { name: 'Done' }).click();
    await expect(page.locator('.list').getByRole('link', { name: /Untitled 1/ })).toBeVisible();
    const after = await (await page.request.get(`/ui/api/vaults/${vault}/notes/Untitled.md`)).json();
    expect([after.etag, after.body]).toEqual([mine.etag, mine.body]); // yours, unchanged
    expect((await page.request.get(`/ui/api/vaults/${vault}/notes/Trips/Alps.md`)).status()).toBe(200);

    // Undo import, from the dialog opened again: the base is as it was.
    await page.getByRole('button', { name: 'Import notes' }).click();
    dialog = page.getByRole('dialog', { name: 'Import notes' });
    await expect(dialog.getByText(/Your last import, 2 notes, /)).toBeVisible();
    await dialog.getByRole('button', { name: 'Undo import' }).click();
    await expect(dialog.getByRole('heading', { name: 'Import undone' })).toBeFocused();
    await dialog.getByRole('button', { name: 'Done' }).click();
    for (const path of ['Untitled 1.md', 'Trips/Alps.md']) expect((await page.request.get(`/ui/api/vaults/${vault}/notes/${path}`)).status()).toBe(404);
    await expect(page.locator('.list').getByRole('link', { name: /Untitled 1/ })).toHaveCount(0);
    if (phone) expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
