// Knowledge: your vaults' notes (loam/notes.py) in one page. Pure helpers here, so they're tested on their own
// (knowledge.test.ts): where a hash points, a note's body without its frontmatter, the folder tree, the typed lists,
// and a note's Markdown with Obsidian's wikilinks and embeds as links into loam. The page itself is
// components/Knowledge.svelte; its data, lib/knowledge.svelte.ts.

import DOMPurify from 'dompurify';
import { Marked, Renderer, type Token, type Tokens } from 'marked';
import { SANITIZE } from './markdown';
import { kindOf, TASK, taskHtml, taskName } from './tasks';

export type Vault = {
  id: number; name: string; tag: string | null; branch: string | null; head: string | null; note_count: number; health: string;
  source_level: 'standard' | 'restricted' | 'private'; level: 'read' | 'write'; conflicts: string[]; append_only: string[];
  obsidian_vault?: string | null; // the name Obsidian knows it by: what a link from another vault gives
  local?: boolean; // notes kept in loam (ADR 0072), with no git host
  agent_reads?: boolean; // an agent may read it now (yours alone): Ask an agent shows (#90)
  chief_reads?: boolean | null; // your chief of staff may read it now, null with none (yours alone): Change… is on (#87)
  generated_indexes?: string[]; // the index notes loam generates: no change in place
  lint_paths?: string[]; // where the curator's notes go (loam/lint.py): the files at a lint path's top are its hubs
};
/** A note's link: a wikilink, or (with `vault`) a link into a vault by its Obsidian name, `vault_id` the vault
 *  in loam it reaches, or null. `path` the note it resolves to, or null. */
export type Link = { target: string; path: string | null; vault?: string; vault_id?: number | null };
export type Entry = {
  path: string; title: string; type: string | null; tags: string[]; aliases?: string[]; updated: string | null; etag: string; conflict: boolean; hidden?: boolean;
  private?: boolean | null; // #private (yours alone; null for your hidden note's)
};
export type Note = Entry & {
  vault_id: number; frontmatter: Record<string, unknown>; frontmatter_invalid: boolean; truncated: boolean;
  body: string; // the whole file, frontmatter too (what a write takes back)
  text: string; // after the frontmatter, by the server's one rule: what the page renders
  links: Link[]; embeds: { target: string; path: string | null }[];
  backlinks: { path: string; title: string; vault_id: number }[]; // another vault's notes too
  provenance: 'owner' | 'agent' | 'unknown'; last_commit: { author: string; at: string } | null;
};
export type Change = { sha: string; at: string; author: string; provenance: string; agent: string | null; run_id: number | null; message: string | null; paths: string[] };

// --- what came of a source: an article's receipt, the changelog's groups, a Reader list row ---------------------

/** A note a curator's run wrote for a source: its title and type as they are now, whether the run added it or updated
 *  it, its one sentence on what changed (none from a run before an earlier change), and the run's last commit to it. */
export type FiledNote = { vault_id: number; path: string; title: string; type: string | null; created: boolean; changed: string | null; commit: string; highlights: string[] };
export type Outcome = 'filed' | 'skipped' | 'review' | 'dismissed';
/** A source a run reported (loam.ingest's filing_json): an article (`document_id`, the vault it went to) or a note. */
export type Filing = {
  id: number; job: string; agent: string | null; run_id: number; at: string; outcome: Outcome; reason: string | null; resolved_at: string | null;
  source: { kind: 'article' | 'note'; vault_id: number; path: string | null; document_id: string | null; title: string | null; type: string | null };
  notes: FiledNote[];
};
/** A problem a vault lint's run sent you, waiting (`review`) or as you resolved it. */
export type LintAsk = {
  id: number; path: string; title: string; type: string | null; rule: string; reason: string | null; outcome: 'review' | 'filed' | 'dismissed'; resolved_at: string | null;
};
/** A vault lint's pass (loam.vault_lint's passes): one run's report on its vault, counted, each note it changed once
 *  (with the rules of the problems it fixed there and its sentences, joined), and what it asked you. */
export type LintPass = {
  id: number; job_id: number; run_id: number; vault_id: number; agent: string | null; at: string; fixed: number; skipped: number;
  notes: (Omit<FiledNote, 'highlights'> & { rules: string[] })[]; review: LintAsk[];
};
/** A day of the changelog: each source a run reported, each vault lint's pass, and each commit no report accounts for.
 *  `older`: the next page's end. */
export type LogEntry = ({ kind: 'source' } & Filing) | ({ kind: 'lint' } & LintPass) | ({ kind: 'commit'; vault_id: number } & Change);
export type Changelog = { from: string; to: string; entries: LogEntry[]; older: string | null };
/** What the curator's latest report on an article said came of it, as its Reader list row says it. */
export type Added = { outcome: Outcome; resolved_at: string | null; created: number; updated: number };

/** Where Needs you is, to resolve what a run asked you about a source of this vault: Knowledge → Changes, in a scope
 *  that shows it. */
export const needsHref = (vault: number) => `#/knowledge/needs/${vault}`;

/** What became of a source: waiting for you, or what the run (or you, resolving it) decided. */
export const outcomeLabel = (f: Pick<Filing, 'outcome' | 'resolved_at'>): string =>
  ({ review: 'Needs you', skipped: 'Nothing to file', dismissed: 'Dismissed', filed: f.resolved_at ? 'You filed it' : 'Filed' })[f.outcome];

/** A lint rule as words: `not_in_index` is "not in index". */
export const ruleLabel = (rule: string) => rule.replace(/_/g, ' ');

/** A vault lint's pass, counted: "Fixed 6, 2 need you, 3 skipped", and those you've resolved since. */
export function passLabel(p: Pick<LintPass, 'fixed' | 'skipped' | 'review'>): string {
  const waiting = p.review.filter((r) => r.outcome === 'review').length, resolved = p.review.length - waiting;
  const parts = [p.fixed ? `fixed ${p.fixed}` : '', waiting ? `${waiting} ${waiting === 1 ? 'needs' : 'need'} you` : '', p.skipped ? `${p.skipped} skipped` : '',
    resolved ? `${resolved} resolved` : ''].filter(Boolean).join(', ');
  return parts ? parts[0].toUpperCase() + parts.slice(1) : 'Nothing found';
}

/** A note a pass changed, as the changelog says it: "Updated · concept · fixed: broken link, shape". */
export const passNoteLabel = (n: LintPass['notes'][number]) =>
  [madeLabel(n), n.rules.length ? `fixed: ${n.rules.map(ruleLabel).join(', ')}` : ''].filter(Boolean).join(' · ');

/** The changelog once you've resolved a question in Needs you: the source, or the pass's problem, says what you decided. */
export function resolvedIn(entries: LogEntry[], kind: 'source' | 'lint', id: number, outcome: 'filed' | 'dismissed', at: string): LogEntry[] {
  return entries.map((e) => {
    if (kind === 'source' && e.kind === 'source' && e.id === id) return { ...e, outcome, resolved_at: at };
    if (kind === 'lint' && e.kind === 'lint' && e.review.some((r) => r.id === id)) return { ...e, review: e.review.map((r) => (r.id === id ? { ...r, outcome, resolved_at: at } : r)) };
    return e;
  });
}

/** A note a run wrote, as the receipt and the changelog name what it did: "Added · concept". */
export const madeLabel = (n: Pick<FiledNote, 'created' | 'type'>) => [n.created ? 'Added' : 'Updated', n.type].filter(Boolean).join(' · ');

/** An article's list row once a run reported it: "Added 1 note, updated 2", with "Needs you" while a question waits. */
export function addedLabel(a: Added): string {
  const notes = (n: number) => `${n} note${n === 1 ? '' : 's'}`;
  const made = a.created && a.updated ? `Added ${notes(a.created)}, updated ${a.updated}` : a.created ? `Added ${notes(a.created)}` : a.updated ? `Updated ${notes(a.updated)}` : '';
  return made ? [made, a.outcome === 'review' ? 'Needs you' : ''].filter(Boolean).join(' · ') : outcomeLabel(a);
}

/** Where a source opens: an article in the Reader, a note in Knowledge. */
export const sourceHref = (s: Filing['source']) => (s.document_id ? `#/reader/${s.document_id}` : noteHref(s.vault_id, s.path ?? ''));

/** Where a note came from (loam.ingest.sources): an article of your reading, with the highlight the note came from
 *  while it's there, or a note of yours; `gone` once it isn't. Its title is the open web's or a note's: text. An
 *  article's `author` and `site` as its byline has them (null when unknown or gone; a note's always null). */
export type NoteSource = {
  kind: 'article' | 'note'; vault_id: number | null; path: string | null; document_id: string | null; title: string | null; highlight: string | null;
  gone: boolean; at: string; author?: string | null; site?: string | null;
};

/** A note's source, as its view says it: "From your reading: <article>" or "From your notes: <path>", with where it opens
 *  (an article in the Reader, at its highlight when the note came from one; a note in Knowledge), none once it's gone. */
export function backTo(s: NoteSource): { label: string; name: string; href: string | null; gone: string } {
  return s.kind === 'article'
    ? { label: 'From your reading', name: s.title || 'An article', href: s.gone ? null : `#/reader/${s.document_id}${s.highlight ? `?h=${s.highlight}` : ''}`, gone: 'no longer in your library' }
    : { label: 'From your notes', name: s.path ?? '', href: s.gone ? null : noteHref(s.vault_id ?? 0, s.path ?? ''), gone: 'no longer in the vault' };
}

// --- the note's colophon (#118) ------------------------------------------------------------------------------------
// What the note page shows after the note: who changed it last, its sources, tags, related notes and backlinks, where it
// is. Its closing sections (lib/noteedit `partsOf`, `closingSections`) are read here only while they're out of the text.

/** Tagged: the frontmatter's tags, then the `#tags` of its Tags section, once each whatever the case (the first
 *  spelling kept), without their `#`. Both, so hiding the section never loses a tag. */
export function tagsOf(front: string[], items: string[]): string[] {
  const seen = new Set<string>();
  return [...front, ...items.flatMap((i) => i.match(/#[^\s#,]+/g) ?? [])].map((t) => t.replace(/^#/, '').trim())
    .filter((t) => t && !seen.has(t.toLowerCase()) && !!seen.add(t.toLowerCase()));
}

/** A row of Sources: an item of the note's own list (`markdown`: its Source section's, rendered as the note is; else a
 *  frontmatter value, as text) with the record whose name it contains, or a record no item named (`item` null). */
export type SourceRow = { item: string | null; markdown: boolean; record: NoteSource | null };

const folded = (s: string) => s.toLowerCase().replace(/\s+/g, ' ').trim();

/** Sources: the note's own list first, every item of it, in order: its Source section's items (`items`, while its
 *  closing sections are out of the text), or, only when its text has no `### Source(s)` heading at all (`heading`), its
 *  frontmatter's `sources`, which are often raw. An item that contains a record's name (an article's title, a note's
 *  file name) carries that record, for its link back. Then each record no item named, as `backTo` names it.
 *  staff-engineer: "contains the name" can put a Reader link on an item that only looks like it (a very short title);
 *  nothing is hidden by it. Matching wikilink targets and Reader ids only is the upgrade if it bites. */
export function sourceRows(items: string[] | null, frontSources: unknown, heading: boolean, records: NoteSource[]): SourceRow[] {
  const own: [string, boolean][] = heading ? (items ?? []).map((i) => [i, true])
    : (Array.isArray(frontSources) ? frontSources : [frontSources]).map(plain).filter(Boolean).map((i) => [i, false]);
  const name = (r: NoteSource) => folded((r.kind === 'article' ? r.title : r.path && fileName(r.path)) ?? '');
  const left = [...records];
  const rows = own.map(([item, markdown]): SourceRow => {
    const at = left.findIndex((r) => name(r) !== '' && folded(item).includes(name(r)));
    return { item, markdown, record: at < 0 ? null : left.splice(at, 1)[0] };
  });
  return [...rows, ...left.map((record) => ({ item: null, markdown: false, record }))];
}

/** A note's text has a `### Source` or `### Sources` heading: its own list of sources, which the frontmatter's give way to. */
export const hasSourceHeading = (text: string) => /^###[ \t]+sources?[ \t#]*\r?$/im.test(text);

/** The notes a Related section links to, as `this vault's id:path`: its wikilinks' targets, resolved as the server
 *  resolved the note's links. */
export function relatedKeys(items: string[], links: Link[], vault: number): Set<string> {
  const out = new Set<string>();
  for (const item of items) {
    for (const m of item.matchAll(new RegExp(WIKILINK.source.slice(1), 'g'))) {
      const path = links.find((l) => !l.vault && l.target === m[2].trim())?.path;
      if (path) out.add(`${vault}:${path}`);
    }
  }
  return out;
}

// --- where a hash points ---------------------------------------------------------------------------------------------

export type Route =
  | { view: 'list'; needs?: number }
  | { view: 'note'; vault: number; path: string; heading: string | null; chat?: string }
  | { view: 'diff'; vault: number; sha: string; path: string };

/** #/knowledge, a note at #/knowledge/<vault>/n/<path, escaped>[?h=<heading>], a change at #/knowledge/<vault>/c/<sha>/<path>;
 *  #/knowledge/needs/<vault> is the list at Changes' Needs you, for a question about a source of that vault (where a
 *  receipt's or the changelog's question is resolved). */
export function routeOf(hash: string): Route {
  const needs = hash.match(/^#\/knowledge\/needs\/(\d+)$/);
  if (needs) return { view: 'list', needs: Number(needs[1]) };
  const note = hash.match(/^#\/knowledge\/(\d+)\/n\/([^?]+)(?:\?h=(.+)|\?chat=([0-9A-HJKMNP-TV-Z]{26}))?$/);
  if (note) return { view: 'note', vault: Number(note[1]), path: decode(note[2]), heading: note[3] ? decode(note[3]) : null, ...(note[4] ? { chat: note[4] } : {}) };
  const diff = hash.match(/^#\/knowledge\/(\d+)\/c\/([0-9a-f]{40})\/(.+)$/);
  if (diff) return { view: 'diff', vault: Number(diff[1]), sha: diff[2], path: decode(diff[3]) };
  return { view: 'list' };
}

function decode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

export const noteHref = (vault: number, path: string, heading?: string | null) =>
  `#/knowledge/${vault}/n/${encodeURIComponent(path)}${heading ? `?h=${encodeURIComponent(heading)}` : ''}`;
/** The note with the panel of a chat about a passage of it open, the passage marked. */
export const passageHref = (vault: number, path: string, chat: string) => `#/knowledge/${vault}/n/${encodeURIComponent(path)}?chat=${chat}`;
export const diffHref = (vault: number, sha: string, path: string) => `#/knowledge/${vault}/c/${sha}/${encodeURIComponent(path)}`;
export const fileUrl = (vault: number, path: string) => `/ui/api/vaults/${vault}/files/${path.split('/').map(encodeURIComponent).join('/')}`;
export const noteUrl = (vault: number, path: string) => `/vaults/${vault}/notes/${path.split('/').map(encodeURIComponent).join('/')}`;

// --- a note's text -----------------------------------------------------------------------------------------------------

/** A frontmatter value as plain text: a list's items joined, an object's JSON, nothing for null. */
export const plain = (v: unknown): string =>
  v === null || v === undefined ? '' : Array.isArray(v) ? v.map(plain).filter(Boolean).join(', ') : typeof v === 'object' ? JSON.stringify(v) : String(v);

/** The id a heading's anchor gets: its text, lower case, words joined by '-'; `h-` before it, so no id is a document
 *  property's name. Not unique on its own: `anchors` makes it so. */
export const slug = (text: string): string =>
  'h-' + (text.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'section');

export type Heading = { level: number; text: string; id: string };

/** A heading's text as read: its words, a link's label and code, never a link's address. */
function words(tokens: Token[] | undefined): string {
  return (tokens ?? []).map((t) => {
    if (t.type === 'wikilink') return (t as unknown as { alias: string; target: string }).alias || (t as unknown as { target: string }).target;
    if (t.type === 'crm') return 'contact';
    return 'tokens' in t && t.tokens ? words(t.tokens as Token[]) : 'text' in t ? String(t.text) : '';
  }).join('');
}

/** Every heading of the lexed note, in order, each given its id (`-2`, `-3`… for a repeat): the one place ids are made, so
 *  the anchors in the text and the outline's links always agree, and no two are alike. */
function anchors(tokens: Token[], walk: (tokens: Token[], fn: (t: Token) => void) => void): Heading[] {
  const used = new Set<string>();
  const out: Heading[] = [];
  walk(tokens, (t) => {
    if (t.type !== 'heading') return;
    const h = t as Tokens.Heading & { id?: string };
    const text = words(h.tokens).trim();
    const base = slug(text);
    let id = base;
    for (let n = 2; used.has(id); n++) id = `${base}-${n}`; // free of every id given, a "Notes 2" heading's own too
    used.add(id);
    h.id = id;
    out.push({ level: h.depth, text, id });
  });
  return out;
}

// --- Markdown with Obsidian's links ------------------------------------------------------------------------------------

export type Context = {
  vault: number;
  /** A wikilink's target → the note it resolves to (loam/notes.py, Obsidian's rule), or null: no such note. */
  resolve: (target: string) => string | null;
  /** An embed's target → the note it resolves to, or null (a file, or nothing). */
  embed?: (target: string) => string | null;
  /** A link into a vault by its Obsidian name (`vaultLink`'s) → the note it reaches in loam, with that vault's tag
   *  colour, or null: no such vault here, or no such note in it. */
  across?: (vault: string, file: string) => { vault: number; path: string; badge?: string | null } | null;
  /** For a public share link's page (`shareHtml`): nothing that leads into loam or Obsidian. */
  share?: boolean;
};

/** An `obsidian://open?vault=…&file=…` address's vault and note, decoded, exactly as loam/integrations/vault.py's
 *  vault_link reads them: percent-decoding only, never a form's (`+` is a plus, as Obsidian's encodeURIComponent means
 *  it), a parameter given twice counting the first time, empty or not. Null for any other address. */
export function vaultLink(href: string): { vault: string; file: string } | null {
  const m = /^obsidian:\/\/open\?([^#]*)/i.exec(strip(href));
  if (!m) return null;
  const params = new Map<string, string>();
  for (const pair of m[1].split('&')) {
    const at = pair.indexOf('=');
    const key = unquote(at < 0 ? pair : pair.slice(0, at));
    if (!params.has(key)) params.set(key, unquote(at < 0 ? '' : pair.slice(at + 1)));
  }
  const vault = strip(params.get('vault') ?? '').normalize('NFC'), file = strip(params.get('file') ?? '');
  return vault && file && [...vault].length <= 200 && [...file].length <= 1000 ? { vault, file } : null;
}

const strip = (s: string) => s.replace(/^[ \t\n\r\f\v]+|[ \t\n\r\f\v]+$/g, ''); // vault.py's SPACES

/** Python's unquote: each run of %XX as UTF-8 bytes (a bad sequence U+FFFD), anything else as it is, `+` included. */
const unquote = (s: string) =>
  s.replace(/(?:%[0-9a-f]{2})+/gi, (run) => new TextDecoder().decode(Uint8Array.from(run.slice(1).split('%'), (h) => parseInt(h, 16))));

/** The Markdown link into another vault for a note there: Obsidian's URI, the path without `.md`, every part
 *  encoded (brackets too, so no Markdown reader ends the address early), the title as its text. */
export function vaultLinkMd(vault: string, path: string, title: string): string {
  const enc = (s: string) => encodeURIComponent(s).replace(/[()]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
  return `[${title.replace(/([\\[\]])/g, '\\$1')}](obsidian://open?vault=${enc(vault)}&file=${enc(path.replace(/\.md$/i, ''))})`;
}

/** What starts a `[[` completion's target that's a link into another vault (lib/across): a private-use character,
 *  which nobody types. */
export const ACROSS = '\uE193';

/** The addresses a note's HTML may link to: DOMPurify's own list, and Obsidian's `open` alone. Never any other
 *  Obsidian action (`new` with `overwrite`, a plugin's `advanced-uri` running a command): a note is anyone's text, and
 *  a browser told to always allow Obsidian's links would run it on a click. */
export const URIS = /^(?:(?:(?:f|ht)tps?|mailto|tel|callto|sms|cid|xmpp|matrix):|obsidian:\/\/open\?|[^a-z]|[a-z+.\-]+(?:[^a-z+.\-:]|$))/i;

const WIKILINK = /^(!?)\[\[([^[\]|#^\n]+)([#^][^[\]|\n]*)?(?:\|([^[\]\n]*))?\]\]/;
const CRM = /^\[CRM:([0-9A-HJKMNP-TV-Z]{26})\]/;
const IMAGE = /\.(png|jpe?g|gif|webp|avif)$/i;
const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

/** Where an embed's file is: the path written, or by its name alone in Attachments/, where Obsidian puts them. */
export const attachment = (target: string) => (target.includes('/') ? target : `Attachments/${target}`);

/** A path with a `.`, `..` or empty part: one that climbs out, or isn't in the vault as written. */
const climbs = (path: string) => path.split('/').some((p) => p === '.' || p === '..' || p === '');

/** A Markdown image's address (`![](Attachments/x.png)`) as the path of an image in the note's vault, by the
 *  embeds' rule (`attachment`); its parts percent-decoded, as Obsidian writes a space `%20`. Null for an address of its
 *  own (a scheme: the web's, `data:`, `obsidian:`), an absolute one (`/…`, `//host`, `\…`), one with a query or a
 *  fragment, a path with a `.`, `..` or empty part or a backslash, and a file that isn't an image by its name. The
 *  server checks the path again, and the file (loam/notes.py `embedded`). staff-engineer: a path relative to the
 *  note's folder (Obsidian's "relative path to file" format, `../Attachments/x.png`) is left out as climbing, as an
 *  embed's is; resolving it would need the note's path here. */
export function imagePath(href: string): string | null {
  if (/^[a-z][a-z\d+.-]*:|^[/\\]|[?#]/i.test(href)) return null;
  let path: string;
  try {
    path = decodeURIComponent(href);
  } catch { // a lone `%`: no address
    return null;
  }
  return IMAGE.test(path) && !climbs(path) && !path.includes('\\') ? attachment(path) : null;
}

/** The app's CSP for images, and for audio and video (it sets no media-src: default-src's), word for word as
 *  loam/auth.py's `content_security_policy` sets them (tests/test_auth.py keeps them one). */
const IMG_SRC = "'self' data:";
const MEDIA_SRC = "'self'";

/** Whether the page loads from this address under the CSP's sources (IMG_SRC unless said): one of its schemes (`data:`),
 *  or, for 'self', a relative address (not `//host`, nor `\\host`, which a browser reads as one). Tabs and line breaks
 *  are left out first, and leading spaces and control characters, as a browser leaves them out of an address. An
 *  absolute address of loam's own origin counts as another's. The address as the browser reads it, its character
 *  references decoded: a Markdown image's that has one is judged again in the DOM (`loading`). */
export function loads(href: string, sources = IMG_SRC): boolean {
  const url = href.replace(/[\t\n\r]/g, '').replace(/^[\0- ]+/, '');
  const scheme = /^([a-z][a-z\d+.-]*:)/i.exec(url)?.[1].toLowerCase();
  return scheme ? sources.split(' ').includes(scheme) : sources.split(' ').includes("'self'") && !/^[/\\]{2}/.test(url);
}

/** Whether the page loads an `<img>`'s `src` (`loads`), read with each `%5C` as the `\` it was too: marked
 *  writes a Markdown image's `\\host/x.png` as `%5C%5Chost/x.png`, which the browser reads as a path of loam's, a broken
 *  image; judged as written, `\\host`, it's another's, and the DOM pass makes it a link, as the renderer did before
 *  It only ever refuses more: a link where an image of loam's own might have been. */
export const imageLoads = (src: string): boolean => loads(src) && loads(src.replace(/%5C/gi, '\\'));

const SVG = 'http://www.w3.org/2000/svg';
/** An SVG attribute's CSS `url(…)` that isn't the document's own `#id` (a `fill`, `stroke`, `mask`, `clip-path`,
 *  `marker-*` or `cursor` to another document, which the browser fetches as an image), an `image-set(…)` (and
 *  `-webkit-image-set(…)`, whose addresses need no `url(`), or a CSS escape, which could spell either. staff-engineer:
 *  the escape rule reads every attribute, not only CSS ones, so an SVG `aria-label`, `font-family` or `<a href>` with a
 *  `\` is left out too, as is an `image-set` of the note's own `#id`; accepted, as it only ever removes. */
const SVG_URL = /url\((?!\s*['"]?#)|image-set\(|\\/i;
const MEDIA = new Set(['video', 'audio', 'source', 'track']); // their `src` is media-src's; a <picture>'s <source srcset> an image's

/** The reading view's sanitised HTML as the page's CSP loads it: every attribute DOMPurify keeps that fetches,
 *  read in the DOM, so what's judged is what the browser reads, its character references decoded and a malformed or
 *  unclosed tag repaired. An `<img>` (or `<image>`, which the parser makes one) of the vault (`imagePath`, a Markdown
 *  image's rule) is the vault's file; one whose `src` the CSP refuses is a link to that address, its alt (or the address)
 *  the link's words, its title and place kept (a Markdown image's too); inside a link, only the words. Any other refused address is left
 *  out: a `srcset` with one, a `poster`, a `background`, audio's and video's `src`, SVG's `<image>` and `<feImage>`
 *  `href`, and any SVG attribute with a `url(…)` to another document (`SVG_URL`). staff-engineer: a `srcset`'s addresses are read as its words between spaces and commas, so a `data:` URL
 *  whose base64 has a `//` after its comma counts as refused, though it loads; never the other way round. An `<img>` with
 *  only a refused `srcset` is left without one: the browser shows its alt. */
function loading(root: DocumentFragment, vault: number) {
  for (const el of root.querySelectorAll('*')) {
    const srcset = el.getAttribute('srcset');
    if (srcset !== null && srcset.split(/[\s,]+/).some((url) => url && !loads(url))) el.removeAttribute('srcset');
    if (el.namespaceURI === SVG) for (const { name, value } of [...el.attributes]) if (SVG_URL.test(value)) el.removeAttribute(name);
    const svgImage = el.namespaceURI === SVG && (el.localName === 'image' || el.localName === 'feImage');
    for (const name of ['poster', 'background', ...(svgImage ? ['href', 'xlink:href'] : [])]) {
      const value = el.getAttribute(name);
      if (value !== null && !loads(value)) el.removeAttribute(name);
    }
    const src = el.getAttribute('src');
    if (src === null) continue;
    if (el.localName !== 'img') {
      if (!loads(src, MEDIA.has(el.localName) ? MEDIA_SRC : IMG_SRC)) el.removeAttribute('src');
      continue;
    }
    const path = imagePath(src);
    if (path) el.setAttribute('src', fileUrl(vault, path));
    else if (!imageLoads(src)) {
      const words = el.getAttribute('alt')?.trim() || src;
      if (el.parentElement?.closest('a')) el.replaceWith(words);
      else {
        const link = el.ownerDocument.createElement('a');
        link.setAttribute('href', src); // DOMPurify passed it as the image's address, by the same URIS a link's is
        // Its title, and a Markdown image's place (noteMarked's `data-src`; raw HTML's is `data-note-src`), so a selection
        // in its words maps to the image's Markdown (lib/passage).
        for (const name of ['title', 'data-src']) {
          const value = el.getAttribute(name);
          if (value !== null) link.setAttribute(name, value);
        }
        link.textContent = words;
        el.replaceWith(link);
      }
    }
  }
}

/** An image of the vault, by its path: on a share link's page only its address and alt, as the server copies it. */
const vaultImage = (ctx: Context, path: string, alt: string, title?: string | null) =>
  ctx.share ? `<img src="${esc(fileUrl(ctx.vault, path))}" alt="${esc(alt)}">`
    : `<img class="embed" src="${esc(fileUrl(ctx.vault, path))}" alt="${esc(alt)}"${title ? ` title="${esc(title)}"` : ''} loading="lazy">`;

type Wikilink = { embed: boolean; target: string; sub: string; alias: string; raw: string };

/** A wikilink's words: its alias, else its target (and the heading it's at). */
const wikiLabel = ({ target, sub, alias }: Wikilink) => alias || (sub && !sub.startsWith('^') ? `${target} › ${sub.slice(1)}` : target);

/** A Markdown image's alt as plain text, never markup: a wikilink its words, an embed nothing, a contact
 *  `contact`, the rest their text; without Obsidian's size (`![dot|300](…)`), as an embed's. */
function altText(tokens: Token[]): string {
  const text = tokens.map((t): string => (t.type === 'wikilink' ? ((t as unknown as Wikilink).embed ? '' : wikiLabel(t as unknown as Wikilink))
    : t.type === 'crm' ? 'contact' : 'tokens' in t && t.tokens ? altText(t.tokens) : 'text' in t ? String(t.text) : '')).join('');
  const bar = text.lastIndexOf('|');
  return bar >= 0 && SIZE.test(text.slice(bar + 1)) ? text.slice(0, bar) : text;
}

/** A note's Markdown as safe HTML (noteHtml's, sanitised as notes and comments are, lib/markdown: notes are anyone's
 *  text), its images as the page's CSP loads them (`loading`), with its headings for the outline. */
export function renderNote(md: string, ctx: Context): { html: string; headings: Heading[] } {
  const { html, headings } = noteParts(md, ctx);
  const root = DOMPurify.sanitize(html, { ...SANITIZE, ALLOWED_URI_REGEXP: URIS, RETURN_DOM_FRAGMENT: true });
  if (!root) return { html: '', headings: [] }; // no <body> to sanitise (e.g. a frameset document): show nothing
  loading(root, ctx.vault);
  const out = root.ownerDocument.createElement('div'); // in the sanitiser's inert document: nothing in it loads
  out.append(root);
  return { html: out.innerHTML, headings };
}

/** A note's Markdown as a public share link's page shows it (ADR 0015 § Notes), sanitised as `renderNote` is: the
 *  note alone, so nothing in it leads into loam or Obsidian. A wikilink, a link into a vault by its Obsidian name and a
 *  contact are their text; an embedded note (or any file but an image) is left out; an image of the vault, embedded or
 *  Markdown's (`imagePath`), is the vault's (`fileUrl`, which the server copies into the link and serves from there),
 *  its alt only an alias that isn't a size, and any other image is left out; a task's box is a character; Obsidian's
 *  comments are left out (`uncommented`). Give it the note's `text`, never its `body`: the frontmatter isn't shared. The
 *  server sanitises what it's sent again, keeps no address into loam, and only the images it copied (loam/share.py). */
export const shareHtml = (md: string, vault: number): string =>
  DOMPurify.sanitize(noteHtml(uncommented(md), { vault, resolve: () => null, share: true }), { ...SANITIZE, ALLOWED_URI_REGEXP: URIS });

/** The note without Obsidian's comments, `%%…%%`, which Obsidian never shows (private asides): inline, or over lines.
 *  A comment ends at the next `%%`, whatever it's in; one never closed runs to the note's end, as Obsidian hides it. A
 *  `%%` in code starts none: code as the renderer reads the note, marked with a note's rules, each `%%` read as a
 *  mark of its own, which a code block or a code span then has or not, its fence's info string too. Not a reading of
 *  its own: one that took ```` ```a`b ```` for a fence, a lone backtick for a span's start, or missed an indented
 *  block's `%%`, ended a comment early or late and showed an aside.
 *  A mark is `%`, a word the note hasn't got, the `%%`'s number in hex, and `%`: `%` at both ends where Markdown asks
 *  what's next to it (a delimiter run's side, an escape, an email's domain, a tag's name: `%` ends those), and inside
 *  only letters and digits, which every place that takes `%` takes too (an autolink, an email's first part, a link's
 *  address, an attribute's value, a wikilink). So marked reads the marked note as it reads the note. */
export function uncommented(md: string): string {
  const parts = md.split('%%'); // the k-th %% comes before parts[k + 1]
  if (parts.length === 1) return md;
  let n = 0; // the word: no text of the note's reads as a mark
  while (md.includes(`q${n.toString(36)}`)) if (++n > 1000) throw new Error('No word the note hasn’t got to mark its comments with');
  const word = `q${n.toString(36)}`;
  const mark = new RegExp(`%${word}([0-9a-f]{8})%`, 'g');
  const marked = noteMarked({ vault: 0, resolve: () => null });
  const coded = new Set<number>();
  marked.walkTokens(marked.lexer(parts.map((p, k) => (k ? `%${word}${(k - 1).toString(16).padStart(8, '0')}%` : '') + p).join('')), (t) => {
    if (t.type === 'code' || t.type === 'codespan') for (const m of t.raw.matchAll(mark)) coded.add(parseInt(m[1], 16));
  });
  let out = parts[0];
  for (let k = 0; k + 1 < parts.length; k++) {
    if (coded.has(k)) out += `%%${parts[k + 1]}`;
    else if (k + 2 < parts.length) out += parts[++k + 1]; // a comment, parts[k + 1], to the next %%
    else break; // never closed
  }
  return out;
}

const SIZE = /^\d+(?:x\d+)?$/; // `![[chart.png|300]]`: an embed's width (and height), not its words

/** The note's headings, every level, with the ids its anchors have. */
export const outline = (md: string): Heading[] => noteParts(md, { vault: 0, resolve: () => null }).headings;

/** A heading or a title as a file name has it, to tell whether they're the same: as loam/meetings.py's clean_title
 *  makes a meeting's (`-` for what a path or a link would read, one space at a time, no leading or trailing dots), in
 *  any case and Unicode form. `C` and `C++` stay two. */
const asName = (s: string) =>
  s.normalize('NFKC').toLocaleLowerCase().replace(/[/\\:*?"<>|#^[\]%]/g, '-').replace(/\s+/g, ' ').trim().replace(/^\.+|[. ]+$/g, '');

/** The outline beside a note: its H1 to H3, but an opening H1 that repeats the note's title, which the page shows
 *  already (or the title after a leading date: a meeting's `2026-10-27 Standup` starts `# Standup`). Each one's depth
 *  is its level below the highest one left: H1s and H2s indent the H2s, H2s and H3s the H3s. */
export function outlined(headings: Heading[], title: string): (Heading & { depth: number })[] {
  const titles = [title, title.replace(/^\d{4}-\d{2}-\d{2}\s+/, '')].map(asName);
  const first = headings[0]?.level === 1 && titles.includes(asName(headings[0].text)) ? 1 : 0;
  const kept = headings.slice(first).filter((h) => h.level <= 3);
  const top = Math.min(...kept.map((h) => h.level));
  return kept.map((h) => ({ ...h, depth: h.level - top }));
}

/** A note's Markdown as HTML, not yet sanitised. */
export const noteHtml = (md: string, ctx: Context): string => noteParts(md, ctx).html;

/** Wikilinks are links into Knowledge (muted when they resolve to nothing, and saying so to a screen reader), so is a
 *  link into another vault by its Obsidian name when loam has that note (else it opens Obsidian), an image
 *  embed is the image from the vault, a note embed a link to it, `[CRM:<id>]` a link to that contact, and headings get
 *  anchors. An embed whose path has a `.` or `..` part is left as its text. A list item's checkbox is its box, `[ ]`,
 *  `[x]` and Obsidian's alternate ones (`[>]`, `[!]`, …, lib/tasks): GFM knows only the first two, as an <input> notes
 *  don't keep, so each becomes a `taskbox` token and its item says which it is.
 *  Each part says where it is in `md` (`place`), so a selection in the reading view maps back to the note (lib/passage
 *  `fromReading`): a block and a formatted part (bold, a link, a wikilink, code) `data-src="from,to"`, its whole Markdown;
 *  a run of plain text, and code, `data-text="from,to"`, where its text is. In UTF-16 code units of `md` with its line
 *  endings `\n`, as marked reads it. */
function noteMarked(ctx: Context): Marked {
  const marked = new Marked({ gfm: true });
  const base = Renderer.prototype;
  let inLink = 0; // how deep in links the renderer is
  marked.use({
    extensions: [
      {
        name: 'wikilink', level: 'inline',
        start: (src: string) => src.indexOf('[['),
        tokenizer(src: string) {
          const m = src.match(WIKILINK);
          if (!m) return undefined;
          return { type: 'wikilink', raw: m[0], embed: !!m[1], target: m[2].trim(), sub: (m[3] ?? '').trim(), alias: (m[4] ?? '').trim() };
        },
        renderer(token: Tokens.Generic) {
          const { embed, target, sub, alias, raw } = token as unknown as Wikilink;
          const outside = embed && climbs(target);
          const label = esc(wikiLabel(token as unknown as Wikilink));
          if (ctx.share) { // a link is its text; an embed the vault's image, or nothing
            if (!embed) return label;
            return !outside && IMAGE.test(target) ? vaultImage(ctx, attachment(target), SIZE.test(alias) ? '' : alias) : '';
          }
          if (outside) return leaf(token, esc(raw));
          if (embed && IMAGE.test(target)) return vaultImage(ctx, attachment(target), alias || target);
          const path = embed ? ctx.embed?.(target) ?? null : ctx.resolve(target);
          if (!path) return `<span class="wikilink missing"${at(token)} title="No note called “${esc(target)}” yet">${label}<span class="sr-only"> (no note yet)</span></span>`;
          const heading = sub.startsWith('#') ? slug(sub.slice(1)) : null;
          return `<a class="wikilink${embed ? ' embed-link' : ''}"${at(token)} href="${esc(noteHref(ctx.vault, path, heading))}">${label}</a>`;
        },
      },
      { name: 'taskbox', level: 'inline', renderer: (token: Tokens.Generic) => box((token as unknown as { mark: string }).mark, ctx) },
      {
        name: 'crm', level: 'inline',
        start: (src: string) => src.indexOf('[CRM:'),
        tokenizer(src: string) {
          const m = src.match(CRM);
          return m ? { type: 'crm', raw: m[0], id: m[1] } : undefined;
        },
        renderer: (token: Tokens.Generic) =>
          (ctx.share ? 'contact' : `<a class="contact"${at(token)} href="#/contacts/${esc((token as unknown as { id: string }).id)}">contact</a>`),
      },
    ],
    renderer: {
      // A link into a vault by name: into loam when that vault is here and has the note, marked with its tag's
      // colour; else as written, which opens Obsidian. Any other link, marked's own.
      link(token) {
        inLink++; // its words are parsed within it: an image there is never a link of its own
        try {
          const to = vaultLink(token.href);
          if (!to) return tagged(base.link.call(this, token), token, 'a');
          const text = this.parser.parseInline(token.tokens);
          if (ctx.share) return text;
          const found = ctx.across?.(to.vault, to.file) ?? null;
          if (!found) return `<a class="across"${at(token)} href="${esc(token.href)}" title="Open in Obsidian’s ${esc(to.vault)} vault">${text}</a>`;
          return `<a class="wikilink across"${at(token)} href="${esc(noteHref(found.vault, found.path))}"${found.badge ? ` data-badge="${esc(found.badge)}"` : ''}>${text}</a>`;
        } finally {
          inLink--;
        }
      },
      // A Markdown image of the vault: the vault's file, as an embed is. On a share link's page any other image
      // (the web's, `data:`, a path that climbs out) is left out, as the server would leave it. In the reading view one
      // whose address is a link into a vault by name is that link (`link`), its alt (or its address) the words, as
      // before an earlier change, unless it's inside a link. Any other is marked's <img>, its alt plain text and saying where it is,
      // for renderNote to judge in the DOM (`loading`): one the page's CSP refuses becomes a link there, taking its
      // place, or inside a link only its words. Not a link made here: inside a Markdown link the browser would
      // split the two.
      image(token) {
        const path = imagePath(token.href);
        if (path) return vaultImage(ctx, path, altText(token.tokens), token.title);
        if (ctx.share) return '';
        const alt = altText(token.tokens);
        if (!inLink && vaultLink(token.href)) {
          const words = alt || token.href;
          return this.link({ ...token, type: 'link', text: words, tokens: [{ type: 'text', raw: words, text: words, escaped: false }] });
        }
        return tagged(base.image.call(this, { ...token, text: alt, tokens: [{ type: 'text', raw: alt, text: alt, escaped: false }] }), token, 'img');
      },
      listitem(item) {
        const mark = (item as Tokens.ListItem & { mark?: string }).mark;
        return mark === undefined ? tagged(base.listitem.call(this, item), item, 'li')
          : `<li class="task"${at(item)} data-task="${esc(mark)}">${this.parser.parse(item.tokens)}</li>\n`;
      },
      heading(token) {
        return `<h${token.depth}${at(token)} id="${esc((token as Tokens.Heading & { id?: string }).id ?? slug(token.text))}">${this.parser.parseInline(token.tokens)}</h${token.depth}>\n`;
      },
      paragraph(token) { return tagged(base.paragraph.call(this, token), token, 'p'); },
      blockquote(token) { return tagged(base.blockquote.call(this, token), token, 'blockquote'); },
      list(token) { return tagged(base.list.call(this, token), token, token.ordered ? 'ol' : 'ul'); },
      table(token) { return tagged(base.table.call(this, token), token, 'table'); },
      strong(token) { return tagged(base.strong.call(this, token), token, 'strong'); },
      em(token) { return tagged(base.em.call(this, token), token, 'em'); },
      // Struck through: the share page keeps `<s>` (loam/integrations/html.py's TAGS), not `<del>`.
      del(token) { return ctx.share ? `<s>${this.parser.parseInline(token.tokens)}</s>` : tagged(base.del.call(this, token), token, 'del'); },
      // Code: its block (`pre`) where its Markdown is, and its text (`code`) where the text is, past a fence's first line.
      code(token) {
        const from = (token as Placed).at;
        const fenced = /^ {0,3}(?:`{3}|~{3})/.test(token.raw) ? token.raw.indexOf('\n') + 1 : 0;
        const inner = from === undefined || !token.text ? -1 : token.raw.indexOf(token.text, fenced);
        const html = base.code.call(this, token);
        return tagged(inner < 0 ? html : html.replace('<code', `<code data-text="${from! + inner},${from! + inner + token.text.length}"`), token, 'pre');
      },
      codespan(token) {
        const from = (token as Placed).at, inner = token.raw.indexOf(token.text, /^`+/.exec(token.raw)?.[0].length ?? 0); // past its opening backticks
        const text = from === undefined || inner < 0 ? '' : ` data-text="${from + inner},${from + inner + token.text.length}"`;
        return tagged(base.codespan.call(this, token).replace('<code', `<code${text}`), token, 'code');
      },
      // A run of text, or an escape (`\*`): a leaf a selection's end is in. A list item's own text is its parts.
      text(token) { return 'tokens' in token && token.tokens ? false : leaf(token, base.text.call(this, token)); },
      // Raw HTML is the note's own, which can't say where it is (staff-engineer: a note is anyone's text). Its images are
      // renderNote's to judge, in the DOM (`loading`); a share link's page keeps only the server's copies.
      html(token) { return token.text.replace(/data-(src|text)/gi, 'data-note-$1'); },
    },
  });
  return marked;
}

/** An attribute in a start tag, as the browser's tokenizer reads one: after spaces or a `/` (or none, after a quoted
 *  value), its name, and its value, quoted (to the end, when its quote is never closed) or not. */
const ATTR = String.raw`[\t\n\f\r /]*([^\t\n\f\r />][^\t\n\f\r />=]*)(?:[\t\n\f\r ]*=[\t\n\f\r ]*(?:"[^"]*"?|'[^']*'?|[^\t\n\f\r >]*))?`;
/** A comment, or a bogus one (`<!x …>`, `<?…>`, `<![CDATA[…]]>`, to its first `>`; their text is no tag), or a start
 *  tag's name and its attributes. */
const TAG = new RegExp(String.raw`<!--(?:-?>|[\s\S]*?(?:--!?>|$))|<[!?][^>]*>?|<[a-z][^\t\n\f\r />]*((?:${ATTR})*)`, 'gi');
const ATTRS = new RegExp(ATTR, 'g');

/** The HTML without a `style` attribute. DOMPurify drops it, but only after the browser has parsed it, and its
 *  inert document (DOMParser's) is under the page's CSP all the same: `style-src-attr` refuses the attribute as it's
 *  parsed and logs a violation. Only the note's raw HTML has one (the rest is marked's, its text escaped); each removed
 *  attribute is a space, so no two words around it join. staff-engineer: tags are read as the tokenizer reads them,
 *  comments and bogus ones skipped, but the text of a `<textarea>`, `<title>` or `<script>` isn't told apart: a `style`
 *  the browser reads after a quote opened in one is left, and logs; one written as such text is removed from it. Nor is
 *  SVG's or MathML's CDATA, which the browser ends at `]]>`, not at its first `>`: a tag after a `>` inside one loses
 *  its `style` from that text. */
function unstyled(html: string): string {
  return html.replace(TAG, (tag, attrs?: string) => (!attrs ? tag
    : tag.slice(0, tag.length - attrs.length) + attrs.replace(ATTRS, (attr, name: string) => (name.toLowerCase() === 'style' ? ' ' : attr))));
}

/** The note's HTML (`noteMarked`'s), each part saying where it is, and its headings; without a `style` (`unstyled`). */
function noteParts(md: string, ctx: Context): { html: string; headings: Heading[] } {
  const marked = noteMarked(ctx);
  const tokens = marked.lexer(md || '');
  marked.walkTokens(tokens, (token) => {
    if (token.type === 'list_item') taskItem(token as Tokens.ListItem & { mark?: string });
  });
  const src = (md || '').replace(/\r\n|\r/g, '\n'); // as marked lexed it
  place(tokens, src, 0, src.length);
  marked.walkTokens(tokens, (t) => {
    if (t.type === 'table') for (const cell of [...t.header, ...t.rows.flat()]) foreign(marked, cell.tokens);
    else if ((t.type === 'paragraph' || t.type === 'heading' || t.type === 'text') && 'tokens' in t && t.tokens) foreign(marked, t.tokens);
  });
  const headings = anchors(tokens, (ts, fn) => marked.walkTokens(ts, fn));
  return { html: unstyled(marked.parser(tokens)), headings };
}

/** A task's box: drawn (`taskHtml`), or on a share link's page, which has no stylesheet of loam's, a character. */
const box = (mark: string, ctx: Context) =>
  !ctx.share ? taskHtml(mark) : kindOf(mark) === 'open' ? '☐ ' : kindOf(mark) === 'done' ? '☑ ' : `${esc(taskName(mark))}: `;

// --- where each part is in the note --------------------------------------------------------------------------------

/** A token's place in the note's text, set by `place`: where its raw starts. */
type Placed = { at?: number };

/** ` data-src="from,to"`: where the token's whole Markdown is; nothing for one `place` couldn't place. */
function at(t: Token | Tokens.Generic): string {
  const from = (t as Placed).at;
  return from === undefined ? '' : ` data-src="${from},${from + t.raw.length}"`;
}

/** marked's HTML for a token, its first tag (when it's `tag`) saying where the token is. */
const tagged = (html: string, t: Token, tag: string): string => (html.startsWith(`<${tag}`) ? `<${tag}${at(t)}${html.slice(tag.length + 1)}` : html);

/** A run of text as a leaf, `data-text` where it is: its Markdown is its text, but for an escape or an entity. Not in
 *  an SVG or a MathML (`foreign`): the HTML parser would move its <span> out of it. */
function leaf(t: Token | Tokens.Generic, html: string): string {
  const from = (t as Placed).at;
  return from === undefined || (t as Foreign).foreign ? html : `<span data-text="${from},${from + t.raw.length}">${html}</span>`;
}

/** A token in an SVG or a MathML that a paragraph's raw HTML opens, set by `foreign`. */
type Foreign = { foreign?: boolean };

/** An inline tag of raw HTML that opens or closes an SVG or a MathML. marked's raw is one tag, so a `>` in a quoted
 *  value is the value's. */
const FOREIGN = /^<(\/?)(?:svg|math)(?=[\s/>])[\s\S]*>$/i;
/** A tag self-closed as the browser reads it, its quoted values emptied: `/>` after the tag's name, a space or a quoted
 *  value. In `<svg a=b/>` the `/` is the value's. */
const SELF_CLOSED = /(?:^<(?:svg|math)|\s|="")\/>$/i;
const closes = (raw: string) => SELF_CLOSED.test(raw.replace(/=\s*(?:"[^"]*"|'[^']*')/g, '=""'));

/** Each part of a block's inline tokens that's in an SVG or a MathML its raw HTML opens, marked `foreign`. The
 *  browser takes it as SVG or MathML, where a <span> isn't, and moves a leaf's out, its text with it: so a leaf there
 *  has no place, and a selection in it maps by its text or not at all (lib/passage), as in an HTML block's SVG. One
 *  left open ends with its block, as the browser ends it. */
function foreign(marked: Marked, inline: Token[]) {
  let depth = 0;
  marked.walkTokens(inline, (t) => {
    const raw = t.type === 'html' ? t.raw.trim() : '', tag = FOREIGN.exec(raw);
    if (tag) depth = tag[1] ? Math.max(0, depth - 1) : closes(raw) ? depth : depth + 1;
    else if (depth) (t as Foreign).foreign = true;
  });
}

/** What may come before a part in its container: the container's own syntax and spaces (`> `, `- `, `1. `, `## `, `**`,
 *  `[`), never words. */
const SYNTAX = /[\s>*+\-#\d.)_~`[<]*/y;

/** A list item's marker (`- `, `1. `): its parts come after it, or `1. 1` would place its text on the `1` of `1.`. */
const marker = (raw: string) => /^ *(?:[-+*]|\d{1,9}[.)])/.exec(raw)?.[0].length ?? 0;

/** Each token placed (`at`) where its raw is in `src`: in its container's [from, to), after nothing but syntax; and its
 *  parts so in it. A part that isn't there as marked has it (a quote's or a list item's further lines, which it reads
 *  without their `>` or indent; a table's cells) leaves the rest of its container unplaced, which maps by its text or
 *  not at all (lib/passage): found only past words, it would be another part's text. A blank between blocks (`space`)
 *  has no text, so one that isn't there is passed over. */
function place(tokens: Token[], src: string, from: number, to: number) {
  let cursor = from;
  for (const t of tokens) {
    SYNTAX.lastIndex = cursor;
    const room = SYNTAX.exec(src)?.[0].length ?? 0;
    const i = src.slice(cursor, Math.min(to, cursor + room + t.raw.length)).indexOf(t.raw);
    if (i < 0) {
      if (t.type === 'space') continue;
      return;
    }
    (t as Placed).at = cursor + i;
    cursor += i + t.raw.length;
    if (t.type === 'list') place((t as Tokens.List).items, src, cursor - t.raw.length, cursor);
    else if ('tokens' in t && t.tokens) place(t.tokens, src, cursor - t.raw.length + (t.type === 'list_item' ? marker(t.raw) : 0), cursor);
  }
}

/** A list item's checkbox as a `taskbox` token: GFM's own (`[ ]`, `[x]`, a `checkbox` token at the start of the item or
 *  of its first paragraph), or an alternate one still at the start of its first text. */
function taskItem(item: Tokens.ListItem & { mark?: string }) {
  const first = item.tokens[0] as Tokens.Generic | undefined;
  const inline: Tokens.Generic[] | undefined = first && (first.type === 'text' || first.type === 'paragraph') ? first.tokens : undefined;
  if (item.task) {
    for (const list of [item.tokens as Tokens.Generic[], inline ?? []]) {
      const at = list.findIndex((t) => t.type === 'checkbox');
      if (at >= 0) list[at] = { type: 'taskbox', raw: list[at].raw, mark: item.checked ? 'x' : ' ' };
    }
    item.mark = item.checked ? 'x' : ' ';
    return;
  }
  const lead = inline?.[0];
  const m = lead?.type === 'text' ? TASK.exec(lead.text) : null;
  if (!inline || !lead || !m) return;
  if (!/[ \t]$/.test(m[0]) && inline.length > 1) return; // `[>]**b**`: a box needs a space after it, unless it's all the text
  // staff-engineer: inline lexing ran before this, so `- [*] a*b*` pairs the box's `*` with a later one; rare, and no
  // worse than before. A text token's raw is its text here.
  lead.text = lead.text.slice(m[0].length);
  lead.raw = lead.raw.slice(m[0].length);
  inline.unshift({ type: 'taskbox', raw: m[0], mark: m[1] });
  item.mark = m[1];
}

// --- the lists ------------------------------------------------------------------------------------------------------------

export type Folder = { name: string; path: string; folders: Folder[]; notes: Entry[] };

/** The notes as folders, each folder's subfolders first, then its notes, both by name (any case, numbers in order); the
 *  notes Z→A when `reversed` (dated ones newest first), the folders A→Z still, so the tree keeps its shape. Never by
 *  last change: a note you're editing would jump to the top on every save. */
export function tree(notes: Entry[], reversed = false): Folder {
  const root: Folder = { name: '', path: '', folders: [], notes: [] };
  for (const n of notes) {
    const parts = n.path.split('/');
    let at = root;
    for (const part of parts.slice(0, -1)) {
      let next = at.folders.find((f) => f.name === part);
      if (!next) at.folders.push((next = { name: part, path: at.path ? `${at.path}/${part}` : part, folders: [], notes: [] }));
      at = next;
    }
    at.notes.push(n);
  }
  const order = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  const way = reversed ? -1 : 1;
  const sort = (f: Folder) => {
    f.folders.sort((a, b) => order.compare(a.name, b.name));
    f.notes.sort((a, b) => way * order.compare(fileName(a.path), fileName(b.path)));
    f.folders.forEach(sort);
  };
  sort(root);
  return root;
}

export const fileName = (path: string) => path.split('/').pop()!.replace(/\.md$/, '');

// The note types of Personal's AGENTS.md, by their frontmatter `type`, in this order; any other type follows, by name.
const TYPES: [string, string][] = [
  ['concept', 'Concepts'], ['mental-model', 'Mental models'], ['person', 'People'], ['source', 'Sources'], ['trend', 'Trends'],
  ['market-insight', 'Market insights'], ['analysis', 'Analyses'],
];
const typeKey = (t: string) => t.trim().toLowerCase().replace(/[\s_]+/g, '-');

/** How a list is sorted: last changed (newest first) or by title (A→Z); `reversed`, the other way round. */
export type Order = { by: 'updated' | 'title'; reversed: boolean };
export const NEWEST: Order = { by: 'updated', reversed: false };

/** The typed lists: [label, notes] per frontmatter type, Personal's types first; notes without a type aren't in any. */
export function byType(notes: Entry[], sort: Order = NEWEST): [string, Entry[]][] {
  const groups = new Map<string, Entry[]>(); // by label, so `concept` and `Concepts` are one list
  for (const n of notes) if (n.type?.trim()) groups.set(typeLabel(n.type), [...(groups.get(typeLabel(n.type)) ?? []), n]);
  const known = TYPES.map(([, label]) => label).filter((label) => groups.has(label));
  const other = [...groups.keys()].filter((label) => !known.includes(label)).sort();
  return [...known, ...other].map((label) => [label, sorted(groups.get(label)!, sort)]);
}

/** A type's list name: Personal's own, singular or plural, any case; any other, as written, capitalised. */
function typeLabel(type: string): string {
  const key = typeKey(type);
  const known = TYPES.find(([k, label]) => k === key || typeKey(label) === key);
  return known ? known[1] : key.replace(/-/g, ' ').replace(/^./, (c) => c.toUpperCase());
}

/** The notes in this order; those changed at the same time, by title. */
export function sorted<T extends Entry>(notes: T[], { by, reversed }: Order): T[] {
  const order = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  const way = reversed ? -1 : 1;
  return [...notes].sort((a, b) => way * (by === 'title' ? order.compare(a.title, b.title) : (b.updated ?? '').localeCompare(a.updated ?? '')) || order.compare(a.title, b.title));
}

/** Which way a list in this order runs, as its button says it. */
export const direction = ({ by, reversed }: Order) => (by === 'title' ? (reversed ? 'Z→A' : 'A→Z') : reversed ? 'Oldest first' : 'Newest first');

/** The vault's index note: `index.md` nearest the root (Personal's `Knowledge/index.md`), if there's one. */
export const indexOf = (notes: Entry[]): Entry | undefined =>
  notes.filter((n) => /(^|\/)index\.md$/i.test(n.path)).sort((a, b) => a.path.split('/').length - b.path.split('/').length)[0];

// --- a change --------------------------------------------------------------------------------------------------------------

export type DiffLine = { kind: 'add' | 'del' | 'ctx' | 'hunk'; text: string };

/** A unified diff's lines, from its first hunk on (the header before it says nothing a reader needs). */
export function diffLines(diff: string): DiffLine[] {
  const lines = diff.split('\n');
  const start = lines.findIndex((l) => l.startsWith('@@'));
  return (start < 0 ? [] : lines.slice(start)).filter((l, i, all) => i < all.length - 1 || l !== '').map((l) => ({
    kind: l.startsWith('@@') ? 'hunk' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : 'ctx', text: l,
  }));
}
