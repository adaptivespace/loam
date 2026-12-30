<script lang="ts">
  // Knowledge: your vaults' notes, to read. One page for both vaults: a scope switch (All, or one
  // vault, coloured like its tag), then the notes as folders, the typed lists (by frontmatter `type`), or the changes
  // (each file's diff on a tap); a search across the vaults in scope. A note opens on warm paper, as the Reader's articles
  // do: a quiet top line (its type, its last change, its flags, its save; Ask an agent and ⋯ for the rest), wikilinks
  // into loam (muted when they resolve to nothing), images from the vault, an outline on wide screens, which folds away,
  // and after it the colophon (#118): who last changed it, its sources, tags, related notes, backlinks and where it's kept,
  // the sections it ends with (### Related to, Tags, Source) shown there and kept out of its text and its editor. #/knowledge, a note at
  // #/knowledge/<vault>/n/<path>, a change at #/knowledge/<vault>/c/<sha>/<path>. Notes in your hidden paths are yours,
  // marked so. The typed lists and a search sort by last change or title, either way round; a folder's notes by name,
  // A→Z or Z→A, its folders A→Z: each kept in this browser.
  // Editing: a note of a vault loam may write is the editor (NoteEditor, live preview; ⌘E its raw Markdown),
  // saved as you pause (lib/notesave), with what a save met settled side by side (NoteConflict); a note is made, renamed
  // or moved (NoteForm), deleted with ten seconds to undo, and an append-only one (log.md) takes additions at its end.
  // Links into the other vault are Obsidian's URIs: opened in loam when it has the note, listed among that note's
  // backlinks with their vault, and written from `[[<its Obsidian name>:` in the editor.
  // Needs you: on Changes, the sources the curator couldn't place, and the problems its weekly lint left you,
  // each with its reason, until you file or dismiss it.
  // The changelog, at the top of Changes: the last 24 hours of the vaults in scope, Show older a day of activity more.
  // Each source a curator's run reported (an article, a daily note, an input, a meeting) is one entry: what became of it,
  // each note it added or updated with its sentence (none from an earlier version) and its diff, and the question it left you,
  // pointing at Needs you below, where it's resolved (#/knowledge/needs/<vault> lands there). A commit no report accounts for
  // (yours, one from elsewhere, an agent's outside a report) is a row of its own: who, and which notes. A vault lint's pass
  // is one entry too: its counts ("Fixed 6, 2 need you, 3 skipped"), each note it changed with what it fixed
  // there, its sentence and its diff, and each problem it asked you about, leading to Needs you while it waits; its
  // commits are in it. Every word in it came from a note, an article or an agent: text, never HTML. The vaults' commits,
  // as they were, stay under it.
  // Back to the source: a note the curator filed from an article says so in its colophon's Sources, opening it in the
  // Reader at the highlight it came from, or at the article (the item of its Source section that names it carries the
  // link); one filed from a daily note, an input or a meeting opens that. Each source once, latest first, from loam's
  // ledger; one gone says so, unlinked.
  // Ask an agent (ADR 0046): select a passage in the editor and press Ask an agent (Ctrl/Cmd+J): the panel beside
  // the note (PassagePanel) is a chat about that passage, the passage marked with its number while the panel is open.
  // With nothing selected it's about the whole note. A selection that settles has its menu (InkMenu, the Reader's
  // link menu's look), its first item Ask an agent: under the selection's end (above it when there's no room), kept in
  // the note's pane as it scrolls; a sheet at the pane's foot on a phone. ↓ from the editor goes into it (a screen reader
  // is told so when it opens); Tab and Shift+Tab stay the editor's, indenting and dedenting, as a list needs.
  // Esc, a press elsewhere or the selection going closes it, and the focus is back in the editor when you leave it by the
  // keys.
  // #/knowledge/<vault>/n/<path>?chat=<id> opens the note with that chat's panel, as Chat links to it. The panel only
  // answers (#87): a change is Change…, below.
  // A note that opens without its editor (a vault loam only reads, an append-only note) is asked about the same way,
  // from a selection in its reading view (mapped to the note by where each rendered part is, lib/passage `fromReading`)
  // or whole.
  // Share (ADR 0015 § Notes): a public link to the note as it's saved (what you typed is saved first), as a Reader
  // article is shared (ShareLink): a copy made now, rendered for the page (lib/knowledge shareHtml), from a vault loam
  // may write or only reads. Never a note hidden from agents: the server refuses it.
  // Only while an agent may read the note (GET /vaults `agent_reads`, the server's own rule, and the note not hidden from
  // agents): else no Ask an agent, no ⌘J and no selection's menu (#90).
  // Change… (#87): the selection's menu's first item, which ⌘J focuses when text is selected in the editor; the whole
  // note is changed by selecting all of it, within PASSAGE_MAX, as any selection (past it Change… is off). A field at
  // the selection, "Describe your change", or a preset, asks your chief of staff (POST /chat/changes, a request kept out
  // of Chat); the passage shimmers, with Stop, and the rest stays editable. The proposal replaces the passage as one step,
  // all of it marked (#131), with an Undo · Done bar: nothing is autosaved while the bar is untouched (lib/notesave
  // `pause`); Done, leaving the note or typing saves it. Undo puts the original back, after any typing too, until you
  // leave the note or switch to Markdown. A result for a passage that changed meanwhile isn't placed: it shows, with
  // Copy. Typing inside the passage, leaving or Stop ends the request, changing nothing; one change at a time. No
  // proposal: the agent's short answer, with Ask about this, which opens the panel. Off, saying why, while the note
  // takes no change, without a chief of staff that reads its vault, or for a #private note in a lower vault.
  // Organise my notes (#94, OrganiseNotes): once the base is intelligent, a line under it says where the curator's
  // places for the notes you had stand, and opens them to organise, or to put them back. Below it (#95, NotesBacklog),
  // how far the curator has worked through the notes you had, with Change and Stop, or a line that asks how fast.
  // With no vault yet, Start writing (#90): the notes base kept in loam (ADR 0072), made or the one there is (POST
  // /vaults/start: two tabs make one), and a first note in it, Untitled, the caret in it. While a base kept in loam is in
  // scope and loam has no backup folder (GET /backups), a warning says so. Its notes are worded as loam's own: no GitHub,
  // no Obsidian. Switched off (its health `disabled`, which only an enabled base leaves), it says so, with Activate the
  // notes here: Settings → Sources' own switch (PATCH /integrations/{id}), the list read again, the focus on the list.
  // The frame is ListPane's (docs/UI.md rules 6–10, 13): the list's column, its title and "N notes", and below 860 px its
  // fold into a strip, which takes the phone's "‹ Knowledge" back link's place. New note is the action overlay's +
  // (rule 16), offered while a vault loam may write is connected and no passage's panel or selection menu is open.
  import type { WikiLinkSuggestion } from '@atomic-editor/editor';
  import { onMount, tick, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { board } from '../lib/board.svelte';
  import type { Hooks } from '../lib/cm';
  import { connection } from '../lib/connection.svelte';
  import { drafts, draftKey } from '../lib/drafts';
  import { ago, dayLabel, loamDay, loamToday } from '../lib/format';
  import { runsLine, type Intelligent } from '../lib/knowledgesetup';
  import {
    ACROSS, attachment, backTo, byType, diffHref, diffLines, direction, fileName, fileUrl, hasSourceHeading, indexOf, madeLabel, needsHref, noteHref, noteUrl, outcomeLabel, outline, outlined,
    passageHref, passLabel, passNoteLabel, relatedKeys, renderNote, routeOf, ruleLabel, shareHtml, sorted, sourceHref, sourceRows, tagsOf, tree, vaultLink, vaultLinkMd, type Context, type Entry,
    type FiledNote, type Folder, type Heading, type Note, type NoteSource, type Order, type Vault,
  } from '../lib/knowledge';
  import { heldLink, knowledge, type Found } from '../lib/knowledge.svelte';
  import { closingSections, editableIn, frontOf, linkTarget, merged, newNote, partsOf, pathFor, resolver, retitled, sides, systemNote, under, type Submit } from '../lib/noteedit';
  import { NoteSave } from '../lib/notesave.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { toast } from '../lib/toasts.svelte';
  import ActionOverlay from './ActionOverlay.svelte';
  import Icon from './Icon.svelte';
  import InkMenu from './InkMenu.svelte';
  import ListPane from './ListPane.svelte';
  import MakeIntelligent from './MakeIntelligent.svelte';
  import NoteConflict from './NoteConflict.svelte';
  import type NoteEditor from './NoteEditor.svelte';
  import NoteForm from './NoteForm.svelte';
  import NoteTitle from './NoteTitle.svelte';
  import NotesImport from './NotesImport.svelte';
  import NotesBacklog from './NotesBacklog.svelte';
  import OrganiseNotes from './OrganiseNotes.svelte';
  import PassagePanel from './PassagePanel.svelte';
  import ShareLink from './ShareLink.svelte';
  import { needsPoll, onItsWay, type Thread } from '../lib/chat';
  import { changeOff, ends, fromReading, overMax, PASSAGE_MAX, placeable, PRESETS, toBody, toDoc, type Anchor } from '../lib/passage';
  import '../mockups/fonts';

  type Tab = 'notes' | 'types' | 'changes';
  const TABS: [Tab, string][] = [['notes', 'Notes'], ['types', 'Types'], ['changes', 'Changes']];

  let hash = $state(location.hash);
  const route = $derived(routeOf(hash));
  const open = $derived(route.view !== 'list');
  // ListPane's pick: the note's or the change's address, less its chat (a passage's panel opening mustn't fold the list).
  const picked = $derived(open ? hash.replace(/\?.*$/, '') : null);
  let tab = $state<Tab>('notes');
  let q = $state('');
  let found = $state<Found[] | null>(null);
  const foundSorted = $derived(found && sorted(found, knowledge.order));
  let note = $state<Note | null>(null);
  let came = $state<NoteSource[]>([]); // where the open note came from
  let shownDiff = $state<{ vault: number; sha: string; path: string; text: string; truncated: boolean } | null>(null);
  let failure = $state('');
  let fresh = $state<Record<number, Set<string>>>({});
  let pane: HTMLElement | undefined = $state();
  let listEl: HTMLElement | undefined = $state();
  let timer: ReturnType<typeof setTimeout> | undefined;

  const vaultOf = (id: number): Vault | undefined => knowledge.vaults?.find((v) => v.id === id);
  const badge = (v: Vault | undefined) => (v?.tag ? tagStore.badgeOf(v.tag) : 'slate');
  const label = (v: Vault) => (v.tag ? v.tag.replace(/^./, (c) => c.toUpperCase()) : v.name);
  const all = $derived(knowledge.inScope.flatMap((v) => (knowledge.notes[v.id] ?? []).map((n) => ({ ...n, vault: v.id }) as Found)));
  const total = $derived(knowledge.inScope.reduce((n, v) => n + v.note_count, 0));
  const totalSaid = $derived(total.toLocaleString('en-GB'));
  // The reading view's text: the note's, less the closing sections it ends with (lib/noteedit `partsOf`), which the
  // colophon shows. Its `text` (the server's), not `partsOf`'s: they differ when its frontmatter doesn't read.
  const readTail = $derived.by(() => {
    const t = note ? partsOf(note.body)[2] : '';
    return note && note.text.endsWith(t) ? t : '';
  });
  const readText = $derived(note ? note.text.slice(0, note.text.length - readTail.length) : '');
  const noteCtx = $derived<Context | null>(note ? {
    vault: note.vault_id, resolve: (t) => note!.links.find((l) => !l.vault && l.target === t)?.path ?? null,
    embed: (t) => note!.embeds.find((e) => e.target === t)?.path ?? null, across: (v, f) => acrossTo(note!, v, f, false) } : null);
  const rendered = $derived(noteCtx ? renderNote(readText, noteCtx) : null);
  const html = $derived(rendered?.html ?? '');
  const heads = $derived(note && rendered ? outlined(rendered.headings, note.title) : []);

  onMount(() => {
    const onHash = () => (hash = location.hash);
    // Closing the page: what you typed is in its draft already, and goes now if it can, else when you're back
    // (lib/notesave). A delete whose Undo hadn't run out goes too (lib/knowledge.svelte).
    const onHide = () => {
      void stopChange(undefined, true); // a change on its way: stopped, the request outliving the page; nothing is placed without it anyway
      void saver?.commit();
    };
    window.addEventListener('hashchange', onHash);
    window.addEventListener('pagehide', onHide);
    void knowledge.load();
    return () => {
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('pagehide', onHide);
      leave(); // `saver` null too: a rename on its way sees the page is gone (rename)
    };
  });

  // The note or the change the hash points at; a heading in it, scrolled to. An answer that comes after you've moved on
  // is dropped: it's for a hash that isn't this one any more.
  $effect(() => {
    const r = route, asked = hash;
    failure = '';
    const current = untrack(() => note); // read, not followed: setting it mustn't run this again
    const still = () => location.hash === asked;
    if (r.view === 'note' && current && current.vault_id === r.vault && current.path === r.path) {
      void tick().then(() => toHeading(r.heading));
      return;
    }
    untrack(() => leave()); // another note, or none: what you typed in this one is committed as you go
    asking = null;
    came = [];
    more = null;
    expanded = {};
    if (r.view === 'note') {
      note = null;
      shownDiff = null;
      knowledge.sourcesOf(r.vault, r.path).then((s) => { if (still()) came = s; }, () => {}); // none shown is no harm: the note is what you came for
      knowledge.note(r.vault, r.path).then(async (n) => {
        if (!still()) return;
        note = n;
        await begin(n);
        await tick();
        pane?.scrollTo({ top: 0 });
        toHeading(r.heading);
      }).catch((err) => {
        if (still()) failure = err instanceof HttpError && err.status === 404 ? 'This note isn’t there any more, or is hidden.' : 'Couldn’t open this note.';
      });
    } else if (r.view === 'diff') {
      note = null;
      shownDiff = null;
      knowledge.diff(r.vault, r.sha, r.path).then((d) => {
        if (still()) shownDiff = { vault: r.vault, sha: r.sha, path: r.path, text: d.diff, truncated: d.truncated };
      }).catch(() => {
        if (still()) failure = 'Couldn’t show this change.';
      });
    } else {
      note = null;
      shownDiff = null;
      if (leaving) {
        const key = leaving;
        leaving = null;
        void tick().then(() => listEl?.querySelector<HTMLElement>(`a.item[data-key="${CSS.escape(key)}"]`)?.focus());
      }
    }
  });

  function toHeading(id: string | null) {
    if (id && editor) editor.reveal(id);
    else if (id) document.getElementById(id)?.scrollIntoView({ block: 'start' });
  }

  // --- editing -----------------------------------------------------------------------------------------------------

  let saver = $state<NoteSave | null>(null);
  let front = ''; // the open note's frontmatter, kept outside the editor (raw mode shows it)
  let tail = $state(''); // the closing sections it ends with, kept outside the editor too (#118): carried, never parsed on a save
  let full = $state(''); // the whole file as you have it now
  let doc = $state(''); // what the editor starts with
  let raw = $state(false);
  let mount = $state(0); // a new editor: raw toggled, a draft taken up, a conflict settled
  let handMerge = $state(false); // a sync's conflict opened as its text, markers and all
  let editor: NoteEditor | undefined = $state();
  // The editor (CodeMirror, about 190 KB) is its own chunk, fetched when a note you may edit opens: the list never waits for it.
  let Editor = $state<typeof NoteEditor | null>(null);
  let form = $state<{ mode: 'new' | 'move'; start: { vault: number; title: string; folder: string | null; type?: string | null } } | null>(null);
  let addition = $state('');
  let appending = $state(false);

  const writable = $derived((knowledge.vaults ?? []).filter((v) => v.level === 'write'));
  const vaultNow = $derived(note ? vaultOf(note.vault_id) : undefined);
  const appendOnly = $derived(!!note && under(note.path, vaultNow?.append_only ?? []));
  const editable = $derived(editableIn(note, vaultNow));
  const askable = $derived(!!note && !note.hidden && !!vaultNow?.agent_reads); // an agent may read it now (#90)
  const local = $derived(!!vaultNow?.local); // kept in loam (ADR 0072): no git host to name
  let importing = $state<{ id: number; name: string } | null>(null); // Import notes' dialog, open on this base (#96)
  const byAgent = $derived(local && note?.frontmatter.written_by === 'agent'); // loam's mark on an agent's note there (#92)
  const marked = $derived(note?.conflict ? sides(note.body) : null); // a sync's conflict, both sides
  const paths = $derived(note ? (knowledge.notes[note.vault_id] ?? []).map((e) => e.path) : []);
  const resolve = $derived(resolver(paths));
  const STATUS: Record<string, string> = { saved: 'Saved · Synced', unsaved: 'Edited', saving: 'Saving…', offline: 'Offline, kept here', conflict: 'Changed elsewhere', failed: 'Not saved' };

  /** A note opened: its saving, and the text the editor starts with (a draft left from before, when there's one). */
  async function begin(n: Note) {
    if (vaultOf(n.vault_id)?.level !== 'write' || n.truncated) return;
    if (!Editor) void import('./NoteEditor.svelte').then((m) => (Editor = m.default));
    const s = new NoteSave(noteUrl(n.vault_id, n.path), draftKey(n.vault_id, n.path), n, saved);
    saver = s;
    handMerge = false;
    show(n.body);
    const draft = await s.restore(n);
    if (saver === s && draft !== null) show(draft);
  }

  // An editable note with no saving set up yet: begin. The note's answer can come before the vault list says you may write
  // it, a Try again can bring the list, or the vault can be made writable while the note is open; deciding once, as the
  // answer came, left "Opening the editor…" for good (CI run 46274875355). begin sets `saver` before anything it awaits,
  // so this runs once per note; while the note can't be edited, begin isn't called at all.
  $effect(() => {
    if (editable && note && !saver) untrack(() => void begin($state.snapshot(note!) as Note)); // plain, as the answer came
  });

  /** The editor shows this file: its text between the frontmatter and the closing sections, or (raw) all of it. */
  function show(file: string, asRaw = false) {
    full = file;
    let text: string;
    [front, text, tail] = partsOf(file);
    raw = asRaw;
    doc = asRaw ? file : text;
    mount++;
  }

  function leave() {
    endInline(); // a change on its way stops; one put in is committed below, as all you typed
    void saver?.leave();
    saver = null;
    editor = undefined;
    tail = '';
  }

  /** A commit landed: the note's header, links and backlinks as they are now, and the list too. */
  function saved(n: Note) {
    knowledge.keep(n);
    const v = vaultOf(n.vault_id);
    if (v && !n.conflict && v.conflicts.includes(n.path)) v.conflicts = v.conflicts.filter((p) => p !== n.path); // resolved: off the notice
    if (note && note.vault_id === n.vault_id && note.path === n.path) note = n;
  }

  const toggleRaw = () => editable && !saver?.clash && !(marked && !handMerge) && show(full, !raw); // not over a conflict's two sides

  function side(git: string) {
    if (git === 'HEAD') return local ? 'As saved' : 'As on GitHub';
    if (git === 'mine') return 'Yours';
    if (git === 'theirs') return 'Theirs';
    return 'Your change in loam';
  }

  /** A link's target, without its heading or block: the note it names. */
  const named = (target: string) => target.split(/[#^]/)[0].trim();
  const resolves = (target: string) => (note?.links.find((l) => !l.vault && l.target === named(target))?.path ?? resolve(named(target))) !== null;

  function openLink(target: string) {
    if (!note) return;
    const name = named(target);
    const path = note.links.find((l) => !l.vault && l.target === name)?.path ?? resolve(name);
    const head = target.includes('#') ? target.slice(target.indexOf('#') + 1) : null;
    if (path) location.hash = noteHref(note.vault_id, path, head ? outline(`# ${head}`)[0]?.id : null);
    else if (vaultNow?.level === 'write') form = { mode: 'new', start: { vault: note.vault_id, title: name.split('/').pop()!, folder: null } };
  }

  // --- links into another vault ---------------------------------------------------------------------------------

  /** The vault Obsidian knows by this name (any case): one of yours, and the only one of that name. */
  function byObsidian(name: string): Vault | undefined {
    const key = name.normalize('NFC').toLowerCase();
    const found = (knowledge.vaults ?? []).filter((v) => v.obsidian_vault?.normalize('NFC').toLowerCase() === key);
    return found.length === 1 ? found[0] : undefined;
  }

  /** A link into a vault by name → its note in loam, with that vault's tag colour when it has a tag: as the server
   *  resolved it, or (`typed`: in the editor, a link written since the last commit) by that vault's notes here. */
  function acrossTo(n: Note, vault: string, file: string, typed: boolean) {
    const link = n.links.find((l) => l.vault === vault && l.target === file);
    let to = link?.vault_id && link.path ? { vault: link.vault_id, path: link.path } : null;
    const other = !to && !link && typed ? byObsidian(vault) : undefined;
    const path = other ? resolver((knowledge.notes[other.id] ?? []).map((e) => e.path))(file) : null;
    if (other && path) to = { vault: other.id, path };
    const v = to ? vaultOf(to.vault) : undefined;
    return to ? { ...to, badge: v?.tag ? tagStore.badgeOf(v.tag) : null } : null;
  }

  /** A link into another vault clicked in the editor: its note in loam, or Obsidian opens it. */
  function openUrl(url: string): boolean {
    const to = vaultLink(url);
    if (!to || !note) return false;
    const found = acrossTo(note, to.vault, to.file, true);
    if (found) location.hash = noteHref(found.vault, found.path);
    else location.href = url;
    return true;
  }

  /** `[[<name>:`, another vault's Obsidian name in any case: that vault's notes, each written as a Markdown link with
   *  Obsidian's URI (lib/across), never a `[[…]]` Obsidian can't resolve across vaults, nor an embed (`![[` too
   *  becomes the link). Null: no other vault is called that, so it's a wikilink's name. */
  async function suggestAcross(query: string): Promise<WikiLinkSuggestion[] | null> {
    const colon = query.indexOf(':');
    const v = colon > 0 ? byObsidian(query.slice(0, colon).trim()) : undefined;
    if (!note || !v?.obsidian_vault || v.id === note.vault_id) return null;
    const name = v.obsidian_vault;
    const words = query.slice(colon + 1).trim().toLowerCase();
    const fits = (s: string) => s.toLowerCase().includes(words);
    let list = knowledge.notes[v.id] ?? [];
    if (words && (knowledge.totals[v.id] ?? 0) > list.length) {
      const more = await knowledge.search(words, [v]).catch(() => []);
      list = [...list, ...more.filter((m) => !list.some((e) => e.path === m.path))];
    }
    // Labelled with what's typed before the name: the completion matches its options against all that follows `[[`.
    return list.filter((e) => fits(e.title) || fits(fileName(e.path))).slice(0, 12).map((e) => ({
      target: ACROSS + vaultLinkMd(name, e.path, e.title), label: `${query.slice(0, colon + 1)}${e.title}`,
      detail: [v.name, e.path.split('/').slice(0, -1).join('/')].filter(Boolean).join(' · '),
    }));
  }

  /** What `[[` offers: notes by their title, name or alias (the server's search when the list here isn't all of them),
   *  `name#` the headings of that note, the vault's files (for `![[`), and `vault:` another vault's notes. */
  async function suggest(query: string) {
    if (!note) return [];
    const far = await suggestAcross(query);
    if (far?.length) return far; // none there: a title of this vault's with a colon in it ("Work: Q3 plan")
    const v = note.vault_id;
    const hash = query.indexOf('#');
    if (hash >= 0) {
      const name = query.slice(0, hash);
      const path = resolve(name);
      const want = query.slice(hash + 1).toLowerCase();
      return (path ? await headingsOf(v, path) : []).filter((h) => h.text.toLowerCase().includes(want))
        .map((h) => ({ target: `${name}#${h.text}`, label: h.text, detail: '#'.repeat(h.level) }));
    }
    const words = query.trim().toLowerCase();
    const fits = (s: string) => s.toLowerCase().includes(words);
    let list = knowledge.notes[v] ?? [];
    if (words && (knowledge.totals[v] ?? 0) > list.length) {
      const more = await knowledge.search(words).then((hits) => hits.filter((h) => h.vault === v)).catch(() => []);
      list = [...list, ...more.filter((m) => !list.some((e) => e.path === m.path))];
    }
    const notes = list.flatMap((e) => {
      const target = linkTarget(e.path, paths);
      const alias = (e.aliases ?? []).find(fits);
      if (fits(e.title) || fits(fileName(e.path))) return [{ target, label: e.title, detail: e.path.split('/').slice(0, -1).join('/') }];
      return alias ? [{ target: `${target}|${alias}`, label: alias, detail: `${e.title}` }] : [];
    });
    const files = (await knowledge.loadFiles(v)).filter((p) => fits(p.split('/').pop()!))
      .map((p) => ({ target: /^attachments\//i.test(p) && p.split('/').length === 2 ? p.split('/')[1] : p, label: p.split('/').pop()!, detail: 'file' }));
    const name = query.trim();
    const create = name && !resolve(name) ? [{ target: name, label: `Create “${name}”`, detail: 'a link to it; click the link to make the note' }] : [];
    return [...notes.slice(0, 10), ...files.slice(0, 4), ...create];
  }

  /** A note's headings, for `[[name#`: read once per version of it. */
  const headings = new Map<string, Heading[]>();
  async function headingsOf(vault: number, path: string): Promise<Heading[]> {
    if (note?.vault_id === vault && note.path === path) return outline(note.text);
    const key = `${vault}:${path}:${(knowledge.notes[vault] ?? []).find((e) => e.path === path)?.etag ?? ''}`;
    if (!headings.has(key)) headings.set(key, await knowledge.note(vault, path).then((n) => outline(n.text)).catch(() => []));
    return headings.get(key)!;
  }

  function picture(target: string): string | null {
    if (!note || !/\.(png|jpe?g|gif|webp|avif)$/i.test(target) || target.split('/').some((p) => p === '.' || p === '..' || p === '')) return null;
    return fileUrl(note.vault_id, attachment(target));
  }

  async function paste(file: File): Promise<string | null> {
    if (!note) return null;
    try {
      const path = await knowledge.upload(note.vault_id, file);
      return /^Attachments\/[^/]+$/.test(path) ? path.split('/')[1] : path; // by its name, as Obsidian embeds it
    } catch (err) {
      toast(`Couldn’t add the image: ${err instanceof Error ? err.message : 'try again'}`, { tone: 'error' });
      return null;
    }
  }

  const hooks: Hooks = {
    suggest, resolves, open: openLink, link: openUrl, picture, paste,
    change: (text) => {
      full = raw ? text : front + text + tail;
      saver?.change(full);
    },
    save: () => void saver?.commit(),
    raw: () => toggleRaw(),
  };

  /** A conflict settled with this text, over `theirs`: committed now, or opened to edit first (a merge by hand). */
  function settle(theirs: Note, text: string, now: boolean, asRaw = false) {
    note = theirs;
    saver?.settle(theirs, text, now);
    show(text, asRaw);
  }

  /** Theirs taken; yours for ten seconds more: Undo shows the two again, on this note's page, wherever you are. */
  function takeTheirs(mine: string, base: string, theirs: Note) {
    note = theirs;
    saver?.reset(theirs);
    show(theirs.body);
    toast('Took theirs: yours is gone once this goes', { ms: 10_000, action: { label: 'Undo', run: () => {
      if (saver && note?.vault_id === theirs.vault_id && note.path === theirs.path) return saver.conflict({ base, mine, theirs });
      // Elsewhere now: yours as a draft of an older version, which opening the note shows as this conflict again.
      void drafts.put({ key: draftKey(theirs.vault_id, theirs.path), text: mine, etag: '', base, at: new Date().toISOString() })
        .then(() => (location.hash = noteHref(theirs.vault_id, theirs.path)));
    } } });
  }

  const refusal = (err: unknown) => (err instanceof HttpError && err.status === 409 ? 'There’s a note at this path already.' : err instanceof Error ? err.message : 'Try again.');

  async function submitForm(s: Submit): Promise<string | null> {
    if (form?.mode === 'new') {
      try {
        const n = await knowledge.create(s.vault, s.path, newNote(s.title, s.type, vaultOf(s.vault)?.tag ?? null, board.today()));
        form = null;
        location.hash = noteHref(n.vault_id, n.path);
        return null;
      } catch (err) {
        return refusal(err);
      }
    }
    const r = await rename(s, form?.start.title ?? '', true);
    if (r.why === null || r.made) form = null; // done, even when something after it wasn't: said in a toast (rename)
    return r.made ? null : r.why;
  }

  type Renamed = { why: string | null; made: boolean }; // made: renamed (or the title handed to the editor), whatever came after

  /** Rename or move, from its dialog or the title typed over (NoteTitle): what you typed committed first, then the file
   *  renamed (every link to it rewritten, in the same commit), then a frontmatter `title:` set to the new title. Once the
   *  rename is asked the title is written to the renamed note whether you're still on it or not; the page (`note`,
   *  `saver`, the address) is touched only while you are: `saver` is still this note's (leave() sets it null, on
   *  another note and on leaving the page). `why` it wasn't done, or what wasn't after it, else null; said in a toast
   *  too once the field or the dialog is gone with the note, and (`sayMade`: the dialog, which closes) when it's made. */
  async function rename(s: Submit, from: string, sayMade = false): Promise<Renamed> {
    const old = saver, was = note;
    if (!old || !was) return { why: null, made: false };
    const moving = s.path !== was.path, retitle = s.title !== from && retitled(full, s.title) !== null;
    if (!moving && !retitle) return { why: null, made: false };
    /** `k`: the save that's this note's while you're on it; null: you went elsewhere before the answer. */
    const end = (why: string | null, made: boolean, k: NoteSave | null): Renamed => {
      if (why && (!k || saver !== k || (made && sayMade))) toast(why, { tone: 'error' });
      return { why, made };
    };
    await old.commit();
    if (old.state !== 'saved') return end(local ? 'Save your changes first.' : 'Save your changes first: they haven’t reached GitHub yet.', false, old);
    if (saver !== old && !moving) return end('You left the note before its title was saved: nothing changed.', false, null);
    const committed = full; // still this note's while you're on it; read nowhere else
    let n = was, keeper = old;
    if (moving) {
      try {
        n = await knowledge.rename(was.vault_id, was.path, s.path);
      } catch (err) {
        return end(refusal(err), false, old);
      }
      if (saver !== old) return end(await finishAway(was, n, retitle ? s.title : null), true, null);
      endInline();
      old.drop();
      keeper = saver = new NoteSave(noteUrl(n.vault_id, n.path), draftKey(n.vault_id, n.path), n, saved);
      note = n;
      asking = null;
      location.hash = noteHref(n.vault_id, n.path);
      if (n.body !== committed && full === committed) show(n.body, raw); // its own links to itself, rewritten
      else if (n.body !== committed) {
        const m = merged(committed, full, n.body); // and what you typed while it went
        if (!m.clean) {
          keeper.conflict({ base: committed, mine: (retitle && retitled(full, s.title)) || full, theirs: n });
          return end('Renamed. What you typed meanwhile and the renamed note differ: settle it below.', true, keeper);
        }
        show(m.text, raw);
      }
    }
    const titled = retitle ? retitled(full, s.title) : null;
    if (titled !== null && raw) show(titled, true);
    else if (titled !== null) {
      const head = retitled(front, s.title); // the editor's own split, never a new one: a blank line typed at the top stays the text's
      if (head !== null) [full, front] = [titled, head];
      else editor?.become(titled.slice(0, titled.length - tail.length)); // the frontmatter was typed into the text: changed there (`full` follows), as you may be typing
    }
    if (full === n.body) return end(null, true, keeper);
    keeper.change(full);
    await keeper.commit();
    return end(['offline', 'failed', 'conflict'].includes(keeper.state) ? unsaved(keeper, moving, retitle) : null, true, keeper);
  }

  const unsaved = (k: NoteSave, moving: boolean, retitle: boolean) =>
    `${!retitle ? 'Renamed, but what you typed isn’t saved' : moving ? 'Renamed, but its new title isn’t saved' : 'The new title isn’t saved'}: ${k.state === 'offline' ? 'you’re offline, it’s kept here' : k.state === 'conflict' ? 'the note changed elsewhere' : k.error || 'try again'}.`;

  /** The rename's answer came once you'd gone elsewhere: what you typed meanwhile and the title written to the renamed
   *  note all the same, by a save of its own. What you typed is the old path's draft: leaving saved it there, refused
   *  with the note moved. One that doesn't merge with the renamed note waits as the new path's draft, from an older
   *  version (as takeTheirs' Undo), so opening the note shows the two. Why not saved, else null. */
  async function finishAway(was: Note, n: Note, title: string | null): Promise<string | null> {
    const from = draftKey(was.vault_id, was.path), to = draftKey(n.vault_id, n.path);
    const d = await drafts.get(from);
    let text = n.body;
    if (d && d.text !== n.body) {
      const m = merged(d.base, d.text, n.body);
      if (!m.clean) {
        await drafts.put({ key: to, text: (title !== null && retitled(d.text, title)) || d.text, etag: '', base: d.base, at: new Date().toISOString() });
        await drafts.del(from);
        return 'Renamed. What you typed meanwhile and the renamed note differ: open it to settle them.';
      }
      text = m.text;
    }
    const titled = (title !== null && retitled(text, title)) || text;
    let why: string | null = null;
    if (titled !== n.body) {
      const k = new NoteSave(noteUrl(n.vault_id, n.path), to, n, (m) => knowledge.keep(m));
      k.change(titled);
      await k.leave(); // its draft kept, under the new path, when it can't be saved
      if (k.state !== 'saved') why = unsaved(k, true, title !== null);
    }
    if (d) await drafts.del(from);
    return why;
  }

  const renameTo = (title: string) =>
    note ? rename({ vault: note.vault_id, path: pathFor(note.path.split('/').slice(0, -1).join('/'), title), title, type: null }, note.title).then((r) => r.why) : Promise.resolve(null);

  // --- Start writing (#90) ---------------------------------------------------------------------------------------------

  const FIRST = 'Untitled.md'; // the first note: its title is its name until you rename it (no frontmatter)
  let starting = $state(false);
  let typeIn = false; // the caret in the editor once it shows: the note Start writing opened
  /** The notes base kept in loam, made or the one there is, and its first note opened to type in: one made now, or
   *  the one another tab made (409). */
  async function startWriting() {
    starting = true;
    try {
      const { id } = await api.post<{ id: number }>('/vaults/start', {});
      // written first: the write waits for the base's first sync (its run lock), which a read of its notes doesn't
      await knowledge.create(id, FIRST, '').catch((err) => { // there already (another tab's) is as good as made now
        if (!(err instanceof HttpError && err.status === 409 && err.code === 'exists')) throw err;
      });
      await knowledge.load();
      typeIn = true;
      location.hash = noteHref(id, FIRST);
    } catch (err) {
      const busy = err instanceof HttpError && (err.code === 'busy' || err.status === 502 || err.status === 503); // its first sync, still running
      toast(busy ? 'loam is still setting your notes up: try again in a moment' : `Couldn’t start: ${err instanceof Error ? err.message : 'try again'}`, { tone: 'error' });
    } finally {
      starting = false;
    }
  }
  $effect(() => {
    if (editor && typeIn) {
      typeIn = false;
      editor.focus();
    }
  });

  // Make it intelligent (#91, #93): until the notes kept in loam are set up (GET /reading/knowledge/setup?base_id=, its
  // `complete`), the list offers the short list that sets them up (MakeIntelligent.svelte); done, the vaults and the setup
  // are read again, so Ask an agent and Change… are there at once, and the list says when the curator last ran and runs next.
  let intelligent = $state<Vault | null>(null);
  let intelligentFrom: HTMLElement | null = null;
  let backlogRead = $state(0); // the setup's last step chooses the pace: the line under the base reads it again once it closes
  let brains = $state<Record<number, Intelligent>>({});
  function readBrains() {
    for (const v of knowledge.vaults?.filter((x) => x.local) ?? [])
      void api.get<Intelligent>(`/reading/knowledge/setup?base_id=${v.id}`).then((s) => (brains[v.id] = s), () => {});
  }
  $effect(() => {
    if (knowledge.vaults?.some((v) => v.local)) untrack(readBrains);
  });

  // Activate the notes here: the base kept in loam switched on, as Settings → Sources does (owner-only), its setup read
  // again (switched off, it says `notes_off`); the button gone, the focus on the list, as ListPane gives it.
  let activating = $state(false);
  async function activate(v: Vault, button: HTMLButtonElement) {
    activating = true;
    try {
      await api.patch(`/integrations/${v.id}`, { enabled: true });
      await knowledge.load();
      readBrains();
      toast('Your notes are switched on'); // the notice is gone: said, as Settings' Enabled is
      await tick();
      listEl?.closest<HTMLElement>('aside')?.focus();
    } catch (err) {
      toast(`Couldn’t switch them on: ${err instanceof Error ? err.message : 'try again'}`, { tone: 'error' });
      activating = false;
      await tick();
      button.focus(); // enabled again: the focus back where it was, not on the page
    } finally {
      activating = false;
    }
  }

  // No backup folder (Settings → Backups): the notes kept in loam say so, as loam's backup is their only other copy.
  let unbacked = $state(false);
  $effect(() => {
    if (knowledge.vaults?.some((v) => v.local)) untrack(() => void api.get<{ mounted: boolean }>('/backups').then((b) => (unbacked = !b.mounted), () => {}));
  });

  function newForm() {
    const v = knowledge.scope !== 'all' && writable.some((w) => String(w.id) === knowledge.scope) ? Number(knowledge.scope) : writable[0]?.id;
    if (v !== undefined) form = { mode: 'new', start: { vault: v, title: '', folder: null } };
  }

  /** Deleted at once from here; on GitHub when its ten seconds of Undo are up (or the page closes first). */
  async function remove() {
    const s = saver;
    if (!note || !s) return;
    await s.leave(); // what you typed lands first (saved() keeps `note` up to date), so Undo brings it back
    if (!note || saver !== s) return; // you went elsewhere meanwhile
    const n = note;
    if (!s.dirty && !s.clash) s.drop(); // else its draft stays, for Undo: offline, refused, a conflict or markers kept it
    saver = null;
    const deleted = knowledge.deleteLater(n);
    note = null;
    location.hash = '#/knowledge';
    let undone = false;
    toast(`Deleted “${n.title}”`, { ms: 10_000, onclose: () => !undone && deleted.commit(), action: { label: 'Undo', run: () => {
      undone = true;
      void deleted.undo().then(() => (location.hash = noteHref(n.vault_id, n.path)));
    } } });
  }

  async function append(e: SubmitEvent) {
    e.preventDefault();
    if (!note || !addition.trim()) return;
    appending = true;
    try {
      note = await knowledge.append(note.vault_id, note.path, addition);
      addition = '';
    } catch (err) {
      toast(`Couldn’t add it: ${err instanceof Error ? err.message : 'try again'}`, { tone: 'error' });
    } finally {
      appending = false;
    }
  }

  // #/knowledge/needs/<vault> (a receipt's or the changelog's question about a source of that vault): Changes, at Needs
  // you, and the address back to the list's. Needs you lists the vaults in scope, so a scope that hides that vault gives
  // way to it (to All, if it's gone), and a search to the tabs. Already on Changes in a scope that shows it, only the
  // focus moves: older days of the changelog you loaded stay.
  let needsHeading: HTMLElement | undefined = $state();
  $effect(() => {
    if (route.view !== 'list' || route.needs === undefined || !knowledge.vaults) return; // Changes needs the vaults to show theirs
    const vault = route.needs;
    untrack(() => {
      history.replaceState(history.state, '', '#/knowledge');
      hash = location.hash;
      const hidden = knowledge.scope !== 'all' && knowledge.scope !== String(vault);
      if (hidden) knowledge.pick(knowledge.vaults!.some((v) => v.id === vault) ? String(vault) : 'all');
      const searching = !!q.trim();
      q = '';
      found = null;
      const ready = tab === 'changes' && !hidden && !searching ? Promise.resolve() : pickTab('changes');
      void ready.then(tick).then(() => {
        needsHeading?.focus({ preventScroll: true });
        needsHeading?.scrollIntoView({ block: 'start' });
      });
    });
  });

  async function pickTab(t: Tab) {
    tab = t;
    if (t === 'changes') {
      await Promise.all([knowledge.loadChanges(), knowledge.loadReview(), knowledge.loadLog()]);
      // What's new is decided once per visit and vault, so switching scope and back doesn't wipe it.
      fresh = { ...fresh, ...Object.fromEntries(knowledge.inScope.map((v) => [v.id, new Set([...(fresh[v.id] ?? []), ...knowledge.fresh(v.id)])])) };
      knowledge.markSeen();
    }
  }

  function pickScope(scope: string) {
    knowledge.pick(scope);
    if (tab === 'changes') void pickTab('changes');
    if (q.trim()) search();
  }

  function search() {
    clearTimeout(timer);
    const words = q.trim();
    if (!words) {
      found = null;
      return;
    }
    const scope = knowledge.scope;
    timer = setTimeout(async () => {
      const hits = await knowledge.search(words);
      if (q.trim() === words && knowledge.scope === scope) found = hits; // else a newer search runs
    }, 250);
  }

  // Arrows move through the list; Esc leaves a note (or a change) for the list, where you were.
  function onListKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    if (e.target instanceof HTMLElement && e.target.closest('input, select, textarea')) return; // theirs: a field's own arrows
    const items = [...(listEl?.querySelectorAll<HTMLElement>('a.item') ?? [])].filter((el) => el.offsetParent !== null);
    if (!items.length) return;
    e.preventDefault();
    const at = items.indexOf(document.activeElement as HTMLElement);
    items[Math.max(0, Math.min(items.length - 1, at < 0 ? 0 : at + (e.key === 'ArrowDown' ? 1 : -1)))].focus();
  }
  function onKey(e: KeyboardEvent) {
    if (form) return; // the form's own
    if ((e.metaKey || e.ctrlKey) && !e.altKey && (e.key === 's' || e.key === 'e') && saver && route.view === 'note' && !e.defaultPrevented) {
      e.preventDefault(); // ⌘S commits now, ⌘E toggles raw, wherever the focus is on the note's page (the editor's own keys did it there)
      if (e.key === 's') void saver.commit();
      else toggleRaw();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'j' && route.view === 'note' && askable && !e.defaultPrevented
        && !(e.target instanceof Element && e.target.closest('[data-passage-panel]'))) { // typing in the panel: its chat and draft stay
      e.preventDefault(); // ⌘J: the selection's menu, Change… focused, for text selected in the editor; else ask an agent
      held = null; // as it's selected now: what the menu kept is for a tap on Ask, and a click's selectionchange can come after this key
      if (editable && editor?.selected()) void menuByKeys();
      else void ask();
      return;
    }
    if (listEl?.contains(document.activeElement)) onListKey(e);
    if (e.key === 'Escape' && selMenu && !e.defaultPrevented) return void (selMenu = null); // the reading view's menu first
    if (e.key === 'Escape' && e.target instanceof Node && barEl?.contains(e.target)) return void editor?.focus(); // from the change's bar back to the text, as Esc came
    if (e.key !== 'Escape' || !open || e.defaultPrevented) return;
    const typing = e.target instanceof HTMLElement && e.target.closest('input, textarea, select, [contenteditable]');
    if (typing) return;
    leaving = route.view === 'note' ? `${route.vault}:${route.path}` : null; // focused once the list shows it (a phone: only then)
    location.hash = '#/knowledge';
  }
  let leaving: string | null = null;

  // --- a passage's panel -------------------------------------------------------------------------------------------

  let asking = $state<{ anchor: Anchor; chat: string | null } | null>(null);
  let mark = $state<{ from: number; to: number; n: number } | null>(null);

  /** Where the editor's text starts in the file: after the frontmatter it was opened without (`show`'s, not this
   *  version's: a blank line typed at the top would be the frontmatter's in a new split), unless it shows the raw file. */
  const editorStart = () => (raw ? 0 : front.length);
  /** Where it ends: before the closing sections it was opened without (`show`'s, not this version's: a line break typed
   *  at the end would be the tail's in a new split), unless it shows the raw file. A note that doesn't end with them
   *  any more maps nowhere: "Select the passage again". */
  const editorEnd = (body: string) => (raw || !body.endsWith(tail) ? body.length : body.length - tail.length);

  /** The whole note as a chat's anchor, before the chat is made: no range; the server's anchor brings its passage. */
  const wholeOf = (n: Note): Anchor => ({ vault_id: n.vault_id, path: n.path, from: null, to: null, passage: null, etag: n.etag });

  /** The passage selected, as a chat's anchor; nothing selected, the whole note. In the editor, committed first, so
   *  it's a range of the note as it's saved; a note without its editor, from its reading view. */
  async function ask() {
    selMenu = null;
    if (!note || note.truncated) return toast(local ? 'This note is over 2 MB, too large to open here' : 'This note is over 2 MB: open it in Obsidian', { tone: 'error' });
    if (!editable) return askReading(note);
    if (!editor || !saver) return toast('Ask once the note’s editor shows', { tone: 'error' });
    const whole = !editor.selected();
    await saver.commit();
    const sel = editor?.selected();
    if (!note || !saver || saver.state !== 'saved' || (!whole && !sel)) {
      return toast(`Save your changes first: ${whole ? 'the agent reads the note' : 'the passage has to be in the note'} as it’s saved`, { tone: 'error' });
    }
    if (whole || !sel) return void (asking = { anchor: wholeOf(note), chat: null });
    openAnchor(passage(note, toBody(note.body, editorStart(), sel.doc, sel.from, sel.to, editorEnd(note.body))));
  }

  /** The selection's range of the note as its anchor, or why not. */
  function passage(n: Note, r: { from: number; to: number; passage: string } | null): Anchor | string {
    if (!r) return 'Select the passage again: the note changed';
    if ([...r.passage].length > PASSAGE_MAX) return `Select less: a passage is at most ${PASSAGE_MAX.toLocaleString('en-GB')} characters`;
    return { vault_id: n.vault_id, path: n.path, from: r.from, to: r.to, passage: r.passage, etag: n.etag };
  }

  /** The panel for this anchor, or the toast that says why there's none. */
  const openAnchor = (a: Anchor | string) => (typeof a === 'string' ? toast(a, { tone: 'error' }) : void (asking = { anchor: a, chat: null }));

  /** The selection in a reading view as its note's anchor, or why it can't be; null when nothing there is selected. The
   *  view renders `readText`, the file after its frontmatter and before its closing sections, with `\n` line endings:
   *  mapped there, then to the whole file. */
  function readingPick(n: Note): Anchor | string | null {
    const sel = getSelection();
    const picked = bodyEl && sel?.rangeCount ? ends(bodyEl, sel.getRangeAt(0)) : null;
    if (!bodyEl || !picked) return null;
    const text = readText.replace(/\r\n?/g, '\n');
    const got = fromReading(text, bodyEl, picked.start, picked.end, picked.selected);
    if ('error' in got) return got.error;
    return passage(n, n.body.endsWith(n.text) ? toBody(n.body, n.body.length - n.text.length, text, got.from, got.to, n.body.length - readTail.length) : null);
  }

  /** A note without its editor: asked only, about the selection in its reading view (as it was when its menu
   *  opened, if a tap on Ask took it away, as iOS can), or whole with none there. */
  function askReading(n: Note) {
    const pick = readingPick(n) ?? (held?.note === n ? held.pick : null);
    held = null;
    openAnchor(pick ?? wholeOf(n));
  }

  /** The panel closed: the note's own address again, without the chat. */
  function closePanel() {
    asking = null;
    if (route.view === 'note' && route.chat) {
      history.replaceState(history.state, '', noteHref(route.vault, route.path));
      hash = location.hash;
    }
    void tick().then(() => editor?.focus()); // back where you selected the passage
  }

  // #/…?chat=<id>, from Chat: that chat's panel, its passage marked.
  $effect(() => {
    const r = route, n = note;
    if (r.view !== 'note' || !r.chat || !n) return;
    const id = r.chat;
    untrack(() => {
      if (asking?.chat === id) return;
      api.get<Thread>(`/chat/conversations/${id}`).then((t) => {
        if (route.view !== 'note' || route.chat !== id) return;
        // Only this note's chat: a stale or made-up link mustn't open another note's passage here, marked in this one.
        if (t.anchor?.vault_id === route.vault && t.anchor.path === route.path) asking = { anchor: t.anchor, chat: id };
        else {
          toast('That chat isn’t about a passage of this note', { tone: 'error' });
          history.replaceState(history.state, '', noteHref(route.vault, route.path));
          hash = location.hash;
        }
      }).catch(() => toast('That chat no longer exists', { tone: 'error' }));
    });
  });

  // The passage marked in the editor while its panel is open: when it opens or moves, and in a new editor. Then the editor
  // carries it through your typing. A new editor can show edits not saved yet: its frontmatter's length is then not the
  // saved file's, so both starts are tried, and the text up to the passage's end has to be the file's, or nothing is marked.
  $effect(() => {
    const a = asking?.anchor;
    void mount;
    untrack(() => {
      const at = (n: Note, from: number, to: number) => {
        const text = (raw ? full : full.slice(front.length, full.length - tail.length)).replace(/\r\n?/g, '\n'), e = editorEnd(n.body);
        return toDoc(n.body, editorStart(), text, from, to, e) ?? (raw ? null : toDoc(n.body, frontOf(n.body)[0].length, text, from, to, e));
      };
      const r = a && a.from !== null && a.to !== null && note && a.vault_id === note.vault_id && a.path === note.path && a.etag === note.etag ? at(note, a.from, a.to) : null;
      mark = r ? { ...r, n: 1 } : null;
    });
  });

  // --- the selection's menu ---------------------------------------------------------------------------------------

  let selMenu = $state<{ x: number; y: number } | null>(null);
  let selMenuEl = $state<HTMLElement>();
  let selMenuRef = $state<InkMenu>();
  let noteSection = $state<HTMLElement>();
  let bodyEl = $state<HTMLElement>(); // the reading view
  let selLong = $state(false); // the editor's selection, when its menu was placed, is over PASSAGE_MAX: Change… is off
  /** Under the selection's end, or above its start when there's no room below; kept in the note's visible part. */
  function placeMenu() {
    const sel = editable ? editor?.selected() : null;
    selLong = !!sel && !!note && overMax(note.body, editorStart(), sel.doc, sel.from, sel.to, editorEnd(note.body));
    const box = editable ? editor?.selectionBox() : readingBox(), room = noteSection?.getBoundingClientRect(), seen = pane?.getBoundingClientRect();
    if (!box || !room || !seen) return void (selMenu = null);
    const [w, h] = [selMenuEl?.offsetWidth ?? 200, selMenuEl?.offsetHeight ?? 40];
    const [left, right, top, bottom] = [seen.left - room.left + 8, seen.right - room.left - w - 8, seen.top - room.top + 8, seen.bottom - room.top - h - 8];
    let y = box.to.bottom - room.top + 4;
    if (y > bottom) y = box.from.top - room.top - h - 4;
    selMenu = { x: Math.max(left, Math.min(box.to.left - room.left, right)), y: Math.max(top, Math.min(y, bottom)) };
  }

  async function onSettle(on: boolean) {
    if (!on || !askable) return void (selMenu = null); // Change… and Ask an agent: no agent reads it, neither (#87)
    if (route.view !== 'note') return;
    placeMenu();
    await tick();
    if (selMenu) placeMenu(); // measured now
  }

  /** ⌘J with text selected in the editor: its menu, the focus on its first item, Change…. */
  async function menuByKeys() {
    changeBox = null;
    placeMenu();
    await tick();
    if (!selMenu) return;
    placeMenu();
    selMenuRef?.focus();
  }

  /** Closed; `back` (by the keys): the focus in the editor again, the selection as it was (no new one: no menu again). */
  function closeSelMenu(back: boolean) {
    selMenu = null;
    if (back) editor?.focus();
  }

  /** In the editor while its menu is open: ↓ goes into the menu, Esc closes it. Tab is the editor's: it indents. With
   *  a change in place's bar and no menu, Esc goes to the bar (Stop, or Undo · Done), as Tab can't. */
  function onEditorKey(e: KeyboardEvent) {
    if (!(e.target instanceof Element) || !e.target.closest('.cm-editor')) return;
    if (!selMenu && inline && e.key === 'Escape' && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey
        && !e.target.closest('.cm-editor')?.querySelector('.cm-tooltip-autocomplete')) { // `[[`'s completion: Esc is its own
      barEl?.querySelector<HTMLElement>('button')?.focus();
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (!selMenu) return;
    if (e.key === 'ArrowDown' && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) selMenuRef?.focus();
    else if (e.key === 'Escape') closeSelMenu(true);
    else return;
    e.preventDefault();
    e.stopPropagation(); // not CodeMirror's: its ↓ would move the caret
  }

  function onPagePress(e: PointerEvent) {
    pressedAsk = e.target instanceof Element && !!e.target.closest('[data-ask]');
    if (selMenu && !selMenuEl?.contains(e.target as Node)) selMenu = null;
    if (more && !moreEl?.contains(e.target as Node) && !moreBtn?.contains(e.target as Node)) more = null; // ⋯ itself toggles it
    if (changeBox && !changeEl?.contains(e.target as Node)) changeBox = null;
    if (bodyEl?.contains(e.target as Node)) pressing = true;
  }

  // The reading view's selection: its menu when it settles, as the editor's (the pointer let go, or a pause after
  // the keys or a phone's handles moved it), never while dragging; gone when the selection goes.
  // A press on Ask keeps the menu and what it was opened on: on iOS the tap can take the selection away first.
  const SETTLE_MS = 400;
  let pressing = false;
  let pressedAsk = false;
  let held: { note: Note; pick: Anchor | string | null } | null = null;
  let settling: ReturnType<typeof setTimeout> | undefined;
  /** The reading view's selection on screen: its first line's start and its last line's end; null when none is there. */
  function readingBox(): { from: DOMRect; to: DOMRect } | null {
    const sel = getSelection(), r = sel?.rangeCount ? sel.getRangeAt(0) : null;
    if (!r || r.collapsed || !bodyEl || !r.intersectsNode(bodyEl)) return null;
    const lines = [...r.getClientRects()].filter((b) => b.width > 0);
    const [a, b] = [lines[0], lines.at(-1)];
    return a && b ? { from: new DOMRect(a.left, a.top, 0, a.height), to: new DOMRect(b.right, b.top, 0, b.height) } : null;
  }
  function readingMoved(wait: number) {
    if (editable || !bodyEl || pressedAsk) return;
    clearTimeout(settling);
    selMenu = null;
    held = null;
    if (!pressing) settling = setTimeout(() => {
      if (!readingBox() || !note) return;
      held = { note, pick: readingPick(note) };
      void onSettle(true);
    }, wait);
  }
  function onPageRelease() {
    setTimeout(() => (pressedAsk = false)); // after its click
    if (!pressing) return;
    pressing = false;
    readingMoved(0); // after the browser has taken the pointer's last move
  }

  // --- a change in place (#87) ------------------------------------------------------------------------------------

  type Inline = {
    id: number; key: string; mount: number; anchor: Anchor;
    original: string; // the passage as the editor had it when asked: placed only where it's still exactly this
    phase: 'waiting' | 'placed' | 'stale' | 'answer' | 'failed';
    chat: string | null; turn: string | null; // the request and its reply, once made
    text?: string; // the change that couldn't be placed (stale), the reply (answer), or why (failed)
  };
  let inline = $state.raw<Inline | null>(null); // replaced whole, never changed in place: compared by `id`
  let inlineIds = 0;
  let news = $state(''); // said to a screen reader as it happens
  /** Said to a screen reader: the region emptied first, so the same words said again are read out again. */
  function say(words: string) {
    news = '';
    void tick().then(() => (news = words));
  }
  /** Whether the focus is on the change's bar (or nowhere): its buttons change with its state, so it's put on the new
   *  ones, never dropped to the page, where Esc would leave the note. */
  const onBar = () => !document.activeElement || document.activeElement === document.body || !!barEl?.contains(document.activeElement);
  let changeBox = $state<{ x: number; y: number } | null>(null);
  let changeEl = $state<HTMLElement>();
  let changeInput = $state<HTMLInputElement>();
  let changeWords = $state('');
  let barEl = $state<HTMLElement>();
  const keyOf = (n: Note) => `${n.vault_id}:${n.path}`;
  const changeWhy = $derived(note ? changeOff({
    editable, generated: under(note.path, vaultNow?.generated_indexes ?? []), chief: vaultNow?.chief_reads,
    privateNote: !!note.private && vaultNow?.source_level !== 'private', long: !!selMenu && selLong, waiting: inline?.phase === 'waiting',
  }) : null);

  /** Change… in the menu: the field at the selection, or why not. */
  async function openChange() {
    if (changeWhy) return toast(changeWhy, { tone: 'error' });
    const at = selMenu;
    selMenu = null;
    if (!at || !editor?.selected()) return toast('Select the text to change', { tone: 'error' });
    changeWords = '';
    changeBox = at;
    await tick();
    changeInput?.focus();
  }

  /** The field closed; `back` (Esc): the focus in the editor again, the selection as it was. */
  function closeChange(back: boolean) {
    changeBox = null;
    if (back) editor?.focus();
  }

  /** Ask your chief of staff for this change to the selected passage: the note committed first, so the passage is the
   *  note's as it's saved (its version in the vault's history), then the request; the passage shimmers meanwhile. */
  async function submitChange(words: string) {
    const said = words.trim();
    if (!said) return;
    changeBox = null;
    editor?.focus(); // the field is gone: back to the text, which stays editable; Esc reaches the bar
    if (inline?.phase === 'placed') doneChange();
    else if (inline) dismissChange();
    if (changeWhy) return toast(changeWhy, { tone: 'error' });
    const key = note && keyOf(note), ed = editor, s = saver, m = mount;
    if (!key || !ed || !s) return;
    if (s.held) return toast('Take the conflict markers out first: the passage has to be in the note as it’s saved', { tone: 'error' });
    await s.commit(); // what you typed lands first: `note` is then the version saved, which the anchor is of
    const n = note, sel = ed.selected();
    if (!n || keyOf(n) !== key || editor !== ed || saver !== s || s.state !== 'saved' || !sel) {
      return toast('Save your changes first: the passage has to be in the note as it’s saved', { tone: 'error' });
    }
    const a = passage(n, toBody(n.body, editorStart(), sel.doc, sel.from, sel.to, editorEnd(n.body)));
    if (typeof a === 'string') return toast(a, { tone: 'error' });
    ed.startChange(sel.from, sel.to);
    ed.select(sel.to, sel.to); // the caret after it: no selection, so no menu on it while it shimmers
    const mine: Inline = { id: ++inlineIds, key: keyOf(n), mount: m, anchor: a, original: sel.doc.slice(sel.from, sel.to), phase: 'waiting', chat: null, turn: null };
    inline = mine;
    say('Changing the selected text. Escape in the note goes to Stop.');
    try {
      const t = await api.post<Thread>('/chat/changes', { text: said, anchor: { vault_id: a.vault_id, path: a.path, from: a.from, to: a.to, passage: a.passage, etag: a.etag } });
      const turn = t.messages.at(-1)?.id ?? null;
      if (inline?.id !== mine.id) return void (turn && api.post(`/chat/messages/${turn}/stop`).catch(() => {})); // stopped or left meanwhile
      inline = { ...mine, chat: t.id, turn };
    } catch (err) {
      if (inline?.id !== mine.id) return;
      ed.endChange();
      inline = null;
      news = '';
      toast(err instanceof Error ? err.message : 'Couldn’t ask for the change', { tone: 'error' });
    }
  }

  // While a change is on its way, its request's events stream, as the panel follows a chat; asked every few seconds when
  // that's silent.
  const following = $derived(inline?.phase === 'waiting' ? inline.chat : null);
  $effect(() => {
    const id = following;
    if (!id) return;
    const stream = typeof EventSource === 'undefined' ? null : new EventSource(`/ui/api/chat/conversations/${id}/events`);
    let heard = Date.now() - 15_000;
    stream?.addEventListener('message', (e) => {
      heard = Date.now();
      arrived(id, JSON.parse(e.data) as Thread);
    });
    stream?.addEventListener('ping', () => (heard = Date.now()));
    stream?.addEventListener('end', () => stream.close());
    const timer = setInterval(() => {
      if (needsPoll(stream?.readyState ?? null, heard, Date.now())) void api.get<Thread>(`/chat/conversations/${id}`).then((t) => arrived(id, t), () => {});
    }, 2500);
    return () => {
      clearInterval(timer);
      stream?.close();
    };
  });

  /** The request as it is now: once its reply is in, the change placed (the passage still exactly as asked, in this
   *  note's editor), or shown with Copy (it changed meanwhile), or the reply that proposed none, or why it failed. */
  function arrived(id: string, t: Thread) {
    const c = inline, reply = t.messages.at(-1);
    if (!c || c.chat !== id || c.phase !== 'waiting' || !reply || reply.id !== c.turn || onItsWay(reply)) return; // its own turn's reply only
    const ed = editor;
    if (onBar()) void tick().then(() => barEl?.querySelector<HTMLElement>('button')?.focus()); // Stop gone: Undo, or Close
    if (reply.state === 'failed') {
      ed?.endChange();
      inline = { ...c, phase: 'failed', text: reply.error ?? 'The agent couldn’t answer' };
      say(`Couldn’t change it: ${inline.text}`);
      return;
    }
    if (!reply.proposal) {
      ed?.stillChange(); // the passage kept in view, unmarked, for Ask about this
      inline = { ...c, phase: 'answer', text: reply.text };
      say(`No change proposed: ${reply.text}`);
      return;
    }
    const text = reply.proposal.text.replace(/\r\n?/g, '\n'); // the editor's line breaks
    const at = ed?.changeRange();
    if (!ed || !placeable(c.original, at?.text ?? null, !!note && keyOf(note) === c.key && mount === c.mount)) {
      ed?.endChange();
      inline = { ...c, phase: 'stale', text };
      say('The passage changed while the agent worked, so nothing was put in: copy the new text instead.');
      return;
    }
    saver?.pause(true); // before it goes in: its own edit mustn't start the pause's commit
    ed.place(text);
    inline = { ...c, phase: 'placed' };
    say('Changed. Undo puts the text back; Done keeps it. Escape in the note goes to them.');
  }

  /** You typed in the editor while a change was on its way (inside the passage: it stops) or put in (the usual
   *  pause's commit again). */
  function onEditorChange(what: 'inside' | 'typed' | 'undone' | 'across') {
    const c = inline;
    if (c?.phase === 'waiting' && what === 'inside') return void stopChange('Stopped: you changed the passage, so nothing was changed.');
    if (c?.phase !== 'placed') return;
    const r = editor?.changeRange();
    saver?.pause(false);
    if (what === 'undone' && r?.text === c.original) { // ⌘Z took the change back: as Undo, its bar gone
      editor?.endChange();
      inline = null;
      say('Undone: the text is as it was.');
    } else if (what === 'across') { // edited across its edge, or emptied it: Undo couldn't put back the original exactly
      editor?.endChange();
      inline = null;
      say('Kept: you edited across the changed text, so its Undo is gone. ⌘Z still takes it back.');
    }
  }

  /** Stop: the request ends (its turn stopped), and nothing is changed. `keepalive`: as the page closes, so it gets out. */
  async function stopChange(said = 'Stopped: nothing was changed.', keepalive = false) {
    const c = inline;
    if (c?.phase !== 'waiting') return;
    const back = !!barEl?.contains(document.activeElement);
    editor?.endChange();
    inline = null;
    say(said);
    if (back) editor?.focus(); // its bar gone: the text, never the page
    if (c.turn) await api.post(`/chat/messages/${c.turn}/stop`, undefined, { keepalive }).catch(() => {}); // over already: nothing to stop
  }

  function undoChange() {
    const c = inline;
    if (c?.phase !== 'placed') return;
    editor?.restore(c.original);
    saver?.pause(false);
    inline = null;
    say('Undone: the text is as it was.');
    editor?.focus();
  }

  function doneChange() {
    if (inline?.phase !== 'placed') return;
    editor?.endChange();
    saver?.pause(false);
    if (!saver?.held) void saver?.commit(); // conflict markers: on ⌘S only, as ever
    inline = null;
    say('Kept.');
    editor?.focus();
  }

  function dismissChange() {
    editor?.endChange();
    inline = null;
    news = '';
    editor?.focus();
  }

  /** No change proposed: the panel about the same passage, where it is now. */
  function askAbout() {
    const r = editor?.changeRange();
    dismissChange();
    if (!r) return;
    editor?.select(r.from, r.to);
    void ask();
  }

  async function copyChange() {
    if (inline?.text) await navigator.clipboard.writeText(inline.text).then(() => toast('Copied'), () => toast('Couldn’t copy', { tone: 'error' }));
  }

  /** Leaving the note (or the page): a change on its way stops; one put in is committed with the rest (saver.leave). */
  function endInline() {
    changeBox = null;
    if (inline?.phase === 'waiting') void stopChange();
    inline = null;
  }

  // A new editor (Markdown switched, a draft taken up): Undo ends, the change put in committed as Done would; one on its
  // way stops, as its passage is no longer where it was asked from.
  $effect(() => {
    const m = mount;
    untrack(() => {
      const c = inline;
      if (!c || c.mount === m) return;
      if (c.phase === 'waiting') void stopChange('Stopped: the editor changed, so nothing was changed.');
      else {
        if (c.phase === 'placed') {
          saver?.pause(false);
          if (!saver?.held) void saver?.commit(); // a merge by hand's conflict markers: on ⌘S only, as ever
        }
        inline = null;
      }
    });
  });

  /** What Share sends: the note as it's saved, rendered for the page; what you typed is saved first, or nothing is sent. */
  async function toShare() {
    await saver?.commit();
    if (saver && (saver.state !== 'saved' || saver.dirty)) {
      toast('Save your changes first: the link shares the note as it’s saved', { tone: 'error' });
      return null;
    }
    const n = note;
    if (n?.frontmatter_invalid) { // its frontmatter is its text then (loam/integrations/vault.py): tags, sources and all
      toast('Fix its frontmatter first: it would be shared as text', { tone: 'error' });
      return null;
    }
    return n && { vault: n.vault_id, path: n.path, etag: n.etag, html: shareHtml(n.text, n.vault_id) };
  }

  // --- the top line's ⋯ and the colophon (#118) ------------------------------------------------------------------

  /** Above the title: its type (capitalised) and when it last changed (the last commit's time, never the frontmatter's). */
  const noteLine = (n: Note) => [n.type?.replace(/^./, (c) => c.toUpperCase()), n.updated && ago(n.updated)].filter(Boolean).join(' · ');
  const editing = $derived(editable && !!saver);
  const canShare = $derived(!!note && !note.hidden && !note.truncated); // the server refuses a note hidden from agents
  let more = $state<{ x: number; y: number } | null>(null); // the ⋯ menu, open
  let moreBtn = $state<HTMLButtonElement>();
  let moreEl = $state<HTMLElement>();
  let moreRef = $state<InkMenu>();
  let shareRef = $state<ShareLink>();
  /** Under ⋯, its right edge at the button's, in the note's pane (a sheet at its foot on a phone: InkMenu). */
  function placeMore() {
    const b = moreBtn?.getBoundingClientRect(), room = noteSection?.getBoundingClientRect();
    if (!b || !room) return void (more = null);
    more = { x: Math.max(8, b.right - room.left - (moreEl?.offsetWidth ?? 200)), y: b.bottom - room.top + 4 };
  }
  async function openMore() {
    placeMore();
    await tick();
    placeMore(); // measured now
    moreRef?.focus();
  }
  /** Closed; `back` (by the keys, or an item that leaves the page as it is): the focus on ⋯ again. */
  function closeMore(back: boolean) {
    more = null;
    if (back) moreBtn?.focus();
  }
  function onMoreKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' || more) return;
    e.preventDefault();
    void openMore();
  }

  /** The colophon's rows: from the closing sections only while they're out of the text (the editor's, as it opened;
   *  else the reading view's), the rest from the note and its records. */
  /** The note's text has a Source heading (knowledge `hasSourceHeading`): the editor's text as it is now while it's open,
   *  unsaved too, else the note's. A boolean of its own, so a keystroke reaches the colophon only when it flips. */
  const textSourced = $derived(editing ? hasSourceHeading(frontOf(full)[1]) : !!note && hasSourceHeading(note.text));
  const colophon = $derived.by(() => {
    if (!note) return null;
    const t = editing ? tail : readTail;
    const sec = t ? closingSections(t) : null;
    const related = sec?.related ?? [];
    const inRelated = relatedKeys(related, note.links, note.vault_id);
    const created = note.frontmatter.created;
    return {
      sources: sourceRows(sec ? sec.source : null, note.frontmatter.sources, sec ? sec.sourced : textSourced, came), // the split's, as its items
      tags: tagsOf(note.tags, sec?.tags ?? []),
      related,
      linked: note.backlinks.filter((b) => !systemNote(b.path, vaultOf(b.vault_id)) && !inRelated.has(`${b.vault_id}:${b.path}`)),
      created: typeof created === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(created) && !Number.isNaN(Date.parse(created)) ? created : null,
      folder: note.path.split('/').slice(0, -1).join('/'),
    };
  });
  /** A section's item, rendered as the note is (its links resolved, sanitised), its one paragraph unwrapped to sit inline. */
  function inlined(md: string): string {
    const t = document.createElement('template'); // inert: nothing in it loads
    t.innerHTML = noteCtx ? renderNote(md, noteCtx).html : '';
    const [p] = t.content.children;
    if (t.content.childElementCount === 1 && p.tagName === 'P' && !t.content.textContent!.replace(p.textContent!, '').trim()) p.replaceWith(...p.childNodes);
    return t.innerHTML.trim(); // the renderer's line break after its paragraph: no space before what follows the item
  }
  const LONG = 8; // Related, Linked from and Sources: the first 8, then "and N more"
  let expanded = $state<Record<string, boolean>>({});
  const upTo = <T,>(key: string, list: T[]) => (expanded[key] ? list : list.slice(0, LONG));
  /** A record's way back: the Reader at its highlight, or the note; with its author and site. */
  const recordOf = (s: NoteSource) => ({ ...backTo(s), open: s.kind === 'article' ? 'Open in Reader' : 'Open the note', by: [s.author, s.site].filter(Boolean).join(' · ') });
  const meta = (n: Entry) => [n.type, n.updated && ago(n.updated)].filter(Boolean).join(' · ');
  const who = (c: { agent: string | null; run_id: number | null; author: string }) => (c.agent ? `${c.agent}${c.run_id ? ` (run ${c.run_id})` : ''}` : c.author);
  const count = (f: Folder): number => f.notes.length + f.folders.reduce((n, s) => n + count(s), 0);
  // Open folders are yours to open and close; a note you open opens the folders it's in.
  let opened = $state(new Set<string>());
  function toggled(key: string, isOpen: boolean) {
    if (isOpen === opened.has(key)) return;
    const next = new Set(opened);
    if (isOpen) next.add(key);
    else next.delete(key);
    opened = next;
  }
  $effect(() => {
    if (route.view !== 'note') return;
    const parts = route.path.split('/').slice(0, -1);
    const was = untrack(() => opened); // on a new note only: closing a folder yourself mustn't open it again
    const keys = parts.map((_, i) => `${route.vault}:${parts.slice(0, i + 1).join('/')}`).filter((k) => !was.has(k));
    if (keys.length) opened = new Set([...was, ...keys]);
  });
</script>

<svelte:window onkeydown={onKey} onresize={() => { if (selMenu) placeMenu(); if (more) placeMore(); }} />
<svelte:document onpointerdown={onPagePress} onpointerup={onPageRelease} onpointercancel={onPageRelease} onselectionchange={() => readingMoved(SETTLE_MS)} />

<!-- A note a curator's run wrote, in the changelog: what it did, its diff, its sentence. -->
{#snippet madeNote(n: Pick<FiledNote, 'vault_id' | 'path' | 'title' | 'commit' | 'changed'>, did: string)}
  <li>
    <a class="item path" href={noteHref(n.vault_id, n.path)}>{n.title}</a>
    <p class="made">{did} · <a href={diffHref(n.vault_id, n.commit, n.path)} aria-label="Its diff: {n.title}">diff</a></p>
    {#if n.changed}<p class="msg said">{n.changed}</p>{/if}
  </li>
{/snippet}

{#snippet scopeDot(v: Vault | undefined)}{#if v && knowledge.scope === 'all' && (knowledge.vaults?.length ?? 0) > 1}<span class="vault" data-badge={badge(v)}>{label(v)}</span>{/if}{/snippet}

{#snippet item(n: Entry, vault: number, title = n.title)}
  <a class="item" class:on={route.view === 'note' && route.vault === vault && route.path === n.path} href={noteHref(vault, n.path)} data-key="{vault}:{n.path}"
    aria-current={route.view === 'note' && route.vault === vault && route.path === n.path ? 'page' : undefined}>
    <span class="t">{title}</span>
    <span class="m">{meta(n)}{#if n.hidden}<span class="flag">hidden from agents</span>{/if}{#if n.conflict}<span class="flag warn">conflict</span>{/if} {@render scopeDot(vaultOf(vault))}</span>
  </a>
{/snippet}

{#snippet folder(f: Folder, vault: number)}
  {#each f.folders as sub (sub.path)}
    <li class="folder">
      <details open={opened.has(`${vault}:${sub.path}`)} ontoggle={(e) => toggled(`${vault}:${sub.path}`, e.currentTarget.open)}>
        <summary><span class="fname">{sub.name}</span><span class="n">{count(sub)}</span></summary>
        <ul>{@render folder(sub, vault)}</ul>
      </details>
    </li>
  {/each}
  {#each f.notes as n (n.path)}<li>{@render item(n, vault, fileName(n.path))}</li>{/each}
{/snippet}

{#snippet sortRow()}
  <!-- A sort picked runs its own way first (newest, A→Z); the button turns it round. Both kept in this browser. -->
  <div class="sort">
    <label>Sort <select class="input" value={knowledge.order.by} aria-label="Sort"
      onchange={(e) => knowledge.sortBy({ by: e.currentTarget.value as Order['by'], reversed: false })}><option value="updated">last changed</option><option value="title">by title</option></select></label>
    {@render turn(direction(knowledge.order), () => knowledge.sortBy({ ...knowledge.order, reversed: !knowledge.order.reversed }))}
  </div>
{/snippet}

<!-- A long list of the colophon's: its first 8, and a button for the rest, in place. -->
{#snippet moreOf(key: string, n: number)}
  {#if n > LONG}<button class="link more-items" aria-expanded={!!expanded[key]} onclick={() => (expanded = { ...expanded, [key]: !expanded[key] })}>{expanded[key] ? 'show fewer' : `and ${n - LONG} more`}</button>{/if}
{/snippet}

<!-- Which way a list runs, said as its name too (what you see is in it), and that pressing it turns it round. -->
{#snippet turn(way: string, run: () => void)}
  <button class="btn quiet" aria-label="{way}, reverse" title="Reverse the order" onclick={run}><span aria-hidden="true">⇅</span>{way}</button>
{/snippet}

{#if importing}
  <NotesImport vault={importing} onclose={() => (importing = null)} onchanged={() => void knowledge.load()} />
{/if}
{#if intelligent}
  <MakeIntelligent vault={intelligent} ondone={() => void knowledge.load().then(readBrains)}
    onclose={() => { intelligent = null; backlogRead++; (intelligentFrom?.isConnected ? intelligentFrom : listEl?.querySelector<HTMLElement>('input, button, a'))?.focus(); }} />
{/if}

{#if form}
  <NoteForm mode={form.mode} vaults={writable} start={form.start} notesOf={(v) => knowledge.notes[v] ?? []} onsubmit={submitForm}
    onclose={() => { const back = form?.mode === 'move'; form = null; if (back) void tick().then(() => moreBtn?.focus()); }} /> <!-- Rename or move came from ⋯: back on it -->
{/if}

{#snippet notesSaid()}{totalSaid} notes{/snippet}

<ListPane title="Notes" current={picked} count={knowledge.vaults?.length ? totalSaid : undefined}
  countLabel={knowledge.vaults?.length ? `${totalSaid} notes` : undefined} meta={knowledge.vaults?.length ? notesSaid : undefined}>
  {#snippet column()}
  <div class="list" bind:this={listEl}>
    {#if knowledge.failed}
      <p class="muted">Couldn’t load your vaults. <button class="link" onclick={() => knowledge.load()}>Try again</button></p>
    {:else if !knowledge.vaults}
      <p class="muted">Loading…</p>
    {:else if !knowledge.vaults.length}
      <div class="start">
        <p>Write notes here, in Markdown: link one to another, find them, and see each one’s history. loam keeps them.</p>
        <button class="btn primary" disabled={starting} onclick={startWriting}>{starting ? 'Starting…' : 'Start writing'}</button>
        <a href="#/settings/sources/new">I keep my notes in a git repository</a>
      </div>
    {:else}
      {#if knowledge.vaults.length > 1}
        <div class="seg" role="radiogroup" aria-label="Which vaults">
          <button role="radio" aria-checked={knowledge.scope === 'all'} class:on={knowledge.scope === 'all'} onclick={() => pickScope('all')}>All</button>
          {#each knowledge.vaults as v (v.id)}
            <button role="radio" aria-checked={knowledge.scope === String(v.id)} class:on={knowledge.scope === String(v.id)} data-badge={badge(v)}
              onclick={() => pickScope(String(v.id))}>{label(v)}</button>
          {/each}
        </div>
      {/if}
      {#each knowledge.inScope as v (v.id)}
        {#if v.local && unbacked}
          <p class="notice warn" role="status">Your notes aren’t backed up: loam has no backup folder. <a href="#/settings/backups">How to set one</a></p>
        {/if}
        {#if v.local}
          <div class="transfer" role="group" aria-label="Your notes as files">
            <a class="btn quiet" href="/ui/api/vaults/{v.id}/export" download aria-describedby="export-{v.id}">Export notes</a>
            <span id="export-{v.id}" class="muted">A zip of every note and image, your #private ones too.</span>
            {#if v.level === 'write'}<button class="btn quiet" onclick={() => (importing = v)}>Import notes</button>{/if}
          </div>
        {/if}
        {#if v.local && v.health === 'disabled'}
          <p class="notice warn off" role="status"><span>Your notes in loam are switched off.</span>
            <button class="btn" disabled={activating} onclick={(e) => activate(v, e.currentTarget)}>{activating ? 'Activating…' : 'Activate the notes here'}</button></p>
        {:else if v.local && brains[v.id]?.complete}
          <p class="intelligent" role="status"><span><strong>Intelligent.</strong> {runsLine(brains[v.id].agent?.name ?? 'The curator', brains[v.id].runs)}</span></p>
          <OrganiseNotes vault={v} onchanged={() => void knowledge.load()} />
          {#key backlogRead}<NotesBacklog vault={v} />{/key}
        {:else if v.local && (brains[v.id] || v.chief_reads !== true)}
          <p class="intelligent"><button class="btn" onclick={(e) => { intelligentFrom = e.currentTarget; intelligent = v; }}>Make it intelligent</button>
            <span>Ask an assistant about your notes, and let a curator file them into a wiki.</span></p>
        {/if}
        {#if ['failing', 'needs_attention'].includes(v.health)}
          <p class="notice danger" role="alert">{v.name} isn’t syncing: <a href="#/settings/sources/{v.id}">see it in Settings</a>.</p>
        {/if}
        {#if v.conflicts.length}
          <div class="notice warn" role="status">{v.name}: {v.conflicts.length === 1 ? 'a note has' : `${v.conflicts.length} notes have`} conflict markers, both versions in the text. {v.level === 'write' ? 'Open one to pick a version or merge them:' : 'Resolve in Obsidian:'}
            <ul>{#each v.conflicts as path (path)}<li><a href={noteHref(v.id, path)}>{fileName(path)}</a></li>{/each}</ul>
          </div>
        {/if}
      {/each}
      <div class="tools">
        <input class="input" type="search" bind:value={q} oninput={search} placeholder="Find in notes" aria-label="Find in notes" />
        {#if !q.trim()}
          <div class="tabs" role="group" aria-label="Show">
            {#each TABS as [t, name] (t)}
              <button aria-pressed={tab === t} class:on={tab === t} onclick={() => pickTab(t)}>{name}</button>
            {/each}
          </div>
        {/if}
      </div>

      {#if q.trim()}
        {#if found === null}<p class="muted">Looking…</p>
        {:else if !found.length}<p class="muted">Nothing matches.</p>
        {:else}{@render sortRow()}<ul class="items">{#each foundSorted ?? [] as n (`${n.vault}:${n.path}`)}<li>{@render item(n, n.vault)}</li>{/each}</ul>{/if}
      {:else if tab === 'notes'}
        <div class="sort">{@render turn(knowledge.treeReversed ? 'Z→A' : 'A→Z', () => knowledge.reverseTree(!knowledge.treeReversed))}</div>
        {#each knowledge.inScope as v (v.id)}
          {@const notes = knowledge.notes[v.id] ?? []}
          {@const index = indexOf(notes)}
          <section class="vault-notes" aria-label={v.name}>
            {#if knowledge.inScope.length > 1}<h2 class="label"><span class="dot" data-badge={badge(v)}></span>{v.name}</h2>{/if}
            {#if index}<p class="index">{@render item(index, v.id, 'Index')}</p>{/if}
            {#if knowledge.unloaded[v.id]}<p class="muted">Couldn’t load its notes. <button class="link" onclick={() => knowledge.loadNotes(v.id)}>Try again</button></p>
            {:else if !notes.length}<p class="muted">{v.note_count ? 'Loading…' : v.local ? 'No notes yet.' : 'No notes yet: its first sync may still be running.'}</p>
            {:else}
              {#if (knowledge.totals[v.id] ?? 0) > notes.length}<p class="muted">Showing {notes.length.toLocaleString('en-GB')} of {knowledge.totals[v.id].toLocaleString('en-GB')}, the latest changed; find the others with the search.</p>{/if}
              <ul class="items tree">{@render folder(tree(notes, knowledge.treeReversed), v.id)}</ul>
            {/if}
          </section>
        {/each}
      {:else if tab === 'types'}
        {@render sortRow()}
        {#each byType(all, knowledge.order) as [name, list] (name)}
          <details class="type">
            <summary><span class="fname">{name}</span><span class="n">{list.length}</span></summary>
            <ul class="items">{#each list as n (`${(n as Found).vault}:${n.path}`)}<li>{@render item(n, (n as Found).vault)}</li>{/each}</ul>
          </details>
        {:else}<p class="muted">No note has a type in its frontmatter.</p>{/each}
      {:else}
        {@const needs = knowledge.review.filter((r) => knowledge.inScope.some((v) => v.id === r.vault_id))}
        {@const held = knowledge.held.filter((h) => knowledge.inScope.some((v) => v.id === h.vault_id))}
        {@const log = knowledge.log}
        <section class="vault-notes" aria-labelledby="log-h">
          <h2 class="label" id="log-h">Last 24 hours</h2>
          {#if !log}<p class="muted">Loading…</p>
          {:else}
            {#if !log.entries.length}<p class="muted">Nothing changed in the last 24 hours.</p>{/if}
            <ol class="log">
              {#each log.entries as e (e.kind === 'commit' ? `c${e.vault_id}:${e.sha}` : `${e.kind[0]}${e.id}`)}
                <li>
                  {#if e.kind === 'source'}
                    <p class="who"><span><strong>{e.source.kind === 'article' ? 'Article' : e.source.type ?? 'Note'}</strong>{` · ${outcomeLabel(e)} · ${e.agent ?? 'the curator'} · ${ago(e.at)}`}</span>
                      {@render scopeDot(vaultOf(e.source.vault_id))}</p>
                    <a class="item path src" href={sourceHref(e.source)}>{e.source.title ?? (e.source.document_id ? 'An article no longer in your library' : e.source.path)}</a>
                    {#if e.outcome === 'review'}<p class="msg ask">{e.reason} <a href={needsHref(e.source.vault_id)}>Resolve it in Needs you</a></p>{/if}
                    {#if e.notes.length}
                      <ul class="filed">{#each e.notes as n (`${n.vault_id}:${n.path}`)}{@render madeNote(n, madeLabel(n))}{/each}</ul>
                    {/if}
                  {:else if e.kind === 'lint'}
                    <p class="who"><span><strong>Vault lint</strong>{` · ${e.agent ?? 'the curator'} · ${ago(e.at)}`}</span> {@render scopeDot(vaultOf(e.vault_id))}</p>
                    <p class="pass">{passLabel(e)}</p>
                    {#if e.notes.length}
                      <ul class="filed">{#each e.notes as n (`${n.vault_id}:${n.path}`)}{@render madeNote(n, passNoteLabel(n))}{/each}</ul>
                    {/if}
                    {#if e.review.length}
                      <ul class="asked">
                        {#each e.review as r (r.id)}
                          <li class="msg" class:ask={r.outcome === 'review'}>
                            <a href={noteHref(e.vault_id, r.path)}>{r.title}</a>{` · ${ruleLabel(r.rule)}: ${r.reason ?? ''} `}
                            {#if r.outcome === 'review'}<a href={needsHref(e.vault_id)}>Resolve it in Needs you</a>{:else}<span class="decided">{outcomeLabel(r)}</span>{/if}
                          </li>
                        {/each}
                      </ul>
                    {/if}
                  {:else}
                    <p class="who"><span><strong>{e.provenance === 'owner' ? 'You' : who(e)}</strong>{` · ${ago(e.at)}`}</span> {@render scopeDot(vaultOf(e.vault_id))}</p>
                    <ul class="paths">{#each e.paths as p (p)}<li><a class="item path" href={diffHref(e.vault_id, e.sha, p)}>{p}</a></li>{/each}</ul>
                  {/if}
                </li>
              {/each}
            </ol>
            {#if log.older}<button class="btn quiet older" onclick={() => knowledge.loadOlder()}>Show older</button>{/if}
          {/if}
        </section>
        {#if needs.length || held.length}
          <section class="vault-notes needs" aria-label="Needs you">
            <h2 class="label" tabindex="-1" bind:this={needsHeading}>Needs you</h2>
            <ul class="changes">
              {#each held as h (`held:${h.kind}:${h.job}:${h.vault_id}:${h.reason}`)}
                {@const link = heldLink(h)}
                <li>
                  {#if link}<span class="item path">{h.name}</span>{:else}<a class="item path" href="#/settings/sources/{h.vault_id}">{h.name}</a>{/if}
                  <p class="msg">{h.sources === null ? 'The vault lint waits' : `${h.sources} ${h.sources === 1 ? 'source waits' : 'sources wait'}`}: {h.reason}
                    {#if link}<a href={link.href}>{link.text}</a>{/if}</p>
                  <p class="who"><span>{h.agent} · {h.job}</span></p>
                </li>
              {/each}
              {#each needs as r (`${r.kind}:${r.id}`)}
                <li>
                  {#if r.document_id}
                    <a class="item path" href="#/reader/{r.document_id}">{r.title ?? 'An article no longer in your library'}</a>
                  {:else}
                    <a class="item path" href={noteHref(r.vault_id, r.path)}>{r.path}</a>
                  {/if}
                  <p class="msg">{r.reason}</p>
                  <p class="who"><span>{r.agent} · {r.kind === 'lint' ? `lint: ${ruleLabel(r.rule ?? '')}` : r.job} · {ago(r.at)}</span></p>
                  <div class="resolve">
                    <button class="btn quiet" onclick={() => knowledge.resolve(r, 'filed')}>Filed</button>
                    <button class="btn quiet" onclick={() => knowledge.resolve(r, 'dismissed')}>Dismiss</button>
                  </div>
                </li>
              {/each}
            </ul>
          </section>
        {/if}
        <h2 class="label">Commits</h2>
        {#each knowledge.inScope as v (v.id)}
          {@const list = knowledge.changes[v.id]}
          <section class="vault-notes" aria-label="Changes in {v.name}">
            {#if knowledge.inScope.length > 1}<h2 class="label"><span class="dot" data-badge={badge(v)}></span>{v.name}</h2>{/if}
            {#if !list}<p class="muted">Loading…</p>
            {:else if !list.length}<p class="muted">No changes yet.</p>
            {:else}
              <ol class="changes">
                {#each list as c (c.sha)}
                  <li class:fresh={fresh[v.id]?.has(c.sha)}>
                    <p class="who">{#if fresh[v.id]?.has(c.sha)}<span class="flag new">new</span>{/if}<span><strong>{who(c)}</strong>{` · ${ago(c.at)}`}</span></p>
                    {#if c.message}<p class="msg">{c.message}</p>{/if}
                    <ul class="paths">{#each c.paths as p (p)}<li><a class="item path" class:on={route.view === 'diff' && route.sha === c.sha && route.path === p} href={diffHref(v.id, c.sha, p)}>{p}</a></li>{/each}</ul>
                  </li>
                {/each}
              </ol>
            {/if}
          </section>
        {/each}
      {/if}
    {/if}
  </div>
  {/snippet}

  {#snippet detail()}
  <section class="pane" aria-label="Note" bind:this={noteSection}>
    <!-- tabindex -1: where ListPane puts the focus as it folds the list, so the keys page the note -->
    <div class="scroll" bind:this={pane} tabindex="-1" onkeydowncapture={onEditorKey} onscroll={() => { if (selMenu) placeMenu(); if (more) placeMore(); }}>
      {#if failure}
        <p class="pick">{failure}</p>
      {:else if route.view === 'note' && note}
        {@const v = vaultOf(note.vault_id)}
        <div class="reading">
          <article>
            <!-- The top line: what it is, when it last changed, who owns the text and whether agents see it, its save; Ask
                 an agent and ⋯ (the rest of its actions) on the right. -->
            <div class="top">
              <p class="kind">
                {#if noteLine(note)}<span>{noteLine(note)}</span>{/if}
                {#if byAgent}<span class="flag">Written by an agent</span>{/if}
                {#if note.hidden}<span class="flag">hidden from agents</span>{/if}
                {#if editing && saver}
                  {@const state = saver.state === 'unsaved' && !connection.online ? 'offline' : saver.state}
                  <span class="status" class:warn={['offline', 'conflict', 'failed'].includes(state) || saver.held} role="status" title={saver.error || undefined}>{state === 'saved' && local ? 'Saved' : STATUS[state]}{saver.held && state === 'unsaved' ? ' · conflict markers left: ⌘S saves it as it is' : ''}</span>
                  {#if saver.state === 'failed'}<button class="link" onclick={() => saver?.commit()}>Try again</button>{/if}
                {/if}
              </p>
              {#if (askable && !note.truncated) || editing || canShare}
                <div class="note-actions" role="toolbar" aria-label="Note">
                  {#if askable && !note.truncated}<button class="btn quiet" data-ask={editing ? undefined : true} onpointerdown={(e) => e.preventDefault()} onclick={ask}
                          title="Ask an agent about the selection, or the whole note (⌘J)" aria-keyshortcuts="Meta+J Control+J">Ask an agent</button>{/if}
                  {#if editing || canShare}
                    <!-- pointerdown: a press on ⋯ while its menu is open mustn't take the focus from it first (which closes it), so the click closes it -->
                    <button class="btn quiet more" bind:this={moreBtn} aria-label="More actions" aria-haspopup="menu" aria-expanded={!!more} title="More actions"
                      onpointerdown={(e) => more && e.preventDefault()} onclick={() => (more ? closeMore(false) : void openMore())} onkeydown={onMoreKey}><Icon name="more" size={16} /></button>
                  {/if}
                </div>
              {/if}
            </div>
            <!-- Share from ⋯: the link's box shows here once it's made (ShareLink without its own button). -->
            {#if canShare}{#key `${note.vault_id}:${note.path}`}<div class="sharing"><ShareLink bind:this={shareRef} button={false} note={toShare} /></div>{/key}{/if}
            {#if editing}<NoteTitle title={note.title} onrename={renameTo} />{:else}<h1>{note.title}</h1>{/if}
            {#if note.frontmatter_invalid}<p class="notice warn">Its frontmatter can’t be read: the details at the end may be missing something.</p>{/if}
            {#if note.truncated}
              <p class="notice">{local ? 'This note is over 2 MB, too large to open here.' : 'This note is over 2 MB: open it in Obsidian.'}</p>
            {:else if editable && saver?.clash}
              {@const c = saver.clash}
              <NoteConflict title="Changed elsewhere while you edited" left={{ label: 'Yours', text: c.mine }} right={{ label: 'Theirs, as it is now', text: c.theirs.body }}
                explain="This note was saved after you opened it: {local ? 'in another tab or by an agent' : 'in Obsidian, by an agent or on GitHub'}. Keep yours, take theirs, or merge: what only one of you changed is merged, and where you both did, both are left between markers for you."
                actions={[
                  { label: 'Keep mine', primary: true, run: () => settle(c.theirs, c.mine, true) },
                  { label: 'Take theirs', run: () => takeTheirs(c.mine, c.base, c.theirs) },
                  { label: 'Merge by hand', run: () => { const m = merged(c.base, c.mine, c.theirs.body); settle(c.theirs, m.text, false, !m.clean); } },
                ]} />
            {:else if editable && marked && !handMerge}
              {@const m = marked}
              <NoteConflict title="Two versions met in this note" left={{ label: side(m.first.label), text: m.first.text }} right={{ label: side(m.second.label), text: m.second.text }}
                explain="A change made here and one made elsewhere touched the same lines, and the sync kept both. Keep one, or merge them by hand: the text opens with both, between markers."
                busy={saver?.state === 'saving'}
                actions={[
                  { label: `Keep “${side(m.first.label)}”`, run: () => note && settle(note, m.first.text, true) },
                  { label: `Keep “${side(m.second.label)}”`, run: () => note && settle(note, m.second.text, true) },
                  { label: 'Merge by hand', run: () => { handMerge = true; show(note?.body ?? '', true); } },
                ]} />
            {:else if editable}
              {#if Editor}{#key mount}<Editor bind:this={editor} {doc} {raw} {hooks} {mark} onsettle={onSettle} onchange={onEditorChange} />{/key}{:else}<p class="empty">Opening the editor…</p>{/if}
              {#if inline}
                {@const c = inline}
                <!-- A change in place: kept in view at the pane's foot, as long as it's there. -->
                <div class="ink change-bar" role="group" aria-label="Change in place" bind:this={barEl}>
                  {#if c.phase === 'waiting'}
                    <span class="what">Changing…</span><button onclick={() => stopChange()}>Stop</button>
                  {:else if c.phase === 'placed'}
                    <span class="what">Changed</span><button onclick={undoChange}>Undo</button><span aria-hidden="true">·</span><button onclick={doneChange}>Done</button>
                  {:else if c.phase === 'answer'}
                    <p class="what said">{c.text || 'The agent proposed no change.'}</p><button onclick={askAbout}>Ask about this</button><button onclick={dismissChange}>Close</button>
                  {:else if c.phase === 'stale'}
                    <p class="what">The passage changed while the agent worked, so nothing was put in.</p>
                    <blockquote class="said">{c.text}</blockquote><button onclick={copyChange}>Copy</button><button onclick={dismissChange}>Close</button>
                  {:else}
                    <p class="what">Couldn’t change it: {c.text}</p><button onclick={dismissChange}>Close</button>
                  {/if}
                </div>
              {/if}
              <div class="phone-tools" role="toolbar" aria-label="Formatting">
                {#each [['bold', 'B', 'Bold'], ['link', '🔗', 'Link'], ['wikilink', '[[ ]]', 'Link a note'], ['checkbox', '☐', 'To-do'], ['heading', 'H', 'Heading']] as const as [cmd, glyph, name] (cmd)}
                  <!-- pointerdown keeps the focus (and the phone's keyboard) in the editor; the tap itself is the click -->
                  <button aria-label={name} onpointerdown={(e) => e.preventDefault()} onclick={() => editor?.run(cmd)}>{glyph}</button>
                {/each}
                {#if askable}<button aria-label="Ask an agent" onpointerdown={(e) => e.preventDefault()} onclick={ask}>◎</button>{/if}
              </div>
            {:else if note.conflict}
              <p class="notice warn" role="status">This note has conflict markers: a change here and one elsewhere met. Both versions are below; resolve it in Obsidian.</p>
              <pre class="raw">{note.body}</pre>
            {:else}
              <div class="body" bind:this={bodyEl}>{@html html}</div>
              {#if appendOnly && vaultNow?.level === 'write'}
                <form class="append" onsubmit={append}>
                  <label for="addition">This note takes additions at its end only</label>
                  <textarea id="addition" class="input" rows="3" bind:value={addition} placeholder="## [{board.today()}] …"></textarea>
                  <button class="btn" disabled={!addition.trim() || appending}>Add to the end</button>
                </form>
              {/if}
            {/if}
            {#if colophon && !(editable ? raw || saver?.clash || (marked && !handMerge) : note.conflict)}
              {@const c = colophon}
              <!-- The colophon (#118): what the note is and where it came from, after the reading. Not over the whole file
                   (Markdown, a conflict's views): the file is the subject there. -->
              <p class="fleuron" class:edited={editable && !note.truncated} aria-hidden="true">⁂</p>
              <!-- role group: a footer in an article has no role of its own, and its name would be dropped -->
              <footer class="colophon" role="group" aria-label="About this note">
                <dl>
                  {#if note.updated}
                    <div><dt>Last updated</dt><dd>{dayLabel(loamDay(note.updated), loamToday())}{#if note.last_commit}, by {note.provenance === 'owner' ? 'you' : note.last_commit.author}{/if}</dd></div>
                  {/if}
                  {#if c.created}<div><dt>Created</dt><dd>{dayLabel(c.created, loamToday())}</dd></div>{/if}
                  {#if c.sources.length}
                    <div><dt>Sources</dt><dd>
                      <ul class="sources">
                        {#each upTo('sources', c.sources) as row, i (i)}
                          {@const r = row.record && recordOf(row.record)}
                          <li>
                            {#if row.item !== null}
                              {#if row.markdown}{@html inlined(row.item)}{:else}{row.item}{/if}{#if r}<span class="by">{' · '}{#if r.href}<a href={r.href}>{r.open}</a>{:else}{r.gone}{/if}{r.by ? ` · ${r.by}` : ''}</span>{/if}
                            {:else if r}
                              {#if r.href}<a href={r.href}>{r.name}</a>{:else}<span class="gone">{r.name}</span><span class="by"> · {r.gone}</span>{/if}{#if r.by}<span class="by"> · {r.by}</span>{/if}
                            {/if}
                          </li>
                        {/each}
                      </ul>
                      {@render moreOf('sources', c.sources.length)}
                    </dd></div>
                  {/if}
                  {#if c.tags.length}<div><dt>Tagged</dt><dd>{c.tags.join(', ')}</dd></div>{/if}
                  {#if c.related.length}
                    <div><dt>Related</dt><dd>
                      <ul class="inline">{#each upTo('related', c.related) as item, i (i)}<li>{@html inlined(item)}</li>{/each}</ul>
                      {@render moreOf('related', c.related.length)}
                    </dd></div>
                  {/if}
                  {#if c.linked.length}
                    <div><dt>Linked from</dt><dd>
                      <!-- another vault's notes too, marked with that vault -->
                      <ul class="inline backlinks">{#each upTo('linked', c.linked) as b (`${b.vault_id}:${b.path}`)}
                        {@const from = b.vault_id !== note.vault_id ? vaultOf(b.vault_id) : undefined}
                        <li><a href={noteHref(b.vault_id, b.path)}>{b.title}</a>{#if from}{' '}<span class="vault" data-badge={badge(from)}>{label(from)}</span>{/if}</li>
                      {/each}</ul>
                      {@render moreOf('linked', c.linked.length)}
                    </dd></div>
                  {/if}
                  <div><dt>Kept in</dt><dd>{v?.name ?? 'A vault'} · {c.folder || 'the top of the vault'}</dd></div>
                </dl>
              </footer>
            {/if}
          </article>
          {#if heads.length > 1 && !(editable && (saver?.clash || (marked && !handMerge)))}
            {@const shut = knowledge.outlineShut}
            <!-- Folded away (kept in this browser), it's its button alone, and the note has the room. -->
            <nav class="outline" class:shut aria-label="Outline">
              <button class="fold" aria-expanded={!shut} aria-controls="note-outline" aria-label="Outline" title={shut ? 'Show the outline' : 'Hide the outline'}
                onclick={() => knowledge.shutOutline(!shut)}><span class="flip"><Icon name={shut ? 'expand' : 'collapse'} size={16} /></span>{#if !shut}<span>Outline</span>{/if}</button>
              <ul id="note-outline" hidden={shut}>{#each heads as h (h.id)}<li class="d{h.depth}"><a href={noteHref(note.vault_id, note.path, h.id)}>{h.text}</a></li>{/each}</ul>
            </nav>
          {/if}
        </div>
      {:else if route.view === 'diff' && shownDiff}
        <div class="reading">
          <article class="change">
            <p class="kind"><span>{vaultOf(shownDiff.vault)?.name}{' · '}<span class="mono">{shownDiff.sha.slice(0, 7)}</span></span></p>
            <h1>{fileName(shownDiff.path)}</h1>
            <p class="front"><a href={noteHref(shownDiff.vault, shownDiff.path)}>Open the note</a></p>
            {#if !shownDiff.text}<p class="empty">Nothing to show for this file.</p>
            {:else}
              <pre class="diff">{#each diffLines(shownDiff.text) as l, i (i)}<span class={l.kind}>{l.text}</span>{'\n'}{/each}</pre>
              {#if shownDiff.truncated}<p class="notice">The change is longer than loam shows.</p>{/if}
            {/if}
          </article>
        </div>
      {:else if open}
        <p class="pick">Opening…</p>
      {:else}
        <p class="pick">{knowledge.vaults?.length ? 'Pick a note to read.' : ''}</p>
      {/if}
    </div>
    <!-- Said once when the menu opens, as it doesn't take the focus: how to reach it from the keyboard. -->
    <p class="sr-only" aria-live="polite">{selMenu && route.view === 'note' ? `A menu for the selected text is open: ${editable ? 'the down arrow moves into it' : 'Ctrl or Command J asks an agent about it'}` : ''}</p>
    <p class="sr-only" aria-live="polite" data-change-news>{news}</p>
    {#if selMenu && route.view === 'note'}
      <!-- Its own query container, the pane's size: the sheet's width at a phone's, without making the pane one. -->
      <div class="menu-room">
        <InkMenu label="Selected text" x={selMenu.x} y={selMenu.y} bind:el={selMenuEl} bind:this={selMenuRef} onclose={closeSelMenu}>
          <!-- pointerdown: a press here keeps the reading view's selection where the browser lets it. Change… off stays
               focusable (aria-disabled), saying why, so ⌘J and the arrows still reach it. -->
          <button role="menuitem" tabindex="-1" aria-disabled={changeWhy ? 'true' : undefined} aria-describedby={changeWhy ? 'change-why' : undefined}
            aria-keyshortcuts={editable ? 'Meta+J Control+J' : undefined} onpointerdown={(e) => e.preventDefault()} onclick={openChange}>Change…{#if editable}{' '}<kbd aria-hidden="true">⌘J</kbd>{/if}</button>
          <button role="menuitem" tabindex="-1" aria-keyshortcuts={editable ? undefined : 'Meta+J Control+J'} data-ask onpointerdown={(e) => e.preventDefault()} onclick={ask}>Ask an agent{#if !editable}{' '}<kbd aria-hidden="true">⌘J</kbd>{/if}</button>
          {#if changeWhy}<p id="change-why" class="why">{changeWhy}</p>{/if}
        </InkMenu>
      </div>
    {/if}
    {#if more && route.view === 'note' && note}
      <div class="menu-room">
        <InkMenu label="More actions" x={more.x} y={more.y} bind:el={moreEl} bind:this={moreRef} onclose={closeMore}>
          {#if editing}
            <button role="menuitem" tabindex="-1" aria-keyshortcuts="Meta+E Control+E" onclick={() => { closeMore(true); toggleRaw(); }}>{raw ? 'Preview' : 'Markdown'}{' '}<kbd aria-hidden="true">⌘E</kbd></button>
            <button role="menuitem" tabindex="-1" onclick={() => { closeMore(true); if (note) form = { mode: 'move', start: { vault: note.vault_id, title: fileName(note.path), folder: note.path.split('/').slice(0, -1).join('/') } }; }}>Rename or move</button>
          {/if}
          {#if canShare}<button role="menuitem" tabindex="-1" onclick={() => { closeMore(true); void shareRef?.share(); }}>Share</button>{/if}
          {#if editing}
            <div class="sep" role="separator"></div>
            <button role="menuitem" tabindex="-1" class="danger" onclick={() => { closeMore(false); void remove(); }}>Delete</button>
          {/if}
        </InkMenu>
      </div>
    {/if}
    {#if changeBox && route.view === 'note'}
      <div class="menu-room">
        <div class="ink change-box" role="dialog" aria-label="Change the selected text" tabindex="-1" bind:this={changeEl} style:--x="{changeBox.x}px" style:--y="{changeBox.y}px"
          onkeydown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeChange(true); } }}>
          <form onsubmit={(e) => { e.preventDefault(); void submitChange(changeWords); }}>
            <input class="change-input" bind:this={changeInput} bind:value={changeWords} aria-label="Describe your change" placeholder="Describe your change" maxlength="20000" />
          </form>
          <div class="presets">
            {#each PRESETS as p (p)}<button type="button" onclick={() => submitChange(p)}>{p}</button>{/each}
          </div>
        </div>
      </div>
    {/if}
    {#if asking && note && route.view === 'note'}
      {#key asking.chat ?? 'new'}
        <PassagePanel {note} anchor={asking.anchor} chat={asking.chat} onclose={closePanel}
          onstarted={(id) => {
            if (asking) asking = { ...asking, chat: id };
            if (note) { history.replaceState(history.state, '', passageHref(note.vault_id, note.path, id)); hash = location.hash; }
          }}
          onanchor={(a) => {
            const was = asking?.anchor;
            if (asking && (!was || was.etag !== a.etag || was.from !== a.from || was.to !== a.to)) asking = { ...asking, anchor: a };
          }} />
      {/key}
    {/if}
  </section>
  {/snippet}
</ListPane>
<!-- After the page, in the tab and reading order. Not while a passage's panel is open (it takes the pane's right edge, its
     composer in the overlay's corner; a sheet over the page on a phone), nor while the selection's menu shows (a sheet at
     the pane's foot on a phone, its Ask an agent under the +). -->
{#if writable.length && !asking && !selMenu && !changeBox && !more}<ActionOverlay label="Quick actions" create={{ label: 'New note', onclick: newForm }} />{/if}

<style>
  /* The frame is ListPane's (docs/UI.md rules 8, 9): the list's column, its fold into a strip, its title. */
  .seg { display: inline-flex; padding: 2px; gap: 2px; margin-bottom: var(--s3); border-radius: var(--radius); background: var(--hover); }
  .seg button { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 var(--s3); border: 0; border-radius: 4px; background: none; color: var(--ink-2); font-weight: 500; }
  .seg button[data-badge]::before, .dot { content: ''; width: 7px; height: 7px; border-radius: 50%; background: var(--b); flex: none; }
  .seg button.on { background: var(--surface); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.08); }
  .tools { display: grid; gap: var(--s2); margin-bottom: var(--s3); }
  .tools .input { width: 100%; }
  .tabs { display: flex; gap: 2px; }
  .tabs button { height: 28px; padding: 0 var(--s2); border: 0; border-radius: var(--radius); background: none; color: var(--ink-2); font-size: var(--fs-sm); }
  .tabs button:hover { background: var(--hover); }
  .tabs button.on { border-radius: var(--radius) var(--radius) 0 0; color: var(--ink); font-weight: 600; box-shadow: inset 0 -2px 0 var(--ink); }
  ul, ol { list-style: none; margin: 0; padding: 0; }
  .items { display: grid; gap: 1px; margin: 0 calc(-1 * var(--s2)); }
  .tree ul { padding-left: var(--s3); }
  .item { display: grid; gap: 1px; padding: var(--s2); border-radius: var(--radius); color: inherit; text-decoration: none; }
  .item:not(.on):hover { background: var(--hover); }
  .item.on { background: var(--selected); }
  .item.on .m { color: var(--ink-2); }
  .t { font-weight: 500; overflow-wrap: anywhere; }
  .m { font-size: var(--fs-sm); color: var(--ink-3); display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--s2); }
  .flag { padding: 0 5px; border: 1px solid var(--line); border-radius: var(--radius); font-size: var(--fs-xs); line-height: 1.5; color: var(--ink-2); }
  .flag.warn { border-color: var(--warn); color: var(--warn); }
  .flag.new { margin-right: var(--s2); border-color: var(--accent); color: var(--accent); }
  .vault { font-size: var(--fs-xs); font-weight: 500; color: color-mix(in srgb, var(--b) 70%, var(--ink)); }
  details summary { display: flex; align-items: center; gap: var(--s2); padding: 6px var(--s2); border-radius: var(--radius); cursor: pointer; list-style: none; }
  details summary::-webkit-details-marker { display: none; }
  details summary::before { content: '›'; display: inline-block; width: 10px; color: var(--ink-3); transition: rotate 120ms var(--ease); }
  details[open] > summary::before { rotate: 90deg; }
  details summary:hover { background: var(--hover); }
  .fname { font-weight: 500; overflow-wrap: anywhere; }
  .n { margin-left: auto; color: var(--ink-3); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }
  .vault-notes { margin-bottom: var(--s5); }
  .label { display: flex; align-items: center; gap: var(--s2); margin: 0 0 var(--s2); }
  .index { margin: 0 calc(-1 * var(--s2)) var(--s1); }
  .sort { display: flex; align-items: center; gap: var(--s1); margin-bottom: var(--s2); font-size: var(--fs-sm); color: var(--ink-2); }
  .sort label { display: flex; align-items: center; gap: var(--s2); }
  .sort select { width: auto; height: 28px; }
  .sort .btn { height: 28px; gap: var(--s1); padding: 0 var(--s2); font-size: var(--fs-sm); }
  .type { margin: 0 calc(-1 * var(--s2)); }
  .changes, .log { display: grid; gap: var(--s3); }
  :is(.changes, .log) > li { padding-top: var(--s2); border-top: 1px solid var(--line); }
  :is(.changes, .log) .who { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); display: flex; flex-wrap: wrap; align-items: center; gap: 0 var(--s2); }
  :is(.changes, .log) .msg { margin: 2px 0 var(--s1); font-size: var(--fs-sm); color: var(--ink-3); overflow-wrap: anywhere; }
  /* The changelog: a source as a link, then each note it wrote, what the run did and its sentence under it. */
  .log .src { margin: 0 calc(-1 * var(--s2)); font-weight: 500; }
  .log .ask { color: var(--ink-2); padding-left: var(--s2); border-left: 2px solid var(--warn); }
  .log .ask a, .made a { color: var(--accent); }
  .filed { display: grid; gap: var(--s2); margin: var(--s1) 0 0 var(--s3); }
  .filed .path { margin: 0 calc(-1 * var(--s2)); display: inline-block; }
  .made { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); }
  .log .said { margin: 0; color: var(--ink-2); }
  /* A vault lint's pass: its counts as the source's line, then its notes, then what it asked you. */
  .log .pass { margin: 0; font-size: var(--fs-sm); font-weight: 500; }
  .asked { display: grid; gap: var(--s1); margin-top: var(--s1); }
  .asked a { color: var(--accent); }
  .asked .decided { color: var(--ink-3); }
  .older { margin-top: var(--s3); }
  .needs .msg { color: var(--ink-2); }
  .needs .path { margin: 0 calc(-1 * var(--s2)); }
  .resolve { display: flex; gap: var(--s2); margin-left: calc(-1 * var(--s3)); }
  .paths { margin: 0 calc(-1 * var(--s2)); }
  .path { font-size: var(--fs-sm); overflow-wrap: anywhere; padding: 2px var(--s2); }
  .notice { font-size: var(--fs-sm); }
  .off { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); margin-bottom: var(--s3); }
  .transfer { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s2); margin-bottom: var(--s3); }
  .transfer .muted { font-size: var(--fs-sm); }
  .start { display: grid; justify-items: start; gap: var(--s3); }
  .intelligent { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .start p { margin: 0; color: var(--ink-2); text-wrap: pretty; }
  .start a { display: inline-flex; align-items: center; min-height: 24px; font-size: var(--fs-sm); color: var(--ink-2); }
  .notice ul { margin-top: var(--s1); padding-left: var(--s4); list-style: disc; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; }

  /* The note: warm paper and serif, as the Reader's articles. */
  .pane { position: relative; flex: 1; min-width: 0; display: flex; background: var(--paper); color: var(--paper-ink); }
  .scroll { flex: 1; overflow: auto; }
  .scroll:focus { outline: none; }
  .menu-room { position: absolute; inset: 0; z-index: 3; pointer-events: none; container-type: inline-size; }
  .menu-room :global([role=menu]) { pointer-events: auto; }
  .menu-room .why { margin: var(--s1) var(--s2) var(--s1); max-width: 30ch; font-size: var(--fs-xs, 12px); opacity: 0.8; line-height: 1.35; }
  .menu-room :global([role=menuitem][aria-disabled=true]) { opacity: 0.6; }
  /* Change…'s field: at the selection, as the menu was; a sheet at the pane's foot in a narrow pane. */
  .change-box { position: absolute; left: var(--x); top: var(--y); display: grid; gap: var(--s2); width: min(360px, calc(100% - 16px)); padding: var(--s2);
    pointer-events: auto; }
  .change-box form { display: grid; }
  .change-input { height: 32px; padding: 0 var(--s2); border: 1px solid rgb(127 127 127 / 0.5); border-radius: 6px; background: transparent; color: inherit; font: inherit; }
  .change-input::placeholder { color: inherit; opacity: 0.7; }
  .presets { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .presets button, .change-bar button { height: 28px; padding: 0 var(--s2); border: 1px solid rgb(127 127 127 / 0.5); border-radius: 6px; background: none;
    color: inherit; font: 500 var(--fs-sm) / 1 var(--font); }
  .presets button:is(:hover, :focus-visible), .change-bar button:is(:hover, :focus-visible) { background: rgb(127 127 127 / 0.25); }
  @container (max-width: 600px) {
    .change-box { left: var(--s2); right: var(--s2); top: auto; bottom: var(--s2); width: auto; }
    .change-input, .presets button { height: 44px; }
  }
  /* The change's bar: kept in view at the foot of the note as it scrolls, over the phone's formatting bar. */
  .change-bar { position: sticky; bottom: var(--s3); z-index: 2; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); width: fit-content;
    max-width: 100%; margin: var(--s3) auto 0; padding: var(--s2) var(--s3); }
  .change-bar .what { margin: 0; }
  .change-bar .said { flex-basis: 100%; max-height: 8em; margin: 0; overflow: auto; white-space: pre-wrap; }
  .menu-room kbd { margin-left: auto; background: transparent; color: inherit; border-color: rgb(127 127 127 / 0.5); border-bottom-width: 1px; }
  .pick { margin: 30vh auto 0; text-align: center; font: italic 400 var(--read-fs) / 1.6 var(--serif); color: var(--paper-muted); }
  .reading { display: flex; justify-content: center; gap: var(--s6); padding: var(--read-pad); }
  article { flex: 0 1 33em; min-width: 0; font: 400 var(--read-fs) / 1.6 var(--serif); letter-spacing: -0.01em; }
  article h1, article :global(h1.note-title) { margin: 0 0 0.3em; font-size: var(--read-h1); font-weight: 500; line-height: 1.2; letter-spacing: -0.015em; text-wrap: balance; overflow-wrap: anywhere; }
  .kind { margin: 0 0 var(--s2); font: 400 var(--fs-md) / 1.4 var(--font); color: var(--paper-muted); display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .front { margin: 0 0 2em; font: 400 var(--fs-md) / 1.4 var(--font); color: var(--paper-muted); display: flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
  .front a, :is(.body, .colophon) :global(a), .outline a { color: var(--paper-ink); text-decoration: underline 1px var(--line-strong); text-underline-offset: 3px; }
  .front a:hover, :is(.body, .colophon) :global(a:hover), .outline a:hover { text-decoration-color: currentColor; }
  /* A link into another vault: its vault's tag colour before it, when loam has the note. */
  :is(.body, .colophon) :global(a.across[data-badge])::before { content: ''; display: inline-block; width: 7px; height: 7px; margin: 0 4px 1px 1px; border-radius: 50%; background: var(--b); vertical-align: middle; }
  :is(.body, .colophon) :global(.wikilink.missing) { color: var(--paper-muted); text-decoration: underline dotted 1px; text-underline-offset: 3px; cursor: help; }
  .body { overflow-wrap: anywhere; } /* a long address mustn't push the page sideways on a phone */
  .body :global(p) { margin: 0 0 1em; }
  .body :global(:is(h1, h2, h3, h4, h5, h6)) { margin: 1.6em 0 0.6em; font-weight: 600; line-height: 1.3; letter-spacing: -0.01em; scroll-margin-top: var(--s6); }
  .body :global(:is(h1, h2)) { font-size: var(--read-h2); }
  .body :global(:is(h3, h4, h5, h6)) { font-size: var(--read-h3); }
  .body :global(:is(ul, ol)) { margin: 0 0 1em; padding-left: 1.4em; list-style: revert; }
  .body :global(blockquote) { margin: 0 0 1em; padding-left: 1em; border-left: 2px solid var(--paper-line); color: var(--paper-muted); }
  .body :global(code) { font: 0.85em var(--mono); }
  .body :global(pre) { overflow: auto; padding: var(--s3); border-radius: var(--radius); background: var(--hover); font-size: var(--read-sm); }
  .body :global(img) { max-width: 100%; height: auto; border-radius: var(--radius); }
  .body :global(table) { border-collapse: collapse; margin: 0 0 1em; font-size: var(--read-sm); display: block; overflow-x: auto; }
  .body :global(:is(th, td)) { padding: 4px 8px; border: 1px solid var(--paper-line); }
  /* The colophon (#118): after the reading, in the app's sans, small upper-case labels left of muted values; each
     label above its value in a narrow column (a phone). The editor's theme leaves 40vh under the text to scroll past
     its end; here the colophon follows the text, so that space would only be a gap before it, as wide as the view is
     tall. The ⁂'s margin instead, as when reading, but in the editor: a click or tap under the text is in it. */
  .reading :global(.note-editor .cm-content) { padding-bottom: calc(3 * var(--fs-md)); }
  .fleuron.edited { margin-top: 0; }
  .fleuron { margin: 3em 0 1.2em; text-align: center; color: var(--paper-muted); font: 400 var(--fs-md) / 1 var(--font); letter-spacing: 0.3em; }
  .colophon { container-type: inline-size; font: 400 var(--fs-sm) / 1.5 var(--font); color: var(--paper-muted); overflow-wrap: anywhere; }
  .colophon dl { display: grid; gap: var(--s2); margin: 0; }
  .colophon dl > div { display: grid; grid-template-columns: 8.5em minmax(0, 1fr); gap: 0 var(--s3); }
  .colophon dt { padding-top: 0.15em; font-size: var(--fs-xs); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
  .colophon dd { margin: 0; }
  .colophon .inline, .colophon .inline li { display: inline; }
  .colophon .inline li:not(:last-child)::after { content: ', '; }
  .colophon .sources { display: grid; gap: 2px; }
  .colophon :global(code) { font: 0.9em var(--mono); }
  .colophon .gone { color: var(--paper-ink); }
  .colophon .by { color: var(--paper-muted); }
  .more-items { margin-left: var(--s1); color: var(--paper-ink); font-size: var(--fs-sm); }
  @container (max-width: 420px) { .colophon dl > div { grid-template-columns: minmax(0, 1fr); } }
  .empty { margin: 0; color: var(--paper-muted); }
  .raw { white-space: pre-wrap; overflow-wrap: anywhere; font: var(--read-sm) / 1.5 var(--mono); }
  .outline { flex: 0 0 200px; position: sticky; top: var(--s6); align-self: flex-start; font: 400 var(--fs-sm) / 1.5 var(--font); }
  .outline.shut { flex-basis: auto; }
  .fold { display: flex; align-items: center; gap: var(--s1); height: 28px; margin: 0 0 var(--s1) calc(-1 * var(--s1)); padding: 0 var(--s1); border: 0; border-radius: var(--radius);
    background: none; color: var(--paper-muted); font: 600 var(--fs-xs) / 1 var(--font); text-transform: uppercase; letter-spacing: 0.06em; }
  .fold:hover { background: var(--hover); color: var(--paper-ink); }
  .flip { display: block; scale: -1 1; } /* the sidebar's icons, mirrored: this panel is on the right */
  .outline li { padding: 2px 0; }
  .outline .d1 { padding-left: var(--s3); }
  .outline .d2 { padding-left: calc(2 * var(--s3)); }
  .outline a { text-decoration-color: transparent; color: var(--paper-muted); }
  .mono { font-family: var(--mono); }
  .status { font-size: var(--fs-sm); color: var(--paper-muted); }
  .status::before { content: '·'; margin-right: var(--s2); }
  .status.warn { color: var(--warn); }
  /* The top line: what the note is on the left, Ask an agent and ⋯ on the right. */
  .top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0 var(--s3); margin: 0 0 var(--s2); }
  .top .kind { margin: 0; }
  .note-actions { display: flex; gap: var(--s1); margin: 0 calc(-1 * var(--s2)) 0 auto; font: 400 var(--fs-sm) / 1.4 var(--font); } /* right, wrapped or not */
  .note-actions .btn { height: 28px; padding: 0 var(--s2); color: var(--paper-muted); }
  .note-actions .btn:is(:hover, :focus-visible), .note-actions .more[aria-expanded='true'] { color: var(--paper-ink); background: var(--hover); }
  .note-actions .more { min-width: 32px; justify-content: center; }
  /* Share from ⋯: once made, its link and what it is, under the top line. */
  .sharing { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s2); margin: 0 0 var(--s3); font: 400 var(--fs-sm) / 1.4 var(--font); }
  .sharing:empty { display: none; }
  .menu-room .sep { height: 1px; margin: var(--s1) var(--s2); background: rgb(127 127 127 / 0.5); }
  /* Delete on the ink: the theme's danger mixed into the ink's own text colour, red enough to read as one and over 4.5:1
     on the ink and on its focus (contrast.test.ts reads this rule). */
  .menu-room .danger { color: color-mix(in srgb, var(--danger) 40%, var(--bg)); }
  .phone-tools { display: none; }
  .append { display: grid; gap: var(--s2); margin-top: 2em; font: 400 var(--fs-md) / 1.4 var(--font); }
  .append label { font-size: var(--fs-sm); color: var(--paper-muted); }
  .append textarea { font: var(--fs-md) / 1.5 var(--mono); resize: vertical; }
  .append .btn { justify-self: start; }
  .diff { margin: 0; overflow-x: auto; font: var(--fs-sm) / 1.5 var(--mono); }
  .diff span { display: inline-block; min-width: 100%; white-space: pre; }
  .diff .add { background: color-mix(in srgb, var(--ok) 14%, transparent); }
  .diff .del { background: color-mix(in srgb, var(--danger) 12%, transparent); }
  .diff .hunk { color: var(--paper-muted); }

  @media (max-width: 1100px) { .outline { display: none; } }
  /* A phone: ListPane shows the list, or the note beside its strip; the tab bar stays (App's layout). */
  @media (max-width: 760px) {
    .reading { padding: var(--s2) var(--s4) var(--s7); }
    article { --read-fs: 18px; }
    /* What the keyboard doesn't give, kept at the bottom of the note above it while you edit. */
    /* Its right end clear of the action overlay's + (ActionOverlay: a 34 px button, var(--s4) from the edge), which an
       editable note has: its vault is one loam may write. */
    .phone-tools { display: flex; gap: var(--s1); position: sticky; bottom: 0; margin: var(--s4) calc(-1 * var(--s4)) 0;
      padding: var(--s2) calc(34px + var(--s4) + var(--s2)) var(--s2) var(--s4);
      background: var(--paper); border-top: 1px solid var(--paper-line); font: 600 var(--fs-md) / 1 var(--font); }
    .phone-tools button { flex: 1; height: 40px; border: 0; border-radius: var(--radius); background: none; color: var(--paper-ink); }
    .phone-tools button:active { background: var(--hover); }
    .change-bar { bottom: 56px; } /* above the formatting bar */
    .change-bar button { height: 40px; }
  }
</style>
