<script lang="ts">
  // Settings → Sign-in and devices: your recovery codes (ADR 0052). How many are left, never the codes; a new set for a fresh
  // 6-digit code, shown once here, which ends the set before.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { NEW_AUTHENTICATOR, usedCode } from '../lib/recovery';
  import { dismiss, toast } from '../lib/toasts.svelte';
  import CodeSheet from './CodeSheet.svelte';

  type Status = { total: number; left: number; made_at: string | null; last_used_at: string | null };
  let status = $state<Status | null>(null);
  let code = $state('');
  let codes = $state<string[]>([]); // a new set, until Done
  let error = $state('');
  let busy = $state(false);

  const load = async () => (status = await api.get<Status>('/recovery-codes'));
  onMount(() => {
    if (usedCode.toast) dismiss(usedCode.toast); // this page says it all, and the toast would cover its form on a phone
    usedCode.toast = 0;
    void load().catch(() => toast('Couldn’t load your recovery codes', { tone: 'error' }));
  });

  async function make(e: SubmitEvent) {
    e.preventDefault();
    busy = true;
    error = '';
    try {
      codes = (await api.post<{ codes: string[] }>('/recovery-codes', { code })).codes;
      await load();
    } catch (err) {
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    } finally {
      code = '';
      busy = false;
    }
  }
</script>

<section aria-labelledby="recovery-h">
  <h2 id="recovery-h">Recovery codes</h2>
  <p class="lead">If you lose your phone, a recovery code gets you in, with your password, in place of the 6-digit code. Each works once.</p>
  {#if codes.length}
    <p class="note" role="status"><strong>Your new codes.</strong> The ones before no longer work. This is the only time loam shows these: download them, or copy them into your password manager.</p>
    <div class="sheet"><CodeSheet {codes} /></div>
    <button class="btn primary" onclick={() => (codes = [])}>I’ve saved them</button>
  {:else if status}
    <p class="count">
      {#if status.total === 0}You have no recovery codes yet.
      {:else}<strong>{status.left || 'None'} of {status.total}</strong> left, made {ago(status.made_at!)}{#if status.last_used_at}; one was last used {ago(status.last_used_at)}{/if}.{/if}
    </p>
    <form onsubmit={make}>
      <label class="field"><span>To make a new set, the 6-digit code your authenticator shows now</span>
        <input class="input code" bind:value={code} inputmode="numeric" autocomplete="one-time-code" pattern={'[0-9]{6}'} maxlength="6" placeholder="000000" required />
      </label>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <button class="btn" disabled={busy}>{busy ? 'Making…' : status.total ? 'Make a new set' : 'Make recovery codes'}</button>
      {#if status.total}<p class="hint">A new set ends the codes you have now.</p>{/if}
    </form>
    <p class="hint after">{NEW_AUTHENTICATOR}</p>
  {/if}
</section>

<style>
  section { margin-top: var(--s7); max-width: 480px; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s1); }
  .lead, .count, .note { margin: 0 0 var(--s4); color: var(--ink-2); text-wrap: pretty; }
  .note strong, .count strong { color: var(--ink); }
  .sheet { display: grid; gap: var(--s3); margin-bottom: var(--s4); }
  form { display: grid; gap: var(--s3); justify-items: start; }
  form .field { justify-self: stretch; }
  .code { font-family: var(--mono); letter-spacing: 0.3em; max-width: 12em; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  .after { margin-top: var(--s4); }
</style>
