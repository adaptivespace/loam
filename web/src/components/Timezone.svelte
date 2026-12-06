<script lang="ts">
  // Settings → Appearance → Timezone (ADR 0059; a part of Appearance): loam's clock, saved on the
  // server and used at once, with no restart. An instance whose environment sets LOAM_TIMEZONE keeps that zone: the
  // part says so and offers no change. The names offered are the browser's; the server checks the one saved against
  // its own list and says plainly when it isn't one. The heading is Appearance's: `labelledby` is its id.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ZONES } from '../lib/format';
  import { loadMe } from '../lib/session.svelte';
  import { toast } from '../lib/toasts.svelte';

  type Zone = { timezone: string; from_environment: boolean };

  let { labelledby }: { labelledby: string } = $props();

  let zone = $state<Zone | null>(null);
  let name = $state('');
  let error = $state('');
  let saved = $state('');
  let saving = $state(false);

  onMount(() => {
    void api.get<Zone>('/timezone').then((z) => ((zone = z), (name = z.timezone)), () => toast('Couldn’t load the timezone', { tone: 'error' }));
  });

  async function save(e: SubmitEvent) {
    e.preventDefault();
    saving = true;
    error = saved = '';
    try {
      zone = await api.put<Zone>('/timezone', { timezone: name.trim() });
      name = zone.timezone;
      saved = `Saved: loam’s clock is on ${zone.timezone} now.`;
      void loadMe().catch(() => {}); // this page's "today" follows at once (or at its next load); other open pages at theirs
    } catch (err) {
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    } finally {
      saving = false;
    }
  }
</script>

{#if zone === null}
  <p class="muted">Loading…</p>
{:else if zone.from_environment}
  <p class="notice">loam runs on <strong>{zone.timezone}</strong>. It’s set by <code>LOAM_TIMEZONE</code> in loam’s environment, so it can’t be changed here: change it there, then restart loam.</p>
{:else}
  <form onsubmit={save}>
    <input id="timezone" class="input" list="timezone-names" autocomplete="off" spellcheck="false" required maxlength="64"
           bind:value={name} oninput={() => (error = saved = '')} aria-invalid={error ? 'true' : undefined} aria-labelledby={labelledby}
           aria-describedby={error ? 'timezone-hint timezone-error' : 'timezone-hint'} />
    <datalist id="timezone-names">{#each ZONES as z (z)}<option value={z}></option>{/each}</datalist>
    <p class="hint" id="timezone-hint">A place’s zone, like Europe/Berlin or America/New_York, or UTC. It applies at once, with no restart. Tasks keep their times of day, in the new zone.</p>
    {#if error}<p class="error" id="timezone-error" role="alert">{error}</p>{/if}
    <button class="btn primary" disabled={saving || name.trim() === zone.timezone}>{saving ? 'Saving…' : 'Save'}</button>
    <p class="hint" role="status">{saved}</p>
  </form>
{/if}

<style>
  form { display: grid; gap: var(--s3); justify-items: start; width: 100%; max-width: 420px; }
  form .input { justify-self: stretch; max-width: 280px; }
  .notice { max-width: 560px; }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
</style>
