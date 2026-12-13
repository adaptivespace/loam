<script lang="ts">
  // An agent's Profile tab: who it is (name, description), what it runs on and its soul, all part of the page's draft
  // (AgentPage owns it); then, acting at once on the saved agent, its export to your Mac and Delete. Runs on (ADR 0071)
  // picks the provider first (GET /providers says which can't run it now, with a link to Providers), then the model from
  // that provider's list (AgentPage asks for it; typed for Claude's subscription), and only for ChatGPT the runtime.
  import { onMount } from 'svelte';
  import { api } from '../lib/api';
  import { CHIEF_OF_STAFF, isOpenAIModel, modelOptions, modelsPath, onChatGPT, pickRunsOn, RUNS_ON, runsOn, runtimeOptions, type Agent, type AgentForm } from '../lib/agents';
  import { agentStore } from '../lib/agentstore.svelte';
  import { renderMarkdown } from '../lib/markdown';
  import { runsOnNotice, STATE_LABEL, TONE, type Provider, type Providers } from '../lib/providers';
  import AgentExport from './AgentExport.svelte';
  import Icon from './Icon.svelte';

  let { form = $bindable(), item, offered, offeredError, busy, exportBlocked, dirty, onRetry, onDelete }: {
    form: AgentForm; item: Agent | null; offered: string[] | null; offeredError: string; busy: string; exportBlocked: string; dirty: boolean;
    onRetry: () => void; onDelete: () => void;
  } = $props();
  let preview = $state(false);
  let confirming = $state(false);
  const html = $derived(preview ? renderMarkdown(form.soul) : '');
  // ChatGPT's runtimes: Codex only when the runner has it
  const runtimes = $derived(runtimeOptions(agentStore.runtimes, item?.runtime ?? null).filter(([r]) => onChatGPT(r)));
  let cards = $state<Provider[]>([]); // GET /providers: which can't run an agent now; none when loam couldn't say
  onMount(() => void api.get<Providers>('/providers').then((r) => (cards = r.providers), () => {}));
  const kind = $derived(runsOn(form));
  const listed = $derived(modelsPath(form) !== null);
  const card = $derived(cards.find((p) => p.kind === kind));
  const stopped = (p?: Provider) => !!p && ['not_connected', 'needs_sign_in', 'expired', 'failing', 'unreadable'].includes(p.state);
  const said = $derived(runsOnNotice(card, form.name.trim() || 'this agent'));

  function pick(to: string) {
    const next = pickRunsOn(to, form.runtime);
    const across = kind === 'openrouter' || to === 'openrouter'; // OpenRouter's ids are no other provider's
    [form.provider, form.runtime] = [next.provider, next.runtime];
    if (across || (!onChatGPT(next.runtime) && isOpenAIModel(form.model))) form.model = ''; // Claude Code's default, or the list's first
  }
  const HINT: Record<string, string> = { anthropic: 'What Anthropic lists for this key now, newest first.',
    openrouter: 'From OpenRouter’s list now: only models that can use tools, which agents need to reach loam.' };
</script>

<div class="group">
  <label class="field"><span>Name</span><input class="input" bind:value={form.name} placeholder="assistant" maxlength="40" required aria-label="Name" autocomplete="off" />
    <span class="hint">Shown as the author of everything it writes.</span></label>
  <label class="field"><span>Description</span><input class="input wide" bind:value={form.description} maxlength="200" placeholder="Plans my week" aria-label="Description" /></label>
  <div class="pair">
    <label class="field"><span>Runs on</span>
      <select class="input" value={kind} onchange={(e) => pick(e.currentTarget.value)} aria-label="Runs on">
        {#each RUNS_ON as o (o.kind)}{@const p = cards.find((c) => c.kind === o.kind)}<option value={o.kind}>{o.label}{stopped(p) ? ` (${STATE_LABEL[p!.state].toLowerCase()})` : ''}</option>{/each}
      </select>
    </label>
    <label class="field"><span>Model</span>
      {#if listed && offered}
        <select class="input mono" bind:value={form.model} aria-label="Model">{#each modelOptions(offered, form.model, form.provider ? '' : ' (default)') as o (o.value)}<option value={o.value}>{o.label}</option>{/each}</select>
        <span class="hint">{HINT[form.provider] ?? (form.runtime === 'opencode' ? 'What your ChatGPT plan offers now that OpenCode can run, its default first.'
          : 'What your ChatGPT plan offers in Codex now, its default first.')}</span>
      {:else}
        <input class="input mono" bind:value={form.model} maxlength="80" placeholder={!listed ? 'claude-opus-5-5' : offeredError ? ({ anthropic: 'claude-…', openrouter: 'vendor/model' }[form.provider] ?? 'gpt-…') : 'Asking…'} aria-label="Model" autocomplete="off" spellcheck="false" />
        {#if listed && offeredError}
          <span class="hint">{offeredError} <button type="button" class="link" onclick={onRetry}>Try again</button></span>
        {:else if !listed}
          <span class="hint">Empty: Claude Code’s default. loam doesn’t ask Anthropic with your Claude token, so it has no list to offer.</span>
        {/if}
      {/if}
    </label>
  </div>
  {#if kind === 'chatgpt'}
    <label class="field"><span>Runtime</span>
      <select class="input" bind:value={form.runtime} aria-label="Runtime">{#each runtimes as [value, label] (value)}<option {value}>{label}</option>{/each}</select>
      <span class="hint">Both run on your ChatGPT subscription. OpenCode has a Read tool Codex lacks, so an agent that only reads files needs OpenCode.</span>
    </label>
  {/if}
  <p class="hint">{RUNS_ON.find((o) => o.kind === kind)?.reach}</p>
  {#if said}<p class="notice {card && TONE[card.state] === 'failed' ? 'danger' : 'warn'}" role="status">{said} <a href="#/settings/providers">Settings → Agents → Providers</a>.</p>{/if}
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
  p.hint { margin: 0; text-wrap: pretty; }
  .notice { margin: 0; }
  .notice a { color: inherit; font-weight: 600; text-underline-offset: 2px; }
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
