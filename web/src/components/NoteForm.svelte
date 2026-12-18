<script lang="ts">
  // A new note, or a note renamed or moved. A new one: its vault, its type (which picks the folder most notes of
  // that type are in, lib/noteedit `kinds`), its title and folder; it starts with its frontmatter. Renaming or moving:
  // a new title or folder for the note, every link to it rewritten in the same commit (loam/notes.py). Either can go into a
  // new folder (New folder…, #90): an empty base has none to offer.
  import { onMount, tick } from 'svelte';
  import type { Entry, Vault } from '../lib/knowledge';
  import { fileTitle, folderPath, folders, kinds, pathFor, type Submit } from '../lib/noteedit';

  let { mode, vaults, notesOf, start, onsubmit, onclose }: {
    mode: 'new' | 'move';
    vaults: Vault[];
    notesOf: (vault: number) => Entry[];
    start: { vault: number; title: string; folder: string | null; type?: string | null };
    onsubmit: (s: Submit) => Promise<string | null>; // an error to show, or null: done
    onclose: () => void;
  } = $props();

  // svelte-ignore state_referenced_locally
  let vault = $state(start.vault);
  // svelte-ignore state_referenced_locally
  let title = $state(start.title);
  // svelte-ignore state_referenced_locally
  let type = $state<string>(start.type ?? '');
  // svelte-ignore state_referenced_locally
  let folder = $state<string>(start.folder ?? '');
  let error = $state('');
  let busy = $state(false);
  let titleEl: HTMLInputElement | undefined = $state();

  const notes = $derived(notesOf(vault));
  const types = $derived(kinds(notes));
  const places = $derived(folders(notes));
  const NEW = '\n'; // the folder list's New folder…: no folder's name has a line break
  let made = $state(''); // the new folder, as typed
  const path = $derived(pathFor(folder === NEW ? folderPath(made) : folder, title));
  const local = $derived(!!vaults.find((v) => v.id === vault)?.local); // kept in loam: no commit to name

  // A type picked (a new note): the folder its notes are in, unless you chose one yourself.
  // svelte-ignore state_referenced_locally
  let chose = $state(start.folder !== null);
  function pickType(t: string) {
    type = t;
    const k = types.find((x) => x.type === t);
    if (k && !chose) folder = k.folder;
  }
  // svelte-ignore state_referenced_locally
  if (mode === 'new' && start.type) pickType(start.type);

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!fileTitle(title)) return void (error = 'Give it a title.');
    if (folder === NEW && !folderPath(made)) return void (error = 'Give the new folder a name.');
    busy = true;
    error = (await onsubmit({ vault, path, title: title.trim(), type: type || null })) ?? '';
    busy = false;
  }

  onMount(() => {
    void tick().then(() => titleEl?.select());
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      onclose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  });
</script>

<div class="scrim" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && onclose()}>
  <div class="dialog" role="dialog" aria-modal="true" aria-label={mode === 'new' ? 'New note' : 'Rename or move'}><form onsubmit={submit}>
    <h2>{mode === 'new' ? 'New note' : 'Rename or move'}</h2>
    {#if mode === 'new' && vaults.length > 1}
      <label>Vault <select class="input" bind:value={vault}>{#each vaults as v (v.id)}<option value={v.id}>{v.name}</option>{/each}</select></label>
    {/if}
    {#if mode === 'new'}
      <label>Type
        <select class="input" value={type} onchange={(e) => pickType(e.currentTarget.value)}>
          <option value="">None</option>
          {#each types as k (k.label)}<option value={k.type}>{k.label}</option>{/each}
        </select>
      </label>
    {/if}
    <label>Title <input class="input" bind:this={titleEl} bind:value={title} required autocomplete="off" /></label>
    <label>Folder
      <select class="input" bind:value={folder} onchange={() => (chose = true)}>
        {#each places as f (f)}<option value={f}>{f || (local ? 'Top level' : 'The vault’s top')}</option>{/each}
        <option value={NEW}>New folder…</option>
      </select>
    </label>
    {#if folder === NEW}<label>New folder <input class="input" bind:value={made} required maxlength="200" autocomplete="off" placeholder="Projects/Garden" /></label>{/if}
    {#if fileTitle(title)}<p class="path">{path}</p>{/if}
    {#if mode === 'move'}<p class="hint">{local ? 'Every link to it is rewritten.' : 'Every link to it is rewritten, in the same commit.'}</p>{/if}
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <div class="actions">
      <button type="button" class="btn quiet" onclick={onclose}>Cancel</button>
      <button class="btn primary" disabled={busy}>{mode === 'new' ? 'Create' : 'Rename'}</button>
    </div>
  </form></div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: 50; background: var(--scrim); display: grid; place-items: start center; padding: 14vh var(--s4) 0; }
  .dialog { width: min(100%, 460px); background: var(--raised); border-radius: 12px; box-shadow: var(--shadow); padding: var(--s5); }
  form { display: grid; gap: var(--s3); }
  h2 { margin: 0; font-size: var(--fs-lg); font-weight: 600; }
  label { display: grid; gap: 4px; font-size: var(--fs-sm); color: var(--ink-2); }
  .path { margin: 0; font: var(--fs-sm) / 1.4 var(--mono); color: var(--ink-3); overflow-wrap: anywhere; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); }
  .error { margin: 0; font-size: var(--fs-sm); color: var(--danger); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s2); }
</style>
