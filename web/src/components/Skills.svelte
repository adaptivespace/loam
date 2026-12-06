<script lang="ts">
  // Settings → Skills (ADR 0022): your skill library. Import a skill as a .zip or a folder: the preview shows what
  // loam refuses (Save stays off), what it warns about and the files that change, and Save stores it as the skill's
  // next version, if the skill hasn't moved since the preview (409 skill_changed). Each row opens the skill's page.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { fileSize } from '../lib/format';
  import { changeCounts, copied, firstLine, folderForm, type Preview, type Skill } from '../lib/skills';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import SkillChanges from './SkillChanges.svelte';

  let skills = $state<Skill[] | null>(null);
  // what was picked, as its bytes were then (lib/skills copied), sent again on Save (the server keeps nothing between
  // the two), and what the browser left out
  let upload = $state<{ form: FormData; left: string[] } | null>(null);
  let preview = $state<Preview | null>(null);
  let busy = $state(false);
  let moved = $state(''); // a 409's message: the skill has a newer version than the preview showed
  let zipInput = $state<HTMLInputElement>();
  let folderInput = $state<HTMLInputElement>();
  const folders = 'webkitdirectory' in HTMLInputElement.prototype;
  const ignored = $derived([...new Set([...(upload?.left ?? []), ...(preview?.ignored ?? [])])]);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const load = () => api.get<{ skills: Skill[] }>('/skills').then((r) => (skills = r.skills)).catch(fail);
  onMount(() => void load());

  async function picked(e: Event & { currentTarget: HTMLInputElement }, folder: boolean) {
    const files = [...(e.currentTarget.files ?? [])];
    e.currentTarget.value = ''; // the same file or folder can be picked again
    if (!files.length) return;
    [preview, upload, moved, busy] = [null, null, '', true];
    try {
      if (folder) upload = await folderForm(files);
      else {
        const form = new FormData();
        form.append('zip', await copied(files[0]));
        upload = { form, left: [] };
      }
    } catch (err) {
      busy = false;
      toast(err instanceof Error && !(err instanceof DOMException) ? err.message : 'Couldn’t read what you picked', { tone: 'error' });
      return;
    }
    void look();
  }

  async function look() {
    busy = true;
    moved = '';
    try {
      preview = await api.upload<Preview>('/skills?preview=true', upload!.form);
    } catch (err) {
      [preview, upload] = [null, null];
      fail(err);
    } finally {
      busy = false;
    }
  }

  async function save() {
    busy = true;
    try {
      const saved = await api.upload<Skill>(`/skills?base_version=${preview!.base_version}`, upload!.form);
      toast(`Saved ${saved.name} v${saved.version}`);
      [preview, upload] = [null, null];
      await load();
    } catch (err) {
      if (err instanceof HttpError && err.code === 'skill_changed') moved = err.message;
      else fail(err);
    } finally {
      busy = false;
    }
  }

  const what = (p: Preview) => ({ new: 'A new skill, saved as v1', changed: `v${p.base_version} → v${p.version}`, unchanged: `Unchanged: the same as v${p.base_version}, nothing to save`,
    refused: 'Refused: it can’t be saved' })[p.status];
</script>

<section aria-labelledby="skills-h">
  <SettingsHead id="skills-h" title="Skills" lead="Instructions, references and scripts your agents can load when a task calls for them. Read a skill before you import it: an agent follows what it says.">
    <button class="btn" onclick={() => zipInput?.click()} disabled={busy}><Icon name="plus" size={15} />Import .zip</button>
    {#if folders}<button class="btn" onclick={() => folderInput?.click()} disabled={busy}>Import folder</button>{/if}
  </SettingsHead>
  <input class="sr-only" type="file" accept=".zip,application/zip" tabindex="-1" aria-label="A skill as a .zip" bind:this={zipInput} onchange={(e) => picked(e, false)} />
  {#if folders}<input class="sr-only" type="file" webkitdirectory tabindex="-1" aria-label="A skill’s folder" bind:this={folderInput} onchange={(e) => picked(e, true)} />{/if}

  {#if busy && !preview}<p class="muted">Checking…</p>{/if}
  {#if preview}
    <section class="preview" aria-labelledby="preview-h">
      <h2 id="preview-h">{preview.name ?? 'This upload'}</h2>
      <p class="what">{what(preview)}{preview.status === 'refused' ? '' : ` · ${preview.file_count} files · ${fileSize(preview.size)}`}{#if preview.has_scripts && preview.status !== 'refused'}{' '}<span class="pill">Scripts</span>{/if}</p>
      {#if preview.description}<p class="desc">{firstLine(preview.description)}</p>{/if}
      {#if moved}<p class="notice warn" role="alert">{moved} <button class="link" onclick={look} disabled={busy}>Preview again</button></p>{/if}
      {#if preview.refused.length}
        <div class="notice danger" role="group" aria-labelledby="refused-h">
          <h3 id="refused-h">Refused</h3>
          <ul>{#each preview.refused as r, i (i)}<li>{r}</li>{/each}</ul>
        </div>
      {/if}
      {#if preview.warnings.length}
        <div class="notice warn" role="group" aria-labelledby="warnings-h">
          <h3 id="warnings-h">Warnings</h3>
          <ul>{#each preview.warnings as w, i (i)}<li>{w}</li>{/each}</ul>
        </div>
      {/if}
      {#if ignored.length}<p class="hint">Left out: {ignored.join(', ')}</p>{/if}
      {#if preview.diff.length}
        <h3>Files <span class="muted">· {changeCounts(preview.diff)}</span></h3>
        <SkillChanges diff={preview.diff} label="Files that change" />
      {/if}
      <div class="actions">
        <button class="btn primary" onclick={save} disabled={busy || !!moved || preview.status === 'refused' || preview.status === 'unchanged'}>Save</button>
        <button class="btn quiet" onclick={() => ([preview, upload, moved] = [null, null, ''])}>Cancel</button>
      </div>
    </section>
  {/if}

  {#if skills === null}
    <p class="muted">Loading…</p>
  {:else if !skills.length}
    <p class="empty">No skills yet. Import one as a .zip, or as a folder with a SKILL.md at its top.</p>
  {:else}
    <ul class="list" aria-label="Skills">
      {#each skills as s (s.id)}
        <li>
          <a class="row" href="#/settings/skills/{s.id}">
            <span class="name">{s.name}<span class="pill">v{s.version}</span>{#if s.has_scripts}<span class="pill">Scripts</span>{/if}</span>
            <span class="desc">{firstLine(s.description)}</span>
            <span class="size">{fileSize(s.size)}{#if s.used_by?.length} · used by {s.used_by.length}{/if}</span>
            <Icon name="caret" size={16} />
          </a>
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  .preview { display: grid; gap: var(--s3); margin: 0 0 var(--s6); padding: var(--s4); border: 1px solid var(--line-strong); border-radius: var(--radius); }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; overflow-wrap: anywhere; }
  h3 { font-size: var(--fs-sm); font-weight: 600; margin: 0; }
  .what { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); }
  .preview .desc { margin: 0; color: var(--ink-2); }
  .notice { display: grid; gap: var(--s1); overflow-wrap: anywhere; }
  .notice ul { margin: 0; padding-left: 1.2em; }
  .hint { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); overflow-wrap: anywhere; }
  .link { border: 0; background: none; padding: 0; color: inherit; font-weight: 600; text-decoration: underline; text-underline-offset: 2px; }
  .actions { display: flex; gap: var(--s2); flex-wrap: wrap; }
  .list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .row { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; grid-template-areas: 'name size caret' 'desc desc caret'; column-gap: var(--s3); align-items: center; min-height: 56px; padding: var(--s2) var(--s2); border-bottom: 1px solid var(--line); color: var(--ink); text-decoration: none; }
  .row:hover { background: var(--hover); }
  .row > :global(:last-child) { grid-area: caret; color: var(--ink-3); }
  .name { grid-area: name; font-weight: 600; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); overflow-wrap: anywhere; min-width: 0; }
  .pill { font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; }
  .row .desc { grid-area: desc; font-size: var(--fs-xs); color: var(--ink-3); overflow-wrap: anywhere; }
  .size { grid-area: size; font-size: var(--fs-sm); color: var(--ink-2); text-align: right; }
  .empty { margin: 0; padding: var(--s3) 0; border-top: 1px solid var(--line); color: var(--ink-3); }
  @media (max-width: 480px) {
    .preview { padding: var(--s3); }
    .row { grid-template-areas: 'name name caret' 'desc desc caret' 'size size caret'; }
    .size { text-align: left; font-size: var(--fs-xs); }
  }
</style>
