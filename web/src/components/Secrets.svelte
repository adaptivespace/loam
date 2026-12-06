<script lang="ts">
  // Settings → Secrets (ADR 0061): loam's own secret store. Write-only: the list has names, never a value; a value
  // typed here leaves the page with the save, and the field is empty again. Every save and removal asks for the 6-digit
  // code the authenticator shows now.
  import { onMount } from 'svelte';
  import { api, HttpError } from '../lib/api';
  import { ago } from '../lib/format';
  import { nameProblem, removeWarning, type Secret } from '../lib/secrets';
  import { toast } from '../lib/toasts.svelte';
  import CodeField from './CodeField.svelte';

  let list = $state<Secret[] | null>(null);
  let name = $state('');
  let value = $state('');
  let code = $state('');
  let removing = $state<string | null>(null);
  let removeCode = $state('');
  let error = $state('');
  let removeError = $state('');
  let saved = $state('');
  let busy = $state(false);

  type Answer = { secrets: Secret[] };
  const said = (err: unknown) => (err instanceof HttpError && err.status !== 0 ? err.message : 'Can’t reach loam. Check your connection.');
  onMount(() => void api.get<Answer>('/secrets').then((a) => (list = a.secrets), () => toast('Couldn’t load your secrets', { tone: 'error' })));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    error = nameProblem(name) ?? '';
    if (error) return void (value = ''); // as after any Save: never kept on the page
    busy = true;
    saved = '';
    try {
      list = (await api.post<Answer>('/secrets', { code, save: { [name]: value } })).secrets;
      saved = `${name} saved.`;
      name = '';
    } catch (err) {
      error = said(err);
    } finally {
      value = ''; // never kept on the page, saved or not
      code = '';
      busy = false;
    }
  }

  async function remove(e: SubmitEvent) {
    e.preventDefault();
    removeError = ''; // said anew on each try: a second wrong code in a row gives the same words
    busy = true;
    try {
      list = (await api.post<Answer>('/secrets', { code: removeCode, remove: [removing] })).secrets;
      saved = `${removing} removed.`;
      removing = null;
    } catch (err) {
      removeError = said(err);
    } finally {
      removeCode = '';
      busy = false;
    }
  }

  const ask = (secret: string) => ((removing = secret), (removeCode = ''), (removeError = ''));
</script>

<section aria-labelledby="secrets-h">
  <h2 id="secrets-h">Secrets</h2>
  <p class="lead">Passwords and private links your integrations use, kept by loam, encrypted. loam never shows one again: you can replace or remove it, each with the 6-digit code your authenticator shows.</p>
  {#if saved}<p class="note" role="status">{saved}</p>{/if}
  {#if list?.length}
    <ul class="list" aria-label="Saved secrets">
      {#each list as s (s.name)}
        <li>
          <div class="row">
            <div class="what">
              <span class="name">{s.name}</span>
              <span class="meta">Saved {ago(s.saved_at)}{#if s.used_by.length} · used by {s.used_by.map((u) => u.name).join(', ')}{/if}</span>
              {#if !s.readable}<span class="warn">Can’t be read: loam’s key changed since. Save it again.</span>{/if}
              {#if s.overridden}<span class="meta">Overridden: set on the computer loam runs on, which loam uses instead.</span>{/if}
            </div>
            {#if removing !== s.name}<button class="btn" onclick={() => ask(s.name)} aria-label={`Remove ${s.name}`}>Remove</button>{/if}
          </div>
          {#if removing === s.name}
            <form class="confirm" onsubmit={remove}>
              <p>{removeWarning(s)}</p>
              <CodeField bind:code={removeCode} />
              {#if removeError}<p class="error" role="alert">{removeError}</p>{/if}
              <div class="buttons">
                <button class="btn danger" disabled={busy}>{busy ? 'Removing…' : 'Remove'}</button>
                <button class="btn" type="button" onclick={() => (removing = null)}>Cancel</button>
              </div>
            </form>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if list}
    <p class="meta">No secrets saved in loam yet.</p>
  {/if}

  <h3>Save a secret</h3>
  <form class="save" onsubmit={save}>
    <label class="field"><span>Name, as the integration names it</span>
      <input class="input mono" bind:value={name} autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="64" placeholder="CALENDAR_LINK" required />
    </label>
    <label class="field"><span>Value</span>
      <input class="input" type="password" bind:value={value} autocomplete="new-password" autocapitalize="off" spellcheck="false" maxlength="8192" required />
    </label>
    <CodeField bind:code />
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <button class="btn primary" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
    <p class="hint">A name saved already gets the new value.</p>
  </form>
</section>

<style>
  section { max-width: 560px; }
  h2 { font-size: var(--fs-lg); font-weight: 600; margin: 0 0 var(--s1); }
  h3 { font-size: var(--fs-md); font-weight: 600; margin: var(--s6) 0 var(--s3); }
  .lead, .note { margin: 0 0 var(--s4); color: var(--ink-2); text-wrap: pretty; }
  .list { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s3); }
  .list li { border: 1px solid var(--line); border-radius: var(--radius); padding: var(--s3); }
  .row { display: flex; gap: var(--s3); align-items: flex-start; justify-content: space-between; }
  .what { display: grid; gap: var(--s1); min-width: 0; }
  .name, .mono { font-family: var(--mono); overflow-wrap: anywhere; }
  .meta { color: var(--ink-3); font-size: var(--fs-sm); text-wrap: pretty; }
  .warn, .error { color: var(--danger); font-size: var(--fs-sm); margin: 0; }
  form { display: grid; gap: var(--s3); justify-items: start; }
  form .field { justify-self: stretch; }
  .confirm { margin-top: var(--s3); }
  .confirm p { margin: 0; text-wrap: pretty; }
  .buttons { display: flex; gap: var(--s2); }
  .hint { margin: 0; font-size: var(--fs-sm); color: var(--ink-3); }
</style>
