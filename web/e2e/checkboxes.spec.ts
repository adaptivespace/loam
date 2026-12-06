import { expect, freshCode, test } from './fixtures';
import { writeHeaders } from './helpers';

// Obsidian's alternate checkboxes, as the Things theme draws them (lib/tasks): a daily note's boxes in the reading view
// and in the editor's live preview. A vault of its own on server.py's fake GitHub (Boxes.git, Personal's layout), so the
// vaults the other specs read and write stay as they expect them.
const URL = 'https://github.test/owner/boxes.git';
const DAILY = 'Daily/2026-10-26.md';
const BODY = `# Monday

- [ ] write the report
- [x] call the bank
- [>] review with Ana, moved to Tuesday
- [-] the offsite, dropped
- [!] pay the invoice
- [?] ask Ben about the budget
- [*] the quarter's numbers
- [I] a guide to the new planner
- [/] the slides, half done

1. [>] first, numbered
2. [ ] second, numbered

\`\`\`
- [>] in code, as it is
\`\`\`
`;
const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;

test('a daily note’s alternate checkboxes, drawn in reading and in the editor’s live preview', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Boxes', permission: 'read', default_tags: ['personal'], interval_s: 3600,
    config: { url: URL, hidden_paths: ['🏃🏽‍♀️ Personal/'] }, secret_refs: { token: 'TEST_BOXES_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  try {
    expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true, permission: 'read_write' } })).status()).toBe(200);
    await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
      { timeout: 15_000 }).toBeGreaterThanOrEqual(5);
    expect((await page.request.put(at(vault, DAILY), { headers, data: { body: BODY } })).status()).toBe(201);
    // Read as a vault loam only reads: the reading view.
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read' } })).status()).toBe(200);

    await page.goto(`/#/knowledge/${vault}/n/${encodeURIComponent(DAILY)}`);
    const note = page.getByRole('region', { name: 'Note' });
    await expect(note.getByRole('heading', { name: 'Monday' })).toBeVisible();
    for (const name of ['To do', 'Done', 'Forwarded', 'Cancelled', 'Important', 'Question', 'Star', 'Idea', 'Half done']) {
      await expect(note.getByRole('img', { name, exact: true }).first()).toBeVisible();
    }
    await expect(note.locator('li', { hasText: '[>]' })).toHaveCount(0); // drawn, but in code it stays
    await expect(note.getByText('review with Ana, moved to Tuesday')).toBeVisible();
    // Drawn as the theme has them: an icon masked in its colour, a badge with its glyph, the cancelled line struck through.
    const style = (name: string, prop: string, pseudo?: string) =>
      note.getByRole('img', { name }).first().evaluate((el, [p, ps]) => getComputedStyle(el, ps ?? null).getPropertyValue(p), [prop, pseudo] as const);
    expect(await style('Forwarded', 'mask-image')).toContain('data:image/svg+xml');
    expect(await style('Question', 'background-image')).toContain('data:image/svg+xml');
    expect(await note.locator('li.task[data-task="-"]').evaluate((el) => getComputedStyle(el).textDecorationLine)).toBe('line-through');
    expect(await style('Important', 'background-color')).not.toBe(await style('Star', 'background-color'));
    // A badge sits on the line as an icon does: each box's middle within a pixel of its line's text.
    const centred = (scope: typeof note) => scope.getByRole('img').evaluateAll((boxes) => boxes.map((box) => {
      const b = box.getBoundingClientRect(), range = document.createRange(), text = box.parentElement!;
      range.selectNodeContents(text);
      const line = [...range.getClientRects()].find((r) => r.width > 0 && r.left > b.right - 1 && Math.abs(r.top - b.top) < 20)!;
      return Math.abs((b.top + b.bottom) / 2 - (line.top + line.bottom) / 2);
    }));
    for (const off of await centred(note)) expect(off).toBeLessThan(2.5);
    const badge = await note.getByRole('img', { name: 'Question' }).boundingBox(), star = await note.getByRole('img', { name: 'Star' }).first().boundingBox();
    expect(Math.abs(badge!.height - star!.height)).toBeLessThan(0.5);
    // A numbered list keeps its numbers; code stays code.
    expect(await note.locator('ol > li.task').first().evaluate((el) => getComputedStyle(el).listStyleType)).toBe('decimal');
    await expect(note.locator('pre')).toContainText('- [>] in code, as it is');

    // The editor, a vault loam may write: the same boxes in the live preview, the text where the cursor is.
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read_write' } })).status()).toBe(200);
    await page.reload();
    const editor = note.getByRole('textbox', { name: 'The note' });
    await expect(editor).toBeVisible();
    await expect(editor.getByRole('img', { name: 'Important' })).toBeVisible();
    await expect(editor.locator('.cm-task-line[data-task="-"]')).toHaveCSS('text-decoration-line', 'line-through');
    await expect(editor.locator('.cm-atomic-task-checkbox')).toHaveCount(3); // [ ], [x] and the numbered [ ]: atomic-editor's own, to click
    await expect(editor.getByText('[>]', { exact: true })).toHaveCount(0);
    await expect(editor.getByText('- [>] in code, as it is')).toBeVisible(); // code isn't drawn as boxes
    await expect(editor.getByRole('img', { name: 'Forwarded' })).toHaveCount(2); // the bulleted one and the numbered one
    await expect(editor.getByText('first, numbered')).toBeVisible();
    await editor.getByRole('img', { name: 'Forwarded' }).first().click();
    await expect(editor.getByText('[>] review with Ana')).toBeVisible(); // the text, to change the character
    await expect(editor.getByRole('img', { name: 'Forwarded' })).toHaveCount(1);
    await editor.getByText('pay the invoice').click();
    await expect(editor.getByRole('img', { name: 'Forwarded' })).toHaveCount(2);
  } finally {
    const now = await page.request.get(at(vault, DAILY));
    if (now.ok()) await page.request.delete(`${at(vault, DAILY)}?etag=${(await now.json()).etag}`, { headers });
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});
