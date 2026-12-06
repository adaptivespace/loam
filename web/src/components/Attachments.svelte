<script lang="ts">
  import { api } from '../lib/api';
  import { connection } from '../lib/connection.svelte';
  import { fileSize } from '../lib/format';
  import { store } from '../lib/store.svelte';
  import { toast } from '../lib/toasts.svelte';

  // A goal's files: attach with the button or by dropping files on the section, download, delete after a
  // confirmation. loam always sends a download as a file to save, never to show, so an HTML or SVG file can't run.
  type Attachment = { id: string; name: string; size: number; media_type: string; uploader: string; created_at: string };
  const MAX_FILE = 25 * 1024 * 1024; // loam's limit (loam/attachments.py); it answers 413 past it anyway
  let { goalId }: { goalId: string } = $props();
  let files = $state<Attachment[] | null>(null);
  let uploading = $state(0);
  let dragging = $state(false);
  let confirming = $state<string | null>(null);
  let picker: HTMLInputElement | undefined = $state();

  const path = (id: string) => `/goals/${encodeURIComponent(id)}/attachments`;
  const count = () => { if (store.goals[goalId] && files) store.goals[goalId].attachment_count = files.length; };

  $effect(() => {
    const id = goalId;
    files = null;
    confirming = null;
    api.get<{ attachments: Attachment[] }>(path(id)).then(
      (r) => id === goalId && (files = r.attachments),
      () => toast('Couldn’t load the attachments', { tone: 'error' }),
    );
  });

  async function attach(list: FileList | null) {
    for (const file of Array.from(list ?? [])) {
      if (file.size > MAX_FILE) {
        toast(`${file.name} is over 25 MB; loam takes files up to 25 MB`, { tone: 'error' });
        continue;
      }
      const id = goalId;
      const form = new FormData();
      form.append('file', file);
      uploading++;
      try {
        const saved = await api.upload<Attachment>(path(id), form);
        if (id === goalId && files) {
          files = [...files, saved];
          count();
        }
      } catch (err) {
        toast(`Couldn’t attach ${file.name}: ${(err as Error).message}`, { tone: 'error' });
      } finally {
        uploading--;
      }
    }
    if (picker) picker.value = '';
  }

  async function remove(a: Attachment) {
    confirming = null;
    files = files!.filter((x) => x.id !== a.id);
    count();
    try {
      await api.del(`/attachments/${a.id}`);
      toast(`Deleted ${a.name}`);
    } catch (err) {
      files = [...files!, a].sort((x, y) => (x.created_at < y.created_at ? -1 : 1));
      count();
      toast(`Couldn’t delete ${a.name}: ${(err as Error).message}`, { tone: 'error' });
    }
  }

  // Offline a dropped file goes nowhere: the drop is refused, as the buttons are disabled.
  const withFiles = (e: DragEvent) => connection.online && !!e.dataTransfer?.types.includes('Files');
</script>

<section class="files" class:dragging aria-label="Attachments"
  ondragover={(e) => { if (withFiles(e)) { e.preventDefault(); dragging = true; } }}
  ondragleave={(e) => { if (!(e.currentTarget as Node).contains(e.relatedTarget as Node | null)) dragging = false; }}
  ondrop={(e) => { if (withFiles(e)) { e.preventDefault(); dragging = false; void attach(e.dataTransfer!.files); } }}>
  <h3 class="label">Attachments{#if files?.length}<span class="count">&nbsp;· {files.length}</span>{/if}</h3>
  {#if files === null}
    <p class="muted">Loading…</p>
  {:else}
    {#each files as a (a.id)}
      <div class="file">
        <a class="name" href={`/ui/api/attachments/${a.id}`} download={a.name} title="Download {a.name}">{a.name}</a>
        <span class="size">{fileSize(a.size)}</span>
        {#if confirming === a.id}
          <span class="ask">Delete it?</span>
          <button class="btn quiet" onclick={() => (confirming = null)}>Cancel</button>
          <button class="btn quiet danger" onclick={() => remove(a)}>Delete</button>
        {:else}
          <button class="tool" aria-label="Delete {a.name}" onclick={() => (confirming = a.id)}>Delete</button>
        {/if}
      </div>
    {/each}
    <div class="add">
      <input type="file" multiple hidden bind:this={picker} aria-label="Files to attach" onchange={() => attach(picker!.files)} />
      <button class="btn quiet" disabled={uploading > 0} onclick={() => picker?.click()}>{uploading ? 'Uploading…' : 'Attach files'}</button>
      <span class="muted">or drop them here · up to 25 MB each</span>
    </div>
  {/if}
</section>

<style>
  .files { display: flex; flex-direction: column; gap: var(--s2); border-radius: var(--radius); }
  .files.dragging { outline: 2px dashed var(--accent); outline-offset: 4px; }
  h3 { margin: 0; }
  .count { color: var(--ink-3); font-weight: 400; }
  .file { display: flex; align-items: baseline; gap: var(--s2); font-size: var(--fs-sm); }
  .name { color: var(--accent); overflow-wrap: anywhere; }
  .size { color: var(--ink-3); font-size: var(--fs-xs); white-space: nowrap; }
  .ask { margin-left: auto; color: var(--ink-2); font-size: var(--fs-xs); }
  .tool { margin-left: auto; border: 0; background: none; color: var(--ink-3); font-size: var(--fs-xs); padding: 1px 4px; border-radius: 4px; opacity: 0; }
  .file:hover .tool, .tool:focus-visible { opacity: 1; }
  .tool:hover { background: var(--hover); color: var(--ink); }
  .add { display: flex; align-items: baseline; gap: var(--s2); font-size: var(--fs-xs); }
</style>
