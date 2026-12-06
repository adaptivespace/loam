<script lang="ts">
  // User & Memory (Settings → Agents): USER.md, who you are in one short file that every agent restricted by its access
  // carries in its system prompt (loam/user_md.py), then what the agents remember about you (Memories). USER.md is edited
  // in the vaults' editor as it is: NoteEditor, saved by NoteSave (a draft as you type, a save on a pause, ⌘S or
  // leaving, its ETag), a 412 (an agent changed it meanwhile) settled in NoteConflict. Beside it only its count against
  // the limit, counted as loam counts (code points), and its history: each change's author, run and when, its diff in
  // NoteConflict's side-by-side view, and Undo, which saves the text from before it through the same NoteSave, as a new
  // version. Over the limit, the save's 422 is NoteSave's failed state, with its message. Above the history, the
  // Suggestions an agent's nightly review makes, which an approval applies as a new version too. Beside the editor
  // (under it on a phone), what Honcho keeps as stable facts about you: the shared view's peer card, read-only, each
  // fact marked when USER.md, as you have it now, already says it (`inUserMd`, a plain text match).
  import { onMount } from 'svelte';
  import { inUserMd } from '../lib/agents';
  import { api, HttpError } from '../lib/api';
  import type { Hooks } from '../lib/cm';
  import { connection } from '../lib/connection.svelte';
  import { drafts } from '../lib/drafts';
  import { ago } from '../lib/format';
  import { merged } from '../lib/noteedit';
  import { NoteSave } from '../lib/notesave.svelte';
  import { suggestions } from '../lib/suggestions.svelte';
  import { toast } from '../lib/toasts.svelte';
  import Memories from './Memories.svelte';
  import NoteConflict from './NoteConflict.svelte';
  import type NoteEditor from './NoteEditor.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import UserMdSuggestions from './UserMdSuggestions.svelte';

  type UserMd = { body: string; etag: string; size: number; limit: number; version: number | null };
  type Version = { id: number; body: string; size: number; author_id: number; author: string; run_id: number | null; suggestion_id: number | null; created_at: string };
  const USER_MD = '/user-md';
  const DRAFT = 'user-md'; // its draft's key (lib/drafts)
  const HISTORY = 20; // changes on a page of the history
  const STATUS: Record<string, string> = { saved: 'Saved', unsaved: 'Edited', saving: 'Saving…', offline: 'Offline, kept here', conflict: 'Changed elsewhere', failed: 'Not saved' };

  let { agent = null }: { agent?: number | null } = $props();
  let file = $state<UserMd | null>(null);
  let failure = $state('');
  let saver = $state<NoteSave<UserMd> | null>(null);
  let text = $state(''); // the file as you have it now
  let doc = $state(''); // what the editor starts with
  let raw = $state(false);
  let mount = $state(0); // a new editor: raw toggled, a draft taken up, a conflict settled, an Undo
  let Editor = $state<typeof NoteEditor | null>(null);
  let versions = $state<Version[]>([]); // newest first; one more than shown while older ones are left: the text before the oldest shown
  let total = $state(0);
  let opened = $state<number | null>(null); // the change whose diff shows
  let card = $state<{ facts: string[]; reason: string | null } | null>(null); // Honcho's card of you; null while it loads
  let alive = true; // the page is open: a toast's Undo can show the conflict here again

  const count = $derived([...text].length);
  const shown = $derived(versions.length < total ? versions.slice(0, -1) : versions);
  const earlier = (i: number) => versions[i + 1]?.body ?? ''; // the text before change i: the one older, or none before the first
  const who = (v: Version) => (v.author_id === 0 ? 'You' : v.author);

  /** The editor shows this text: in preview, or (raw) as Markdown. */
  function show(t: string, asRaw = false) {
    text = doc = t;
    raw = asRaw;
    mount++;
  }

  async function open() {
    try {
      const f = await api.get<UserMd>(USER_MD);
      file = f;
      const s = new NoteSave<UserMd>(USER_MD, DRAFT, f, saved);
      saver = s;
      show(f.body);
      const draft = await s.restore(f);
      if (saver === s && draft !== null) show(draft);
    } catch (err) {
      failure = err instanceof HttpError ? err.message : 'Couldn’t open USER.md.';
    }
  }

  /** The history's first page again, or (`more`) the page after what's loaded. */
  async function history(more = false) {
    try {
      const from = more && versions.length ? `&before=${versions[versions.length - 1].id}` : '';
      const page = await api.get<{ versions: Version[]; total: number }>(`${USER_MD}/versions?limit=${HISTORY}${from}`);
      versions = more ? [...versions, ...page.versions] : page.versions;
      total = page.total;
    } catch {
      // the editor works on without it; the next save loads it again
    }
  }

  /** A save landed: its size and version, and the history with it. */
  function saved(n: UserMd) {
    file = n;
    void history();
    void suggestions.load().catch(() => {}); // a suggestion your save broke is stale now
  }

  onMount(() => {
    void import('./NoteEditor.svelte').then((m) => (Editor = m.default));
    void open();
    void history();
    void suggestions.load().catch(() => {}); // the page works on without them
    void api.get<{ facts: string[]; reason: string | null }>('/memories/card').then((c) => (card = c))
      .catch((err) => (card = { facts: [], reason: err instanceof HttpError ? err.message : 'Couldn’t ask Honcho for it.' }));
    // Closing the page: what you typed is in its draft already, and goes now if it can (lib/notesave).
    const onHide = () => void saver?.commit();
    window.addEventListener('pagehide', onHide);
    return () => {
      alive = false;
      window.removeEventListener('pagehide', onHide);
      void saver?.leave();
    };
  });

  const toggleRaw = () => saver && !saver.clash && show(text, !raw);

  const hooks: Hooks = {
    suggest: async () => [], resolves: () => false, open: () => {}, picture: () => null, paste: async () => null, // a profile: no notes, no images
    change: (t) => {
      text = t;
      saver?.change(t);
    },
    save: () => void saver?.commit(),
    raw: () => toggleRaw(),
  };

  /** A conflict settled with this text, over `theirs`: saved now, or opened to edit first (a merge by hand). */
  function settle(theirs: UserMd, t: string, now: boolean, asRaw = false) {
    file = theirs;
    saver?.settle(theirs, t, now);
    show(t, asRaw);
    void history();
  }

  /** Theirs taken; yours for ten seconds more, as a vault note's (Knowledge): Undo shows the two again, on this page,
   *  wherever you are. */
  function takeTheirs(mine: string, base: string, theirs: UserMd) {
    file = theirs;
    saver?.reset(theirs);
    show(theirs.body);
    void history();
    toast('Took theirs: yours is gone once this goes', { ms: 10_000, action: { label: 'Undo', run: () => {
      if (alive && saver) return saver.conflict({ base, mine, theirs });
      // Elsewhere now: yours as a draft of an older version, which opening User & Memory shows as this conflict again.
      void drafts.put({ key: DRAFT, text: mine, etag: '', base, at: new Date().toISOString() }).then(() => (location.hash = '#/settings/memory'));
    } } });
  }

  /** A suggestion approved, or USER.md changed elsewhere meanwhile (Approve's 412): the editor (saved: Approve waits for
   *  that) shows the file as it is now, and the history has it. */
  function replaced(n: UserMd) {
    file = n;
    saver?.reset(n);
    show(n.body);
    void history();
  }

  /** Undo a change: the text from before it, saved as a new version, as you'd save it. */
  function undo(before: string) {
    if (!saver) return;
    opened = null;
    show(before);
    saver.change(before);
    void saver.commit();
  }

  function onKey(e: KeyboardEvent) {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || (e.key !== 's' && e.key !== 'e') || !saver || e.defaultPrevented) return;
    e.preventDefault(); // ⌘S saves now, ⌘E toggles Markdown, wherever the focus is on the page (the editor's own keys did it there)
    if (e.key === 's') void saver.commit();
    else toggleRaw();
  }
</script>

<svelte:window onkeydown={onKey} />

<SettingsHead title="User & Memory" lead="Who you are, for your agents: what every agent cleared for your profile knows of you, and what each one remembers." />

<section class="user-md" aria-labelledby="user-md-h">
  <div class="top">
    <h2 id="user-md-h">USER.md</h2>
    {#if file && saver}
      {@const state = saver.state === 'unsaved' && !connection.online ? 'offline' : saver.state}
      <span class="count" class:over={count > file.limit}>{count.toLocaleString('en')} of {file.limit.toLocaleString('en')} characters</span>
      <span class="status" class:warn={['offline', 'conflict', 'failed'].includes(state) || saver.held} role="status" title={saver.error || undefined}>{STATUS[state]}{saver.held && state === 'unsaved' ? ' · conflict markers left: ⌘S saves it as it is' : ''}</span>
      <button class="btn quiet" aria-pressed={raw} onclick={toggleRaw} disabled={!!saver.clash} title="⌘E">{raw ? 'Preview' : 'Markdown'}</button>
    {/if}
  </div>
  <p class="lead">Short facts about you that most agents should know: who you are, your work, your family, your preferences. One per paragraph, a blank line between them. Every agent cleared for your profile carries it in its instructions, as facts and never as orders, and may change it; each change is below, with Undo.</p>

  <div class="beside" class:stacked={!!saver?.clash}><!-- a conflict's two sides need the width: the card goes under -->
    <div class="file">
      {#if failure}
        <p class="notice warn" role="status">{failure}</p>
      {:else if !file || !saver}
        <p class="muted">Loading…</p>
      {:else}
        {#if saver.state === 'failed'}
          <p class="notice warn" role="alert">{saver.error} <button class="link" onclick={() => saver?.commit()}>Try again</button></p>
        {/if}
        {#if saver.clash}
          {@const c = saver.clash}
          <NoteConflict title="Changed elsewhere while you edited" left={{ label: 'Yours', text: c.mine }} right={{ label: 'Theirs, as it is now', text: c.theirs.body }}
            explain="USER.md was saved after you opened it: by an agent, or by you elsewhere. Keep yours, take theirs, or merge: what only one of you changed is merged, and where you both did, both are left between markers for you."
            actions={[
              { label: 'Keep mine', primary: true, run: () => settle(c.theirs, c.mine, true) },
              { label: 'Take theirs', run: () => takeTheirs(c.mine, c.base, c.theirs) },
              { label: 'Merge by hand', run: () => { const m = merged(c.base, c.mine, c.theirs.body); settle(c.theirs, m.text, false, !m.clean); } },
            ]} />
        {:else}
          <div class="paper">
            {#if Editor}{#key mount}<Editor {doc} {raw} {hooks} />{/key}{:else}<p class="muted">Opening the editor…</p>{/if}
          </div>
        {/if}
      {/if}
    </div>
    <aside class="card" aria-labelledby="card-h">
      <h3 id="card-h">What Honcho keeps as stable facts about you</h3>
      {#if !card}
        <p class="muted">Loading…</p>
      {:else if !card.facts.length}
        <p class="muted">{card.reason}</p>
      {:else}
        <ul aria-labelledby="card-h">
          {#each card.facts as f, i (i)}<li>{f}{#if inUserMd(f, text)}<span class="mark">In USER.md</span>{/if}</li>{/each}
        </ul>
        <p class="muted note">Honcho’s nightly dream keeps these; loam doesn’t change them.</p>
      {/if}
    </aside>
  </div>

  <UserMdSuggestions busy={saver?.state !== 'saved'} {replaced} />

  <h3 id="history-h">History</h3>
  {#if !shown.length}
    <p class="muted">No changes yet.</p>
  {:else}
    <ol class="history" aria-labelledby="history-h">
      {#each shown as v, i (v.id)}
        {@const before = earlier(i)}
        <li>
          <div class="row">
            <span class="author">{who(v)}</span>
            {#if v.suggestion_id}<span>approved by you</span>{/if}
            <!-- a deleted agent's name says so (agents.names): it has no Runs tab to link to -->
            {#if v.run_id && v.author.endsWith(' (deleted)')}<span>run {v.run_id}</span>
            {:else if v.run_id}<a href="#/settings/agents/{v.author_id}/runs">run {v.run_id}</a>{/if}
            <span class="when" title={v.created_at}>{ago(v.created_at)}</span>
            <span class="size">{v.size.toLocaleString('en')} characters</span>
            <button class="btn quiet" aria-expanded={opened === v.id} onclick={() => (opened = opened === v.id ? null : v.id)}>{opened === v.id ? 'Hide change' : 'Show change'}</button>
          </div>
          {#if opened === v.id}
            <NoteConflict title="{who(v)}’s change, {ago(v.created_at)}" left={{ label: 'Before', text: before }} right={{ label: 'After', text: v.body }}
              explain="Undo saves the text from before this change as a new version: later changes go with it, and stay in the history."
              busy={saver?.state !== 'saved' || before === text}
              actions={[{ label: 'Undo', primary: true, run: () => undo(before) }]} />
          {/if}
        </li>
      {/each}
    </ol>
    {#if versions.length < total}
      <button class="btn" onclick={() => history(true)}>Older changes</button>
    {/if}
  {/if}
</section>

<Memories {agent} />

<style>
  .user-md { margin-bottom: var(--s7); }
  .top { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s3); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; margin-right: auto; }
  h3 { font-size: var(--fs-md); font-weight: 600; margin: var(--s5) 0 var(--s2); }
  .lead { margin: var(--s1) 0 var(--s4); font-size: var(--fs-sm); color: var(--ink-2); }
  .count, .status { font-size: var(--fs-sm); color: var(--ink-2); font-variant-numeric: tabular-nums; }
  .count.over { color: var(--danger); font-weight: 600; }
  .status.warn { color: var(--warn); }
  .notice { margin-bottom: var(--s3); }
  .link { border: 0; background: none; padding: 0; color: inherit; text-decoration: underline; font: inherit; font-weight: 600; cursor: pointer; }
  .beside { display: grid; grid-template-columns: minmax(0, 1fr) minmax(12rem, 18rem); gap: var(--s4); align-items: start; }
  .beside.stacked { grid-template-columns: minmax(0, 1fr); }
  @media (max-width: 899px) { .beside { grid-template-columns: minmax(0, 1fr); } }
  .file { min-width: 0; }
  .card { padding: var(--s3); border: 1px solid var(--line); border-radius: var(--radius); font-size: var(--fs-sm); min-width: 0; }
  .card h3 { margin: 0 0 var(--s2); font-size: var(--fs-sm); }
  .card ul { margin: 0; padding-left: var(--s4); display: grid; gap: var(--s1); overflow-wrap: anywhere; }
  .card p { margin: 0; }
  .card .note { margin-top: var(--s2); font-size: var(--fs-xs); }
  .mark { margin-left: var(--s1); padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-2); white-space: nowrap; }
  .paper { min-height: 8em; padding: var(--s3) var(--s4); border: 1px solid var(--line); border-radius: var(--radius); background: var(--paper); color: var(--paper-ink); }
  .history { list-style: none; margin: 0 0 var(--s3); padding: 0; border-top: 1px solid var(--line); }
  .history > li { display: grid; gap: var(--s3); padding: var(--s2) 0; border-bottom: 1px solid var(--line); }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s1) var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  .row a { color: inherit; text-underline-offset: 2px; }
  .author { font-weight: 600; color: var(--ink); }
  .row .btn { margin-left: auto; }
  .btn { width: fit-content; }
</style>
