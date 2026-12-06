<script lang="ts">
  // The Reader’s settings: how many highlights the daily review (the Highlights page's Review tab) brings back each
  // day (ADR 0031), 1 to 20, from the next day's set.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { toast } from '../lib/toasts.svelte';

  let daily = $state(5);
  let saving = $state(false);
  onMount(() => void api.get<{ daily: number }>('/reading/review/settings').then((r) => (daily = r.daily), () => {}));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    saving = true;
    try {
      daily = (await api.put<{ daily: number }>('/reading/review/settings', { daily })).daily;
      toast('Saved: from tomorrow’s review');
    } catch (err) {
      toast(err instanceof HttpError ? err.message : 'Couldn’t save', { tone: 'error' });
    } finally {
      saving = false;
    }
  }
</script>

<section class="block" aria-labelledby="review-h">
  <h2 id="review-h">Daily review</h2>
  <p class="sub">Each day the Review tab on the Highlights page brings back a few of your highlights, a week or more after you made them, and each one less often as you keep it.</p>
  <form class="add" onsubmit={save}>
    <label class="field"><span>Highlights a day</span>
      <input class="input" type="number" min="1" max="20" step="1" required bind:value={daily} aria-describedby="review-hint" /></label>
    <button class="btn" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
  </form>
  <p id="review-hint" class="hint">From 1 to 20. Today’s review stays as it was picked; the new number counts from tomorrow.</p>
</section>

<style>
  .block { display: flex; flex-direction: column; gap: var(--s3); align-items: start; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0; }
  .sub { margin: 0; font-size: var(--fs-sm); color: var(--ink-2); max-width: 60ch; }
  .add { display: flex; gap: var(--s2); align-items: end; }
  .field { display: grid; gap: 6px; }
  .field > span { font-size: var(--fs-sm); font-weight: 500; color: var(--ink-2); }
  .input { width: 88px; }
  .hint { margin: 0; font-size: var(--fs-xs); color: var(--ink-3); }
</style>
