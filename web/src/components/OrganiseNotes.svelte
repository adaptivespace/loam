<script lang="ts">
  // Organise my notes (#94, loam/notes_organise.py): the notes you had before the base was intelligent get a place in
  // its wiki. On the Notes page, a line under "Intelligent." says where it stands, from GET /vaults/{id}/organise, so
  // closing the page changes nothing: the curator is reading them (Ask again), its proposal is ready (Look at the places),
  // or they're organised (Put them back); while it reads them, it's read again every few seconds. The places open in a native modal <dialog>, full screen on a phone: your
  // notes by their new folder, each with a box to untick (kept in this browser for this proposal), how many #private
  // notes are left out, and that links naming a folder are updated; Organise my notes moves them in one go.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';

  type Place = { path: string; to: string; title: string; summary: string };
  type Left = { path: string; why: string };
  type State = { state: 'none' | 'asking' | 'ready' | 'organised' | 'back'; id?: number; curator: boolean; placed?: number; offered?: number;
    head?: string; folders?: { folder: string; notes: Place[] }[]; left?: Left[]; private?: number; relinked?: number;
    organised?: { at: string; notes: number }; back?: { notes: number; left: Left[] }; back_at?: string };

  let { vault, onchanged }: { vault: { id: number; name: string }; onchanged: () => void } = $props();

  const uid = $props.id();
  let st = $state<State | null>(null);
  let open = $state(false);
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let opener: HTMLElement | null = null;
  let leave = $state<string[]>([]);
  let busy = $state(false);
  let said = $state('');
  let result = $state<{ moved: number; left: Left[]; back: boolean } | null>(null);

  const key = () => `loam.organise.${vault.id}.${st?.id}`;
  const shown = $derived(new Set((st?.folders ?? []).flatMap((f) => f.notes.map((n) => n.path))));
  // an unticked note left out of the preview since (changed, say) is no longer one of them: it counts for nothing
  const ticked = $derived(shown.size - leave.filter((p) => shown.has(p)).length);
  const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en-GB')} ${n === 1 ? one : many}`;
  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');

  const ASK_EVERY = 5000; // ms between two reads while the curator works: its proposal shows without a reload
  onMount(() => void load());
  $effect(() => {
    if (st?.state !== 'asking') return;
    const timer = setTimeout(() => void load(), ASK_EVERY);
    return () => clearTimeout(timer);
  });

  async function load() {
    try {
      st = await api.get<State>(`/vaults/${vault.id}/organise`);
      try {
        leave = st.state === 'ready' ? JSON.parse(localStorage.getItem(key()) ?? '[]') : [];
      } catch {
        leave = [];
      }
    } catch {
      st = null; // said nowhere: the rest of the page works without it
    }
  }

  function toggle(path: string, on: boolean) {
    leave = on ? leave.filter((p) => p !== path) : [...leave, path];
    try {
      localStorage.setItem(key(), JSON.stringify(leave));
    } catch { /* private mode: kept for this visit */ }
  }

  async function show(e: MouseEvent) {
    opener = e.currentTarget as HTMLElement;
    [open, said, result] = [true, '', null];
    await tick();
    dialog?.showModal();
    heading?.focus();
  }

  function close() {
    dialog?.close();
    open = false;
    opener?.focus();
  }

  async function ask() {
    [busy, said] = [true, ''];
    try {
      st = await api.post<State>(`/vaults/${vault.id}/organise/ask`, {});
    } catch (err) {
      toast(words(err), { tone: 'error' });
    } finally {
      busy = false;
    }
  }

  async function organise() {
    if (!st?.head) return;
    [busy, said] = [true, ''];
    try {
      const r = await api.post<{ moved: number; left: Left[] }>(`/vaults/${vault.id}/organise`, { head: st.head, leave });
      try { localStorage.removeItem(key()); } catch { /* nothing kept */ }
      result = { moved: r.moved, left: r.left, back: false };
      onchanged();
      await load();
      await tick();
      heading?.focus();
    } catch (err) {
      said = words(err);
      if (err instanceof HttpError && err.code === 'changed') await load();
    } finally {
      busy = false;
    }
  }

  async function putBack() {
    [busy, said] = [true, ''];
    try {
      const r = await api.post<{ moved: number; left: Left[] }>(`/vaults/${vault.id}/organise/back`, {});
      result = { moved: r.moved, left: r.left, back: true };
      onchanged();
      await load();
      await tick();
      heading?.focus();
    } catch (err) {
      said = words(err);
    } finally {
      busy = false;
    }
  }
</script>

{#if st?.state === 'asking'}
  <p class="organise" role="status"><span>The curator is reading your notes to propose a place in the wiki for each{st.placed ? ` (${st.placed} of ${st.offered} so far)` : ''}. Nothing moves until you say so.</span>
    <button type="button" class="link" disabled={busy} onclick={ask}>Ask again</button></p>
{:else if st?.state === 'ready'}
  <p class="organise"><span>The curator proposes a place in the wiki for your notes.</span>
    <button type="button" class="btn" onclick={show}>Look at the places</button></p>
{:else if st?.state === 'organised'}
  <p class="organise"><span>Your notes have their place in the wiki{st.organised ? `, since ${ago(st.organised.at)}` : ''}.</span>
    <button type="button" class="btn quiet" onclick={show}>Put them back…</button></p>
{:else if (st?.state === 'none' || st?.state === 'back') && st.curator}
  <p class="organise"><span>{st.state === 'back' ? 'Your notes are back where they were.' : 'Give the notes you have a place in the wiki.'}</span>
    <button type="button" class="link" disabled={busy} onclick={ask}>Ask the curator</button></p>
{/if}

{#if open && st}
  <dialog bind:this={dialog} class="flow" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
    <header>
      <h2 id="{uid}-h" tabindex="-1" bind:this={heading}>{result ? (result.back ? 'Put back' : 'Organised') : st.state === 'organised' ? 'Put them back' : 'Organise my notes'}</h2>
      <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
    </header>

    {#if result}
      <p role="status">{result.back ? `${plural(result.moved, 'note is', 'notes are')} back where ${result.moved === 1 ? 'it was' : 'they were'}, with the changes you made since.`
        : `${plural(result.moved, 'note')} moved into the wiki, in one go. Your text is as it was.`}</p>
      {#if result.left.length}
        <details open={result.left.length <= 5}>
          <summary>{plural(result.left.length, 'note')} stayed where {result.left.length === 1 ? 'it is' : 'they are'}</summary>
          <ul>{#each result.left as l (l.path)}<li>{l.path}: {l.why}</li>{/each}</ul>
        </details>
      {/if}
      <div class="row end"><button type="button" class="btn primary" onclick={close}>Done</button></div>
    {:else if st.state === 'organised'}
      <p>Every note goes back to the folder it was in, with the changes you made since. The properties loam added stay: they do no harm.</p>
      {#if st.back?.left.length}
        <details open={st.back.left.length <= 5}>
          <summary>{plural(st.back.left.length, 'note')} can’t go back, and will stay where {st.back.left.length === 1 ? 'it is' : 'they are'}</summary>
          <ul>{#each st.back.left as l (l.path)}<li>{l.path}: {l.why}</li>{/each}</ul>
        </details>
      {/if}
      {#if said}<p class="error" role="alert">{said}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" onclick={close}>Cancel</button>
        <button type="button" class="btn primary" disabled={busy} onclick={putBack}>{busy ? 'Putting them back…' : 'Put them back'}</button>
      </div>
    {:else if st.state === 'ready'}
      <p>The curator proposes a folder in the wiki for each of your notes. Untick a note to leave it where it is. loam moves them in one go and adds only what the index needs at the top of each: a title, a type, dates and a one-line summary. Your text isn’t touched, and you can put them back later.</p>
      <ul class="facts">
        {#if st.relinked}<li>Links that name a note’s folder are updated to its new one, in {plural(st.relinked, 'other note')} too.</li>
        {:else}<li>Links that name a note’s folder are updated to its new one.</li>{/if}
        {#if st.private}<li>{plural(st.private, '#private note is', '#private notes are')} left out: the curator doesn’t see them.</li>{/if}
      </ul>
      {#each st.folders ?? [] as f (f.folder)}
        <fieldset>
          <legend>{f.folder} <span class="n">{f.notes.length}</span></legend>
          {#each f.notes as n (n.path)}
            <label class="note">
              <input type="checkbox" checked={!leave.includes(n.path)} onchange={(e) => toggle(n.path, e.currentTarget.checked)} />
              <span><strong>{n.title}</strong> <span class="summary">{n.summary}</span><span class="where">{n.path} → {n.to}</span></span>
            </label>
          {/each}
        </fieldset>
      {/each}
      {#if st.left?.length}
        <details open={st.left.length <= 5}>
          <summary>{plural(st.left.length, 'note')} will stay where {st.left.length === 1 ? 'it is' : 'they are'}</summary>
          <ul>{#each st.left as l (l.path)}<li>{l.path}: {l.why}</li>{/each}</ul>
        </details>
      {/if}
      {#if said}<p class="error" role="alert">{said}</p>{/if}
      <div class="row">
        <button type="button" class="btn quiet" onclick={close}>Not now</button>
        <button type="button" class="btn primary" disabled={busy || ticked < 1} onclick={organise}>{busy ? 'Organising…' : `Organise my notes (${ticked})`}</button>
      </div>
    {/if}
  </dialog>
{/if}

<style>
  .organise { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2) var(--s3); margin: 0 0 var(--s3); font-size: var(--fs-sm); color: var(--ink-2); }
  dialog.flow { width: min(100% - 2 * var(--s4), 640px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  dialog > * + * { margin-top: var(--s4); }
  header { display: flex; align-items: flex-start; gap: var(--s3); }
  h2 { flex: 1; margin: 6px 0 0; font-size: var(--fs-lg); font-weight: var(--title-weight); outline: none; }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  .facts { margin: 0; padding-left: 1.2em; display: grid; gap: var(--s1); color: var(--ink-2); font-size: var(--fs-sm); }
  fieldset { border: 1px solid var(--line); border-radius: var(--radius); padding: var(--s2) var(--s3); display: grid; gap: var(--s1); min-width: 0; }
  legend { padding: 0 var(--s1); font-weight: 600; }
  .n { color: var(--ink-3); font-weight: normal; }
  .note { display: flex; align-items: flex-start; gap: var(--s2); min-height: 44px; padding: var(--s1) 0; cursor: pointer; }
  .note input { accent-color: var(--accent); margin: 4px 0 0; flex: none; width: 18px; height: 18px; }
  .note > span { display: grid; min-width: 0; overflow-wrap: anywhere; }
  .summary { color: var(--ink-2); font-size: var(--fs-sm); }
  .where { color: var(--ink-3); font-size: var(--fs-sm); font-family: var(--mono); }
  details ul { margin: var(--s1) 0 0; padding-left: var(--s4); list-style: disc; font-size: var(--fs-sm); overflow-wrap: anywhere; }
  summary { cursor: pointer; }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .link { min-height: 44px; border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; cursor: pointer; }
  .row { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .row.end { justify-content: flex-end; }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
