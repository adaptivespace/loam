import { describe, expect, it, vi } from 'vitest';
import { api } from './api';
import {
  addedLabel, attachment, backTo, byType, hasSourceHeading, relatedKeys, sourceRows, tagsOf, diffLines, direction, fileName, indexOf, madeLabel, needsHref, noteHref, noteHtml as placedHtml, outcomeLabel, passageHref, outline, outlined, passLabel, passNoteLabel,
  imageLoads, imagePath, loads, resolvedIn, routeOf, renderNote, ruleLabel, slug, sorted, sourceHref, tree, uncommented, URIS, vaultLink, vaultLinkMd, type Added, type Entry, type LintAsk, type LintPass, type LogEntry,
  type NoteSource, type Order,
} from './knowledge';
import { knowledge } from './knowledge.svelte';

/** A note's HTML without where each part is (passage.test.ts tests that): the markup these tests are about. */
const noteHtml = (...a: Parameters<typeof placedHtml>) =>
  placedHtml(...a).replace(/<span data-text="\d+,\d+">([^<]*)<\/span>/g, '$1').replace(/ data-(?:src|text)="\d+,\d+"/g, '');

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), api: { get: vi.fn() } }));

const entry = (path: string, more: Partial<Entry> = {}): Entry =>
  ({ path, title: path.split('/').pop()!.replace(/\.md$/, ''), type: null, tags: [], updated: null, etag: 'e', conflict: false, ...more });

describe('routes', () => {
  it('reads a note’s path, with its folders and emoji, and a heading', () => {
    const href = noteHref(7, '📘 Knowledge/Concepts/Resulting.md', 'h-why');
    expect(routeOf(href)).toEqual({ view: 'note', vault: 7, path: '📘 Knowledge/Concepts/Resulting.md', heading: 'h-why' });
    expect(routeOf('#/knowledge')).toEqual({ view: 'list' });
    // A chat about a passage of it: the note, with that chat's panel.
    expect(routeOf(passageHref(7, '📘 Knowledge/Concepts/Resulting.md', '01JAAAAAAAAAAAAAAAAAAAAAAA')))
      .toEqual({ view: 'note', vault: 7, path: '📘 Knowledge/Concepts/Resulting.md', heading: null, chat: '01JAAAAAAAAAAAAAAAAAAAAAAA' });
    expect(routeOf(`#/knowledge/7/c/${'a'.repeat(40)}/${encodeURIComponent('People/Ana Novak.md')}`))
      .toEqual({ view: 'diff', vault: 7, sha: 'a'.repeat(40), path: 'People/Ana Novak.md' });
    expect(routeOf('#/knowledge/7/n/%E0%A4%A')).toEqual({ view: 'note', vault: 7, path: '%E0%A4%A', heading: null }); // broken escape: as typed
  });
});

describe('what came of a source', () => {
  it('says an article’s list row in short: what it added, and a question while it waits', () => {
    const a = (more: Partial<Added>): Added => ({ outcome: 'filed', resolved_at: null, created: 0, updated: 0, ...more });
    expect(addedLabel(a({ created: 1, updated: 2 }))).toBe('Added 1 note, updated 2');
    expect(addedLabel(a({ created: 2 }))).toBe('Added 2 notes');
    expect(addedLabel(a({ updated: 1, outcome: 'review' }))).toBe('Updated 1 note · Needs you');
    expect(addedLabel(a({ outcome: 'review' }))).toBe('Needs you');
    expect(addedLabel(a({ outcome: 'skipped' }))).toBe('Nothing to file');
    expect(addedLabel(a({ resolved_at: '2026-11-09T12:00:00.000Z' }))).toBe('You filed it');
    expect(outcomeLabel({ outcome: 'dismissed', resolved_at: '2026-11-09T12:00:00.000Z' })).toBe('Dismissed');
  });
  it('names what a run did to a note, and opens a source where it lives', () => {
    expect(madeLabel({ created: true, type: 'concept' })).toBe('Added · concept');
    expect(madeLabel({ created: false, type: null })).toBe('Updated');
    const source = { kind: 'note' as const, vault_id: 7, path: 'Daily/2026-11-02.md', document_id: null, title: 'Monday', type: null };
    expect(sourceHref(source)).toBe(noteHref(7, 'Daily/2026-11-02.md'));
    expect(sourceHref({ ...source, kind: 'article', path: null, document_id: 'a'.repeat(26) })).toBe(`#/reader/${'a'.repeat(26)}`);
    expect(routeOf(needsHref(7))).toEqual({ view: 'list', needs: 7 });
    expect(routeOf('#/knowledge/needs')).toEqual({ view: 'list' });
  });
});

describe('a vault lint’s pass in the changelog', () => {
  const ask = (id: number, outcome: LintAsk['outcome'] = 'review'): LintAsk =>
    ({ id, path: 'Wiki/Concepts/Sunk cost.md', title: 'Sunk cost', type: 'concept', rule: 'orphan', reason: 'No home', outcome, resolved_at: null });
  const pass = (more: Partial<LintPass>): LintPass =>
    ({ id: 1, job_id: 1, run_id: 9, vault_id: 7, agent: 'curator', at: '2026-11-09T21:00:00.000Z', fixed: 0, skipped: 0, notes: [], review: [], ...more });
  it('heads it with its counts, what still waits for you apart from what you resolved', () => {
    expect(passLabel(pass({ fixed: 6, skipped: 3, review: [ask(1), ask(2)] }))).toBe('Fixed 6, 2 need you, 3 skipped');
    expect(passLabel(pass({ fixed: 1, review: [ask(1), ask(2, 'dismissed')] }))).toBe('Fixed 1, 1 needs you, 1 resolved');
    expect(passLabel(pass({ skipped: 2 }))).toBe('2 skipped');
    expect(passLabel(pass({}))).toBe('Nothing found');
    expect(ruleLabel('not_in_index')).toBe('not in index');
  });
  it('says what a pass fixed in a note, and nothing fixed when it only asked', () => {
    const n = { vault_id: 7, path: 'Wiki/Concepts/Sunk cost.md', title: 'Sunk cost', type: 'concept', created: false, changed: null, commit: 'c'.repeat(40) };
    expect(passNoteLabel({ ...n, rules: ['broken_link', 'shape'] })).toBe('Updated · concept · fixed: broken link, shape');
    expect(passNoteLabel({ ...n, rules: [] })).toBe('Updated · concept');
  });
  it('says what you decided, on the one problem or source of that ledger and id', () => {
    const source = { kind: 'source', id: 4, outcome: 'review', resolved_at: null } as LogEntry;
    const entries: LogEntry[] = [source, { kind: 'lint', ...pass({ review: [ask(4), ask(5)] }) }];
    const [s, l] = resolvedIn(entries, 'lint', 4, 'filed', '2026-11-10T08:00:00.000Z');
    expect(s).toBe(source);
    expect(l.kind === 'lint' && l.review.map((r) => [r.outcome, r.resolved_at])).toEqual([['filed', '2026-11-10T08:00:00.000Z'], ['review', null]]);
    const [s2, l2] = resolvedIn(entries, 'source', 4, 'dismissed', '2026-11-10T08:00:00.000Z');
    expect(s2).toMatchObject({ outcome: 'dismissed', resolved_at: '2026-11-10T08:00:00.000Z' });
    expect(l2).toBe(entries[1]);
  });
});

describe('back to the source', () => {
  const DOC = 'a'.repeat(26), HL = 'b'.repeat(26);
  const article: NoteSource = { kind: 'article', vault_id: null, path: null, document_id: DOC, title: 'On base rates', highlight: HL, gone: false, at: '2026-11-09T21:00:00.000Z' };
  it('opens an article in the Reader at the highlight the note came from, or at the article', () => {
    expect(backTo(article)).toEqual({ label: 'From your reading', name: 'On base rates', href: `#/reader/${DOC}?h=${HL}`, gone: 'no longer in your library' });
    expect(backTo({ ...article, highlight: null }).href).toBe(`#/reader/${DOC}`);
  });
  it('opens a note in Knowledge, and links nothing that’s gone', () => {
    const note: NoteSource = { ...article, kind: 'note', vault_id: 7, path: 'Daily/2026-11-02.md', document_id: null, highlight: null };
    expect(backTo(note)).toMatchObject({ label: 'From your notes', name: 'Daily/2026-11-02.md', href: noteHref(7, 'Daily/2026-11-02.md') });
    expect(backTo({ ...note, gone: true }).href).toBeNull();
    expect(backTo({ ...article, gone: true, title: null })).toMatchObject({ name: 'An article', href: null });
  });
});

describe('wikilinks and embeds', () => {
  const ctx = { vault: 7, resolve: (t: string) => ({ 'Decision log': '📘 Knowledge/Mental Models/Decision log.md', 'People/Ana Novak': 'People/Ana Novak.md' } as Record<string, string>)[t] ?? null };
  it('links what resolves, mutes what doesn’t, keeps aliases and headings', () => {
    const html = noteHtml('See [[Decision log]], [[People/Ana Novak|Ana]], [[Decision log#Why it works]] and [[Nowhere]].', ctx);
    expect(html).toContain(`<a class="wikilink" href="${noteHref(7, '📘 Knowledge/Mental Models/Decision log.md')}">Decision log</a>`);
    expect(html).toContain(`href="${noteHref(7, 'People/Ana Novak.md')}">Ana</a>`);
    expect(html).toContain(`href="${noteHref(7, '📘 Knowledge/Mental Models/Decision log.md', 'h-why-it-works')}">Decision log › Why it works</a>`);
    expect(html).toContain('<span class="wikilink missing" title="No note called “Nowhere” yet">Nowhere<span class="sr-only"> (no note yet)</span></span>');
  });
  it('shows an image embed from the vault and leaves code alone', () => {
    const html = noteHtml('![[chart.png]]\n\n```\n[[Decision log]]\n```\n\n`[[Decision log]]`', ctx);
    expect(html).toContain(`<img class="embed" src="/ui/api/vaults/7/files/Attachments/chart.png" alt="chart.png" loading="lazy">`);
    expect(html.match(/class="wikilink/g)).toBeNull();
    expect(attachment('img/x.png')).toBe('img/x.png');
  });
  it('makes [CRM:<id>] a link to that contact and gives headings anchors (renderNote sanitises: e2e/knowledge.spec.ts)', () => {
    const html = noteHtml('## Why it works\nSee [CRM:01M5DC2Q8VJ6S9WZ0GXE4K7B1T].', ctx);
    expect(html).toContain('<h2 id="h-why-it-works">Why it works</h2>');
    expect(html).toContain('<a class="contact" href="#/contacts/01M5DC2Q8VJ6S9WZ0GXE4K7B1T">contact</a>');
  });
  it('gives every heading one id, the same in the text and the outline, none alike, none from a link’s address', () => {
    const md = '# Title\n## Notes\n```\n## Not\n```\n### Two ##\n## Notes\n## 🧠\n## ✅\n## [site](http://x.com) notes\nSetext\n---\n';
    expect(outline(md).map((h) => h.id)).toEqual(['h-title', 'h-notes', 'h-two', 'h-notes-2', 'h-section', 'h-section-2', 'h-site-notes', 'h-setext']);
    const html = noteHtml(md, ctx);
    for (const h of outline(md)) expect(html).toContain(`id="${h.id}"`);
    expect(slug('Café & co')).toBe('h-cafe-co');
    for (const order of ['## Notes\n## Notes\n## Notes 2', '## Notes 2\n## Notes\n## Notes']) {
      const ids = outline(order).map((h) => h.id);
      expect(new Set(ids).size).toBe(3);
    }
    expect(outline('## [[Foo]]\n## [[Bar|the bar]]\n## [CRM:01M5DC2Q8VJ6S9WZ0GXE4K7B1T]').map((h) => [h.text, h.id]))
      .toEqual([['Foo', 'h-foo'], ['the bar', 'h-the-bar'], ['contact', 'h-contact']]);
  });
  it('shows a Markdown image of the vault as an embed is, and leaves the web’s to renderNote’s DOM pass', () => {
    const html = noteHtml('![A dot](Attachments/Pasted%20image%201.png) ![](chart.png) ![web](https://example.org/x.png)', ctx);
    expect(html).toContain('<img class="embed" src="/ui/api/vaults/7/files/Attachments/Pasted%20image%201.png" alt="A dot" loading="lazy">');
    expect(html).toContain('<img class="embed" src="/ui/api/vaults/7/files/Attachments/chart.png" alt="" loading="lazy">');
    expect(html).toContain('<img src="https://example.org/x.png" alt="web">'); // a link there: the app's CSP wouldn't load it
    // Its alt as plain text (a wikilink its words, an embed nothing, no size), its title kept.
    expect(noteHtml('![[[Private/Diary]] ![[x.png]]|300](x.png "A title")', ctx))
      .toBe('<p><img class="embed" src="/ui/api/vaults/7/files/Attachments/x.png" alt="Private/Diary " title="A title" loading="lazy"></p>\n');
  });
  it('leaves any other image to renderNote’s DOM pass: marked’s <img>, its alt plain text, saying where it is', () => {
    // There one the CSP refuses is a link to it, its alt (or its address) the words, its title and place kept (it needs
    // a DOM: e2e/knowledge.spec.ts). No link is made here. `![q](\\\\host/…)` is marked's `\\host`, written `%5C%5Chost`.
    const html = noteHtml('![A web image](https://example.org/w.png "t") ![](http://example.org/w.png) ![p](//example.org/w.png) '
      + '![q](\\\\\\\\example.org/w.png) ![[[Notes]] |300](https://example.org/w.png)', ctx);
    expect(html).toBe('<p><img src="https://example.org/w.png" alt="A web image" title="t"> <img src="http://example.org/w.png" alt=""> '
      + '<img src="//example.org/w.png" alt="p"> <img src="%5C%5Cexample.org/w.png" alt="q"> <img src="https://example.org/w.png" alt="Notes "></p>\n');
    // Each of them the pass refuses, so each is a link there: `%5C%5Chost` too, judged as the `\\host` it was.
    for (const src of [...html.matchAll(/<img src="([^"]*)"/g)].map((m) => m[1])) expect(imageLoads(src), src).toBe(false);
    for (const src of ['%5C%5Cexample.org/w.png', '%5c%5Cexample.org/w.png', '/%5Cexample.org/w.png']) expect(imageLoads(src), src).toBe(false);
    for (const src of ['x.svg', '%5Cx.svg', 'a%5Cb.png', 'data:image/png;base64,AA']) expect(imageLoads(src), src).toBe(true);
    // The vault's and a data: image, which the CSP loads, are images still; so is any other relative address.
    expect(noteHtml('![v](Attachments/x.png) ![d](data:image/png;base64,AA) ![s](x.svg)', ctx)).toBe('<p><img class="embed" '
      + 'src="/ui/api/vaults/7/files/Attachments/x.png" alt="v" loading="lazy"> <img src="data:image/png;base64,AA" alt="d"> <img src="x.svg" alt="s"></p>\n');
    // Its address is the one a link's would be, whatever its scheme: renderNote's DOMPurify drops what URIS refuses, alike.
    for (const href of ['javascript:alert(1)', 'mailto:a@example.org', 'file:///etc/x.png'])
      expect(noteHtml(`![x](${href})`, ctx), href).toBe(noteHtml(`[x](${href})`, ctx).replace(/<a href="([^"]*)">x<\/a>/, '<img src="$1" alt="x">'));
    // One whose address is a link into a vault by name is that link, as a Markdown link to it is, its place too;
    // inside a link, an <img> the DOM pass makes its words.
    const inVaults = { ...ctx, across: (vault: string, file: string) => (vault === 'Work' && file === 'Plan' ? { vault: 9, path: 'Plan.md', badge: 'work' } : null) };
    for (const href of ['obsidian://open?vault=Work&file=Plan', 'obsidian://open?vault=Other&file=X']) {
      expect(noteHtml(`![x](${href})`, inVaults), href).toBe(noteHtml(`[x](${href})`, inVaults));
      expect(noteHtml(`![](${href})`, ctx), href).toBe(noteHtml(`[${href}](${href})`, ctx));
      expect(placedHtml(`![x](${href})`, inVaults), href).toContain(` data-src="0,${`![x](${href})`.length}"`); // the image's whole Markdown
    }
    expect(noteHtml('![x](obsidian://open?vault=Work&file=Plan)', inVaults)).toContain('<a class="wikilink across" href="#/knowledge/9/n/Plan.md" data-badge="work">x</a>');
    expect(noteHtml('![x](obsidian://open?vault=Other&file=X)', ctx)).toContain('<a class="across" href="obsidian://open?vault=Other&amp;file=X"');
    expect(noteHtml('[![x](obsidian://open?vault=Other&file=X)](https://b)', ctx))
      .toBe('<p><a href="https://b"><img src="obsidian://open?vault=Other&amp;file=X" alt="x"></a></p>\n');
    // Each says where its Markdown is, for the link the DOM pass makes of it (lib/passage).
    const md = 'See ![A web image](https://example.org/w.png "t").';
    expect(placedHtml(md, ctx)).toContain(`<img data-src="4,${md.length - 1}" src="https://example.org/w.png" alt="A web image" title="t">`);
  });
  it('keeps a Markdown image in a Markdown link inside it, one link: the DOM pass makes a refused one its words', () => {
    expect(noteHtml('[![md](https://e/md.png)](https://b)', ctx)).toBe('<p><a href="https://b"><img src="https://e/md.png" alt="md"></a></p>\n');
    expect(noteHtml('[![v](Attachments/x.png)](https://b)', ctx))
      .toBe('<p><a href="https://b"><img class="embed" src="/ui/api/vaults/7/files/Attachments/x.png" alt="v" loading="lazy"></a></p>\n');
  });
  it('knows what the page’s CSP loads (img-src \'self\' data:; audio and video default-src \'self\')', () => {
    for (const href of ['Attachments/x.png', 'x.svg', '/ui/x.png', '?a', 'data:image/png;base64,AA', 'DATA:x', 'a&b.svg']) expect(loads(href), href).toBe(true);
    for (const href of ['https://example.org/x.png', 'HTTP://x', '//example.org/x.png', '\\\\example.org/x', '/\\example.org/x', 'h\ttps://x',
      'blob:x', 'javascript:x', 'file:///x.png']) expect(loads(href), href).toBe(false);
    // As the browser reads it: leading spaces and control characters left out. Its character references are decoded
    // already where it's judged (renderNote, in the DOM).
    for (const href of [' https://example.org/x.png', '\x01//example.org/x', '\n//example.org/x']) expect(loads(href), href).toBe(false);
    expect(loads('data:video/mp4;base64,AA', "'self'")).toBe(false);
    expect(loads('Attachments/x.mp4', "'self'")).toBe(true);
  });
  it('leaves raw HTML’s images, and a Markdown image written with character references, to renderNote’s DOM pass', () => {
    // renderNote judges them in the DOM, as the browser reads them, its character references decoded and a malformed or
    // unclosed tag repaired: a link, or the vault's file, there (it needs a DOM: e2e/knowledge.spec.ts).
    expect(noteHtml('![a](&#104;ttps://example.org/x.png)', ctx)).toBe('<p><img src="&#104;ttps://example.org/x.png" alt="a"></p>\n');
    expect(noteHtml('<img src="https://example.org/x.png" alt="A web image">', ctx)).toBe('<img src="https://example.org/x.png" alt="A web image">');
    expect(noteHtml('<div>\n<img data-src="https://example.org/x.png">\n</div>', ctx)).toBe('<div>\n<img data-note-src="https://example.org/x.png">\n</div>');
    // A share link's page is the server's to keep or drop (it keeps only its own copies), as before.
    expect(noteHtml('<img src="https://example.org/x.png">', { ...ctx, share: true })).toBe('<img src="https://example.org/x.png">');
  });
  it('leaves out every style attribute, which the page’s CSP refuses while the browser parses it, before DOMPurify could', () => {
    expect(noteHtml('<p style="color: red">Red</p>', ctx)).toBe('<p >Red</p>');
    expect(noteHtml('A <span title="a style=x" STYLE=\'b\' data-x=1>word</span>.', ctx)).toBe('<p>A <span title="a style=x"  data-x=1>word</span>.</p>\n');
    // As the tokenizer reads a tag: after a quoted value with no space, after a `/`, over lines, in SVG. A removed
    // attribute is a space, so the words around it never join into one (`s` and `tyle` into a `style`).
    expect(noteHtml('<div>\n<b a="1"style="x" s style="y"tyle=z>B</b><i/style=x>I</i>\n<svg><rect\nstyle="fill: red"/></svg>\n</div>', ctx))
      .toBe('<div>\n<b a="1"  s tyle=z>B</b><i >I</i>\n<svg><rect /></svg>\n</div>');
    // Text and code are escaped, so never a tag; a comment's text is no tag either.
    expect(noteHtml('`<b style="x">` and <!-- <b style="y"> -->', ctx)).toBe('<p><code>&lt;b style=&quot;x&quot;&gt;</code> and <!-- <b style="y"> --></p>\n');
    // Nor a bogus comment's, to its first `>` as the browser reads it, CDATA's too: their text stays as written.
    for (const md of ['<!x <b style="a>b">', '<?x <b style="a>b">', '<div>\n<svg><text><![CDATA[<b style="x">]]></text></svg>\n</div>'])
      expect(noteHtml(md, ctx), md).toContain(md.replace(/^<div>\n|\n<\/div>$/g, ''));
    expect(noteHtml('<p style="color: red">Red</p>', { ...ctx, share: true })).toBe('<p >Red</p>');
  });
  it('resolves an embedded note, and leaves an embed that climbs out of the vault as text', () => {
    const html = noteHtml('![[Decision log]] and ![[../../agents/1.png]]', { ...ctx, embed: ctx.resolve });
    expect(html).toContain(`<a class="wikilink embed-link" href="${noteHref(7, '📘 Knowledge/Mental Models/Decision log.md')}">Decision log</a>`);
    expect(html).toContain('![[../../agents/1.png]]');
    expect(html).not.toContain('/ui/api/vaults/7/files/..');
  });
  it('never lets a target or an alias out of its attribute or its text', () => {
    const hostile = '[[x" onmouseover="alert(1)|<img src=x onerror=alert(1)>]] ![[a"><script>.png]] [[y#"><b>]]';
    const html = noteHtml(hostile, ctx);
    expect(html).not.toMatch(/<img src=x|<script|onmouseover="alert|<b>/);
    expect(typeof renderNote).toBe('function'); // the sanitised version: e2e/knowledge.spec.ts (it needs a DOM)
  });
});

describe('inline SVG and MathML in a paragraph', () => {
  const ctx = { vault: 7, resolve: () => null };
  it('keeps their text in them: no leaf <span>, which the browser would move out; the text around them keeps its place', () => {
    expect(placedHtml('A <svg viewBox="0 0 9 9"><text x="1" y="5">Hi</text></svg> b', ctx)).toBe(
      '<p data-src="0,60"><span data-text="0,2">A </span><svg viewBox="0 0 9 9"><text x="1" y="5">Hi</text></svg><span data-text="58,60"> b</span></p>\n');
    expect(placedHtml('- <math><mi>x</mi></math> y', ctx)).toContain('<math><mi>x</mi></math><span data-text="25,27"> y</span>');
  });

  it('reads the open tag as the browser does: a `>` in a quoted value, and `/>` in an unquoted one, don’t close it', () => {
    for (const svg of ['<svg a="x>y">', '<svg a=b/>']) {
      const html = placedHtml(`A ${svg}<text>Hi</text></svg> b`, ctx);
      expect(html, svg).toContain(`${svg}<text>Hi</text></svg>`);
      expect(html, svg).not.toMatch(/<span data-text="\d+,\d+">Hi/);
    }
    for (const svg of ['<svg/>', '<svg />', '<svg a="b"/>', "<svg a='b/'/>"]) expect(placedHtml(`A ${svg} b`, ctx), svg).toMatch(/<span data-text="\d+,\d+"> b<\/span>/);
  });

  it('ends one left open with its block, and passes over a self-closed one', () => {
    expect(placedHtml('A <svg><text>Hi\n\nNext <svg/> one', ctx)).toBe('<p data-src="0,15"><span data-text="0,2">A </span><svg><text>Hi</p>\n'
      + '<p data-src="17,32"><span data-text="17,22">Next </span><svg/><span data-text="28,32"> one</span></p>\n');
  });
});

describe('a note shared by a public link', () => {
  // noteHtml as shareHtml renders it, before DOMPurify (it needs a DOM: e2e/share.spec.ts); the server sanitises it again.
  const shared = (md: string) => noteHtml(md, { vault: 7, resolve: () => '📘 Knowledge/x.md', embed: () => '📘 Knowledge/x.md', share: true });
  it('makes wikilinks, links into a vault and contacts their text, never a link', () => {
    const html = shared('See [[Decision log]], [[People/Ana Novak|Ana]], [[Decision log#Why it works]] and [the other](obsidian://open?vault=Work&file=Plan) with [CRM:01M5DC2Q8VJ6S9WZ0GXE4K7B1T].');
    expect(html).toBe('<p>See Decision log, Ana, Decision log › Why it works and the other with contact.</p>\n');
  });
  it('leaves an embedded note, a file and an embed that climbs out of the vault out; an image is the vault’s, its alt words only', () => {
    const html = shared('Before ![[Decision log]] ![[report.pdf]] ![[../../x.png]] after.\n\n![[chart.png|300]] ![[img/photo.webp|A photo]]');
    expect(html).toBe('<p>Before    after.</p>\n<p><img src="/ui/api/vaults/7/files/Attachments/chart.png" alt=""> '
      + '<img src="/ui/api/vaults/7/files/img/photo.webp" alt="A photo"></p>\n');
  });
  it('makes a Markdown image of the vault the vault’s, as an embed is, and leaves every other image out', () => {
    const html = shared('![A *dot*](Attachments/Pasted%20image%201.png) ![](<Attachments/a b.png>) ![](x.webp "t")\n\n'
      + '![web](https://example.org/x.png) ![](//example.org/x.png) ![](/etc/x.png) ![](../x.png) ![](Attachments/../../x.png) '
      + '![](./x.png) ![](%2e%2e/x.png) ![](data:image/png;base64,AA) ![](file:///x.png) ![](report.pdf) ![](x.png?v=1) ![](x.png#a)');
    expect(html).toBe('<p><img src="/ui/api/vaults/7/files/Attachments/Pasted%20image%201.png" alt="A dot"> '
      + '<img src="/ui/api/vaults/7/files/Attachments/a%20b.png" alt=""> <img src="/ui/api/vaults/7/files/Attachments/x.webp" alt=""></p>\n'
      + `<p>${' '.repeat(11)}</p>\n`);
  });
  it('writes a Markdown image’s alt as plain text: no embed, link or contact markup, no size', () => {
    const html = shared('![a ![[Secret plan.png]] b [[Private/Diary|the diary]] [CRM:01M5DC2Q8VJ6S9WZ0GXE4K7B1T] [[Notes#Why]]|300](Attachments/x.png)'
      + ' ![dot|300x200](y.png "t")');
    expect(html).toBe('<p><img src="/ui/api/vaults/7/files/Attachments/x.png" alt="a  b the diary contact Notes › Why"> '
      + '<img src="/ui/api/vaults/7/files/Attachments/y.png" alt="dot"></p>\n');
    for (const [, alt] of html.matchAll(/alt="([^"]*)"/g)) expect(alt).not.toMatch(/<|&lt;|\/ui\/api|Secret|\|/);
  });
  it('reads a Markdown image’s address as a path in the vault, or as none', () => {
    expect(imagePath('Attachments/Pasted%20image%201.png')).toBe('Attachments/Pasted image 1.png');
    expect(imagePath('photo.JPG')).toBe('Attachments/photo.JPG');
    expect(imagePath('img/photo.avif')).toBe('img/photo.avif');
    for (const away of ['https://example.org/x.png', 'HTTP://x/y.png', '//host/x.png', '/x.png', '\\x.png', 'C:\\x.png', 'C:/x.png',
      'data:image/png;base64,AA', 'obsidian://open?vault=a&file=x.png', '../x.png', './x.png', 'a/./x.png', 'a//x.png', '%2e%2e/x.png',
      '%2Fetc%2Fx.png', 'a%5Cx.png', 'x.png?v=1', 'x.png#a', 'x%.png', 'x.svg', 'x.png.md', ''])
      expect(imagePath(away), away).toBeNull();
  });
  it('writes a task’s box as a character and strikes through with <s>', () => {
    const html = shared('- [ ] open\n- [x] done\n- [!] urgent\n\n~~gone~~');
    for (const text of ['☐ open', '☑ done', 'Important: urgent', '<s>gone</s>']) expect(html).toContain(text);
    expect(html).not.toMatch(/task-box|<del>/);
  });
  it('leaves Obsidian’s comments out, inline and over lines, one never closed to the end, but never inside code', () => {
    expect(uncommented('Public %%private aside%% text.')).toBe('Public  text.');
    expect(uncommented('Before.\n\n%%\nA private block\n\nover paragraphs\n%%\nAfter.')).toBe('Before.\n\n\nAfter.');
    expect(uncommented('Starts mid-line %%and runs\n\non%% to here.')).toBe('Starts mid-line  to here.');
    expect(uncommented('Shown. %%never closed\n\nall of this hidden')).toBe('Shown. ');
    expect(uncommented('Code `a %%b%% c` and ``x ` %%y%% ` z`` stay.')).toBe('Code `a %%b%% c` and ``x ` %%y%% ` z`` stay.');
    // A fence closes at one as long or longer, of its own character: ``` inside ```` is code.
    expect(uncommented('````\n%%in a fence%%\n```\nstill code %%x%%\n````\n%%gone%%out')).toBe('````\n%%in a fence%%\n```\nstill code %%x%%\n````\nout');
    expect(uncommented('~~~md\n%%\n~~~\nA %%b%% c')).toBe('~~~md\n%%\n~~~\nA  c');
    expect(uncommented('An unclosed ` backtick %%hides%% this.')).toBe('An unclosed ` backtick  this.');
    expect(uncommented('100%')).toBe('100%');
    expect(uncommented('a%%%b%%%c')).toBe('a%c'); // %% by %%, from the left
  });
  it('tells code from a comment as the renderer does, so no aside shows', () => {
    const cases: [string, string][] = [
      // A backtick fence's info string has no backtick: ```a`b is text, and the comment after it a comment.
      ['```a`b\n%%private aside%%\n', '```a`b\n\n'],
      ['~~~a`b\n%%in a fence%%\n~~~', '~~~a`b\n%%in a fence%%\n~~~'], // a tilde fence's may have one
      // A lone backtick is text: it doesn't pair with a span's opening one paragraphs on.
      ['Press ` to open it.\n\n%%private aside%%\n\nThen run `ls`.', 'Press ` to open it.\n\n\n\nThen run `ls`.'],
      ['A \\` tick %%private aside%% and `ls`.', 'A \\` tick  and `ls`.'], // nor does an escaped one
      // A %% in code the renderer reads as code is code, so it ends no comment early: an indented block's, a quote's
      // fence's, a list item's.
      ['    print("100%%")\n\nSome text %%private aside%% more', '    print("100%%")\n\nSome text  more'],
      ['> ```\n> printf("%%d")\n\nText %%private aside%% more', '> ```\n> printf("%%d")\n\nText  more'],
      ['1. a\n\n       ```\n       %% d\n       ```\n\nText %%private aside%% more', '1. a\n\n       ```\n       %% d\n       ```\n\nText  more'],
      ['A [[link`]] and `%%` %%private aside%%', 'A [[link`]] and `%%` '], // a wikilink is no code span's start
      // A %% in a fence's info string is code too: the renderer never shows it as text.
      ['```js %%\nx\n```\n%%private: line one\nline two private%%\n', '```js %%\nx\n```\n\n'],
      ['~~~ %%\nx\n~~~\n\n%%private one\nprivate two%%\n', '~~~ %%\nx\n~~~\n\n\n'],
      // An email autolink's first part may hold % and a backtick: that backtick opens no span.
      ['mail <a%%%%`b@x.com> then %%private aside%% and `', 'mail <a`b@x.com> then  and `'],
      // A comment ends at the next %%, in code or not.
      ['%%private `%%` aside', '` aside'],
    ];
    for (const [md, out] of cases) expect(uncommented(md), md).toBe(out);
    const shared = (md: string) => noteHtml(uncommented(md), { vault: 7, resolve: () => null, share: true });
    for (const [md] of cases) expect(shared(md), md).not.toContain('private');
    // The renderer's reading, not CommonMark's: marked runs a list item's unclosed fence on past the item, and shows the
    // line after it as code, so it's code here too (ADR 0015 § Notes).
    expect(shared('- a\n\n  ```\n  code\nb %%in code%%')).toContain('<code>code\nb %%in code%%\n</code>');
  });
  it('marks the comments with a word the note hasn’t got, so no text of it passes for a mark in code', () => {
    // `%q000000000%` would be the first %%'s mark, and here it's in code: read as one, the aside would be kept.
    expect(uncommented('`%q000000000%` %%aside%% done')).toBe('`%q000000000%`  done');
  });
  it('renders only the text it’s given: the page gives it the note’s text, never its frontmatter', () => {
    expect(shared('Just the text.')).toBe('<p>Just the text.</p>\n');
  });
});

describe('links into another vault', () => {
  const DECISIONS = '📘 Knowledge/Mental Models/Decision log.md';
  const href = 'obsidian://open?vault=Work&file=%F0%9F%93%98%20Knowledge%2FMental%20Models%2FDecision%20log';
  it('reads Obsidian’s URI as the server does, and writes one back', () => {
    expect(vaultLink(href)).toEqual({ vault: 'Work', file: '📘 Knowledge/Mental Models/Decision log' });
    expect(vaultLink('obsidian://open?file=One&vault=Work&vault=Other')).toEqual({ vault: 'Work', file: 'One' }); // the first one
    for (const other of ['obsidian://open?vault=Work', 'obsidian://new?vault=Work&file=X', 'https://example.org/?vault=Work&file=X']) expect(vaultLink(other)).toBeNull();
    expect(vaultLinkMd('Work', DECISIONS, 'Decision log')).toBe(`[Decision log](${href})`);
    const md = vaultLinkMd('My Work', 'Drafts/Note (draft).md', 'A [bracketed] title');
    expect(md).toBe('[A \\[bracketed\\] title](obsidian://open?vault=My%20Work&file=Drafts%2FNote%20%28draft%29)');
    expect(vaultLink(md.slice(md.indexOf('](') + 2, -1))).toEqual({ vault: 'My Work', file: 'Drafts/Note (draft)' });
  });
  it('links into loam when it has the note, marked with its vault’s colour; else opens Obsidian', () => {
    const across = (vault: string, file: string) => (vault === 'Work' && file === '📘 Knowledge/Mental Models/Decision log' ? { vault: 9, path: DECISIONS, badge: 'teal' } : null);
    const html = noteHtml(`See [the log](${href}), [gone](obsidian://open?vault=Work&file=Nothing) and [a site](https://example.org).`, { vault: 7, resolve: () => null, across });
    expect(html).toContain(`<a class="wikilink across" href="${noteHref(9, DECISIONS)}" data-badge="teal">the log</a>`);
    expect(html).toContain('<a class="across" href="obsidian://open?vault=Work&amp;file=Nothing" title="Open in Obsidian’s Work vault">gone</a>');
    expect(html).toContain('<a href="https://example.org">a site</a>');
    expect(noteHtml(`[x](${href})`, { vault: 7, resolve: () => null })).toContain(`<a class="across" href="${href.replace('&', '&amp;')}"`); // no lookup: Obsidian's
  });
  it('reads a hand-written link as the server does (tests/test_vault.py has the same cases)', () => {
    const asked = (md: string) => {
      const seen: [string, string][] = [];
      noteHtml(md, { vault: 7, resolve: () => null, across: (v, f) => (seen.push([v, f]), null) });
      return seen;
    };
    const cases: [string, [string, string] | null][] = [
      ['[a](obsidian://open?vault=Work&file=C%2B%2B+notes)', ['Work', 'C+++notes']], // percent-decoding only: + is a plus
      ['[a](obsidian://open?vault=Work&file=Q3\\_plan)', ['Work', 'Q3_plan']], // a backslash escape, as CommonMark
      ['[a](<obsidian://open?vault=Work&file=A\\>B>)', ['Work', 'A>B']],
      ['[a](obsidian://open?vault=Work&file=Note\\)x)', ['Work', 'Note)x']],
      ['[a](  obsidian://open?vault=Work&file=Spaced)', ['Work', 'Spaced']], // spaces before the address
      ['<obsidian://open?vault=Work&file=Auto\\_link>', ['Work', 'Auto\\_link']], // an autolink escapes nothing
      ['[a](obsidian://open?vault=&vault=Work&file=X)', null], // an empty first vault: none
      ['[a](obsidian://open?vault=Work&file=Open(unclosed)', null], // no `)` closes the link
      ['<obsidian://open?vault=Work&file=A B>', null],
    ];
    for (const [md, found] of cases) expect(asked(md), md).toEqual(found ? [found] : []);
    expect(vaultLink('obsidian://open?vault=Work&file=%E2%82&x=1')?.file).toBe('�'); // a broken sequence, as Python's unquote
  });
  it('lets a note link to Obsidian’s open alone: no other action, nor script', () => {
    expect(URIS.test('obsidian://open?vault=a&file=b')).toBe(true);
    expect(URIS.test('Obsidian://Open?vault=a&file=b')).toBe(true);
    for (const bad of ['obsidian://new?vault=a&file=b&content=x&overwrite=true', 'OBSIDIAN://new?vault=a&file=b', 'Obsidian://New?file=b',
      'obsidian://advanced-uri?vault=a&commandid=editor%3Adelete', 'obsidian://Advanced-URI?commandid=x', 'obsidian:open?vault=a',
      'javascript:alert(1)', 'JavaScript:alert(1)', 'jAvAsCrIpT:alert(1)']) expect(URIS.test(bad), bad).toBe(false);
    expect(URIS.test('https://example.org') && URIS.test('#/knowledge/7/n/x')).toBe(true);
  });
});

describe('the lists', () => {
  const notes = [entry('📘 Knowledge/Concepts/Resulting.md', { type: 'concept', updated: '2026-10-20' }),
    entry('📘 Knowledge/Concepts/10 rules.md', { type: 'concept', updated: '2026-10-21' }), entry('📘 Knowledge/Concepts/9 lives.md', { type: 'concept' }),
    entry('📘 Knowledge/index.md'), entry('People/Ana Novak.md', { type: 'person' }), entry('Odd.md', { type: 'Market insight' }), entry('index.md')];
  it('folds paths into folders, numbers in order', () => {
    const root = tree(notes);
    expect(root.folders.map((f) => f.name)).toEqual(['📘 Knowledge', 'People']);
    expect(root.folders[0].folders[0].notes.map((n) => n.title)).toEqual(['9 lives', '10 rules', 'Resulting']);
    expect(root.notes.map((n) => n.path)).toEqual(['index.md', 'Odd.md']);
  });
  it('turns a folder’s notes round, by their names, its folders staying A→Z; never by last change', () => {
    const meetings = [entry('T/2026-09-10 Kickoff.md', { title: 'Zed' }), entry('T/2026-10-27 Standup.md', { updated: '2026-09-01' }),
      entry('T/2026-09-30 Review.md', { updated: '2026-10-30' }), entry('S/b.md'), entry('R/a.md')];
    const names = (reversed?: boolean) => tree(meetings, reversed).folders.map((f) => [f.name, f.notes.map((n) => fileName(n.path))]);
    expect(names()).toEqual([['R', ['a']], ['S', ['b']], ['T', ['2026-09-10 Kickoff', '2026-09-30 Review', '2026-10-27 Standup']]]); // A→Z
    expect(names(true)).toEqual([['R', ['a']], ['S', ['b']], ['T', ['2026-10-27 Standup', '2026-09-30 Review', '2026-09-10 Kickoff']]]);
  });
  it('folds a type’s singular, plural and any case into one list', () => {
    const lists = byType([entry('a.md', { type: 'concept' }), entry('b.md', { type: 'Concepts' }), entry('c.md', { type: 'People' }), entry('d.md', { type: 'person' })]);
    expect(lists.map(([label, list]) => [label, list.length])).toEqual([['Concepts', 2], ['People', 2]]);
  });
  it('groups by type, Personal’s first, then any other, and finds the index nearest the root', () => {
    expect(byType(notes).map(([label, list]) => [label, list.map((n) => n.title)])).toEqual([
      ['Concepts', ['10 rules', 'Resulting', '9 lives']], ['People', ['Ana Novak']], ['Market insights', ['Odd']]]);
    expect(byType(notes, { by: 'title', reversed: false })[0][1].map((n) => n.title)).toEqual(['9 lives', '10 rules', 'Resulting']);
    expect(indexOf(notes)?.path).toBe('index.md');
  });
  it('runs either sort the other way round, said as it runs', () => {
    const meetings = [entry('T/2026-09-10 Kickoff.md', { updated: '2026-10-01' }), entry('T/2026-10-27 Standup.md', { updated: '2026-10-01' }),
      entry('T/2026-10-01 Review.md', { updated: '2026-10-28' })];
    const titles = (by: Order['by'], reversed: boolean) => sorted(meetings, { by, reversed }).map((n) => n.title);
    expect(titles('title', false)).toEqual(['2026-09-10 Kickoff', '2026-10-01 Review', '2026-10-27 Standup']);
    expect(titles('title', true)).toEqual(['2026-10-27 Standup', '2026-10-01 Review', '2026-09-10 Kickoff']);
    expect(titles('updated', false)).toEqual(['2026-10-01 Review', '2026-09-10 Kickoff', '2026-10-27 Standup']);
    expect(titles('updated', true)).toEqual(['2026-09-10 Kickoff', '2026-10-27 Standup', '2026-10-01 Review']); // a tie stays A→Z
    expect(byType(notes, { by: 'title', reversed: true })[0][1].map((n) => n.title)).toEqual(['Resulting', '10 rules', '9 lives']);
    expect([[false, 'updated'], [true, 'updated'], [false, 'title'], [true, 'title']].map(([reversed, by]) => direction({ by, reversed } as Order)))
      .toEqual(['Newest first', 'Oldest first', 'A→Z', 'Z→A']);
  });
});

describe('the outline', () => {
  const levels = (md: string, title: string) => outlined(outline(md), title).map((h) => `${h.depth}:${h.text}`);
  it('lists H1 to H3, each indented below the highest level there', () => {
    expect(levels('# Monday\n## Calls\n### Ana\n#### Detail\n# Tuesday\n', 'Week')).toEqual(['0:Monday', '1:Calls', '2:Ana', '0:Tuesday']);
    expect(levels('## Notes\n### One\n## Next\n', 'Week')).toEqual(['0:Notes', '1:One', '0:Next']); // as it was
  });
  it('leaves out an opening H1 that repeats the title, a meeting’s too, but no other heading that does', () => {
    expect(levels('# Resulting\n## Why\n## How\n', 'resulting')).toEqual(['0:Why', '0:How']);
    expect(levels('Intro.\n\n# Résumé\n## Why\n', 'Résumé')).toEqual(['0:Why']); // text before it, still the opening heading; a title decomposed, as a Mac's file names
    expect(levels('# Sync: Q4 plan\n## Summary\n## Notes\n## Transcript\n', '2026-10-27 Sync- Q4 plan')).toEqual(['0:Summary', '0:Notes', '0:Transcript']);
    expect(levels('# Standup\n## Summary\n', '2026-10-27 Standup notes')).toEqual(['0:Standup', '1:Summary']); // another title
    expect(levels('## Resulting\n## Why\n', 'Resulting')).toEqual(['0:Resulting', '0:Why']); // an H2
    expect(levels('# Week\n# Resulting\n## Why\n', 'Resulting')).toEqual(['0:Week', '0:Resulting', '1:Why']); // not the opening one
    expect(levels('# C++\n## Templates\n', 'C')).toEqual(['0:C++', '1:Templates']);
    expect(levels('# C#\n## Async\n', 'C-')).toEqual(['0:Async']); // `#` is `-` in a file name
    expect(outlined([], 'Empty')).toEqual([]);
  });
});

describe('a change', () => {
  it('keeps the hunks and tells added, removed and kept lines apart', () => {
    expect(diffLines('diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n kept\n-old\n+new\n')).toEqual([
      { kind: 'hunk', text: '@@ -1,2 +1,2 @@' }, { kind: 'ctx', text: ' kept' }, { kind: 'del', text: '-old' }, { kind: 'add', text: '+new' }]);
  });
});

describe('checkboxes, Obsidian’s and the Things theme’s alternate ones', () => {
  const ctx = { vault: 1, resolve: () => null };
  const boxes = (html: string) => [...html.matchAll(/<li class="task" data-task="([^"]*)">\s*(?:<p>)?<span class="task-box (\w+)" data-task="[^"]*" role="img" aria-label="([^"]*)"/g)]
    .map((m) => [m[1], m[2], m[3]]);

  it('draws each box by its character, [ ] and [x] too, since notes keep no <input>', () => {
    const md = '- [ ] open\n- [x] done\n- [/] half\n- [-] dropped\n- [>] moved to Monday\n- [<] scheduled\n- [!] important\n- [?] ask Ana\n'
      + '- [*] star\n- ["] quote\n- [i] info\n- [S] savings\n- [I] idea\n- [p] pro\n- [c] con\n- [f] fire\n- [k] key\n- [w] win\n- [u] up\n'
      + '- [d] down\n- [l] place\n- [b] bookmark\n- [D] draft\n- [P] open PR\n- [M] merged\n- [z] something else\n';
    const html = noteHtml(md, ctx);
    expect(boxes(html)).toEqual([
      [' ', 'open', 'To do'], ['x', 'done', 'Done'], ['/', 'half', 'Half done'], ['-', 'icon', 'Cancelled'], ['&gt;', 'icon', 'Forwarded'],
      ['&lt;', 'icon', 'Scheduling'], ['!', 'icon', 'Important'], ['?', 'badge', 'Question'], ['*', 'icon', 'Star'], ['&quot;', 'badge', 'Quote'],
      ['i', 'badge', 'Information'], ['S', 'badge', 'Savings'], ['I', 'icon', 'Idea'], ['p', 'icon', 'Pro'], ['c', 'icon', 'Con'],
      ['f', 'icon', 'Fire'], ['k', 'icon', 'Key'], ['w', 'icon', 'Win'], ['u', 'icon', 'Up'], ['d', 'icon', 'Down'],
      ['l', 'icon', 'Location'], ['b', 'icon', 'Bookmark'], ['D', 'icon', 'Draft pull request'], ['P', 'icon', 'Open pull request'],
      ['M', 'icon', 'Merged pull request'], ['z', 'done', 'Checked'],
    ]);
    expect(html).not.toContain('[&gt;]');
    expect(html).not.toContain('<input');
  });

  it('keeps the text after the box as Markdown, wikilinks included, in tight, loose and nested lists', () => {
    const html = noteHtml('- [>] **Call** [[Ana]] about *it*\n  - [!] nested\n\n- [?] loose\n\n  more\n', ctx);
    expect(html).toContain('<span class="task-box icon" data-task="&gt;" role="img" aria-label="Forwarded" title="Forwarded"></span><strong>Call</strong> ');
    expect(html).toContain('<em>it</em>');
    expect(html).toContain('<li class="task" data-task="!">');
    expect(html).toContain('<li class="task" data-task="?"><p><span class="task-box badge" data-task="?"');
    expect(html).toContain('<p>more</p>');
  });

  it('draws an empty item’s box, as a daily template has them, and keeps a numbered list’s numbers', () => {
    expect(boxes(noteHtml('- [ ] \n- [ ] \n- [>]\n', ctx))).toEqual([[' ', 'open', 'To do'], [' ', 'open', 'To do'], ['&gt;', 'icon', 'Forwarded']]);
    const html = noteHtml('1. [>] first\n2. [ ] second\n', ctx);
    expect(html).toMatch(/^<ol>\n<li class="task" data-task="&gt;"><span class="task-box icon"/);
    expect(boxes(html).map((b) => b[0])).toEqual(['&gt;', ' ']);
  });

  it('leaves alone what isn’t a list item’s box', () => {
    const html = noteHtml('[>] not in a list\n\n- a [>] later on\n- [>]no space\n- [>]**b**\n- [>]`x`\n- [>][[Ana]]\n- [ab] two letters\n\n```\n- [>] code\n```\n', ctx);
    expect(html).not.toContain('task-box');
    expect(html).toContain('[&gt;] not in a list');
    expect(html).toContain('- [&gt;] code');
  });
});

describe('the changelog', () => {
  it('Show older pressed while the log loads again is the day before the one that brings, kept under it', async () => {
    // CI run 43084524536: Changes pressed again, then Show older on the log still shown. The reload landed first and
    // replaced the log; the older day, asked of the log it replaced, was dropped, and Show older did nothing.
    const asked: { path: string; answer: (v: unknown) => void }[] = [];
    vi.mocked(api.get).mockImplementation((path) => new Promise((answer) => asked.push({ path, answer })) as never);
    const day = (to: string, older: string | null, ...ids: number[]) =>
      ({ from: '', to, older, entries: ids.map((id) => ({ kind: 'lint', id, at: to })) }) as never;
    knowledge.pick('all');
    const first = knowledge.loadLog();
    asked.shift()!.answer(day('t1', 'o1', 1));
    await first;
    const reload = knowledge.loadLog(); // Changes again: the log shown stays meanwhile
    const older = knowledge.loadOlder();
    await Promise.resolve();
    expect(asked.map((a) => a.path)).toEqual(['/ingest/changelog']); // not yet the older day of what's going
    asked.shift()!.answer(day('t2', 'o2', 2, 1));
    await reload;
    await vi.waitFor(() => expect(asked.map((a) => a.path)).toEqual(['/ingest/changelog?before=o2']));
    asked.shift()!.answer(day('o2', null, 0));
    await older;
    expect(knowledge.log).toMatchObject({ to: 't2', older: null, entries: [{ id: 2 }, { id: 1 }, { id: 0 }] });
  });

  it('a reload answered after a newer one is dropped: the log is the newer one', async () => {
    const asked: ((v: unknown) => void)[] = [];
    vi.mocked(api.get).mockImplementation(() => new Promise((answer) => asked.push(answer)) as never);
    const day = (to: string) => ({ from: '', to, older: null, entries: [] }) as never;
    knowledge.pick('all');
    const [first, second] = [knowledge.loadLog(), knowledge.loadLog()];
    asked[1](day('newer'));
    await second;
    asked[0](day('older'));
    await first;
    expect(knowledge.log).toMatchObject({ to: 'newer' });
  });
});

describe('the note’s colophon (#118)', () => {
  const article = (title: string | null, more: Partial<NoteSource> = {}): NoteSource =>
    ({ kind: 'article', vault_id: null, path: null, document_id: `d-${title}`, title, highlight: null, gone: false, at: '2026-12-01T10:00:00Z', ...more });
  const daily: NoteSource = { kind: 'note', vault_id: 1, path: 'Daily/2026-12-01.md', document_id: null, title: '2026-12-01', highlight: null, gone: false, at: '2026-12-01T09:00:00Z' };

  it('tags: the frontmatter’s, then the section’s, once each whatever the case, without #', () => {
    expect(tagsOf(['Examples', 'decisions'], ['#examples, #More', '#decisions #new'])).toEqual(['Examples', 'decisions', 'More', 'new']);
    expect(tagsOf([], ['#a,#b', '#A'])).toEqual(['a', 'b']);
    expect(tagsOf(['x'], [])).toEqual(['x']);
  });

  it('sources: every item of the Source section in order, a matched one with its record, unmatched records after', () => {
    const records = [article('An Example Article', { author: 'A. Writer', site: 'example.org' }), daily, article('Not in the list')];
    const rows = sourceRows(['[[Other note]]', 'An  example article — A. Writer', 'From 2026-12-01'], ['raw/import.md'], true, records);
    expect(rows).toEqual([
      { item: '[[Other note]]', markdown: true, record: null },
      { item: 'An  example article — A. Writer', markdown: true, record: records[0] }, // case and spaces folded
      { item: 'From 2026-12-01', markdown: true, record: daily }, // a note's record by its file's name
      { item: null, markdown: false, record: records[2] },
    ]);
  });

  it('sources: the frontmatter’s only without a Source heading, as text; a record without a title matches nothing', () => {
    const untitled = article(null);
    expect(sourceRows(null, ['A made-up book', 42], false, [untitled])).toEqual([
      { item: 'A made-up book', markdown: false, record: null }, { item: '42', markdown: false, record: null }, { item: null, markdown: false, record: untitled }]);
    expect(sourceRows(null, 'A single source', false, [])).toEqual([{ item: 'A single source', markdown: false, record: null }]);
    expect(sourceRows(null, undefined, false, [])).toEqual([]);
    // A Source heading the note still shows in its text (its sections not hidden): the records alone, not the frontmatter.
    const gone = article('Gone', { gone: true });
    expect(sourceRows(null, ['raw/import.md'], true, [gone])).toEqual([{ item: null, markdown: false, record: gone }]);
  });

  it('knows a Source heading by a line of its own, any case, CRLF too', () => {
    expect(hasSourceHeading('Text.\n### Sources\n- A\n')).toBe(true);
    expect(hasSourceHeading('Text.\r\n###  source ##\r\n')).toBe(true);
    expect(hasSourceHeading('#### Source\n## Sources\nOpen source\n')).toBe(false);
  });

  it('related: the notes its wikilinks resolve to in this vault, to leave out of Linked from', () => {
    const links = [{ target: 'Note one', path: 'Wiki/Note one.md' }, { target: 'Missing', path: null }, { target: 'Far', path: 'X.md', vault: 'Other', vault_id: 2 }];
    expect(relatedKeys(['[[Note one|the first]] and [[Missing]]', '[[Note one#Part]]', '[[Far]]'], links, 1)).toEqual(new Set(['1:Wiki/Note one.md']));
  });
});
