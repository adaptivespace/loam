<script lang="ts">
  // One contact: its details, the context of the relationship (Markdown, rendered, with Edit to change it), the
  // planner's tags, and its history, newest first, 20 at a time with Show older (lib/logpage), with Add entry. The
  // details save as you type (docs/UI.md, Contacts; lib/autosave): a pause, leaving a field, or leaving the contact saves
  // them; a new one is made once it has a name, and its address becomes the contact's. An entry saves on its own.
  // Agent-written text is untrusted: Markdown goes through renderMarkdown (DOMPurify), entries are plain text. An entry
  // an agent logged from what it read links to its source: the note in Knowledge, the meeting's note, the
  // message on its channel's page, or the goal on the board; and a contact an agent made says so under its name.
  // Merging (ADR 0065): Merge with… opens the merge view; a contact merges were kept into says "Merged from …",
  // with Undo while it can be. An old id (a contact merged away) opens the contact it is now, at its own address; a
  // deleted contact's id says so.
  import { onMount, tick, untrack } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { AutoSave, STATE_WORD } from '../lib/autosave.svelte';
  import { board } from '../lib/board.svelte';
  import { dayLabel, loamDay } from '../lib/format';
  import {
    createdBy, draftOf, EMPTY, focusAfter, initials, saveable, since, sourceLabel, workLine, type Contact, type Draft, type Entry, type MergeRecord,
  } from '../lib/contacts';
  import { undoMerge } from './ContactMerge.svelte';
  import { LogPage } from '../lib/logpage.svelte';
  import { renderMarkdown } from '../lib/markdown';
  import { revealGoal } from '../lib/reveal';
  import type { Goal } from '../lib/store.svelte';
  import { tagStore } from '../lib/tagstore.svelte';
  import { cleanTag, tagKey } from '../lib/tags';
  import { toast } from '../lib/toasts.svelte';
  import { ulid } from '../lib/ulid';
  import Icon from './Icon.svelte';
  import ShowOlder from './ShowOlder.svelte';

  // `onChanged`: the contact was saved, made, or its history changed, so the list beside it (Contacts) can follow.
  // `onCreated`: a new one was made, with this id: the page makes the address the contact's, keeping this sheet (and the
  // field you're typing in) rather than opening the contact afresh.
  let { id, onClose, onChanged, onCreated }: { id: string; onClose: () => void; onChanged?: () => void; onCreated?: (id: string) => void } = $props();
  let made = $state<string | null>(null); // a new contact's id once it's made
  const newId = ulid(); // the id a new contact is made with: a retried create (its answer lost) makes it once
  const uid = $props.id();
  let emailField = $state<HTMLInputElement>();
  let phoneField = $state<HTMLInputElement>();
  const key = $derived(made ?? id); // the contact's id, or 'new' while it isn't made yet
  const isNew = $derived(key === 'new');
  let item = $state<Contact | null>(null);
  let draft = $state<Draft>({ ...EMPTY, tags: [] });
  const history = new LogPage<Entry>(async (query) => (await api.get<{ history: Entry[] }>(`/contacts/${key}/history?${query}`)).history);
  let busy = $state('');
  let editingContext = $state(false);
  let tagInput = $state('');
  let confirming = $state(false);
  let entryDay = $state(board.today());
  let entryText = $state('');
  let editing = $state<{ id: string; day: string; text: string } | null>(null);
  let touched = $state(false); // something was typed here: a new contact shows its state from then on
  let deleted = $state(false); // the id is a deleted contact's (404 gone)
  let merges = $state<MergeRecord[]>([]); // the merges into it that may still be undone, newest first
  let heading = $state<HTMLElement>();

  const html = $derived(renderMarkdown(draft.context_md));
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  // The details as you have them: each change waits for a pause, then saves; a new contact is made by the first save.
  // A field the server would refuse as it is (an email or phone half typed) stays out, so the rest saves meanwhile: the
  // update is partial, and a new contact is made without it (lib/contacts saveable). Read as you change it, while the
  // fields are there.
  let leftOut: string[] = [];
  let loaded: Draft = { ...EMPTY, tags: [] }; // the details as they were when the sheet opened: a stored value isn't yours to fix
  const valid = (d: Draft) => saveable(d, loaded, Object.fromEntries(([['email', emailField], ['phone', phoneField]] as const)
    .filter(([, f]) => f && !f.checkValidity()).map(([name, f]) => [name, f!.validationMessage])));
  const saver = new AutoSave<Partial<Draft>>(async (d, how) => {
    if (key === 'new') {
      const c = await api.post<Contact>('/contacts', { ...d, id: newId }, how);
      made = c.id;
      item = c;
      if (!gone) { // still on it (not made on the way out, to wherever you went)
        onCreated?.(c.id);
        void history.load().catch(fail);
      }
    } else item = await api.patch<Contact>(`/contacts/${key}`, d, how);
    onChanged?.();
  }, fail);
  let queued = JSON.stringify(EMPTY); // the details last handed to the saver (or loaded): a change from these is an edit
  let gone = false; // the sheet was left
  const snapshot = $derived(JSON.stringify(draft));
  $effect(() => {
    const now = snapshot;
    untrack(() => {
      if (now === queued) return;
      queued = now;
      touched = true;
      if (!draft.name.trim()) return saver.cancel(); // never saved without a name; the field says it's needed
      const { data, why } = valid(JSON.parse(now) as Draft);
      leftOut = why;
      saver.change(data, why.length > 0); // a field left out: saved, the rest, and still edited
    });
  });
  const leave = () => void saver.flush();
  const closing = () => void saver.flush({ keepalive: true }); // the page closing or hidden: the save outlives it
  const live = $derived(saver.state === 'saved' || saver.state === 'failed' ? STATE_WORD[saver.state] : ''); // announced

  async function load() {
    if (isNew) return void (queued = JSON.stringify(draft));
    try {
      const got = await api.get<Contact>(`/contacts/${key}`);
      if (got.id !== key) return void location.replace(`#/contacts/${got.id}`); // merged since: the contact it is now
      item = got;
      draft = draftOf(item);
      loaded = draftOf(item);
      queued = JSON.stringify(draft);
      await Promise.all([history.load(), loadMerges().catch(() => {})]); // without its merges, the contact still opens
      if (focusAfter.heading === item.id) { // a merge just kept it: the next step starts here
        focusAfter.heading = null;
        await tick();
        heading?.focus();
      }
    } catch (err) {
      if (focusAfter.heading === key) focusAfter.heading = null; // nothing opened to take it
      if (err instanceof HttpError && err.code === 'gone') {
        deleted = true;
        await tick();
        return void heading?.focus();
      }
      fail(err);
      onClose();
    }
  }
  async function loadMerges() {
    merges = (await api.get<{ merges: MergeRecord[] }>(`/contacts/${key}/merges`)).merges;
  }
  /** Merge with…: what you typed saved first, so the merge view shows it, and its `seen` is the contact as it is. */
  async function mergeWith() {
    await saver.flush();
    location.hash = `#/contacts/${key}/merge`;
  }
  /** The contact and its history again, after an entry changed (its last contact moves); the details as you have them. */
  async function refresh() {
    item = await api.get<Contact>(`/contacts/${key}`);
    await history.load();
  }
  onMount(() => {
    void load();
    const hidden = () => document.visibilityState === 'hidden' && closing();
    const online = () => saver.state === 'failed' && leave(); // back online: what didn't save goes again
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('pagehide', closing);
    window.addEventListener('online', online);
    return () => {
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('pagehide', closing);
      window.removeEventListener('online', online);
      gone = true;
      // Left with what you typed not all saved: a blank name, or a field the server would refuse, in the browser's words.
      if (saver.holding) toast(!draft.name.trim() ? 'It needs a name' : leftOut[0] ?? 'It needs a name', { tone: 'error' });
      leave(); // leaving the contact (another one, another page): what you typed is saved
    };
  });

  async function run(what: string, fn: () => Promise<void>) {
    if (busy) return;
    busy = what;
    try {
      await fn();
    } catch (err) {
      fail(err);
    } finally {
      busy = '';
    }
  }

  function addTag() {
    const t = cleanTag(tagInput);
    if (!t) return void toast('A tag starts with a letter, then letters, digits, _ or -', { tone: 'error' });
    if (!draft.tags.some((x) => tagKey(x) === tagKey(t))) draft.tags = [...draft.tags, t];
    tagInput = '';
  }
  const dropTag = (t: string) => (draft.tags = draft.tags.filter((x) => x !== t));

  const addEntry = (e: SubmitEvent) => {
    e.preventDefault();
    if (!entryText.trim()) return;
    void run('entry', async () => {
      await api.post(`/contacts/${key}/history`, { day: entryDay, text: entryText.trim() });
      entryText = '';
      entryDay = board.today();
      onChanged?.();
      await refresh();
    });
  };
  const saveEdit = () => run('entry', async () => {
    await api.patch(`/history/${editing!.id}`, { day: editing!.day, text: editing!.text.trim() });
    editing = null;
    onChanged?.();
    await refresh();
  });
  const dropEntry = (entry: Entry) => run('entry', async () => {
    await api.del(`/history/${entry.id}`);
    onChanged?.();
    await refresh();
  });
  // A goal source opens the goal in its column on the board, highlighted, as a search hit does.
  const openGoal = (goalId: string) => run('goal', async () => {
    let g: Goal;
    try {
      g = await api.get<Goal>(`/goals/${encodeURIComponent(goalId)}`);
    } catch (err) {
      if (err instanceof HttpError && err.status === 404) return void toast('That goal is gone', { tone: 'error' });
      throw err;
    }
    await revealGoal(g);
  });
  const remove = () => run('delete', async () => {
    saver.close(); // nothing more to save of it, once a save on its way has landed
    await saver.flush();
    await api.del(`/contacts/${key}`);
    toast(`Deleted ${item!.name}`);
    onClose();
  });
</script>

<div class="page">
  {#if deleted}
    <h1 tabindex="-1" bind:this={heading}>This contact was deleted</h1>
    <p class="muted">Its history went with it. Links and notes that name it lead nowhere now.</p>
  {:else if !isNew && !item}
    <p class="muted">Loading…</p>
  {:else}
    {@const name = draft.name.trim() || (isNew ? 'New contact' : item?.name ?? '')}
    <header class="who">
      <span class="av" aria-hidden="true">{initials(name)}</span>
      <div class="id">
        <h1 tabindex="-1" bind:this={heading}>{name}</h1>
        {#if workLine(draft)}<p class="work">{workLine(draft)}</p>{/if}
        {#if item}<p class="muted meta">{item.last_contact ? `Last contact ${since(item.last_contact, board.today())}` : 'No contact yet'}{#if createdBy(item)} · {createdBy(item)}{/if}</p>{/if}
      </div>
      <!-- Always there; read out only as a save lands or fails, not for each Edited and Saving… -->
      <span class="state" class:failed={saver.state === 'failed'}><span aria-hidden="true">{!isNew || touched ? STATE_WORD[saver.state] : ''}</span><span
        class="sr-only" role="status">{live}</span></span>
    </header>

    {#each merges as m (m.id)}
      <p class="merged">Merged from {m.name}, {dayLabel(loamDay(m.merged_at), board.today())}.
        {#if m.refused}<span class="muted">{m.refused}</span>{:else}<button class="btn quiet" type="button" disabled={!!busy}
          onclick={() => run('undo', () => undoMerge(m.id))}>Undo the merge</button>{/if}</p>
    {/each}

    <!-- Saved as you type: leaving a field saves at once. -->
    <div class="fields" onfocusout={leave}>
      <!-- The patterns are the server's (loam/contacts.py Email, Phone), in the v flag's syntax a pattern is read in. -->
      <label for="{uid}-name">Name</label>
      <input class="fi" id="{uid}-name" bind:value={draft.name} maxlength="200" required autocomplete="off" />
      <label for="{uid}-email">Email</label>
      <input class="fi" id="{uid}-email" type="email" bind:this={emailField} bind:value={draft.email} maxlength="320" pattern={'[^@\\s]+@[^@\\s]+'} autocomplete="off" />
      <label for="{uid}-phone">Phone</label>
      <input class="fi" id="{uid}-phone" type="tel" bind:this={phoneField} bind:value={draft.phone} maxlength="50" pattern={'[0-9+\\(\\)\\.\\/\\- ]*'} title="Digits, spaces and + ( ) . / -" autocomplete="off" />
      <label for="{uid}-company">Company</label>
      <input class="fi" id="{uid}-company" bind:value={draft.company} maxlength="200" autocomplete="off" />
      <label for="{uid}-role">Role</label>
      <input class="fi" id="{uid}-role" bind:value={draft.role} maxlength="200" autocomplete="off" />
      <label for="{uid}-tag">Tags</label>
      <div class="tagcell">
        <div class="tags">
          {#each draft.tags as t (t)}
            <span class="tag" data-badge={tagStore.badgeOf(t)}>#{t}<button type="button" aria-label="Remove #{t}" onclick={() => dropTag(t)}>×</button></span>
          {/each}
          <input class="fi tag-input" id="{uid}-tag" bind:value={tagInput} list="{uid}-tags" placeholder="#tag"
            onkeydown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addTag(); } }} />
          <datalist id="{uid}-tags">{#each tagStore.list as t (t.key)}<option value={t.display}></option>{/each}</datalist>
        </div>
        <span class="hint muted">The same tags as your goals. Enter adds one.</span>
      </div>
    </div>

    <div class="context-part">
      <div class="sec">
        <h2 class="label">Context</h2>
        <button class="btn quiet" type="button" aria-expanded={editingContext} onclick={() => { editingContext = !editingContext; if (!editingContext) leave(); }}>{editingContext ? 'Done' : 'Edit'}</button>
      </div>
      {#if editingContext}
        <!-- svelte-ignore a11y_autofocus: Edit was asked for, so the text it opens takes the focus -->
        <textarea class="context" bind:value={draft.context_md} onblur={leave} aria-label="Context" maxlength="20000" autofocus
          placeholder="How you know each other, what matters to them, anything else worth keeping."></textarea>
      {:else}
        <div class="md">{#if draft.context_md.trim()}{@html html}{:else}<span class="muted">Nothing yet.</span>{/if}</div>
      {/if}
    </div>

    {#if item}
      <section aria-labelledby="history-h">
        <h2 class="label" id="history-h">History</h2>
        <form class="add" onsubmit={addEntry}>
          <input class="input day" type="date" bind:value={entryDay} required aria-label="Day" />
          <input class="input grow" bind:value={entryText} maxlength="2000" placeholder="Lunch in Bern; she’s moving to Lisbon in spring" aria-label="What happened" />
          <button class="btn" disabled={!entryText.trim() || !!busy}>Add entry</button>
        </form>
        {#if !history.rows.length}
          <p class="muted">Nothing yet.</p>
        {:else}
          <ul class="history">
            {#each history.rows as e (e.id)}
              <li>
                {#if editing?.id === e.id}
                  <input class="input day" type="date" bind:value={editing.day} aria-label="Day" />
                  <input class="input grow" bind:value={editing.text} maxlength="2000" aria-label="What happened" />
                  <span class="end"><button class="btn" onclick={saveEdit} disabled={!editing.text.trim() || !!busy}>Save</button><button class="btn quiet" onclick={() => (editing = null)}>Cancel</button></span>
                {:else}
                  <span class="day muted"><time datetime={e.day}>{dayLabel(e.day, board.today())}</time></span>
                  <span class="text">{e.text}{#if e.author !== 'me'} <span class="muted">· {e.author}</span>{/if}</span>
                  {#if e.source}
                    {@const goalId = e.source.kind === 'goal' ? e.source.id : null}
                    <span class="from muted">from
                      {#if e.link}<a class="source" href={e.link}>{sourceLabel(e.source)}</a>
                      {:else if goalId}<button class="source" onclick={() => openGoal(goalId)}>{sourceLabel(e.source)}</button>
                      {:else}<span class="unlinked" title={e.unlinked ?? undefined}>{sourceLabel(e.source)}</span>{#if e.unlinked}<span class="why">: {e.unlinked}</span>{/if}{/if}
                    </span>
                  {/if}
                  <span class="end">
                    <button class="btn quiet" aria-label="Edit entry" onclick={() => (editing = { id: e.id, day: e.day, text: e.text })}>Edit</button>
                    <button class="btn quiet" aria-label="Delete entry" onclick={() => dropEntry(e)} disabled={!!busy}><Icon name="trash" size={15} /></button>
                  </span>
                {/if}
              </li>
            {/each}
          </ul>
          <ShowOlder list={history} />
        {/if}
      </section>

      <section class="merge-zone">
        <button class="btn quiet" type="button" onclick={mergeWith}>Merge with…</button>
        <span class="muted">The same person as another contact: one contact of the two, its history and tags together.</span>
      </section>

      <section class="danger-zone">
        {#if confirming}
          <span>Delete {item.name} for good, with the whole history? This can’t be undone.</span>
          <button class="btn quiet" onclick={() => (confirming = false)}>Cancel</button>
          <button class="btn danger" onclick={remove} disabled={!!busy}>Delete {item.name}</button>
        {:else}
          <button class="btn quiet danger" onclick={() => (confirming = true)}><Icon name="trash" size={15} />Delete contact</button>
        {/if}
      </section>
    {/if}
  {/if}
</div>

<style>
  /* The sheet (docs/UI.md, Contacts; the mockup's): initials, name, company and role, and the save state on the right;
     the fields in a grid, plain until you point at or into one; the context rendered; the history. */
  .page { width: 100%; box-sizing: border-box; max-width: 760px; margin: 0 auto; padding: 32px var(--s5) var(--s7); display: flex; flex-direction: column; gap: 28px; }
  .who { display: flex; align-items: center; gap: var(--s4); }
  .av { flex: none; display: grid; place-items: center; width: 56px; height: 56px; border-radius: 50%; background: var(--accent-soft); color: var(--accent);
        font-size: var(--fs-lg); font-weight: 600; }
  .id { min-width: 0; }
  .id p { margin: 2px 0 0; overflow-wrap: anywhere; }
  .work { color: var(--ink-3); }
  .meta { font-size: var(--fs-sm); }
  h1 { font-size: var(--fs-2xl); font-weight: var(--title-weight); margin: 0; letter-spacing: -0.02em; line-height: 1.15; overflow-wrap: anywhere; }
  .state { margin-left: auto; align-self: flex-start; font-size: var(--fs-sm); color: var(--ink-3); white-space: nowrap; }
  .state.failed { color: var(--danger); }
  h2 { margin: 0 0 var(--s2); }
  .fields { display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 2px var(--s3); align-items: center; }
  .fields > label { font-size: var(--fs-sm); color: var(--ink-3); }
  .fi { box-sizing: border-box; height: 32px; padding: 0 8px; border: 1px solid transparent; border-radius: var(--radius); background: none; color: var(--ink);
        width: 100%; font: inherit; }
  .fi:hover { border-color: var(--line); }
  .fi:focus { border-color: var(--accent); outline: none; box-shadow: 0 0 0 3px var(--accent-soft); }
  .fi:user-invalid { border-color: var(--danger); }
  .tagcell { display: grid; gap: 2px; padding: 4px 0; min-width: 0; }
  .hint { font-size: var(--fs-xs); padding-left: 8px; }
  .tags { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .tag { display: inline-flex; align-items: center; gap: 4px; height: 24px; padding: 0 2px 0 8px; border-radius: 12px; background: var(--hover); font-size: var(--fs-sm); color: var(--ink-2); }
  .tag[data-badge] { background: color-mix(in srgb, var(--b) 16%, transparent); color: var(--ink); }
  .tag button { width: 20px; height: 20px; border: 0; border-radius: 50%; background: none; color: var(--ink-3); line-height: 1; }
  .tag button:hover { background: var(--hover); color: var(--ink); }
  .tag-input { width: 140px; flex: 0 1 140px; }
  .sec { display: flex; align-items: baseline; gap: var(--s3); }
  .sec h2 { flex: 1; }
  .context { box-sizing: border-box; width: 100%; min-height: 130px; resize: vertical; border: 1px solid var(--line-strong); border-radius: var(--radius); padding: 10px;
             background: var(--bg); color: var(--ink); outline: none; font: var(--fs-md) / 1.5 var(--mono); }
  .context:focus { border-color: var(--accent); }
  .md { line-height: 1.6; overflow-wrap: anywhere; }
  .md :global(:first-child) { margin-top: 0; }
  .md :global(:last-child) { margin-bottom: 0; }
  .md :global(a) { color: var(--accent); }
  .add, .history li { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .add { margin-bottom: var(--s3); }
  .day { width: 150px; flex: none; }
  span.day { font-size: var(--fs-sm); font-variant-numeric: tabular-nums; width: 96px; }
  .grow { flex: 1; min-width: 200px; max-width: none; }
  .history { list-style: none; margin: 0; padding: 0; }
  .history li { padding: 9px 0; border-top: 1px solid var(--line); }
  .text { flex: 1; min-width: 200px; overflow-wrap: anywhere; white-space: pre-wrap; }
  .end { margin-left: auto; display: inline-flex; gap: var(--s1); }
  .from { font-size: var(--fs-sm); overflow-wrap: anywhere; min-width: 0; }
  .source { color: var(--accent); }
  .why { color: var(--ink-3); font-size: var(--fs-xs); }
  button.source { border: 0; background: none; padding: 0; font: inherit; text-decoration: underline; cursor: pointer; }
  .merged { margin: 0; display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s2); font-size: var(--fs-sm); color: var(--ink-2); }
  .merge-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; font-size: var(--fs-sm); }
  h1:focus { outline: none; }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 600px) {
    .fields { grid-template-columns: minmax(0, 1fr); }
    .fields > label { padding: 6px 8px 0; }
  }
</style>
