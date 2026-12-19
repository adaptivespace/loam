import { expect, freshCode, test } from './fixtures';
import { colophonRow, writeHeaders } from './helpers';

// the Knowledge page, reading your vaults. Two vaults on server.py's fake GitHub (tests/fake_vault.py, Personal's layout),
// one #personal and one #work; a curator agent writes a note so Changes has an agent's commit with its diff.
const URL = 'https://github.test/owner/personal.git';
// Each other way a note can draw an image the CSP refuses: srcset, <picture>, a video's poster and src, audio's,
// SVG's <image> (by href and xlink:href), <feImage> and a url() to another document, a cell's background, an image in a
// link, malformed tags, and (last: it takes the next block's tag) one left open.
const REFUSED = '\n<div>\n<img src="https://example.org/set.png" srcset="https://example.org/set.png 1x, https://example.org/set2.png 2x" alt="Set">\n'
  + '<picture><source srcset="https://example.org/p.webp"><img src="https://example.org/picture.png" alt="Picture"></picture>\n'
  + '<video poster="https://example.org/v.png" src="https://example.org/v.mp4" controls></video> <audio src="https://example.org/a.mp3" controls></audio>\n'
  + '<svg width="20" height="20"><image href="https://example.org/i.png" width="10" height="10"/><image xlink:href="https://example.org/x.png" width="10" height="10"/>'
  + '<filter id="f"><feImage href="https://example.org/f.png"/></filter><rect width="10" height="10" stroke="url(https://example.org/s.svg#a)" mask="image-set(\'https://example.org/m.png\' 1x)" fill="url(#f)"/></svg>\n'
  + '<a href="https://example.org/"><img src="https://example.org/inside.png" alt="Inside"></a>\n'
  + '<table><tr><td background="https://example.org/t.png">Cell</td></tr></table>\n'
  + '<img a"=1 src=https://example.org/quote.png alt=Quote> <img x<y src=https://example.org/less.png alt=Less>\n'
  + '<img src="Attachments/chart.png" alt="Raw chart">\n</div>\n\n<div>\n<img src="https://example.org/open.png" alt="Open"\n\nAfter the open tag.\n';
// A style attribute, which the CSP refuses (style-src-attr) as the browser parses it, before DOMPurify could drop it.
const STYLED = '\n<p style="color: red">Styled <span style="font-weight: bold">words</span></p>\n';

test('browse both vaults, read a note with its links, backlinks and images, see what changed, find a note anywhere', async ({ page, playwright, baseURL }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const vaults: number[] = [];
  let agent: number | undefined;
  try {
    for (const [name, tag] of [['Journal', 'personal'], ['Work', 'work']]) {
      const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
        kind: 'vault', name, permission: 'read_write', default_tags: [tag], interval_s: 300,
        config: { url: URL, hidden_paths: ['🏃🏽‍♀️ Personal/'] }, secret_refs: { token: 'TEST_VAULT_TOKEN' } } });
      expect(made.status()).toBe(201);
      vaults.push((await made.json()).id);
      expect((await page.request.post(`/ui/api/integrations/${vaults.at(-1)}/discover`, { headers })).status()).toBe(200);
      expect((await page.request.patch(`/ui/api/integrations/${vaults.at(-1)}`, { headers, data: { enabled: true } })).status()).toBe(200);
    }
    const [base] = vaults;
    await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.map((v: { note_count: number }) => v.note_count),
      { timeout: 15_000 }).toEqual([5, 5]);
    // A curator writes one note: an agent's commit, with its run-less token.
    agent = ((await (await page.request.post('/ui/api/agents', { headers, data: {
      name: 'e2e-curator', scopes: ['write'], vault_grants: [{ vault_id: base, level: 'write' }] } })).json()) as { id: number }).id;
    const { token } = await (await page.request.post(`/ui/api/agents/${agent}/tokens`, { headers })).json();
    const api = await playwright.request.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
    const curated = await api.put(`/api/v1/vaults/${base}/notes/${encodeURIComponent('📘 Knowledge/Concepts/Curated.md')}`,
      { headers: { Authorization: `Bearer ${token}` }, data: { body: '---\ntitle: Curated\ntype: Concepts\ntags: [a, a]\n---\nFiled from a daily note. See [[Resulting]] and [[Missing note]].\n\n## Notes\none\n## Notes\ntwo\n## 🧠\n## ✅\n\n<img src="x" onerror="window.__pwned = 1"><script>window.__pwned = 2</script>\n\n'
        + '<img src="https://example.org/w.png" alt="A web image"> ![Encoded](&#104;ttps://example.org/w.png) ![Titled](https://example.org/t.png "A title")'
        + ' [![Nested](https://example.org/nested.png)](https://example.org/outer) ![Backslashes](\\\\\\\\example.org/b.png)\n' + STYLED + REFUSED } });
    expect(curated.status()).toBe(201);
    await api.dispose();
    // Read as a vault loam only reads shows its notes: rendered (one it may write opens in the editor: editor.spec.ts).
    expect((await page.request.patch(`/ui/api/integrations/${base}`, { headers, data: { permission: 'read' } })).status()).toBe(200);

    await page.goto('/#/knowledge');
    const list = page.getByRole('complementary', { name: 'Notes' });
    await expect(list.getByRole('heading', { name: 'Notes', exact: true })).toBeVisible();
    await expect(list.getByRole('region', { name: 'Journal' })).toBeVisible();
    await expect(list.getByRole('region', { name: 'Work' })).toBeVisible();
    await list.getByRole('radio', { name: 'Work' }).click();
    await expect(list.getByRole('region', { name: 'Journal' })).toHaveCount(0); // the switch narrows
    await list.getByRole('radio', { name: 'Personal' }).click();
    await page.reload();
    await expect(page.getByRole('radio', { name: 'Personal' })).toHaveAttribute('aria-checked', 'true'); // and is remembered

    // The tree, with the hidden note yours and marked.
    await list.locator('summary .fname').getByText('🏃🏽‍♀️ Personal', { exact: true }).click();
    await expect(list.getByRole('link', { name: /diary.*hidden from agents/ })).toBeVisible();
    await list.locator('summary .fname').getByText('📘 Knowledge', { exact: true }).click();
    await list.getByText('Concepts', { exact: true }).click();
    await list.getByRole('link', { name: /^Resulting/ }).click();
    const note = page.getByRole('region', { name: 'Note' });
    await expect(note.getByRole('heading', { name: 'Resulting', level: 1 })).toBeVisible();
    // Its closing section and its frontmatter in the colophon after it (#118), not in the text.
    await expect(colophonRow(note, 'Tagged')).toHaveText('decisions, poker');
    await expect(colophonRow(note, 'Sources')).toHaveText('Thinking in Bets'); // no Source section: the frontmatter's
    await expect(colophonRow(note, 'Related')).toHaveText('Decision log');
    await expect(colophonRow(note, 'Kept in')).toHaveText('Journal · 📘 Knowledge/Concepts');
    await expect(note.locator('.body')).not.toContainText('Related to');
    await expect(note.locator('img.embed')).toHaveAttribute('src', `/ui/api/vaults/${base}/files/Attachments/chart.png`);
    await expect(note.getByText('[[Not a link]]')).toBeVisible(); // fenced code stays code
    const backlinks = colophonRow(note, 'Linked from').getByRole('list').filter({ has: page.getByRole('link', { name: 'Curated' }) });
    await expect(backlinks).toBeVisible();
    await note.getByRole('link', { name: 'Ana' }).click(); // a wikilink, by its alias
    await expect(note.getByRole('heading', { name: 'Ana Novak', level: 1 })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#\/knowledge$/);
    await expect(list.locator('a.item:focus')).toContainText('Ana Novak'); // back on the note you left
    await page.keyboard.press('ArrowUp');
    await expect(list.locator('a.item:focus')).toHaveCount(1); // the arrows move through the list
    await expect(list.locator('a.item:focus')).not.toContainText('Ana Novak');

    // Types, then what changed: the curator's commit, its diff.
    await list.getByRole('button', { name: 'Types' }).click();
    await list.getByText('Concepts', { exact: true }).click();
    await expect(list.getByRole('link', { name: /^Curated/ })).toBeVisible();
    await list.getByRole('link', { name: /^Curated/ }).click(); // an agent's note is someone else's text: sanitised
    await expect(note.getByRole('heading', { name: 'Curated', level: 1 })).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
    await expect(note.locator('[onerror], script')).toHaveCount(0);
    // Images the CSP would refuse, raw HTML's and one whose scheme is a character reference, are links (cspGuard).
    for (const name of ['A web image', 'Encoded']) await expect(note.getByRole('link', { name })).toHaveAttribute('href', 'https://example.org/w.png');
    // A Markdown image's link keeps its title and says where its Markdown is (lib/passage); one in a Markdown link is
    // that link's words, one link.
    const titled = note.getByRole('link', { name: 'Titled', exact: true });
    await expect(titled).toHaveAttribute('href', 'https://example.org/t.png');
    await expect(titled).toHaveAttribute('title', 'A title');
    await expect(titled).toHaveAttribute('data-src', /^\d+,\d+$/);
    await expect(note.getByRole('link', { name: 'Nested', exact: true })).toHaveAttribute('href', 'https://example.org/outer');
    await expect(note.locator('a[href="https://example.org/nested.png"]')).toHaveCount(0);
    // `\\host`, which marked writes `%5C%5Chost`, is another's address, as the renderer judged it before: a link, not a broken image.
    await expect(note.getByRole('link', { name: 'Backslashes', exact: true })).toHaveAttribute('href', '%5C%5Cexample.org/b.png');
    // So is every other way of drawing one, judged in the DOM: an <img> by its src, its srcset or <picture>'s left
    // out; a malformed tag, or one left open, as the browser reads it. Nothing else that would fetch is left; the raw
    // <img> of the vault is its file.
    for (const name of ['Set', 'Picture', 'Quote', 'Less', 'Open'])
      await expect(note.getByRole('link', { name, exact: true })).toHaveAttribute('href', `https://example.org/${name.toLowerCase()}.png`);
    await expect(note.locator('[srcset], [poster], [background], video[src], audio[src], svg [*|href], svg [stroke], svg [mask]')).toHaveCount(0);
    await expect(note.locator('svg [fill]')).toHaveCount(1); // a url() to the note's own #id stays
    await expect(note.getByRole('link', { name: 'Inside', exact: true })).toHaveAttribute('href', 'https://example.org/'); // an image in a link: its words there
    await expect(note.getByText('Cell', { exact: true })).toBeVisible();
    await expect(note.getByText('Styled words', { exact: true })).toBeVisible(); // its style left out before it's parsed (cspGuard)
    await expect(note.getByRole('img', { name: 'Raw chart' })).toHaveAttribute('src', `/ui/api/vaults/${base}/files/Attachments/chart.png`);
    await expect(note.locator('.wikilink.missing')).toHaveText('Missing note (no note yet)'); // a link to nothing: muted, and said
    await expect(note.locator('h2#h-notes-2')).toHaveText('Notes'); // a heading twice, and emoji ones: each its own id, no crash
    await expect(note.locator('.outline a')).toHaveCount(4);
    await list.getByRole('button', { name: 'Changes' }).click();
    const change = list.locator('ol.changes > li').first();
    await expect(change).toContainText('e2e-curator');
    await change.getByRole('link', { name: '📘 Knowledge/Concepts/Curated.md' }).click();
    await expect(note.locator('pre.diff .add').first()).toContainText('+---');
    await expect(note.locator('pre.diff')).toContainText('+Filed from a daily note');

    // A search in the list, and the palette from anywhere.
    await list.getByLabel('Find in notes').fill('outcome');
    await expect(list.getByRole('link', { name: /^Resulting/ })).toBeVisible();
    await page.goto('/#/');
    await page.keyboard.press('Control+k');
    await page.getByRole('combobox', { name: 'Search' }).fill('Decision log');
    await expect(page.getByRole('group', { name: 'Notes' })).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('region', { name: 'Note' }).getByRole('heading', { name: 'Decision log', level: 1 })).toBeVisible();

    // A phone: the note beside the list's strip (docs/UI.md rule 9), which widens into the list; no sideways scroll.
    await page.setViewportSize({ width: 390, height: 844 });
    const strip = list.getByRole('button', { name: /^Notes: show the list/ });
    await expect(strip).toBeVisible();
    await expect(page.getByRole('link', { name: '‹ Notes' })).toHaveCount(0); // the strip is the way back, no back link
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await strip.click();
    await expect(list.getByLabel('Find in notes')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    if (vaults[0]) await page.request.patch(`/ui/api/integrations/${vaults[0]}`, { headers, data: { permission: 'read_write' } });
    if (vaults[0]) await page.request.delete(`/ui/api/vaults/${vaults[0]}/notes/${encodeURIComponent('📘 Knowledge/Concepts/Curated.md')}`, { headers });
    if (agent) expect.soft((await page.request.delete(`/ui/api/agents/${agent}`, { headers })).ok()).toBe(true);
    for (const v of vaults) expect.soft((await page.request.delete(`/ui/api/integrations/${v}`, { headers })).ok()).toBe(true);
  }
});

// The owner's meetings (`Transcripts/YYYY-MM-DD <title>.md`, `type: meeting`, `# <title>` first), on the editor's vault
// (Editor.git), so Journal stays as the test above expects it: the typed lists by title either way round, the tree's own
// A→Z or Z→A (newest date first), and the outline: its H1s listed but not the title's repeat, each one a jump
// to its heading, folded away and back, remembered, in edit and read mode.
const EDITOR = 'https://github.test/owner/editor.git';
const STANDUP = 'Transcripts/2026-10-27 Standup.md';
const MEETINGS = {
  'Transcripts/2026-09-10 Kickoff.md': '---\ntype: meeting\n---\n# Kickoff\n\n## Summary\nWe began.\n',
  [STANDUP]: `---\ntype: meeting\n---\n# Standup\n\n# Monday\n## Calls\nAna.\n#### Detail\n${'More.\n\n'.repeat(80)}# Tuesday\nQuiet.\n`,
};

test('sort a list either way, the tree its own way, and an outline with H1 sections that folds away', async ({ page }) => {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;
  let vault: number | undefined;
  try {
    const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
      kind: 'vault', name: 'Editor', permission: 'read_write', default_tags: ['personal'], interval_s: 3600,
      config: { url: EDITOR }, secret_refs: { token: 'TEST_EDITOR_VAULT_TOKEN' } } });
    expect(made.status()).toBe(201);
    vault = (await made.json()).id as number;
    expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
    await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
      { timeout: 15_000 }).toBeGreaterThanOrEqual(5);
    for (const [path, body] of Object.entries(MEETINGS)) expect((await page.request.put(at(vault, path), { headers, data: { body } })).status()).toBe(201);

    // Types, Meeting, by title: A→Z, then turned round from the keyboard, and so after a reload.
    await page.goto('/#/knowledge');
    const list = page.getByRole('complementary', { name: 'Notes' });
    const meetings = list.locator('details.type').filter({ hasText: 'Meeting' }).locator('a.item .t');
    const openMeetings = async () => {
      await list.getByRole('button', { name: 'Types' }).click();
      await list.locator('details.type summary').filter({ hasText: 'Meeting' }).click();
    };
    await openMeetings();
    await expect(list.getByRole('button', { name: 'Newest first, reverse' })).toBeVisible(); // last changed, as before
    await list.getByLabel('Sort').selectOption('title');
    await expect(meetings).toHaveText(['2026-09-10 Kickoff', '2026-10-27 Standup']);
    await list.getByRole('button', { name: 'A→Z, reverse' }).focus();
    await page.keyboard.press('Enter');
    await expect(meetings).toHaveText(['2026-10-27 Standup', '2026-09-10 Kickoff']);
    await page.reload();
    await openMeetings();
    await expect(list.getByLabel('Sort')).toHaveValue('title');
    await expect(list.getByRole('button', { name: 'Z→A, reverse' })).toBeVisible();
    await expect(meetings).toHaveText(['2026-10-27 Standup', '2026-09-10 Kickoff']);

    // The tree has its own: A→Z by name, whatever the lists are, then Z→A (newest date first), kept; the folders stay A→Z.
    const files = list.locator('li.folder').filter({ hasText: 'Transcripts' }).locator('a.item .t');
    const folders = list.locator('.tree > li.folder > details > summary .fname');
    const FOLDERS = ['🏃🏽‍♀️ Personal', '📘 Knowledge', 'People', 'Transcripts'];
    await list.getByRole('button', { name: 'Notes', exact: true }).click();
    await list.getByText('Transcripts', { exact: true }).click();
    await expect(list.getByLabel('Sort')).toHaveCount(0); // only its direction
    await expect(files).toHaveText(['2026-09-10 Kickoff', '2026-10-27 Standup']);
    await list.getByRole('button', { name: 'A→Z, reverse' }).click();
    await expect(files).toHaveText(['2026-10-27 Standup', '2026-09-10 Kickoff']);
    await expect(folders).toHaveText(FOLDERS);
    await page.reload();
    await list.getByText('Transcripts', { exact: true }).click();
    await expect(files).toHaveText(['2026-10-27 Standup', '2026-09-10 Kickoff']);
    await expect(folders).toHaveText(FOLDERS);

    // The rows on a 360 px phone, the tree's and the lists' (its longest): on one line, nothing sideways.
    await page.setViewportSize({ width: 360, height: 740 });
    const fits = async () => {
      expect((await list.locator('.sort').boundingBox())!.height).toBeLessThanOrEqual(32);
      // ListPane's scroller, not its aside (which clips, so it never overflows)
      expect(await list.locator('.content').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    };
    await fits();
    await list.getByRole('button', { name: 'Types' }).click();
    await list.getByLabel('Sort').selectOption('updated'); // another sort runs its own way first
    await list.getByRole('button', { name: 'Newest first, reverse' }).click();
    await expect(list.getByRole('button', { name: 'Oldest first, reverse' })).toBeVisible();
    await fits();
    await list.getByRole('button', { name: 'Notes', exact: true }).click();
    await list.getByRole('button', { name: 'Z→A, reverse' }).click(); // A→Z again, for the note below
    await page.setViewportSize({ width: 1440, height: 900 });

    // The Standup in edit mode (loam writes here): its H1 sections in the outline, H2s under them, not its title nor an
    // H4; Tuesday's link brings its heading into view. A save doesn't move it in the tree.
    await expect(files).toHaveText(['2026-09-10 Kickoff', '2026-10-27 Standup']);
    await files.filter({ hasText: 'Standup' }).click();
    const note = page.getByRole('region', { name: 'Note' });
    const outline = note.getByRole('navigation', { name: 'Outline' });
    const fold = outline.getByRole('button', { name: 'Outline' });
    const editor = note.getByRole('textbox', { name: 'The note' });
    await expect(editor).toBeVisible();
    await expect(outline.getByRole('link')).toHaveText(['Monday', 'Calls', 'Tuesday']);
    await expect(outline.locator('li.d1')).toHaveText('Calls');
    const tuesday = editor.locator('.cm-line').filter({ hasText: 'Tuesday' });
    await expect(tuesday).not.toBeInViewport();
    await outline.getByRole('link', { name: 'Tuesday' }).click();
    await expect(page).toHaveURL(/\?h=h-tuesday$/);
    await expect(tuesday).toBeInViewport();
    await editor.locator('.cm-line').filter({ hasText: 'Quiet.' }).click();
    await page.keyboard.press('End');
    await page.keyboard.type(' Still.');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(note.getByRole('status')).toHaveText('Saved · Synced');
    await expect(files).toHaveText(['2026-09-10 Kickoff', '2026-10-27 Standup']); // by name: the saved one stays put

    // Folded: its button alone, kept through a reload.
    await expect(fold).toHaveAttribute('aria-expanded', 'true');
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(outline.getByRole('link')).toHaveCount(0);
    expect((await outline.boundingBox())!.width).toBeLessThan(40);
    await page.reload();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await expect(outline.getByRole('link')).toHaveCount(0);

    // Read mode: the same outline, folded as you left it; unfolded, Tuesday's link brings its heading into view.
    expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read' } })).status()).toBe(200);
    await page.goto(`/#/knowledge/${vault}/n/${encodeURIComponent(STANDUP)}`);
    await page.reload();
    const heading = note.locator('.body h1#h-tuesday');
    await expect(note.locator('.body h1#h-monday')).toBeVisible();
    await expect(heading).not.toBeInViewport();
    await expect(fold).toHaveAttribute('aria-expanded', 'false');
    await fold.click();
    await expect(fold).toHaveAttribute('aria-expanded', 'true');
    await expect(outline.getByRole('link')).toHaveText(['Monday', 'Calls', 'Tuesday']);
    await outline.getByRole('link', { name: 'Tuesday' }).click();
    await expect(heading).toBeInViewport();
  } finally {
    if (vault) {
      await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { permission: 'read_write' } });
      for (const path of Object.keys(MEETINGS)) await page.request.delete(at(vault, path), { headers });
      expect.soft((await page.request.delete(`/ui/api/integrations/${vault}`, { headers })).ok()).toBe(true);
    }
  }
});
