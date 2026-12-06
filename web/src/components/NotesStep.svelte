<script lang="ts">
  // Settings → Setup's "Your notes" (ADR 0062), opened in the walkthrough's frame (Walkthrough.svelte): a
  // vault, the git repository of your Markdown notes, connected for one 6-digit code (POST /vaults/connect). loam tries
  // the repository with the token before it saves anything and says what went wrong in plain words. Over https only. The
  // token leaves the page with the request: it's emptied after each answer, but a code that was wrong (it's the code to
  // type again), and the code always (ConnectForm.svelte). The address and the branch aren't secrets, and stay.
  import { api } from '../lib/api';
  import ConnectForm from './ConnectForm.svelte';

  /** onConnected: connected, so the step is done. onSkip: Skip for now. onLogin: the session ended meanwhile (a 401). */
  let { onConnected, onSkip, onLogin }: { onConnected: () => Promise<void>; onSkip: () => void; onLogin: () => void } = $props();

  let fields = $state({ url: '', branch: '', token: '' });
</script>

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

<style>
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); text-wrap: pretty; overflow-wrap: anywhere; }
  .field + .hint { margin-top: calc(-1 * var(--s2)); }
</style>
