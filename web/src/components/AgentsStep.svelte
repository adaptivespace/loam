<script lang="ts">
  // Settings → Setup's "Agents" (loam.agent_setup), opened in the walkthrough's frame (Walkthrough.svelte)
  // once the agent runner is set up on this computer: what's left of agents after the installer's part. Your
  // subscription: whether loam has your Claude token and your ChatGPT login, and, without one, the command on the computer
  // loam runs on that adds it: install.sh --agents from a release, or a script in a checkout (the owner,
  // 2026-11-28: no token is typed in here, ADR 0062). Your chief of staff: the
  // agent your other agents report to (ADR 0039), picked as Settings → Agents does, among the agents there are.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import type { Agent } from '../lib/agents';
  import { CHECKLIST } from '../lib/walkthrough';

  /** onDone: done, so back to Setup. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401). */
  let { onDone, onSkip, onLogin }: { onDone: () => void; onSkip: () => void; onLogin: () => void } = $props();

  type Status = { here: boolean; runtimes: string[]; claude: 'loam' | 'elsewhere' | null; chatgpt: boolean | null };
  let status = $state<Status | null>(null);
  let agents = $state<Agent[] | null>(null);
  let chief = $state<number | null>(null);
  let said = $state({ status: '', agents: '' }); // what went wrong loading or saving each part, in words

  function failed(part: keyof typeof said, err: unknown) {
    if (err instanceof HttpError && err.status === 401) return onLogin();
    said[part] = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
  }

  onMount(() => {
    api.get<Status>('/agent-setup').then((s) => (status = s), (err) => failed('status', err));
    api.get<{ agents: Agent[]; chief_of_staff_id: number | null }>('/agents')
      .then((r) => ([agents, chief] = [r.agents, r.chief_of_staff_id]), (err) => failed('agents', err));
  });

  // install.sh --agents with the runtimes the runner has: the same ones, so it connects, and builds nothing anew
  const again = $derived(status ? `bash install.sh --agents ${status.runtimes.join(',')}` : '');
  const connected = $derived(!!status && (status.claude !== null || status.chatgpt === true));
  const done = $derived(connected && chief !== null);

  async function pick(value: string) {
    const was = chief;
    chief = value === '' ? null : Number(value);
    said.agents = '';
    try {
      chief = (await api.put<{ chief_of_staff_id: number | null }>('/agents/chief-of-staff', { agent_id: chief })).chief_of_staff_id;
    } catch (err) {
      chief = was;
      failed('agents', err);
    }
  }
</script>

<section aria-labelledby="subscription-h">
  <h2 id="subscription-h">Your subscription</h2>
  {#if said.status}
    <p class="error" role="alert">{said.status}</p>
  {:else if !status}
    <p class="hint" role="status">Loading…</p>
  {:else if !status.here}
    <p class="notice">{CHECKLIST.agents.unavailable?.said}</p>
  {:else}
    {#if status.runtimes.includes('claude-code')}
      {#if status.claude === 'elsewhere'}
        <p class="notice">Connected. Your Claude token is set on the computer loam runs on.</p>
      {:else if status.claude === 'loam'}
        <p class="notice">Connected. loam keeps your Claude token.</p>
      {:else}
        <p class="notice">
          Your Claude subscription isn’t connected yet. On the computer loam runs on, run <code>{again}</code> where you downloaded
          <code>install.sh</code> (with <code>--dir FOLDER</code> if you installed loam elsewhere), answer <code>claude</code>, and paste the token <code>claude setup-token</code> prints. In a checkout,
          <code>scripts/claude-token.sh</code> asks for it. Then open this again.
        </p>
      {/if}
    {/if}
    {#if status.chatgpt === true}
      <p class="notice">Connected. loam holds your ChatGPT login, and renews it itself.</p>
    {:else if status.chatgpt === false}
      <p class="notice">
        Your ChatGPT subscription isn’t connected yet. On the computer loam runs on, run <code>{again}</code> where you downloaded
        <code>install.sh</code> (with <code>--dir FOLDER</code> if you installed loam elsewhere), and answer <code>chatgpt</code>: loam signs in. In a checkout, <code>scripts/openai-login.sh</code> does.
        Then open this again.
      </p>
    {/if}
  {/if}
</section>

<section aria-labelledby="chief-h">
  <h2 id="chief-h">Your chief of staff</h2>
  <p class="hint" id="chief-hint">The agent your other agents report to: what needs you reaches you through it.</p>
  {#if agents?.length}
    <!-- a label of its own, not around the select, so its name is these words alone, not its options' too -->
    <div class="field">
      <label for="chief-pick">Chief of staff</label>
      <!-- svelte-ignore a11y_autofocus -->
      <select id="chief-pick" class="input" value={chief === null ? '' : String(chief)} onchange={(e) => pick(e.currentTarget.value)}
              aria-describedby="chief-hint" autofocus>
        <option value="">None</option>
        {#each agents as a (a.id)}<option value={String(a.id)}>{a.name}</option>{/each}
      </select>
    </div>
  {:else if agents}
    <p class="notice">You have no agents yet. Make one in Settings → Agents, then pick it here or there.</p>
  {:else if !said.agents}
    <p class="hint" role="status">Loading…</p>
  {/if}
  {#if said.agents}<p class="error" role="alert">{said.agents}</p>{/if}
</section>

<div class="row">
  <button type="button" class="btn quiet" onclick={onSkip}>Skip for now</button>
  {#if done}<button type="button" class="btn primary" onclick={onDone}>Done</button>{/if}
</div>

<style>
  section { display: grid; gap: var(--s3); margin-bottom: var(--s5); }
  h2 { font-size: var(--fs-md); font-weight: 600; margin: 0; }
  .field > label { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); } /* as app.css's .field > span */
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  code { font: var(--fs-sm) var(--mono); overflow-wrap: anywhere; }
</style>
