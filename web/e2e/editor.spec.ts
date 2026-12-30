import type { Locator, Page } from '@playwright/test';
import { expect, freshCode, test } from './fixtures';
import { noteAction as act, writeHeaders } from './helpers';

// editing your vaults' notes in place. A vault of its own on server.py's fake GitHub (Editor.git, Personal's layout),
// so the vault the other specs read stays as they expect it. Each test connects it and leaves nothing connected.
const URL = 'https://github.test/owner/editor.git';
const RESULTING = '📘 Knowledge/Concepts/Resulting.md';
const DECISIONS = '📘 Knowledge/Mental Models/Decision log.md';
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

const at = (vault: number, path: string) => `/ui/api/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;
const href = (vault: number, path: string) => `/#/knowledge/${vault}/n/${encodeURIComponent(path)}`;

type Note = { body: string; etag: string; conflict: boolean; links: { target: string; path: string | null }[]; backlinks: { path: string }[] };

async function connect(page: Page): Promise<{ vault: number; headers: Record<string, string> }> {
  await page.goto('/');
  const headers = await writeHeaders(page);
  const made = await page.request.post('/ui/api/integrations', { headers, data: { code: await freshCode(),
    kind: 'vault', name: 'Editor', permission: 'read_write', default_tags: ['personal'], interval_s: 3600,
    config: { url: URL, hidden_paths: ['🏃🏽‍♀️ Personal/'], append_only_paths: ['📘 Knowledge/log.md'] }, secret_refs: { token: 'TEST_EDITOR_VAULT_TOKEN' } } });
  expect(made.status()).toBe(201);
  const vault = (await made.json()).id as number;
  expect((await page.request.post(`/ui/api/integrations/${vault}/discover`, { headers })).status()).toBe(200);
  expect((await page.request.patch(`/ui/api/integrations/${vault}`, { headers, data: { enabled: true } })).status()).toBe(200);
  await expect.poll(async () => (await (await page.request.get('/ui/api/vaults')).json()).vaults.find((v: { id: number }) => v.id === vault)?.note_count,
    { timeout: 15_000 }).toBeGreaterThanOrEqual(5);
  return { vault, headers };
}

const read = async (page: Page, vault: number, path: string): Promise<Note> => (await page.request.get(at(vault, path))).json();

/** The caret at the end of the note's first paragraph: on the blank line after it, then back (End is its row's, wrapped). */
async function atParagraphEnd(page: Page, editor: Locator) {
  await editor.locator('.cm-line').nth(1).click();
  await page.keyboard.press('ArrowLeft');
}

/** The note as it is, put back: the Editor vault stays as the next test expects it. */
async function restore(page: Page, vault: number, path: string, body: string, headers: Record<string, string>) {
  const now = await page.request.get(at(vault, path));
  if (now.ok() && (await now.json()).body !== body) await page.request.put(at(vault, path), { headers, data: { body, etag: (await now.json()).etag } });
}

test('edit a note in place: one commit per pause with only your change, links completed, raw Markdown, a draft kept through a reload and offline', async ({ page }) => {
  // Paused: timers run only in runFor. A running clock can set itself back after a runFor (Playwright 1.56: its own
  // real-time step ends after the runFor and restores where it began), and a pause or an Undo then never runs out
  // (as details-drafts.spec.ts).
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1_000);
  const { vault, headers } = await connect(page);
  const before = await read(page, vault, RESULTING);
  const changes = async () => (await (await page.request.get(`/ui/api/vaults/${vault}/changes?limit=5`)).json()).changes as { sha: string; author: string; paths: string[] }[];
  const newest = (await changes())[0].sha; // a run before may have left loam's own commit on top (its restore): not this one's
  try {
    await page.goto(href(vault, RESULTING));
    const pane = page.getByRole('region', { name: 'Note' });
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await expect(editor).toBeVisible();
    await expect(pane.getByRole('heading', { name: 'Resulting', level: 1 })).toBeVisible();
    await expect(editor).not.toContainText('title: Resulting'); // the frontmatter stays out of the text
    await expect(pane.locator('.cm-loam-embed img')).toHaveAttribute('src', `/ui/api/vaults/${vault}/files/Attachments/chart.png`);

    // One paragraph edited in two bursts, then a pause: one commit, whose diff is that paragraph alone.
    await editor.locator('.cm-line').nth(1).click(); // the blank line after it, then back: the paragraph's end (End is its row's, wrapped)
    await page.keyboard.press('ArrowLeft');
    await page.keyboard.type(' Luck plays its part.');
    await expect(pane.getByRole('status')).toHaveText('Edited');
    await page.clock.runFor(10_000);
    await page.keyboard.type(' Twice.');
    await page.clock.runFor(29_000);
    expect((await read(page, vault, RESULTING)).body).toBe(before.body); // not yet: 30 s after the last keystroke
    await page.clock.runFor(2_000);
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    const edited = before.body.replace('[[Decision log#Why]].\n', '[[Decision log#Why]]. Luck plays its part. Twice.\n');
    expect(edited).not.toBe(before.body);
    expect((await read(page, vault, RESULTING)).body).toBe(edited);
    const [commit, previous] = await changes();
    expect(commit.author).toBe('loam (me)');
    expect(commit.paths).toEqual([RESULTING]);
    expect(previous.sha).toBe(newest); // one commit for the pause, not one per keystroke
    const diff = (await (await page.request.get(`/ui/api/vaults/${vault}/changes/${commit.sha}/diff?path=${encodeURIComponent(RESULTING)}`)).json()).diff as string;
    expect(diff.split('\n').filter((l) => /^[-+](?![-+])/.test(l))).toEqual([
      '-Judging a decision by its outcome. See [[Decision log]] and [[People/Ana Novak|Ana]], [[Decision log#Why]].',
      '+Judging a decision by its outcome. See [[Decision log]] and [[People/Ana Novak|Ana]], [[Decision log#Why]]. Luck plays its part. Twice.',
    ]);

    // `[[Dec` offers Decision log; chosen, it's a link, and Resulting is among its backlinks once committed.
    await page.keyboard.type(' See [[Dec');
    const offered = page.getByRole('option', { name: /Decision log/ }).first();
    await expect(async () => { // CodeMirror offers completions after a delay, and places them in an animation frame: both on the clock
      await page.clock.runFor(100);
      // In the viewport, not just visible: drawn but not yet placed, it's off screen, and with the clock paused the
      // click would wait for a frame that never comes (a busy machine drew it between two runFor).
      await expect(offered).toBeInViewport({ timeout: 100 });
    }).toPass();
    await offered.click();
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    expect((await read(page, vault, RESULTING)).body).toContain('Twice. See [[Decision log]]\n');
    expect((await read(page, vault, DECISIONS)).backlinks.map((b) => b.path)).toContain(RESULTING);

    // ⌘E: the whole file, frontmatter and all, every character; and back.
    await page.keyboard.press('ControlOrMeta+e');
    const raw = pane.getByRole('textbox', { name: 'The note’s Markdown' });
    await expect(raw).toContainText('title: Resulting');
    await expect(raw).toContainText('![[chart.png]]');
    await page.keyboard.press('ControlOrMeta+e');
    await expect(editor).toBeVisible();

    // ⌘K in the editor is a link, not the app's search.
    await atParagraphEnd(page, editor);
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type('https://example.org');
    await expect(page.getByRole('dialog')).toHaveCount(0);

    // A draft outlives a reload: typed, not yet committed, then the page reloaded.
    await atParagraphEnd(page, editor);
    await page.keyboard.type(' (draft)');
    await page.clock.runFor(1_000); // the draft is kept a moment after the keystroke
    // The reload's pagehide commits what's pending (lib/notesave). That save is held back here, then landed once the
    // reloaded page has read the note and taken up the draft, as it can land in a race. It's in the draft as the
    // save on its way; the next commit (offline first, then back) meets it in loam as your own, not as a change made
    // elsewhere. Landed from the draft, not from the request: the browser drops a reload's request now and then
    // before a route sees it. The route stays, its hold lifted: unrouting while the reloaded page boots left one of its
    // first requests (any, not only a note's) unanswered, now and then, and the page blank.
    let hold = true;
    await page.route('**/ui/api/vaults/*/notes/**', (route) => (hold && route.request().method() === 'PUT' ? route.abort() : route.continue()));
    await page.reload();
    hold = false;
    await expect(pane.getByRole('textbox', { name: 'The note' })).toContainText('(draft)');
    await expect(pane.getByRole('status')).toHaveText('Edited');
    const draft = await page.evaluate((key) => new Promise<{ text: string; etag: string; pending: string[] }>((resolve, reject) => {
      const failed = (why: unknown) => reject(new Error(`the draft of ${key} couldn't be read from IndexedDB: ${why}`));
      const open = indexedDB.open('titan-drafts');
      open.onerror = () => failed(open.error);
      open.onsuccess = () => {
        try {
          const req = open.result.transaction('drafts').objectStore('drafts').get(key);
          req.onsuccess = () => (req.result ? resolve(req.result) : failed('there is none'));
          req.onerror = () => failed(req.error);
        } catch (err) {
          failed(err); // no `drafts` store: loam never opened its drafts here
        }
      };
    }), `${vault}:${RESULTING}`);
    expect(draft.pending).toEqual([draft.text]);
    expect((await page.request.put(at(vault, RESULTING), { headers, data: { body: draft.text, etag: draft.etag } })).status()).toBe(200);

    // Offline: kept here; back online, committed.
    await page.context().setOffline(true);
    await atParagraphEnd(page, pane.getByRole('textbox', { name: 'The note' }));
    await page.keyboard.type('!');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Offline, kept here');
    await page.context().setOffline(false);
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    expect((await read(page, vault, RESULTING)).body).toContain('Twice. See [[Decision log]][](https://example.org) (draft)!\n');
    expect((await read(page, vault, RESULTING)).body).toMatch(/```\n### Related to\n- \[\[Decision log\]\]\n$/); // its closing section, as it was

    // Deleted while an edit couldn't be saved, then undone: the edit is still there.
    await page.context().setOffline(true);
    await atParagraphEnd(page, pane.getByRole('textbox', { name: 'The note' }));
    await page.keyboard.type(' OFFLINE-EDIT');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Offline, kept here');
    await act(pane, 'Delete');
    await expect(page).toHaveURL(/#\/knowledge$/);
    await page.context().setOffline(false);
    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(pane.getByRole('textbox', { name: 'The note' })).toContainText('OFFLINE-EDIT');
    await expect(pane.getByRole('status')).toHaveText('Edited');
    expect((await page.request.get(at(vault, RESULTING))).status()).toBe(200); // never deleted
  } finally {
    await page.context().setOffline(false);
    await restore(page, vault, RESULTING, before.body, headers);
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('Obsidian’s own syntax goes through an edit untouched, and the phone has a toolbar for what its keyboard lacks', async ({ page }) => {
  const { vault, headers } = await connect(page);
  const path = `📘 Knowledge/Concepts/Syntax ${Date.now()}.md`;
  const body = '---\ntitle: Syntax\ntags: [a]\n---\n\nFirst line.\n\n> [!note] A callout\n> with two lines\n\n%% a comment %%\n\nA block. ^block-1\n\n'
    + '- one\n  - nested *two*\n    1. three\n\n| a | b |\n|---|:-:|\n| 1 | 2 |\n\n```dataview\nLIST FROM "x"\n```\n\n<!-- html comment -->\n* star list\n+ plus list\n\nSetext\n===\n';
  expect((await page.request.put(at(vault, path), { headers, data: { body } })).status()).toBe(201);
  try {
    await page.goto(href(vault, path));
    const pane = page.getByRole('region', { name: 'Note' });
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await editor.getByText('First line.').click();
    await page.keyboard.press('End');
    await page.keyboard.type(' More.');
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    expect((await read(page, vault, path)).body).toBe(body.replace('First line.', 'First line. More.'));

    await page.setViewportSize({ width: 390, height: 844 });
    const tools = pane.getByRole('toolbar', { name: 'Formatting' });
    await expect(tools).toBeVisible();
    await editor.getByText('First line.').click();
    await page.keyboard.press('End');
    await page.keyboard.type(' ');
    await tools.getByRole('button', { name: 'Bold' }).click();
    await page.keyboard.type('bold');
    await tools.getByRole('button', { name: 'Heading' }).click();
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    expect((await read(page, vault, path)).body).toContain('\n## First line. More. **bold**\n');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    const now = await page.request.get(at(vault, path));
    if (now.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await now.json()).etag}`, { headers });
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('make a note, paste an image into it, rename and move it with its links, delete it with ten seconds to undo, and add to log.md', async ({ page }) => {
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1_000); // timers run only in runFor (see the first test)
  const { vault, headers } = await connect(page);
  const title = `Pre-mortem ${Date.now()}`;
  let path = `📘 Knowledge/Concepts/${title}.md`;
  const log = await read(page, vault, '📘 Knowledge/log.md');
  try {
    await page.goto('/#/knowledge');
    // New note is the action overlay's + (docs/UI.md rule 16), not a button in the list.
    await page.getByRole('group', { name: 'Quick actions' }).getByRole('button', { name: 'New note' }).click();
    const form = page.getByRole('dialog', { name: 'New note' });
    await form.getByLabel('Type').selectOption({ label: 'Concepts' }); // the folder its notes are in follows
    await form.getByLabel('Title').fill(title);
    await expect(form.getByText(path)).toBeVisible();
    await form.getByRole('button', { name: 'Create' }).click();
    const pane = page.getByRole('region', { name: 'Note' });
    await expect(pane.getByRole('heading', { name: title, level: 1 })).toBeVisible();
    const made = await read(page, vault, path);
    expect(made.body).toMatch(new RegExp(`^---\\ntitle: ${title}\\ntype: concept\\ncreated: \\d{4}-\\d\\d-\\d\\d\\nupdated: \\d{4}-\\d\\d-\\d\\d\\ntags: \\[personal\\]\\n---\\n$`));

    // An image pasted: in the vault's Attachments/, embedded by its name, shown in place.
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await editor.click();
    await page.keyboard.type('Before the decision. Link [[Resulting]].\n');
    await editor.evaluate((el, png) => {
      const data = new DataTransfer();
      data.items.add(new File([Uint8Array.from(atob(png), (c) => c.charCodeAt(0))], 'shot.png', { type: 'image/png' }));
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
    }, PNG);
    await expect(editor).toContainText(/Pasted image \d{14}\.png/); // its text while the cursor is on its line
    await page.keyboard.press('ArrowUp');
    await expect(pane.locator('.cm-loam-embed img')).toHaveAttribute('src', /\/files\/Attachments\/Pasted%20image%20\d{14}\.png$/);
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    expect((await read(page, vault, path)).body).toMatch(/Link \[\[Resulting\]\]\.\n!\[\[Pasted image \d{14}\.png\]\]/);

    // Renamed and moved: every link to it follows, in the same commit.
    await page.request.put(at(vault, DECISIONS), { headers, data: { body: `${(await read(page, vault, DECISIONS)).body}See [[${title}]].\n`, etag: (await read(page, vault, DECISIONS)).etag } });
    await act(pane, 'Rename or move');
    const move = page.getByRole('dialog', { name: 'Rename or move' });
    await move.getByLabel('Title').fill(`${title} moved`);
    await move.getByLabel('Folder').selectOption('📘 Knowledge/Mental Models');
    await move.getByRole('button', { name: 'Rename' }).click();
    path = `📘 Knowledge/Mental Models/${title} moved.md`;
    await expect(page).toHaveURL(new RegExp(encodeURIComponent(`${title} moved.md`).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    expect((await read(page, vault, DECISIONS)).body).toContain(`See [[${title} moved]].`);

    // Deleted: gone from the list at once; Undo brings it back; deleted again, it's gone from GitHub after ten seconds.
    await act(pane, 'Delete');
    await expect(page).toHaveURL(/#\/knowledge$/);
    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(pane.getByRole('heading', { name: title, level: 1 })).toBeVisible();
    await act(pane, 'Delete');
    await page.clock.runFor(5_000);
    expect((await page.request.get(at(vault, path))).status()).toBe(200); // still there: Undo has time yet
    await page.clock.runFor(6_000);
    await expect.poll(async () => (await page.request.get(at(vault, path))).status()).toBe(404);

    // log.md takes additions at its end only.
    await page.goto(href(vault, '📘 Knowledge/log.md'));
    await expect(pane.getByRole('textbox', { name: 'The note' })).toHaveCount(0);
    const entry = `[2026-10-26] e2e | an addition ${Date.now()}`; // its own: nothing takes back what an earlier run added
    await pane.getByLabel('This note takes additions at its end only').fill(`## ${entry}`);
    await pane.getByRole('button', { name: 'Add to the end' }).click();
    await expect(pane.getByRole('heading', { name: entry })).toBeVisible();
    const added = (await read(page, vault, '📘 Knowledge/log.md')).body;
    expect(added.slice(0, log.body.length)).toBe(log.body);
    expect(added.slice(log.body.length).trim()).toBe(`## ${entry}`);
  } finally {
    const left = await page.request.get(at(vault, path));
    if (left.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await left.json()).etag}`, { headers });
    const decisions = await read(page, vault, DECISIONS);
    await restore(page, vault, DECISIONS, decisions.body.replace(/See \[\[Pre-mortem \d+( moved)?\]\]\.\n/, ''), headers);
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('a note renamed by typing over its title: Esc puts it back, a refusal keeps what you typed, Enter or another note renames it, its title and every link to it follow', async ({ page }) => {
  const { vault, headers } = await connect(page);
  const stamp = Date.now();
  const dir = '📘 Knowledge/Concepts';
  const name = (title: string) => `${dir}/${title} ${stamp}.md`;
  const links = (t: string) => `See [[${t} ${stamp}]], [[${t} ${stamp}|the alias]] and [[${t} ${stamp}#Heading]].\n`;
  const made = ['Old', 'Taken', 'Linker', 'New', 'Newer', 'Newest', 'Last'].map(name); // whatever's left of them, deleted at the end
  const put = async (path: string, body: string) => expect((await page.request.put(at(vault, path), { headers, data: { body } })).status()).toBe(201);
  await put(name('Old'), `---\ntitle: Old ${stamp}\ntype: concept\n---\n# Heading\n\nText.\n`);
  await put(name('Taken'), 'Here already.\n');
  await put(name('Linker'), links('Old'));
  try {
    await page.goto(href(vault, name('Old')));
    const pane = page.getByRole('region', { name: 'Note' });
    const title = pane.getByRole('textbox', { name: 'Title' });
    await expect(title).toHaveValue(`Old ${stamp}`);

    // Esc puts it back; nothing renamed.
    await title.fill('Something else');
    await title.press('Escape');
    await expect(title).toHaveValue(`Old ${stamp}`);
    // A note there already: said under the title, which keeps what you typed.
    await title.fill(`Taken ${stamp}`);
    await title.press('Enter');
    await expect(pane.getByRole('alert')).toHaveText(/note at .*Taken \d+\.md already/);
    await expect(title).toHaveValue(`Taken ${stamp}`);
    expect((await page.request.get(at(vault, name('Old')))).status()).toBe(200);

    // Enter renames: the file, its frontmatter's title, and every link to it, alias and heading kept.
    await title.fill(`New ${stamp}`);
    await title.press('Enter');
    await expect(page).toHaveURL(new RegExp(`${encodeURIComponent(`New ${stamp}.md`)}$`));
    await expect(pane.getByRole('alert')).toHaveCount(0);
    await expect.poll(async () => (await read(page, vault, name('New'))).body).toMatch(new RegExp(`^---\\ntitle: New ${stamp}\\ntype: concept\\n---\\n`));
    expect((await page.request.get(at(vault, name('Old')))).status()).toBe(404);
    expect((await read(page, vault, name('Linker'))).body).toBe(links('New'));
    await expect(title).toHaveValue(`New ${stamp}`);

    // Typed over, then another note clicked at once: the rename was asked as the field was left, and made, and its
    // answer comes only once that note is open (held here). Its title and the links land too; you stay where you went.
    let release = () => {};
    const hold = () => new Promise<void>((ok) => (release = ok));
    let held = hold();
    let renamed = () => {}; // the server has made the rename (its answer not yet given to the page)
    await page.route('**/ui/api/vaults/**', async (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      const answer = await route.fetch(); // renamed on the server now; the page hears of it once released
      renamed();
      await held;
      await route.fulfill({ response: answer });
    });
    await title.fill(`Newer ${stamp}`);
    await pane.locator('.backlinks').getByRole('link', { name: `Linker ${stamp}` }).click();
    await expect(page).toHaveURL(new RegExp(`${encodeURIComponent(`Linker ${stamp}.md`)}$`));
    await expect(title).toHaveValue(`Linker ${stamp}`); // that note's own title field, its saving begun
    release();
    await expect.poll(async () => (await page.request.get(at(vault, name('Newer')))).status()).toBe(200);
    await expect.poll(async () => (await read(page, vault, name('Newer'))).body).toMatch(new RegExp(`^---\\ntitle: Newer ${stamp}\\ntype: concept\\n---\\n`));
    expect((await page.request.get(at(vault, name('New')))).status()).toBe(404);
    expect((await read(page, vault, name('Linker'))).body).toBe(links('Newer'));
    await expect(page).toHaveURL(new RegExp(`${encodeURIComponent(`Linker ${stamp}.md`)}$`));

    // Enter, then another section of loam before the answer: the notes page is gone, the rename and its title land
    // all the same, and nothing brings you back.
    await page.goto(href(vault, name('Newer')));
    await expect(title).toHaveValue(`Newer ${stamp}`);
    held = hold();
    await title.fill(`Newest ${stamp}`);
    const asked = page.waitForRequest((r) => r.method() === 'PATCH');
    await title.press('Enter');
    await asked;
    await page.goto('/#/settings');
    await expect(pane).toHaveCount(0);
    release();
    await expect.poll(async () => (await page.request.get(at(vault, name('Newest')))).status()).toBe(200);
    await expect.poll(async () => (await read(page, vault, name('Newest'))).body).toMatch(new RegExp(`^---\\ntitle: Newest ${stamp}\\ntype: concept\\n---\\n`));
    expect((await read(page, vault, name('Linker'))).body).toBe(links('Newest'));
    await expect(page).toHaveURL(/#\/settings$/);

    // Typed over, then text typed in the note while the rename goes, and another note opened before its answer:
    // leaving couldn't save that text at the old path (the note had moved), so it's saved to the renamed note, title too.
    await page.goto(href(vault, name('Newest')));
    await expect(title).toHaveValue(`Newest ${stamp}`);
    held = hold();
    await title.fill(`Last ${stamp}`);
    const onServer = new Promise<void>((ok) => (renamed = ok));
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await editor.getByText('Text.').click(); // the title left: renamed
    await onServer; // typed, and left, only once the old path is gone: leaving's save there is refused
    await page.keyboard.press('End');
    await page.keyboard.type(' Typed meanwhile.');
    await pane.locator('.backlinks').getByRole('link', { name: `Linker ${stamp}` }).click();
    await expect(title).toHaveValue(`Linker ${stamp}`);
    release();
    await expect.poll(async () => (await page.request.get(at(vault, name('Last')))).status()).toBe(200);
    await expect.poll(async () => (await read(page, vault, name('Last'))).body)
      .toBe(`---\ntitle: Last ${stamp}\ntype: concept\n---\n# Heading\n\nText. Typed meanwhile.\n`);
    expect((await read(page, vault, name('Linker'))).body).toBe(links('Last'));
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.locator('.toast.error')).toHaveCount(0); // nothing said in a toast either (Toasts.svelte)
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    for (const path of made) {
      const left = await page.request.get(at(vault, path));
      if (left.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await left.json()).etag}`, { headers });
    }
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('a blank line, or a frontmatter, typed at the top of a note stays once in it when its title is typed over and you type on', async ({ page }) => {
  test.setTimeout(60_000);
  const { vault, headers } = await connect(page);
  const stamp = Date.now(), made: string[] = [];
  const name = (title: string) => `📘 Knowledge/Concepts/${title} ${stamp}.md`;
  try {
    for (const [title, body, typed, top] of [
      ['Blank', '---\ntitle: Old\n---\nText.\n', '\n', '\n'],
      ['Front', 'Text.\n', '---\ntitle: Old\n---\n', ''],
    ]) {
      made.push(name(title), name(`${title} renamed`));
      expect((await page.request.put(at(vault, name(title)), { headers, data: { body } })).status()).toBe(201);
      await page.goto(href(vault, name(title)));
      const pane = page.getByRole('region', { name: 'Note' }), editor = pane.getByRole('textbox', { name: 'The note' }), field = pane.getByRole('textbox', { name: 'Title' });
      await expect(editor).toContainText('Text.');
      await editor.focus();
      await page.keyboard.press('ControlOrMeta+Home');
      await page.keyboard.type(typed);
      await field.fill(`${title} renamed ${stamp}`);
      await field.press('Enter');
      const file = `---\ntitle: ${title} renamed ${stamp}\n---\n${top}Text.`;
      await expect.poll(async () => (await page.request.get(at(vault, name(`${title} renamed`)))).status()).toBe(200);
      await expect.poll(async () => (await read(page, vault, name(`${title} renamed`))).body).toBe(`${file}\n`);
      await editor.getByText('Text.').click();
      await page.keyboard.press('End');
      await page.keyboard.type(' More.');
      await page.keyboard.press('ControlOrMeta+s');
      await expect.poll(async () => (await read(page, vault, name(`${title} renamed`))).body).toContain('More.');
      expect((await read(page, vault, name(`${title} renamed`))).body).toBe(`${file} More.\n`);
    }
  } finally {
    for (const path of made) {
      const left = await page.request.get(at(vault, path));
      if (left.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await left.json()).etag}`, { headers });
    }
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('typing goes on in a note while its title is typed over, its frontmatter typed in the text: nothing lost, ⌘Z still there', async ({ page }) => {
  test.setTimeout(60_000);
  const { vault, headers } = await connect(page);
  const stamp = Date.now();
  const name = (title: string) => `📘 Knowledge/Concepts/${title} ${stamp}.md`;
  try {
    expect((await page.request.put(at(vault, name('Typing')), { headers, data: { body: 'Text.\n' } })).status()).toBe(201);
    await page.goto(href(vault, name('Typing')));
    const pane = page.getByRole('region', { name: 'Note' }), editor = pane.getByRole('textbox', { name: 'The note' }), field = pane.getByRole('textbox', { name: 'Title' });
    await expect(editor).toContainText('Text.');
    await editor.focus();
    await page.keyboard.press('ControlOrMeta+Home');
    await page.keyboard.type('---\ntitle: Old\n---\n');
    let release = () => {};
    const held = new Promise<void>((ok) => (release = ok));
    await page.route('**/ui/api/vaults/**', async (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      const answer = await route.fetch();
      await held;
      await route.fulfill({ response: answer });
    });
    const asked = page.waitForRequest((r) => r.method() === 'PATCH');
    await field.fill(`Typed ${stamp}`);
    await field.press('Enter');
    await asked;
    await editor.getByText('Text.').click();
    await page.keyboard.press('End');
    await page.keyboard.type(' Before,');
    const landed = page.waitForURL(new RegExp(`${encodeURIComponent(`Typed ${stamp}.md`)}$`));
    release();
    await page.keyboard.type(' while the answer comes and the title is written,', { delay: 20 });
    await landed;
    await expect(editor).toBeFocused();
    await page.keyboard.type(' and after.');
    await page.keyboard.press('ControlOrMeta+s');
    const typed = 'Text. Before, while the answer comes and the title is written, and after.\n';
    await expect.poll(async () => (await read(page, vault, name('Typed'))).body).toBe(`---\ntitle: Typed ${stamp}\n---\n${typed}`);
    for (let i = 0; i < 20 && (await editor.innerText()).includes('Before'); i++) await page.keyboard.press('ControlOrMeta+z');
    await expect(editor).not.toContainText('Before'); // what was typed before the title landed can still be undone
  } finally {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    for (const path of ['Typing', 'Typed'].map(name)) {
      const left = await page.request.get(at(vault, path));
      if (left.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await left.json()).etag}`, { headers });
    }
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('a note changed elsewhere while you edit, and one a sync left in conflict: both versions side by side, none lost', async ({ page, playwright, baseURL }) => {
  const { vault, headers } = await connect(page);
  const before = await read(page, vault, DECISIONS);
  const path = `📘 Knowledge/Concepts/Clash ${Date.now()}.md`;
  try {
    await page.goto(href(vault, DECISIONS));
    const pane = page.getByRole('region', { name: 'Note' });
    const editor = pane.getByRole('textbox', { name: 'The note' });
    await expect(editor).toBeVisible();
    // Saved from elsewhere (another device, an agent) after this page read it.
    const theirs = `${before.body}Review them monthly.\n`;
    expect((await page.request.put(at(vault, DECISIONS), { headers, data: { body: theirs, etag: before.etag } })).status()).toBe(200);
    await editor.getByText('Write decisions down.').click();
    await page.keyboard.press('End');
    await page.keyboard.type(' With the date.');
    await page.keyboard.press('ControlOrMeta+s');
    const clash = pane.getByRole('region', { name: 'Changed elsewhere while you edited' });
    await expect(clash).toBeVisible();
    await expect(clash.getByRole('figure').first()).toContainText('Write decisions down. With the date.');
    await expect(clash.getByRole('figure').last()).toContainText('Review them monthly.');
    // Take theirs, think better of it (Undo), merge by hand: what only one side changed is merged.
    await clash.getByRole('button', { name: 'Take theirs' }).click();
    await expect(editor).toContainText('Review them monthly.');
    await page.goto(href(vault, RESULTING)); // elsewhere when Undo is pressed: back to this note, the two versions again
    await expect(pane.getByRole('heading', { name: 'Resulting', level: 1 })).toBeVisible();
    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(pane.getByRole('heading', { name: 'Decision log', level: 1 })).toBeVisible();
    await clash.getByRole('button', { name: 'Merge by hand' }).click();
    await expect(clash).toHaveCount(0);
    await page.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    const kept = (await read(page, vault, DECISIONS)).body;
    expect(kept).toContain('With the date.');
    expect(kept).toContain('Review them monthly.');

    // A sync's conflict: both sides, labelled; keeping one commits it and clears the vault's flag.
    const marked = '---\ntitle: Clash\n---\nTop.\n<<<<<<< HEAD\nFrom Obsidian.\n=======\nFrom loam.\n>>>>>>> 1a2b3c4 (Update x.md)\nEnd.\n';
    const api = await playwright.request.newContext({ baseURL });
    expect((await page.request.put(at(vault, path), { headers, data: { body: marked } })).status()).toBe(201);
    await api.dispose();
    await page.goto(href(vault, path));
    const met = pane.getByRole('region', { name: 'Two versions met in this note' });
    await expect(met.getByRole('figure').first()).toContainText('As on GitHub');
    await expect(met.getByRole('figure').last()).toContainText('From loam.');
    await met.getByRole('button', { name: 'Keep “Your change in loam”' }).click();
    await expect(pane.getByRole('textbox', { name: 'The note' })).toContainText('From loam.');
    await expect(pane.getByRole('status')).toHaveText('Saved · Synced');
    const settled = await read(page, vault, path);
    expect(settled.body).toBe('---\ntitle: Clash\n---\nTop.\nFrom loam.\nEnd.\n');
    expect(settled.conflict).toBe(false);
  } finally {
    await restore(page, vault, DECISIONS, before.body, headers);
    const left = await page.request.get(at(vault, path));
    if (left.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await left.json()).etag}`, { headers });
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('a logout in another tab leaves no draft on disk, though this tab was mid-edit offline', async ({ page, context }) => {
  const databases = (p: Page) => p.evaluate(async () => (await indexedDB.databases()).map((d) => d.name));
  const { vault, headers } = await connect(page);
  const before = await read(page, vault, RESULTING);
  const two = await context.newPage();
  try {
    await two.goto(href(vault, RESULTING));
    const pane = two.getByRole('region', { name: 'Note' });
    await expect(pane.getByRole('textbox', { name: 'The note' })).toBeVisible();
    await context.setOffline(true);
    await atParagraphEnd(two, pane.getByRole('textbox', { name: 'The note' }));
    await two.keyboard.type(' NOT SAVED');
    await two.keyboard.press('ControlOrMeta+s');
    await expect(pane.getByRole('status')).toHaveText('Offline, kept here');
    expect(await databases(two)).toContain('titan-drafts');

    // Tab one logs out offline; tab two's editor leaves as the wipe sends it to the login, and saves what it had.
    await page.evaluate(() => (location.hash = '#/settings'));
    await page.getByRole('button', { name: 'Log out owner' }).click();
    for (const tab of [page, two]) await expect(tab.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await expect.poll(() => databases(two)).toEqual([]);
    await two.waitForTimeout(1_000); // staff-engineer: nothing to wait for; the check is that no draft comes back meanwhile
    expect(await databases(two)).toEqual([]);
  } finally {
    await context.setOffline(false);
    await restore(page, vault, RESULTING, before.body, headers);
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});

test('a link to a page of loam in a note opens here, not in a second window; a link elsewhere still opens apart', async ({ page, context }) => {
  const { vault, headers } = await connect(page);
  const path = `📘 Knowledge/Concepts/Links ${Date.now()}.md`;
  // The link's open icon, its last 1.25 em (@atomic-editor/editor's linkIconHitTarget): the words themselves are for editing.
  const icon = async (name: string) => {
    const link = page.getByRole('region', { name: 'Note' }).locator('.cm-atomic-link', { hasText: name });
    const box = (await link.boundingBox())!;
    await link.click({ position: { x: box.width - 4, y: box.height / 2 } });
  };
  await context.route('https://example.com/**', (route) => route.fulfill({ body: 'away' })); // no network in a test
  try {
    const origin = await page.evaluate(() => location.origin); // this file's URL is the vault's address
    const body = `---\ntitle: Links\n---\n\nTo [the settings](${origin}/#/settings) and [elsewhere](https://example.com/away).\n`;
    expect((await page.request.put(at(vault, path), { headers, data: { body } })).status()).toBe(201);
    await page.goto(href(vault, path));
    await expect(page.getByRole('region', { name: 'Note' }).locator('.cm-atomic-link')).toHaveCount(2);

    const [apart] = await Promise.all([context.waitForEvent('page'), icon('elsewhere')]);
    await expect.poll(() => apart.url()).toContain('example.com/away');
    await apart.close();

    await icon('the settings');
    await expect(page).toHaveURL(`${origin}/#/settings`);
    expect(context.pages()).toEqual([page]);
  } finally {
    const now = await page.request.get(at(vault, path));
    if (now.ok()) await page.request.delete(`${at(vault, path)}?etag=${(await now.json()).etag}`, { headers });
    await page.request.delete(`/ui/api/integrations/${vault}`, { headers });
  }
});
