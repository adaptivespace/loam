<script lang="ts">
  // A hook set to Hand to an agent, its settings on the hook's page and on Add: its level (what its calls count
  // as, ADR 0066), the agent, only one cleared for that level (loam/integrations/webhook.py checks it again), what that
  // agent can do (RightsSummary, as on its own page) with loam's recommendation, a narrow worker of its own rather than a
  // chief of staff who sees everything, which it never enforces; your instruction, the task's title; and the run caps.
  // A saved one says whether it asks you first, or hands calls straight on until or since when, with Ask me first again
  // (no code). Changing the agent, the instruction or the level takes the 6-digit code with the page's Save (the server
  // asks), and ends a standing allowance.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { aboveClearance, LEVEL_MEANS, LEVEL_NAMES, NO_REACH, OWN_START, SOURCE_LEVELS, type Agent, type LevelReach, type OwnLevels } from '../lib/agents';
  import { dayLabel, loamDay } from '../lib/format';
  import { board } from '../lib/board.svelte';
  import { gateway } from '../lib/gateway.svelte';
  import { github } from '../lib/github.svelte';
  import type { HookSettings } from '../lib/hookcalls.svelte';
  import { rightsOf, rightsSummary, type RightsData } from '../lib/rights';
  import { toast } from '../lib/toasts.svelte';
  import { vaults } from '../lib/vaults.svelte';
  import RightsSummary from './RightsSummary.svelte';

  let { value = $bindable(), saved = null }: { value: HookSettings; saved?: { id: number; config: Record<string, unknown> } | null } = $props();

  let agents = $state<Agent[]>([]);
  let own = $state<OwnLevels>(OWN_START);
  let reach = $state<LevelReach>(NO_REACH);
  let allowance = $state<{ since: string; until: string | null } | null>(null);
  const fail = (err: unknown) => toast(err instanceof HttpError ? err.message : 'Something went wrong', { tone: 'error' });

  const cleared = $derived(agents.filter((a) => !aboveClearance(value.level, a.clearance)));
  const chosen = $derived(cleared.find((a) => a.id === value.agent_id) ?? null);
  const data = $derived<RightsData>({ accounts: gateway.accounts, vaults: vaults.list, github: { accounts: github.accounts, repos: github.repos }, own,
    calendars: reach.calendars, profileHeld: reach.profile_held });
  const summary = $derived(chosen ? rightsSummary(rightsOf(chosen), data, chosen.id, chosen.name) : null);
  // Wider than a hook needs: it reads all your goals or your contacts, or it can send or post somewhere.
  const wide = $derived(!!chosen && (chosen.scopes.includes('read') || chosen.scopes.includes('contacts') || !!summary?.send.length));
  const savedAgent = $derived(saved?.config.action === 'agent' ? agents.find((a) => a.id === saved.config.agent_id)?.name ?? 'its agent' : null);

  onMount(() => {
    void api.get<{ agents: Agent[] }>('/agents').then((r) => (agents = r.agents)).catch(fail);
    void api.get<OwnLevels>('/levels').then((l) => (own = l)).catch(fail);
    void api.get<LevelReach>('/levels/reach').then((r) => (reach = r)).catch(fail);
    void gateway.loadAccounts().catch(fail);
    void vaults.load().catch(fail);
    void github.load().catch(fail);
    void loadAllowance();
  });

  async function loadAllowance() {
    if (!saved) return;
    try {
      allowance = (await api.get<{ allowance: typeof allowance }>(`/integrations/${saved.id}/allowance`)).allowance;
    } catch (err) {
      fail(err);
    }
  }

  async function askFirst() {
    if (!saved) return;
    try {
      await api.del(`/integrations/${saved.id}/allowance`);
      toast('It asks you first again');
    } catch (err) {
      fail(err);
    } finally {
      await loadAllowance();
    }
  }

  // A level the chosen agent isn't cleared for leaves no agent chosen: you choose again.
  $effect(() => {
    if (agents.length && value.agent_id !== null && !cleared.some((a) => a.id === value.agent_id)) value.agent_id = null;
  });
</script>

<fieldset class="field hook-agent">
  <legend>Hand to an agent</legend>
  {#if saved && savedAgent}
    <p class="standing" role="status">
      {#if allowance}{allowance.until ? `Hands calls straight to ${savedAgent} until ${dayLabel(loamDay(allowance.until), board.today())}` : `Hands calls straight to ${savedAgent} since ${dayLabel(loamDay(allowance.since), board.today())}`}
        <button class="btn small" type="button" onclick={askFirst}>Ask me first again</button>
      {:else}Asks you first: each call waits in your Inbox until you allow it.{/if}
    </p>
  {/if}
  <label class="field"><span>Level</span>
    <select class="input" bind:value={value.level} aria-label="Level">
      {#each SOURCE_LEVELS as l (l)}<option value={l}>{LEVEL_NAMES[l]}</option>{/each}
    </select>
    <span class="hint muted">What its calls count as: {LEVEL_MEANS[value.level]} The run that reads one is raised to it. Changing it takes the 6-digit code.</span>
  </label>
  <label class="field"><span>Agent</span>
    <select class="input" bind:value={value.agent_id} aria-label="Agent" required>
      <option value={null} disabled>Choose an agent</option>
      {#each cleared as a (a.id)}<option value={a.id}>{a.name}</option>{/each}
    </select>
    <span class="hint muted">Only an agent cleared for {LEVEL_NAMES[value.level].toLowerCase()} can be chosen{#if agents.length > cleared.length}: {agents.length - cleared.length} more {agents.length - cleared.length === 1 ? 'isn’t' : 'aren’t'}{/if}.
      Recommended: a narrow agent of its own for hooks, for example one that can make goals, write to one vault and report to your chief of staff, never a chief of staff who sees everything. Whoever holds this hook’s token puts text in front of it.</span>
  </label>
  {#if chosen && summary}
    {#if wide}<p class="notice warn" role="note">{chosen.name} can see or send more than a hook needs. A narrow agent of its own is safer: what it reads here is anyone’s text.</p>{/if}
    <RightsSummary {summary} head="What {chosen.name} can do" id="hook-agent" />
  {/if}
  <label class="field"><span>Your instruction</span>
    <textarea class="input" rows="3" maxlength="1000" bind:value={value.instruction} aria-label="Your instruction" required
              placeholder="This is an article on my topics. If it’s relevant to my goals this month, make me a task to read it, and say in one line why."></textarea>
    <span class="hint muted">The task {chosen?.name ?? 'the agent'} gets for each call. It’s the only instruction: what a call brings is attached as data, labelled as the hook’s, unverified.</span>
  </label>
  <div class="field caps">
    <span>Run caps</span>
    <span class="row"><input class="input num" type="number" min="1" max="60" bind:value={value.runs_per_hour} aria-label="Runs an hour at most" /> an hour,
      <input class="input num" type="number" min="1" max="500" bind:value={value.runs_per_day} aria-label="Runs a day at most" /> a day</span>
    <span class="hint muted">When it hands calls straight on, past a cap they wait for you in your Inbox instead.</span>
  </div>
</fieldset>

<style>
  .hook-agent { display: grid; gap: var(--s3); min-width: 0; }
  .standing { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); }
  .num { width: 5em; }
  textarea { resize: vertical; }
</style>
