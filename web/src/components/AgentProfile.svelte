<script lang="ts">
  // An agent's Profile tab: who it is (name, description), what runs it (runtime, model) and its soul, all part
  // of the page's draft (AgentPage owns it); then, acting at once on the saved agent, its export to your Mac and Delete.
  import { CHIEF_OF_STAFF, modelOptions, onChatGPT, runtimeOptions, type Agent, type AgentForm } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { renderMarkdown } from '../lib/markdown';
  import AgentExport from './AgentExport.svelte';
  import Icon from './Icon.svelte';

  let { form = $bindable(), item, offered, offeredError, busy, exportBlocked, dirty, onRetry, onDelete }: {
    form: AgentForm; item: Agent | null; offered: string[] | null; offeredError: string; busy: string; exportBlocked: string; dirty: boolean;
    onRetry: () => void; onDelete: () => void;
  } = $props();
  let preview = $state(false);
  let confirming = $state(false);
  const html = $derived(preview ? renderMarkdown(form.soul) : '');
  const runtimes = $derived(runtimeOptions(agentStore.runtimes, item?.runtime ?? null)); // Codex only when the runner has it
</script>

<div class="group">
  <label class="field"><span>Name</span><input class="input" bind:value={form.name} placeholder="assistant" maxlength="40" required aria-label="Name" autocomplete="off" />
    <span class="hint">Shown as the author of everything it writes.</span></label>
  <label class="field"><span>Description</span><input class="input wide" bind:value={form.description} maxlength="200" placeholder="Plans my week" aria-label="Description" /></label>
  <div class="pair">
    <label class="field"><span>Runtime</span>
      <select class="input" bind:value={form.runtime} aria-label="Runtime">{#each runtimes as [value, label] (value)}<option {value}>{label}</option>{/each}</select>
    </label>
    <label class="field"><span>Model</span>
      {#if onChatGPT(form.runtime) && offered}
        <select class="input mono" bind:value={form.model} aria-label="Model">{#each modelOptions(offered, form.model) as o (o.value)}<option value={o.value}>{o.label}</option>{/each}</select>
        <span class="hint">{form.runtime === 'opencode' ? 'What your ChatGPT plan offers now that OpenCode can run, its default first.'
          : 'What your ChatGPT plan offers in Codex now, its default first.'}</span>
      {:else}
        <input class="input mono" bind:value={form.model} maxlength="80" placeholder={form.runtime === 'claude-code' ? 'claude-opus-5-5' : offeredError ? 'gpt-…' : 'Asking ChatGPT…'} aria-label="Model" autocomplete="off" spellcheck="false" />
        {#if onChatGPT(form.runtime) && offeredError}
          <span class="hint">{offeredError} <button type="button" class="link" onclick={onRetry}>Try again</button></span>
        {/if}
      {/if}
    </label>
  </div>
  <details class="how">
    <summary>How this works</summary>
    <p>Every save is a new version, a rename too. A rename shows on everything it wrote at once; an @{item?.name ?? 'name'} already written inside a comment stays as written.</p>
  </details>
</div>

<div class="group">
  <div class="field">
    <span class="soul-head"><span>Soul</span>
      <span class="seg" role="radiogroup" aria-label="Soul view">
        <button type="button" role="radio" aria-checked={!preview} class:on={!preview} onclick={() => (preview = false)}>Write</button>
        <button type="button" role="radio" aria-checked={preview} class:on={preview} onclick={() => (preview = true)}>Preview</button>
      </span>
    </span>
    {#if preview}
      <div class="md">{#if form.soul.trim()}{@html html}{:else}<span class="muted">Nothing yet.</span>{/if}</div>
    {:else}
      <textarea class="soul" bind:value={form.soul} aria-label="Soul" spellcheck="false" placeholder={'---\nname: assistant\ndescription: Plans my week\n---\nYou are the assistant…'}></textarea>
    {/if}
    <span class="hint">Its instructions, in Markdown with the frontmatter of ~/.claude/agents/*.md, so an existing agent can be pasted in.
      {CHIEF_OF_STAFF} in it becomes your chief of staff’s name when it runs (Settings → Agents).</span>
  </div>
</div>

{#if item}
  {#key item.id}<AgentExport agentId={item.id} blocked={exportBlocked} {dirty} />{/key}
  <div class="danger-zone">
    {#if confirming}
      <span>Delete {item.name} for good? Its tokens and any run in progress stop now. What it wrote stays, shown as “{item.name} (deleted)”, and so does its run log. The name is free for a new agent, which starts with nothing of {item.name}’s.</span>
      <button type="button" class="btn quiet" onclick={() => (confirming = false)}>Cancel</button>
      <button type="button" class="btn danger" onclick={onDelete} disabled={!!busy}>Delete {item.name}</button>
    {:else}
      <button type="button" class="btn quiet danger" onclick={() => (confirming = true)}><Icon name="trash" size={15} />Delete agent</button>
    {/if}
  </div>
{/if}

<style>
  .group { display: grid; gap: var(--s4); margin-bottom: var(--s6); }
  .field { display: grid; gap: 6px; align-content: start; min-width: 0; }
  .field > span:first-child, .soul-head > span:first-child { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .hint { font-size: var(--fs-xs); color: var(--ink-3); }
  .input { width: 100%; max-width: 420px; min-width: 0; }
  .input.wide { max-width: none; }
  .mono { font-family: var(--mono); }
  .pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4); }
  .pair .input { max-width: none; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); text-decoration: underline; text-underline-offset: 2px; font-size: inherit; }
  .soul-head { display: flex; align-items: center; justify-content: space-between; }
  .soul { min-height: 320px; resize: vertical; border: 1px solid var(--line-strong); border-radius: var(--radius); padding: var(--s3); background: var(--surface); color: var(--ink); outline: none; font: var(--fs-sm) / 1.55 var(--mono); }
  .soul:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
  .md { min-height: 320px; padding: var(--s3); border: 1px solid var(--line); border-radius: var(--radius); line-height: 1.6; overflow-wrap: anywhere; }
  .md :global(:first-child) { margin-top: 0; }
  .md :global(:last-child) { margin-bottom: 0; }
  .md :global(a) { color: var(--accent); }
  .md :global(code) { font: 0.92em var(--mono); background: var(--hover); padding: 1px 4px; border-radius: 3px; }
  .md :global(ul), .md :global(ol) { padding-left: 1.3em; }
  .seg { display: inline-grid; grid-template-columns: repeat(2, minmax(72px, 1fr)); gap: 2px; padding: 2px; background: var(--hover); border-radius: 8px; }
  .seg button { border: 0; background: none; height: 28px; border-radius: 6px; font-size: var(--fs-xs); color: var(--ink-2); }
  .seg button.on { background: var(--raised); color: var(--ink); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 0.12); }
  .danger-zone { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; padding-top: var(--s4); border-top: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink-2); }
  @media (max-width: 480px) { .pair { grid-template-columns: minmax(0, 1fr); } }
</style>
