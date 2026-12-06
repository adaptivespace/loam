// Settings → Skills: import a skill as a .zip, preview and save it; import a changed one, see its diff and save
// v2; a skill that moved since its preview (409) previewed again; a refusal with Save off; the skill's page (Markdown,
// its Source, a link to another of its files, a script with an invisible character shown, a binary file, its versions'
// changes) and Delete; on a desktop and on a 360px phone. A folder, with its .venv and caches left out by the browser;
// Save sending what the preview showed, though the file changed on disk since; line endings changed to CRLF said
// once; a long added file drawn by its first rows; a change past them shown by Show all. Synthetic skills only.
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { crc32 } from 'node:zlib';
import { expect, test } from './fixtures';
import { writeHeaders } from './helpers';
import type { Page } from '@playwright/test';

/** A .zip of these files, stored (not compressed), each a regular file with a UTF-8 name. */
function zip(files: Record<string, string | Buffer>): Buffer {
  const locals: Buffer[] = [];
  const central: Buffer[] = [];
  let offset = 0;
  for (const [path, content] of Object.entries(files)) {
    const name = Buffer.from(path);
    const data = Buffer.from(content);
    const crc = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x800, 6); // UTF-8 names
    local.writeUInt16LE(0x21, 12); // 1980-01-01
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26);
    const entry = Buffer.alloc(46);
    entry.writeUInt32LE(0x02014b50, 0);
    entry.writeUInt16LE(0x0314, 4); // made on Unix, so external_attr holds the mode
    entry.writeUInt16LE(20, 6);
    entry.writeUInt16LE(0x800, 8);
    entry.writeUInt16LE(0x21, 14);
    entry.writeUInt32LE(crc, 16);
    entry.writeUInt32LE(data.length, 20);
    entry.writeUInt32LE(data.length, 24);
    entry.writeUInt16LE(name.length, 28);
    entry.writeUInt32LE((0o100644 << 16) >>> 0, 38);
    entry.writeUInt32LE(offset, 42);
    locals.push(local, name, data);
    central.push(entry, name);
    offset += 30 + name.length + data.length;
  }
  const size = central.reduce((n, b) => n + b.length, 0);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(Object.keys(files).length, 8);
  end.writeUInt16LE(Object.keys(files).length, 10);
  end.writeUInt32LE(size, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, ...central, end]);
}

const skillMd = (name: string, body: string) => `---\nname: ${name}\ndescription: |\n  Writes in plain words.\n  Use it for any text a person reads.\n---\n# Style\n\n${body}\n`;
const upload = (buffer: Buffer) => ({ name: 'skill.zip', mimeType: 'application/zip', buffer });
const pick = (page: Page, buffer: Buffer) => page.getByLabel('A skill as a .zip').setInputFiles(upload(buffer));

for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['phone', { width: 360, height: 740 }]] as const) {
  test(`a skill: import, preview and save; v2 with its diff; a refusal; its page; delete (${label})`, async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize(viewport);
    const name = `e2e-style-${label}`;
    const script = 'import sys\nimport urllib.request\nprint(len(sys.argv))  # one\u200btwo\n'; // a zero-width space
    const v1 = zip({
      [`${name}/SKILL.md`]: skillMd(name, 'Write plainly.'),
      [`${name}/references/words.txt`]: 'use\nhelp\n',
      [`${name}/scripts/count.py`]: script,
      [`${name}/assets/mark.bin`]: Buffer.from([0, 1, 2, 3]),
    });
    const v2 = zip({
      [`${name}/SKILL.md`]: skillMd(name, 'Write plainly and briefly. See [the terms](references/terms.txt).\n\n<!-- a comment -->'),
      [`${name}/references/terms.txt`]: 'shall\n',
      [`${name}/scripts/count.py`]: script,
      [`${name}/assets/mark.bin`]: Buffer.from([0, 1, 2, 3]),
    });
    const noScroll = async () => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

    await page.goto('/#/settings/skills');
    await expect(page.getByRole('heading', { name: 'Skills', level: 1 })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Import folder' })).toBeVisible(); // Chromium can pick a folder

    // v1: a new skill, warnings for its network call and its zero-width space, four files added; SKILL.md's diff opens.
    await pick(page, v1);
    const preview = page.getByRole('region', { name });
    await expect(preview).toContainText('A new skill, saved as v1');
    await expect(preview).toContainText('Writes in plain words.');
    await expect(preview.getByRole('group', { name: 'Warnings' })).toContainText('scripts/count.py: calls the network');
    await expect(preview.getByRole('group', { name: 'Warnings' })).toContainText('scripts/count.py:3: an invisible format character (U+200B)');
    await expect(preview.getByRole('group', { name: 'Refused' })).toHaveCount(0);
    await expect(preview).toContainText('4 added');
    const files = preview.getByRole('list', { name: 'Files that change' });
    await files.getByText('SKILL.md').click();
    await expect(files.locator('pre')).toContainText('+ Write plainly.');
    await noScroll();
    await preview.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByRole('status')).toContainText(`Saved ${name} v1`);
    await expect(preview).toHaveCount(0);
    const row = page.getByRole('list', { name: 'Skills' }).getByRole('link', { name: new RegExp(name) });
    await expect(row).toContainText('v1');
    await expect(row).toContainText('Scripts');
    await expect(row).toContainText('Writes in plain words.');
    await expect(row).not.toContainText('Use it for'); // the description's first line only

    // v2: SKILL.md changed, one file removed and one added; its diff shows the line both ways.
    await pick(page, v2);
    await expect(preview).toContainText('v1 → v2');
    await expect(preview).toContainText('1 added, 1 changed, 1 removed');
    await files.getByText('SKILL.md').click();
    await expect(files.locator('pre')).toContainText('- Write plainly.');
    await expect(files.locator('pre')).toContainText('+ Write plainly and briefly.');
    await expect(files.getByText('references/words.txt')).toBeVisible();
    await noScroll();

    // It moved meanwhile (another tab, the script): Save says so, Preview again shows the new base.
    const moved = await page.request.post('/ui/api/skills?base_version=1', { headers: await writeHeaders(page), multipart: {
      zip: upload(zip({ [`${name}/SKILL.md`]: skillMd(name, 'Write plainly, elsewhere.') })) } });
    expect(moved.status()).toBe(201);
    await preview.getByRole('button', { name: 'Save' }).click();
    await expect(preview.getByRole('alert')).toContainText(`${name} is at v2 now, not v1`);
    await expect(preview.getByRole('button', { name: 'Save' })).toBeDisabled();
    await preview.getByRole('button', { name: 'Preview again' }).click();
    await expect(preview).toContainText('v2 → v3');
    await preview.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByRole('status')).toContainText(`Saved ${name} v3`);
    await expect(row).toContainText('v3');

    // A refusal: a .env file. Save stays off.
    await pick(page, zip({ [`${name}/SKILL.md`]: skillMd(name, 'Write plainly.'), [`${name}/.env`]: 'MODE=1\n' }));
    await expect(preview).toContainText('Refused: it can’t be saved');
    await expect(preview.getByRole('group', { name: 'Refused' })).toContainText('.env: a .env file holds secrets');
    await expect(preview.getByRole('button', { name: 'Save' })).toBeDisabled();
    await noScroll();
    await preview.getByRole('button', { name: 'Cancel' }).click();

    // Its page: SKILL.md rendered under its frontmatter, and its Source, comment and all; its link to another file
    // opens that file here; a script as text, its invisible character shown; a binary file by its size; v3's changes.
    await row.click();
    await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
    const shown = page.getByRole('region', { name: 'SKILL.md' });
    await expect(shown.getByRole('heading', { name: 'Style' })).toBeVisible();
    await expect(shown.locator('pre')).toContainText(`name: ${name}`);
    await expect(shown).not.toContainText('a comment');
    await shown.getByRole('button', { name: 'Source' }).click();
    await expect(shown.locator('pre')).toContainText('<!-- a comment -->');
    await shown.getByRole('button', { name: 'Source' }).click();
    const at = page.url();
    await shown.getByRole('link', { name: 'the terms' }).click();
    await expect(page.getByRole('region', { name: 'references/terms.txt' }).locator('pre')).toHaveText('shall\n');
    expect(page.url()).toBe(at);
    const open = async (path: string) => {
      if (label === 'phone') await page.getByLabel('File', { exact: true }).selectOption(path);
      else await page.getByRole('list', { name: 'Files' }).getByRole('button', { name: new RegExp(path) }).click();
    };
    await open('scripts/count.py');
    const code = page.getByRole('region', { name: 'scripts/count.py' }).locator('pre');
    await expect(code).toContainText('print(len(sys.argv))  # one\\u{200b}two');
    await expect(code.locator('.esc')).toHaveText('\\u{200b}');
    await open('assets/mark.bin');
    await expect(page.getByRole('region', { name: 'assets/mark.bin' })).toHaveText('binary, 4 bytes');
    await page.getByRole('button', { name: 'Changes' }).first().click(); // newest first: v3
    await expect(page.getByText('From v2: 3 added, 1 changed')).toBeVisible(); // v2 was the other tab's SKILL.md alone
    const changes = page.getByRole('list', { name: 'Changes in v3' });
    await changes.getByText('SKILL.md').click();
    await expect(changes.locator('pre')).toContainText('- Write plainly, elsewhere.');
    await expect(changes.locator('pre')).toContainText('+ Write plainly and briefly.');
    await noScroll();

    await page.getByRole('button', { name: 'Delete skill' }).click();
    await page.getByRole('button', { name: `Delete ${name}` }).click();
    await expect(page).toHaveURL(/#\/settings\/skills$/);
    await expect(page.getByRole('list', { name: 'Skills' }).getByRole('link', { name: new RegExp(name) })).toHaveCount(0);
  });
}

test('a folder: its .venv, caches and .DS_Store are left out before it’s sent', async ({ page }) => {
  const dir = join(mkdtempSync(join(tmpdir(), 'loam-skill-')), 'e2e-folder');
  const files: Record<string, string> = {
    'SKILL.md': skillMd('e2e-folder', 'Count words.'), 'scripts/count.py': 'print(1)\n', 'scripts/__pycache__/count.cpython-312.pyc': 'x',
    '.venv/bin/activate': '# venv\n', '.DS_Store': 'x',
  };
  for (const [path, content] of Object.entries(files)) {
    mkdirSync(dirname(join(dir, path)), { recursive: true });
    writeFileSync(join(dir, path), content);
  }
  // What the preview request carries: Playwright doesn't show a multipart body with files, so the page's fetch tells.
  await page.addInitScript(() => {
    const send = window.fetch;
    window.fetch = (input, init) => {
      if (init?.body instanceof FormData) Object.assign(window, { sent: { url: String(input), paths: init.body.get('paths'), files: init.body.getAll('file').length } });
      return send(input, init);
    };
  });
  await page.goto('/#/settings/skills');
  const request = page.waitForRequest((r) => r.url().includes('/ui/api/skills?preview=true'));
  await page.getByLabel('A skill’s folder').setInputFiles(dir);
  await request;
  const sent = await page.evaluate(() => (window as unknown as { sent: { url: string; paths: string; files: number } }).sent);
  expect(sent.url).toContain('preview=true');
  expect(JSON.parse(sent.paths)).toEqual(['e2e-folder/SKILL.md', 'e2e-folder/scripts/count.py']);
  expect(sent.files).toBe(2);
  const preview = page.getByRole('region', { name: 'e2e-folder' });
  await expect(preview).toContainText('A new skill, saved as v1');
  await expect(preview).toContainText('2 added');
  await expect(preview).toContainText(/Left out: .*\.venv\//);
  await expect(preview).toContainText('scripts/__pycache__/');
  writeFileSync(join(dir, 'scripts/count.py'), 'print(2)\n'); // changed after the preview: Save sends what it showed
  await preview.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status')).toContainText('Saved e2e-folder v1');
  expect(await savedText(page, 'e2e-folder', 'scripts/count.py')).toBe('print(1)\n');
});

test('a .zip changed on disk after its preview: Save sends the zip the preview showed', async ({ page }) => {
  const path = join(mkdtempSync(join(tmpdir(), 'loam-skill-')), 'skill.zip');
  writeFileSync(path, zip({ 'SKILL.md': skillMd('e2e-zip', 'As previewed.') }));
  await page.goto('/#/settings/skills');
  await page.getByLabel('A skill as a .zip').setInputFiles(path);
  const preview = page.getByRole('region', { name: 'e2e-zip' });
  await expect(preview).toContainText('A new skill, saved as v1');
  writeFileSync(path, zip({ 'SKILL.md': skillMd('e2e-zip', 'Changed unseen.'), 'more.md': 'x\n' }));
  await preview.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status')).toContainText('Saved e2e-zip v1');
  expect(await savedText(page, 'e2e-zip', 'SKILL.md')).toContain('As previewed.');
});

test('line endings changed to CRLF are said once; a long added file draws its first lines, quickly', async ({ page }) => {
  const headers = await writeHeaders(page);
  const lf = zip({ 'SKILL.md': skillMd('e2e-eol', 'Read the notes.'), 'notes.txt': 'one\ntwo\n' });
  const saved = await page.request.post('/ui/api/skills?base_version=0', { headers, multipart: { zip: upload(lf) } });
  expect(saved.status()).toBe(201);
  await page.goto('/#/settings/skills');
  const long = Array.from({ length: 135_000 }, (_, i) => String(i)).join('\n'); // under the diff's 1 MB
  await pick(page, zip({ 'SKILL.md': skillMd('e2e-eol', 'Read the notes.'), 'notes.txt': 'one\r\ntwo\r\n', 'long.txt': long }));
  const preview = page.getByRole('region', { name: 'e2e-eol' });
  const files = preview.getByRole('list', { name: 'Files that change' });
  await files.getByText('notes.txt').click();
  await expect(files.getByText('Line endings changed: LF → CRLF.')).toBeVisible();
  await expect(files.getByText('No line changed')).toHaveCount(0);
  const t = Date.now();
  await files.getByText('long.txt').click();
  await expect(files.locator('pre')).toContainText('+ 1999');
  await expect(files.getByText('… 133,000 more rows not shown: 133,000 added.')).toBeVisible();
  expect(Date.now() - t).toBeLessThan(3000);
  await preview.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status')).toContainText('Saved e2e-eol v2');
  await page.getByRole('list', { name: 'Skills' }).getByRole('link', { name: /e2e-eol/ }).click();
  await page.getByRole('list', { name: 'Files' }).getByRole('button', { name: /notes\.txt/ }).click();
  const shown = page.getByRole('region', { name: 'notes.txt' });
  await expect(shown).toContainText('CRLF line endings');
  await expect(shown.locator('pre')).not.toContainText('\\u{d}');
  const { id } = await saved.json();
  expect((await page.request.delete(`/ui/api/skills/${id}`, { headers })).status()).toBe(204);
});

test('a change past the first 2,000 rows: the note says what’s not shown, and Show all shows it', async ({ page }) => {
  const headers = await writeHeaders(page);
  const blank = (n: number) => Array(n).fill('');
  // too many blank lines to compare line by line, and lengths that differ: all removed, then all added; the injected
  // line is row 2,501
  const old = ['a', ...blank(1500), 'z'].join('\n');
  const now = ['A', ...blank(997), 'INJECTED', ...blank(503), 'Z'].join('\n');
  const saved = await page.request.post('/ui/api/skills?base_version=0', { headers, multipart: {
    zip: upload(zip({ 'SKILL.md': skillMd('e2e-rows', 'Read it.'), 'long.txt': old })) } });
  expect(saved.status()).toBe(201);
  await page.goto('/#/settings/skills');
  await pick(page, zip({ 'SKILL.md': skillMd('e2e-rows', 'Read it.'), 'long.txt': now }));
  const files = page.getByRole('region', { name: 'e2e-rows' }).getByRole('list', { name: 'Files that change' });
  await files.getByText('long.txt').click();
  await expect(files.getByText('Too long to compare line by line: lines 1–1502 (1–1503 in the new version) are shown as all removed')).toBeVisible();
  await expect(files.getByText('… 1,005 more rows not shown: 1,005 added.')).toBeVisible();
  await expect(files.locator('pre')).not.toContainText('INJECTED');
  await files.getByRole('button', { name: 'Show all 3,005 rows' }).click();
  await expect(files.locator('pre')).toContainText('+ INJECTED');
  await expect(files.getByText(/more rows not shown/)).toHaveCount(0);
  expect((await page.request.delete(`/ui/api/skills/${(await saved.json()).id}`, { headers })).status()).toBe(204);
});

/** The text of a file of a skill's v1, as loam stored it; then the skill is deleted. */
async function savedText(page: Page, name: string, path: string): Promise<string> {
  const made = (await (await page.request.get('/ui/api/skills')).json()).skills.find((s: { name: string }) => s.name === name);
  expect(made.version).toBe(1);
  const { text } = await (await page.request.get(`/ui/api/skills/${made.id}/versions/1/files/${path}`)).json();
  expect((await page.request.delete(`/ui/api/skills/${made.id}`, { headers: await writeHeaders(page) })).status()).toBe(204);
  return text;
}
