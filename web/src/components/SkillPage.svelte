<script lang="ts">
  // A skill's page (ADR 0022): its latest version's files, read-only (Markdown rendered through renderMarkdown,
  // or its Source; other text as it is, invisible characters shown; a binary file by its size), its versions with each
  // one's changes from the one before, and Delete, which shows the server's reason when it refuses (an agent still
  // uses the skill).
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago, fileSize } from '../lib/format';
  import { renderMarkdown } from '../lib/markdown';
  import { changeCounts, endings, frontmatter, skillLink, type Change, type FileText, type SkillDetail } from '../lib/skills';
  import { toast } from '../lib/toasts.svelte';
  import Icon from './Icon.svelte';
  import SettingsHead from './SettingsHead.svelte';
  import SkillChanges from './SkillChanges.svelte';
  import VisibleText from './VisibleText.svelte';

  let { id }: { id: number } = $props();
  let skill = $state<SkillDetail | null>(null);
  let path = $state('SKILL.md');
  let file = $state<FileText | null>(null);
  let failed = $state(''); // why the file didn't load, shown in its place
  let source = $state(false); // Markdown as its text: rendering hides comments and `[//]: #` lines an agent reads
  let rendered = $state<HTMLElement>();
  let changes = $state<Record<number, Change[]>>({});
  let open = $state<number | null>(null);
  let confirming = $state(false);
  let refusal = $state('');
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });
  const md = $derived(file?.text != null && /\.md$/i.test(file.path) ? frontmatter(file.text) : null);
  const eol = $derived(endings(file?.text ?? undefined)); // said once, not as a \r on every line

  // A relative link opens the skill's file it names, here; one naming none, or an anchor, does nothing: either would
  // leave the app. A URL with a scheme is left to renderMarkdown's rules.
  $effect(() => {
    if (!rendered || !file || !skill) return;
    const paths = skill.files.map((f) => f.path);
    for (const a of rendered.querySelectorAll('a[href]')) {
      const to = skillLink(file.path, a.getAttribute('href')!, paths);
      if (to === undefined) continue;
      if (to === null) a.removeAttribute('href');
      else {
        a.setAttribute('href', `#/settings/skills/${id}`);
        a.addEventListener('click', (e) => (e.preventDefault(), void show(to)));
      }
    }
  });

  onMount(() => void api.get<SkillDetail>(`/skills/${id}`).then((s) => {
    skill = s;
    void show(s.files.some((f) => f.path === 'SKILL.md') ? 'SKILL.md' : s.files[0].path);
  }).catch((err) => {
    fail(err);
    location.hash = '#/settings/skills';
  }));

  async function show(to: string) {
    [path, file, failed] = [to, null, ''];
    try {
      const got = await api.get<FileText>(`/skills/${id}/versions/${skill!.version}/files/${to.split('/').map(encodeURIComponent).join('/')}`);
      if (path === to) file = got;
    } catch (err) {
      if (path === to) failed = err instanceof HttpError ? err.message : 'Something went wrong';
    }
  }

  async function toggle(version: number) {
    open = open === version ? null : version;
    if (open !== null && !changes[version]) {
      try {
        changes[version] = (await api.get<{ diff: Change[] }>(`/skills/${id}/versions/${version}/diff`)).diff;
      } catch (err) {
        if (open === version) open = null;
        fail(err);
      }
    }
  }

  async function remove() {
    confirming = false;
    try {
      await api.del(`/skills/${id}`);
      toast(`Deleted ${skill!.name}`);
      location.hash = '#/settings/skills';
    } catch (err) {
      refusal = err instanceof HttpError ? err.message : 'Something went wrong';
    }
  }
</script>

{#snippet meta()}{#if skill}<span class="pill">v{skill.version}</span>{#if skill.has_scripts}<span class="pill">Scripts</span>{/if}{/if}{/snippet}
<SettingsHead title={skill?.name ?? 'Skill'} parent={{ href: '#/settings/skills', label: 'Skills' }} lead={skill?.description} {meta} />

{#if !skill}
  <p class="muted">Loading…</p>
{:else}
  <p class="stats">{skill.file_count} files · {fileSize(skill.size)} · saved {ago(skill.updated_at)}{#if skill.used_by?.length} · used by {skill.used_by.length}{/if}</p>
  {#if skill.warnings.length}
    <div class="notice warn" role="group" aria-labelledby="warnings-h">
      <h3 id="warnings-h">Warnings</h3>
      <ul>{#each skill.warnings as w, i (i)}<li>{w}</li>{/each}</ul>
    </div>
  {/if}

  <section class="group" aria-labelledby="files-h">
    <h2 id="files-h">Files</h2>
    <ul class="files" aria-label="Files">
      {#each skill.files as f (f.path)}
        <li><button class:on={f.path === path} aria-current={f.path === path ? 'true' : undefined} onclick={() => show(f.path)}>
          <span class="path">{f.path}</span><span class="size">{fileSize(f.size)}</span></button></li>
      {/each}
    </ul>
    <select class="input pick" aria-label="File" value={path} onchange={(e) => show(e.currentTarget.value)}>
      {#each skill.files as f (f.path)}<option value={f.path}>{f.path} · {fileSize(f.size)}</option>{/each}
    </select>
    <div class="file" aria-label={path} role="region">
      {#if eol === 'CRLF' || eol === 'mixed'}<p class="eol">{eol === 'CRLF' ? 'CRLF line endings' : 'Mixed line endings: LF and CRLF'}</p>{/if}
      {#if failed}<p class="notice danger" role="alert">{failed} <button class="link" onclick={() => show(path)}>Try again</button></p>
      {:else if !file}<p class="muted">Loading…</p>
      {:else if file.binary}<p class="muted">binary, {file.size} bytes</p>
      {:else if md}
        <button class="link source" aria-pressed={source} onclick={() => (source = !source)}>Source</button>
        {#if source}<pre class="text"><VisibleText text={file.text ?? ''} /></pre>
        {:else}
          {#if md.front}<pre class="text front"><VisibleText text={md.front} /></pre>{/if}
          <div class="md" bind:this={rendered}>{@html renderMarkdown(md.body)}</div>
        {/if}
      {:else}<pre class="text"><VisibleText text={file.text ?? ''} /></pre>{/if}
    </div>
  </section>

  <section class="group" aria-labelledby="versions-h">
    <h2 id="versions-h">Versions</h2>
    <ul class="versions">
      {#each skill.versions as v (v.version)}
        <li>
          <div class="version">
            <span><b>v{v.version}</b> · {ago(v.created_at)} · {v.file_count} files · {fileSize(v.size)}</span>
            <button class="link" aria-expanded={open === v.version} onclick={() => toggle(v.version)}>{open === v.version ? 'Hide changes' : 'Changes'}</button>
          </div>
          {#if open === v.version}
            {#if !changes[v.version]}<p class="muted">Loading…</p>
            {:else}
              <p class="what">{v.version === 1 ? 'Its first version' : `From v${v.version - 1}`}: {changeCounts(changes[v.version])}</p>
              <SkillChanges diff={changes[v.version]} label="Changes in v{v.version}" />
            {/if}
          {/if}
        </li>
      {/each}
    </ul>
  </section>

  <section class="danger-zone">
    {#if refusal}<p class="notice danger" role="alert">{refusal}</p>{/if}
    {#if confirming}
      <span role="alert">Delete {skill.name} and all its versions? It can’t be undone.</span>
      <!-- svelte-ignore a11y_autofocus -->
      <button class="btn quiet" autofocus onclick={() => (confirming = false)}>Cancel</button>
      <button class="btn danger" onclick={remove}>Delete {skill.name}</button>
    {:else}
      <button class="btn quiet danger" onclick={() => ([confirming, refusal] = [true, ''])}><Icon name="trash" size={15} />Delete skill</button>
    {/if}
  </section>
{/if}

<style>
  .stats { margin: calc(-1 * var(--s4)) 0 var(--s5); font-size: var(--fs-sm); color: var(--ink-3); }
  .group { display: grid; gap: var(--s3); margin: 0 0 var(--s7); min-width: 0; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  h3 { font-size: var(--fs-sm); font-weight: 600; margin: 0; }
  .notice { display: grid; gap: var(--s1); margin-bottom: var(--s5); overflow-wrap: anywhere; }
  .notice ul { margin: 0; padding-left: 1.2em; }
  .pill { font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); padding: 0 6px; border: 1px solid var(--line-strong); border-radius: 9px; }
  .files { list-style: none; margin: 0; padding: 0; max-height: 240px; overflow: auto; border-top: 1px solid var(--line); }
  .files button { width: 100%; display: flex; align-items: center; gap: var(--s2); min-height: 32px; padding: 0 var(--s2); border: 0; border-bottom: 1px solid var(--line); background: none; text-align: left; font-size: var(--fs-sm); }
  .files button:hover { background: var(--hover); }
  .files button.on { background: var(--hover); font-weight: 600; }
  .path { flex: 1; min-width: 0; font-family: var(--mono); overflow-wrap: anywhere; }
  .size { flex: none; font-size: var(--fs-xs); color: var(--ink-3); }
  .pick { display: none; width: 100%; min-width: 0; }
  .file { min-width: 0; padding: var(--s3); border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); }
  .file > p { margin: 0; }
  .file > .eol { margin-bottom: var(--s2); font-size: var(--fs-xs); color: var(--ink-3); }
  .source { float: right; margin: 0 0 var(--s2) var(--s3); }
  .source[aria-pressed='true'] { font-weight: 600; }
  .text { margin: 0; overflow: auto; max-height: 640px; font: var(--fs-xs) / 1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
  .front { padding-bottom: var(--s2); margin-bottom: var(--s3); border-bottom: 1px solid var(--line); color: var(--ink-3); }
  .md { line-height: 1.6; overflow-wrap: anywhere; }
  .md :global(:first-child) { margin-top: 0; }
  .md :global(:last-child) { margin-bottom: 0; }
  .md :global(h1), .md :global(h2) { font-size: var(--fs-lg); }
  .md :global(a) { color: var(--accent); }
  .md :global(code) { font: 0.92em var(--mono); background: var(--hover); padding: 1px 4px; border-radius: 3px; }
  .md :global(pre) { overflow-x: auto; padding: var(--s2); background: var(--hover); border-radius: var(--radius); }
  .md :global(pre code) { padding: 0; background: none; }
  .md :global(ul), .md :global(ol) { padding-left: 1.3em; }
  .md :global(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; }
  .md :global(th), .md :global(td) { padding: var(--s1) var(--s2); border: 1px solid var(--line); }
  .versions { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--line); }
  .versions > li { display: grid; gap: var(--s2); padding: var(--s2) 0; border-bottom: 1px solid var(--line); font-size: var(--fs-sm); }
  .version { display: flex; align-items: center; gap: var(--s2) var(--s3); flex-wrap: wrap; min-height: 28px; }
  .version > span { flex: 1; min-width: 0; color: var(--ink-2); }
  .what { margin: 0; font-size: var(--fs-xs); font-weight: 600; color: var(--ink-3); }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: var(--fs-xs); }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  .danger-zone > span, .danger-zone > .notice { flex-basis: 100%; margin: 0; }
  @media (max-width: 480px) {
    .files { display: none; }
    .pick { display: block; }
  }
</style>
