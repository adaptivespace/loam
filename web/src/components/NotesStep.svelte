<script lang="ts">
  // Settings → Setup's "Your notes" (ADR 0062), opened in the walkthrough's frame (Walkthrough.svelte): two choices, as
  // the Notes page offers them (#90). Start writing makes the notes base kept in loam (POST /vaults/start, ADR 0072), or
  // answers the one there is: nothing to type, no code. "I keep my notes in a git repository" opens the form for a
  // vault, the git repository of your Markdown notes, connected for one 6-digit code (POST /vaults/connect). loam tries
  // the repository with the token before it saves anything and says what went wrong in plain words. Over https only. The
  // token leaves the page with the request: it's emptied after each answer, but a code that was wrong (it's the code to
  // type again), and the code always (ConnectForm.svelte). The address and the branch aren't secrets, and stay.
  import { api, HttpError } from '../lib/api';
  import ConnectForm from './ConnectForm.svelte';

  /** onConnected: connected, so the step is done. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401).
   *  onLeave: a link out of this screen followed (to the notes in Settings → Sources), the step left as it is. */
  let { onConnected, onSkip, onLogin, onLeave }: {
    onConnected: () => Promise<void>; onSkip: () => void; onLogin: () => void; onLeave: () => void;
  } = $props();

  let git = $state(false);
  let fields = $state({ url: '', branch: '', token: '' });
  let error = $state('');
  let busy = $state(false);
  // The base there is, switched off or needing attention: not done, and left as it is (switched off keeps agents out);
  // said, with where it's changed.
  let off = $state<{ id: number; said: string } | null>(null);

  async function start() {
    busy = true;
    error = '';
    off = null;
    try {
      const base = await api.post<{ id: number; enabled: boolean; health: string }>('/vaults/start', {});
      if (!base.enabled || base.health === 'needs_attention') {
        off = { id: base.id, said: base.enabled ? 'Your notes in loam need attention.' : 'Your notes in loam are switched off.' };
        return;
      }
      await onConnected();
    } catch (err) {
      if (err instanceof HttpError && err.status === 401) return onLogin();
      error = err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.';
    } finally {
      busy = false;
    }
  }
</script>

{#if !git}
  <div class="choices">
    <p class="hint">Start writing keeps your notes in loam: nothing to connect, no code. They’re in Notes, ready to write in.</p>
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    {#if off}<p class="error" role="alert">{off.said} <a href="#/settings/sources/{off.id}" onclick={onLeave}>See them in Settings → Sources</a></p>{/if}
    <div class="row">
      <button type="button" class="btn quiet" disabled={busy} onclick={onSkip}>Skip for now</button>
      <!-- svelte-ignore a11y_autofocus -->
      <button type="button" class="btn primary" disabled={busy} onclick={start} autofocus>{busy ? 'Starting…' : 'Start writing'}</button>
    </div>
    <button type="button" class="link" onclick={() => (git = true)}>I keep my notes in a git repository</button>
  </div>
{:else}
<ConnectForm send={(code) => api.post('/vaults/connect', { ...fields, code })} again="token"
             forget={() => (fields = { ...fields, token: '' })} {onConnected} {onSkip} {onLogin}>
  <label class="field"><span>The repository’s address</span>
    <!-- svelte-ignore a11y_autofocus -->
    <input class="input" name="url" bind:value={fields.url} inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
           maxlength="2000" placeholder="https://git.example.org/owner/notes.git" required autofocus aria-describedby="url-hint" />
  </label>
  <p class="hint" id="url-hint">The https address your git host shows for cloning it. loam doesn’t use one that starts with git@.</p>
  <label class="field"><span>Branch</span>
    <input class="input" name="branch" bind:value={fields.branch} autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="200"
           aria-describedby="branch-hint" />
  </label>
  <p class="hint" id="branch-hint">Leave it empty for the repository’s own, usually main.</p>
  <label class="field"><span>Access token</span>
    <input class="input" type="password" name="token" bind:value={fields.token} autocomplete="new-password" autocapitalize="off" spellcheck="false"
           maxlength="8192" required aria-describedby="token-hint" />
  </label>
  <p class="hint" id="token-hint">Make one at your git host for this repository alone, allowed to read and write its contents. On GitHub, that’s a fine-grained token with Contents: Read and write.</p>

  {#snippet after()}
    <p class="hint">It’s Restricted: sensitive, but others may read it, so a run that has read it sends messages only to you. No agent reads it until you give one Read on it, on the agent’s Access tab in Settings → Agents. loam syncs it every 5 minutes.</p>
    <p class="hint">loam checks the token can read and write the repository before it saves anything; the check sends nothing. Remove it any time in Settings → Sources: what loam saved for it goes with it, and your notes stay in the repository.</p>
  {/snippet}
</ConnectForm>
{/if}

<style>
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .field + .hint { margin-top: calc(-1 * var(--s2)); }
  .choices { display: grid; gap: var(--s4); }
  .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
  .link { justify-self: start; min-height: 24px; border: 0; background: none; padding: 0; color: var(--ink-2); text-decoration: underline; font: inherit; font-size: var(--fs-sm); }
</style>
