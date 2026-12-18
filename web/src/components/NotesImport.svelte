<script lang="ts">
  // Import notes (#96, loam/notes_transfer.py): a zip, or a folder in a browser that can pick one, into the notes kept in
  // loam. A native modal <dialog>, full screen on a phone. loam first says what it found (notes, images, names taken,
  // what it skips and why), then imports exactly that when you confirm: the same files go again with the preview's plan,
  // and loam refuses if your notes or the files changed in between. Afterwards, and for your last import while none of
  // its notes changed, Undo import takes it out again.
  import { onMount, tick } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago, notesAndImages } from '../lib/format';
  import Icon from './Icon.svelte';

  type Preview = { plan: string; notes: number; images: number; identical: number; taken: { path: string; as: string }[]; taken_total: number;
    skipped: { path: string; why: string }[]; skipped_total: number };
  type Done = { commit: string | null; notes: number; images: number; curator: boolean; pace: 'now' | 'later' | number | null };
  type Last = { commit: string; at: string; message: string; files: number; undo: boolean; why: string | null };

  let { vault, onclose, onchanged }: { vault: { id: number; name: string }; onclose: () => void; onchanged: () => void } = $props();

  const uid = $props.id();
  // A folder can be picked where the browser can (Chrome, Edge, Firefox, Safari): else only a zip.
  const folders = typeof HTMLInputElement !== 'undefined' && 'webkitdirectory' in HTMLInputElement.prototype;
  let dialog = $state<HTMLDialogElement>();
  let heading = $state<HTMLElement>();
  let source = $state<{ zip: File } | { files: File[]; paths: string[]; name: string } | null>(null);
  let seen = $state<Preview | null>(null);
  let done = $state<Done | null>(null);
  let last = $state<Last | null>(null);
  let undone = $state(false);
  let said = $state('');
  let busy = $state(false);

  onMount(() => {
    dialog?.showModal();
    void api.get<{ last: Last | null }>(`/vaults/${vault.id}/import`).then((r) => (last = r.last), () => {});
  });

  const plural = (n: number, one: string) => `${n.toLocaleString('en-GB')} ${one}${n === 1 ? '' : 's'}`;
  const what = (n: number, i: number) => notesAndImages(n, i).what;
  const words = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');

  function form(): FormData {
    const f = new FormData();
    if (source && 'zip' in source) f.append('zip', source.zip);
    else if (source) {
      for (const file of source.files) f.append('file', file);
      f.append('paths', JSON.stringify(source.paths));
    }
    return f;
  }

  async function look() {
    [busy, said, seen] = [true, '', null];
    try {
      seen = await api.upload<Preview>(`/vaults/${vault.id}/import?preview=true`, form());
    } catch (err) {
      said = words(err);
    } finally {
      busy = false;
    }
  }

  function pickZip(e: Event) {
    const file = (e.currentTarget as HTMLInputElement).files?.[0];
    if (!file) return;
    source = { zip: file };
    void look();
  }

  function pickFolder(e: Event) {
    const files = [...((e.currentTarget as HTMLInputElement).files ?? [])];
    if (!files.length) return;
    // Its paths below the folder picked: its own name isn't a folder in your notes.
    const paths = files.map((f) => f.webkitRelativePath.split('/').slice(1).join('/') || f.name);
    source = { files, paths, name: files[0].webkitRelativePath.split('/')[0] || 'the folder' };
    void look();
  }

  async function confirm() {
    if (!seen) return;
    [busy, said] = [true, ''];
    try {
      done = await api.upload<Done>(`/vaults/${vault.id}/import?plan=${seen.plan}`, form());
      if (done.commit) {
        last = { commit: done.commit, at: new Date().toISOString(), message: '', files: done.notes + done.images, undo: true, why: null };
        onchanged();
      }
      await tick();
      heading?.focus();
    } catch (err) {
      said = words(err);
      if (err instanceof HttpError && err.code === 'changed') seen = null; // looked at again before anything is imported
    } finally {
      busy = false;
    }
  }

  async function undo() {
    if (!last) return;
    [busy, said] = [true, ''];
    try {
      await api.post(`/vaults/${vault.id}/import/undo`, { commit: last.commit });
      [undone, last] = [true, null];
      onchanged();
      await tick();
      heading?.focus();
    } catch (err) {
      said = words(err);
    } finally {
      busy = false;
    }
  }

  function close() {
    dialog?.close();
    onclose();
  }
</script>

<dialog bind:this={dialog} class="flow" aria-modal="true" aria-labelledby="{uid}-h" oncancel={(e) => { e.preventDefault(); close(); }}>
  <header>
    <h2 id="{uid}-h">Import notes</h2>
    <button type="button" class="iconbtn" aria-label="Close" onclick={close}><Icon name="close" size={18} /></button>
  </header>

  {#if undone}
    <h3 tabindex="-1" bind:this={heading}>Import undone</h3>
    <p role="status">The notes it brought in are gone again. Everything else is as it was.</p>
    <div class="row end"><button type="button" class="btn primary" onclick={close}>Done</button></div>
  {:else if done}
    <h3 tabindex="-1" bind:this={heading}>{done.commit ? 'Imported' : 'Nothing to import'}</h3>
    <p role="status">{done.commit ? `${what(done.notes, done.images)} ${notesAndImages(done.notes, done.images).verb} in ${vault.name} now.` : 'Everything in it is in your notes already.'}</p>
    {#if done.curator}<p class="notice">The imported notes join the notes you had in {vault.name}: {done.pace === 'now' ? 'your curator works through them now, with the rest.'
      : done.pace === 'later' ? 'your curator works through them with the rest once it can run again: the Notes page says why it can’t now.'
      : done.pace ? `your curator works through them, ${done.pace} each evening.` : 'they stay as they are, unless you have your curator work through them on the Notes page.'}</p>{/if}
    {#if said}<p class="error" role="alert">{said}</p>{/if}
    <div class="row">
      {#if done.commit && last}<button type="button" class="btn quiet" disabled={busy} onclick={undo}>{busy ? 'Undoing…' : 'Undo import'}</button>{:else}<span></span>{/if}
      <button type="button" class="btn primary" onclick={close}>Done</button>
    </div>
  {:else}
    <p>Bring in Markdown notes from a zip{folders ? ' or a folder' : ''}, with their folders and the images in their Attachments folder.
      Nothing you have is replaced: a note whose name is taken comes in beside it, with a number.</p>
    <div class="pick">
      <label class="btn">Choose a zip<input type="file" accept=".zip,application/zip" onchange={pickZip} disabled={busy} /></label>
      {#if folders}<label class="btn">Choose a folder<input type="file" webkitdirectory onchange={pickFolder} disabled={busy} /></label>{/if}
    </div>
    {#if last?.undo && !seen}
      <p class="hint">Your last import{last.message ? `, ${last.message.replace(/^Import /, '')}` : ''}, {ago(last.at)}:
        <button type="button" class="link" disabled={busy} onclick={undo}>Undo import</button></p>
    {/if}
    {#if busy && !seen}<p role="status">Looking at {source && 'zip' in source ? source.zip.name : source?.name ?? 'it'}…</p>{/if}
    {#if said}<p class="error" role="alert">{said}</p>
      {#if !seen && !busy && source}<button type="button" class="btn quiet" onclick={look}>Look again</button>{/if}
    {/if}
    {#if seen}
      <section class="found" aria-label="What loam found">
        {#if seen.notes || seen.images}
          <p><strong>{what(seen.notes, seen.images)}</strong> will be imported, as one change you can undo.</p>
        {:else}
          <p><strong>Nothing new</strong> to import.</p>
        {/if}
        {#if seen.identical}<p>{plural(seen.identical, 'file')} you have already, identical: skipped.</p>{/if}
        {#if seen.taken_total}
          <details open={seen.taken_total <= 5}>
            <summary>{seen.taken_total === 1 ? 'A name is taken' : `${seen.taken_total.toLocaleString('en-GB')} names are taken`}: imported beside yours</summary>
            <ul>{#each seen.taken as t (t.path)}<li>{t.path} → {t.as}</li>{/each}</ul>
          </details>
        {/if}
        {#if seen.skipped_total}
          <details open={seen.skipped_total <= 5}>
            <summary>{plural(seen.skipped_total, 'file')} skipped</summary>
            <ul>{#each seen.skipped as s (s.path)}<li>{s.path}: {s.why}</li>{/each}</ul>
            {#if seen.skipped_total > seen.skipped.length}<p class="hint">And {(seen.skipped_total - seen.skipped.length).toLocaleString('en-GB')} more.</p>{/if}
          </details>
        {/if}
      </section>
      <div class="row">
        <button type="button" class="btn quiet" onclick={close}>Cancel</button>
        {#if seen.notes || seen.images}<button type="button" class="btn primary" disabled={busy} onclick={confirm}>{busy ? 'Importing…' : 'Import'}</button>{/if}
      </div>
    {/if}
  {/if}
</dialog>

<style>
  dialog.flow { width: min(100% - 2 * var(--s4), 600px); max-height: min(100% - 2 * var(--s4), 900px); overflow-y: auto; border: 0; border-radius: 10px;
    padding: var(--s5); background: var(--raised); color: var(--ink); box-shadow: var(--shadow); }
  dialog::backdrop { background: var(--scrim); }
  dialog > * + * { margin-top: var(--s4); }
  header { display: flex; align-items: flex-start; gap: var(--s3); }
  h2 { flex: 1; margin: 6px 0 0; font-size: var(--fs-lg); font-weight: var(--title-weight); }
  h3 { margin: 0; font-size: var(--fs-md); font-weight: 600; outline: none; }
  p { margin: 0; text-wrap: pretty; overflow-wrap: anywhere; }
  .iconbtn { width: 44px; height: 44px; margin: -6px -10px 0 0; display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--ink-2); cursor: pointer; }
  .iconbtn:hover { background: var(--hover); color: var(--ink); }
  .pick { display: flex; flex-wrap: wrap; gap: var(--s2); }
  .pick label { position: relative; }
  .pick input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
  .pick label:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
  .found { display: grid; gap: var(--s2); }
  details ul { margin: var(--s1) 0 0; padding-left: var(--s4); list-style: disc; font-size: var(--fs-sm); overflow-wrap: anywhere; }
  summary { cursor: pointer; }
  .hint { font-size: var(--fs-sm); color: var(--ink-3); }
  .error { color: var(--danger); font-size: var(--fs-sm); }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; font: inherit; cursor: pointer; }
  .notice { font-size: var(--fs-sm); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .row.end { justify-content: flex-end; }
  @media (max-width: 600px) {
    dialog.flow { width: 100%; max-width: none; height: 100%; max-height: none; margin: 0; border-radius: 0; padding: var(--s4); }
  }
</style>
